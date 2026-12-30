"""How an editable table is declared, and which values its columns take.

A node with ``editable={...}`` is a table people fill in (tables.py). This
module reads the declaration, checks one value or one row against it, and
says what a row holds once it is published. It opens nothing and stores
nothing, so the project's parser can use it on every load.

A row is kept as a JSON object of the columns somebody has set. A column that
is not in it was never set, which is not the same as one set to null: that is
what tells "no override" from "overridden with nothing" (``override``).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import UTC, date, datetime
from typing import Any, Iterable

NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,62}")
MAX_COLUMNS = 50
MAX_CHOICES = 500
MAX_TEXT = 10_000  # characters in one cell
MAX_KEY_TEXT = 500
MAX_INT = 2**53 - 1  # what JSON in a browser still holds exactly
IS_SET = "_is_set"

# What a declaration may call a type -> what it is here.
TYPES = {
    "text": "text", "str": "text", "string": "text", "varchar": "text",
    "integer": "integer", "int": "integer", "bigint": "integer",
    "number": "number", "float": "number", "double": "number",
    "boolean": "boolean", "bool": "boolean",
    "date": "date",
    "datetime": "datetime", "timestamp": "datetime",
}
KEY_TYPES = ("text", "integer", "date")
APPLY = ("auto", "manual")
_COLUMN_KEYS = {"type", "choices", "default", "required", "override", "help"}


def _choices(name: str, value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)) or not value or len(value) > MAX_CHOICES:
        raise ValueError(f"`editable`: the choices of {name} are a list of 1 to {MAX_CHOICES} texts.")
    out = list(value)
    if any(not isinstance(c, str) or not c.strip() or len(c) > 200 for c in out) or len(set(out)) != len(out):
        raise ValueError(f"`editable`: each choice of {name} is a different, non-empty text of up to 200 characters.")
    return out


def _column(name: str, value: Any, key: list[str]) -> dict[str, Any]:
    if isinstance(value, str):
        value = {"type": value}
    elif isinstance(value, (list, tuple)):
        value = {"choices": value}
    if not isinstance(value, dict):
        raise ValueError(f"`editable`: {name} is a type (\"text\"), a list of choices, or a dict of settings, not {value!r}.")
    if unknown := set(value) - _COLUMN_KEYS:
        raise ValueError(f"`editable`: {name} has unknown settings {', '.join(sorted(map(str, unknown)))} (it takes {', '.join(sorted(_COLUMN_KEYS))}).")
    choices = _choices(name, value["choices"]) if value.get("choices") is not None else None
    said = value.get("type", "text" if choices else None)
    kind = TYPES.get(said.strip().lower()) if isinstance(said, str) else None
    if kind is None:
        raise ValueError(f"`editable`: {name} has type {said!r}; it is one of text, integer, number, boolean, date, datetime.")
    if choices and kind != "text":
        raise ValueError(f"`editable`: {name} has choices, so it is text, not {kind}.")
    for flag in ("required", "override"):
        if not isinstance(value.get(flag, False), bool):
            raise ValueError(f"`editable`: {name}'s {flag} is True or False.")
    is_key = name in key
    if is_key and kind not in KEY_TYPES:
        raise ValueError(f"`editable`: {name} is in the key, so it is text, integer or date, not {kind}.")
    if is_key and (value.get("override") or value.get("default") is not None):
        raise ValueError(f"`editable`: {name} is in the key, so it takes no default and no override.")
    if value.get("override") and (value.get("required") or value.get("default") is not None):
        raise ValueError(f"`editable`: {name} is an override, set only where somebody sets it: it takes no default and is not required.")
    text = value.get("help") or ""
    if not isinstance(text, str) or len(text) > 500:
        raise ValueError(f"`editable`: {name}'s help is a text of up to 500 characters.")
    col = {
        "name": name, "type": kind, "choices": choices, "default": None, "key": is_key,
        "required": bool(is_key or value.get("required")), "override": bool(value.get("override")), "help": text.strip(),
    }
    if value.get("default") is not None:
        try:
            col["default"] = check_value(col, value["default"])
        except ValueError as e:
            raise ValueError(f"`editable`: the default of {name}: {e}.") from None
    return col


def parse(columns: Any, key: list[str], rows_from: Any, apply: Any, agents: Any = False) -> dict[str, Any]:
    """The declaration as the rest of exuvia reads it: ``columns`` in order,
    ``rows_from`` (the node whose rows it is about, or None), ``show`` (its
    columns to show beside, or None), ``apply`` and ``agents`` (whether agents
    may change its rows). ValueError says what is wrong."""
    if not isinstance(columns, dict) or not columns or len(columns) > MAX_COLUMNS:
        raise ValueError(f"`editable` is a dict of 1 to {MAX_COLUMNS} columns, e.g. {{\"ticker\": \"text\", \"note\": \"text\"}}.")
    if not key:
        raise ValueError("An editable table needs a `key`: the columns that say which row is which.")
    for name in columns:
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise ValueError(f"`editable`: a column's name is letters, digits and _, up to 63 of them, not {name!r}.")
    if missing := [k for k in key if k not in columns]:
        raise ValueError(f"`key` names {', '.join(missing)}, which `editable` doesn't declare.")
    cols = [_column(name, value, key) for name, value in columns.items()]
    if len(cols) == len(key):
        raise ValueError("An editable table needs a column besides its key: there is nothing to fill in.")
    names = [n.lower() for c in cols for n in ((c["name"], c["name"] + IS_SET) if c["override"] else (c["name"],))]
    if twice := sorted({n for n in names if names.count(n) > 1}):
        raise ValueError(f"`editable`: two columns would be named {', '.join(twice)} (an override also publishes <name>{IS_SET}).")
    show = None
    if isinstance(rows_from, dict):
        if set(rows_from) - {"node", "show"}:
            raise ValueError("`rows_from` is a node's name, or {\"node\": ..., \"show\": [columns]}.")
        show, rows_from = rows_from.get("show"), rows_from.get("node")
        if show is not None and (not isinstance(show, list) or not all(isinstance(s, str) and s for s in show)):
            raise ValueError("`rows_from`: `show` is a list of the node's columns to show.")
    if rows_from is not None and (not isinstance(rows_from, str) or not rows_from.strip()):
        raise ValueError("`rows_from` names the node whose rows the table is about.")
    if apply not in APPLY:
        raise ValueError(f"`apply` is \"auto\" (edits are published by themselves) or \"manual\" (when somebody presses Apply), not {apply!r}.")
    if not isinstance(agents, bool):
        raise ValueError(f"`agents` is True (agents may change the rows too) or False (only people), not {agents!r}.")
    # In the order `key` gives: what the published rows are sorted by.
    return {"columns": cols, "key": list(key), "rows_from": rows_from.strip() if rows_from else None, "show": show, "apply": apply, "agents": agents}


def version(spec: dict[str, Any]) -> str:
    """A name for what the declaration makes of the same rows: changes when
    publishing them again could give another table, or be refused."""
    said = [spec["key"], [[c[k] for k in ("name", "type", "choices", "default", "required", "override")] for c in spec["columns"]]]
    return hashlib.sha256(json.dumps(said, sort_keys=True).encode()).hexdigest()[:16]


# -- values ---------------------------------------------------------------------

def check_value(col: dict[str, Any], v: Any) -> Any:
    """``v`` as the column keeps it. ValueError, in words for a person, when it can't."""
    kind = col["type"]
    if v is None:
        if col.get("required"):
            raise ValueError("needs a value")
        return None
    if kind == "text":
        if not isinstance(v, str):
            raise ValueError("must be text")
        most = MAX_KEY_TEXT if col.get("key") else MAX_TEXT
        if len(v) > most:
            raise ValueError(f"can have up to {most:,} characters")
        try:
            v.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError("has characters that can't be stored") from None
        if col.get("choices"):
            if v not in col["choices"]:
                some = ", ".join(col["choices"][:8]) + (", ..." if len(col["choices"]) > 8 else "")
                raise ValueError(f"must be one of {some}")
        elif col.get("required") and not v.strip():
            raise ValueError("needs a value")
        return v
    if kind == "boolean":
        if not isinstance(v, bool):
            raise ValueError("must be yes or no")
        return v
    if kind in ("integer", "number"):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError("must be a whole number" if kind == "integer" else "must be a number")
        if isinstance(v, float) and not math.isfinite(v):
            raise ValueError("must be a number")
        if kind == "integer":
            if v != int(v):
                raise ValueError("must be a whole number")
            if abs(int(v)) > MAX_INT:
                raise ValueError(f"must be a whole number up to {MAX_INT:,}")
            return int(v)
        try:
            return float(v)
        except OverflowError:
            raise ValueError("is too large") from None
    if not isinstance(v, str):
        raise ValueError("must be a date, as 2027-01-31" if kind == "date" else "must be a date and time, as 2027-01-31T09:30")
    if kind == "date":
        try:
            if len(v) != 10:
                raise ValueError
            return date.fromisoformat(v).isoformat()
        except ValueError:
            raise ValueError("must be a date, as 2027-01-31") from None
    try:
        at = datetime.fromisoformat(v)
        if at.tzinfo is not None:  # kept as the rest of a project's times are: UTC, without a zone
            at = at.astimezone(UTC).replace(tzinfo=None)
        return at.isoformat(timespec="seconds")
    except (ValueError, OverflowError):
        raise ValueError("must be a date and time, as 2027-01-31T09:30") from None


