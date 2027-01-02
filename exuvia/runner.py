"""Execute a single node in an isolated subprocess.

    python -m exuvia.runner <spec.json>
    python -m exuvia.runner --warm        # pre-warmed, reads spec path on stdin

The parent (``workspace.py``) streams this process's stdout/stderr as the run
log and reads the result from ``spec["result_path"]``. Running each node in
its own process gives crash isolation, clean log capture, killable timeouts,
and means a node can never corrupt the server's memory. Each process runs
exactly one node, so no module state leaks between runs; the warm mode only
moves the (often multi-second) pandas/duckdb import off the critical path.
"""

from __future__ import annotations

import dataclasses
import hashlib
import importlib.machinery
import importlib.util
import json
import math
import os
import re
import shutil
import sys
import tempfile
import traceback
import zipfile
from pathlib import Path
from typing import Any


def _unwrap_optional(hint: Any) -> Any:
    """Unwrap ``T | None`` / ``Optional[T]`` to ``T``."""
    import types
    import typing

    origin = typing.get_origin(hint)
    if origin is typing.Union or origin is types.UnionType:
        args = [a for a in typing.get_args(hint) if a is not type(None)]
        if len(args) == 1:
            return args[0]
    return hint


def _table_target(hint: Any) -> str | None:
    """Which table representation a parameter annotation asks for, or None for
    the default (pandas DataFrame). Recognizes ``duckdb.DuckDBPyRelation``,
    ``pyarrow.dataset.Dataset``, ``pyarrow.RecordBatchReader``,
    ``pyarrow.Table``, ``polars.LazyFrame`` and ``polars.DataFrame``."""
    hint = _unwrap_optional(hint)
    if hint is None:
        return None
    if isinstance(hint, str):
        text = hint.strip()
        for suffix in (" | None", "| None"):
            if text.endswith(suffix):
                text = text[: -len(suffix)].strip()
        for prefix_none in ("None | ", "None |"):
            if text.startswith(prefix_none):
                text = text[len(prefix_none) :].strip()
        name = text.rsplit(".", 1)[-1]
        prefix = text.partition(".")[0]
        if name == "DuckDBPyRelation":
            return "duckdb"
        if name == "LazyFrame" and prefix in ("polars", "pl", "LazyFrame"):
            return "polars_lazy"
        if name == "Dataset" and prefix in ("pyarrow", "ds", "dataset", "Dataset"):
            return "pyarrow_dataset"
        if name == "RecordBatchReader" and prefix in ("pyarrow", "pa", "RecordBatchReader"):
            return "pyarrow_reader"
        if name == "Table" and prefix in ("pyarrow", "pa"):
            return "pyarrow_table"
        if name == "DataFrame" and prefix in ("polars", "pl"):
            return "polars_frame"
        return None
    if not isinstance(hint, type):
        return None
    mod = getattr(hint, "__module__", "") or ""
    pkg = mod.partition(".")[0]
    name = hint.__name__
    if pkg in ("duckdb", "_duckdb") and name == "DuckDBPyRelation":
        return "duckdb"
    if pkg == "pyarrow":
        if name == "Dataset" and "dataset" in mod:
            return "pyarrow_dataset"
        if name == "RecordBatchReader":
            return "pyarrow_reader"
        if name == "Table":
            return "pyarrow_table"
    if pkg == "polars":
        if name == "LazyFrame":
            return "polars_lazy"
        if name == "DataFrame":
            return "polars_frame"
    return None


def _parquet_dataset(path: str | None, paths: list[str] | None) -> Any:
    """One Parquet file or a partitioned output's chunk files as a PyArrow
    Dataset, unifying schemas by name when chunks differ."""
    import pyarrow as pa
    import pyarrow.dataset as ds
    import pyarrow.parquet as pq

    if paths is not None:
        if not paths:
            return ds.dataset(pa.table({}))
        if len(paths) == 1:
            return ds.dataset(paths[0], format="parquet")
        unified = pa.unify_schemas([pq.read_schema(p) for p in paths], promote_options="permissive")
        return ds.dataset(list(paths), schema=unified, format="parquet")
    return ds.dataset(path, format="parquet")


# Warn in the run log before loading a Parquet table this big (on disk) into
# pandas, since compressed Parquet expands several times in memory and is the
# most common cause of worker OOMs. Flushed before reading so the hint is
# already in the log if the OOM killer strikes during the load.
LARGE_PANDAS_BYTES = 100 * 1024 * 1024


def _input_bytes(path: str | None, paths: list[str] | None) -> int:
    total = 0
    for p in (paths if paths is not None else ([path] if path else [])):
        try:
            total += os.path.getsize(p)
        except OSError:
            pass
    return total


def _warn_large_pandas(dep: str | None, size_bytes: int) -> None:
    if size_bytes < LARGE_PANDAS_BYTES:
        return
    who = dep or "upstream"
    mb = size_bytes / (1024 * 1024)
    print(
        f"exuvia: loading {who} ({mb:.0f} MB Parquet) as a pandas DataFrame; "
        f"annotate `{who}: duckdb.DuckDBPyRelation` (or use a .sql node) to read lazily without pandas",
        flush=True,
    )


def _load_table(
    path: str | None,
    paths: list[str] | None,
    target: str | None,
    *,
    dep: str | None = None,
) -> Any:
    """Read a table output (one Parquet file, or a partitioned output's chunk
    files) in the representation ``target`` asks for (default: pandas)."""
    if target is None:
        if paths is not None:
            if not paths:
                import pandas as pd

                return pd.DataFrame()
            _warn_large_pandas(dep, _input_bytes(None, paths))
            return read_files(paths).df()
        import pandas as pd

        _warn_large_pandas(dep, _input_bytes(path, None))
        return pd.read_parquet(path)

    if target == "duckdb":
        import duckdb

        if paths is not None:
            if not paths:
                who = f"upstream {dep}" if dep else "this upstream"
                raise ValueError(
                    f"{who} is a partitioned output with no partitions yet, so it has no columns DuckDB can read"
                )
            return duckdb.read_parquet(list(paths), union_by_name=True)
        return duckdb.read_parquet(path)

    if target == "pyarrow_dataset":
        return _parquet_dataset(path, paths)

    if target == "pyarrow_reader":
        import pyarrow as pa

        if paths is not None and not paths:
            return pa.RecordBatchReader.from_batches(pa.schema([]), [])
        return _parquet_dataset(path, paths).scanner().to_reader()

    if target == "pyarrow_table":
        import pyarrow as pa
        import pyarrow.parquet as pq

        if paths is not None:
            if not paths:
                return pa.table({})
            return read_files(paths).to_arrow_table()
        return pq.read_table(path)

    if target == "polars_lazy":
        import polars as pl

        if paths is not None:
            if not paths:
                return pl.LazyFrame()
            if len(paths) == 1:
                return pl.scan_parquet(paths[0])
            return pl.concat([pl.scan_parquet(p) for p in paths], how="diagonal_relaxed")
        return pl.scan_parquet(path)

    if target == "polars_frame":
        import polars as pl

        if paths is not None:
            if not paths:
                return pl.DataFrame()
            return pl.from_arrow(read_files(paths).to_arrow_table())
        return pl.read_parquet(path)

    raise ValueError(f"unknown table input target {target!r}")


def load_artifact(
    path: str | None,
    kind: str | None,
    paths: list[str] | None = None,
    *,
    hint: Any = None,
    scratch: Path | None = None,
    dep: str | None = None,
) -> Any:
    if paths is not None and kind == "table":  # a partitioned output: its chunk files
        return _load_table(None, paths, _table_target(hint), dep=dep)
    if not path or kind in (None, "none"):
        return None
    if kind == "table":
        return _load_table(path, None, _table_target(hint), dep=dep)
    if kind == "json":
        return json.loads(Path(path).read_text(encoding="utf-8"))
    if kind == "multi":
        part_hints = _part_hints(hint)
        return read_parts(path, hints=part_hints, scratch=scratch, dep=dep)
    if kind == "pickle":
        # Older exuvia pickled outputs it could not store as JSON. Loading a
        # pickle runs code, so they are never read; the workspace reports such
        # an output as stale, which re-runs its node before anything reads it.
        raise ValueError("this upstream output was saved with pickle, which exuvia no longer reads; re-run it")
    raise ValueError(f"unknown artifact kind {kind!r}")


