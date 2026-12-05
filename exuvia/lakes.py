"""The reference store: a SQL node over attached lake tables that keeps its
SQL pinned to the snapshots it read, instead of the rows.

A SQL node attaches what it reads (attach.py). With ``-- store: reference``
the node keeps no rows. A run records the node's SQL with each table it
reads pinned to the snapshot current then (``AT (VERSION => <id>)``), and
that small JSON record is the node's output. Downstream node runs read the
node by running that SQL against those exact snapshots, so filters they add
can reach the lake scan, and nothing is copied or written per run.

The record keeps the rest of exuvia unchanged: it is a JSON output with a
content-addressed id, so freshness, cascades and run history work as for any
other output. The same snapshots make the same record and the same id, so a
re-run while the tables are unchanged stops the cascade. Readers outside a
node run (the Data tab, ``query_data``, views, the Data API) have no
network, so they show the record itself.

Snapshots are read here for DuckDB's Iceberg and DuckLake catalogs, however
they were attached. A connector for another kind of catalog can define
``snapshot``, ``snapshots`` and ``pin`` (see :class:`Lake`). A snapshot that
is gone when a reader runs (expired, or compacted away) fails that run with
a clear error; it is never replaced by another snapshot.

The reference store is for SQL nodes. A Python node that returns a DuckDB
relation could use the same functions later: ``resolve`` takes SQL and
returns the record.
"""

from __future__ import annotations

import json
import re
from typing import Any

from .attach import AttachError, Attached, Connector

# The key that marks a JSON output as a reference record.
MARKER = "exuvia_reference"
STORES = ("table", "reference")
# Table functions a reference may call: they make rows, they read nothing,
# so there is nothing to pin.
_PURE_TABLE_FUNCTIONS = {"range", "generate_series", "unnest"}
_SIMPLE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class LakeError(AttachError):
    """A reference can't be made or read."""


def _ident(name: str) -> str:
    return name if _SIMPLE.fullmatch(name) else '"' + name.replace('"', '""') + '"'


