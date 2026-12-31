"""Rows a partitioned node saves while it runs (:func:`exuvia.save`).

A run's output changes only when the run succeeds, so a node that works
through fifty items and is stopped at the fortieth would lose all of them. A
node that calls ``exuvia.save(rows)`` as it goes loses none it saved:

* **In the node's process** each save is a Parquet file in ``saved/`` under
  the run's output folder, whole or not there at all, with the node's state at
  that point beside it (:func:`write`).
* **Where the run was asked for** (Workspace._execute), when the run fails,
  times out or is stopped, those files become the output's *kept rows*
  (:func:`keep`): one Parquet file and ``kept.json`` under
  ``.exuvia/kept/<node>/``. The output itself has not changed.
* **The next run**, or this one's next attempt, starts from them
  (:func:`load`): their partitions are in ``exuvia.partitions()``, their state
  in ``exuvia.state()``. When it succeeds, they are stored with what it saved
  and returned (:func:`combine`), and the kept rows are deleted.

Kept rows hold what a run made on top of one version of the output, for one
partition column and one person when the output is private; if any of those is
another by then, they are not used.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

FOLDER = "saved"  # under a run's output folder
NAME = re.compile(r"[0-9]{6}\.(parquet|json)")
META = "kept.json"
NOTE = "run.json"  # in a run's output folder, beside saved/
STATE_FILE_MAX = 2_000_000  # bytes: exuvia.STATE_MAX_BYTES, and room for what is around it
_lock = threading.Lock()


# -- in the node's process ----------------------------------------------------------
def write(rt: dict[str, Any], value: Any) -> int:
    """Keep ``value``'s rows for the running node. Returns how many there were."""
    import pyarrow.compute as pc
    import pyarrow.parquet as pq

    from .partitioned import normalize_partition_value, sort_values
    from .runner import _check_partitioned, _write_table

    column = rt["partition_by"]
    _check_partitioned(value, column)
    if value is None:
        return 0
    if rt.get("source_files"):
        raise RuntimeError(
            "exuvia.save: this run has attached files (exuvia.attach_file), which are kept only if it succeeds, and saved "
            "rows may name them. Return those rows, or attach the files in a node after this one."
        )
    folder = Path(rt["out_dir"]) / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=folder, prefix=".save-", suffix=".tmp")
    os.close(fd)
    tmp = Path(name)
    try:
        rows, schema = _write_table(value, tmp) or (0, [])
        if not rows:
            return 0
        if column not in [c["name"] for c in schema]:
            raise ValueError(f"exuvia.save: the node is partitioned by `{column}`, but these rows have no `{column}` column")
        values = pc.unique(pq.ParquetFile(tmp).read(columns=[column])[column]).to_pylist()
        if any(v is None or v != v for v in values):
            raise ValueError(f"exuvia.save: every row needs a `{column}`, the partition it belongs to")
        held = {normalize_partition_value(v) for v in values}
        with _lock:  # a node may save from several threads
            done: set[str] = rt.setdefault("saved_partitions", set())
            again = sort_values(held & done)
            if again and not rt.get("merge"):
                raise ValueError(
                    f"exuvia.save: {', '.join(again[:5])} {'was' if len(again) == 1 else 'were'} saved already in this run. A "
                    f"partition is replaced whole, so save all of a `{column}`'s rows at once (or give the node a key and "
                    "merge=True)."
                )
            dropped = sort_values(held & set(rt.get("drop_partitions") or ()))
            if dropped:
                raise ValueError(f"exuvia.save: {', '.join(dropped[:5])} was given to exuvia.drop_partitions() in this run")
            n = rt["saves"] = rt.get("saves", 0) + 1
            state = _state(rt, done | held)
            # The state first: a file of rows that is there always has its state beside it.
            if state is not None:
                part = folder / f"{n:06d}.json.tmp"
                part.write_text(json.dumps(state), encoding="utf-8")
                part.replace(folder / f"{n:06d}.json")
            tmp.replace(folder / f"{n:06d}.parquet")
            done |= held
            have: list[str] = rt["partitions"]
            have[:] = sort_values({*have, *held})
        return rows
    finally:
        tmp.unlink(missing_ok=True)