def read_files(paths: list[str], con: Any = None) -> Any:
    """A partitioned output's chunk files (at least one) as one DuckDB relation."""
    import duckdb

    if con is None:
        return duckdb.read_parquet(list(paths), union_by_name=True)
    return con.read_parquet(list(paths), union_by_name=True)


# Table outputs use the current Parquet format, not pyarrow's
# compatibility defaults (v1 data pages, Snappy, no page index): every reader
# exuvia feeds (pyarrow, pandas, DuckDB) handles all of it.
PARQUET_OPTIONS: dict[str, Any] = {
    "version": "2.6",  # newest format version: nanosecond timestamps, all logical types
    "data_page_version": "2.0",
    "compression": "zstd",
    "write_page_index": True,  # column/offset indexes let readers skip pages
    "write_page_checksum": True,  # outputs travel to and from object storage
    "store_decimal_as_integer": True,  # spec-preferred encoding for small decimals
}


class UnsupportedOutput(TypeError):
    pass


# A node that returns several named outputs (a dict whose values include a
# DataFrame, or a dataclass / pydantic model with a DataFrame field) stores
# content-addressed parts under ``<node>/parts/<sha>.<ext>`` plus a canonical
# ``<aid>.manifest.json`` listing them, kind ``multi``. Legacy ``.zip`` runs
# remain readable through the same helpers.
PART_NAME = re.compile(r"^[a-z_][a-z0-9_]*$")
PART_EXT = {"table": "parquet", "json": "json"}
_ZIP_EPOCH = (1980, 1, 1, 0, 0, 0)


def is_manifest(path: str | Path) -> bool:
    return str(path).endswith(".manifest.json")


def read_manifest(path: str | Path) -> dict[str, Any]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("parts"), list):
        raise ValueError(f"invalid multi-output manifest: {path}")
    return data


def manifest_part_path(manifest_path: str | Path, entry: dict[str, Any]) -> Path:
    file_name = str(entry.get("file") or "")
    if not file_name or "/" in file_name or "\\" in file_name or file_name in (".", ".."):
        raise ValueError(f"invalid part file {file_name!r} in manifest")
    return Path(manifest_path).parent / "parts" / file_name


def manifest_part_rels(rel: str, manifest: Any) -> list[str]:
    """Project-relative ``<parent>/parts/<file>`` paths referenced by ``manifest``."""
    if not (isinstance(manifest, dict) and isinstance(manifest.get("parts"), list)):
        return []
    parent = Path(rel).parent.as_posix()
    out: list[str] = []
    for entry in manifest["parts"]:
        fname = entry.get("file") if isinstance(entry, dict) else None
        if isinstance(fname, str) and fname and "/" not in fname and "\\" not in fname and fname not in (".", ".."):
            out.append(f"{parent}/parts/{fname}")
    return out


def pack_manifest_zip(manifest_path: str | Path, dest: Path) -> None:
    """Build a deterministic ``<part>.parquet`` / ``<part>.json`` zip from a
    manifest and its local part files (used for HTTP ``.zip`` downloads and
    legacy remote-executor inputs)."""
    mpath = Path(manifest_path)
    manifest = read_manifest(mpath)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dest.parent, suffix=".zip.tmp")
    os.close(fd)
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:
            for entry in manifest["parts"]:
                part, kind = entry["name"], entry["kind"]
                src_file = manifest_part_path(mpath, entry)
                info = zipfile.ZipInfo(f"{part}.{PART_EXT[kind]}", date_time=_ZIP_EPOCH)
                info.compress_type = zipfile.ZIP_STORED
                info.external_attr = 0o644 << 16
                with open(src_file, "rb") as src, z.open(info, "w") as dst:
                    shutil.copyfileobj(src, dst)
        os.replace(tmp, dest)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def part_members(path: str | Path) -> list[tuple[str, str]]:
    """``(part, kind)`` for each member of a multi-output artifact, in order."""
    if is_manifest(path):
        return [(str(e["name"]), str(e["kind"])) for e in read_manifest(path)["parts"]]
    with zipfile.ZipFile(path) as z:
        return [_member_part(m) for m in z.namelist()]


def _member_part(member: str) -> tuple[str, str]:
    stem, _, ext = member.rpartition(".")
    kind = {v: k for k, v in PART_EXT.items()}.get(ext)
    if not kind or not PART_NAME.match(stem):
        raise ValueError(f"unexpected member {member!r} in a multi-output artifact")
    return stem, kind