_YES, _NO = {"true", "yes", "y", "1"}, {"false", "no", "n", "0"}


def from_text(col: dict[str, Any], text: str) -> Any:
    """What somebody pasted for the column, as a value. ValueError as ``check_value``'s."""
    kind, s = col["type"], text.strip()
    if kind == "text":
        if col.get("choices"):  # typed by hand somewhere else: the case is not the point
            s = next((c for c in col["choices"] if c.lower() == s.lower()), s)
            return check_value(col, s)
        return check_value(col, s if col.get("key") else text)
    if kind == "boolean":
        if s.lower() in _YES | _NO:
            return s.lower() in _YES
        raise ValueError("must be yes or no")
    if kind in ("integer", "number"):
        # 1,234.5 as a spreadsheet shows it; 1,5 is not guessed at.
        plain = s.replace(",", "") if re.fullmatch(r"[+-]?\d{1,3}(,\d{3})+(\.\d+)?", s) else s
        try:
            n = int(plain) if re.fullmatch(r"[+-]?\d+", plain) else float(plain)
        except ValueError:
            raise ValueError("must be a whole number" if kind == "integer" else "must be a number") from None
        return check_value(col, n)
    return check_value(col, s)


# -- rows -----------------------------------------------------------------------

def row_key(spec: dict[str, Any], values: dict[str, Any]) -> str:
    """The row's name in the database: its key columns as JSON, names included,
    so rows kept under another key are never taken for this one's."""
    return json.dumps({k: values[k] for k in sorted(spec["key"])}, sort_keys=True, separators=(",", ":"))


