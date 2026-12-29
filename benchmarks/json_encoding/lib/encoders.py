"""The JSON writers under test. Each has two forms:

* ``raw``: the library's own call, with the options closest to today's format;
* ``exact``: a drop-in for ``exuvia.outputs.encode_json``, which writes the
  same values as today, taking the columns the library would write
  differently through Python first.

``None`` stands for a library that is not installed.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from exuvia import outputs
from exuvia.outputs import _json_default, encode_json, json_value

try:
    import orjson
except ImportError:
    orjson = None
try:
    import msgspec
except ImportError:
    msgspec = None
try:
    import ujson
except ImportError:
    ujson = None
try:
    import rapidjson
except ImportError:
    rapidjson = None
import pydantic_core

Encode = Callable[[Any], bytes]


def default(v: Any) -> Any:
    """What a value the library cannot write becomes: ``json_value``'s."""
    if isinstance(v, Decimal):
        return format(v, "f")
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    return str(v)


# -- raw -----------------------------------------------------------------------
def raw_orjson(c: Any) -> bytes:
    return orjson.dumps(c, default=_json_default)


def raw_stdlib(c: Any) -> bytes:
    return json.dumps(c, ensure_ascii=False, allow_nan=False, separators=(",", ":"), default=default).encode()


def raw_msgspec(c: Any) -> bytes:
    return msgspec.json.encode(c, enc_hook=default)


def raw_pydantic(c: Any) -> bytes:
    return pydantic_core.to_json(c, inf_nan_mode="null", fallback=default)


def raw_ujson(c: Any) -> bytes:
    return ujson.dumps(
        c, ensure_ascii=False, escape_forward_slashes=False, allow_nan=False, separators=(",", ":"), default=default
    ).encode()


def raw_rapidjson(c: Any) -> bytes:
    return rapidjson.dumps(
        c, ensure_ascii=False, allow_nan=False, default=default, datetime_mode=rapidjson.DM_ISO8601
    ).encode()


# -- exact ---------------------------------------------------------------------
def before(c: Any) -> bytes:
    """A Python pass over every value, then json.dumps: what a native encoder replaced."""
    return json.dumps(
        json_value(c), ensure_ascii=False, allow_nan=False, separators=(",", ":"), default=str
    ).encode()


def through_python(content: dict[str, Any], types: re.Pattern[str]) -> dict[str, Any]:
    """``content`` with the columns whose DuckDB type matches written by
    ``json_value``, and the other columns left alone."""
    at = [i for i, c in enumerate(content["columns"]) if types.search(c["type"])]
    if not at:
        return content
    rows = []
    for r in content["rows"]:
        cells = list(r)
        for i in at:
            cells[i] = json_value(cells[i])
        rows.append(cells)
    return {**content, "rows": rows}


def is_table(c: Any) -> bool:
    return isinstance(c, dict) and isinstance(c.get("columns"), list) and isinstance(c.get("rows"), list)


FLOATS = re.compile(r"DOUBLE|FLOAT")
SMALL_DECIMAL = r"DECIMAL\(\d+,(?:[7-9]|[1-3]\d)\)"  # str() may write 1E-7


def orjson_exact(content: Any) -> bytes:
    """The ``encode_json`` that orjson wrote, until pydantic_core did."""
    cols = content.get("columns") if isinstance(content, dict) else None
    try:
        if isinstance(cols, list) and any("TIME ZONE" in c["type"] for c in cols):
            return orjson.dumps(
                content,
                default=lambda v: v.isoformat() if isinstance(v, (datetime, date, time)) else _json_default(v),
                option=orjson.OPT_PASSTHROUGH_DATETIME,
            )
        return raw_orjson(content)
    except orjson.JSONEncodeError:
        return before(content)


def exact(raw: Encode, types: str, *, nan: bool) -> Encode:
    """``raw`` for a table answer, with the columns of ``types`` through
    Python first. ``nan``: ``raw`` writes NaN as null itself; if not, the
    float columns go through Python once it refuses one. Other content (a
    JSON output, a project's state) has no column types to go by and holds
    only JSON's own types: ``raw`` writes it, or Python if it refuses."""
    pattern = re.compile(types)

    def encode(content: Any) -> bytes:
        if not is_table(content):
            try:
                return raw(content)
            except Exception:  # noqa: BLE001 - each library has its own errors
                return before(content)
        ready = through_python(content, pattern)
        try:
            return raw(ready)
        except Exception:  # noqa: BLE001 - each library has its own errors
            pass
        if not nan:
            try:
                return raw(through_python(ready, FLOATS))
            except Exception:  # noqa: BLE001 - as above
                pass
        return before(content)

    return encode


