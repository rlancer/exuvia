"""Application progress reporting for running nodes (#646).

A Python node calls ``exuvia.progress(completed=320, total=500, unit="files",
phase="Parsing")`` while it runs. Progress travels out-of-band (never parsed
from stdout/stderr):

- Inside the node subprocess, ``ProgressWriter`` coalesces bursts and writes
  the latest snapshot atomically to ``spec["progress_path"]``.
- ``LocalExecutor`` watches ``progress_path`` via ``ProgressWatcher`` and
  hands updates to ``on_progress``.
- ``RemoteExecutor`` / ``executor_service`` stream ``{"type": "progress"}``
  frames alongside ``log`` frames over NDJSON.
- ``DesktopRunner`` / ``runners.Broker`` piggyback the latest progress on
  the runner's heartbeat/log POST.
- ``RunProgressTracker`` on ``Workspace`` keys updates by ``(run_id, attempt)``,
  rate-limits/coalesces SSE broadcasts with a trailing flush, preserves the
  latest snapshot for reconnects, ignores late events from prior attempts, and
  keeps cancellation, failure and completion authoritative.
"""

from __future__ import annotations

import json
import math
import os
import threading
import time
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

MAX_UNIT_LEN = 32
MAX_PHASE_LEN = 120
EMIT_INTERVAL_S = 0.1
POLL_INTERVAL_S = 0.08
RETRY_S = 0.02  # a write that found the file in use is tried again this soon
CLOSE_WAIT_S = 1.0  # and for this long at most once the node is done
MAX_TRACKED_RUNS = 1000

ProgressFn = Callable[[dict[str, Any]], None]


def _check_number(name: str, value: Any) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"exuvia.progress() {name} must be a number, not {type(value).__name__}")
    if not math.isfinite(value):
        raise ValueError(f"exuvia.progress() {name} must be finite")
    if value < 0:
        raise ValueError(f"exuvia.progress() {name} must be >= 0")
    if value == 0:
        return 0 if isinstance(value, int) else 0.0
    return value


def _check_label(name: str, value: Any, max_len: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"exuvia.progress() {name} must be text or None, not {type(value).__name__}")
    cleaned = " ".join(value.split())
    if not cleaned:
        return None
    if len(cleaned) > max_len:
        return cleaned[: max_len - 1].rstrip() + "…"
    return cleaned


def normalize(
    completed: Any,
    total: Any = None,
    unit: Any = None,
    phase: Any = None,
) -> dict[str, Any]:
    """Validate and normalize ``exuvia.progress()`` arguments."""
    comp = _check_number("completed", completed)
    tot = None if total is None else _check_number("total", total)
    u = _check_label("unit", unit, MAX_UNIT_LEN)
    p = _check_label("phase", phase, MAX_PHASE_LEN)
    return {"completed": comp, "total": tot, "unit": u, "phase": p}


def parse_payload(raw: Any) -> dict[str, Any] | None:
    """Validate an untrusted progress dict from a runner or executor.
    Returns None when malformed."""
    if not isinstance(raw, dict) or "completed" not in raw:
        return None
    try:
        out = normalize(raw.get("completed"), raw.get("total"), raw.get("unit"), raw.get("phase"))
    except (TypeError, ValueError):
        return None
    seq = raw.get("seq")
    if seq is not None:
        if isinstance(seq, bool) or not isinstance(seq, int) or seq < 1:
            return None
        out["seq"] = seq
    updated_at = raw.get("updated_at")
    if updated_at is not None and not isinstance(updated_at, bool) and isinstance(updated_at, (int, float)) and math.isfinite(updated_at) and updated_at > 0:
        out["updated_at"] = float(updated_at)
    return out


