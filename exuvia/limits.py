"""What one run may use: memory and CPU time.

A node's processes share the machine, and on the default local executor the
container, with the hub. ``Watch`` measures a run from outside, together with
every process it started, and stops it once it is over a limit, so the run
fails with the reason and the hub goes on.

Measured, not ``setrlimit``: RLIMIT_AS counts the address space a process
reserves, and DuckDB and Arrow reserve far more than they use; RLIMIT_CPU and
RLIMIT_AS are also per process, so each child would get a limit of its own.

Memory is what only the run holds (anonymous and shared memory, and what of it
is swapped out). Files it reads through a memory map are left out: the system
takes those pages back when it needs them. A run that allocates very fast can
go past its limit for the moment until the next look at it, so leave some room.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
from typing import Any, Callable

from . import winjob

# For every run that sets none of its own; 0: no limit.
RUN_MEMORY_MB = int(os.environ.get("EXUVIA_RUN_MEMORY_MB") or 0)
RUN_CPU_SECONDS = float(os.environ.get("EXUVIA_RUN_CPU_SECONDS") or 0)

MB = 1024 * 1024
# The share of a run's memory limit that DuckDB may use before it spills to
# disk; the rest is for Python and what the node itself holds.
DUCKDB_SHARE = 0.7
# The longest and shortest time between two looks at a run. In between, it is
# the time the run needs at least to reach its limit from where it is.
SLOWEST_S, FASTEST_S = 0.5, 0.02
BYTES_PER_S = 4 * 1024 * MB

_UNITS = {"": 1, "b": 1, "kb": 1000, "mb": 1000**2, "gb": 1000**3, "tb": 1000**4,
          "kib": 1024, "mib": 1024**2, "gib": 1024**3, "tib": 1024**4}


def duckdb_memory(setting: str, memory_mb: float | None) -> str | None:
    """DuckDB's ``memory_limit`` in a run: ``setting``
    (EXUVIA_DUCKDB_MEMORY_LIMIT), or less when the run may use less than that.
    By default DuckDB takes most of the machine's memory before it spills,
    which would stop a run with a limit that could have spilled."""
    setting = setting.strip()
    if not memory_mb:
        return setting or None
    share = int(memory_mb * DUCKDB_SHARE)
    size = re.fullmatch(r"([\d.]+)\s*([a-z]*)", setting.lower())
    if size and size[2] in _UNITS:
        try:
            if float(size[1]) * _UNITS[size[2]] <= share * MB:
                return setting
        except ValueError:
            return setting  # not a size: DuckDB says so
    elif setting:
        return setting
    return f"{share}MiB"


# -- measuring ----------------------------------------------------------------
def _kb(path: str, names: tuple[str, ...]) -> dict[str, int]:
    """The ``name: 123 kB`` lines of a /proc file, in bytes."""
    out: dict[str, int] = {}
    with open(path, encoding="ascii", errors="ignore") as f:
        for line in f:
            name, _, rest = line.partition(":")
            if name in names:
                out[name] = int(rest.split()[0]) * 1024
    return out


def _linux_memory(pid: int) -> int:
    got = _kb(f"/proc/{pid}/status", ("RssAnon", "RssShmem", "VmSwap", "VmRSS"))
    if "RssAnon" not in got:  # a sandbox's own /proc (gVisor), or a process that has ended
        return got.get("VmRSS", 0)
    return got["RssAnon"] + got.get("RssShmem", 0) + got.get("VmSwap", 0)


def _linux(group: int, limit: int | None) -> tuple[int, float]:
    tick = os.sysconf("SC_CLK_TCK")
    each: dict[int, int] = {}
    cpu = 0
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat", "rb") as f:
                stat = f.read().rpartition(b")")[2].split()  # after the name, which can hold anything
            if int(stat[2]) != group:
                continue
            cpu += sum(map(int, stat[11:15]))  # its own, and that of its children that have ended
            each[int(name)] = _linux_memory(int(name))
        except (OSError, ValueError, IndexError):  # it has just ended
            continue
    memory = sum(each.values())
    if limit and memory > limit and len(each) > 1:
        # A forked child (multiprocessing) shares its parent's pages until it
        # writes to them, and both count them. Only now, as this is slow.
        memory = 0
        for pid, plain in each.items():
            try:
                got = _kb(f"/proc/{pid}/smaps_rollup", ("Pss_Anon", "Pss_Shmem", "SwapPss"))
                memory += sum(got.values()) if "Pss_Anon" in got else plain
            except (OSError, ValueError, IndexError):
                memory += plain
    return memory, cpu / tick


def _clock(text: str) -> float:
    """Seconds in ps's ``[[dd-]hh:]mm:ss.cc``."""
    days, _, rest = text.rpartition("-")
    secs = 0.0
    for part in rest.split(":"):
        secs = secs * 60 + float(part)
    return secs + int(days or 0) * 86400


