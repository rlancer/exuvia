"""What the SQL editors complete: the tables and columns a query over the
outputs can read, and DuckDB's own functions, keywords and types.

The DuckDB UI completes from DuckDB itself: its catalog for tables and
columns, ``duckdb_functions()`` for the functions with their documentation.
exuvia does the same, from the catalog functions DuckDB is built with (its
``sql_auto_complete`` is an extension it downloads on first use, which the
locked outputs sandbox and an offline install cannot do). The editor
(``ui/src/sqlComplete.ts``) picks among them by where the cursor is.
"""

from __future__ import annotations

import re
from functools import cache
from typing import Any

# A function the editor offers by name: operators (``+``, ``~~``) and
# DuckDB's internal helpers (``__internal_…``) are left out.
_NAMED = re.compile(r"^[a-z][a-z0-9_]*$")
# One collation function per locale (``collate_nb_no``, ``icu_collate_zh_mo``):
# about a hundred names that would crowd every list, and are written as
# ``COLLATE nb_no`` anyway.
_COLLATIONS = re.compile(r"^(icu_)?collate_")
# Overloads shown for one function; DuckDB has dozens for some (``sum``).
_SIGNATURES = 4
# Arguments shown in one signature.
_ARGS = 5
_KINDS = {"macro": "scalar", "table_macro": "table"}


@cache
def dictionary() -> dict[str, Any]:
    """DuckDB's functions (``{name, kind, signatures, description,
    example}``; kind is scalar, aggregate, window or table), keywords (and
    the reserved ones) and type names: the same for every project, so read
    once per process."""
    from .outputs import _FORBIDDEN_FUNCTIONS, outputs_connection

    con = outputs_connection(spatial=True)
    try:
        rows = con.execute(
            "select function_name, function_type, parameters, parameter_types, varargs, return_type, "
            "description, examples from duckdb_functions() "
            "where function_type <> 'pragma' and schema_name in ('main', 'pg_catalog') "
            "order by function_name, function_oid"
        ).fetchall()
        functions: dict[str, dict[str, Any]] = {}
        for raw_name, kind, params, types, varargs, returns, description, examples in rows:
            name = raw_name.lower()
            if not _NAMED.match(name) or _COLLATIONS.match(name) or name in _FORBIDDEN_FUNCTIONS:
                continue
            f = functions.setdefault(
                name,
                {"name": name, "kind": _KINDS.get(kind, kind), "signatures": [], "description": None, "example": None},
            )
            sig = _signature(name, params or [], types or [], varargs, returns)
            if sig not in f["signatures"] and len(f["signatures"]) < _SIGNATURES:
                f["signatures"].append(sig)
            f["description"] = f["description"] or description
            f["example"] = f["example"] or next(iter(examples or []), None)
        words = con.execute("select keyword_name, keyword_category from duckdb_keywords() order by 1").fetchall()
        types = [
            t
            for (t,) in con.execute(
                "select distinct type_name from duckdb_types() where schema_name = 'main' order by 1"
            ).fetchall()
            if _NAMED.match(t) or " " in t
        ]
    finally:
        con.close()
    return {
        "functions": list(functions.values()),
        "keywords": [k for k, _ in words],
        # A column of one of these names is written in double quotes.
        "reserved": [k for k, category in words if category == "reserved"],
        "types": types,
    }


def _signature(name: str, params: list[str], types: list[str], varargs: str | None, returns: str | None) -> str:
    """``name(a TYPE, b TYPE, ...) → RETURNS`` as DuckDB's docs write it."""
    args = []
    for i, p in enumerate(params):
        t = types[i] if i < len(types) else ""
        args.append(f"{p} {t}" if t and t != "ANY" else p)
    if len(args) > _ARGS:  # a reader's named options (read_parquet has twenty)
        args = [*args[:_ARGS], "…"]
    elif varargs:
        args.append(f"{varargs}...")
    out = f"{name}({', '.join(args)})"
    return f"{out} → {returns}" if returns and returns != "INVALID" else out


def tables(con: Any) -> list[dict[str, Any]]:
    """The tables a query on the outputs connection ``con`` can read, with
    their columns in order: ``{schema, name, columns: [{name, type}]}``,
    schema null for ``main`` (a node with one table) and the node's name
    for one with several. The ``"<node>.<part>"`` alias views are left out:
    ``<node>.<part>`` names the same table."""
    rows = con.execute(
        "select table_schema, table_name, column_name, data_type from information_schema.columns "
        "where table_catalog = current_database() and table_schema not in ('information_schema', 'pg_catalog') "
        "order by table_schema, table_name, ordinal_position"
    ).fetchall()
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for schema, table, column, kind in rows:
        if schema == "main" and "." in table:
            continue
        t = out.setdefault(
            (schema, table), {"schema": None if schema == "main" else schema, "name": table, "columns": []}
        )
        t["columns"].append({"name": column, "type": kind})
    return list(out.values())