class ProgressWriter:
    """Subprocess-side writer that coalesces rapid ``exuvia.progress()`` calls
    and writes the latest snapshot atomically to ``path``.

    Every write takes the newest report there is, one write at a time, so a
    slow one never puts an older snapshot over a newer one. On Windows the
    file cannot be replaced while someone reads it: that write is tried again
    shortly, so the last report always arrives."""

    def __init__(self, path: Path, *, min_interval: float = EMIT_INTERVAL_S):
        self.path = Path(path)
        self.min_interval = max(0.0, min_interval)
        self._lock = threading.Lock()  # the fields below; never held during a write
        self._writing = threading.Lock()  # one write at a time; taken before _lock
        self._seq = 0
        self._last_flush = 0.0
        self._last_meta: tuple[Any, Any, Any] | None = None
        self._latest: dict[str, Any] | None = None
        self._written = 0  # the seq of the snapshot in the file
        self._timer: threading.Timer | None = None
        self._closed = False

    def report(
        self,
        completed: int | float,
        total: int | float | None = None,
        unit: str | None = None,
        phase: str | None = None,
    ) -> None:
        self.report_normalized(normalize(completed, total, unit, phase))

    def report_normalized(self, norm: dict[str, Any]) -> None:
        with self._lock:
            if self._closed:
                return
            self._seq += 1
            self._latest = {**norm, "seq": self._seq, "updated_at": time.time()}
            meta = (norm["total"], norm["unit"], norm["phase"])
            now = time.monotonic()
            done = norm["total"] is not None and norm["completed"] >= norm["total"]
            immediate = (
                self._last_flush == 0.0
                or self.min_interval <= 0.0
                or meta != self._last_meta
                or done
                or (now - self._last_flush) >= self.min_interval
            )
            self._last_meta = meta
            if immediate:
                if self._timer is not None:
                    self._timer.cancel()
                    self._timer = None
                self._last_flush = now
            else:
                self._flush_in(max(0.01, self.min_interval - (now - self._last_flush)))
        if immediate:
            self._flush()

    def _flush_in(self, delay: float) -> None:
        """Flush after ``delay`` unless a flush is already due. Call with ``_lock`` held."""
        if self._timer is None and not self._closed:
            t = threading.Timer(delay, self._trailing_flush)
            t.daemon = True
            self._timer = t
            t.start()

    def _trailing_flush(self) -> None:
        with self._lock:
            self._timer = None
            if self._closed:
                return
            self._last_flush = time.monotonic()
        self._flush()

    def _flush(self) -> bool:
        """Write the newest report if the file does not have it. False when
        it could not be written yet; unless closed, it is tried again."""
        with self._writing:
            with self._lock:
                payload = self._latest
            if payload is None or payload["seq"] <= self._written:
                return True
            if self._write_atomic(payload):
                self._written = payload["seq"]
                return True
        with self._lock:
            self._flush_in(RETRY_S)
        return False

    def _write_atomic(self, payload: dict[str, Any]) -> bool:
        """False when the file is in use (Windows). Any other failure is
        final: progress is never worth failing a node for."""
        tmp = self.path.with_name(f".{self.path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            tmp.write_text(json.dumps(payload), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError as e:
            with suppress(OSError):
                tmp.unlink(missing_ok=True)
            return not isinstance(e, PermissionError)
        return True

    def close(self) -> None:
        with self._lock:
            self._closed = True
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
        deadline = time.monotonic() + CLOSE_WAIT_S
        while not self._flush() and time.monotonic() < deadline:
            time.sleep(0.01)


class ProgressWatcher:
    """Host-side watcher that polls ``path`` while a subprocess runs and
    forwards each new valid snapshot to ``on_progress``."""

    def __init__(self, path: Path, on_progress: ProgressFn, *, interval: float = POLL_INTERVAL_S):
        self.path = Path(path)
        self.on_progress = on_progress
        self.interval = max(0.01, interval)
        self._stop = threading.Event()
        self._last_stat: tuple[int, int, int] | None = None
        self._last_seq = 0
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2.0)

    def _check_once(self) -> None:
        try:
            st = self.path.stat()
        except OSError:
            return
        sig = (st.st_mtime_ns, st.st_ino, st.st_size)
        if sig == self._last_stat:
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self._last_stat = sig
        parsed = parse_payload(raw)
        if parsed is None:
            return
        seq = parsed.get("seq", 0)
        if seq and seq <= self._last_seq:
            return
        if seq:
            self._last_seq = seq
        with suppress(Exception):
            self.on_progress(parsed)

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            self._check_once()


@dataclass
class _RunEntry:
    node: str = ""
    batch_id: str | None = None
    attempt: int = 0
    active: bool = False
    terminal: bool = False
    progress: dict[str, Any] | None = None
    last_seq: int = 0
    last_emit: float = 0.0
    last_meta: tuple[Any, Any, Any] | None = None
    pending_emit: dict[str, Any] | None = None
    pending_cb: Callable[[dict[str, Any]], None] | None = None
    timer: threading.Timer | None = None