def read_parts(
    path: str | Path,
    *,
    hints: dict[str, Any] | None = None,
    scratch: Path | None = None,
    dep: str | None = None,
) -> dict[str, Any]:
    """A multi-output artifact as ``{part: table | JSON value}``. Table parts
    default to pandas DataFrames; when ``hints`` names a lazy/Arrow/Polars
    type for a part, manifest parts are opened directly from disk (legacy zip
    members are extracted to ``scratch`` first)."""
    out: dict[str, Any] = {}
    if is_manifest(path):
        manifest = read_manifest(path)
        for entry in manifest["parts"]:
            part, kind = str(entry["name"]), str(entry["kind"])
            part_path = manifest_part_path(path, entry)
            if kind == "table":
                target = _table_target((hints or {}).get(part))
                part_label = f"{dep}.{part}" if dep else part
                out[part] = _load_table(str(part_path), None, target, dep=part_label)
            else:
                out[part] = json.loads(part_path.read_text(encoding="utf-8"))
        return out
    with zipfile.ZipFile(path) as z:
        for member in z.namelist():
            part, kind = _member_part(member)
            if kind == "table":
                target = _table_target((hints or {}).get(part))
                part_label = f"{dep}.{part}" if dep else part
                if target is not None and scratch is not None:
                    local = scratch / (dep or "_parts") / member
                    local.parent.mkdir(parents=True, exist_ok=True)
                    with z.open(member) as src, open(local, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    out[part] = _load_table(str(local), None, target, dep=part_label)
                else:
                    import pandas as pd

                    _warn_large_pandas(part_label, z.getinfo(member).file_size)
                    with z.open(member) as src:
                        out[part] = pd.read_parquet(src)
            else:
                out[part] = json.loads(z.read(member))
    return out


def _as_frame(value: Any) -> Any:
    """``value`` as a table when it is table-like, else None. pandas stays a
    pandas DataFrame (a Series becomes a one-column frame). pyarrow and
    polars become a pyarrow Table (see ``_as_arrow``), so their column types
    reach the Parquet file as they are: through pandas, an integer column
    with a null would turn float64, and decimals, nested types and time
    zones could change too. A lazy frame or a table from another library
    is made one of those first (see ``_materialized``). Anything else with
    ``to_pandas`` goes through pandas."""
    pd = sys.modules.get("pandas")
    if pd is not None:
        if isinstance(value, pd.DataFrame):
            return value
        if isinstance(value, pd.Series):
            return value.to_frame()
    if isinstance(value, type):
        return None
    value = _materialized(value)
    table = _as_arrow(value)
    if table is not None:
        return table
    if hasattr(value, "to_pandas"):
        import pandas as pd

        out = value.to_pandas()
        return out.to_frame() if isinstance(out, pd.Series) else out
    return None


def _is_duckdb_relation(value: Any) -> bool:
    """A DuckDB relation (``duckdb.sql(...)``, ``con.read_parquet(...)``)."""
    cls = type(value)
    return cls.__module__.partition(".")[0] in ("duckdb", "_duckdb") and cls.__name__ == "DuckDBPyRelation"


def _is_record_batch_reader(value: Any) -> bool:
    """A pyarrow RecordBatchReader (streams record batches one at a time)."""
    cls = type(value)
    return cls.__module__.partition(".")[0] == "pyarrow" and cls.__name__ == "RecordBatchReader"


def _is_lazy_polars(value: Any) -> bool:
    """A polars LazyFrame: a query plan with no data until ``collect()``."""
    return (
        type(value).__module__.partition(".")[0] == "polars"
        and not hasattr(value, "to_arrow")
        and callable(getattr(value, "collect", None))
    )


def _exports_arrow(value: Any) -> bool:
    """Whether ``value`` hands out its data through the Arrow PyCapsule
    interface (a DuckDB relation, a nanoarrow or arro3 table, a pyarrow
    RecordBatchReader, ...), and is not one of the values ``_as_frame``
    reads directly (pandas, polars, and pyarrow's in-memory tables and arrays,
    which all have ``to_pandas``)."""
    package = type(value).__module__.partition(".")[0]
    if package in ("pandas", "polars") or (package == "pyarrow" and hasattr(value, "to_pandas")):
        return False
    return hasattr(type(value), "__arrow_c_stream__") or hasattr(type(value), "__arrow_c_array__")


def _materialized(value: Any) -> Any:
    """A polars LazyFrame collected into a DataFrame, and any other object
    that exports Arrow data (``_exports_arrow``) read into a pyarrow Table,
    so its column types reach Parquet as they are. A stream of a type other
    than a struct (one column, not a table) is column ``0``, as an unnamed
    pyarrow array is. Anything else is returned as it was."""
    if _is_lazy_polars(value):
        return value.collect()
    if not _exports_arrow(value):
        return value
    import pyarrow as pa

    # Read the stream once (a DuckDB relation runs its query each time),
    # then decide whether it is a table: pa.table() refuses a non-struct one.
    if hasattr(type(value), "__arrow_c_stream__"):
        data = pa.chunked_array(value)
    else:
        data = pa.array(value)
    if pa.types.is_struct(data.type):
        return pa.Table.from_struct_array(data)
    return pa.table({"0": data})


def _as_arrow(value: Any) -> Any:
    """A pyarrow table, record batch, array or chunked array, or a polars
    DataFrame or Series (via ``to_arrow``), as a pyarrow Table; else None.
    A lone array or series is one column, named as pandas would name it
    (``0`` for an unnamed pyarrow array, the series' name for polars).

    A table made from a pandas frame with a real index (pandas metadata
    naming stored index columns) gives None, so it goes through pandas as
    it always has: its index becomes a column the way a DataFrame's does."""
    package = type(value).__module__.partition(".")[0]
    if package not in ("pyarrow", "polars"):
        return None
    import pyarrow as pa

    if package == "polars":
        if not hasattr(value, "to_arrow"):
            return None
        try:  # Arrow's long-standing types, not newer ones (string views) older pyarrow cannot write to Parquet
            import polars as pl

            arrow = value.to_arrow(compat_level=pl.CompatLevel.oldest())
        except (AttributeError, TypeError):  # a polars from before compat_level
            arrow = value.to_arrow()
        if isinstance(arrow, (pa.Array, pa.ChunkedArray)):
            arrow = pa.table({str(value.name): arrow})
    elif isinstance(value, (pa.Array, pa.ChunkedArray)):
        arrow = pa.table({"0": value})
    else:
        arrow = value
    if isinstance(arrow, pa.RecordBatch):
        arrow = pa.Table.from_batches([arrow])
    if not isinstance(arrow, pa.Table):
        return None
    index = (arrow.schema.pandas_metadata or {}).get("index_columns") or []
    if any(isinstance(c, str) for c in index):
        return None
    names = arrow.column_names
    if len(set(names)) != len(names):
        repeated = sorted({n for n in names if names.count(n) > 1})
        raise ValueError(f"Duplicate column names found: {repeated}")
    return arrow


def _is_arrow(table: Any) -> bool:
    """Whether a table from ``_as_frame`` is a pyarrow Table (else pandas)."""
    return type(table).__module__.partition(".")[0] == "pyarrow"


def _is_dataclass_instance(value: Any) -> bool:
    return dataclasses.is_dataclass(value) and not isinstance(value, type)


def _is_pydantic_instance(value: Any) -> bool:
    return not isinstance(value, type) and hasattr(value, "model_dump") and hasattr(type(value), "model_fields")


def _fields(value: Any) -> dict[str, Any] | None:
    """A dataclass's or pydantic model's fields (one level), else None."""
    if _is_dataclass_instance(value):
        return {f.name: getattr(value, f.name) for f in dataclasses.fields(value)}
    if _is_pydantic_instance(value):
        return {name: getattr(value, name) for name in type(value).model_fields}
    return None


def _parts_of(value: Any) -> dict[str, Any] | None:
    """The named outputs of a return value with several, else None: a dict,
    dataclass or pydantic model with at least one table-like value."""
    if isinstance(value, dict):
        items = value
    else:
        items = _fields(value)
        if items is None:
            return None
    if not any(_is_table(v) for v in items.values()):
        return None
    bad = [repr(k) for k in items if not (isinstance(k, str) and PART_NAME.match(k))]
    if bad:
        raise TypeError(
            "A node that returns several outputs names each one with a lowercase identifier "
            f"(letters, digits and _, not starting with a digit), so SQL can read it as <node>.<name>. Not: {', '.join(bad)}"
        )
    return dict(items)


def _is_table(value: Any) -> bool:
    """Whether ``_as_frame`` would make a table of ``value``, without converting it."""
    if isinstance(value, type):
        return False
    pd = sys.modules.get("pandas")
    if pd is not None and isinstance(value, (pd.DataFrame, pd.Series)):
        return True
    return hasattr(value, "to_pandas") or _is_lazy_polars(value) or _exports_arrow(value)


def _json_default(obj: Any) -> Any:
    """JSON for the non-JSON types data code commonly returns; anything else
    is an error rather than a silent ``str()`` (or a pickle)."""
    import datetime as dt
    import decimal
    import uuid

    if type(obj).__module__ == "numpy" and hasattr(obj, "tolist"):
        return obj.tolist()  # numpy scalars and arrays
    if type(obj).__name__ in ("NAType", "NaTType"):
        return None  # pandas missing values
    if isinstance(obj, (dt.datetime, dt.date, dt.time)):
        return obj.isoformat()  # also pandas Timestamps
    if isinstance(obj, dt.timedelta):
        return obj.total_seconds()
    if isinstance(obj, decimal.Decimal):
        return float(obj)
    if isinstance(obj, (set, frozenset)):
        return sorted(obj, key=repr)
    if isinstance(obj, (Path, uuid.UUID)):
        return str(obj)
    if _is_pydantic_instance(obj):
        return obj.model_dump(mode="json")
    if _is_dataclass_instance(obj):
        return {f.name: getattr(obj, f.name) for f in dataclasses.fields(obj)}
    raise UnsupportedOutput(type(obj).__name__)


def finite(value: Any) -> Any:
    """``value`` with every NaN and ±Infinity float replaced by None: JSON
    has no such numbers, and the routes that serve an output refuse them."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, list):
        return [finite(v) for v in value]
    if isinstance(value, dict):
        return {k: finite(v) for k, v in value.items()}
    return value


def _to_json(value: Any) -> str:
    """A JSON-compatible output as JSON text. NaN and ±Infinity (which
    ``json.dumps`` would write as the non-JSON tokens NaN and Infinity)
    become null."""
    try:
        text = json.dumps(value, default=_json_default)
    except (UnsupportedOutput, TypeError, ValueError) as e:
        raise TypeError(
            "A node must return a DataFrame (stored as Parquet), JSON-compatible data "
            "(dict with string keys, list, str, number, bool, dataclass, pydantic model), "
            "several named outputs (a dict, dataclass or pydantic model with DataFrame values), or None. "
            f"This one returned {type(value).__name__}, which contains something JSON cannot hold: {e}"
        ) from None
    if "NaN" in text or "Infinity" in text:  # maybe a non-finite float: re-read and replace
        text = json.dumps(finite(json.loads(text)), allow_nan=False)
    return text


def _table_schema(df: Any) -> list[dict[str, str]]:
    """Each column's name and type: its pandas dtype, or its Arrow type."""
    if _is_arrow(df):
        return [{"name": f.name, "type": str(f.type)} for f in df.schema]
    return [{"name": str(c), "type": str(t)} for c, t in df.dtypes.items()]


def _frame_for_parquet(df: Any) -> Any:
    """A table from ``_as_frame`` ready to write: a pandas frame's index
    becomes a column unless it is the default one, and its column names
    become strings. ``df`` itself is left as it was. A pyarrow Table is
    written as it is."""
    if _is_arrow(df):
        return df
    import pandas as pd

    if not isinstance(df.index, pd.RangeIndex) or df.index.name is not None:
        df = df.reset_index()
    if not all(isinstance(c, str) for c in df.columns):
        df = df.set_axis([str(c) for c in df.columns], axis=1)
    return df


# Target ~4 MiB uncompressed per row group, clamped to [4_096, 122_880] rows:
# narrow tables stay compact near DuckDB's 122,880-row default, while wide or
# embedding tables split into enough row groups for multi-core DuckDB scans
# instead of PyArrow's 1,048,576-row single-group default.
PARQUET_ROW_GROUP_BYTES = 4 * 1024 * 1024
PARQUET_ROW_GROUP_MIN_ROWS = 4_096
PARQUET_ROW_GROUP_MAX_ROWS = 122_880


def _row_group_size(df: Any) -> int:
    """Rows per Parquet row group, sized from uncompressed Arrow row width."""
    if _is_arrow(df):
        rows = df.num_rows
        if rows <= PARQUET_ROW_GROUP_MIN_ROWS:
            return PARQUET_ROW_GROUP_MAX_ROWS
        avg_bytes = max(1.0, df.nbytes / rows)
    else:
        rows = len(df)
        if rows <= PARQUET_ROW_GROUP_MIN_ROWS:
            return PARQUET_ROW_GROUP_MAX_ROWS
        import pyarrow as pa

        sample = df.iloc[: min(rows, 256)]
        try:
            avg_bytes = max(1.0, pa.Table.from_pandas(sample, preserve_index=False).nbytes / len(sample))
        except Exception:  # noqa: BLE001 - exotic pandas dtype: fall back to safe row cap
            return PARQUET_ROW_GROUP_MAX_ROWS
    return max(PARQUET_ROW_GROUP_MIN_ROWS, min(PARQUET_ROW_GROUP_MAX_ROWS, int(PARQUET_ROW_GROUP_BYTES / avg_bytes)))


def _write_parquet(df: Any, where: Any) -> None:
    """Write a table from ``_frame_for_parquet`` to a path or a file object."""
    rgs = _row_group_size(df)
    if _is_arrow(df):
        import pyarrow.parquet as pq

        pq.write_table(df, where, row_group_size=rgs, **PARQUET_OPTIONS)
    else:
        df.to_parquet(where, index=False, engine="pyarrow", row_group_size=rgs, **PARQUET_OPTIONS)


def _parquet_bytes(df: Any) -> bytes:
    import io

    buf = io.BytesIO()
    _write_parquet(df, buf)
    return buf.getvalue()


def _check_unique_columns(names: list[str]) -> None:
    if len(set(names)) != len(names):
        repeated = sorted({n for n in names if names.count(n) > 1})
        raise ValueError(f"Duplicate column names found: {repeated}")


def _parquet_meta(path: Path) -> tuple[int, list[dict[str, str]]]:
    """Row count and Arrow column schema from a Parquet file's footer alone."""
    import pyarrow.parquet as pq

    with pq.ParquetFile(path) as pf:
        return int(pf.metadata.num_rows), [{"name": f.name, "type": str(f.type)} for f in pf.schema_arrow]


def _write_duckdb_relation(rel: Any, dest: Path) -> tuple[int, list[dict[str, str]]]:
    """Stream a DuckDB relation straight to Parquet via COPY without pulling
    rows into Python memory."""
    import duckdb

    _check_unique_columns(list(rel.columns))
    con = getattr(rel, "_con", None)
    if con is None:
        con = duckdb.default_connection()
    view = "__exuvia_rel"
    con.register(view, rel)
    try:
        con.execute(
            f"copy (select * from {view}) to {_sql_literal(dest.as_posix())} ({DUCKDB_PARQUET})"
        ).fetchall()
    finally:
        try:
            con.unregister(view)
        except Exception:  # noqa: BLE001 - best-effort cleanup if the connection errored
            pass
    return _parquet_meta(dest)


def _write_record_batch_reader(reader: Any, dest: Path) -> tuple[int, list[dict[str, str]]]:
    """Stream a pyarrow RecordBatchReader batch-by-batch into Parquet."""
    import pyarrow.parquet as pq

    schema = reader.schema
    index = (schema.pandas_metadata or {}).get("index_columns") or []
    if any(isinstance(c, str) for c in index):
        df = _frame_for_parquet(reader.read_pandas())
        _write_parquet(df, dest)
        return int(len(df)), _table_schema(df)
    _check_unique_columns(list(schema.names))
    rows = 0
    wrote_any = False
    with pq.ParquetWriter(dest, schema, **PARQUET_OPTIONS) as writer:
        for batch in reader:
            if batch.num_rows or not wrote_any:
                writer.write_batch(batch)
                rows += batch.num_rows
                wrote_any = True
        if not wrote_any:
            writer.write_table(schema.empty_table())
    return rows, [{"name": f.name, "type": str(f.type)} for f in schema]


def _write_table(value: Any, dest: Path) -> tuple[int, list[dict[str, str]]] | None:
    """Write ``value`` as a Parquet file at ``dest`` if it is table-like,
    returning ``(rows, schema)``; else None. DuckDB relations, pyarrow
    RecordBatchReaders and polars LazyFrames stream directly to disk without
    materializing the full table in memory."""
    if isinstance(value, type):
        return None
    if _is_duckdb_relation(value):
        return _write_duckdb_relation(value, dest)
    if _is_record_batch_reader(value):
        return _write_record_batch_reader(value, dest)
    if _is_lazy_polars(value) and callable(getattr(value, "sink_parquet", None)):
        try:
            value.sink_parquet(dest, compression="zstd")
            return _parquet_meta(dest)
        except Exception:  # noqa: BLE001 - plan not supported by streaming sink: fall back to collect()
            if dest.exists():
                dest.unlink()
    frame = _as_frame(value)
    if frame is None:
        return None
    df = _frame_for_parquet(frame)
    _write_parquet(df, dest)
    return int(len(df)), _table_schema(df)


def _write_parts(parts: dict[str, Any], out_dir: Path) -> tuple[str, str, list[dict[str, Any]]]:
    """Write each part as a content-addressed file under ``out_dir/parts/``
    plus a canonical ``<aid>.manifest.json`` listing them. Returns
    ``(artifact_id, manifest_path, schema)``."""
    parts_dir = out_dir / "parts"
    parts_dir.mkdir(parents=True, exist_ok=True)
    schema: list[dict[str, Any]] = []
    entries: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="exuvia-parts-", dir=out_dir, ignore_cleanup_errors=True) as tmp_dir:
        tmp_root = Path(tmp_dir)
        for name, value in parts.items():
            part_tmp = tmp_root / f"{name}.parquet"
            written = _write_table(value, part_tmp)
            if written is not None:
                rows, cols = written
                kind, ext = "table", "parquet"
                with open(part_tmp, "rb") as f:
                    sha = hashlib.file_digest(f, "sha256").hexdigest()[:16]
                size = part_tmp.stat().st_size
                dest = parts_dir / f"{sha}.{ext}"
                if dest.exists():
                    part_tmp.unlink(missing_ok=True)
                else:
                    part_tmp.replace(dest)
                schema.append({"name": name, "type": "table", "rows": rows, "columns": cols})
            else:
                data = _to_json(value).encode("utf-8")
                kind, ext = "json", "json"
                sha = hashlib.sha256(data).hexdigest()[:16]
                size = len(data)
                dest = parts_dir / f"{sha}.{ext}"
                if not dest.exists():
                    part_json = tmp_root / f"{name}.json"
                    part_json.write_bytes(data)
                    part_json.replace(dest)
                schema.append({"name": name, "type": "json", "rows": None, "columns": None})
            entries.append({
                "name": name,
                "kind": kind,
                "file": f"{sha}.{ext}",
                "sha256": sha,
                "bytes": size,
            })
    manifest = {"version": 1, "parts": entries}
    raw = json.dumps(manifest, separators=(",", ":")).encode("utf-8")
    aid = hashlib.sha256(raw).hexdigest()[:16]
    final = out_dir / f"{aid}.manifest.json"
    if not final.exists():
        fd, m_tmp = tempfile.mkstemp(dir=out_dir, suffix=".manifest.tmp")
        os.close(fd)
        try:
            Path(m_tmp).write_bytes(raw)
            os.replace(m_tmp, final)
        finally:
            if os.path.exists(m_tmp):
                os.unlink(m_tmp)
    return aid, str(final), schema


