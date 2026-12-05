"""Lakes: external table stores a SQL node reads through DuckDB, and the
reference store that pins what it read to snapshots.

A SQL node that names a lake (``-- lake: lobster``) gets that lake attached
read-only as ``lake`` before its SQL runs, so it can read
``lake.<schema>.<table>`` like any other table. With ``-- store: reference``
the node keeps no rows. A run records the node's SQL with each lake table
pinned to the snapshot it read (``AT (VERSION => <id>)``), and that small
JSON record is the node's output. Downstream node runs read the node by
running that SQL against those exact snapshots, so filters they add can
reach the lake scan, and nothing is copied or written per run.

The record keeps the rest of exuvia unchanged: it is a JSON output with a
content-addressed id, so freshness, cascades and run history work as for any
other output. The same snapshots make the same record and the same id, so a
re-run while the lake is unchanged stops the cascade. Readers outside a node
run (the Data tab, ``query_data``, views, the Data API) have no network, so
they show the record itself.

**The connector contract.** A lake is a module that exposes ``LAKE``, an
instance of :class:`Lake`: ``attach`` attaches the catalog to a DuckDB
connection; ``snapshot`` gives a table's current snapshot id; ``snapshots``
lists the ids the lake still has, so a reference to an expired one fails
with a clear error instead of reading another snapshot; ``pin`` writes the
clause that reads a table at a snapshot. Only ``attach`` is required: the
rest is implemented here for DuckDB's Iceberg and DuckLake catalogs. A lake
name in a node's header is a module of ``exuvia.connectors`` (``lobster``),
or a project helper module (``lib.minio_lake``).

The reference store is for SQL nodes. A Python node that returns a DuckDB
relation over the lake could use the same contract later: ``resolve`` takes
SQL and returns the record.
"""

from __future__ import annotations

import importlib
import json
import re
from typing import Any

# The name the lake is attached under: a SQL node reads lake.<schema>.<table>.
ALIAS = "lake"
# The key that marks a JSON output as a reference record.
MARKER = "exuvia_reference"
STORES = ("table", "reference")
# Table functions a reference may call: they make rows, they read nothing,
# so there is nothing to pin.
_PURE_TABLE_FUNCTIONS = {"range", "generate_series", "unnest"}
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*")
_SIMPLE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class LakeError(RuntimeError):
    """A lake could not be attached or read, or a reference can't be kept."""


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


class Lake:
    """A table store a SQL node reads through DuckDB. Subclass it, implement
    ``attach``, and expose an instance as ``LAKE`` in the connector's module."""

    def attach(self, con: Any, alias: str) -> None:
        """Attach the catalog to ``con`` as ``alias``, read-only."""
        raise NotImplementedError

    def _catalog_type(self, con: Any, alias: str) -> str:
        rows = con.execute("select type from duckdb_databases() where database_name = ?", [alias]).fetchall()
        return str(rows[0][0]).lower() if rows else ""

    def snapshot(self, con: Any, alias: str, schema: str, table: str) -> Any:
        """The id of the snapshot ``<alias>.<schema>.<table>`` reads now."""
        kind = self._catalog_type(con, alias)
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
                raise LakeError(f"{alias}.{schema}.{table} is not a table of the lake")
            table_id, created = found[0]
            # The last snapshot that changed this table (a write to another
            # table makes a snapshot too, and must not move this pin).
            changed = con.execute(
                "select max(snapshot_id) from ducklake_snapshots(?) "
                "where list_contains(flatten(map_values(changes)), ?)",
                [alias, str(table_id)],
            ).fetchall()
            rows = [(max(created, changed[0][0] or created),)]
        else:
            raise LakeError(
                f"the lake is a {kind or 'unknown'} catalog: its connector must implement snapshot() "
                "to say which snapshot a table reads"
            )
        if not rows or rows[0][0] is None:
            raise LakeError(f"{alias}.{schema}.{table} has no snapshot yet")
        return rows[0][0]

    def snapshots(self, con: Any, alias: str, schema: str, table: str) -> set[str] | None:
        """The ids of the snapshots the lake still has for the table, as
        text; None when the connector can't tell."""
        kind = self._catalog_type(con, alias)
        if kind == "iceberg":
            sql = f"select snapshot_id from iceberg_snapshots({_ident(alias)}.{_ident(schema)}.{_ident(table)})"
            rows = con.execute(sql).fetchall()
        elif kind == "ducklake":
            rows = con.execute("select snapshot_id from ducklake_snapshots(?)", [alias]).fetchall()
        else:
            return None
        return {str(r[0]) for r in rows}

    def pin(self, snapshot: Any) -> str:
        """The clause after a table reference that reads it at ``snapshot``."""
        value = snapshot if isinstance(snapshot, int) and not isinstance(snapshot, bool) else _literal(snapshot)
        return f"AT (VERSION => {value})"


def check_name(value: Any) -> str:
    """A ``lake`` setting: a connector module of exuvia (``lobster``) or a
    project helper module (``lib.minio_lake``)."""
    text = str(value or "").strip()
    if not _NAME.fullmatch(text) or ("." in text and not text.startswith("lib.")):
        raise ValueError(
            f"`lake` names a connector: one of exuvia.connectors (`lobster`) or a module under lib/ "
            f"(`lib.minio_lake`) that defines LAKE, not {value!r}."
        )
    return text