class RunProgressTracker:
    """Control-plane state for live application progress across runs.

    Keys updates by ``(run_id, attempt)``, coalesces bursts with a trailing
    flush so the latest count is never lost, retains the latest value for
    reconnecting clients, rejects late updates from superseded attempts, and
    treats cancellation, failure and completion as authoritative.
    """

    def __init__(self, *, min_interval: float = EMIT_INTERVAL_S):
        self.min_interval = max(0.0, min_interval)
        self._lock = threading.Lock()
        self._entries: dict[str, _RunEntry] = {}
        self.version = 0

    def start_attempt(self, run_id: str, attempt: int, *, node: str, batch_id: str | None = None) -> None:
        with self._lock:
            entry = self._entries.get(run_id)
            if entry is None:
                entry = self._entries[run_id] = _RunEntry()
            if entry.terminal:
                return
            if entry.timer is not None:
                entry.timer.cancel()
                entry.timer = None
            entry.node = node
            entry.batch_id = batch_id
            entry.attempt = int(attempt)
            entry.active = True
            entry.progress = None
            entry.last_seq = 0
            entry.last_emit = 0.0
            entry.last_meta = None
            entry.pending_emit = None
            entry.pending_cb = None
            self.version += 1

    def end_attempt(self, run_id: str, attempt: int, *, next_attempt: int | None = None) -> None:
        with self._lock:
            entry = self._entries.get(run_id)
            if entry is None or entry.attempt != attempt:
                return
            if entry.timer is not None:
                entry.timer.cancel()
                entry.timer = None
            entry.pending_emit = None
            entry.pending_cb = None
            entry.active = False
            entry.progress = None
            if next_attempt is not None and not entry.terminal:
                entry.attempt = int(next_attempt)
            self.version += 1

    def finish(self, run_id: str) -> None:
        with self._lock:
            entry = self._entries.get(run_id)
            if entry is None:
                entry = self._entries[run_id] = _RunEntry()
            if entry.timer is not None:
                entry.timer.cancel()
                entry.timer = None
            entry.pending_emit = None
            entry.pending_cb = None
            entry.active = False
            entry.terminal = True
            entry.progress = None
            self.version += 1
            if len(self._entries) > MAX_TRACKED_RUNS:
                for rid in list(self._entries):
                    if len(self._entries) <= MAX_TRACKED_RUNS:
                        break
                    if self._entries[rid].terminal and rid != run_id:
                        del self._entries[rid]

    def update(
        self,
        run_id: str,
        attempt: int,
        raw: dict[str, Any],
        *,
        redact: Callable[[str | None], str | None] | None = None,
        on_emit: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any] | None:
        parsed = parse_payload(raw)
        if parsed is None:
            return None
        if redact is not None:
            unit = _check_label("unit", redact(parsed["unit"]), MAX_UNIT_LEN) if parsed["unit"] is not None else None
            phase = _check_label("phase", redact(parsed["phase"]), MAX_PHASE_LEN) if parsed["phase"] is not None else None
        else:
            unit, phase = parsed["unit"], parsed["phase"]
        emit_event: dict[str, Any] | None = None
        with self._lock:
            entry = self._entries.get(run_id)
            if entry is None or entry.terminal or not entry.active or entry.attempt != attempt:
                return None
            seq = parsed.get("seq")
            if seq is not None:
                if seq <= entry.last_seq:
                    return None
                next_seq = seq
            else:
                next_seq = entry.last_seq + 1
            prog: dict[str, Any] = {
                "completed": parsed["completed"],
                "total": parsed["total"],
                "unit": unit,
                "phase": phase,
                "attempt": attempt,
                "seq": next_seq,
                "updated_at": time.time(),
            }
            entry.progress = prog
            entry.last_seq = next_seq
            self.version += 1
            event = {
                "type": "run_progress",
                "run_id": run_id,
                "node": entry.node,
                "batch_id": entry.batch_id,
                "attempt": attempt,
                "progress": dict(prog),
            }
            meta = (prog["total"], prog["unit"], prog["phase"])
            now = time.monotonic()
            done = prog["total"] is not None and prog["completed"] >= prog["total"]
            immediate = (
                entry.last_emit == 0.0
                or self.min_interval <= 0.0
                or meta != entry.last_meta
                or done
                or (now - entry.last_emit) >= self.min_interval
            )
            entry.last_meta = meta
            if on_emit is not None:
                if immediate:
                    if entry.timer is not None:
                        entry.timer.cancel()
                        entry.timer = None
                    entry.pending_emit = None
                    entry.pending_cb = None
                    entry.last_emit = now
                    emit_event = event
                else:
                    entry.pending_emit = event
                    entry.pending_cb = on_emit
                    if entry.timer is None:
                        delay = max(0.01, self.min_interval - (now - entry.last_emit))
                        t = threading.Timer(delay, self._flush_emit, args=(run_id, attempt))
                        t.daemon = True
                        entry.timer = t
                        t.start()
        if emit_event is not None and on_emit is not None:
            on_emit(emit_event)
        return dict(prog)

    def _flush_emit(self, run_id: str, attempt: int) -> None:
        event: dict[str, Any] | None = None
        cb: Callable[[dict[str, Any]], None] | None = None
        with self._lock:
            entry = self._entries.get(run_id)
            if entry is None:
                return
            entry.timer = None
            if entry.terminal or not entry.active or entry.attempt != attempt or entry.pending_emit is None:
                entry.pending_emit = None
                entry.pending_cb = None
                return
            event = entry.pending_emit
            cb = entry.pending_cb
            entry.pending_emit = None
            entry.pending_cb = None
            entry.last_emit = time.monotonic()
        if event is not None and cb is not None:
            with suppress(Exception):
                cb(event)

    def get(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            entry = self._entries.get(run_id)
            if entry is None or entry.terminal or not entry.active or entry.progress is None:
                return None
            return dict(entry.progress)

    def attempt_of(self, run_id: str) -> int | None:
        with self._lock:
            entry = self._entries.get(run_id)
            if entry is None or entry.attempt <= 0:
                return None
            return entry.attempt

    def enrich_run(self, run: dict[str, Any]) -> dict[str, Any]:
        """Return a shallow copy of ``run`` with live ``attempt`` and
        ``progress`` (null unless the run is currently running with progress)."""
        out = dict(run)
        rid = out.get("id")
        if not isinstance(rid, str):
            return out
        attempt = self.attempt_of(rid)
        if attempt is not None:
            out["attempt"] = attempt
        out["progress"] = self.get(rid) if out.get("status") == "running" else None
        return out
