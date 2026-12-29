"""SQL over a project's node outputs: the DuckDB sandbox the workbench's
``/api/query``, a view's queries and the hub's data API run in.

``outputs_db`` builds a connection with every table output as a view and
locks it (``lock_outputs``) so the SQL reads those files and nothing else.
``query_json`` and ``query_arrow`` run one statement on such a connection.
Workspace keeps thin wrappers (``query``, ``query_arrow``, ``_outputs_db``,
``add_output_views``).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sys
import tempfile
import threading
import time as _time
import weakref
from collections import OrderedDict, deque
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from .arrowstream import ArrowStream
from .artifacts import ArtifactStoreError, artifact_store, direct_read_enabled
from .geojson import is_geometry_type, wkb_to_geojson
from .runner import PART_EXT

if TYPE_CHECKING:
    from .workspace import Workspace

HISTORY_VIEW_LIMIT = 400  # parameter sets unioned into a `<node>__runs` view
POOL_MAX_DEFAULT = 16
POOL_REVALIDATE_S = 5.0

# DuckDB catalog and spatial I/O functions that inspect connection secrets,
# cross-connection file caches, or open local/remote files via GDAL: blocked
# from user SQL as defense-in-depth alongside enable_external_access = false.
_FORBIDDEN_FUNCTIONS = frozenset({
    "duckdb_secrets",
    "which_secret",
    "duckdb_secret_types",
    "duckdb_secret_type_parameters",
    "duckdb_external_file_cache",
    "st_read",
    "st_read_meta",
    "st_readosm",
    "st_readshp",
    "shapefile_meta",
})

def sql_needs_spatial(sql: str) -> bool:
    """Whether ``sql`` invokes a DuckDB spatial ``ST_*`` function and needs the
    sandboxed ``spatial`` extension loaded on the query connection."""
    if not sql or "st_" not in sql.lower():
        return False
    import duckdb

    from .sqltokens import tokenize

    try:
        names = [t.name for t in tokenize(sql)]
    except duckdb.Error:
        return False
    return any(n.lower().startswith("st_") and len(n) > 3 for n in names if n)


def outputs_db(
    ws: Workspace,
    params: dict[str, Any] | None,
    only: list[str] | None = None,
    pinned: dict[str, dict[str, Any]] | None = None,
    until: float | None = None,
    *,
    s3_cfg: dict[str, Any] | None = None,
    spatial: bool = False,
    include_history: bool = True,
) -> Any:
    """A DuckDB connection with every table output as a view.

    ``<node>`` is the node's current table for ``params`` (the defaults
    when omitted). ``<node>__runs`` unions its output across every
    parameter set it has run with, adding one ``_<param>`` column per
    parameter — the view to compare runs over time (omitted when
    ``include_history=False``, e.g. for app-scoped readers #739). A node
    with several outputs is a schema instead: ``<node>.<part>`` for each
    table part, and ``<node>.<part>__runs``. Each of those is also a view
    named ``"<node>.<part>"`` (one quoted name, as views and DuckDB's own
    "Did you mean" hint write it), so that form works too.

    The connection runs in the server's process, so it is a sandbox: it
    can read the files behind its views and nothing else, and it is
    locked so the SQL cannot reach any other file (the server's
    environment in ``/proc/self/environ``, another project, exuvia's
    database), the network or an extension (``read_csv``, ``COPY ... TO``,
    ``ATTACH`` of a file, ``INSTALL`` all fail) nor undo the lock. With
    ``only`` it has just those nodes' views (a view's ``reads``), and
    ``read_parquet`` of another node's output fails too.

    ``pinned`` (a timeline post's view, timeline.py) gives the run each node
    shows instead of its current one; a node it leaves out has no view.
    ``until`` ends the ``__runs`` history at that time, so a post's view
    does not see runs that came after it.
    """
    cfg = s3_query_config() if s3_cfg is None else s3_cfg
    con = outputs_connection(s3_cfg=cfg, spatial=spatial)
    try:
        files = add_output_views(
            ws, con, params, only=only, pinned=pinned, until=until, allow_direct_s3=cfg is not None,
            include_history=include_history,
        )
        lock_outputs(con, files)
    except BaseException:
        con.close()
        raise
    return con


def add_output_views(
    ws: Workspace,
    con: Any,
    params: dict[str, Any] | None,
    only: list[str] | None = None,
    catalog: str | None = None,
    pinned: dict[str, dict[str, Any]] | None = None,
    until: float | None = None,
    *,
    allow_direct_s3: bool = False,
    include_history: bool = True,
) -> list[str]:
    """Create ``outputs_db``'s views on ``con``, in the attached
    in-memory database ``catalog`` when given (the data API puts each
    project in a catalog named after it: ``"<project>".<node>``).
    Returns the files (local paths or authorized ``s3://`` URIs) the views
    read, for ``lock_outputs``. Blocking: it may download outputs or read
    remote Parquet footers."""
    import duckdb

    resolved = ws.resolve_params(params)
    names = [n for n in ws.graph.nodes if only is None or n in only]
    # ((schema or None, table), select, a select to try when the first one fails)
    views: list[tuple[tuple[str | None, str], str, str | None]] = []
    # ("<node>.<part>" as one table name, the (schema, table) it shows)
    aliases: list[tuple[str, tuple[str | None, str]]] = []
    files: list[str] = []

    def read(path: str | None, cols: str = "") -> str:
        files.append(path or "")
        return f"select {cols}* from read_parquet({_lit(path)})"

    def read_all(paths: list[str]) -> str:
        files.extend(paths)
        return f"select * from read_parquet([{', '.join(_lit(p) for p in paths)}], union_by_name = true)"

    def table_parts(run: dict[str, Any]) -> list[str]:
        return [p["name"] for p in output_parts(run.get("schema")) if p["kind"] == "table"]

    def table_sources(run: dict[str, Any]) -> list[str]:
        if allow_direct_s3:
            return ws.table_sources(run)[0]
        return ws.table_files(run)

    def single_source(run: dict[str, Any]) -> str | None:
        if allow_direct_s3:
            rel = run.get("artifact_path")
            return ws.parquet_source(rel)[0] if rel else None
        return ws.artifact_path(run)

    def part_path(run: dict[str, Any], part: str) -> str | None:
        if allow_direct_s3:
            found_s = ws.part_source(run, part, allow_direct_s3=True)
            return found_s[0] if found_s else None
        found = ws.part_file(run, part)
        return str(found[0]) if found else None

    schemas: set[str] = set()
    node_keys = {name: ws.node_params(name, resolved)[1] for name in names} if pinned is None else {}
    successes = ws.store.last_successes(node_keys.items()) if pinned is None else {}
    for name in names:
        ls = pinned.get(name) if pinned is not None else successes.get((name, node_keys[name]))
        if ws.is_partitioned(ls):
            # Exactly the manifest's files: no chunk of another version is readable.
            paths = table_sources(ls)  # type: ignore[arg-type]
            if paths:
                views.append(((None, name), read_all(paths), None))
        elif ls and ls["kind"] == "table":
            views.append(((None, name), read(single_source(ls)), None))
        elif ls and ls["kind"] == "multi":
            # Several outputs: each table is <node>.<part>, in a schema named after the node.
            schemas.add(name)
            for part in table_parts(ls):
                views.append(((name, part), read(part_path(ls, part)), None))
                aliases.append((f"{name}.{part}", (name, part)))
        if not include_history or not ws.graph.effective_params(name):
            continue
        history = ws.store.history(name, HISTORY_VIEW_LIMIT, until=until)
        outputs: dict[tuple[str | None, str], list[tuple[str, dict[str, Any]]]] = {}  # view -> [(file, run params)]
        for run in history:
            run_params = run.get("params") or {}
            if run["kind"] == "table":
                for path in table_sources(run):
                    outputs.setdefault((None, f"{name}__runs"), []).append((path, run_params))
            elif run["kind"] == "multi":
                schemas.add(name)
                for part in table_parts(run):
                    path = part_path(run, part)
                    if path:
                        outputs.setdefault((name, f"{part}__runs"), []).append((path, run_params))
                        aliases.append((f"{name}.{part}__runs", (name, f"{part}__runs")))
        for view, runs in outputs.items():
            files.extend(path for path, _ in runs)
            views.append((view, _history_select(runs), _history_union(runs)))
    # The views read their files only once external access is off and
    # the files are allowed (lock_outputs), but creating a view over a
    # file reads its schema, so the files must be allowed first.
    con.execute("set allowed_paths = ?", [sorted({*_allowed_paths(con), *(f for f in files if f)})])
    db = f"{_ident(catalog)}." if catalog else ""
    if catalog:
        con.execute(f"attach ':memory:' as {_ident(catalog)}")

    def qualified(view: tuple[str | None, str]) -> str:
        schema, table = view
        if schema is None:
            return f"{db}main.{_ident(table)}" if catalog else _ident(table)
        return f"{db}{_ident(schema)}.{_ident(table)}"

    for schema in sorted(schemas):
        con.execute(f"create schema if not exists {db}{_ident(schema)}")
    made: set[tuple[str | None, str]] = set()
    for view, select, fallback in views:
        try:
            con.execute(f"create view {qualified(view)} as {select}")
        except duckdb.Error:
            if fallback is None:
                raise
            try:
                con.execute(f"create view {qualified(view)} as {fallback}")
            except duckdb.Error:
                continue  # incompatible schemas across runs: leave the history view out
        made.add(view)
    for alias, view in dict(aliases).items():
        if view in made:
            con.execute(f"create view {qualified((None, alias))} as select * from {qualified(view)}")
    return [f for f in files if f]


class NoOutput(LookupError):
    """SQL named a node that has no table to read: it has not run (for
    these parameters), or its output is not a table (see ``no_table``)."""


Explain = Callable[[str], "str | None"]


def no_table(ws: Workspace, name: str, params: dict[str, Any] | None, catalog: str | None = None) -> str | None:
    """Why ``ws``'s node ``name`` has no table to query for ``params``
    (``add_output_views`` made no view of it), said the way the SQL names
    it (``"<catalog>".<name>`` in the data API). None when ``ws`` has no
    node ``name``, or it has a table: then the name is wrong, not the node."""
    if name not in ws.graph.nodes:
        return None
    shown = f"{_ident(catalog)}.{name}" if catalog else name
    ls = ws.store.last_success(name, ws.node_params(name, ws.resolve_params(params))[1], include_log=False)
    if ls is None:
        if ws.graph.effective_params(name) and ws.store.history(name, 1):
            return f"{shown} has not run with these parameters yet, so it has no output for them: run it with them first"
        return f"{shown} has not run yet, so it has no output to read: run it first"
    if ls["kind"] == "json":
        return f"{shown}'s output is JSON, not a table: only tables can be queried"
    if ls["kind"] not in ("table", "multi"):
        return f"{shown} has no table output: only tables can be queried"
    return None


def json_table(rel: Any, raw: bool, limit: int | None = None, offset: int = 0) -> dict[str, Any]:
    """Fetch a preview, keeping the original names and types before limit and select.
    For a paged query, fetch one extra row to tell whether more follow."""
    columns = [{"name": c, "type": str(t)} for c, t in zip(rel.columns, rel.types, strict=True)]
    if limit is not None:
        rel = rel.limit(limit + 1, offset)
    # fetchall converts timestamps to Python datetimes, losing sub-microsecond
    # digits. Format TIMESTAMP_NS in DuckDB first. Refer to columns by position
    # because a query can return the same name more than once.
    if any(c["type"] == "TIMESTAMP_NS" for c in columns):
        rel = rel.select(", ".join(
            f"strftime(#{i}, '%Y-%m-%dT%H:%M:%S.%n')" if c["type"] == "TIMESTAMP_NS" else f"#{i}"
            for i, c in enumerate(columns, 1)
        ))
    rows = rel.fetchall()
    page = {}
    if limit is not None:
        page = {"truncated": len(rows) > limit, "limit": limit}
        rows = rows[:limit]
    geom_cols = [i for i, c in enumerate(columns) if is_geometry_type(c["type"])]
    if geom_cols and rows:
        converted = []
        for r in rows:
            vals = list(r)
            for idx in geom_cols:
                v = vals[idx]
                if isinstance(v, (bytes, bytearray, memoryview)):
                    vals[idx] = wkb_to_geojson(v)
            converted.append(vals)
        rows = converted
    return {"columns": columns, "rows": rows if raw else jsonable([list(r) for r in rows]), **page}


def query_json(
    con: Any, sql: str, limit: int, offset: int = 0, raw: bool = False, explain: Explain | None = None
) -> dict[str, Any]:
    """``limit`` rows of ``sql`` on ``con`` from row ``offset`` on, as JSON-ready columns and rows.
    ``raw`` leaves the rows as DuckDB fetched them, for ``encode_json``
    (FastJSON) to write: the same JSON, without a Python pass over every value.
    ``explain``: see ``_sql``."""
    rel = _sql(con, sql, explain)
    if rel is None:
        return {"columns": [], "rows": [], "truncated": False, "limit": limit}
    return json_table(rel, raw, limit, offset)


JSON_MAX = 5000  # the most rows a JSON answer of a query or a node's data holds


def json_limit(asked: int | None, default: int) -> int:
    """The rows a JSON answer holds when ``asked`` for: ``default`` unless
    given, ``JSON_MAX`` at most."""
    return default if asked is None else min(asked, JSON_MAX)


def say_truncated(
    answer: dict[str, Any], asked: int | None, applied: int, offset: int, every_row: str | None
) -> dict[str, Any]:
    """``answer``, the JSON of a query or a node's table cut to ``applied``
    rows from ``offset``, saying so: ``limit`` (the rows it was cut to),
    ``truncated`` (whether more rows follow; from a table's ``total`` when
    the answer does not say) and, when it was cut short, a ``note`` naming
    ``every_row``, where the whole result is, and the Arrow stream, which
    has every row too. Anything else (a JSON output, a node with several
    outputs or none yet) is left as it is."""
    if "rows" not in answer or answer.get("kind", "table") != "table":  # a query's answer has no kind
        return answer
    if "truncated" not in answer:
        total = answer.get("total")
        answer["truncated"] = total is not None and offset + len(answer["rows"]) < total
    answer["limit"] = applied
    if answer["truncated"]:
        lowered = (
            f"limit {asked} was lowered to {applied}, the most a JSON answer holds; "
            if asked is not None and asked > applied else ""
        )
        arrow = "this route with Accept: application/vnd.apache.arrow.stream"
        answer["note"] = f"{lowered}more rows follow. Every row: {f'{every_row}, or {arrow}' if every_row else arrow}"
    return answer


def query_arrow(
    con: Any, sql: str, limit: int | None, offset: int = 0, explain: Explain | None = None
) -> ArrowStream:
    """``sql`` on ``con`` as an Arrow stream: every row unless ``limit``, from row ``offset`` on."""
    try:
        rel = _sql(con, sql, explain)
        if rel is not None and (limit is not None or offset):
            rel = rel.limit(_ALL_ROWS if limit is None else int(limit), int(offset))
        return ArrowStream(rel, owner=con)
    except BaseException:
        con.close()
        raise


_ALL_ROWS = 2**62  # the limit of an offset-only read
_MISSING_TABLE = re.compile(r'Table with name "?([^"\s!]+)"? does not exist')


def check_user_sql(sql: str) -> None:
    """Refuse DuckDB catalog functions that expose connection secrets or
    cross-connection file caches. Uses DuckDB's own tokenizer so quoted,
    case-varied or schema-qualified calls are caught without false positives
    on string literals or comments."""
    import duckdb

    from .sqltokens import tokenize

    try:
        names = [t.name for t in tokenize(sql)]
    except duckdb.Error:
        return  # let DuckDB report the syntax error itself
    for name in names:
        if name and name.lower() in _FORBIDDEN_FUNCTIONS:
            raise duckdb.PermissionException(f"{name} is not accessible from queries")


def check_read_only_sql(con: Any, sql: str, *, allow_empty: bool = True) -> None:
    """Ensure ``sql`` is a single SELECT (or EXPLAIN) statement before running
    on a reused connection cursor."""
    import duckdb

    statements = con.extract_statements(sql)
    if not statements:
        if not allow_empty:
            raise ValueError("sql must be a SELECT statement")
        return
    if len(statements) > 1:
        raise duckdb.PermissionException("send one SELECT statement per request")
    kind = str(statements[0].type).rsplit(".", 1)[-1]
    if kind not in ("SELECT", "EXPLAIN"):
        raise duckdb.PermissionException(f"queries are read-only: only SELECT runs here, not {kind}")


def _sql(con: Any, sql: str, explain: Explain | None = None) -> Any:
    """``con.sql(sql)`` over an outputs database, where a missing table that
    is a node with several outputs, or one of those outputs named without its
    node, gets an error naming the tables to query instead (DuckDB's own
    hint can point at a name that is not there). Any other missing name is
    given to ``explain`` (``no_table`` for each project the SQL reads): a
    node with no table to read raises NoOutput saying why, not DuckDB's
    "does not exist" (the node does) with a hint at a system table."""
    import duckdb

    check_user_sql(sql)
    try:
        return con.sql(sql)
    except duckdb.CatalogException as e:
        m = _MISSING_TABLE.search(str(e))
        if not m:
            raise
        missing = m.group(1)
        rows = con.execute(
            "select table_schema, table_name from information_schema.tables "
            "where table_schema <> 'main' and not ends_with(table_name, '__runs') order by table_schema, table_name"
        ).fetchall()
        parts: dict[str, list[str]] = {}
        for schema, table in rows:
            parts.setdefault(schema, []).append(table)
        if missing in parts:
            tables = ", ".join(f"{missing}.{t}" for t in parts[missing])
            raise duckdb.CatalogException(
                f"{missing} has several outputs, each a table of its own: query {tables}"
            ) from None
        owners = [s for s, tables in parts.items() if missing in tables]
        if owners:
            named = " or ".join(f"{s}.{missing}" for s in owners)
            raise duckdb.CatalogException(
                f"{missing} is an output of a node with several: query it as {named}"
            ) from None
        reason = explain(missing) if explain is not None else None
        if reason:
            raise NoOutput(reason) from None
        raise


def output_parts(schema: Any) -> list[dict[str, Any]]:
    """``[{name, kind, rows}]`` for the parts of an output with several,
    from the schema its run recorded (see ``runner.save_artifact``)."""
    if not isinstance(schema, list):
        return []
    return [
        {"name": p["name"], "kind": p.get("type"), "rows": p.get("rows")}
        for p in schema
        if isinstance(p, dict) and isinstance(p.get("name"), str) and p.get("type") in PART_EXT
    ]


# The column naming the file each row came from, in a `<node>__runs` view's
# read (dropped from what the view shows).
_RUN_FILE = "__exuvia_file"


def _history_select(runs: list[tuple[str, dict[str, Any]]]) -> str:
    """A `<node>__runs` view: one ``read_parquet`` over every run's file,
    joined to each run's parameters (one ``_<param>`` column each) by file.
    Two runs with the same output share a file, read once and joined to
    both. About twice as fast as a union of one read per run."""
    names = sorted({k for _, params in runs for k in params})
    files = ", ".join(_lit(f) for f in dict.fromkeys(path for path, _ in runs))
    rows = ", ".join(
        "(" + ", ".join([_lit(path), *(_lit(params.get(k)) for k in names)]) + ")" for path, params in runs
    )
    cols = ", ".join(f'"_{k}"' for k in names)
    return (
        f'select r.* exclude ("{_RUN_FILE}"), f.* exclude ("{_RUN_FILE}") '
        f"from read_parquet([{files}], union_by_name = true, filename = '{_RUN_FILE}') f "
        f'join (values {rows}) r("{_RUN_FILE}"{", " + cols if cols else ""}) using ("{_RUN_FILE}")'
    )


def _history_union(runs: list[tuple[str, dict[str, Any]]]) -> str:
    """The same view as a union of one read per run: slower, but it holds
    where the single read fails (types across runs that don't combine)."""
    selects = []
    for path, params in runs:
        cols = ", ".join(f'{_lit(v)} as "_{k}"' for k, v in sorted(params.items()))
        selects.append(f"select {cols + ', ' if cols else ''}* from read_parquet({_lit(path)})")
    return " union all by name ".join(selects)


# -- DuckDB httpfs availability and S3 configuration ---------------------------
_httpfs_lock = threading.Lock()
_httpfs_ready: bool | None = None
_httpfs_warned = False
_httpfs_ext_dir: str | None = None


def _fallback_httpfs_dir() -> str:
    """A writable directory for DuckDB extensions when HOME is read-only."""
    base = Path(tempfile.gettempdir())
    if hasattr(os, "getuid"):
        uid = os.getuid()
        candidate = base / f"exuvia-duckdb-extensions-{uid}"
        try:
            os.makedirs(candidate, mode=0o700, exist_ok=True)
            st = os.lstat(candidate)
            if not candidate.is_symlink() and st.st_uid == uid:
                return str(candidate)
        except OSError:
            pass
        return tempfile.mkdtemp(prefix="exuvia-duckdb-extensions-")
    candidate = base / "exuvia-duckdb-extensions"
    candidate.mkdir(parents=True, exist_ok=True)
    return str(candidate)


def _try_load_extension(name: str, ext_dir: str | None) -> tuple[bool, Exception | None]:
    import duckdb

    cfg: dict[str, Any] = {"autoinstall_known_extensions": False, "autoload_known_extensions": False}
    if ext_dir:
        cfg["extension_directory"] = ext_dir
    con = duckdb.connect(config=cfg)
    try:
        try:
            con.execute(f"load {name}")
            return True, None
        except duckdb.Error:
            pass
        try:
            con.execute(f"install {name}")
            con.execute(f"load {name}")
            return True, None
        except duckdb.Error as e:
            return False, e
    finally:
        con.close()


def _try_load_httpfs(ext_dir: str | None) -> tuple[bool, Exception | None]:
    return _try_load_extension("httpfs", ext_dir)


def httpfs_available() -> bool:
    """Whether DuckDB's native ``httpfs`` extension can be loaded (installing
    it once on first use if needed, falling back to a writable extension
    directory when HOME is read-only). Cached per process."""
    global _httpfs_ready, _httpfs_warned, _httpfs_ext_dir
    with _httpfs_lock:
        if _httpfs_ready is not None:
            return _httpfs_ready
        custom = os.environ.get("EXUVIA_DUCKDB_EXTENSION_DIR", "").strip()
        candidates: list[str | None] = [custom] if custom else [None]
        last_err: Exception | None = None
        for idx in range(2):
            if idx == 1:
                if custom:
                    break
                try:
                    candidates.append(_fallback_httpfs_dir())
                except OSError as e:
                    last_err = e
                    break
            ext_dir = candidates[idx]
            ok, err = _try_load_httpfs(ext_dir)
            if ok:
                _httpfs_ext_dir = ext_dir
                _httpfs_ready = True
                return True
            last_err = err
        if not _httpfs_warned:
            _httpfs_warned = True
            print(
                f"exuvia: direct S3 reads unavailable (could not load DuckDB httpfs: {last_err}); "
                "falling back to local downloads",
                file=sys.stderr,
            )
        _httpfs_ext_dir = None
        _httpfs_ready = False
        return False


_spatial_lock = threading.Lock()
_spatial_ready: bool | None = None
_spatial_warned = False
_spatial_ext_dir: str | None = None


def spatial_available() -> bool:
    """Whether DuckDB's native ``spatial`` extension can be loaded for read-only
    ``ST_*`` spatial SQL over node outputs. Cached per process; set
    ``EXUVIA_DUCKDB_SPATIAL=off`` to disable."""
    if os.environ.get("EXUVIA_DUCKDB_SPATIAL", "").strip().lower() in ("0", "false", "no", "off"):
        return False
    global _spatial_ready, _spatial_warned, _spatial_ext_dir
    with _spatial_lock:
        if _spatial_ready is not None:
            return _spatial_ready
        custom = os.environ.get("EXUVIA_DUCKDB_EXTENSION_DIR", "").strip()
        candidates: list[str | None] = [custom] if custom else [None]
        last_err: Exception | None = None
        for idx in range(2):
            if idx == 1:
                if custom:
                    break
                try:
                    candidates.append(_fallback_httpfs_dir())
                except OSError as e:
                    last_err = e
                    break
            ext_dir = candidates[idx]
            ok, err = _try_load_extension("spatial", ext_dir)
            if ok:
                _spatial_ext_dir = ext_dir
                _spatial_ready = True
                return True
            last_err = err
        if not _spatial_warned:
            _spatial_warned = True
            print(
                f"exuvia: DuckDB spatial functions unavailable (could not load spatial: {last_err})",
                file=sys.stderr,
            )
        _spatial_ext_dir = None
        _spatial_ready = False
        return False


def s3_query_config() -> dict[str, Any] | None:
    """Current S3 configuration for DuckDB direct reads, or None when direct
    reads are off, httpfs is unavailable, or credentials cannot be resolved."""
    if not direct_read_enabled() or not httpfs_available():
        return None
    store = artifact_store()
    if store is None:
        return None
    try:
        return store.duckdb_config()
    except ArtifactStoreError:
        return None


def is_s3_credential_error(err: BaseException) -> bool:
    """Whether a DuckDB httpfs error indicates expired or rejected S3 credentials."""
    msg = str(err)
    return any(
        tok in msg
        for tok in ("HTTP 401", "HTTP 403", "ExpiredToken", "InvalidToken", "TokenRefreshRequired", "InvalidAccessKeyId")
    )


def refresh_s3_credentials(err: BaseException, s3_cfg: dict[str, Any] | None) -> bool:
    """If ``err`` looks like an expired S3 credential error for a SigV4 ``s3_cfg``,
    refresh credentials and return True when the retry should run. Safe on
    proxy-signed (``mode == 'http'``) configs, which have no SigV4 keys."""
    if s3_cfg is None or s3_cfg.get("mode", "s3") != "s3" or not is_s3_credential_error(err):
        return False
    store = artifact_store()
    if store is None:
        return False
    used = (s3_cfg["key_id"], s3_cfg["secret"], s3_cfg.get("session_token"))
    return bool(store.credentials.refresh(used))


def _configure_s3(con: Any, s3_cfg: dict[str, Any]) -> None:
    """Load httpfs and configure S3 or HTTP proxy reads on ``con`` before
    ``lock_outputs`` locks it down. Content-addressed exuvia objects are
    immutable, so metadata and file cache validation are disabled."""
    con.execute("load httpfs")
    con.execute("set enable_http_metadata_cache = true")
    con.execute("set parquet_metadata_cache = true")
    con.execute("set validate_external_file_cache = 'NO_VALIDATION'")
    # DuckDB's default 4.0x backoff retries throttled 503s for >500s; 2.0x still
    # rides out transient bursts while failing fast on a real outage.
    con.execute("set http_retry_backoff = 2.0")
    if s3_cfg.get("mode", "s3") != "s3":
        return
    parts = [
        "type s3",
        f"key_id {_lit(s3_cfg['key_id'])}",
        f"secret {_lit(s3_cfg['secret'])}",
        f"region {_lit(s3_cfg['region'])}",
        f"endpoint {_lit(s3_cfg['endpoint'])}",
        f"url_style {_lit(s3_cfg['url_style'])}",
        f"use_ssl {'true' if s3_cfg['use_ssl'] else 'false'}",
    ]
    if s3_cfg.get("session_token"):
        parts.append(f"session_token {_lit(s3_cfg['session_token'])}")
    con.execute(f"create secret __exuvia_s3 ({', '.join(parts)})")


_reader: Any = None
_s3_reader: tuple[str, Any] | None = None
_reader_lock = threading.Lock()


def reader(s3_cfg: dict[str, Any] | None = None) -> Any:
    """A refcounted cursor on the DuckDB database the server keeps for reading
    output files by paths it chose itself: a node's rows, its Arrow stream, its
    column summary. Opening a database costs tens of milliseconds and starts a
    pool of threads; a cursor on an open one costs microseconds. Never for SQL
    a client sends: that runs in ``outputs_db``'s sandbox."""
    global _reader, _s3_reader
    retired: Any = None
    with _reader_lock:
        if s3_cfg is not None:
            fp = s3_cfg["fingerprint"]
            if _s3_reader is None or _s3_reader[0] != fp:
                if _s3_reader is not None:
                    retired = _s3_reader[1]
                entry = _PoolEntry((), "", fp, _time.monotonic(), outputs_connection(s3_cfg=s3_cfg), "", frozenset())
                _s3_reader = (fp, entry)
            cur = _s3_reader[1].cursor()
        else:
            if _reader is None:
                _reader = _PoolEntry((), "", None, _time.monotonic(), outputs_connection(), "", frozenset())
            cur = _reader.cursor()
    if retired is not None:
        retired.retire()
    return cur


def reset_readers() -> None:
    """Drop retained internal readers (tests, or after S3 credential refresh)."""
    global _reader, _s3_reader
    retired: list[Any] = []
    with _reader_lock:
        if _reader is not None:
            retired.append(_reader)
            _reader = None
        if _s3_reader is not None:
            retired.append(_s3_reader[1])
            _s3_reader = None
    for entry in retired:
        entry.retire()


def outputs_connection(s3_cfg: dict[str, Any] | None = None, *, spatial: bool = False) -> Any:
    """A DuckDB connection for SQL over outputs: no extension installs or
    loads itself (see ``outputs_db``). When ``s3_cfg`` is given, loads
    ``httpfs`` and configures the S3 secret before the caller locks it.
    When ``spatial`` is True (and available), loads DuckDB's ``spatial``
    extension so ``ST_*`` geometry functions run inside the locked sandbox
    (while GDAL file readers stay blocked by ``lock_outputs`` and
    ``check_user_sql``)."""
    import duckdb

    load_spatial = spatial and spatial_available()
    # async_threads: DuckDB's own pool for I/O it can wait on (remote files),
    # 16 threads per database unless set. Local-only connections need 1;
    # direct S3 connections use a modest pool for parallel range fetches.
    cfg: dict[str, Any] = {
        "autoinstall_known_extensions": False,
        "autoload_known_extensions": False,
        "async_threads": 4 if s3_cfg is not None else 1,
    }
    ext_dir = (_httpfs_ext_dir if s3_cfg is not None else None) or (_spatial_ext_dir if load_spatial else None)
    if ext_dir:
        cfg["extension_directory"] = ext_dir
    limit = os.environ.get("EXUVIA_DUCKDB_MEMORY_LIMIT", "").strip()
    if limit:
        cfg["memory_limit"] = limit
    con = duckdb.connect(config=cfg)
    try:
        if s3_cfg is not None:
            _configure_s3(con, s3_cfg)
        if load_spatial:
            con.execute("load spatial")
    except BaseException:
        con.close()
        raise
    return con


def lock_outputs(con: Any, files: list[str]) -> None:
    """Lock an outputs connection: only ``files`` (the files behind its
    views) stay readable, nothing reaches the network or another file, and
    no setting can change again."""
    con.execute("set allowed_paths = ?", [sorted({f for f in files if f})])
    con.execute("set enable_external_access = false")
    con.execute("set lock_configuration = true")


# -- bounded reusable DuckDB database pool ------------------------------------
class _PoolEntry:
    """One pooled DuckDB database with active-cursor refcounting so retiring
    the entry closes its native DuckDB resources as soon as no cursor is open."""

    __slots__ = ("stamp", "fp", "creds_fp", "checked_at", "con", "digest", "projects", "_lock", "_active", "_retired")

    def __init__(
        self,
        stamp: Any,
        fp: Any,
        creds_fp: str | None,
        checked_at: float,
        con: Any,
        digest: str,
        projects: frozenset[str],
    ) -> None:
        self.stamp = stamp
        self.fp = fp
        self.creds_fp = creds_fp
        self.checked_at = checked_at
        self.con = con
        self.digest = digest
        self.projects = projects
        self._lock = threading.Lock()
        self._active = 0
        self._retired = False

    def cursor(self) -> "_PoolCursor":
        with self._lock:
            self._active += 1
        try:
            cur = self.con.cursor()
        except BaseException:
            self._release()
            raise
        return _PoolCursor(self, cur)

    def _release(self) -> None:
        close = False
        with self._lock:
            self._active -= 1
            if self._retired and self._active <= 0:
                close = True
                self._retired = False
        if close:
            try:
                self.con.close()
            except Exception:  # noqa: BLE001 - already closed
                pass

    def retire(self) -> None:
        close = False
        with self._lock:
            if self._active <= 0:
                close = True
            else:
                self._retired = True
        if close:
            try:
                self.con.close()
            except Exception:  # noqa: BLE001 - already closed
                pass


class _PoolCursor:
    """Thin proxy around a DuckDB cursor that notifies its ``_PoolEntry`` on close."""

    __slots__ = ("_entry", "_cur", "_closed")

    def __init__(self, entry: _PoolEntry, cur: Any) -> None:
        self._entry = entry
        self._cur = cur
        self._closed = False

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._cur.close()
        finally:
            self._entry._release()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._cur, name)

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:  # noqa: BLE001 - interpreter shutdown
            pass


def _entry_matches_ws_ids(key: tuple[Any, ...], entry: _PoolEntry, ws_ids: set[int]) -> bool:
    """Whether a pooled entry belongs to any ``Workspace`` whose ``id(ws)`` is
    in ``ws_ids`` (covers workspace, policy, and data-API pool entries)."""
    if len(key) > 2 and type(key[2]) is int and key[2] in ws_ids:
        return True
    stamp = entry.stamp
    if isinstance(stamp, tuple) and stamp:
        if type(stamp[0]) is int and stamp[0] in ws_ids:
            return True
        # dataapi.py stamps: tuple of (pid, id(ws), bus.version)
        for item in stamp:
            if isinstance(item, tuple) and len(item) >= 2 and type(item[1]) is int and item[1] in ws_ids:
                return True
    return False


class OutputsPool:
    """Bounded LRU pool of locked DuckDB databases, shared across authorized
    requests that read the exact same projects, view scope, parameters and
    output versions. Each request gets a fresh read-only cursor.

    When ``ttl`` elapses, the pool rechecks ``fingerprint_fn`` (cheap run
    metadata) before rebuilding: if outputs and credentials are unchanged,
    the warm database and its DuckDB external file cache are kept intact."""

    def __init__(self, max_size: int = POOL_MAX_DEFAULT, ttl: float = POOL_REVALIDATE_S) -> None:
        self.max_size = max(1, max_size)
        self.ttl = ttl
        self._lock = threading.Lock()
        self._cons: "OrderedDict[tuple[Any, ...], _PoolEntry]" = OrderedDict()
        self._building: dict[tuple[Any, ...], threading.Lock] = {}
        self._dead_ws: deque[int] = deque()
        self.builds = 0
        self.hits = 0

    def _drain_dead_locked(self) -> list[_PoolEntry]:
        """Evict entries belonging to finalized ``Workspace`` instances whose
        ids were queued by GC finalizers. Caller holds ``self._lock``."""
        dead: set[int] = set()
        while True:
            try:
                dead.add(self._dead_ws.popleft())
            except IndexError:
                break
        if not dead:
            return []
        retired: list[_PoolEntry] = []
        for k in [k for k, entry in self._cons.items() if _entry_matches_ws_ids(k, entry, dead)]:
            old = self._cons.pop(k, None)
            if old is not None:
                retired.append(old)
            self._building.pop(k, None)
        return retired

    def kept(self, key: tuple[Any, ...], stamp: Any, creds_fp: str | None) -> tuple[Any, str] | None:
        now = _time.monotonic()
        retired: list[_PoolEntry] = []
        result: tuple[Any, str] | None = None
        with self._lock:
            if self._dead_ws:
                retired = self._drain_dead_locked()
            hit = self._cons.get(key)
            if hit and hit.stamp == stamp and hit.creds_fp == creds_fp and now - hit.checked_at < self.ttl:
                self._cons.move_to_end(key)
                self.hits += 1
                result = (hit.cursor(), hit.digest)
        for r in retired:
            r.retire()
        return result

    def open(
        self,
        key: tuple[Any, ...],
        *,
        stamp: Any,
        creds_fp: str | None,
        fingerprint_fn: Callable[[], Any],
        build_fn: Callable[[], tuple[Any, str]],
        projects: frozenset[str],
    ) -> tuple[Any, str]:
        hit = self.kept(key, stamp, creds_fp)
        if hit is not None:
            return hit
        with self._lock:
            building = self._building.setdefault(key, threading.Lock())
        try:
            with building:
                hit = self.kept(key, stamp, creds_fp)
                if hit is not None:
                    return hit
                fp = fingerprint_fn()
                now = _time.monotonic()
                retired_dead: list[_PoolEntry] = []
                reused: tuple[Any, str] | None = None
                with self._lock:
                    if self._dead_ws:
                        retired_dead = self._drain_dead_locked()
                    existing = self._cons.get(key)
                    if existing is not None and existing.fp == fp and existing.creds_fp == creds_fp:
                        # Outputs and credentials did not change: keep the warm DB and its file cache.
                        existing.stamp = stamp
                        existing.checked_at = now
                        self._cons.move_to_end(key)
                        self.hits += 1
                        reused = (existing.cursor(), existing.digest)
                for r in retired_dead:
                    r.retire()
                if reused is not None:
                    return reused
                con, digest = build_fn()
                entry = _PoolEntry(stamp, fp, creds_fp, _time.monotonic(), con, digest, projects)
                retired: list[_PoolEntry] = []
                with self._lock:
                    self.builds += 1
                    prev = self._cons.get(key)
                    if prev is not None:
                        retired.append(prev)
                    self._cons[key] = entry
                    self._cons.move_to_end(key)
                    limit = self.max_size
                    while len(self._cons) > limit:
                        old_key, old_entry = self._cons.popitem(last=False)
                        self._building.pop(old_key, None)
                        retired.append(old_entry)
                    cur = entry.cursor()
                for r in retired:
                    r.retire()
                return cur, digest
        except Exception:
            with self._lock:
                if key not in self._cons and self._building.get(key) is building:
                    self._building.pop(key, None)
            raise

    def invalidate(self, key: tuple[Any, ...]) -> None:
        with self._lock:
            old = self._cons.pop(key, None)
            self._building.pop(key, None)
        if old is not None:
            old.retire()

    def invalidate_project(self, project_id: str) -> None:
        retired: list[_PoolEntry] = []
        with self._lock:
            if self._dead_ws:
                retired.extend(self._drain_dead_locked())
            for k in [k for k, entry in self._cons.items() if project_id in entry.projects]:
                old = self._cons.pop(k, None)
                if old is not None:
                    retired.append(old)
                self._building.pop(k, None)
        for r in retired:
            r.retire()

    def invalidate_workspace(self, ws_id: int, *, blocking: bool = True) -> None:
        """Evict every pooled entry owned by the ``Workspace`` with ``id(ws) == ws_id``.

        When ``blocking=False`` (invoked from a ``weakref.finalize`` GC hook),
        never blocks on ``self._lock`` so cyclic GC running inside a locked
        pool call cannot self-deadlock; the queued id is drained before the
        next pool lookup.
        """
        self._dead_ws.append(ws_id)
        if not self._lock.acquire(blocking=blocking):
            return
        try:
            retired = self._drain_dead_locked()
        finally:
            self._lock.release()
        for r in retired:
            r.retire()

    def clear(self) -> None:
        with self._lock:
            self._dead_ws.clear()
            retired = list(self._cons.values())
            self._cons.clear()
            self._building.clear()
        for r in retired:
            r.retire()

    def cursors_for(self, project_id: str) -> list[Any]:
        retired: list[_PoolEntry] = []
        with self._lock:
            if self._dead_ws:
                retired = self._drain_dead_locked()
            cursors = [entry.cursor() for entry in self._cons.values() if project_id in entry.projects]
        for r in retired:
            r.retire()
        return cursors

    def __del__(self) -> None:
        try:
            self.clear()
        except Exception:  # noqa: BLE001 - interpreter shutdown
            pass


_workspace_pool = OutputsPool()
_extra_pools: "weakref.WeakSet[OutputsPool]" = weakref.WeakSet()
_pools_lock = threading.Lock()


def outputs_pool() -> OutputsPool:
    """Process-wide bounded DuckDB pool for workbench, view and post queries."""
    return _workspace_pool


def register_pool(pool: OutputsPool) -> None:
    with _pools_lock:
        _extra_pools.add(pool)


def invalidate_project(project_id: str) -> None:
    """Invalidate pooled DuckDB connections for ``project_id`` across the
    workspace pool and every registered extra pool (including Data API)."""
    _workspace_pool.invalidate_project(project_id)
    with _pools_lock:
        extra = list(_extra_pools)
    for pool in extra:
        pool.invalidate_project(project_id)


def invalidate_workspace(ws_id: int, *, blocking: bool = True) -> None:
    """Invalidate pooled DuckDB connections owned by a ``Workspace`` instance
    (identified by ``id(ws)``) before its memory address can be reused (#960)."""
    _workspace_pool.invalidate_workspace(ws_id, blocking=blocking)
    if not _pools_lock.acquire(blocking=blocking):
        return
    try:
        extra = list(_extra_pools)
    finally:
        _pools_lock.release()
    for pool in extra:
        pool.invalidate_workspace(ws_id, blocking=blocking)


def _cursor_cache_entries(cur: Any) -> list[tuple[str, int]]:
    try:
        rows = cur.execute("select path, nr_bytes from duckdb_external_file_cache()").fetchall()
        return [(str(p), int(b or 0)) for p, b in rows]
    except Exception:  # noqa: BLE001 - closed/busy connection or DuckDB version without column
        return []
    finally:
        cur.close()


def project_cache_stats(project_id: str, *, project_root: str | None = None, s3_prefix: str | None = None) -> dict[str, Any]:
    """In-memory DuckDB external file cache bytes currently held for ``project_id``
    across pooled query connections and the shared preview reader. Only entries
    matching this project's S3 prefix or local root are counted."""
    cursors: list[Any] = list(_workspace_pool.cursors_for(project_id))
    with _pools_lock:
        for p in list(_extra_pools):
            cursors.extend(p.cursors_for(project_id))
    with _reader_lock:
        if _s3_reader is not None:
            cursors.append(_s3_reader[1].cursor())
        if _reader is not None:
            cursors.append(_reader.cursor())

    root_norm = (project_root.rstrip("/") + "/") if project_root else None
    s3_norm = (s3_prefix.rstrip("/") + "/") if s3_prefix else None
    remote_bytes = local_bytes = 0
    remote_paths: set[str] = set()
    local_paths: set[str] = set()
    active_cons = 0
    for cur in cursors:
        entries = _cursor_cache_entries(cur)
        matched = False
        for path, nbytes in entries:
            if nbytes <= 0:
                continue
            if s3_norm and path.startswith(s3_norm):
                remote_bytes += nbytes
                remote_paths.add(path)
                matched = True
            elif root_norm and path.startswith(root_norm):
                local_bytes += nbytes
                local_paths.add(path)
                matched = True
        if matched:
            active_cons += 1
    return {
        "connections": active_cons,
        "bytes": remote_bytes + local_bytes,
        "files": len(remote_paths) + len(local_paths),
        "remote_bytes": remote_bytes,
        "remote_files": len(remote_paths),
        "local_bytes": local_bytes,
        "local_files": len(local_paths),
    }


def outputs_fingerprint(
    ws: Workspace,
    params: dict[str, Any] | None,
    only: list[str] | None = None,
    pinned: dict[str, dict[str, Any]] | None = None,
    until: float | None = None,
    *,
    include_history: bool = True,
) -> str:
    """Cheap digest of the exact output artifact ids and versions that
    ``add_output_views`` would bind, used to reuse warm DuckDB databases
    across TTL checks when nothing changed."""
    resolved = ws.resolve_params(params)
    names = sorted(n for n in ws.graph.nodes if only is None or n in only)
    node_keys = {name: ws.node_params(name, resolved)[1] for name in names} if pinned is None else {}
    successes = ws.store.last_successes(node_keys.items()) if pinned is None else {}
    direct = direct_read_enabled()
    stored = ws.store.stored_paths() if direct else set()
    parts: list[Any] = []
    for name in names:
        ls = pinned.get(name) if pinned is not None else successes.get((name, node_keys[name]))
        if ls is None:
            parts.append((name, None))
        else:
            rel = ls.get("artifact_path")
            on_disk = None
            if direct:
                if ws.is_partitioned(ls):
                    chunk_files = ws.manifest_files(ls)
                    on_disk = [(f["file"], f["file"] in stored, (ws.project.root / f["file"]).is_file()) for f in chunk_files]
                elif rel:
                    on_disk = (rel in stored, (ws.project.root / rel).is_file())
            parts.append((
                name,
                ls.get("id"),
                ls.get("artifact_id"),
                ls.get("version"),
                ls.get("kind"),
                on_disk,
            ))
        if include_history and ws.graph.effective_params(name):
            hist = ws.store.history(name, HISTORY_VIEW_LIMIT, until=until)
            parts.append((
                f"{name}__runs",
                [(r.get("id"), r.get("artifact_id"), r.get("version")) for r in hist],
            ))
    raw = json.dumps(parts, default=str, separators=(",", ":"))
    return hashlib.blake2b(raw.encode(), digest_size=16).hexdigest()


def _allowed_paths(con: Any) -> list[str]:
    row = con.execute("select current_setting('allowed_paths')").fetchone()
    value = row[0] if row else None
    return [str(v) for v in value] if isinstance(value, (list, tuple)) else []


def _ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _lit(value: Any) -> str:
    """A SQL literal (DDL cannot take prepared parameters)."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    return "'" + str(value).replace("'", "''") + "'"


def json_value(v: Any) -> Any:
    """``v`` as a JSON value, the way every JSON data answer writes it:
    NaN and infinities as null, a Decimal as exact fixed-point text, a date or a
    timestamp in ISO 8601 (``isoformat``), lists, tuples and dicts
    (structs, maps) value by value with ``str`` keys, anything else
    (bytes, UUID, an interval, a time) as its ``str``."""
    if v is None or isinstance(v, (str, bool, int)):
        return v
    if isinstance(v, float):
        return None if math.isnan(v) or math.isinf(v) else v
    if isinstance(v, Decimal):
        return format(v, "f")
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, (list, tuple)):
        return [json_value(x) for x in v]
    if isinstance(v, dict):
        return {str(k): json_value(x) for k, x in v.items()}
    return str(v)


def jsonable(rows: list[list[Any]]) -> list[list[Any]]:
    return [[json_value(v) for v in r] for r in rows]


# The DuckDB types, at any depth of a column's type, that pydantic_core
# writes in a format of its own: a UTC offset as ``Z`` or without its seconds,
# an interval as ``P1D``, a blob as text, a MAP's keys, and a DECIMAL with
# seven or more decimal places as ``1E-7`` when it is small.
_WRITTEN_DIFFERENTLY = re.compile(
    r"TIME ZONE|TIMESTAMPTZ|INTERVAL|BLOB|VARIANT|MAP\(|DECIMAL\(\d+,\s*(?:[7-9]|[1-3]\d)\)"
)


def encode_json(content: Any) -> bytes:
    """``content`` as compact UTF-8 JSON, each value written as
    ``json_value`` writes it, whether or not it went through ``jsonable``
    first: a data answer's rows can stay as DuckDB fetched them (``raw``).

    pydantic_core writes it, in native code: for a large answer that is
    several times faster than ``jsonable`` and ``json.dumps``. Its output is
    the same bytes once the columns of ``_WRITTEN_DIFFERENTLY`` have been
    through ``json_value``, and what it refuses (nesting past its limit)
    takes the slower path. A float between 1e-9 and 1e-4 is spelled
    differently from ``json.dumps`` (``1e-7`` or ``0.00001`` for ``1e-07``
    and ``1e-05``), the same number to any JSON reader. Content without
    column types (a JSON output, a project's state) is JSON's own values
    already."""
    from pydantic_core import PydanticSerializationError, to_json

    try:
        return to_json(_plain_columns(content), inf_nan_mode="null", fallback=_json_default)
    except PydanticSerializationError:
        return json.dumps(
            json_value(content), ensure_ascii=False, allow_nan=False, separators=(",", ":"), default=str
        ).encode()


def _json_default(v: Any) -> Any:
    """What pydantic_core writes for a value it has no encoding of: ``json_value``'s."""
    return format(v, "f") if isinstance(v, Decimal) else str(v)


def _plain_columns(content: Any) -> Any:
    """A data answer (``columns`` of DuckDB types, and ``rows``) with the
    columns of ``_WRITTEN_DIFFERENTLY`` through ``json_value``; anything
    else as it is."""
    if not isinstance(content, dict):
        return content
    cols, rows = content.get("columns"), content.get("rows")
    if not isinstance(cols, list) or not isinstance(rows, list):
        return content
    at = [i for i, c in enumerate(cols) if isinstance(c, dict) and _WRITTEN_DIFFERENTLY.search(str(c.get("type")))]
    if not at:
        return content
    plain = []
    for r in rows:
        cells = list(r)
        for i in at:
            cells[i] = json_value(cells[i])
        plain.append(cells)
    return {**content, "rows": plain}
