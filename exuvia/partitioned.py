"""Partitioned node outputs.

A node declared with ``partition_by="date"`` keeps one output that each run
adds to: the rows a run returns replace the partitions (the values of the
partition column) they hold, and every other partition is kept. A daily run
returns today's rows, a backfill ten years of them in one call, a
correction the day it fixes.

The output is a *manifest* of content-addressed Parquet chunks:

* ``partitions`` maps each partition value (as text) to a digest of its
  rows and its row count. The digest is a SHA-256 over the SHA-256 of each
  row as text, sorted, computed in SQL: two ways of writing the same rows
  (one day alone, or many in one pass) give different Parquet bytes but the
  same digest.
* ``files`` lists the chunk files, ``.exuvia/artifacts/<node>/<sha>.parquet``
  named like every other output, with the partitions each holds.

The *logical id* hashes the partition-to-digest map. It is the run's
``artifact_id``, so freshness, cascades and caches key on it: rewriting a
partition with identical rows writes nothing and leaves it alone, and
compaction, which only moves rows between files, never changes it.

Compaction is required, not an optimization: every file costs a reader about
1.5 ms a query and the sandbox about 0.8 ms to set up (see
docs/design/incremental-nodes-and-ducklake.md). Once an output has more than
``COMPACT_AFTER`` files beyond one per period, every period holding several
files is merged into one, copy-on-write. Dates group by year; other values
form a single group. A correction to a day inside a merged file rewrites
that file without the day.

The control plane is the only writer. Every version of a manifest stays in
the records database (``store.py``), so an older run's output stays
readable; a chunk is deleted only when a retention policy expires every run
that used it (``retention.py``).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import re
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import keys
from .runner import DUCKDB_PARQUET

# How many files an output may have beyond one per period before compacting.
COMPACT_AFTER = int(os.environ.get("EXUVIA_COMPACT_AFTER", "30"))
_DATE_LIKE = re.compile(r"^\d{4}-\d{2}")


class PartitionError(ValueError):
    """A partitioned run returned something that can't be committed."""


def normalize_partition_value(value: Any) -> str:
    """Convert a partition value to the canonical text form stored in manifests
    (matching DuckDB's ``cast(col as varchar)``)."""
    if type(value).__module__ == "numpy" and hasattr(value, "item") and not isinstance(value, (list, tuple)):
        try:
            value = value.item()
        except ValueError:
            pass
    if (
        value is None
        or (isinstance(value, float) and math.isnan(value))
        or type(value).__name__ in ("NAType", "NaTType")
    ):
        raise PartitionError("partition value cannot be null")
    if isinstance(value, (dict, list, tuple, set, frozenset)):
        raise PartitionError(f"invalid partition value {value!r}")
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (bytes, bytearray, memoryview)):
        try:
            return bytes(value).decode("utf-8")
        except UnicodeDecodeError as e:
            raise PartitionError(f"invalid UTF-8 bytes partition value: {e}") from e
    if isinstance(value, str):
        return value
    return str(value)


def normalize_drop_partitions(values: Any) -> list[str]:
    """Normalize a list/iterable of partition values to drop into a deduplicated,
    order-preserving list of canonical partition strings."""
    if isinstance(values, dict):
        raise PartitionError("drop_partitions must be a list of partition values, not a dict")
    if isinstance(values, (str, bytes, bytearray, memoryview)) or not isinstance(values, Iterable):
        items: Iterable[Any] = (values,)
    else:
        items = values
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        s = normalize_partition_value(item)
        if s not in seen:
            seen.add(s)
            out.append(s)
    return out


@dataclass
class Manifest:
    """One version of a partitioned output. ``partitions``: value ->
    (digest, rows); ``files``: [{file, partitions, rows}], ``file`` relative
    to the project root."""

    key: str
    partitions: dict[str, tuple[str, int]] = field(default_factory=dict)
    files: list[dict[str, Any]] = field(default_factory=list)
    version: int | None = None

    @property
    def logical_id(self) -> str:
        return logical_id(self.key, self.partitions)

    @property
    def rows(self) -> int:
        return sum(rows for _, rows in self.partitions.values())