def save_artifact(value: Any, out_dir: Path) -> dict[str, Any]:
    """Serialize a node's return value; artifact id = content hash."""
    out_dir.mkdir(parents=True, exist_ok=True)
    meta: dict[str, Any] = {"rows": None, "schema": None}
    if value is None:
        return {"kind": "none", "artifact_id": "none", "artifact_path": None, **meta}
    parts = _parts_of(value)
    if parts is not None:
        aid, mpath, schema = _write_parts(parts, out_dir)
        return {"kind": "multi", "artifact_id": aid, "artifact_path": mpath, "rows": None, "schema": schema}
    fd, tmp = tempfile.mkstemp(dir=out_dir, suffix=".tmp")
    os.close(fd)
    tmp_path = Path(tmp)
    try:
        written = _write_table(value, tmp_path)
        if written is not None:
            rows, cols = written
            kind, ext = "table", "parquet"
            meta = {"rows": rows, "schema": cols}
        else:
            tmp_path.write_text(_to_json(value), encoding="utf-8")
            kind, ext = "json", "json"
            meta["schema"] = [{"name": "value", "type": type(value).__name__}]
        return {"kind": kind, **_keep(tmp_path, out_dir, ext), **meta}
    finally:
        if tmp_path.exists():
            tmp_path.unlink()


