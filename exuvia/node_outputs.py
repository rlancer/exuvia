"""A node's stored outputs: where their files are (on local disk, and in
the remote artifact store, artifacts.py), checking an output against its
node's key and committing a partitioned node's rows, and reading outputs
back (preview, Arrow streams, table stats, partitions, history, and SQL over
them, outputs.py). ``NodeOutputsMixin`` is that part of ``Workspace``
(workspace.py)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
import zipfile
from contextlib import suppress
from pathlib import Path
from typing import Any, Callable

from . import outputs, sqlcatalog, timeline
from .arrowstream import ArrowStream
from .artifacts import (
    CACHE_GRACE_S, MEMORY_CACHE_ENTRY_MAX, artifact_key, artifact_store, direct_read_enabled, memory_cache, trim_cache,
)
from .keys import KeyViolation, enforce_file
from .outputs import output_parts
from .partitioned import Manifest, PartitionError, Writer, commit, in_range, prune, sort_values
from .runner import (
    PART_EXT, PART_NAME, _ZIP_EPOCH, _member_part, finite, is_manifest, manifest_part_path, manifest_part_rels,
    pack_manifest_zip, read_manifest,
)

_ALL_ROWS = 2**62  # the limit of an offset-only read
# How often uploaded local scratch copies are swept past CACHE_GRACE_S.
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
        the remote artifact store first when this process lacks it. For a
        manifest-backed multi-output, ensures its part files are present too.
        Blocking."""
        local = Path(rel) if Path(rel).is_absolute() else self.project.root / rel
        if not local.exists():
            self._download(rel, local)
        elif is_manifest(rel):
            if not self._ensure_manifest_parts(rel, local):
                return ""
            if artifact_store() is not None:
                with suppress(OSError):
                    os.utime(local)
        elif artifact_store() is not None:
            # Read now: keep active scratch files within CACHE_GRACE_S.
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

    def parquet_source(self, rel: str) -> tuple[str, bool]:
        """Local path or authorized remote URI (``s3://`` or proxy ``http(s)://``)
        for a Parquet output file (``(source, is_remote)``). Prefers an
        already-cached local copy; when absent and direct reads are on, returns
        the remote URI if recorded in the remote store. Otherwise downloads it."""
        local = Path(rel) if Path(rel).is_absolute() else self.project.root / rel
        if local.is_file():
            if artifact_store() is not None:
                with suppress(OSError):
                    os.utime(local)
            return str(local), False
        store = artifact_store()
        if store is not None and direct_read_enabled() and outputs.httpfs_available():
            key = artifact_key(self.project.root.name, rel)
            if key is not None and rel in self.store.stored_paths():
                return store.duckdb_read_uri(key), True
        return self._local_file(rel), False

    def table_sources(
        self, run: dict[str, Any], lo: str | None = None, hi: str | None = None
    ) -> tuple[list[str], bool]:
        """Like ``table_files``, but returns ``(sources, any_remote)`` using
        direct S3/HTTP URIs when enabled and not locally cached."""
        if self.is_partitioned(run):
            files = self.manifest_files(run, lo, hi)
            if not files:
                return [], False
            sources: list[str] = []
            any_remote = False
            for f in files:
                src, is_remote = self.parquet_source(f["file"])
                sources.append(src)
                any_remote = any_remote or is_remote
            return sources, any_remote
        rel = run.get("artifact_path")
        if not rel:
            return [], False
        src, is_remote = self.parquet_source(rel)
        return [src], is_remote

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

    def _prepare_partitions(
        self,
        run_id: str | None,
        name: str,
        key: str,
        prev: dict[str, Any] | None,
        staged: str | None,
        full_refresh: bool,
        *,
        retract: list[dict[str, Any]] | None = None,
        drop_partitions: list[str] | None = None,
        log: Callable[[str], None] | None = None,
    ) -> tuple[dict[str, Any], tuple[dict[str, tuple[str, int]], list[dict[str, Any]]] | None, dict[str, Any]]:
        """Prepare a partitioned commit (compute merges/retractions/drops, write
        and upload new chunks) WITHOUT writing to the DB yet.

        Returns ``(fields, manifest_or_none, stats)``. When ``manifest_or_none``
        is None, nothing changed and no manifest version bump is needed."""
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
        log_fn = log if log is not None else (
            (lambda text: self.store.append_log(run_id, text)) if run_id else None
        )
        with Writer(self.project.state_dir / "artifacts" / name, lambda p: self._rel(str(p)) or "", self._local_file) as w:
            done = commit(
                base, staged, w, full_refresh=full_refresh, unique=node.key or None, on_duplicate=node.on_duplicate,
                # The stored output was checked against this key when it was written.
                verified=bool(version) and (prev or {}).get("unique_key") == unique_key,
                merge=node.merge,
                retract=retract,
                drop_partitions=drop_partitions,
                log=log_fn,
            )
            if done is None:  # identical rows, or none: the output stays as it is
                if log_fn:
                    log_fn("exuvia: no partition changed\n")
                return (
                    {
                        "artifact_id": base.logical_id, "artifact_path": None, "kind": "table", "rows": base.rows,
                        "schema": (prev or {}).get("schema") if version else [], "version": version or 0,
                        "partition_by": column, "unique_key": unique_key,
                    },
                    None,
                    {"retracted_rows": 0, "changed_partitions": [], "removed_partitions": [], "changed": False},
                )
            m = done.manifest
            for rel in done.written:
                self._upload(rel)
            if log_fn:
                written_parts = done.changed_partitions
                removed_parts = done.removed_partitions
                bits: list[str] = []
                if written_parts:
                    shown = ", ".join(written_parts[:5]) + (
                        f" and {len(written_parts) - 5} more" if len(written_parts) > 5 else ""
                    )
                    bits.append(f"{len(written_parts)} partition(s) written ({shown})")
                if removed_parts:
                    shown_r = ", ".join(removed_parts[:5]) + (
                        f" and {len(removed_parts) - 5} more" if len(removed_parts) > 5 else ""
                    )
                    bits.append(f"{len(removed_parts)} partition(s) dropped ({shown_r})")
                log_fn(f"exuvia: {', '.join(bits)}; {len(m.files)} file(s), {m.rows} rows\n")
            schema = w.schema([f["file"] for f in m.files]) or ((prev or {}).get("schema") if version else []) or []
            fields = {
                "artifact_id": m.logical_id, "artifact_path": None, "kind": "table", "rows": m.rows,
                "schema": schema, "partition_by": column, "unique_key": unique_key,
            }
        stats = {
            "retracted_rows": done.retracted_rows,
            "changed_partitions": list(done.changed_partitions),
            "removed_partitions": list(done.removed_partitions),
            "changed": True,
        }
        return fields, (m.partitions, m.files), stats

    def _commit_partitions(
        self,
        run_id: str,
        name: str,
        key: str,
        prev: dict[str, Any] | None,
        staged: str | None,
        full_refresh: bool,
        *,
        retract: list[dict[str, Any]] | None = None,
        drop_partitions: list[str] | None = None,
    ) -> dict[str, Any]:
        """Commit the rows a partitioned node's run returned (the Parquet file
        ``staged``; None for none) on top of its current output ``prev``:
        write the changed partitions' chunks, drop any partitions named in
        ``drop_partitions``, compact, upload, and record the new version with
        the run. Returns the run's output fields. Raises PartitionError for
        rows that can't be committed. Blocking."""
        fields, manifest, _ = self._prepare_partitions(
            run_id, name, key, prev, staged, full_refresh, retract=retract, drop_partitions=drop_partitions
        )
        if manifest is not None:
            fields["version"] = self.store.record_manifest(
                name, key, manifest, run_id,
                **{k: v for k, v in fields.items() if k != "version"}, finished_at=time.time(),
            )
        return fields

    def _manifest_s3_key(self, rel: str) -> str | None:
        key = artifact_key(self.project.root.name, rel)
        if key is None:
            return None
        if key.endswith(".manifest.json"):
            return key
        if key.endswith(".zip"):
            return key[:-4] + ".manifest.json"
        return None

    def _part_key(self, node: str, entry: dict[str, Any]) -> str | None:
        if isinstance(entry.get("key"), str) and entry["key"]:
            return entry["key"]
        fname = entry.get("file")
        if isinstance(fname, str) and fname and "/" not in fname:
            return f"{self.project.root.name}/{node}/parts/{fname}"
        return None

    def _part_local_path(self, node: str, entry: dict[str, Any]) -> Path | None:
        fname = entry.get("file")
        if not isinstance(fname, str) or not fname or "/" in fname or "\\" in fname or fname in (".", ".."):
            return None
        return self.project.state_dir / "artifacts" / node / "parts" / fname

    def _multi_manifest(self, rel: str | None) -> dict[str, Any] | None:
        """Manifest of independently stored parts for a multi-output run
        (native ``.manifest.json`` or uploaded ``.zip``), from local disk,
        the memory cache, local store records, or S3. None for legacy
        single-ZIP outputs without a manifest."""
        if not rel or not (is_manifest(rel) or rel.endswith(".zip")):
            return None
        if is_manifest(rel):
            local = Path(rel) if Path(rel).is_absolute() else self.project.root / rel
            if local.is_file():
                try:
                    return read_manifest(local)
                except (OSError, ValueError):
                    pass
        pid = self.project.root.name
        cache_key = f"manifest:{rel}"
        cached = memory_cache().get(pid, cache_key)
        if cached is not None:
            try:
                data = json.loads(cached)
                if isinstance(data, dict) and isinstance(data.get("parts"), list):
                    return data
            except ValueError:
                pass
        from_db = self.store.stored_manifest(rel)
        if from_db is not None and isinstance(from_db.get("parts"), list):
            memory_cache().put(pid, cache_key, json.dumps(from_db, separators=(",", ":")).encode("utf-8"))
            return from_db
        store = artifact_store()
        mkey = self._manifest_s3_key(rel)
        if store is None or mkey is None:
            return None
        try:
            raw = store.get_bytes(mkey, max_bytes=MEMORY_CACHE_ENTRY_MAX, verify_hash=is_manifest(rel))
        except Exception:  # noqa: BLE001 - fall back to legacy zip download
            return None
        if raw is None:
            return None
        try:
            parsed = json.loads(raw)
        except ValueError:
            return None
        if not isinstance(parsed, dict) or not isinstance(parsed.get("parts"), list):
            return None
        memory_cache().put(pid, cache_key, raw)
        return parsed

    @staticmethod
    def _manifest_part(manifest: dict[str, Any] | None, part: str) -> dict[str, Any] | None:
        if not manifest:
            return None
        for entry in manifest.get("parts") or ():
            if isinstance(entry, dict) and entry.get("name") == part:
                return entry
        return None

    def _ensure_manifest_parts(self, rel: str, local_manifest: Path) -> bool:
        """Ensure every part referenced by ``local_manifest`` exists under
        ``.exuvia/artifacts/<node>/parts/``, downloading any missing ones from S3."""
        try:
            manifest = read_manifest(local_manifest)
        except (OSError, ValueError):
            return False
        store = artifact_store()
        node = local_manifest.parent.name
        ok = True
        for entry in manifest["parts"]:
            dest = manifest_part_path(local_manifest, entry)
            if dest.is_file():
                if artifact_store() is not None:
                    with suppress(OSError):
                        os.utime(dest)
                continue
            pkey = self._part_key(node, entry)
            if store is None or pkey is None or not store.fetch(pkey, dest):
                ok = False
        return ok

    def part_file(self, run: dict[str, Any], part: str) -> tuple[Path, str] | None:
        """The local file of one part of a run with several outputs, and its
        kind (``table`` or ``json``); None when the run has no such part.

        Native manifest multi-outputs read parts directly from
        ``.exuvia/artifacts/<node>/parts/<sha>.<ext>`` (fetching only that part
        from S3 when absent locally). Legacy ``.zip`` runs extract the part
        into ``.exuvia/parts/<node>/<artifact_id>/``. Blocking."""
        if run.get("kind") != "multi" or not PART_NAME.match(part or ""):
            return None
        kind = dict((p["name"], p["kind"]) for p in output_parts(run.get("schema"))).get(part)
        if kind is None:
            return None
        rel = run.get("artifact_path")
        node = run["node"]
        if rel and is_manifest(rel):
            entry = self._manifest_part(self._multi_manifest(rel), part)
            if entry is None:
                return None
            local_part = self._part_local_path(node, entry)
            if local_part is None:
                return None
            if local_part.is_file():
                if artifact_store() is not None:
                    with suppress(OSError):
                        os.utime(local_part)
                return local_part, kind
            store = artifact_store()
            pkey = self._part_key(node, entry)
            if store is not None and pkey is not None:
                try:
                    if store.fetch(pkey, local_part):
                        return local_part, kind
                except Exception as e:  # noqa: BLE001 - caller reports missing part
                    print(f"exuvia: could not download part {part} of {rel}: {e}", file=sys.stderr)
            return None

        # Legacy .zip multi-output fallback.
        member = f"{part}.{PART_EXT[kind]}"
        local = self.project.state_dir / "parts" / node / run["artifact_id"] / member
        if local.is_file():
            return local, kind
        local_zip = (Path(rel) if Path(rel).is_absolute() else self.project.root / rel) if rel else None
        if local_zip is None or not local_zip.is_file():
            store = artifact_store()
            entry = self._manifest_part(self._multi_manifest(rel), part) if store is not None else None
            pkey = self._part_key(node, entry) if entry is not None else None
            if store is not None and pkey is not None:
                try:
                    if store.fetch(pkey, local):
                        return local, kind
                except Exception as e:  # noqa: BLE001 - fall back to zip download if part fetch failed
                    print(f"exuvia: could not download part {part} of {rel}: {e}", file=sys.stderr)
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

    def part_source(
        self, run: dict[str, Any], part: str, *, allow_direct_s3: bool = False
    ) -> tuple[str, str, bool] | None:
        """``(path_or_remote_uri, kind, is_remote)`` for one part of a
        multi-output run. Uses a direct remote URI for table parts when
        ``allow_direct_s3`` is on, the part is not cached locally, and a part
        manifest exists."""
        if run.get("kind") != "multi" or not PART_NAME.match(part or ""):
            return None
        kind = dict((p["name"], p["kind"]) for p in output_parts(run.get("schema"))).get(part)
        if kind is None:
            return None
        rel = run.get("artifact_path")
        node = run["node"]
        if rel and is_manifest(rel):
            entry = self._manifest_part(self._multi_manifest(rel), part)
            if entry is None:
                return None
            local_part = self._part_local_path(node, entry)
            if local_part is not None and local_part.is_file():
                if artifact_store() is not None:
                    with suppress(OSError):
                        os.utime(local_part)
                return str(local_part), kind, False
            if allow_direct_s3 and kind == "table":
                store = artifact_store()
                pkey = self._part_key(node, entry)
                if store is not None and pkey is not None and rel in self.store.stored_paths():
                    return store.duckdb_read_uri(pkey), kind, True
            found = self.part_file(run, part)
            return (str(found[0]), found[1], False) if found else None

        member = f"{part}.{PART_EXT[kind]}"
        local = self.project.state_dir / "parts" / node / run["artifact_id"] / member
        if local.is_file():
            return str(local), kind, False
        if allow_direct_s3 and kind == "table":
            store = artifact_store()
            entry = self._manifest_part(self._multi_manifest(rel), part) if store is not None else None
            pkey = self._part_key(node, entry) if entry is not None else None
            if store is not None and pkey is not None:
                return store.duckdb_read_uri(pkey), kind, True
        found = self.part_file(run, part)
        return (str(found[0]), found[1], False) if found else None

    def _fetch_cached_bytes(self, cache_key: str, s3_key: str | None) -> bytes | None:
        pid = self.project.root.name
        cached = memory_cache().get(pid, cache_key)
        if cached is not None:
            return cached
        store = artifact_store()
        if store is None or s3_key is None:
            return None
        try:
            data = store.get_bytes(s3_key, max_bytes=MEMORY_CACHE_ENTRY_MAX, verify_hash=True)
        except Exception:  # noqa: BLE001 - fall back to full download
            return None
        if data is not None:
            memory_cache().put(pid, cache_key, data)
        return data

    def _read_json_bytes(self, rel: str, *, part: str | None = None, run: dict[str, Any] | None = None) -> bytes | None:
        """Read a JSON output (or JSON part of a multi-output run) from local
        disk, the byte-limited memory cache, or S3 in a single digest-checked
        GET without staging to local disk."""
        pid = self.project.root.name
        if part is not None and run is not None:
            node = run["node"]
            if is_manifest(rel):
                entry = self._manifest_part(self._multi_manifest(rel), part)
                if entry is None:
                    return None
                local_part = self._part_local_path(node, entry)
                if local_part is not None and local_part.is_file():
                    if artifact_store() is not None:
                        with suppress(OSError):
                            os.utime(local_part)
                    return local_part.read_bytes()
                pkey = self._part_key(node, entry)
                if pkey is not None:
                    data = self._fetch_cached_bytes(pkey, pkey)
                    if data is not None:
                        return data
                found = self.part_file(run, part)
                return found[0].read_bytes() if found else None

            member = f"{part}.json"
            local_part = self.project.state_dir / "parts" / node / run["artifact_id"] / member
            if local_part.is_file():
                return local_part.read_bytes()
            local_zip = Path(rel) if Path(rel).is_absolute() else self.project.root / rel
            if local_zip.is_file():
                found = self.part_file(run, part)
                return found[0].read_bytes() if found else None
            entry = self._manifest_part(self._multi_manifest(rel), part) if artifact_store() is not None else None
            pkey = self._part_key(node, entry) if entry is not None else None
            if pkey is not None:
                data = self._fetch_cached_bytes(pkey, pkey)
                if data is not None:
                    return data
            found = self.part_file(run, part)
            return found[0].read_bytes() if found else None

        local = Path(rel) if Path(rel).is_absolute() else self.project.root / rel
        if local.is_file():
            if artifact_store() is not None:
                with suppress(OSError):
                    os.utime(local)
            return local.read_bytes()
        data = self._fetch_cached_bytes(rel, artifact_key(pid, rel) if artifact_store() is not None else None)
        if data is not None:
            return data
        path = self._local_file(rel)
        return Path(path).read_bytes() if path and Path(path).is_file() else None

    # -- remote artifact store (see artifacts.py) ------------------------------
    def _download(self, rel: str, local: Path) -> None:
        store = artifact_store()
        key = artifact_key(self.project.root.name, rel)
        if store is None or key is None:
            return
        try:
            if is_manifest(rel):
                if not store.fetch(key, local):
                    print(f"exuvia: output {rel} is not in {store.describe()}", file=sys.stderr)
                    return
                if not self._ensure_manifest_parts(rel, local):
                    with suppress(OSError):
                        local.unlink(missing_ok=True)
                return
            if rel.endswith(".zip"):
                manifest = self._multi_manifest(rel)
                if manifest is not None and self._download_multi_zip(rel, manifest, local, store):
                    return
            if not store.fetch(key, local):
                print(f"exuvia: output {rel} is not in {store.describe()}", file=sys.stderr)
        except Exception as e:  # noqa: BLE001 - the read that needed it reports the missing file
            print(f"exuvia: could not download {rel} from {store.describe()}: {e}", file=sys.stderr)

    def _download_multi_zip(self, rel: str, manifest: dict[str, Any], dest: Path, store: Any) -> bool:
        """Reconstruct a legacy multi-output ``.zip`` locally from its parts in S3."""
        parts = manifest.get("parts") or []
        if not parts:
            return False
        node = dest.parent.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="exuvia-reassemble-", dir=dest.parent) as tmp_dir:
            tmp_root = Path(tmp_dir)
            tmp_zip = tmp_root / "out.zip"
            with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_STORED) as z:
                for entry in parts:
                    name, kind = entry.get("name"), entry.get("kind")
                    pkey = self._part_key(node, entry)
                    if not name or kind not in PART_EXT or not pkey:
                        return False
                    part_tmp = tmp_root / f"{name}.{PART_EXT[kind]}"
                    if not store.fetch(pkey, part_tmp):
                        return False
                    info = zipfile.ZipInfo(f"{name}.{PART_EXT[kind]}", date_time=_ZIP_EPOCH)
                    info.compress_type = zipfile.ZIP_STORED
                    info.external_attr = 0o644 << 16
                    with open(part_tmp, "rb") as src, z.open(info, "w") as dst:
                        shutil.copyfileobj(src, dst)
            with open(tmp_zip, "rb") as f:
                got = hashlib.file_digest(f, "sha256").hexdigest()[:16]
            want = manifest.get("artifact_id") or dest.stem
            if want and len(want) == 16 and got != want:
                raise RuntimeError(f"reassembled {rel} hashed to {got}, expected {want}")
            os.replace(tmp_zip, dest)
        return True

    def _upload_manifest(self, rel: str, local: Path, store: Any) -> tuple[int, dict[str, Any]]:
        """Upload each content-addressed part of a manifest multi-output plus
        the manifest JSON itself (no zip packing or unpacking)."""
        pid = self.project.root.name
        node = local.parent.name
        raw = local.read_bytes()
        manifest = read_manifest(local)
        parts_out: list[dict[str, Any]] = []
        total_bytes = len(raw)
        uploaded_files: set[str] = set()
        for entry in manifest["parts"]:
            src = manifest_part_path(local, entry)
            fname = str(entry["file"])
            pkey = f"{pid}/{node}/parts/{fname}"
            size = src.stat().st_size
            if fname not in uploaded_files:
                store.put(pkey, src)
                uploaded_files.add(fname)
                total_bytes += size
            parts_out.append({**entry, "key": pkey, "bytes": size})
        mkey = artifact_key(pid, rel)
        assert mkey is not None
        store.put_bytes(mkey, raw)
        memory_cache().put(pid, f"manifest:{rel}", raw)
        return total_bytes, {"version": manifest.get("version", 1), "parts": parts_out}

    def _upload_legacy_zip(self, rel: str, local: Path, store: Any) -> tuple[int, dict[str, Any]]:
        """Upload a legacy ``.zip`` multi-output as independent parts + manifest."""
        pid = self.project.root.name
        node = local.parent.name
        aid = local.stem
        parts_list: list[dict[str, Any]] = []
        total_bytes = 0
        with tempfile.TemporaryDirectory(prefix="exuvia-up-", dir=local.parent) as tmp_dir:
            tmp_root = Path(tmp_dir)
            with zipfile.ZipFile(local) as z:
                for member in z.namelist():
                    part, kind = _member_part(member)
                    ext = PART_EXT[kind]
                    part_tmp = tmp_root / member
                    digest = hashlib.sha256()
                    size = 0
                    with z.open(member) as src, open(part_tmp, "wb") as dst:
                        while chunk := src.read(1024 * 1024):
                            digest.update(chunk)
                            dst.write(chunk)
                            size += len(chunk)
                    part_sha = digest.hexdigest()[:16]
                    part_key = f"{pid}/{node}/parts/{part_sha}.{ext}"
                    store.put(part_key, part_tmp)
                    part_tmp.unlink(missing_ok=True)
                    total_bytes += size
                    parts_list.append({
                        "name": part,
                        "kind": kind,
                        "file": f"{part_sha}.{ext}",
                        "key": part_key,
                        "sha256": part_sha,
                        "bytes": size,
                    })
        manifest = {"version": 1, "artifact_id": aid, "parts": parts_list}
        raw_manifest = json.dumps(manifest, separators=(",", ":")).encode("utf-8")
        mkey = self._manifest_s3_key(rel)
        assert mkey is not None
        store.put_bytes(mkey, raw_manifest)
        memory_cache().put(pid, f"manifest:{rel}", raw_manifest)
        return total_bytes, manifest

    def _upload(self, rel: str | None) -> bool:
        """Copy one output to the remote store. On failure it stays local only
        and the failure is recorded so Storage surfaces it and cache eviction
        never drops the only copy."""
        store = artifact_store()
        if store is None or not rel:
            return False
        key = artifact_key(self.project.root.name, rel)
        local = self.project.root / rel
        if key is None or not local.is_file():
            return False
        try:
            if is_manifest(rel):
                size, manifest = self._upload_manifest(rel, local, store)
                self.store.mark_stored(rel, size=size, manifest=manifest)
            elif rel.endswith(".zip"):
                size, manifest = self._upload_legacy_zip(rel, local, store)
                self.store.mark_stored(rel, size=size, manifest=manifest)
            else:
                size = local.stat().st_size
                store.put(key, local)
                self.store.mark_stored(rel, size=size)
        except Exception as e:  # noqa: BLE001 - the output stays local; False says it was not stored
            print(f"exuvia: could not upload {rel} to {store.describe()}: {e}", file=sys.stderr)
            self.store.record_upload_failure(rel, str(e))
            return False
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

    def _evictable_stored_paths(self) -> set[str]:
        """Every project-relative artifact path safely stored in S3, including
        individual part files referenced by stored multi-output manifests,
        minus any part file still referenced by a local-only manifest."""
        recs = self.store.stored_records()
        paths = set(recs)
        for rel, rec in recs.items():
            paths.update(manifest_part_rels(rel, rec.get("manifest")))
        protected: set[str] = set()
        for rel in self.store.unstored_outputs():
            if not is_manifest(rel):
                continue
            local = self.project.root / rel
            if not local.is_file():
                continue
            with suppress(OSError, ValueError):
                protected.update(manifest_part_rels(rel, read_manifest(local)))
        return paths - protected

    def _sweep_staged_zips(self, *, now: float | None = None) -> tuple[int, int]:
        zips = self.project.state_dir / "staging" / "zips"
        if not zips.is_dir():
            return 0, 0
        now = time.time() if now is None else now
        files = freed = 0
        for p in zips.iterdir():
            try:
                st = p.stat()
            except OSError:
                continue
            if not p.is_file() or st.st_mtime >= now - CACHE_GRACE_S:
                continue
            try:
                p.unlink()
            except OSError:
                continue
            files += 1
            freed += st.st_size
        return files, freed

    def trim_cache(self) -> tuple[int, int]:
        """Sweep uploaded local copies of outputs past ``CACHE_GRACE_S``
        (artifacts.trim_cache), stale staged download zips, and orphaned upload
        temps. Never runs without a remote store and never deletes local-only or
        failed uploads. (files, bytes) deleted. Blocking."""
        if artifact_store() is None:
            return 0, 0
        from . import folders as _folders

        deleted, freed = trim_cache(self.project.root, self._evictable_stored_paths(), 0)
        z_deleted, z_freed = self._sweep_staged_zips()
        t_deleted, t_freed = _folders.sweep_temps(self, max_age_s=3600.0)
        if deleted:
            outputs.invalidate_project(self.project.root.name)
        return deleted + z_deleted + t_deleted, freed + z_freed + t_freed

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
        from .retention import OutputExpiredError

        if run_id:
            ls = self.store.run(run_id)
            if ls is None or ls["node"] != name or ls["status"] != "success":
                return None
            if ls.get("expired_at") is not None:
                raise OutputExpiredError(f"output for {name} (run {run_id}) has expired")
            return ls
        if name in self.graph.nodes:
            return self.store.last_success(
                name, self.node_params(name, self.resolve_params(params))[1], include_log=False
            )
        return None

    def _partitioned_read(
        self,
        ls: dict[str, Any],
        partitions: tuple[str | None, str | None] | None,
        *,
        s3_cfg: dict[str, Any] | None = None,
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
                con = outputs.reader()
                return con, None, total, meta
            srcs, any_remote = self.table_sources(ls)
            cfg = (s3_cfg if s3_cfg is not None else outputs.s3_query_config()) if any_remote else None
            con = outputs.reader(s3_cfg=cfg) if cfg is not None else outputs.reader()
            try:
                return con, con.read_parquet(srcs, union_by_name=True).limit(0), total, meta
            except BaseException:
                con.close()
                raise
        srcs, any_remote = self.table_sources(ls, lo, hi)
        cfg = (s3_cfg if s3_cfg is not None else outputs.s3_query_config()) if any_remote else None
        con = outputs.reader(s3_cfg=cfg) if cfg is not None else outputs.reader()
        try:
            rel = con.read_parquet(srcs, union_by_name=True)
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
        if self.is_partitioned(ls):
            if part is not None:
                raise KeyError(f"{name} has a single output, not several: leave out part")
            for attempt in range(2):
                s3_cfg = outputs.s3_query_config()
                con = None
                try:
                    read = self._partitioned_read(ls, partitions, s3_cfg=s3_cfg)
                    assert read is not None
                    con, rel, total, extra = read
                    if rel is None:
                        return {
                            "kind": "table",
                            "columns": list(ls.get("schema") or []),
                            "rows": [],
                            "total": total,
                            **meta,
                            **extra,
                        }
                    rel = rel.limit(int(limit), int(offset))
                    return {"kind": "table", **outputs.json_table(rel, raw), "total": total, **meta, **extra}
                except Exception as e:
                    if not attempt and outputs.refresh_s3_credentials(e, s3_cfg):
                        outputs.reset_readers()
                        continue
                    raise
                finally:
                    if con is not None:
                        con.close()
        is_remote = False
        path: str | None = None
        if kind == "multi":
            parts = output_parts(ls.get("schema"))
            meta["parts"] = parts
            if part is None:
                return {"kind": "multi", **meta}
            part_kind = dict((p["name"], p["kind"]) for p in parts).get(part)
            if part_kind is None:
                raise KeyError(f"{name} has no output {part!r} (it has {', '.join(p['name'] for p in parts)})")
            meta["part"] = part
            total = next((p["rows"] for p in parts if p["name"] == part), None)
            kind = part_kind
            if kind == "json":
                data = self._read_json_bytes(ls.get("artifact_path") or "", part=part, run=ls)
                if data is None:
                    raise KeyError(f"{name} has no output {part!r} (it has {', '.join(p['name'] for p in parts)})")
                return {"kind": "json", "value": finite(json.loads(data.decode("utf-8"))), **meta}
            found_s = self.part_source(ls, part, allow_direct_s3=direct_read_enabled() and outputs.httpfs_available())
            if found_s is None:
                raise KeyError(f"{name} has no output {part!r} (it has {', '.join(p['name'] for p in parts)})")
            path, kind, is_remote = found_s
        elif part is not None:
            raise KeyError(f"{name} has a single output, not several: leave out part")
        elif kind not in ("table", "json"):
            return {"kind": "none", "value": None, **meta}  # incl. a retired pickle output: never read
        elif kind == "json":
            rel_path = ls.get("artifact_path") or ""
            data = self._read_json_bytes(rel_path) if rel_path else None
            if data is None:
                raise FileNotFoundError(rel_path)
            return {"kind": "json", "value": finite(json.loads(data.decode("utf-8"))), **meta}
        else:
            rel_path = ls.get("artifact_path")
            if rel_path:
                path, is_remote = self.parquet_source(rel_path)
        if kind == "table" and path:
            for attempt in range(2):
                s3_cfg = outputs.s3_query_config() if is_remote else None
                con = outputs.reader(s3_cfg=s3_cfg) if s3_cfg is not None else outputs.reader()
                try:
                    rel = con.sql(f"select * from read_parquet(?) limit {int(limit)} offset {int(offset)}", params=[path])
                    return {"kind": "table", **outputs.json_table(rel, raw), "total": total, **meta}
                except Exception as e:
                    if not attempt and outputs.refresh_s3_credentials(e, s3_cfg):
                        outputs.reset_readers()
                        continue
                    raise
                finally:
                    con.close()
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
        if self.is_partitioned(ls):
            if part is not None:
                return None  # preview raises KeyError
            for attempt in range(2):
                s3_cfg = outputs.s3_query_config()
                con = None
                try:
                    read = self._partitioned_read(ls, partitions, s3_cfg=s3_cfg)
                    assert read is not None
                    con, rel, total, extra = read
                    if rel is None:
                        con.close()
                        return None  # nothing to stream: preview answers
                    if limit is not None or offset:
                        rel = rel.limit(_ALL_ROWS if limit is None else int(limit), int(offset))
                    meta = {
                        "kind": "table", "total": total, "run_id": ls["id"], "run_params": ls.get("params") or {},
                        "finished_at": ls.get("finished_at"), **extra,
                    }
                    return ArrowStream(rel, meta, owner=con)
                except Exception as e:
                    if con is not None:
                        con.close()
                    if not attempt and outputs.refresh_s3_credentials(e, s3_cfg):
                        outputs.reset_readers()
                        continue
                    raise
                except BaseException:
                    if con is not None:
                        con.close()
                    raise
        is_remote = False
        if ls["kind"] == "multi" and part is not None:
            found_s = self.part_source(ls, part, allow_direct_s3=direct_read_enabled() and outputs.httpfs_available())
            if found_s is None or found_s[1] != "table":
                return None
            path, _, is_remote = found_s
            total = next((p["rows"] for p in output_parts(ls.get("schema")) if p["name"] == part), None)
            extra["part"] = part
        elif ls["kind"] == "table" and part is None:
            rel_path = ls.get("artifact_path")
            if not rel_path:
                return None
            path, is_remote = self.parquet_source(rel_path)
        else:
            return None
        for attempt in range(2):
            s3_cfg = outputs.s3_query_config() if is_remote else None
            con = outputs.reader(s3_cfg=s3_cfg) if s3_cfg is not None else outputs.reader()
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
            except Exception as e:
                con.close()
                if not attempt and outputs.refresh_s3_credentials(e, s3_cfg):
                    outputs.reset_readers()
                    continue
                raise
            except BaseException:
                con.close()
                raise
        raise AssertionError("unreachable")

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
        successful run produced it. Raises OutputExpiredError when all runs
        referencing ``artifact_id`` have expired. Blocking: call it off the event loop."""
        from .retention import OutputExpiredError

        run = self.store.run_with_artifact(node, artifact_id)
        if run is not None and run.get("expired_at") is not None:
            raise OutputExpiredError(f"output {artifact_id} of {node} (run {run['id']}) has expired")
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
        if run["kind"] == "multi" and is_manifest(path):
            zip_dest = self.project.state_dir / "staging" / "zips" / f"{node}-{artifact_id}.zip"
            if zip_dest.is_file():
                with suppress(OSError):
                    os.utime(zip_dest, None)
            else:
                try:
                    pack_manifest_zip(path, zip_dest)
                except FileNotFoundError:
                    return None
            return zip_dest, "multi"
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
        """outputs.outputs_db for this project: a standalone locked DuckDB
        sandbox with every table output (or only ``only``'s) as a view."""
        return outputs.outputs_db(self, params, only)

    def _pooled_cursor(
        self,
        params: dict[str, Any] | None,
        *,
        only: list[str] | None = None,
        pinned: dict[str, dict[str, Any]] | None = None,
        until: float | None = None,
        scope: str = "project",
        post_id: str | None = None,
        spatial: bool = False,
        include_history: bool = True,
    ) -> tuple[Any, tuple[Any, ...], dict[str, Any] | None]:
        """A fresh cursor on a bounded, reused locked DuckDB database for
        this exact project, view scope, parameters and output versions."""
        resolved = self.resolve_params(params)
        s3_cfg = outputs.s3_query_config()
        pid = self.project.root.name
        only_key = tuple(sorted(only)) if only is not None else None
        params_key = json.dumps(resolved, sort_keys=True, default=str)
        pool_key = (
            "ws", pid, id(self), scope, only_key, params_key, post_id, s3_cfg is not None, spatial, include_history
        )
        stamp = (id(self), self.bus.version, direct_read_enabled())
        creds_fp = s3_cfg["fingerprint"] if s3_cfg is not None else None

        def build() -> tuple[Any, str]:
            con = outputs.outputs_db(
                self, resolved, only=only, pinned=pinned, until=until, s3_cfg=s3_cfg, spatial=spatial,
                include_history=include_history,
            )
            return con, ""

        cur, _ = outputs.outputs_pool().open(
            pool_key,
            stamp=stamp,
            creds_fp=creds_fp,
            fingerprint_fn=lambda: outputs.outputs_fingerprint(
                self, resolved, only=only, pinned=pinned, until=until, include_history=include_history
            ),
            build_fn=build,
            projects=frozenset({pid}),
        )
        return cur, pool_key, s3_cfg

    def _run_pooled_json(
        self,
        sql: str,
        limit: int,
        offset: int,
        raw: bool,
        explain: outputs.Explain | None,
        params: dict[str, Any] | None,
        *,
        only: list[str] | None = None,
        pinned: dict[str, dict[str, Any]] | None = None,
        until: float | None = None,
        scope: str = "project",
        post_id: str | None = None,
        include_history: bool = True,
    ) -> dict[str, Any]:
        spatial = outputs.sql_needs_spatial(sql)
        for attempt in range(2):
            cur, pool_key, s3_cfg = self._pooled_cursor(
                params, only=only, pinned=pinned, until=until, scope=scope, post_id=post_id, spatial=spatial,
                include_history=include_history,
            )
            try:
                cur.execute("begin transaction read only")
                outputs.check_read_only_sql(cur, sql)
                return outputs.query_json(cur, sql, limit, offset, raw=raw, explain=explain)
            except Exception as e:
                if not attempt and outputs.refresh_s3_credentials(e, s3_cfg):
                    outputs.outputs_pool().invalidate(pool_key)
                    continue
                raise
            finally:
                cur.close()
        raise AssertionError("unreachable")

    def _run_pooled_arrow(
        self,
        sql: str,
        limit: int | None,
        offset: int,
        explain: outputs.Explain | None,
        params: dict[str, Any] | None,
        *,
        only: list[str] | None = None,
        pinned: dict[str, dict[str, Any]] | None = None,
        until: float | None = None,
        scope: str = "project",
        post_id: str | None = None,
        include_history: bool = True,
    ) -> ArrowStream:
        spatial = outputs.sql_needs_spatial(sql)
        for attempt in range(2):
            cur, pool_key, s3_cfg = self._pooled_cursor(
                params, only=only, pinned=pinned, until=until, scope=scope, post_id=post_id, spatial=spatial,
                include_history=include_history,
            )
            try:
                cur.execute("begin transaction read only")
                outputs.check_read_only_sql(cur, sql)
                return outputs.query_arrow(cur, sql, limit, offset, explain=explain)
            except Exception as e:
                cur.close()
                if not attempt and outputs.refresh_s3_credentials(e, s3_cfg):
                    outputs.outputs_pool().invalidate(pool_key)
                    continue
                raise
        raise AssertionError("unreachable")

    def sql_tables(self, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """``sqlcatalog.tables`` of the outputs ``query`` reads for
        ``params``: what the SQL editors complete. Kept until the next
        change the event bus counts (a run, an edit), as the editors ask
        again each time they start completing."""
        key = (self.bus.version, json.dumps(self.resolve_params(params), sort_keys=True, default=str))
        with self._sql_tables_lock:
            if self._sql_tables is not None and self._sql_tables[0] == key:
                return self._sql_tables[1]
        cur, _, _ = self._pooled_cursor(params)
        try:
            found = sqlcatalog.tables(cur)
        finally:
            cur.close()
        with self._sql_tables_lock:
            self._sql_tables = (key, found)
        return found

    def add_output_views(
        self,
        con: Any,
        params: dict[str, Any] | None,
        only: list[str] | None = None,
        catalog: str | None = None,
        *,
        allow_direct_s3: bool = False,
    ) -> list[str]:
        """outputs.add_output_views for this project."""
        return outputs.add_output_views(self, con, params, only, catalog, allow_direct_s3=allow_direct_s3)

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

    def view_query(
        self,
        view: str,
        sql: str,
        limit: int = 500,
        params: dict[str, Any] | None = None,
        *,
        only_reads: list[str] | None = None,
        include_history: bool = True,
    ) -> dict[str, Any]:
        """``query`` for a view: only the nodes in its ``reads`` exist."""
        reads = self._view_reads(view) if only_reads is None else list(only_reads)
        return self._run_pooled_json(
            sql, limit, 0, False, None, params, only=reads,
            scope="view" if include_history else "app_view",
            include_history=include_history,
        )

    def view_query_arrow(
        self,
        view: str,
        sql: str,
        limit: int | None = None,
        params: dict[str, Any] | None = None,
        *,
        only_reads: list[str] | None = None,
        include_history: bool = True,
    ) -> ArrowStream:
        reads = self._view_reads(view) if only_reads is None else list(only_reads)
        return self._run_pooled_arrow(
            sql, limit, 0, None, params, only=reads,
            scope="view" if include_history else "app_view",
            include_history=include_history,
        )

    def post_query(self, post_id: str, sql: str, limit: int = 500) -> dict[str, Any]:
        """``view_query`` for a timeline post's view: the nodes it reads, each
        at the run the post pinned, and their history up to the post."""
        runs, at = timeline.pinned_runs(self, post_id)
        snap = timeline.view_snapshot(self, post_id)
        reads = [n for n in snap["reads"] if n in self.graph.nodes]
        return self._run_pooled_json(
            sql, limit, 0, False, None, snap["params"], only=reads, pinned=runs, until=at, scope="post", post_id=post_id
        )

    def post_query_arrow(self, post_id: str, sql: str, limit: int | None = None) -> ArrowStream:
        runs, at = timeline.pinned_runs(self, post_id)
        snap = timeline.view_snapshot(self, post_id)
        reads = [n for n in snap["reads"] if n in self.graph.nodes]
        return self._run_pooled_arrow(
            sql, limit, 0, None, snap["params"], only=reads, pinned=runs, until=at, scope="post", post_id=post_id
        )

    def pinned_query(
        self, sql: str, runs: dict[str, dict[str, Any]], until: float, params: dict[str, Any], *, key: str, limit: int
    ) -> dict[str, Any]:
        """``query`` over the outputs of ``runs`` (node -> its run) instead of
        the current ones, and their history up to ``until``: what the agent
        showed in a chat, read again (shown.py). ``key`` names it."""
        return self._run_pooled_json(
            sql, limit, 0, False, None, params, only=list(runs), pinned=runs, until=until, scope="shown", post_id=key
        )

    def pinned_query_arrow(
        self, sql: str, runs: dict[str, dict[str, Any]], until: float, params: dict[str, Any], *, key: str,
        limit: int | None = None,
    ) -> ArrowStream:
        return self._run_pooled_arrow(
            sql, limit, 0, None, params, only=list(runs), pinned=runs, until=until, scope="shown", post_id=key
        )

    def query(
        self, sql: str, limit: int = 500, params: dict[str, Any] | None = None, offset: int = 0, raw: bool = False
    ) -> dict[str, Any]:
        """Ad-hoc DuckDB SQL over node outputs (the views of ``_outputs_db``):
        ``limit`` rows of the result from row ``offset`` on (``raw``: see
        ``outputs.query_json``)."""
        return self._run_pooled_json(sql, limit, offset, raw, self._no_table(params), params)

    def query_arrow(
        self, sql: str, limit: int | None = None, params: dict[str, Any] | None = None, offset: int = 0
    ) -> ArrowStream:
        """``query`` as an Arrow stream: every row unless ``limit`` is given."""
        return self._run_pooled_arrow(sql, limit, offset, self._no_table(params), params)

    def search(
        self,
        name: str,
        q: str,
        *,
        filters: dict[str, Any] | None = None,
        phrase: bool = False,
        limit: int = 20,
        params: dict[str, Any] | None = None,
        run_id: str | None = None,
        snippets: bool = True,
        allowed_doc_ids: set[int] | None = None,
        allowed_columns: set[str] | None = None,
    ) -> dict[str, Any]:
        """Search a node's table output using its declared ``search=...`` index.

        Dispatches transparently to whichever backend the run recorded (``scan``,
        ``parquet``, or ``split`` over local disk or S3/R2/GCS byte ranges).
        """
        from .search_index import (
            ArtifactStoreRangeSource,
            LocalRangeSource,
            SearchConfigError,
            execute_search,
            normalize_search_config,
        )

        ls = self._output_run(name, params, run_id)
        if ls is None:
            raise KeyError(f"{name} has no output yet for these parameters")
        if ls.get("kind") != "table":
            raise SearchConfigError(f"{name}'s output is {ls.get('kind') or 'empty'}, not a searchable table")

        node_obj = self.graph.nodes.get(name)
        search_meta = ls.get("search_index")
        if not isinstance(search_meta, dict):
            if node_obj is not None and node_obj.search:
                search_meta = {
                    "backend": "scan",
                    "rows": int(ls.get("rows") or 0),
                    "rel_path": None,
                    "config": normalize_search_config(node_obj.search),
                }
            else:
                raise SearchConfigError(f"{name} does not declare a search index (add search=... to the node)")

        data_sources, data_remote = self.table_sources(ls)
        if not data_sources:
            return {
                "node": name,
                "run_id": ls["id"],
                "backend": str(search_meta.get("backend") or "scan"),
                "query": q,
                "total_hits": 0,
                "hits": [],
            }

        backend = str(search_meta.get("backend") or "scan")
        rel_path = search_meta.get("rel_path")
        index_parquet_src: str | None = None
        index_parquet_remote = False
        split_source = None

        if rel_path is not None:
            if not isinstance(rel_path, str):
                raise SearchConfigError("invalid search index path")
            from pathlib import PurePosixPath

            rp = PurePosixPath(rel_path)
            art_root = (self.project.state_dir / "artifacts").resolve()
            resolved_sidecar = (self.project.root / rel_path).resolve()
            if (
                not rel_path.startswith(".exuvia/artifacts/")
                or rp.is_absolute()
                or ".." in rp.parts
                or not resolved_sidecar.is_relative_to(art_root)
            ):
                raise PermissionError(f"invalid search index path outside project artifacts: {rel_path!r}")

        if backend == "parquet" and rel_path:
            index_parquet_src, index_parquet_remote = self.parquet_source(rel_path)
        elif backend == "split" and rel_path:
            local = self.project.root / rel_path
            if local.is_file():
                if artifact_store() is not None:
                    with suppress(OSError):
                        os.utime(local)
                split_source = LocalRangeSource(local)
            else:
                store = artifact_store()
                rkey = artifact_key(self.project.root.name, rel_path) if store is not None else None
                if store is not None and rkey is not None and rel_path in self.store.stored_paths():
                    split_source = ArtifactStoreRangeSource(store, rkey)
                else:
                    split_source = LocalRangeSource(Path(self._local_file(rel_path)))

        return execute_search(
            node=name,
            run_id=ls["id"],
            search_meta=search_meta,
            data_sources=data_sources,
            data_remote=data_remote,
            q=q,
            filters=filters,
            phrase=phrase,
            limit=limit,
            snippets=snippets,
            index_parquet_src=index_parquet_src,
            index_parquet_remote=index_parquet_remote,
            split_source=split_source,
            allowed_doc_ids=allowed_doc_ids,
            allowed_columns=allowed_columns,
        )

    def _no_table(self, params: dict[str, Any] | None) -> outputs.Explain:
        """``outputs.no_table`` for a query over this project's outputs."""
        return lambda name: outputs.no_table(self, name, params)