def _state(rt: dict[str, Any], saved: set[str]) -> dict[str, Any] | None:
    """The node's state as a run starting from these saves should find it;
    None when it is what this run started with. ``exuvia.changed_files`` marks
    every file as read when it is called, so only those saved stay marked."""
    state = rt["state"]._changed()
    reading: dict[str, dict[str, Any]] = rt.get("reading") or {}
    if state is None or not reading:
        return state
    marks = dict(state.get("changed_files") or {})
    for key, r in reading.items():
        # A name with no hash is one the node still has to read, or whose rows it has to drop.
        files = {n: h if r["now"].get(n) == h else "" for n, h in {**dict.fromkeys(r["was"], ""), **r["seen"]}.items()}
        files.update({n: h for n, h in r["now"].items() if n in saved})
        marks[key] = {"files": files, "code": r["code"]}
    return {**state, "changed_files": marks}


def names(out_dir: Path) -> list[str]:
    """What a run left in its ``saved/`` folder, in order: each Parquet file, and its state when it has one."""
    folder = Path(out_dir) / FOLDER
    if not folder.is_dir():
        return []
    found = {p.name for p in folder.iterdir() if NAME.fullmatch(p.name)}
    return sorted(n for n in found if f"{n[:6]}.parquet" in found)


def checked(sent: Any) -> list[str]:
    """The names another machine says a run saved, or ValueError."""
    if sent is None:
        return []
    if not isinstance(sent, list) or not all(isinstance(n, str) and NAME.fullmatch(n) for n in sent):
        raise ValueError("the answer names saved rows that no run could have saved")
    return sent


# -- where the run was asked for ----------------------------------------------------
@dataclass
class Saved:
    """The saves of one run."""

    files: list[str]
    state: dict[str, Any] | None  # at the last of them; None: as the run was given it


def of_run(out_dir: Path) -> Saved:
    found = names(out_dir)
    folder = Path(out_dir) / FOLDER
    state = None
    for n in reversed(found):
        if n.endswith(".json"):
            with contextlib.suppress(OSError, ValueError):
                if (folder / n).stat().st_size <= STATE_FILE_MAX:
                    data = json.loads((folder / n).read_text(encoding="utf-8"))
                    state = data if isinstance(data, dict) else None
            break
    return Saved([str(folder / n) for n in found if n.endswith(".parquet")], state)


@dataclass
class Kept:
    """Rows runs that did not finish left for the next one."""

    folder: Path
    file: str
    partitions: list[str]
    rows: int
    state: dict[str, Any] | None
    state_from: float | None  # when the stored state it grew from was saved


def folder_of(state_dir: Path, node: str, params_key: str) -> Path:
    return state_dir / "kept" / node / hashlib.sha256(params_key.encode()).hexdigest()[:16]


def load(folder: Path, *, partition_by: str, version: int | None, owner: str | None) -> Kept | None:
    """The kept rows in ``folder``, if they still fit the output: see the module docstring."""
    meta = _meta(folder)
    if meta is None or meta.get("partition_by") != partition_by or meta.get("version") != version or meta.get("owner") != owner:
        return None
    file = folder / str(meta.get("file"))
    if not file.is_file():
        return None
    state = meta.get("state")
    return Kept(folder, str(file), [str(p) for p in meta.get("partitions") or []], int(meta.get("rows") or 0),
                state if isinstance(state, dict) else None, meta.get("state_from"))