def _keep(tmp_path: Path, out_dir: Path, ext: str) -> dict[str, Any]:
    """Name a written output by its content: ``<sha256[:16]>.<ext>``."""
    with open(tmp_path, "rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()[:16]
    final = out_dir / f"{digest}.{ext}"
    if final.exists():
        tmp_path.unlink()
    else:
        tmp_path.replace(final)
    return {"artifact_id": digest, "artifact_path": str(final)}


# The same choices as PARQUET_OPTIONS, in DuckDB's COPY: zstd, format v2
# data pages and encodings, page indexes, and byte-bounded row groups so wide
# or embedding tables still split across cores. DuckDB has no page checksums.
DUCKDB_PARQUET = "format parquet, compression zstd, parquet_version v2, write_page_index true, row_group_size_bytes '8MB'"


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


VIEW_PREVIEW_ROWS = 200


def _sql_param_literal(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return _sql_literal(str(value))


def _bind_view_params(sql: str, params: dict[str, Any] | None) -> str:
    """Substitute declared scalar ``$param`` placeholders into a SQL view body."""
    if not params:
        return sql
    out = sql
    for k, v in params.items():
        out = re.sub(rf"\${re.escape(k)}\b", lambda _m, lit=_sql_param_literal(v): lit, out)
    return out


def _sql_inputs(
    con: Any,
    inputs: dict[str, Any],
    scratch: Path,
    *,
    attached: Any = None,
    downstream_sql: str = "",
) -> None:
    """Each upstream table as a view named after its node, read from its
    Parquet file(s) where they are: no copy in memory, and DuckDB's own types.
    An upstream ``-- store: view`` node is registered as a live DuckDB TEMP VIEW
    (after attaching its sources) so filters and projections push straight down.
    A node with several outputs is a schema holding a view per table part.
    JSON outputs, and upstreams with no output, are not readable from SQL."""
    view_deps: list[tuple[str, dict[str, Any]]] = []
    for dep, i in inputs.items():
        if i.get("view"):
            view_deps.append((dep, i["view"]))
            continue
        name = '"' + dep.replace('"', '""') + '"'
        paths, kind = i.get("paths"), i.get("kind")
        if paths is not None and kind == "table":  # a partitioned output: its chunk files
            if not paths:
                raise ValueError(
                    f"upstream {dep} is a partitioned output with no partitions yet, so it has no columns SQL can read"
                )
            files = ", ".join(_sql_literal(p) for p in paths)
            con.execute(f"create view {name} as select * from read_parquet([{files}], union_by_name = true)")
        elif not i.get("path"):
            continue
        elif kind == "table":
            con.execute(f"create view {name} as select * from read_parquet({_sql_literal(i['path'])})")
        elif kind == "multi":
            con.execute(f"create schema if not exists {name}")
            if is_manifest(i["path"]):
                for entry in read_manifest(i["path"])["parts"]:
                    if entry.get("kind") != "table":
                        continue
                    part = str(entry["name"])
                    local = manifest_part_path(i["path"], entry)
                    con.execute(
                        f'create view {name}."{part}" as select * from read_parquet({_sql_literal(local.as_posix())})'
                    )
                    alias = '"' + f"{dep}.{part}".replace('"', '""') + '"'
                    con.execute(f'create view {alias} as select * from {name}."{part}"')
            else:
                # Legacy .zip: DuckDB cannot read inside a zip, so extract each table part first.
                with zipfile.ZipFile(i["path"]) as z:
                    for member in z.namelist():
                        part, part_kind = _member_part(member)
                        if part_kind != "table":
                            continue
                        local = scratch / dep / member
                        local.parent.mkdir(parents=True, exist_ok=True)
                        with z.open(member) as src, open(local, "wb") as dst:
                            shutil.copyfileobj(src, dst)
                        con.execute(
                            f'create view {name}."{part}" as select * from read_parquet({_sql_literal(local.as_posix())})'
                        )
                        # and as one quoted name, "<dep>.<part>", as views write it
                        alias = '"' + f"{dep}.{part}".replace('"', '""') + '"'
                        con.execute(f'create view {alias} as select * from {name}."{part}"')

    if view_deps:
        combined_sql = "\n".join([downstream_sql, *(v.get("sql", "") for _, v in view_deps)])
        if attached is not None:
            for _dep, v in view_deps:
                for alias, source in (v.get("attach") or {}).items():
                    attached.attach(alias, source, sql=combined_sql)
        for dep, v in view_deps:
            name = '"' + dep.replace('"', '""') + '"'
            vsql = _without_trailing_terminators(_bind_view_params(str(v.get("sql") or ""), v.get("params")))
            con.execute(f"create or replace temp view {name} as {vsql}")


def _without_trailing_terminators(sql: str) -> str:
    """``sql`` without the semicolons and comments after its last statement.
    DuckDB keeps them in the text of the relation the last statement makes,
    and fails on them when it reads that relation again."""
    import duckdb

    from .sqltokens import tokenize

    tokens = tokenize(sql)
    end = len(tokens)
    while end and (tokens[end - 1].kind == duckdb.token_type.comment or set(tokens[end - 1].text) == {";"}):
        end -= 1
    return sql[: tokens[end].start] if end < len(tokens) else sql


def _project_on_path(root: Path) -> None:
    """Lets the run import the project's lib/ helpers (a connector there too)."""
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    _import_project_from_source(root)


def _configure_duckdb(con: Any, scratch: Path | None = None, memory_limit: str | None = None) -> None:
    """Point DuckDB's spill directory at ``scratch`` (so large joins/sorts
    spill to disk and clean up with the run) and apply an optional memory
    limit (``EXUVIA_DUCKDB_MEMORY_LIMIT``)."""
    if scratch is not None:
        spill = scratch / "duckdb-tmp"
        spill.mkdir(parents=True, exist_ok=True)
        con.execute(f"set temp_directory = {_sql_literal(spill.as_posix())}").fetchall()
    if memory_limit:
        con.execute(f"set memory_limit = {_sql_literal(memory_limit)}").fetchall()


def _configure_default_duckdb(scratch: Path, memory_limit: str | None = None) -> Any:
    """Configure DuckDB's default connection for a Python node run. Returns the
    connection so ``_reset_duckdb`` can restore it when the run finishes."""
    try:
        import duckdb
    except ImportError:
        return None
    con = duckdb.default_connection()
    _configure_duckdb(con, scratch, memory_limit)
    return con


class _DuckDBImportHook:
    """Configure DuckDB's default connection the first time ``duckdb`` is
    imported during a Python node run, so nodes that never touch DuckDB skip
    importing it altogether."""

    def __init__(self, scratch: Path, memory_limit: str | None):
        self._scratch = scratch
        self._memory_limit = memory_limit
        self.con: Any = None
        self._in_find = False

    def find_spec(self, fullname: str, path: Any, target: Any = None) -> Any:
        if fullname != "duckdb" or self._in_find:
            return None
        self._in_find = True
        try:
            spec = importlib.util.find_spec("duckdb")
        finally:
            self._in_find = False
        if spec is None or spec.loader is None:
            return None
        orig = spec.loader
        hook = self

        class _Loader:
            def __getattr__(self, name: str) -> Any:
                return getattr(orig, name)

            def create_module(self, s: Any) -> Any:
                return orig.create_module(s) if hasattr(orig, "create_module") else None

            def exec_module(self, module: Any) -> None:
                orig.exec_module(module)
                con = module.default_connection()
                _configure_duckdb(con, hook._scratch, hook._memory_limit)
                hook.con = con

        spec.loader = _Loader()  # type: ignore[assignment]
        return spec


def _reset_duckdb(con: Any, *, memory_limit: bool = False) -> None:
    """Reset per-run settings on DuckDB's default connection so in-process
    callers do not keep a deleted scratch directory."""
    try:
        con.execute("reset temp_directory").fetchall()
        if memory_limit:
            con.execute("reset memory_limit").fetchall()
    except Exception:  # noqa: BLE001 - best-effort cleanup if the node left a cursor open
        pass


def _run_sql(
    sql: str,
    params: dict[str, Any],
    inputs: dict[str, Any],
    out_dir: Path,
    sources: dict[str, str] | None = None,
    *,
    memory_limit: str | None = None,
    project_root: Path | None = None,
    store_mode: str = "parquet",
) -> dict[str, Any]:
    """Run a SQL node in DuckDB and write its result straight to Parquet with
    COPY. The rows never become a DataFrame, so every column keeps its DuckDB
    type (DATE, DECIMAL, nullable integers, time zones, lists, structs).

    When ``store_mode == "view"``, full storage is bypassed: only a bounded
    preview sample (``VIEW_PREVIEW_ROWS`` rows) and the full schema are stored
    for the Data tab, while downstream nodes query the source live with full
    predicate and projection pushdown.

    Parameters bind as in ``con.execute``: DuckDB named parameters, used by
    the last statement. The statements before it run first; the last one's
    rows are the output. ``sources`` are the databases its header attaches
    (attach.py), attached first."""
    import duckdb

    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="exuvia-sql-", ignore_cleanup_errors=True) as scratch:
        scratch_dir = Path(scratch)
        con = duckdb.connect()
        try:
            _configure_duckdb(con, scratch_dir, memory_limit)
            has_view_inputs = any(i.get("view") for i in inputs.values())
            attached = None
            if sources or has_view_inputs:
                from exuvia import attach

                attached = attach.Attached(con, print, project_root=project_root)
                for alias, source in (sources or {}).items():
                    attached.attach(alias, source, sql=sql)
            _sql_inputs(con, inputs, scratch_dir, attached=attached, downstream_sql=sql)
            sql = _without_trailing_terminators(sql)
            if "st_" in sql.lower():
                from exuvia import catalogs, outputs

                if outputs.sql_needs_spatial(sql):
                    catalogs.ensure_extension(con, "spatial")
            result = con.sql(sql, params=params) if params else con.sql(sql)
            if result is None:
                raise TypeError("A SQL node ends with a query: the rows it returns are the node's output.")
            con.register("__exuvia_result", result)
            fd, tmp = tempfile.mkstemp(dir=out_dir, suffix=".tmp")
            os.close(fd)
            tmp_path = Path(tmp)
            try:
                if store_mode == "view":
                    described = con.execute("describe select * from __exuvia_result")
                    schema = [{"name": r[0], "type": r[1]} for r in described.fetchall()]
                    [(rows,)] = con.execute(
                        f"copy (select * from __exuvia_result limit {VIEW_PREVIEW_ROWS}) "
                        f"to {_sql_literal(tmp_path.as_posix())} ({DUCKDB_PARQUET})"
                    ).fetchall()
                    print(
                        f"exuvia: store=view (saved {int(rows)}-row preview sample; "
                        "full output not stored — downstream nodes query live)"
                    )
                else:
                    [(rows,)] = con.execute(
                        f"copy (select * from __exuvia_result) to {_sql_literal(tmp_path.as_posix())} ({DUCKDB_PARQUET})"
                    ).fetchall()
                    described = con.execute(f"describe select * from read_parquet({_sql_literal(tmp_path.as_posix())})")
                    schema = [{"name": r[0], "type": r[1]} for r in described.fetchall()]
                con.close()
                return {"kind": "table", **_keep(tmp_path, out_dir, "parquet"), "rows": int(rows), "schema": schema}
            finally:
                if tmp_path.exists():
                    tmp_path.unlink()
        finally:
            con.close()


class _FromSource(importlib.machinery.SourceFileLoader):
    """Compiles a project module from its source on every import, never from
    ``__pycache__``. Python trusts a cached .pyc whose source has the same
    size and modification time (in whole seconds), so a node or helper edited
    twice within a second to the same size would otherwise run the old code.
    Project files are small, so compiling them each run costs little, and
    nothing is written into the project's folders."""

    def get_code(self, fullname: str) -> Any:
        return self.source_to_code(self.get_data(self.path), self.path)


_SKIP_PARTS = {"site-packages", "dist-packages", "node_modules", "__pycache__"}


def _import_project_from_source(root: Path) -> None:
    """Route imports from the project's folders (``lib/`` helpers and the
    like) through ``_FromSource``. Hidden folders and installed packages
    inside the project, such as a ``.venv``, keep their normal bytecode cache."""
    root = root.resolve()

    def ours(entry: str) -> bool:
        try:
            p = Path(entry or ".").resolve()
        except (OSError, ValueError):
            return False
        if not p.is_relative_to(root):
            return False
        return not any(part.startswith(".") or part in _SKIP_PARTS for part in p.relative_to(root).parts)

    finder = importlib.machinery.FileFinder.path_hook(
        (importlib.machinery.ExtensionFileLoader, importlib.machinery.EXTENSION_SUFFIXES),
        (_FromSource, importlib.machinery.SOURCE_SUFFIXES),
        (importlib.machinery.SourcelessFileLoader, importlib.machinery.BYTECODE_SUFFIXES),
    )

    def hook(entry: str) -> Any:
        if not ours(entry):
            raise ImportError("not a project folder")
        return finder(entry)

    sys.path_hooks.insert(0, hook)
    for entry in list(sys.path_importer_cache):
        if ours(entry):
            sys.path_importer_cache.pop(entry, None)  # found before the hook (the warm imports scan the cwd)


def _load_python_node(root: Path, path: Path, name: str):
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))  # lets nodes import shared helpers from the project
    _import_project_from_source(root)
    mod = f"exuvia_nodes.{name}"
    spec = importlib.util.spec_from_file_location(mod, path, loader=_FromSource(mod, str(path)))
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for value in vars(module).values():
        if callable(value) and hasattr(value, "__exuvia__") and getattr(value, "__module__", None) == module.__name__:
            return value
    raise RuntimeError("No function decorated with @exuvia.node found in module.")