RAW: dict[str, Encode | None] = {
    "pydantic_core": raw_pydantic,
    "orjson": raw_orjson if orjson else None,
    "msgspec": raw_msgspec if msgspec else None,
    "stdlib": raw_stdlib,
    "ujson": raw_ujson if ujson else None,
    "rapidjson": raw_rapidjson if rapidjson else None,
}
WRITTEN_DIFFERENTLY = r"TIME ZONE|INTERVAL|BLOB|VARIANT|MAP\(|" + SMALL_DECIMAL
EXACT: dict[str, Encode | None] = {
    "pydantic_core": encode_json,
    "orjson": orjson_exact if orjson else None,
    "msgspec": exact(raw_msgspec, WRITTEN_DIFFERENTLY, nan=True) if msgspec else None,
    "stdlib": exact(raw_stdlib, r"MAP\(", nan=False),
    "ujson": exact(raw_ujson, r"MAP\(|DECIMAL", nan=False) if ujson else None,
    "rapidjson": exact(raw_rapidjson, r"MAP\(|TIME ZONE|BLOB", nan=False) if rapidjson else None,
    "before": before,
}


def installed(encoders: dict[str, Encode | None]) -> dict[str, Encode]:
    return {name: f for name, f in encoders.items() if f is not None}


# -- DuckDB writes the rows ----------------------------------------------------
PLAIN = re.compile(r"(BOOLEAN|U?(TINY|SMALL|BIG)INT|U?INTEGER|VARCHAR)((\[\])*)")


def _expression(i: int, kind: str) -> str | None:
    """Column ``i`` as today's JSON value, or None for a type not covered."""
    c = f"#{i}"
    if PLAIN.fullmatch(kind):
        return c
    if kind in ("DOUBLE", "FLOAT"):
        return f"case when isfinite({c}) then {c}::double end"
    if kind.startswith("DECIMAL") and not kind.endswith("]"):
        return f"{c}::varchar"
    if kind == "DATE":
        return f"{c}::varchar"
    if kind == "TIMESTAMP":
        return (
            f"case when epoch_us({c}) % 1000000 = 0 then strftime({c}, '%Y-%m-%dT%H:%M:%S') "
            f"else strftime({c}, '%Y-%m-%dT%H:%M:%S.%f') end"
        )
    return None


class Written(list):
    """Rows DuckDB has already written as JSON, one string each."""


def json_table_duckdb(rel: Any, raw: bool, limit: int | None = None, offset: int = 0) -> dict[str, Any]:
    """``outputs.json_table`` with the rows written as JSON inside DuckDB,
    so none of their values becomes a Python object."""
    types = [str(t) for t in rel.types]
    cells = [_expression(i, t) for i, t in enumerate(types, 1)]
    if not raw or None in cells:
        return _json_table(rel, raw, limit, offset)
    columns = [{"name": c, "type": t} for c, t in zip(rel.columns, types, strict=True)]
    if limit is not None:
        rel = rel.limit(limit + 1, offset)
    rows = Written(r[0] for r in rel.select(f"json_array({', '.join(cells)})::varchar").fetchall())
    page = {}
    if limit is not None:
        page = {"truncated": len(rows) > limit, "limit": limit}
        rows = Written(rows[:limit])
    return {"columns": columns, "rows": rows, **page}


_json_table = outputs.json_table


def encode_written(content: Any) -> bytes:
    """``content`` whose rows may be ``Written``."""
    if not isinstance(content, dict) or not isinstance(content.get("rows"), Written):
        return EXACT["stdlib"](content)  # type: ignore[misc]
    parts = []
    for key, value in content.items():
        body = "[" + ",".join(value) + "]" if isinstance(value, Written) else raw_stdlib(value).decode()
        parts.append(f"{json.dumps(key)}:{body}")
    return ("{" + ",".join(parts) + "}").encode()


def same(a: Any, b: Any) -> bool:
    """Equal as JSON values read back, telling 1 from 1.0 and from true, and 0.0 from -0.0."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return list(a) == list(b) and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(map(same, a, b))
    if isinstance(a, float):
        return a == b and math.copysign(1, a) == math.copysign(1, b)
    return a == b