def row_errors(spec: dict[str, Any], data: dict[str, Any]) -> list[dict[str, str]]:
    """What in a whole row the declaration doesn't allow: ``{column, message}``
    each. Columns it doesn't declare (any more) are passed over: they are kept."""
    out = []
    for col in spec["columns"]:
        if col["name"] in data:
            value = data[col["name"]]
        elif col["override"] or not col["required"] or col["default"] is not None:
            continue
        else:
            value = None
        try:
            check_value(col, value)
        except ValueError as e:
            out.append({"column": col["name"], "message": str(e)})
    return out


def with_defaults(spec: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    """A new row with the defaults of what was not set."""
    return {**{c["name"]: c["default"] for c in spec["columns"] if c["default"] is not None}, **data}


def arrow_schema(spec: dict[str, Any]) -> Any:
    """The published table's columns: the declared ones, and for each override
    whether it is set (``<name>_is_set``)."""
    import pyarrow as pa

    kinds = {
        "text": pa.string(), "integer": pa.int64(), "number": pa.float64(), "boolean": pa.bool_(),
        "date": pa.date32(), "datetime": pa.timestamp("ms"),
    }
    fields = []
    for c in spec["columns"]:
        fields.append((c["name"], kinds[c["type"]]))
        if c["override"]:
            fields.append((c["name"] + IS_SET, pa.bool_()))
    return pa.schema(fields)


def arrow_table(spec: dict[str, Any], rows: Iterable[dict[str, Any]]) -> Any:
    """The rows as published, sorted by the key: the same rows are the same file."""
    import pyarrow as pa

    out = []
    for data in rows:
        r: dict[str, Any] = {}
        for c in spec["columns"]:
            v = data.get(c["name"], c["default"])
            if v is not None and c["type"] == "date":
                v = date.fromisoformat(v)
            elif v is not None and c["type"] == "datetime":
                v = datetime.fromisoformat(v)
            r[c["name"]] = v
            if c["override"]:
                r[c["name"] + IS_SET] = c["name"] in data
        out.append(r)
    out.sort(key=lambda r: tuple(r[k] for k in spec["key"]))
    return pa.Table.from_pylist(out, schema=arrow_schema(spec))