def _load_python_action(root: Path, path: Path, name: str):
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    _import_project_from_source(root)
    mod = f"exuvia_actions.{name}"
    spec = importlib.util.spec_from_file_location(mod, path, loader=_FromSource(mod, str(path)))
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for value in vars(module).values():
        if callable(value) and hasattr(value, "__exuvia_action__") and getattr(value, "__module__", None) == module.__name__:
            return value
    raise RuntimeError("No function decorated with @exuvia.action found in module.")


def execute_action(spec: dict[str, Any]) -> dict[str, Any]:
    """Run one declared ``@exuvia.action`` function in this isolated subprocess."""
    root = Path(spec["root"])
    os.chdir(root)
    if spec.get("site"):
        import site

        site.addsitedir(spec["site"])
    os.environ.update(spec.get("env") or {})
    fn = _load_python_action(root, root / spec["path"], spec["action"])
    args = spec.get("args") or {}
    raw = fn(**args)
    if raw is None:
        raw = {"ok": True}
    # Verify JSON-serializability inside the runner so the parent gets a clean error.
    try:
        json.dumps(raw, allow_nan=False)
    except (TypeError, ValueError) as e:
        raise TypeError(f"Action `{spec['action']}` must return a JSON-serializable value: {e}") from e
    return {"result": raw}