def logical_id(key: str, partitions: dict[str, tuple[str, int]]) -> str:
    canon = json.dumps([key, sorted((v, d) for v, (d, _) in partitions.items())], separators=(",", ":"))
    return hashlib.sha256(canon.encode()).hexdigest()[:16]


def period(value: str) -> str:
    """The group a partition is compacted with: its year for a date-like value."""
    return value[:4] if _DATE_LIKE.match(value) else ""


@dataclass
class Commit:
    manifest: Manifest
    written: list[str]  # files new in this version (to upload), relative to the project root
    retracted_rows: int = 0
    changed_partitions: list[str] = field(default_factory=list)
    removed_partitions: list[str] = field(default_factory=list)


def _lit(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def _ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _sortable(value: str) -> tuple[int, Any]:
    try:
        return (0, float(value))
    except ValueError:
        return (1, value)


def sort_values(values: Any) -> list[str]:
    """Partition values in order: numbers by value, the rest as text (ISO dates sort as dates)."""
    return sorted(values, key=_sortable)


def in_range(value: str, lo: str | None, hi: str | None) -> bool:
    """Whether ``value`` lies in [lo, hi], compared as numbers when both are, as text otherwise."""
    for bound, ok in ((lo, lambda a, b: a >= b), (hi, lambda a, b: a <= b)):
        if bound is None or bound == "":
            continue
        a, b = _sortable(value), _sortable(bound)
        if not (ok(a[1], b[1]) if a[0] == b[0] else ok(value, bound)):
            return False
    return True


def duckdb_config(scratch: str) -> dict[str, Any]:
    """Settings of a DuckDB connection that writes outputs, spilling to ``scratch``."""
    cfg: dict[str, Any] = {
        "autoinstall_known_extensions": False,
        "autoload_known_extensions": False,
        "temp_directory": scratch,
    }
    limit = os.environ.get("EXUVIA_DUCKDB_MEMORY_LIMIT", "").strip()
    if limit:
        cfg["memory_limit"] = limit
    return cfg


class Writer:
    """Writes chunks for one node: Parquet files named by the SHA-256 of
    their bytes under ``out_dir``. ``rel`` makes a written path relative to
    the project root; ``local`` gives a recorded file's local path,
    downloading it from the artifact store when needed."""

    def __init__(self, out_dir: Path, rel: Callable[[Path], str], local: Callable[[str], str]):
        import duckdb

        self.out_dir = out_dir
        self.rel = rel
        self.local = local
        out_dir.mkdir(parents=True, exist_ok=True)
        self._scratch = tempfile.TemporaryDirectory(prefix="exuvia-part-")
        try:
            self.con = duckdb.connect(config=duckdb_config(self._scratch.name))
        except BaseException:
            self._scratch.cleanup()
            raise
        self.created: set[str] = set()  # files this writer made that did not exist before

    def close(self) -> None:
        try:
            self.con.close()
        finally:
            self._scratch.cleanup()

    def __enter__(self) -> "Writer":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    def _keep(self, tmp: Path) -> str:
        with open(tmp, "rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()[:16]
        final = self.out_dir / f"{digest}.parquet"
        rel = self.rel(final)
        if final.exists():
            tmp.unlink()
        else:
            tmp.replace(final)
            self.created.add(rel)
        return rel

    def discard_unused(self, keep: set[str]) -> None:
        """Delete the files this writer made that ``keep`` doesn't use (a
        day's chunk folded into its year in the same commit): nothing else
        can refer to them."""
        for rel in self.created - keep:
            with contextlib.suppress(OSError):
                Path(self.local(rel)).unlink()
        self.created &= keep

    def write(self, select_sql: str) -> str:
        fd, name = tempfile.mkstemp(dir=self.out_dir, suffix=".tmp")
        os.close(fd)
        tmp = Path(name)
        try:
            self.con.execute(f"copy ({select_sql}) to {_lit(str(tmp))} ({DUCKDB_PARQUET})")
            return self._keep(tmp)
        finally:
            if tmp.exists():
                tmp.unlink()

    def write_partitioned(self, table: str, key: str, values: list[str]) -> dict[str, str]:
        """One chunk per value, in one pass over ``table``: {value: file}.
        COPY ... PARTITION_BY names a folder after each value, which a value
        such as ``..`` would break, so the rows are split by the value's
        index in ``values`` instead; that column isn't written."""
        self.con.execute("create or replace temp table _idx (v varchar, i integer)")
        self.con.executemany("insert into _idx values (?, ?)", [(v, i) for i, v in enumerate(values)])
        tmp = Path(tempfile.mkdtemp(dir=self.out_dir, prefix=".split-"))
        try:
            self.con.execute(
                f"copy (select {table}.*, _idx.i as __exuvia_i from {table} join _idx "
                f"on cast({table}.{_ident(key)} as varchar) = _idx.v) to {_lit(str(tmp / 'o'))} "
                f"({DUCKDB_PARQUET}, partition_by (__exuvia_i))"
            )
            out: dict[str, str] = {}
            for sub in (tmp / "o").iterdir():
                i = int(sub.name.split("=", 1)[1])
                (src,) = list(sub.iterdir())
                out[values[i]] = self._keep(src)
            return out
        finally:
            import shutil

            shutil.rmtree(tmp, ignore_errors=True)

    def schema(self, files: list[str]) -> list[dict[str, str]]:
        if not files:
            return []
        paths = "[" + ", ".join(_lit(self.local(f)) for f in files) + "]"
        rows = self.con.execute(f"describe select * from read_parquet({paths}, union_by_name = true)").fetchall()
        return [{"name": r[0], "type": r[1]} for r in rows]


def _load_retract_table(
    con: Any,
    base: Manifest,
    unique: list[str],
    retract: list[dict[str, Any]],
    type_map: dict[str, str],
) -> tuple[list[str], set[str]]:
    """Validate retraction key records and load them into temp table ``_retract``.

    Returns ``(req_cols, held_partitions)``. Raises ``PartitionError`` or
    ``keys.KeyViolation`` before any data is mutated if a record is malformed,
    missing required columns, has unknown columns, has nulls, or cannot cast to
    the column's declared/stored type.
    """
    key = base.key
    req_cols = [key] + [k for k in unique if k != key]
    req_set = set(req_cols)
    cleaned: list[tuple[str, ...]] = []
    seen: set[tuple[str, ...]] = set()
    held: set[str] = set()
    for idx, item in enumerate(retract):
        if not isinstance(item, dict):
            raise keys.KeyViolation(f"retract entry {idx} must be a JSON object with columns {', '.join(req_cols)}")
        missing = [c for c in req_cols if c not in item]
        if missing:
            raise keys.KeyViolation(
                f"retract entry {idx} is missing required key column(s): {', '.join(missing)} "
                f"(expected {', '.join(req_cols)})"
            )
        extra = [c for c in item if c not in req_set]
        if extra:
            raise keys.KeyViolation(
                f"retract entry {idx} has unexpected column(s): {', '.join(extra)} "
                f"(expected only {', '.join(req_cols)})"
            )
        row_vals: list[str] = []
        for c in req_cols:
            v = item[c]
            if v is None or (isinstance(v, float) and v != v):
                raise keys.KeyViolation(f"retract entry {idx} has null `{c}`: every key column is required")
            if isinstance(v, (dict, list)):
                raise keys.KeyViolation(f"retract entry {idx} has invalid `{c}` value {v!r}")
            s = str(v)
            row_vals.append(s)
        tup = tuple(row_vals)
        if tup not in seen:
            seen.add(tup)
            cleaned.append(tup)
            held.add(tup[0])
    # Validate type compatibility against known column types (from stored output or incoming batch).
    for col in req_cols:
        col_type = type_map.get(col)
        if not col_type:
            continue
        col_idx = req_cols.index(col)
        for tup in cleaned:
            raw_v = tup[col_idx]
            try:
                (casted,) = con.execute(f"select try_cast(? as {col_type})", [raw_v]).fetchone() or (None,)
            except Exception:  # noqa: BLE001 - exotic DuckDB type name; fall back to varchar comparison
                break
            if casted is None:
                raise keys.KeyViolation(
                    f"invalid key value {raw_v!r} for `{col}` (expected {col_type})"
                )
    col_defs = ", ".join(f"{_ident(c)} varchar" for c in req_cols)
    con.execute(f"create or replace temp table _retract ({col_defs})")
    if cleaned:
        ph = ", ".join("?" for _ in req_cols)
        con.executemany(f"insert into _retract values ({ph})", cleaned)
    return req_cols, held


def _match_sql(left: str, right: str, req_cols: list[str], type_map: dict[str, str]) -> str:
    """SQL join predicate matching ``left`` (stored/new table) against ``right``
    (``_retract`` varchar table) on every required partition+key column."""
    parts: list[str] = []
    for c in req_cols:
        qc = _ident(c)
        col_type = type_map.get(c)
        if col_type and col_type.upper() not in ("VARCHAR", "TEXT", "STRING"):
            parts.append(f"{left}.{qc} = cast({right}.{qc} as {col_type})")
        else:
            parts.append(f"cast({left}.{qc} as varchar) = {right}.{qc}")
    return " and ".join(parts)


def commit(
    base: Manifest,
    staged: str | None,
    w: Writer,
    *,
    full_refresh: bool = False,
    unique: list[str] | None = None,
    on_duplicate: str = "error",
    verified: bool = False,
    merge: bool = False,
    retract: list[dict[str, Any]] | None = None,
    drop_partitions: list[str] | None = None,
    log: Callable[[str], None] | None = None,
) -> Commit | None:
    """Commit the rows of the Parquet file ``staged`` (None: no rows) on top
    of ``base``: each partition they hold replaces that partition; with
    ``full_refresh`` every partition they don't hold is dropped too. Returns
    None when nothing changed: identical rows write nothing.

    With ``merge`` (which needs ``unique``) the rows update or insert by key
    into the stored rows of the partitions they hold, and those partitions
    are replaced by the result: stored rows whose key the run didn't return
    stay. A full refresh doesn't merge.

    With ``retract`` (explicit opt-in list of ``{partition_by, *unique}`` dicts
    on a ``merge`` node), matching stored rows are removed from their
    partitions—removing a partition altogether when its last row is retracted.
    Replaying a retraction whose keys are absent changes nothing and returns
    None.

    With ``drop_partitions`` (list of partition values from
    ``exuvia.drop_partitions()`` or a push's ``drop_partitions=``), those
    stored partitions are removed without a full refresh. Dropping an absent
    partition is a no-op; combining ``drop_partitions`` with ``full_refresh``
    or writing/retracting the same partition in the same run raises
    ``PartitionError``.

    With a ``unique`` key (keys.py) the rows must hold it, and so must the
    whole output they make, whether or not anything changed: raises
    KeyViolation otherwise, having written nothing that stays. ``verified``
    says ``base`` was already checked against this key, so only the run's
    rows need checking against the partitions that stay; otherwise every
    row of the output is checked (a key declared or changed since)."""
    key = base.key
    con = w.con
    has_retract = retract is not None and len(retract) > 0
    if retract is not None:
        if not (merge and unique):
            raise PartitionError(
                "retracting keys requires a keyed merge node (declare partition_by, key, and merge=True)"
            )
        if full_refresh:
            raise PartitionError("retract cannot be combined with full_refresh")
    drop_set: set[str] = set()
    if drop_partitions is not None:
        drop_set = set(normalize_drop_partitions(drop_partitions))
        if full_refresh and drop_set:
            raise PartitionError("drop_partitions cannot be combined with full_refresh")
    has_drop = bool(drop_set)
    digests: dict[str, tuple[str, int]] = {}
    retracted_rows = 0
    retract_touched: set[str] = set()
    if staged is not None:
        con.execute("create or replace temp table _new as select * from read_parquet(?)", [staged])
        (count,) = con.execute("select count(*) from _new").fetchone() or (0,)
        if not count:
            staged = None  # no rows: nothing to replace, whatever the columns
    type_map: dict[str, str] = {}
    if base.files:
        for col_info in w.schema([f["file"] for f in base.files]):
            type_map[col_info["name"]] = col_info["type"]
    if staged is not None:
        desc = con.execute("describe _new").fetchall()
        cols = [r[0] for r in desc]
        for col_name, col_type, *_ in desc:
            type_map.setdefault(col_name, col_type)
        if key not in cols:
            raise PartitionError(
                f"the node is partitioned by `{key}`, but the table it returned has no `{key}` column "
                f"(it has {', '.join(cols) or 'none'})"
            )
        q = _ident(key)
        (nulls,) = con.execute(f"select count(*) from _new where {q} is null").fetchone() or (0,)
        if nulls:
            some = "1 row" if nulls == 1 else f"{nulls} rows"
            raise PartitionError(f"{some} returned {'has' if nulls == 1 else 'have'} no `{key}`: every row needs a partition value")
        if has_drop:
            staged_parts = {
                v for (v,) in con.execute(f"select distinct cast({q} as varchar) from _new").fetchall()
            }
            conflict = sort_values(staged_parts & drop_set)
            if conflict:
                shown = ", ".join(conflict[:5]) + (f" and {len(conflict) - 5} more" if len(conflict) > 5 else "")
                raise PartitionError(
                    f"cannot both write and drop the same partition(s) in one run: {shown}"
                )
        if unique:
            extra = keys.check(con, "_new", unique)
            if extra and on_duplicate != "last":
                raise keys.duplicates_error(con, "_new", unique, extra)
            if extra:
                con.execute(f"create or replace temp table _new as {keys.keep_last_sql(keys.read_numbered(staged), unique)}")
                if log:
                    log(f"exuvia: kept the last row for each key ({', '.join(unique)}); "
                        f"dropped {extra} row{'s' if extra != 1 else ''} that repeated one\n")
    req_cols: list[str] = []
    held_retract: set[str] = set()
    if has_retract:
        assert unique is not None and retract is not None
        req_cols, held_retract = _load_retract_table(con, base, unique, retract, type_map)
        if has_drop:
            retract_conflict = sort_values(held_retract & drop_set)
            if retract_conflict:
                shown = ", ".join(retract_conflict[:5]) + (
                    f" and {len(retract_conflict) - 5} more" if len(retract_conflict) > 5 else ""
                )
                raise PartitionError(
                    f"cannot both retract keys from and drop the same partition(s) in one push: {shown}"
                )
        if staged is not None:
            overlap_pred = _match_sql("n", "r", req_cols, type_map)
            (overlap,) = con.execute(
                f"select count(*) from _new n where exists (select 1 from _retract r where {overlap_pred})"
            ).fetchone() or (0,)
            if overlap:
                raise keys.KeyViolation(
                    f"cannot both update and retract the same key in one push ({overlap} conflicting "
                    f"row{'s' if overlap != 1 else ''})"
                )
    if staged is not None:
        q = _ident(key)
        if merge and unique and not full_refresh:
            merged, retracted_rows, retract_touched = _merge_stored(
                base, unique, w, req_cols=req_cols if has_retract else None,
                held_retract=held_retract, type_map=type_map,
            )
            if merged and log:
                log(f"exuvia: merged into the stored rows of {merged} partition{'s' if merged != 1 else ''} by key "
                    f"({', '.join(unique)})\n")
            if retracted_rows and log:
                log(f"exuvia: retracted {retracted_rows} row{'s' if retracted_rows != 1 else ''} by key\n")
            if merged and verified and key not in unique:
                # Per partition the key holds; a key can still repeat across them.
                keys.check_rows(con, "_new", unique, key, merge=True)
        # Each row as text, hashed; a partition's digest hashes its rows' hashes in order.
        rows = con.execute(
            f"select v, sha256(string_agg(h, '' order by h)), count(*) from "
            f"(select cast({q} as varchar) v, sha256(cast(_new as varchar)) h from _new) group by v"
        ).fetchall()
        digests = {v: (d, int(n)) for v, d, n in rows}
    elif has_retract:
        assert unique is not None
        q = _ident(key)
        retracted_rows, retract_touched = _retract_stored(base, req_cols, held_retract, type_map, w)
        if retracted_rows:
            if log:
                log(f"exuvia: retracted {retracted_rows} row{'s' if retracted_rows != 1 else ''} by key\n")
            rows = con.execute(
                f"select v, sha256(string_agg(h, '' order by h)), count(*) from "
                f"(select cast({q} as varchar) v, sha256(cast(_new as varchar)) h from _new) group by v"
            ).fetchall()
            digests = {v: (d, int(n)) for v, d, n in rows}
    changed = sort_values(v for v, (d, _) in digests.items() if (base.partitions.get(v) or (None,))[0] != d)
    if full_refresh:
        removed = sort_values(set(base.partitions) - set(digests))
    else:
        removed_set: set[str] = drop_set & set(base.partitions)
        if retract_touched and (retracted_rows > 0):
            # Any partition touched by a retraction that now has 0 surviving rows is removed.
            removed_set.update(v for v in retract_touched if v not in digests)
        removed = sort_values(removed_set)
    if not changed and not removed:
        if unique and not verified:
            keys.check_output(con, [w.local(f["file"]) for f in base.files], unique, key)
        return None
    if unique and verified and key not in unique and changed:
        # The run's rows against the stored rows that stay.
        gone = set(changed) | set(removed)
        con.execute("create or replace temp table _gone (v varchar)")
        con.executemany("insert into _gone values (?)", [(v,) for v in gone])
        stay = [w.local(f["file"]) for f in base.files if set(f["partitions"]) - gone]
        keys.check_against(con, "_new", stay, "_gone", unique, key, merge=merge)
    if len(changed) == 1:
        (v,) = changed
        new = {v: w.write(f"select * from _new where cast({_ident(key)} as varchar) = {_lit(v)}")}
    elif changed:
        new = w.write_partitioned("_new", key, changed)
    else:
        new = {}
    files = _without(base, set(changed) | set(removed), w)
    files += [{"file": new[v], "partitions": [v], "rows": digests[v][1]} for v in changed]
    partitions = {v: p for v, p in base.partitions.items() if v not in removed}
    partitions.update({v: digests[v] for v in changed})
    manifest = compact(Manifest(key, partitions, files), w)
    if unique and not verified:
        try:
            keys.check_output(con, [w.local(f["file"]) for f in manifest.files], unique, key, merge=merge)
        except keys.KeyViolation:
            w.discard_unused(set())  # nothing refers to what this commit wrote
            raise
    used = {f["file"] for f in manifest.files}
    w.discard_unused(used)
    before = {f["file"] for f in base.files}
    return Commit(
        manifest,
        [f["file"] for f in manifest.files if f["file"] not in before],
        retracted_rows=retracted_rows,
        changed_partitions=changed,
        removed_partitions=removed,
    )


def _merge_stored(
    base: Manifest,
    unique: list[str],
    w: Writer,
    *,
    req_cols: list[str] | None = None,
    held_retract: set[str] | None = None,
    type_map: dict[str, str] | None = None,
) -> tuple[int, int, set[str]]:
    """Turn ``_new`` (one run's rows) into the full rows of the partitions it
    holds (plus any partitions touched by ``_retract``): its rows, plus each
    stored row of those partitions whose key it didn't return and didn't
    retract. Reads only the files that hold one of them. Returns
    ``(merged_partition_count, retracted_rows, retract_touched_partitions)``."""
    con, key = w.con, base.key
    q = _ident(key)
    held = {v for (v,) in con.execute(f"select distinct cast({q} as varchar) from _new").fetchall()}
    retract_parts = (held_retract or set()) & set(base.partitions)
    touched = sort_values((held | retract_parts) & set(base.partitions))
    files = [w.local(f["file"]) for f in base.files if set(f["partitions"]) & set(touched)]
    if not files:
        return 0, 0, set()
    con.execute("create or replace temp table _touched (v varchar)")
    con.executemany("insert into _touched values (?)", [(v,) for v in touched])
    # The same key in the same partition: the run's row wins.
    on = " and ".join(
        [f"cast(o.{q} as varchar) = cast(n.{q} as varchar)"] + [f"o.{_ident(k)} = n.{_ident(k)}" for k in unique if k != key]
    )
    paths = "[" + ", ".join(_lit(p) for p in files) + "]"
    retracted_rows = 0
    retract_filter = ""
    if req_cols and retract_parts:
        pred = _match_sql("o", "r", req_cols, type_map or {})
        (cnt,) = con.execute(
            f"select count(*) from read_parquet({paths}, union_by_name = true) o "
            f"where cast(o.{q} as varchar) in (select v from _touched) "
            f"and exists (select 1 from _retract r where {pred})"
        ).fetchone() or (0,)
        retracted_rows = int(cnt)
        retract_filter = f" and not exists (select 1 from _retract r where {pred})"
    con.execute("drop table if exists _run")
    con.execute("alter table _new rename to _run")
    con.execute(
        f"create temp table _new as select * from _run union all by name "
        f"select o.* from read_parquet({paths}, union_by_name = true) o "
        f"where cast(o.{q} as varchar) in (select v from _touched) "
        f"and not exists (select 1 from _run n where {on}){retract_filter}"
    )
    con.execute("drop table _run")
    return len(touched), retracted_rows, retract_parts


def _retract_stored(
    base: Manifest,
    req_cols: list[str],
    held_retract: set[str],
    type_map: dict[str, str],
    w: Writer,
) -> tuple[int, set[str]]:
    """Retract keys in ``_retract`` from ``base`` when no new rows are upserted.
    Populates ``_new`` with surviving rows of the touched partitions if at least
    one stored row matched. Returns ``(retracted_rows, touched_partitions)``."""
    con, key = w.con, base.key
    q = _ident(key)
    touched = sort_values(held_retract & set(base.partitions))
    if not touched:
        return 0, set()
    files = [w.local(f["file"]) for f in base.files if set(f["partitions"]) & set(touched)]
    if not files:
        return 0, set()
    con.execute("create or replace temp table _touched (v varchar)")
    con.executemany("insert into _touched values (?)", [(v,) for v in touched])
    paths = "[" + ", ".join(_lit(p) for p in files) + "]"
    pred = _match_sql("o", "r", req_cols, type_map)
    (cnt,) = con.execute(
        f"select count(*) from read_parquet({paths}, union_by_name = true) o "
        f"where cast(o.{q} as varchar) in (select v from _touched) "
        f"and exists (select 1 from _retract r where {pred})"
    ).fetchone() or (0,)
    retracted_rows = int(cnt)
    if not retracted_rows:
        return 0, set()
    con.execute(
        f"create or replace temp table _new as "
        f"select o.* from read_parquet({paths}, union_by_name = true) o "
        f"where cast(o.{q} as varchar) in (select v from _touched) "
        f"and not exists (select 1 from _retract r where {pred})"
    )
    return retracted_rows, set(touched)


def _without(base: Manifest, drop: set[str], w: Writer) -> list[dict[str, Any]]:
    """``base``'s files without the partitions in ``drop``: a file holding
    some of them and others is rewritten with only the others (copy-on-write)."""
    out = []
    for f in base.files:
        hit = drop.intersection(f["partitions"])
        if not hit:
            out.append(f)
            continue
        keep = [p for p in f["partitions"] if p not in drop]
        if keep:
            gone = ", ".join(_lit(p) for p in sort_values(hit))
            name = w.write(
                f"select * from read_parquet({_lit(w.local(f['file']))}) "
                f"where cast({_ident(base.key)} as varchar) not in ({gone}) order by {_ident(base.key)}"
            )
            out.append({"file": name, "partitions": keep, "rows": sum(base.partitions[p][1] for p in keep)})
    return out


def compact(m: Manifest, w: Writer, *, force: bool = False) -> Manifest:
    """Merge the files of every period that has several into one, once the
    output has more than ``COMPACT_AFTER`` files beyond one per period."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for f in m.files:
        groups.setdefault(period(min(f["partitions"], key=_sortable)), []).append(f)
    if not force and len(m.files) <= len(groups) + COMPACT_AFTER:
        return m
    files: list[dict[str, Any]] = []
    for g in sorted(groups):
        fs = groups[g]
        if len(fs) == 1:
            files.append(fs[0])
            continue
        paths = "[" + ", ".join(_lit(w.local(f["file"])) for f in fs) + "]"
        name = w.write(f"select * from read_parquet({paths}, union_by_name = true) order by {_ident(m.key)}")
        parts = sort_values(p for f in fs for p in f["partitions"])
        files.append({"file": name, "partitions": parts, "rows": sum(f["rows"] for f in fs)})
    return Manifest(m.key, dict(m.partitions), files)


def prune(files: list[dict[str, Any]], lo: str | None, hi: str | None) -> list[dict[str, Any]]:
    """The files holding a partition in [lo, hi], ordered by their first
    partition, so that reading them in turn gives the oldest rows first."""
    files = sorted(files, key=lambda f: _sortable(f["partitions"][0]) if f["partitions"] else (2, ""))
    if not lo and not hi:
        return files
    return [f for f in files if any(in_range(p, lo, hi) for p in f["partitions"])]