def _literal(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return repr(value)
    return "'" + str(value).replace("'", "''") + "'"


class Lake(Connector):
    """A connector for a catalog with snapshots. ``snapshot``, ``snapshots``
    and ``pin`` are already right for Iceberg and DuckLake catalogs:
    override them for another kind."""

    def snapshot(self, con: Any, alias: str, schema: str, table: str) -> Any:
        return current_snapshot(con, alias, schema, table)

    def snapshots(self, con: Any, alias: str, schema: str, table: str) -> set[str] | None:
        return known_snapshots(con, alias, schema, table)

    def pin(self, snapshot: Any) -> str:
        return pin(snapshot)


def _catalog_type(con: Any, alias: str) -> str:
    rows = con.execute("select type from duckdb_databases() where database_name = ?", [alias]).fetchall()
    return str(rows[0][0]).lower() if rows else ""


def current_snapshot(con: Any, alias: str, schema: str, table: str) -> Any:
    """The id of the snapshot ``<alias>.<schema>.<table>`` reads now."""
    kind = _catalog_type(con, alias)
    if kind == "iceberg":
        rows = con.execute(
            f"select snapshot_id from iceberg_history({_ident(alias)}.{_ident(schema)}.{_ident(table)}) "
            "where is_current_ancestor order by made_current_at desc limit 1"
        ).fetchall()
    elif kind == "ducklake":
        meta = _ident(f"__ducklake_metadata_{alias}")
        found = con.execute(
            f"select t.table_id, t.begin_snapshot from {meta}.ducklake_table t "
            f"join {meta}.ducklake_schema s on s.schema_id = t.schema_id "
            "where s.schema_name = ? and t.table_name = ? and t.end_snapshot is null and s.end_snapshot is null",
            [schema, table],
        ).fetchall()
        if not found:
            raise LakeError(f"{alias}.{schema}.{table} is not a table of {alias}")
        table_id, created = found[0]
        # The last snapshot that changed this table: a write to another
        # table makes a snapshot too, and must not move this pin.
        changed = con.execute(
            "select max(snapshot_id) from ducklake_snapshots(?) where list_contains(flatten(map_values(changes)), ?)",
            [alias, str(table_id)],
        ).fetchall()
        rows = [(max(created, changed[0][0] or created),)]
    else:
        raise LakeError(
            f"{alias} is a {kind or 'unknown'} database, which keeps no snapshots to pin {alias}.{schema}.{table} to. "
            "Store this node's rows instead (leave out `store: reference`)."
        )
    if not rows or rows[0][0] is None:
        raise LakeError(f"{alias}.{schema}.{table} has no snapshot yet")
    return rows[0][0]


def known_snapshots(con: Any, alias: str, schema: str, table: str) -> set[str] | None:
    """The ids of the snapshots the catalog still has for the table, as
    text; None when it can't tell."""
    kind = _catalog_type(con, alias)
    if kind == "iceberg":
        rows = con.execute(
            f"select snapshot_id from iceberg_snapshots({_ident(alias)}.{_ident(schema)}.{_ident(table)})"
        ).fetchall()
    elif kind == "ducklake":
        rows = con.execute("select snapshot_id from ducklake_snapshots(?)", [alias]).fetchall()
    else:
        return None
    return {str(r[0]) for r in rows}


def pin(snapshot: Any) -> str:
    """The clause after a table reference that reads it at ``snapshot``."""
    value = snapshot if isinstance(snapshot, int) and not isinstance(snapshot, bool) else _literal(snapshot)
    return f"AT (VERSION => {value})"


def check_store(value: Any) -> str:
    text = str(value or "").strip().lower() or "table"
    if text not in STORES:
        raise ValueError(f"`store` is \"table\" (the default: the rows are stored) or \"reference\", not {value!r}.")
    return text


def _method(connector: Connector | None, name: str, default: Any) -> Any:
    return getattr(connector, name, None) or default


def _parse(con: Any, sql: str) -> dict[str, Any]:
    (text,) = con.execute("select json_serialize_sql(?)", [sql]).fetchall()[0]
    tree = json.loads(text)
    if tree.get("error"):
        raise LakeError(
            "a reference node is one SELECT statement (the SQL its readers run), "
            f"and DuckDB could not read this one as one: {tree.get('error_message') or tree.get('error_type')}"
        )
    if len(tree.get("statements") or []) != 1:
        raise LakeError("a reference node is one SELECT statement: its readers run it as a view")
    return tree["statements"][0]


def _walk(o: Any, found: list[dict[str, Any]]) -> None:
    if isinstance(o, dict):
        if o.get("type") in ("BASE_TABLE", "TABLE_FUNCTION") or o.get("class") == "PARAMETER":
            found.append(o)
        for v in o.values():
            _walk(v, found)
    elif isinstance(o, list):
        for v in o:
            _walk(v, found)


def resolve(attached: Attached, sources: dict[str, str], sql: str, params: dict[str, Any]) -> dict[str, Any]:
    """The reference record of a reference node: its SQL with every table
    it reads pinned to the snapshot current now and its parameters written
    in, the sources it attached and those snapshots. Checked by binding it
    (DuckDB reads the catalogs' metadata, not their rows)."""
    con = attached.con
    connectors = {alias: attached.attach(alias, source) for alias, source in sources.items()}
    data = sql.encode("utf-8")
    edits: list[tuple[int, int, str]] = []
    pinned: dict[str, Any] = {}
    refs: list[dict[str, Any]] = []
    _walk(_parse(con, sql), refs)
    full = "<name>.<schema>.<table>"
    for ref in refs:
        start, length = ref.get("query_location"), ref.get("query_location_length")
        if ref.get("type") == "TABLE_FUNCTION":
            fn = str((ref.get("function") or {}).get("function_name") or "").lower()
            if fn not in _PURE_TABLE_FUNCTIONS:
                raise LakeError(
                    f"a reference node reads attached tables only: {fn}() reads data that no snapshot pins. "
                    "Read it in a node that stores its rows."
                )
            continue
        if not isinstance(start, int) or not isinstance(length, int) or start < 0 or start + length > len(data):
            raise LakeError("DuckDB gave no position for part of this SQL, so it can't be pinned")
        if ref.get("class") == "PARAMETER":
            key = str(ref.get("identifier") or "")
            if key not in params:
                raise LakeError(f"${key} is not a parameter this node declares (`-- params:`)")
            edits.append((start, start + length, _literal(params[key])))
            continue
        catalog, schema, table = ref.get("catalog_name") or "", ref.get("schema_name") or "", ref.get("table_name")
        if catalog not in sources:
            if not catalog and schema in sources:
                raise LakeError(f"write attached tables in full, as {full}: {schema}.{table}")
            if catalog or schema:
                raise LakeError(
                    f"a reference node reads the tables of what it attaches only, not {'.'.join(filter(None, [catalog, schema, table]))}"
                )
            continue  # a CTE (or a name DuckDB will say it can't find)
        name = f"{catalog}.{schema}.{table}"
        if ref.get("at_clause"):
            raise LakeError(f"{name} has an AT clause: a reference node pins its snapshots itself")
        connector = connectors[catalog]
        if name not in pinned:
            try:
                pinned[name] = _method(connector, "snapshot", current_snapshot)(con, catalog, schema, table)
            except LakeError:
                raise
            except Exception as e:
                raise LakeError(f"could not read the current snapshot of {name}: {type(e).__name__}: {e}") from e
        edits.append((start + length, start + length, " " + _method(connector, "pin", pin)(pinned[name])))
    if not pinned:
        raise LakeError(f"a reference node reads at least one table of what it attaches ({full})")
    out = data
    for start, end, text in sorted(edits, key=lambda e: (e[0], e[1]), reverse=True):
        out = out[:start] + text.encode("utf-8") + out[end:]
    resolved = out.decode("utf-8").strip()
    described = con.execute(f"describe {resolved}").fetchall()
    used = sorted({k.split(".", 1)[0] for k in pinned})
    return {
        MARKER: 1,
        # The sources as the node wrote them: ${NAME} stays a name, so no
        # secret is stored. A reader attaches them again with its own variables.
        "attach": {alias: sources[alias] for alias in used},
        "sql": resolved,
        "snapshots": {k: (v if isinstance(v, int) else str(v)) for k, v in sorted(pinned.items())},
        "columns": [{"name": r[0], "type": r[1]} for r in described],
    }


def is_reference(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and value.get(MARKER) == 1
        and isinstance(value.get("sql"), str)
        and isinstance(value.get("attach"), dict)
    )


def expand(attached: Attached, record: dict[str, Any], dep: str) -> str:
    """The SQL that reads upstream ``dep``'s reference: its pinned SQL, once
    what it reads is attached and every snapshot it pins is checked to be there."""
    connectors = {alias: attached.attach(alias, str(source)) for alias, source in record["attach"].items()}
    for name, snap in (record.get("snapshots") or {}).items():
        alias, schema, table = (str(name).split(".", 2) + ["", ""])[:3]
        try:
            have = _method(connectors.get(alias), "snapshots", known_snapshots)(attached.con, alias, schema, table)
        except Exception as e:
            raise LakeError(f"could not list the snapshots of {name} for {dep}: {type(e).__name__}: {e}") from e
        if have is not None and str(snap) not in have:
            raise LakeError(
                f"upstream {dep} pins {name} at snapshot {snap}, which it no longer has "
                f"(expired or compacted away). Run {dep} again to pin the current snapshot."
            )
    return str(record["sql"])