def execute(spec: dict[str, Any]) -> dict[str, Any]:
    import exuvia

    root = Path(spec["root"])
    os.chdir(root)
    if spec.get("site"):
        # The packages the project declares in its pyproject.toml (see
        # packages.py). Appended, so exuvia's own packages, already imported
        # by a warm runner, stay the ones in use; addsitedir also reads the
        # .pth files some packages install.
        import site

        site.addsitedir(spec["site"])
    # The project's environment variables (envvars.py). Set before the node's
    # module is imported, so module-level code reads them too.
    os.environ.update(spec.get("env") or {})
    params = spec.get("params") or {}
    prev_runtime = exuvia._runtime
    rt: dict[str, Any] = {
        "node": spec["node"],
        "params": params,
        "run_identity": spec.get("run_identity"),
        "out_dir": spec.get("out_dir"),
        "input_files": dict(spec.get("input_files") or {}),
        "fetch_dir": spec.get("fetch_dir"),
        "code": spec.get("code"),
    }  # what exuvia.param(), exuvia.identity_token(), exuvia.attach_file(), and exuvia.open_file() read
    # What the node kept from its last runs (exuvia.state()); saved by the
    # control plane only if this run succeeds.
    rt["state"] = exuvia.State(spec.get("state") if isinstance(spec.get("state"), dict) else None)
    exuvia._runtime = rt
    progress_writer = None
    try:
        if spec.get("progress_path"):
            from exuvia.run_progress import ProgressWriter

            progress_writer = ProgressWriter(Path(spec["progress_path"]))
            rt["progress"] = progress_writer
        partition_by = spec.get("partition_by")
        have: list[str] = list(spec.get("partitions") or [])
        if partition_by:
            rt["partitions"] = have  # what exuvia.partitions() reads
            rt["partition_by"], rt["merge"] = partition_by, bool(spec.get("merge"))  # for exuvia.save()
        memory_limit = spec.get("duckdb_memory_limit") or None
        if spec["kind"] != "python":
            # A SQL node runs entirely in DuckDB: it always returns one table,
            # which is what a partitioned node must return too.
            sql = (root / spec["path"]).read_text(encoding="utf-8")
            # Declared parameters are bound as DuckDB named parameters: `$as_of`.
            # DuckDB rejects values the statement does not use, so bind only those.
            bound = dict(params)
            if partition_by:  # the newest partition already stored (null when there is none)
                bound["last_partition"] = have[-1] if have else None
            used = {name: bound[name] for name in bound if re.search(rf"\${name}\b", sql)}
            from exuvia.project import sql_header

            header = sql_header(sql)
            if header.connection:
                raise ValueError("Run this SQL source on a hub with access to its connection.")
            has_view_inputs = any(i.get("view") for i in spec["inputs"].values())
            if header.attach or has_view_inputs:
                _project_on_path(root)  # a connector under lib/
            return _run_sql(
                sql,
                used,
                spec["inputs"],
                Path(spec["out_dir"]),
                header.attach,
                memory_limit=memory_limit,
                project_root=root,
                store_mode=header.store,
            )
        with tempfile.TemporaryDirectory(prefix="exuvia-py-", ignore_cleanup_errors=True) as scratch:
            scratch_dir = Path(scratch)
            has_view_inputs = any(i.get("view") for i in spec["inputs"].values())
            duckdb_hook: _DuckDBImportHook | None = None
            if has_view_inputs or "duckdb" in sys.modules:
                con = _configure_default_duckdb(scratch_dir, memory_limit)
            else:
                con = None
                duckdb_hook = _DuckDBImportHook(scratch_dir, memory_limit)
                sys.meta_path.insert(0, duckdb_hook)  # type: ignore[arg-type]
            attached = None
            view_names: list[str] = []
            inputs: dict[str, Any] = {}
            value: Any = None
            try:
                fn = _load_python_node(root, root / spec["path"], spec["node"])
                hints = _resolve_hints(fn)
                if has_view_inputs and con is not None:
                    from exuvia import attach

                    _project_on_path(root)
                    attached = attach.Attached(con, print, project_root=root)
                    _sql_inputs(con, spec["inputs"], scratch_dir, attached=attached)
                    view_names = [dep for dep, i in spec["inputs"].items() if i.get("view")]
                for dep, i in spec["inputs"].items():
                    if i.get("transitive"):
                        continue
                    if i.get("view") and con is not None:
                        rel = con.sql(f'select * from "{dep.replace(chr(34), chr(34) * 2)}"')
                        target = _table_target(hints.get(dep))
                        if target == "duckdb":
                            inputs[dep] = rel
                        elif target == "pyarrow_table":
                            inputs[dep] = rel.arrow()
                        elif target == "pyarrow_reader":
                            inputs[dep] = rel.record_batch()
                        elif target == "polars_frame":
                            import polars as pl

                            inputs[dep] = pl.from_arrow(rel.arrow())
                        elif target == "polars_lazy":
                            import polars as pl

                            inputs[dep] = pl.from_arrow(rel.arrow()).lazy()
                        else:
                            inputs[dep] = rel.df()
                    else:
                        inputs[dep] = load_artifact(
                            i.get("path"),
                            i.get("kind"),
                            i.get("paths"),
                            hint=hints.get(dep),
                            scratch=scratch_dir,
                            dep=dep,
                        )
                given = _typed_inputs(fn, inputs, hints=hints)
                rt["input_names"] = {id(v): dep for dep, v in given.items()}
                value = fn(**given)
                if partition_by:
                    _check_partitioned(value, partition_by)
                saved = save_artifact(value, Path(spec["out_dir"]))
            finally:
                value = None
                inputs.clear()
                if duckdb_hook is not None:
                    if duckdb_hook in sys.meta_path:
                        sys.meta_path.remove(duckdb_hook)  # type: ignore[arg-type]
                    if con is None:
                        con = duckdb_hook.con
                if con is not None:
                    for dep in reversed(view_names):
                        try:
                            qname = '"' + dep.replace('"', '""') + '"'
                            con.execute(f"drop view if exists temp.main.{qname}").fetchall()
                        except Exception:  # noqa: BLE001 - best-effort cleanup
                            pass
                    if attached is not None:
                        for alias in reversed(list(attached.sources)):
                            try:
                                qalias = '"' + alias.replace('"', '""') + '"'
                                con.execute(f"detach if exists {qalias}").fetchall()
                            except Exception:  # noqa: BLE001 - best-effort cleanup
                                pass
                    _reset_duckdb(con, memory_limit=bool(memory_limit))
        if partition_by and rt.get("replaced"):
            _drop_replaced(rt, saved, partition_by, have)
        # What the node published with exuvia.post and exuvia.email: kept with
        # the run, only if it succeeds.
        extra = {
            k: rt[k]
            for k in ("posts", "emails", "source_files", "drop_partitions")
            if rt.get(k)
        }
        changed = rt["state"]._changed()  # ValueError when too big: the run fails, the state stays
        if changed is not None:
            extra["state"] = changed
        return {**saved, **extra}
    finally:
        if progress_writer is not None:
            progress_writer.close()
        exuvia._runtime = prev_runtime


def _drop_replaced(rt: dict[str, Any], saved: dict[str, Any], column: str, have: list[str]) -> None:
    """The files exuvia.changed_files said had changed or gone: a partition
    of theirs this run saved or returned no rows for is dropped, so nothing read from
    an earlier version of a file stays."""
    from exuvia.partitioned import normalize_partition_value

    returned: set[str] = set(rt.get("saved_partitions") or ())
    path = saved.get("artifact_path")
    if saved.get("kind") == "table" and path:
        import pyarrow.compute as pc
        import pyarrow.parquet as pq

        returned |= {normalize_partition_value(v) for v in pc.unique(pq.read_table(path, columns=[column])[column]).to_pylist() if v is not None}
    drops: list[str] = rt.setdefault("drop_partitions", [])
    drops += sorted((rt["replaced"] & set(have)) - returned - set(drops))


def _check_partitioned(value: Any, column: str) -> None:
    """A partitioned node returns one table holding its partition column, or None."""
    if value is None:
        return
    if _parts_of(value) is not None or not _is_table(value):  # not _as_frame: a stream reads once, a query runs each time
        raise TypeError(
            f"A node partitioned by `{column}` returns one table (a DataFrame) whose `{column}` column says "
            f"which partition each row belongs to, or None for no new rows. This one returned {type(value).__name__}."
        )


def _resolve_hints(obj: Any, globalns: dict[str, Any] | None = None) -> dict[str, Any]:
    """Resolve type annotations on a function or class, falling back to
    per-attribute evaluation so an unresolvable return type or unrelated field
    does not drop the rest. Unresolvable forward references stay as strings so
    ``_table_target`` can still recognize common lazy types under
    ``TYPE_CHECKING``."""
    import typing

    try:
        return typing.get_type_hints(obj, globalns=globalns)
    except Exception:  # noqa: BLE001 - fall back to resolving each annotation on its own
        pass
    raw = getattr(obj, "__annotations__", None) or {}
    ns = globalns if globalns is not None else getattr(obj, "__globals__", {})
    out: dict[str, Any] = {}
    for name, ann in raw.items():
        if isinstance(ann, str):
            try:
                out[name] = eval(ann, ns)
            except Exception:  # noqa: BLE001 - keep raw forward ref string
                out[name] = ann
        else:
            out[name] = ann
    return out


def _part_hints(hint: Any) -> dict[str, Any] | None:
    """Field type annotations of a dataclass or Pydantic model used as a
    multi-output parameter type, else None."""
    cls = _unwrap_optional(hint)
    if not isinstance(cls, type):
        return None
    if dataclasses.is_dataclass(cls) or (hasattr(cls, "model_validate") and hasattr(cls, "model_fields")):
        mod = sys.modules.get(cls.__module__)
        ns = vars(mod) if mod is not None else {}
        return _resolve_hints(cls, globalns=ns)
    return None