def _ps(group: int) -> tuple[int, float]:
    """macOS, which has no /proc."""
    said = subprocess.run(
        ["ps", "-A", "-o", "pgid=,rss=,time="],
        capture_output=True, text=True, timeout=10, env={**os.environ, "LC_ALL": "C"},
    ).stdout
    memory, cpu = 0, 0.0
    for line in said.splitlines():
        cols = line.split()
        if len(cols) == 3 and cols[0] == str(group):
            memory += int(cols[1]) * 1024
            cpu += _clock(cols[2])
    return memory, cpu


def usage(proc: Any, limit: int | None = None) -> tuple[int, float] | None:
    """Bytes of memory and seconds of CPU time used by a runner and what it
    started (the process group, or the job on Windows, that ``pool.kill``
    ends). ``limit``: the bytes that matter, above which Linux takes a closer
    look. On Windows the memory is the most used so far. None: not to be had."""
    if sys.platform == "win32":
        return winjob.usage(proc)
    try:
        return _linux(proc.pid, limit) if sys.platform.startswith("linux") else _ps(proc.pid)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


class Watch:
    """Looks at a run until ``stop``, and calls ``kill`` once it is over a
    limit; ``over`` then says which one. ``memory_mb`` and ``cpu_seconds`` are
    the node's own, or None for this server's."""

    def __init__(self, proc: Any, memory_mb: float | None, cpu_seconds: float | None, kill: Callable[[], None]):
        self.memory_mb, self.cpu_seconds = memory_mb or RUN_MEMORY_MB, cpu_seconds or RUN_CPU_SECONDS
        self._own_memory, self._own_cpu = bool(memory_mb), bool(cpu_seconds)
        self._proc, self._kill = proc, kill
        self.over: str | None = None  # memory | cpu
        self.memory = 0  # bytes, at the last look
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def start(self) -> bool:
        """False when there is a limit that can't be watched here."""
        if not (self.memory_mb or self.cpu_seconds):
            return True
        first = usage(self._proc)
        if first is None:
            return False
        self._cpu_before = first[1]  # a warm runner's imports are not the node's
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        limit = int(self.memory_mb * MB)
        cores = os.cpu_count() or 1
        wait = 0.0
        while not self._stop.wait(wait):
            got = usage(self._proc, limit)
            if got is None:
                wait = SLOWEST_S
                continue
            self.memory, cpu = got[0], got[1] - self._cpu_before
            if limit and self.memory > limit:
                self.over = "memory"
            elif self.cpu_seconds and cpu > self.cpu_seconds:
                self.over = "cpu"
            if self.over:
                if not self._stop.is_set():
                    self._kill()
                return
            wait = SLOWEST_S
            if limit:
                wait = min(wait, (limit - self.memory) / BYTES_PER_S)
            if self.cpu_seconds:
                wait = min(wait, (self.cpu_seconds - cpu) / cores)
            wait = max(wait, FASTEST_S if sys.platform != "darwin" else SLOWEST_S / 2)  # each look starts a ps there

    @property
    def error(self) -> str:
        """Why the run was stopped."""
        if self.over == "memory":
            why = "the node's memory_mb" if self._own_memory else "EXUVIA_RUN_MEMORY_MB; set memory_mb= on the node to change it"
            return f"used more than its memory limit of {self.memory_mb:,g} MB ({why})"
        why = "the node's cpu_seconds" if self._own_cpu else "EXUVIA_RUN_CPU_SECONDS; set cpu_seconds= on the node to change it"
        return f"used more than its limit of {self.cpu_seconds:g}s of CPU time ({why})"