def check_store(value: Any) -> str:
    text = str(value or "").strip().lower() or "table"
    if text not in STORES:
        raise ValueError(f"`store` is \"table\" (the default: the rows are stored) or \"reference\", not {value!r}.")
    return text


def load(name: str) -> Lake:
    """The connector a ``lake`` setting names. A ``lib.`` module is imported
    from the project, which must be on ``sys.path``."""
    module = importlib.import_module(name if "." in name else f"exuvia.connectors.{name}")
    lake = getattr(module, "LAKE", None)
    if lake is None or not callable(getattr(lake, "attach", None)):
        raise LakeError(f"{module.__name__} is not a lake connector: it defines no LAKE with an attach() method")
    return lake


class Attached:
    """The lakes attached to one DuckDB connection, by connector name. One
    connection has one lake, under ``ALIAS``."""

    def __init__(self, con: Any) -> None:
        self.con = con
        self.name: str | None = None
        self.lake: Lake | None = None

    def attach(self, name: str) -> Lake:
        if self.name == name and self.lake is not None:
            return self.lake
        if self.name is not None:
            raise LakeError(
                f"one run reads one lake: this one already has {self.name!r} attached as `{ALIAS}`, not {name!r}"
            )
        lake = load(name)
        try:
            lake.attach(self.con, ALIAS)
        except LakeError:
            raise
        except Exception as e:
            raise LakeError(f"could not attach the lake {name!r}: {type(e).__name__}: {e}") from e
        self.name, self.lake = name, lake
        return lake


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


def _table_function_name(ref: dict[str, Any]) -> str:
    fn = ref.get("function") or {}
    return str(fn.get("function_name") or "").lower()


def resolve(attached: Attached, name: str, sql: str, params: dict[str, Any]) -> dict[str, Any]:
    """The reference record of a reference node: its SQL with every lake
    table pinned to the snapshot it reads now and its parameters written in,
    and those snapshots. Checked by binding it (DuckDB reads the lake's
    metadata, not its rows)."""
    con = attached.con
    lake = attached.attach(name)
    data = sql.encode("utf-8")
    edits: list[tuple[int, int, str]] = []
    pinned: dict[str, Any] = {}
    refs: list[dict[str, Any]] = []
    _walk(_parse(con, sql), refs)
    for ref in refs:
        start, length = ref.get("query_location"), ref.get("query_location_length")
        if ref.get("type") == "TABLE_FUNCTION":
            fn = _table_function_name(ref)
            if fn not in _PURE_TABLE_FUNCTIONS:
                raise LakeError(
                    f"a reference node reads lake tables only: {fn}() reads data that no snapshot pins. "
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
        if catalog != ALIAS:
            if not catalog and schema == ALIAS:
                raise LakeError(f"write lake tables in full, as {ALIAS}.<schema>.<table>: {ALIAS}.{table}")
            if catalog or schema:
                raise LakeError(f"a reference node reads lake tables only, not {'.'.join(filter(None, [catalog, schema, table]))}")
            continue  # a CTE (or a name DuckDB will say it can't find)
        if ref.get("at_clause"):
            raise LakeError(f"{ALIAS}.{schema}.{table} has an AT clause: a reference node pins its snapshots itself")
        key = f"{schema}.{table}"
        if key not in pinned:
            try:
                pinned[key] = lake.snapshot(con, ALIAS, schema, table)
            except LakeError:
                raise
            except Exception as e:
                raise LakeError(f"could not read the current snapshot of {ALIAS}.{key}: {type(e).__name__}: {e}") from e
        edits.append((start + length, start + length, " " + lake.pin(pinned[key])))
    if not pinned:
        raise LakeError(f"a reference node reads at least one lake table ({ALIAS}.<schema>.<table>)")
    out = data
    for start, end, text in sorted(edits, key=lambda e: (e[0], e[1]), reverse=True):
        out = out[:start] + text.encode("utf-8") + out[end:]
    resolved = out.decode("utf-8").strip()
    described = con.execute(f"describe {resolved}").fetchall()
    return {
        MARKER: 1,
        "lake": name,
        "sql": resolved,
        "snapshots": {k: (v if isinstance(v, int) else str(v)) for k, v in sorted(pinned.items())},
        "columns": [{"name": r[0], "type": r[1]} for r in described],
    }


def is_reference(value: Any) -> bool:
    return isinstance(value, dict) and value.get(MARKER) == 1 and isinstance(value.get("sql"), str)


def expand(attached: Attached, record: dict[str, Any], dep: str) -> str:
    """The SQL that reads upstream ``dep``'s reference: its pinned SQL, once
    its lake is attached and every snapshot it pins is checked to be there."""
    lake = attached.attach(str(record.get("lake") or ""))
    for key, snap in (record.get("snapshots") or {}).items():
        schema, _, table = str(key).partition(".")
        try:
            have = lake.snapshots(attached.con, ALIAS, schema, table)
        except Exception as e:
            raise LakeError(f"could not list the snapshots of {ALIAS}.{key} for {dep}: {type(e).__name__}: {e}") from e
        if have is not None and str(snap) not in have:
            raise LakeError(
                f"upstream {dep} pins {ALIAS}.{key} at snapshot {snap}, which the lake no longer has "
                f"(expired or compacted away). Run {dep} again to pin the current snapshot."
            )
    return str(record["sql"])
