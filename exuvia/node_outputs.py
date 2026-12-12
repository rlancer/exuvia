"""A node's stored outputs: where their files are (on local disk, and in
the remote artifact store, artifacts.py), checking an output against its
node's key and committing a partitioned node's rows, and reading outputs
back (preview, Arrow streams, table stats, partitions, history, and SQL over
them, outputs.py). ``NodeOutputsMixin`` is that part of ``Workspace``
(workspace.py)."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import tempfile
import time
import zipfile
from contextlib import suppress
from pathlib import Path
from typing import Any

from . import outputs, sqlcatalog, timeline
from .arrowstream import ArrowStream
from .artifacts import artifact_key, artifact_store, cache_limit, trim_cache
from .keys import KeyViolation, enforce_file
from .outputs import jsonable, output_parts
from .partitioned import Manifest, PartitionError, Writer, commit, in_range, prune, sort_values
from .runner import PART_EXT, PART_NAME, finite

_ALL_ROWS = 2**62  # the limit of an offset-only read
# How often the local copies of outputs are trimmed to EXUVIA_ARTIFACT_CACHE_MB.
CACHE_TRIM_EVERY_S = 10 * 60


class NodeOutputsMixin:
    """Where a ``Workspace``'s outputs are kept, and reading them. Keeps the
    SQL editors' table list in ``_sql_tables`` (with ``_sql_tables_lock``,
    both made by ``Workspace.__init__``). Uses the workspace's ``project``,
    ``store``, ``graph`` and ``bus``, and its ``resolve_params()`` and
    ``node_params()``."""

    def _rel(self, path: str | None) -> str | None:
        """Artifact paths are stored relative to the project root so a project
        (with its history) can be moved, exported and restored elsewhere."""
        if not path:
            return path
        try:
            return Path(path).resolve().relative_to(self.project.root).as_posix()
        except ValueError:
            return path

    def artifact_path(self, run: dict[str, Any]) -> str | None:
        """Local path of a run's output, downloading it from the remote
        artifact store first when this process does not have it yet.
        Blocking: call it off the event loop."""
        p = run.get("artifact_path")
        return self._local_file(p) if p else None

    def _local_file(self, rel: str) -> str:
        """Local path of an output file recorded at ``rel``, downloaded from
        the remote artifact store first when this process lacks it. Blocking."""
        local = Path(rel) if Path(rel).is_absolute() else self.project.root / rel
        if not local.exists():
            self._download(rel, local)
        elif cache_limit() is not None:
            # Read now: the cache keeps what was read most recently (trim_cache).
            with suppress(OSError):
                os.utime(local)
        return str(local)

    @staticmethod
    def is_partitioned(run: dict[str, Any] | None) -> bool:
        """Whether ``run``'s output is a partitioned one (a manifest version)."""
        return bool(run) and run.get("version") is not None  # type: ignore[union-attr]

    def manifest_files(self, run: dict[str, Any], lo: str | None = None, hi: str | None = None) -> list[dict[str, Any]]:
        """The chunk files of a partitioned run's output ([{file, partitions,
        rows}]), only those holding a partition in [lo, hi] when given."""
        return prune(self.store.manifest_files(run["node"], run.get("params_key") or "", run.get("version")), lo, hi)

    def table_files(self, run: dict[str, Any], lo: str | None = None, hi: str | None = None) -> list[str]:
        """The local files of a table output: one for an ordinary output,
        the manifest's chunks (pruned to [lo, hi]) for a partitioned one.
        Downloads what this process lacks. Blocking."""
        if self.is_partitioned(run):
            return [self._local_file(f["file"]) for f in self.manifest_files(run, lo, hi)]
        p = self.artifact_path(run)
        return [p] if p else []

    def _staging(self, run_id: str) -> Path:
        """Where a partitioned node's run leaves the rows it returned, until they are committed."""
        return self.project.state_dir / "staging" / run_id

    def _enforce_key(self, run_id: str, name: str, kind: str | None, path: str | None) -> tuple[str, str, int] | None:
        """Check an ordinary (not partitioned) output against its node's key
        (keys.py). Raises KeyViolation when it breaks it. With on_duplicate
        "last" and repeated keys, the output rewritten with one row per key:
        (path, artifact id, rows). None when there is nothing to change. Blocking."""
        node = self.graph.nodes[name]
        if not node.key or kind in (None, "none"):
            return None
        if kind != "table" or not path:
            raise KeyViolation(
                f"{name} declares a key ({', '.join(node.key)}), but its output is {kind}, not one table"
            )
        done = enforce_file(path, node.key, node.on_duplicate)
        if done is None:
            return None
        new_path, artifact_id, rows, dropped = done
        self.store.append_log(
            run_id, f"exuvia: kept the last row for each key ({', '.join(node.key)}); "
            f"dropped {dropped} row{'s' if dropped != 1 else ''} that repeated one\n",
        )
        return new_path, artifact_id, rows

    def _commit_partitions(
        self, run_id: str, name: str, key: str, prev: dict[str, Any] | None, staged: str | None, full_refresh: bool
    ) -> dict[str, Any]:
        """Commit the rows a partitioned node's run returned (the Parquet file
        ``staged``; None for none) on top of its current output ``prev``:
        write the changed partitions' chunks, compact, upload, and record the
        new version with the run. Returns the run's output fields. Raises
        PartitionError for rows that can't be committed. Blocking."""
        node = self.graph.nodes[name]
        column = node.partition_by or ""
        was = prev.get("partition_by") if self.is_partitioned(prev) else None
        if was and was != column and not full_refresh:
            raise PartitionError(
                f"{name} was partitioned by `{was}` and is now partitioned by `{column}`: "
                "run it with a full refresh to rebuild its output"
            )
        version = prev.get("version") if prev and was == column else None
        parts, files = self.store.manifest(name, key, version)
        base = Manifest(column, parts, files, version)
        unique_key = json.dumps(node.key) if node.key else None
        with Writer(self.project.state_dir / "artifacts" / name, lambda p: self._rel(str(p)) or "", self._local_file) as w:
            done = commit(
                base, staged, w, full_refresh=full_refresh, unique=node.key or None, on_duplicate=node.on_duplicate,
                # The stored output was checked against this key when it was written.
                verified=bool(version) and (prev or {}).get("unique_key") == unique_key,
                merge=node.merge,
                log=lambda text: self.store.append_log(run_id, text),
            )
            if done is None:  # identical rows, or none: the output stays as it is
                self.store.append_log(run_id, "exuvia: no partition changed\n")
                return {
                    "artifact_id": base.logical_id, "artifact_path": None, "kind": "table", "rows": base.rows,
                    "schema": (prev or {}).get("schema") if version else [], "version": version or 0,
                    "partition_by": column, "unique_key": unique_key,
                }
            m = done.manifest
            for rel in done.written:
                self._upload(rel)
            changed = sort_values(v for v in set(m.partitions) | set(parts) if m.partitions.get(v) != parts.get(v))
            shown = ", ".join(changed[:5]) + (f" and {len(changed) - 5} more" if len(changed) > 5 else "")
            self.store.append_log(
                run_id, f"exuvia: {len(changed)} partition(s) written ({shown}); {len(m.files)} file(s), {m.rows} rows\n"
            )
            fields = {
                "artifact_id": m.logical_id, "artifact_path": None, "kind": "table", "rows": m.rows,
                "schema": w.schema([f["file"] for f in m.files]), "partition_by": column, "unique_key": unique_key,
            }
        fields["version"] = self.store.record_manifest(
            name, key, (m.partitions, m.files), run_id,
            **{k: v for k, v in fields.items() if k != "version"}, finished_at=time.time(),
        )
        return fields

    def part_file(self, run: dict[str, Any], part: str) -> tuple[Path, str] | None:
        """The local file of one part of a run with several outputs, and its
        kind (``table`` or ``json``); None when the run has no such part.

        DuckDB cannot read inside a zip, so a part is extracted once under
        ``.exuvia/parts/<node>/<artifact_id>/`` (a cache: hub exports leave
        it out, and it is rebuilt from the artifact when missing). Blocking."""
        if run.get("kind") != "multi" or not PART_NAME.match(part or ""):
            return None
        kind = dict((p["name"], p["kind"]) for p in output_parts(run.get("schema"))).get(part)
        if kind is None:
            return None
        member = f"{part}.{PART_EXT[kind]}"
        local = self.project.state_dir / "parts" / run["node"] / run["artifact_id"] / member
        if local.is_file():
            return local, kind
        src = self.artifact_path(run)
        if not src or not Path(src).is_file():
            return None
        local.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=local.parent, suffix=".part")
        os.close(fd)
        try:
            with zipfile.ZipFile(src) as z, z.open(member) as f_in, open(tmp, "wb") as f_out:
                shutil.copyfileobj(f_in, f_out)
            os.replace(tmp, local)
        except KeyError:
            return None
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        return local, kind

    # -- remote artifact store (see artifacts.py) ------------------------------
    def _download(self, rel: str, local: Path) -> None:
        store = artifact_store()
        key = artifact_key(self.project.root.name, rel)
        if store is None or key is None:
            return
        try:
            if not store.fetch(key, local):
                print(f"exuvia: output {rel} is not in {store.describe()}", file=sys.stderr)
        except Exception as e:  # noqa: BLE001 - the read that needed it reports the missing file
            print(f"exuvia: could not download {rel} from {store.describe()}: {e}", file=sys.stderr)

    def _upload(self, rel: str | None) -> bool:
        """Copy one output to the remote store. On failure it stays local only:
        hub exports keep carrying it and the next sync retries."""
        store = artifact_store()
        if store is None or not rel:
            return False
        key = artifact_key(self.project.root.name, rel)
        local = self.project.root / rel
        if key is None or not local.is_file():
            return False
        try:
            store.put(key, local)
        except Exception as e:  # noqa: BLE001 - the output stays local; False says it was not stored
            print(f"exuvia: could not upload {rel} to {store.describe()}: {e}", file=sys.stderr)
            return False
        self.store.mark_stored(rel)
        return True

    async def _sync_artifacts(self) -> None:
        """Upload outputs that are only on local disk: ones recorded before a
        store was configured, or whose upload failed."""
        uploaded = 0
        for rel in self.store.unstored_outputs():
            if await asyncio.to_thread(self._upload, rel):
                uploaded += 1
        if uploaded:
            # Nothing a client needs to hear, but the next export is smaller.
            self.bus.touch()

    def trim_cache(self) -> tuple[int, int]:
        """Keep the local copies of outputs within EXUVIA_ARTIFACT_CACHE_MB,
        dropping what the remote store has and was read longest ago
        (artifacts.trim_cache). (files, bytes) deleted. Blocking."""
        limit = cache_limit()
        if limit is None:
            return 0, 0
        return trim_cache(self.project.root, self.store.stored_paths(), limit)

    async def _trim_cache_loop(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.trim_cache)
            except Exception as e:  # noqa: BLE001 - a failed trim keeps the files; the next one retries
                print(f"exuvia: could not trim the output cache: {e}", file=sys.stderr)
            await asyncio.sleep(CACHE_TRIM_EVERY_S)

    # -- data access -------------------------------------------------------
    def _output_run(self, name: str, params: dict[str, Any] | None, run_id: str | None) -> dict[str, Any] | None:
        """The successful run whose output is ``name``'s current one for a
        parameter set, or the run ``run_id`` when it is a success of ``name``."""
        if run_id:
            ls = self.store.run(run_id)
            return ls if ls is not None and ls["node"] == name and ls["status"] == "success" else None
        if name in self.graph.nodes:
            return self.store.last_success(
                name, self.node_params(name, self.resolve_params(params))[1], include_log=False
            )
        return None

    def _partitioned_read(
        self, ls: dict[str, Any], partitions: tuple[str | None, str | None] | None
    ) -> tuple[Any, Any, int, dict[str, Any]] | None:
        """For a partitioned run: (connection, relation over its files, total
        rows, meta), keeping only the partitions in ``partitions`` (lo, hi)
        when given. The relation is None for an empty output. None for a run
        that isn't partitioned."""
        if not self.is_partitioned(ls):
            return None
        lo, hi = partitions or (None, None)
        files = self.manifest_files(ls, lo, hi)
        meta: dict[str, Any] = {"partition_by": ls.get("partition_by")}
        con = outputs.reader()
        try:
            if partitions is None:
                total = int(ls.get("rows") or 0)
                keep = None
            else:
                keep = [p for f in files for p in f["partitions"] if in_range(p, lo, hi)]
                parts = self.store.manifest(ls["node"], ls.get("params_key") or "", ls.get("version"))[0]
                total = sum(parts[p][1] for p in keep if p in parts)
                meta["partitions"] = [lo, hi]
            if not files:
                every = self.manifest_files(ls) if partitions is not None else []
                if not every:
                    return con, None, total, meta
                # No partition in the range: no rows, but the output's columns.
                return con, con.read_parquet([self._local_file(f["file"]) for f in every], union_by_name=True).limit(0), total, meta
            rel = con.read_parquet([self._local_file(f["file"]) for f in files], union_by_name=True)
            if keep is not None:
                column = '"' + str(ls.get("partition_by")).replace('"', '""') + '"'
                con.execute("create or replace temp table __keep (v varchar)")
                con.executemany("insert into __keep values (?)", [(p,) for p in keep])
                rel = rel.filter(f"cast({column} as varchar) in (select v from __keep)")
            return con, rel, total, meta
        except BaseException:
            con.close()
            raise

    def preview(
        self,
        name: str,
        limit: int = 200,
        offset: int = 0,
        params: dict[str, Any] | None = None,
        run_id: str | None = None,
        part: str | None = None,
        partitions: tuple[str | None, str | None] | None = None,
        raw: bool = False,
    ) -> dict[str, Any]:
        """A node's current output for a parameter set, or the output of one
        specific historical run. ``raw`` leaves a table's rows as DuckDB
        fetched them, for ``outputs.encode_json`` (FastJSON) to write. For a node with several outputs, ``part``
        picks one; without it the answer lists them (``parts``). For a
        partitioned output, ``partitions`` (lo, hi) keeps only those
        partitions, reading only the files that hold them.
        Raises KeyError for a ``part`` the output does not have."""
        ls = self._output_run(name, params, run_id)
        if ls is None:
            return {"kind": None, "rows": [], "columns": [], "total": 0}
        meta = {"run_id": ls["id"], "run_params": ls.get("params") or {}, "finished_at": ls.get("finished_at")}
        kind = ls["kind"]
        total = ls.get("rows")
        read = self._partitioned_read(ls, partitions)
        if read is not None:
            con, rel, total, extra = read
            try:
                if part is not None:
                    raise KeyError(f"{name} has a single output, not several: leave out part")
                if rel is None:
                    return {"kind": "table", "columns": [], "rows": [], "total": total, **meta, **extra}
                rel = rel.limit(int(limit), int(offset))
                rows = rel.fetchall()
                return {
                    "kind": "table",
                    "columns": [{"name": c, "type": str(t)} for c, t in zip(rel.columns, rel.types, strict=True)],
                    "rows": rows if raw else jsonable([list(r) for r in rows]),
                    "total": total,
                    **meta,
                    **extra,
                }
            finally:
                con.close()
        if kind == "multi":
            parts = output_parts(ls.get("schema"))
            meta["parts"] = parts
            if part is None:
                return {"kind": "multi", **meta}
            found = self.part_file(ls, part)
            if found is None:
                raise KeyError(f"{name} has no output {part!r} (it has {', '.join(p['name'] for p in parts)})")
            path, kind = str(found[0]), found[1]
            meta["part"] = part
            total = next((p["rows"] for p in parts if p["name"] == part), None)
        elif part is not None:
            raise KeyError(f"{name} has a single output, not several: leave out part")
        elif kind not in ("table", "json"):
            return {"kind": "none", "value": None, **meta}  # incl. a retired pickle output: never read
        else:
            path = self.artifact_path(ls)
        if kind == "table":
            con = outputs.reader()
            try:
                rel = con.sql(f"select * from read_parquet(?) limit {int(limit)} offset {int(offset)}", params=[path])
                cols = rel.columns
                rows = rel.fetchall()
                return {
                    "kind": "table",
                    "columns": [{"name": c, "type": str(t)} for c, t in zip(cols, rel.types, strict=True)],
                    "rows": rows if raw else jsonable([list(r) for r in rows]),
                    "total": total,
                    **meta,
                }
            finally:
                con.close()
        if kind == "json":
            # finite(): an output stored before NaN became null when written
            return {"kind": "json", "value": finite(json.loads(Path(path or "").read_text(encoding="utf-8"))), **meta}
        return {"kind": "none", "value": None, **meta}

    def preview_arrow(
        self,
        name: str,
        limit: int | None = None,
        offset: int = 0,
        params: dict[str, Any] | None = None,
        run_id: str | None = None,
        part: str | None = None,
        partitions: tuple[str | None, str | None] | None = None,
    ) -> ArrowStream | None:
        """The table ``preview`` would answer with, as an Arrow stream: every
        row unless ``limit`` is given. None when there is no table output
        (``preview`` then answers, or says what is wrong with ``part``)."""
        ls = self._output_run(name, params, run_id)
        if ls is None:
            return None
        total = ls.get("rows")
        extra: dict[str, Any] = {}
        read = self._partitioned_read(ls, partitions)
        if read is not None:
            con, rel, total, extra = read
            if rel is None or part is not None:
                con.close()
                return None  # nothing to stream: preview answers
            try:
                if limit is not None or offset:
                    rel = rel.limit(_ALL_ROWS if limit is None else int(limit), int(offset))
                meta = {
                    "kind": "table", "total": total, "run_id": ls["id"], "run_params": ls.get("params") or {},
                    "finished_at": ls.get("finished_at"), **extra,
                }
                return ArrowStream(rel, meta, owner=con)
            except BaseException:
                con.close()
                raise
        if ls["kind"] == "multi" and part is not None:
            found = self.part_file(ls, part)
            if found is None or found[1] != "table":
                return None
            path = str(found[0])
            total = next((p["rows"] for p in output_parts(ls.get("schema")) if p["name"] == part), None)
            extra["part"] = part
        elif ls["kind"] == "table" and part is None:
            path = self.artifact_path(ls)
        else:
            return None
        con = outputs.reader()
        try:
            rel = con.sql("select * from read_parquet(?)", params=[path])
            if limit is not None or offset:
                rel = rel.limit(_ALL_ROWS if limit is None else int(limit), int(offset))
            meta = {
                "kind": "table",
                "total": total,
                "run_id": ls["id"],
                "run_params": ls.get("params") or {},
                "finished_at": ls.get("finished_at"),
                **extra,
            }
            return ArrowStream(rel, meta, owner=con)
        except BaseException:
            con.close()
            raise

    def table_stats(
        self,
        name: str,
        params: dict[str, Any] | None = None,
        run_id: str | None = None,
        part: str | None = None,
    ) -> dict[str, Any] | None:
        """What a table output's Parquet footers say (tablestats.py): its
        rows, row groups, sizes and compression, and each column's type (as
        SQL has it), nulls, min and max. Reads no rows. None when the output
        (or ``part``) is not a table. Blocking: call it off the event loop."""
        ls = self._output_run(name, params, run_id)
        if ls is None:
            return None
        if ls["kind"] == "multi" and part is not None:
            found = self.part_file(ls, part)
            if found is None or found[1] != "table":
                return None
            files = [str(found[0])]
        elif part is None and (ls["kind"] == "table" or self.is_partitioned(ls)):
            files = self.table_files(ls)
        else:
            return None
        if not files:
            return None
        from .tablestats import parquet_stats

        out = parquet_stats(files)
        by_name = out.pop("columns")
        # The types the Data tab and SQL show (DuckDB's), from the footers too.
        con = outputs.reader()
        try:
            rel = con.read_parquet(files, union_by_name=True).limit(0)
            out["columns"] = [
                {"name": c, "type": str(t), **by_name.get(c, {})} for c, t in zip(rel.columns, rel.types, strict=True)
            ]
        finally:
            con.close()
        return {"kind": "table", "run_id": ls["id"], "finished_at": ls.get("finished_at"), **out}

    def artifact_file(self, node: str, artifact_id: str, part: str | None = None) -> tuple[Path, str] | None:
        """The stored file of one of ``node``'s outputs and its kind (``table``,
        ``json`` or ``multi``), fetched from the remote artifact store first
        when this process does not have it. With ``part``, that part of an
        output with several (kind ``table`` or ``json``). None when no
        successful run produced it. Blocking: call it off the event loop."""
        run = self.store.run_with_artifact(node, artifact_id)
        if run is not None and part is not None:
            return self.part_file(run, part)
        if run is None or self.is_partitioned(run):
            # One chunk of a partitioned output (a partitioned output's own
            # id names no single file: GET /nodes/{node}/partitions lists them).
            rel = self.store.chunk(node, f"{artifact_id}.parquet") if part is None else None
            if rel is None:
                return None
            local = Path(self._local_file(rel))
            return (local, "table") if local.is_file() else None
        if run["kind"] not in ("table", "json", "multi"):
            return None
        path = self.artifact_path(run)
        if not path or not Path(path).is_file():
            return None
        return Path(path), run["kind"]

    def partitions_of(self, name: str, params: dict[str, Any] | None = None, run_id: str | None = None) -> dict[str, Any] | None:
        """A partitioned output's manifest: its partitions (value, digest,
        rows) and the chunk files that hold them. None when ``name``'s output
        for these parameters (or run ``run_id``) is not a partitioned one."""
        ls = self._output_run(name, params, run_id)
        if not self.is_partitioned(ls):
            return None
        assert ls is not None
        parts, files = self.store.manifest(name, ls.get("params_key") or "", ls.get("version"))
        files = prune(files, None, None)  # in partition order
        return {
            "node": name,
            "partition_by": ls.get("partition_by"),
            "artifact_id": ls["artifact_id"],
            "version": ls.get("version"),
            "run_id": ls["id"],
            "run_params": ls.get("params") or {},
            "rows": ls.get("rows"),
            "partitions": [{"value": v, "digest": parts[v][0], "rows": parts[v][1]} for v in sort_values(parts)],
            "files": [
                {"artifact_id": Path(f["file"]).stem, "partitions": sort_values(f["partitions"]), "rows": f["rows"]}
                for f in files
            ],
        }

    def history(self, name: str) -> list[dict[str, Any]]:
        """Every parameter set ``name`` has an output for, newest first."""
        node = self.graph.nodes.get(name)
        return [
            {
                "run_id": r["id"],
                "run_params": r.get("params") or {},
                "params_key": r["params_key"],
                "artifact_id": r["artifact_id"],
                "kind": r["kind"],
                "rows": r["rows"],
                "trigger": r["trigger"],
                "finished_at": r["finished_at"],
                "code_hash": r["code_hash"],
                "code_current": bool(node and r["code_hash"] == node.code_hash),
            }
            for r in self.store.history(name)
        ]

    def _outputs_db(self, params: dict[str, Any] | None, only: list[str] | None = None) -> Any:
        """outputs.outputs_db for this project: the locked DuckDB sandbox
        with every table output (or only ``only``'s) as a view."""
        return outputs.outputs_db(self, params, only)

    def sql_tables(self, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """``sqlcatalog.tables`` of the outputs ``query`` reads for
        ``params``: what the SQL editors complete. Kept until the next
        change the event bus counts (a run, an edit), as the editors ask
        again each time they start completing."""
        key = (self.bus.version, json.dumps(self.resolve_params(params), sort_keys=True, default=str))
        with self._sql_tables_lock:
            if self._sql_tables is not None and self._sql_tables[0] == key:
                return self._sql_tables[1]
        con = self._outputs_db(params)
        try:
            found = sqlcatalog.tables(con)
        finally:
            con.close()
        with self._sql_tables_lock:
            self._sql_tables = (key, found)
        return found

    def add_output_views(
        self, con: Any, params: dict[str, Any] | None, only: list[str] | None = None, catalog: str | None = None
    ) -> list[str]:
        """outputs.add_output_views for this project."""
        return outputs.add_output_views(self, con, params, only, catalog)

    def _view_reads(self, view: str) -> list[str]:
        """The nodes a view may read: those in its manifest's ``reads`` that
        exist. Raises KeyError when there is no such view."""
        v = self.graph.views.get(view)
        if v is None:
            raise KeyError(view)
        return [n for n in v.reads if n in self.graph.nodes]

    def view_node(self, view: str, node: str) -> None:
        """Raise KeyError for a missing view, PermissionError when ``node`` is
        not one the view declares in ``reads``."""
        if node not in self._view_reads(view):
            raise PermissionError(f"view {view} does not read {node} (add it to reads in view.json)")

    def view_query(self, view: str, sql: str, limit: int = 500, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """``query`` for a view: only the nodes in its ``reads`` exist."""
        con = self._outputs_db(params, only=self._view_reads(view))
        try:
            return outputs.query_json(con, sql, limit)
        finally:
            con.close()

    def view_query_arrow(
        self, view: str, sql: str, limit: int | None = None, params: dict[str, Any] | None = None
    ) -> ArrowStream:
        return outputs.query_arrow(self._outputs_db(params, only=self._view_reads(view)), sql, limit)

    def post_query(self, post_id: str, sql: str, limit: int = 500) -> dict[str, Any]:
        """``view_query`` for a timeline post's view: the nodes it reads, each
        at the run the post pinned, and their history up to the post."""
        con = self._post_db(post_id)
        try:
            return outputs.query_json(con, sql, limit)
        finally:
            con.close()

    def post_query_arrow(self, post_id: str, sql: str, limit: int | None = None) -> ArrowStream:
        return outputs.query_arrow(self._post_db(post_id), sql, limit)

    def _post_db(self, post_id: str) -> Any:
        runs, at = timeline.pinned_runs(self, post_id)
        snap = timeline.view_snapshot(self, post_id)
        reads = [n for n in snap["reads"] if n in self.graph.nodes]
        return outputs.outputs_db(self, snap["params"], only=reads, pinned=runs, until=at)

    def query(
        self, sql: str, limit: int = 500, params: dict[str, Any] | None = None, offset: int = 0, raw: bool = False
    ) -> dict[str, Any]:
        """Ad-hoc DuckDB SQL over node outputs (the views of ``_outputs_db``):
        ``limit`` rows of the result from row ``offset`` on (``raw``: see
        ``outputs.query_json``)."""
        con = self._outputs_db(params)
        try:
            return outputs.query_json(con, sql, limit, offset, raw=raw, explain=self._no_table(params))
        finally:
            con.close()

    def query_arrow(
        self, sql: str, limit: int | None = None, params: dict[str, Any] | None = None, offset: int = 0
    ) -> ArrowStream:
        """``query`` as an Arrow stream: every row unless ``limit`` is given."""
        return outputs.query_arrow(self._outputs_db(params), sql, limit, offset, explain=self._no_table(params))

    def _no_table(self, params: dict[str, Any] | None) -> outputs.Explain:
        """``outputs.no_table`` for a query over this project's outputs."""
        return lambda name: outputs.no_table(self, name, params)