def _typed_inputs(fn: Any, inputs: dict[str, Any], *, hints: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build the parameters annotated with a dataclass or a pydantic model
    from their upstream's output: a JSON object, or the parts of a node with
    several outputs. Other parameters get the output as it is."""
    resolved = _resolve_hints(fn) if hints is None else hints
    out = dict(inputs)
    for dep, value in inputs.items():
        cls = _unwrap_optional(resolved.get(dep))
        if not isinstance(cls, type) or not isinstance(value, dict):
            continue
        try:
            if hasattr(cls, "model_validate") and hasattr(cls, "model_fields"):
                out[dep] = cls.model_validate(value)
            elif dataclasses.is_dataclass(cls):
                out[dep] = cls(**value)
        except Exception as e:
            raise TypeError(f"could not build {cls.__name__} for parameter {dep!r} from {dep}'s output: {e}") from e
    return out


def _node_traceback(e: BaseException) -> str:
    """The traceback of a failed run without this module's own frames at its
    top (``main`` and ``execute`` calling the node): it starts at the node's
    code, so a run's log keeps more of what the node printed. A failure in
    this module itself keeps them all."""
    tb = e.__traceback__
    while tb is not None and tb.tb_next is not None and tb.tb_frame.f_code.co_filename == __file__:
        tb = tb.tb_next
    if tb is None or tb.tb_frame.f_code.co_filename == __file__:
        tb = e.__traceback__
    return "".join(traceback.format_exception(type(e), e, tb))


WARM_IMPORTS = ("pandas", "pyarrow", "duckdb", "numpy")
# Log peak memory when a run uses at least this much RSS, so heavy nodes are
# visible before they hit the OOM killer (without adding noise to small runs).
PEAK_RSS_LOG_MB = 512


def _peak_rss_mb() -> int | None:
    """Peak resident set size of this runner process in MiB, or None where unavailable.

    On Linux, prefer ``VmHWM`` from ``/proc/self/status``: ``ru_maxrss`` carries
    the parent hub's RSS across ``fork``+``execve``, which would blame a small
    node for the server's in-memory DuckDB and object caches.
    """
    if sys.platform.startswith("linux"):
        try:
            with open("/proc/self/status", encoding="ascii", errors="ignore") as f:
                for line in f:
                    if line.startswith("VmHWM:"):
                        parts = line.split()
                        if len(parts) >= 2:
                            return int(round(int(parts[1]) / 1024))
                        break
        except (OSError, ValueError):
            pass
    try:
        import resource
    except ImportError:
        return None
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if rss <= 0:
        return None
    return int(round(rss / (1024 * 1024) if sys.platform == "darwin" else rss / 1024))


class _Stacks:
    """For exuvia's own test suite (pool._stacks_args): a file that says what
    this runner is doing (``doing``) and, for as long as it goes on doing it,
    the stacks of all its threads every ``after`` seconds.

    They are taken by a thread that holds the GIL, not by faulthandler's
    timer: that one reads the frames of threads as they run, which crashes a
    busy process now and then (an access violation, seen while pandas was
    being imported on Python 3.14). Faulthandler is only there for when this
    thread cannot run for six times as long: something keeps the GIL, so
    nothing runs."""

    def __init__(self, path: str, after: float):
        import faulthandler
        import threading
        import time

        self._faulthandler, self._threading, self._time = faulthandler, threading, time  # no import while it watches
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._file = open(path, "a", encoding="utf-8")
        self._after = after
        self._since = time.monotonic()
        self._thread = threading.Thread(target=self._watch, name="exuvia stacks", daemon=True)
        self._thread.start()

    def doing(self, what: str) -> None:
        self._since = self._time.monotonic()
        self._write(f"{self._time.strftime('%H:%M:%S')} {what}\n")

    def _write(self, text: str) -> None:
        with self._lock:
            if self._file.closed:
                return
            self._file.write(text)
            self._file.flush()

    def _watch(self) -> None:
        while not self._stop.is_set():
            with self._lock:
                if self._stop.is_set() or self._file.closed:
                    break
                self._faulthandler.dump_traceback_later(self._after * 6, repeat=True, file=self._file)
            wait = self._since + self._after - self._time.monotonic()
            if wait > 0:
                self._stop.wait(wait)
                continue
            self._since = self._time.monotonic()
            self._write(self._dump())

    def close(self) -> None:
        """Stop watching and cancel faulthandler before interpreter shutdown."""
        self._stop.set()
        self._thread.join(timeout=1.0)
        with self._lock:
            try:
                self._faulthandler.cancel_dump_traceback_later()
            except Exception:  # noqa: BLE001 - best-effort shutdown cleanup
                pass
            if not self._file.closed:
                self._file.close()

    def _dump(self) -> str:
        """Written as faulthandler writes them: no source lines, which would have to be read."""
        out = [f"Timeout ({self._after:g} s)!"]
        for ident, frame in sys._current_frames().items():
            if ident == self._threading.get_ident():
                continue
            thread = self._threading._active.get(ident)  # not enumerate(): its lock may be what hangs
            out.append(f"Thread {ident:#x} [{thread.name if thread else '?'}] (most recent call first):")
            f: Any = frame
            while f is not None:
                out.append(f'  File "{f.f_code.co_filename}", line {f.f_lineno} in {f.f_code.co_name}')
                f = f.f_back
        return "\n".join(out) + "\n"


def _first_to_go() -> None:
    """When the machine or the container is out of memory, have Linux stop
    this process and what it starts, and not the hub beside it."""
    if sys.platform.startswith("linux"):
        try:
            with open("/proc/self/oom_score_adj", "w", encoding="ascii") as f:
                f.write("1000")
        except OSError:
            pass


def _nothing(what: str) -> None:
    pass


def main() -> None:
    """``runner <spec.json>`` runs immediately. ``runner --warm`` pre-imports
    the heavy data libraries, then blocks until the parent writes a spec path
    to stdin, runs that one node, and exits — a single-use, pre-warmed worker.
    ``runner --stdin`` reads the spec path from stdin without pre-importing
    ``WARM_IMPORTS``, for on-demand spawns when the pool has no idle worker.
    """
    _first_to_go()
    stacks: _Stacks | None = None
    doing = _nothing
    try:
        if sys.argv[1] in ("--warm", "--stdin"):
            warm = sys.argv[1] == "--warm"
            if len(sys.argv) > 3:
                stacks = _Stacks(sys.argv[2], float(sys.argv[3]))
                doing = stacks.doing
                del sys.argv[2:]
            if warm:
                for mod in WARM_IMPORTS:
                    doing(f"importing {mod}")
                    try:
                        importlib.import_module(mod)
                    except ImportError:
                        pass
            doing("waiting for its spec (a warm runner may wait for long)")
            line = sys.stdin.readline().strip()
            if not line:  # parent shut down the pool
                return
            spec_path = line
        else:
            spec_path = sys.argv[1]
        spec = json.loads(Path(spec_path).read_text(encoding="utf-8"))
        if spec.get("kind") == "action":
            doing(f"running the action {spec['action']}")
            try:
                result = {"ok": True, **execute_action(spec)}
            except BaseException as e:  # noqa: BLE001 — report everything to the parent
                tb = _node_traceback(e)
                sys.stdout.flush()
                sys.stderr.write(tb)
                result = {"ok": False, "error": f"{type(e).__name__}: {e}", "traceback": tb}
        else:
            doing(f"running the node {spec['node']}")
            try:
                result = {"ok": True, **execute(spec)}
            except BaseException as e:  # noqa: BLE001 — report everything to the parent
                tb = _node_traceback(e)
                sys.stdout.flush()  # what the node printed comes first in the log
                sys.stderr.write(tb)
                result = {"ok": False, "error": f"{type(e).__name__}: {e}", "traceback": tb}
        peak = _peak_rss_mb()
        if peak is not None:
            result["peak_rss_mb"] = peak
            if peak >= PEAK_RSS_LOG_MB:
                print(f"exuvia: peak memory {peak} MB", flush=True)
        Path(spec["result_path"]).write_text(json.dumps(result), encoding="utf-8")
        doing("done, exiting")
    finally:
        if stacks is not None:
            stacks.close()


if __name__ == "__main__":
    main()
