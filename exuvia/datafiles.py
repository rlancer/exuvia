"""A look into a project's data files (``data/orders.csv``) for whoever
writes a node on one: the agent's ``read_data_file`` tool.

An agent that cannot see the file guesses what is in it, and a wrong guess
fails nothing: ``status != 'canceled'`` keeps every row of a file that says
``cancelled`` (#715). So the answer is, beside the first rows, each column's
values with how often they occur.

``query_data`` stays unable to open files: a project's viewers may call it,
and they see outputs, not the files these are made from. This tool is for
editors, and it reads table files only: CSV and Parquet anywhere in the
project, JSON under ``data/``, where a project's settings and keys are not.
Files and folders whose name starts with a dot are never listed or read.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

TABLES = (".csv", ".tsv", ".parquet", ".csv.gz", ".tsv.gz")
JSON = (".json", ".jsonl", ".ndjson", ".json.gz", ".jsonl.gz", ".ndjson.gz")
DATA_DIR = "data"
_SKIP = frozenset({"node_modules", "__pycache__", "venv", "views"})
LIST_MAX = 200
ROWS_MAX = 100_000  # rows the summary is made from
COLUMNS_MAX = 60
VALUES_MAX = 20  # a column with more distinct values is given as its range
TEXT_MAX = 200
# In every answer: a model that has seen a file's values writes for exactly
# those (`status <> 'cancelled'`), where one that has not lowercases first.
NEXT_FILE = (
    "This is the file as it is now; the next one may differ. In the node: remove duplicate rows first, from the rows as "
    "they are in the file; in a condition, compare text trimmed and lowercased (lower(trim(col)) = ...), but return the "
    "values as the file has them; cast dates and numbers yourself; and say what happens to nulls (`<>` drops them)."
)


def _readable(rel: str) -> bool:
    parts, name = rel.split("/"), rel.lower()
    if any(p.startswith(".") for p in parts) or any(p in _SKIP for p in parts[:-1]):
        return False
    return name.endswith(TABLES) or (name.endswith(JSON) and parts[0] == DATA_DIR and len(parts) > 1)


def looks_like_data(text: str) -> bool:
    """Whether ``text`` (a path, or SQL naming one) is after a data file."""
    return any(ext in text.lower() for ext in (*TABLES, *JSON))


def listing(root: Path) -> dict[str, Any]:
    """The data files in the project at ``root``, by path."""
    found: list[dict[str, Any]] = []
    for folder, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in _SKIP)
        for name in names:
            path = Path(folder, name)
            rel = path.relative_to(root).as_posix()
            if _readable(rel) and _inside(root, path):
                found.append({"path": rel, "bytes": path.stat().st_size})
    found.sort(key=lambda f: f["path"])
    return {"files": found[:LIST_MAX], **({"total": len(found)} if len(found) > LIST_MAX else {})}


def _inside(root: Path, path: Path) -> bool:
    """Whether ``path`` is a file whose real place is in the project, and one
    that may be read there (a link can lead out, or to a hidden file)."""
    try:
        rel = path.resolve(strict=True).relative_to(root.resolve())
    except (OSError, ValueError):
        return False
    return path.is_file() and _readable(rel.as_posix())


def _short(value: Any) -> Any:
    if isinstance(value, str) and len(value) > TEXT_MAX:
        return value[:TEXT_MAX] + f"… ({len(value)} characters)"
    return value if value is None or isinstance(value, (bool, int, float, str)) else _short(str(value))


def look(root: Path, rel: str) -> dict[str, Any]:
    """What is in the data file ``rel``. Raises ValueError, saying why, when
    it is not one that can be read."""
    import duckdb

    from .outputs import _lit, lock_outputs, outputs_connection

    rel = rel.replace("\\", "/").removeprefix("./")
    path = root / rel
    if rel.lower().endswith((".xlsx", ".xls")):
        raise ValueError(f"{rel} is a workbook: read it in a Python node (pandas.read_excel) and look at that node's output")
    if not _readable(rel) or ".." in rel.split("/"):
        raise ValueError(
            f"{rel} is not a data file this reads: CSV, TSV and Parquet in the project, and JSON under {DATA_DIR}/. "
            "With no `path` this lists them"
        )
    if not _inside(root, path):
        raise ValueError(f"no data file {rel} in this project; with no `path` this lists them")
    real, kind = str(path.resolve()), rel.lower().removesuffix(".gz").rsplit(".", 1)[-1]
    source = {
        "csv": "read_csv({})", "tsv": "read_csv({}, delim='\t')", "parquet": "read_parquet({})",
    }.get(kind, "read_json({})").format(_lit(real))
    out: dict[str, Any] = {"path": rel, "bytes": path.stat().st_size}
    con = outputs_connection()
    try:
        lock_outputs(con, [real])  # nothing else on this machine, and no network
        create = f"create temp table t as select * from {{}} limit {ROWS_MAX + 1}"
        try:
            con.execute(create.format(source))
        except duckdb.Error as e:
            if kind not in ("csv", "tsv"):
                raise
            # A value further down that is not of the type the first rows had.
            con.execute(create.format(source[:-1] + ", all_varchar=true, ignore_errors=true)"))
            out["note"] = f"its columns are read as text, and rows that do not parse are left out: {_short(str(e))}"
        n = con.execute("select count(*) from t").fetchone()[0]
        if n <= ROWS_MAX:
            out["rows"] = n
        else:
            out["rows"] = (
                con.execute(f"select count(*) from {source}").fetchone()[0] if kind == "parquet" else f"more than {ROWS_MAX}"
            )
            out["note"] = " ".join(filter(None, [out.get("note"), f"The values are those of the first {ROWS_MAX} rows."]))
        columns = [(r[0], r[1]) for r in con.execute("describe t").fetchall()]
        described = [_column(con, name, type_) for name, type_ in columns[:COLUMNS_MAX]]
        # Ahead of the columns: at the end of a long answer it is read past.
        check = [note for c in described for note in _spellings(c["name"], [v["value"] for v in c.get("values", [])])]
        if check:
            out["check"] = check
        out["for_the_node"] = NEXT_FILE
        out["columns"] = described
        if len(columns) > COLUMNS_MAX:
            out["more_columns"] = [name for name, _ in columns[COLUMNS_MAX:]]
        shown = [name for name, _ in columns[:COLUMNS_MAX]]
        rows = con.execute(f"select {', '.join(map(_name, shown))} from t limit 5").fetchall() if shown else []
        out["first_rows"] = [dict(zip(shown, map(_short, r), strict=True)) for r in rows]
    except duckdb.Error as e:
        raise ValueError(f"{rel} cannot be read as {kind}: {_short(str(e))}") from e
    finally:
        con.close()
    return out


def _spellings(column: str, values: list[Any]) -> list[str]:
    """What to say of the values that are one word written differently: by
    case, spaces, punctuation or a doubled letter (``cancelled``,
    ``CANCELED``). It says what a filter on them needs: a model that was only
    shown both lowercased the column, compared it with one of them, and said
    that it had covered the two."""
    groups: dict[str, list[str]] = {}
    for v in values:
        if isinstance(v, str) and re.search(r"[^\W\d_]", v):
            word = re.sub(r"[\W_]+", "", v.casefold())
            groups.setdefault(re.sub(r"([^\W\d_])\1+", r"\1", word), []).append(_short(v))
    out = []
    for g in groups.values():
        if len(g) > 1:
            names = ", ".join(map(_text, g))
            forms = sorted({v.strip().lower() for v in g})
            out.append(
                f"{column}: {names} look like one value written {len(g)} ways. "
                f"Compare lower(trim({_name(column)})) in ({', '.join(map(_text, forms))})"
                + ("; lower() alone leaves them different" if len(forms) > 1 else "")
            )
    return out


def _text(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _name(column: str) -> str:
    return '"' + column.replace('"', '""') + '"'


def _column(con: Any, name: str, type_: str) -> dict[str, Any]:
    col = _name(name)
    nulls, distinct = con.execute(f"select count(*) - count({col}), count(distinct {col}) from t").fetchone()
    out: dict[str, Any] = {"name": name, "type": type_ if len(type_) <= TEXT_MAX else type_[:TEXT_MAX] + "…"}
    if nulls:
        out["nulls"] = nulls
    out["distinct"] = distinct
    if 0 < distinct <= VALUES_MAX:
        found = con.execute(f"select {col}, count(*) n from t where {col} is not null group by 1 order by n desc, 1").fetchall()
        out["values"] = [{"value": _short(v), "rows": n} for v, n in found]
    elif distinct:
        low, high = con.execute(f"select min({col}), max({col}) from t").fetchone()
        out["min"], out["max"] = _short(low), _short(high)
    return out
