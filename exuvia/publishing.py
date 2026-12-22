"""Publishing a node's output to a destination table (destinations.py).

After a run of a node with ``publish="<destination>:<table>"`` stores its
output, the control plane writes it to that table:

* A partitioned output sends the partitions whose digest differs from the
  one recorded when they were last published there (``published`` in the
  records database), and drops the partitions it no longer holds that it
  had published (after a full refresh): one commit replaces those
  partitions in the table and leaves every other one alone. Partitions the
  node never published (rows another loader wrote) are never touched.
* Any other table output replaces the whole table, when its id differs
  from the one last published.

A publish that fails is tried twice more; then the run stays a success (its
output is stored, and nothing downstream depends on the destination), the
failure is in its log and the node's publish status, and is reported as a
failed run is (failure webhook, failure email). The next run, or ``POST
/api/nodes/{name}/publish``, sends what is still missing: nothing is sent
twice, since what was published is recorded only once its commit worked.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from typing import TYPE_CHECKING, Any, Callable, Iterator

from . import destinations, envvars
from .partitioned import _ident, _lit, sort_values

if TYPE_CHECKING:
    import pyarrow as pa

# Tries per publish, and the seconds before the second (doubling after).
ATTEMPTS = 3
RETRY_DELAY = 5.0
# Rows per batch handed to a destination.
BATCH_ROWS = 250_000


class PublishMixin:
    """Publishing for a ``Workspace``: uses its ``graph``, ``store``,
    ``project``, ``project_id``, ``_node_locks``, ``_run_rows()``,
    ``manifest_files()``, ``table_files()``, ``is_partitioned()`` and
    ``_notify_failure()``."""

    def destination_for(self, name: str) -> tuple[destinations.Destination, str]:
        """The destination and table node ``name`` publishes to."""
        node = self.graph.nodes[name]  # type: ignore[attr-defined]
        if not node.publish:
            raise destinations.DestinationError(f"{name} publishes nowhere: give it publish=\"<destination>:<table>\"")
        dest, table = destinations.split_target(node.publish)
        env_rows, _secrets = self._run_rows()  # type: ignore[attr-defined]
        spec = destinations.resolve(
            self.project.config, dest, self.project_id, envvars.run_env(env_rows)  # type: ignore[attr-defined]
        )
        return destinations.open_destination(dest, spec), table

    def publish_status(self, name: str) -> dict[str, Any]:
        """Where ``name`` publishes and how its last publish went."""
        node = self.graph.nodes[name]  # type: ignore[attr-defined]
        out: dict[str, Any] = {"node": name, "publish": node.publish}
        if node.publish:
            dest, table = destinations.split_target(node.publish)
            out["table"] = table
            out["destination"] = destinations.describe(self.project.config, dest, self.project_id) or {  # type: ignore[attr-defined]
                "name": dest, "kind": None, "from": None, "error": f"no destination named {dest} is set up",
            }
        rows = self.store.publish_status(name)  # type: ignore[attr-defined]
        for r in rows:
            r["partitions"] = len(self.store.published(name, r["params_key"], r["target"]))  # type: ignore[attr-defined]
        out["status"] = rows
        return out

    async def _publish_after(self, run_id: str, name: str, key: str) -> None:
        """After run ``run_id`` stored ``name``'s output: publish it, when the
        node says where, and refresh any statically published views that read
        this node (data-only refresh without rebuilding JS). The node's lock
        is held by the caller."""
        node = self.graph.nodes[name]  # type: ignore[attr-defined]
        if node.publish:
            with self._publishing_one():
                result = await asyncio.to_thread(self._publish_tries, name, key, run_id, False)
            if not result["ok"]:
                run = self.store.run(run_id)  # type: ignore[attr-defined]
                if run is not None:
                    self._notify_failure(  # type: ignore[attr-defined]
                        run_id, run={**run, "status": "failed", "error": result["error"]}, event="publish.failed"
                    )
        readers = self.graph.readers(name)  # type: ignore[attr-defined]
        for view_name in readers:
            view = self.graph.views.get(view_name)  # type: ignore[attr-defined]
            if not view or not view.publish:
                continue
            with self._publishing_one():
                await asyncio.to_thread(self._refresh_published_view, view_name, view.publish, run_id)

    def _refresh_published_view(self, view_name: str, cfg: dict[str, Any], run_id: str | None) -> None:
        """Data-only refresh of a view's static publish directory after a read node finishes."""
        from pathlib import Path
        from .view_publish import DEFAULT_INLINE_LIMIT, PublishViewError, publish_view

        out = cfg.get("out")
        if not out:
            return
        out_path = Path(out)
        if not out_path.is_absolute():
            out_path = (self.project.root / out_path).resolve()  # type: ignore[attr-defined]
        dist_dir = out_path / "dist" if (out_path / "dist" / "index.html").is_file() else out_path
        if not (dist_dir / "index.html").is_file():
            return  # Not yet built with `exuvia publish-view`; nothing to data-refresh.
        try:
            res = publish_view(
                self,  # type: ignore[arg-type]
                view_name,
                out_path,
                data_only=True,
                server=bool(cfg.get("server")) or (out_path / "dist" / "index.html").is_file(),
                query_mode=str(cfg.get("query_mode") or "auto"),
                origin_url=cfg.get("origin_url"),
                duckdb_url=cfg.get("duckdb_url"),
                public_url=cfg.get("public_url"),
                table_format=str(cfg.get("format") or "auto"),
                inline_limit=int(cfg["inline_limit"]) if "inline_limit" in cfg else DEFAULT_INLINE_LIMIT,
                param_sets=cfg.get("param_sets"),
                all_params=bool(cfg.get("all_params", False)),
                chrome=str(cfg.get("chrome") or "minimal"),
            )
            if run_id:
                self.store.append_log(  # type: ignore[attr-defined]
                    run_id,
                    f"exuvia: refreshed published view {view_name} at {res['dist']} (data-only)\n",
                )
        except (PublishViewError, OSError, ValueError) as e:
            if run_id:
                self.store.append_log(run_id, f"exuvia: view publish refresh for {view_name} failed: {e}\n")  # type: ignore[attr-defined]

    async def publish_now(self, name: str, key: str, *, full: bool = False) -> dict[str, Any]:
        """Publish ``name``'s current output now (``POST /nodes/{name}/publish``),
        under the node's lock. ``full``: forget what was published and send
        the whole output again."""
        lock = self._node_locks.setdefault((name, key), asyncio.Lock())  # type: ignore[attr-defined]
        with self._publishing_one():
            async with lock:
                return await asyncio.to_thread(self._publish_tries, name, key, None, full)

    @contextlib.contextmanager
    def _publishing_one(self) -> Iterator[None]:
        """Count a publish in progress, so the workspace is ``busy`` (and a
        host that stops an idle hub waits) until its commit is in."""
        self._publishing += 1  # type: ignore[attr-defined]
        try:
            yield
        finally:
            self._publishing -= 1  # type: ignore[attr-defined]

    def _publish_tries(self, name: str, key: str, run_id: str | None, full: bool) -> dict[str, Any]:
        """``_publish_once``, tried up to ATTEMPTS times. Blocking."""
        def log(text: str) -> None:
            if run_id:
                self.store.append_log(run_id, text)  # type: ignore[attr-defined]

        try:
            return self._publish_attempts(name, key, run_id, full, log)
        finally:
            # What was published (or why not) is kept state: move the bus
            # version, so a host that saves on a change saves it.
            self.bus.publish({"type": "graph"})  # type: ignore[attr-defined]

    def _publish_attempts(
        self, name: str, key: str, run_id: str | None, full: bool, log: Callable[[str], None]
    ) -> dict[str, Any]:
        node = self.graph.nodes[name]  # type: ignore[attr-defined]
        target = node.publish or ""
        error = ""
        for attempt in range(1, ATTEMPTS + 1):
            try:
                return {"ok": True, **self._publish_once(name, key, run_id, full, log)}
            except Exception as e:  # noqa: BLE001 - any failure of the destination is the publish's, reported below
                error = f"publishing to {target} failed: {type(e).__name__}: {e}"
                full = False  # what a full publish forgot stays forgotten
                if isinstance(e, destinations.DestinationError) or attempt == ATTEMPTS:
                    break
                delay = RETRY_DELAY * 2 ** (attempt - 1)
                log(f"exuvia: {error}; trying again in {delay:g}s\n")
                time.sleep(delay)
        log(f"exuvia: {error}\n")
        run = self.store.last_success(name, key)  # type: ignore[attr-defined]
        self.store.set_publish_status(  # type: ignore[attr-defined]
            name, key, target, run_id=(run or {}).get("id"), artifact_id=(run or {}).get("artifact_id"),
            ok=False, error=error, commit_id=None,
        )
        return {"ok": False, "error": error}

    def _publish_once(
        self, name: str, key: str, run_id: str | None, full: bool, log: Callable[[str], None]
    ) -> dict[str, Any]:
        """Send what ``name``'s current output has that its table lacks.
        Returns {written, dropped, commit_id}. Blocking."""
        node = self.graph.nodes[name]  # type: ignore[attr-defined]
        target = node.publish or ""
        run = self.store.last_success(name, key)  # type: ignore[attr-defined]
        if run is None:
            raise destinations.DestinationError(f"{name} has no output to publish yet")
        if run.get("kind") != "table":
            raise destinations.DestinationError(
                f"{name}'s output is {run.get('kind')}, not one table: only a table can be published"
            )
        partitioned = self.is_partitioned(run)  # type: ignore[attr-defined]
        if key and not partitioned:
            raise destinations.DestinationError(
                f"{name} keeps an output per value of the run parameters it reads (through what is upstream of it), "
                "and one table can't hold them all: partition it (partition_by), so every run fills one history"
            )
        if full:
            self.store.forget_published(name, key, target)  # type: ignore[attr-defined]
        before = self.store.published(name, key, target)  # type: ignore[attr-defined]
        column = run.get("partition_by") if partitioned else None
        if partitioned:
            parts, files = self.store.manifest(name, key, run.get("version"))  # type: ignore[attr-defined]
            changed = sort_values(v for v in parts if before.get(v, ("",))[0] != parts[v][0])
            dropped = sort_values(v for v in before if v not in parts)
            whole = "" in before  # it was published before it was partitioned: replace the whole table
            wrote = {v: parts[v] for v in (parts if whole else changed)}
        else:
            digest = run["artifact_id"]
            same = set(before) == {""} and before[""][0] == digest
            changed, dropped = ([] if same else [""]), [v for v in before if v != ""]
            whole = True
            wrote = {} if same else {"": (digest, run.get("rows") or 0)}
        if not wrote and not dropped:
            log(f"exuvia: {target} already has this output\n")
            self.store.set_publish_status(  # type: ignore[attr-defined]
                name, key, target, run_id=run["id"], artifact_id=run["artifact_id"], ok=True, error=None,
                commit_id=None,
            )
            return {"written": [], "dropped": [], "commit_id": None}
        dest, table = self.destination_for(name)
        files_ = self.table_files(run) if not partitioned or whole else self._files_holding(run, set(changed))  # type: ignore[attr-defined]
        values = None if whole else changed + dropped
        rows = sum(n for _d, n in wrote.values())
        schema, batches = _read(files_, column, None if whole else changed)
        commit_id = dest.publish(table, schema, column, values, batches)
        self.store.record_published(  # type: ignore[attr-defined]
            name, key, target, wrote, list(before) if whole else dropped, commit_id
        )
        self.store.set_publish_status(  # type: ignore[attr-defined]
            name, key, target, run_id=run["id"], artifact_id=run["artifact_id"], ok=True, error=None,
            commit_id=commit_id,
        )
        shown = sort_values(wrote)
        parts = []
        if whole and not partitioned:
            parts.append("the whole table")
        elif shown:
            parts.append(f"{len(shown)} partition(s) ({', '.join(shown[:5])}{' ...' if len(shown) > 5 else ''})")
        if dropped and not whole:
            parts.append(f"dropped {len(dropped)} it no longer holds")
        what = ", ".join(parts)
        log(f"exuvia: published to {target}: {what}, {rows} rows" + (f" (commit {commit_id})" if commit_id else "") + "\n")
        return {"written": sort_values(wrote), "dropped": dropped, "commit_id": commit_id}

    def _files_holding(self, run: dict[str, Any], values: set[str]) -> list[str]:
        """The local files of a partitioned output's chunks that hold any of ``values``."""
        return [
            self._local_file(f["file"])  # type: ignore[attr-defined]
            for f in self.manifest_files(run)  # type: ignore[attr-defined]
            if values & set(f["partitions"])
        ]


def _read(
    files: list[str], column: str | None, values: list[str] | None
) -> tuple["pa.Schema", Iterator["pa.Table"]]:
    """The schema of ``files`` read together (by column name), and their
    rows in batches: all of them, or those whose ``column`` as text is one
    of ``values``."""
    import duckdb
    import pyarrow as pa

    con = duckdb.connect()
    src = f"read_parquet([{', '.join(_lit(f) for f in files)}], union_by_name=true)" if files else None
    if src is None:
        return pa.schema([]), iter(())
    where = ""
    if values is not None:
        con.execute("create temp table _want (v varchar)")
        con.executemany("insert into _want values (?)", [(v,) for v in values])
        where = f" where cast({_ident(column or '')} as varchar) in (select v from _want)"
    schema = con.sql(f"select * from {src} limit 0").to_arrow_table().schema

    def batches() -> Iterator[pa.Table]:
        try:
            reader = con.sql(f"select * from {src}{where}").to_arrow_reader(BATCH_ROWS)
            for batch in reader:
                yield pa.Table.from_batches([batch])
        finally:
            con.close()

    return schema, batches()