def _meta(folder: Path) -> dict[str, Any] | None:
    try:
        meta = json.loads((folder / META).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return meta if isinstance(meta, dict) else None


def note(staging: Path, **what: Any) -> None:
    """Write down, before a run starts, what :func:`keep` has to know of it: the
    process may end before the run does (Workspace._recover_saved)."""
    staging.mkdir(parents=True, exist_ok=True)
    (staging / NOTE).write_text(json.dumps(what), encoding="utf-8")


def noted(state_dir: Path) -> list[Path]:
    """The output folders of runs that never got as far as cleaning up."""
    return sorted(p.parent for p in (state_dir / "staging").glob(f"*/{NOTE}"))


def is_full_refresh(staging: Path) -> bool:
    return bool(json.loads((staging / NOTE).read_text(encoding="utf-8")).get("full_refresh"))


def settled(staging: Path) -> None:
    shutil.rmtree(staging, ignore_errors=True)


def keep(state_dir: Path, staging: Path, before: Kept | None = None) -> Kept | None:
    """Make what the run in ``staging`` saved, on top of the kept rows it
    started from (``before``; read again when not given), the kept rows.
    None when it saved nothing."""
    saved = of_run(staging)
    if not saved.files:
        return None
    run = json.loads((staging / NOTE).read_text(encoding="utf-8"))
    folder = state_dir / run["folder"]
    before = before or load(folder, partition_by=run["partition_by"], version=run["version"], owner=run["owner"])
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{hashlib.sha256(os.urandom(16)).hexdigest()[:16]}.parquet"
    made = folder / name
    sources = [*([before.file] if before else []), *saved.files]
    partitions, rows = combine(sources, made, run["partition_by"], run["unique"] if run["merge"] else None)
    state = saved.state
    if state is None and before is not None and run["state"]:  # the run was given the kept state, and left it as it was
        state = before.state
    meta = {
        "file": name, "partition_by": run["partition_by"], "partitions": partitions, "rows": rows, "state": state,
        "state_from": run["state_from"], "version": run["version"], "owner": run["owner"], "run_id": staging.name,
    }
    tmp = folder / f"{META}.tmp"
    tmp.write_text(json.dumps(meta), encoding="utf-8")
    tmp.replace(folder / META)  # from here on the new file is the one that counts
    for old in folder.glob("*.parquet"):
        if old.name != name:
            old.unlink(missing_ok=True)
    return Kept(folder, str(made), partitions, rows, state, run["state_from"])


def forget(folder: Path) -> None:
    shutil.rmtree(folder, ignore_errors=True)


def forget_private(state_dir: Path) -> int:
    """Delete the kept rows of private outputs (Workspace.clear_restricted_outputs)."""
    gone = 0
    for meta_file in (state_dir / "kept").glob(f"*/*/{META}"):
        if (_meta(meta_file.parent) or {}).get("owner"):
            forget(meta_file.parent)
            gone += 1
    return gone


def combine(
    sources: list[str], dest: Path, partition_by: str, unique: list[str] | None, *, without: Iterable[str] = (),
) -> tuple[list[str], int]:
    """Write the rows of ``sources`` (Parquet files, oldest first) as one file:
    where two hold the same partition, the later one's rows; with ``unique``
    (a node with merge=True), where two hold the same key in it. ``without``:
    partitions left out of the first source, the ones the run dropped.
    Returns the partitions it holds and its row count."""
    import duckdb

    from .partitioned import PartitionError, duckdb_config, sort_values
    from .partitioned import _ident as ident
    from .partitioned import _lit as lit
    from .runner import DUCKDB_PARQUET

    by = [f"cast({ident(partition_by)} as varchar)", *(ident(k) for k in unique or [] if k != partition_by)]
    files = "[" + ", ".join(lit(s) for s in sources) + "]"
    with tempfile.TemporaryDirectory(prefix="exuvia-saved-") as scratch, duckdb.connect(config=duckdb_config(scratch)) as con:
        try:
            con.execute("create temp table _source (path varchar, n integer)")
            con.executemany("insert into _source values (?, ?)", [(s, i) for i, s in enumerate(sources)])
            con.execute("create temp table _without (v varchar)")
            if gone := [(v,) for v in without]:
                con.executemany("insert into _without values (?)", gone)
            con.execute(
                f"copy (select * exclude (_exuvia_file, _exuvia_n, file_row_number) from (select r.*, s.n as _exuvia_n "
                f"from read_parquet({files}, union_by_name = true, filename = '_exuvia_file', file_row_number = true) r "
                f"join _source s on s.path = r._exuvia_file "
                f"where not (s.n = 0 and {by[0]} in (select v from _without))) "
                f"qualify _exuvia_n = max(_exuvia_n) over (partition by {', '.join(by)}) "
                f"order by _exuvia_n, file_row_number) "
                f"to {lit(str(dest))} ({DUCKDB_PARQUET})"
            )
            found = con.execute(f"select {by[0]}, count(*) from read_parquet(?) group by 1", [str(dest)]).fetchall()
        except duckdb.Error as e:
            dest.unlink(missing_ok=True)
            raise PartitionError(f"the rows saved with exuvia.save() and those returned don't fit in one table: {e}") from e
    return sort_values([v for v, _ in found]), sum(n for _, n in found)
