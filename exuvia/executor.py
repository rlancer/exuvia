"""Where nodes actually run.

The control plane (``Workspace``) decides *what* runs and *when*; an
``Executor`` runs one node and hands back a content-addressed artifact.

* ``LocalExecutor`` — a pool of pre-warmed, single-use subprocesses on this
  machine (the default).
* ``RemoteExecutor`` — the same thing behind HTTP (``exuvia executor``), so
  execution can live in a container anywhere: Cloudflare Containers, Fly,
  Cloud Run, Kubernetes, a beefy box at the office. All traffic flows from the
  control plane to the executor, so a laptop can drive a cloud executor
  without being reachable from it.

Both satisfy the same contract and are exercised by the same tests.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import tempfile
import threading
import time
import zipfile
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol

from . import filestamp, limits, packages, saved_rows
from .pool import WarmPool, kill
from .run_progress import ProgressFn, ProgressWatcher
from .project import VIEW_DIR, is_link
from .runner import DUCKDB_PARQUET

RUN_TIMEOUT_S = int(os.environ.get("EXUVIA_RUN_TIMEOUT", "1800"))
BUNDLE_MAX_BYTES = int(os.environ.get("EXUVIA_BUNDLE_MAX_MB", "50")) * 1024 * 1024
SKIP_DIRS = {"__pycache__", "node_modules"}

# Per-run cap on stored/streamed log text; 0 turns the cap off.
MAX_LOG_BYTES = int(os.environ.get("EXUVIA_MAX_LOG_KB", "1024")) * 1024

# How long a run waits, once its runner has ended, for output from a process
# the node started and left running; counted from the last thing printed.
LEFTOVER_S = 5.0

LogFn = Callable[[str], None]


def _kb(n: int) -> str:
    return f"{n / 1024:,.0f} KB" if n < 10 * 1024 * 1024 else f"{n / 1024 / 1024:,.1f} MB"


class CappedLog:
    """A ``LogFn`` that passes at most about ``limit`` bytes of one run's
    output on to ``sink``: the first three quarters as they arrive, then the
    last quarter when ``close()`` is called, with a marker line at the cut and
    another saying how much was dropped from the middle. The tail matters
    because a failing node's traceback is written last.

    Sizes are tracked here, so the sink (the run store, the event bus, an
    NDJSON stream) never needs to re-read what it already has. Calls are
    serialized: a runner's output arrives on the threads of its HTTP
    requests. ``close()`` goes after the executor returns, and what comes
    after it on a truncated log is not kept."""

    def __init__(self, sink: LogFn, limit: int | None = None):
        self.sink = sink
        self.limit = MAX_LOG_BYTES if limit is None else limit
        self.tail_limit = self.limit // 4
        self.head_limit = self.limit - self.tail_limit
        self.size = 0  # bytes passed through as the head
        self.dropped = 0  # bytes that will appear in neither head nor tail
        self.truncated = False
        self._tail: deque[bytes] = deque()
        self._tail_size = 0
        self._lock = threading.Lock()

    def __call__(self, text: str) -> None:
        with self._lock:
            self._take(text)

    def _take(self, text: str) -> None:
        if self.limit <= 0:
            self.sink(text)
            return
        data = text.encode("utf-8", errors="replace")
        if not self.truncated:
            room = self.head_limit - self.size
            if len(data) <= room:
                self.size += len(data)
                self.sink(text)
                return
            head, data = data[:room], data[room:]
            if head:
                self.sink(head.decode("utf-8", errors="ignore"))
            self.size = self.head_limit
            self.truncated = True
            self.sink(
                f"\n[exuvia] log truncated: output reached {_kb(self.head_limit)}; from here on only the last "
                f"{_kb(self.tail_limit)} is kept, added when the run ends (EXUVIA_MAX_LOG_KB)\n"
            )
        self._tail.append(data)
        self._tail_size += len(data)
        while self._tail_size > self.tail_limit:
            excess = self._tail_size - self.tail_limit
            first = self._tail[0]
            if len(first) <= excess:
                self._tail.popleft()
                cut = len(first)
            else:
                self._tail[0] = first[excess:]
                cut = excess
            self._tail_size -= cut
            self.dropped += cut

    def close(self) -> None:
        """Write the kept tail. Safe to call more than once."""
        with self._lock:
            self._close()

    def _close(self) -> None:
        if not self.truncated or not self._tail:
            return
        tail = b"".join(self._tail)
        self._tail.clear()
        self._tail_size = 0
        if self.dropped:
            # start the kept tail on a line boundary when there is one
            nl = tail.find(b"\n")
            if 0 <= nl < len(tail) - 1:
                self.dropped += nl + 1
                tail = tail[nl + 1 :]
            self.sink(f"[exuvia] log truncated: {_kb(self.dropped)} dropped; the last part follows\n")
        self.sink(tail.decode("utf-8", errors="ignore"))


@dataclass
class ExecRequest:
    run_id: str
    node: str
    kind: str  # python | sql
    path: str  # node file, relative to root
    root: Path  # project root (code + helpers + data)
    out_dir: Path  # where the artifact must end up (control-plane side)
    inputs: dict[str, dict[str, Any]] = field(default_factory=dict)  # dep -> {path, kind, artifact_id}
    # Allowed upstream source files (exuvia.open_file / exuvia.read_file, #852):
    # file_id -> {path, filename, media_type, size, sha256}. ``path`` is None for one
    # that is not on this machine: ``fetch_file`` gets it (its path) if the node opens it.
    input_files: dict[str, dict[str, Any]] = field(default_factory=dict)
    fetch_file: Callable[[str], str] | None = None
    params: dict[str, Any] = field(default_factory=dict)  # the run parameters this node declared
    # The project's environment variables (envvars.py), set in the node's
    # process on top of the environment it starts with.
    env: dict[str, str] = field(default_factory=dict)
    # A partitioned node (partitioned.py): its partition column, and the
    # partition values its output holds (empty on a full refresh), which
    # the node reads with exuvia.partitions().
    partition_by: str | None = None
    partitions: list[str] = field(default_factory=list)
    merge: bool = False  # it has merge=True: exuvia.save() may then add to a partition it saved
    # What the node kept from its last runs (exuvia.state()).
    state: dict[str, Any] = field(default_factory=dict)
    # Short-lived per-attempt run identity assertions (run_identity.py), kept
    # out of env/os.environ and read inside the node via exuvia.identity_token().
    run_identity: dict[str, Any] | None = None
    # Seconds the attempt may take (the node's ``timeout``); None: RUN_TIMEOUT_S.
    timeout: float | None = None
    # MB of memory and seconds of CPU time it may use, with the processes it
    # starts (the node's ``memory_mb``, ``cpu_seconds``); None: limits.py's.
    memory_mb: float | None = None
    cpu_seconds: float | None = None
    # A hash of what the node's code does (its logic_hash), for exuvia.changed_files.
    code: str | None = None
    # Whether the run was cancelled before its process started (the control
    # plane's view): checked before starting it, so a cancel that arrives
    # while inputs are read or packages install is not lost.
    cancelled: Callable[[], bool] | None = None
    # Live application progress callback from ``exuvia.progress(...)`` (progress.py).
    on_progress: ProgressFn | None = None

    @property
    def time_limit(self) -> float:
        return self.timeout or RUN_TIMEOUT_S

    def is_cancelled(self) -> bool:
        return bool(self.cancelled and self.cancelled())


@dataclass
class ExecResult:
    ok: bool
    error: str | None = None
    artifact_id: str | None = None
    artifact_path: str | None = None
    kind: str | None = None
    rows: int | None = None
    schema: list[dict[str, str]] | None = None
    # What the node published with exuvia.post ({markdown, view} each), for
    # the timeline (timeline.py); checked again where they are kept.
    posts: list[dict[str, Any]] | None = None
    # What it emailed with exuvia.email (mail.compose), sent if it succeeds
    # (mail.send_run).
    emails: list[dict[str, Any]] | None = None
    # What the node keeps for its next run (exuvia.state()), when the run
    # changed it; saved only if the run succeeds. None: unchanged.
    state: dict[str, Any] | None = None
    # Versioned source files attached with exuvia.attach_file() (#737).
    source_files: list[dict[str, Any]] | None = None
    # Partition values marked for removal with exuvia.drop_partitions() (#851).
    drop_partitions: list[str] | None = None
    # Files under ``out_dir/saved`` that the node left with exuvia.save(),
    # whether or not it succeeded (saved_rows.py).
    saved: list[str] = field(default_factory=list)

    @classmethod
    def from_runner(cls, d: dict[str, Any]) -> "ExecResult":
        return cls(
            ok=bool(d.get("ok")),
            error=d.get("error"),
            artifact_id=d.get("artifact_id"),
            artifact_path=d.get("artifact_path"),
            kind=d.get("kind"),
            rows=d.get("rows"),
            schema=d.get("schema"),
            posts=d.get("posts") if isinstance(d.get("posts"), list) else None,
            emails=d.get("emails") if isinstance(d.get("emails"), list) else None,
            state=d.get("state") if isinstance(d.get("state"), dict) else None,
            source_files=d.get("source_files") if isinstance(d.get("source_files"), list) else None,
            drop_partitions=d.get("drop_partitions") if isinstance(d.get("drop_partitions"), list) else None,
        )


class Executor(Protocol):
    def start(self) -> None: ...
    def close(self) -> None: ...
    def execute(self, req: ExecRequest, on_log: LogFn) -> ExecResult:
        """Blocking. Streams output lines to ``on_log``."""
        ...
    def cancel(self, run_id: str) -> bool: ...


# -- local ------------------------------------------------------------------
class _Output:
    """Reads a runner's output on a thread of its own, a line at a time, into
    ``on_log``. The pipe ends only when every process that holds it has
    ended, and what a node starts holds it too: a run that read to the end
    would wait for a process its node had left running, however long."""

    def __init__(self, stream: Any, on_log: LogFn, on_error: Callable[[], None]):
        self._stream = stream
        self._on_log: LogFn | None = on_log
        self._on_error = on_error
        self._error: BaseException | None = None
        self._rest = bytearray()  # an unfinished line
        self._lock = threading.Lock()
        self._quiet_since: float | None = time.monotonic()  # None: handling output now
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    @property
    def failed(self) -> bool:
        return self._error is not None

    def _read(self) -> None:
        with self._stream:
            while chunk := self._stream.read1(65536):
                if self._on_log is None:
                    continue  # nobody listens any more: keep nothing
                self._quiet_since = None
                with self._lock:
                    end = chunk.rfind(b"\n") + 1
                    if end:
                        self._emit(bytes(self._rest) + chunk[:end])
                        self._rest.clear()
                    self._rest += chunk[end:]
                self._quiet_since = time.monotonic()
        with self._lock:
            self._emit(bytes(self._rest))

    def _emit(self, data: bytes) -> None:
        for raw in io.BytesIO(data):  # one line a call: that is what gets redacted
            if self._on_log is None:
                return
            try:
                self._on_log(raw.decode("utf-8", errors="replace"))
            except BaseException as e:  # noqa: BLE001 - raised again on the run's own thread, by finish()
                self._error, self._on_log = e, None
                self._on_error()

    def finish(self) -> bool:
        """Call once the runner has ended: wait for the rest of its output.
        False when something else still holds the pipe and has been quiet
        for LEFTOVER_S; nothing goes to ``on_log`` after that, but the pipe
        is still read, so the process is not held up."""
        ended = time.monotonic()
        while True:
            quiet = self._quiet_since
            wait = LEFTOVER_S if quiet is None else max(quiet, ended) + LEFTOVER_S - time.monotonic()
            if wait <= 0:
                break
            self.thread.join(wait)
            if not self.thread.is_alive():
                break
        left = self.thread.is_alive()
        with self._lock:
            if left:
                self._emit(bytes(self._rest))
            self._rest.clear()
            self._on_log = None
        if self._error is not None:
            raise self._error
        return not left


class FileFetcher:
    """Gets the source files a running node opens that are not on this machine.
    The node leaves ``<file id>.want`` in ``folder`` (exuvia.open_file) and
    waits for ``<file id>.got``: the path, or why there is none."""

    def __init__(self, folder: Path, req: ExecRequest):
        self.folder, self.req = folder, req
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2.0)

    def _loop(self) -> None:
        while not self._stop.wait(0.05):
            for want in self.folder.glob("*.want"):
                fid = want.stem
                want.unlink(missing_ok=True)
                try:
                    if fid not in self.req.input_files or self.req.fetch_file is None:
                        raise FileNotFoundError(f"source file {fid} is not available")
                    answer = {"path": self.req.fetch_file(fid)}
                except Exception as e:  # noqa: BLE001 - the node gets the reason
                    answer = {"error": str(e)}
                part = self.folder / f"{fid}.part"
                with contextlib.suppress(OSError):  # the run is over and its folder gone
                    part.write_text(json.dumps(answer), encoding="utf-8")
                    part.replace(self.folder / f"{fid}.got")


class LocalExecutor:
    def __init__(
        self, cwd: Path, workers: int, packages_dir: Path | None = None, pool: WarmPool | None = None,
    ):
        """``packages_dir`` holds the installs of the packages projects
        declare in their pyproject.toml, shared by every project run here (an
        executor service); by default each project keeps its own, under
        ``.exuvia/packages``. ``pool``: warm runners shared with other
        executors (a hub's, Hub.pool), which its owner starts and closes;
        by default the executor has a pool of ``workers`` of its own."""
        self._owns_pool = pool is None
        self.pool = WarmPool(cwd, size=workers) if pool is None else pool
        self.packages_dir = packages_dir
        # A workspace's live view of its project's packages (set by
        # Workspace): installs through it show up in the workbench.
        self.packages: packages.Packages | None = None
        self._procs: dict[str, Any] = {}
        self._left: set[Any] = set()  # runners that ended and left something running
        self._starting: set[str] = set()  # runs in execute() whose process has not started yet
        self._cancelled: set[str] = set()
        self._lock = threading.Lock()

    def start(self) -> None:
        if self._owns_pool:
            self.pool.start()

    def close(self) -> None:
        """Stop this executor's runs, and its own pool (a shared one stays)."""
        with self._lock:
            procs = [*self._procs.values(), *self._left]
        for p in procs:
            kill(p)
        if self._owns_pool:
            self.pool.close()

    def execute(self, req: ExecRequest, on_log: LogFn) -> ExecResult:
        with self._lock:
            self._starting.add(req.run_id)
        try:
            res = self._execute(req, on_log)
            if req.partition_by:
                res.saved = saved_rows.names(req.out_dir)
            return res
        finally:
            with self._lock:
                self._starting.discard(req.run_id)
                self._cancelled.discard(req.run_id)

    def _execute(self, req: ExecRequest, on_log: LogFn) -> ExecResult:
        try:
            if self.packages is not None:
                site = self.packages.ensure_for_run(on_log)
            else:
                site = packages.ensure(
                    req.root,
                    self.packages_dir or req.root / ".exuvia" / "packages",
                    on_log,
                    shared=self.packages_dir is not None,
                )
        except packages.PackagesError as e:
            on_log(f"{e}\n")
            return ExecResult(ok=False, error=f"the packages in {packages.PYPROJECT} could not be installed: {_summary(str(e))}")
        with tempfile.TemporaryDirectory(prefix="exuvia-", ignore_cleanup_errors=True) as tmp:
            result_path = Path(tmp) / "result.json"
            progress_path = Path(tmp) / "progress.json"
            spec = {
                "root": str(req.root),
                "site": str(site) if site else None,
                "node": req.node,
                "kind": req.kind,
                "path": req.path,
                "inputs": {
                    d: {
                        "path": i.get("path"),
                        "kind": i["kind"],
                        **({"paths": i["paths"]} if "paths" in i else {}),
                        **({"view": i["view"]} if "view" in i else {}),
                        **({"transitive": True} if i.get("transitive") else {}),
                    }
                    for d, i in req.inputs.items()
                },
                "input_files": req.input_files,
                "params": req.params,
                "env": req.env,
                "partition_by": req.partition_by,
                "merge": req.merge,
                "partitions": req.partitions,
                "state": req.state,
                "run_identity": req.run_identity,
                "code": req.code,
                "fetch_dir": tmp if (req.input_files and req.fetch_file is not None) else None,
                "duckdb_memory_limit": limits.duckdb_memory(
                    os.environ.get("EXUVIA_DUCKDB_MEMORY_LIMIT", ""), req.memory_mb or limits.RUN_MEMORY_MB
                ),
                "out_dir": str(req.out_dir),
                "result_path": str(result_path),
                "progress_path": str(progress_path),
            }
            spec_path = Path(tmp) / "spec.json"
            spec_path.write_text(json.dumps(spec), encoding="utf-8")

            with self._lock:
                if req.run_id in self._cancelled or req.is_cancelled():  # before it could start
                    return ExecResult(ok=False, error="cancelled")
                proc = self.pool.take()
                self._procs[req.run_id] = proc
            assert proc.stdin and proc.stdout
            watcher = ProgressWatcher(progress_path, req.on_progress) if req.on_progress is not None else None
            if watcher is not None:
                watcher.start()
            fetcher = FileFetcher(Path(tmp), req) if spec["fetch_dir"] else None
            if fetcher is not None:
                fetcher.start()
            watch = limits.Watch(proc, req.memory_mb, req.cpu_seconds, lambda: kill(proc))
            if not watch.start():
                on_log("exuvia: this run's memory and CPU time can't be measured here, so their limits don't apply\n")
            with contextlib.suppress(OSError):
                proc.stdin.write(f"{spec_path}\n".encode())
            with contextlib.suppress(OSError):
                proc.stdin.close()
            timed_out = threading.Event()

            def time_up() -> None:
                timed_out.set()
                kill(proc)

            timer = threading.Timer(req.time_limit, time_up)
            timer.daemon = True
            timer.start()
            left = False
            output = _Output(proc.stdout, on_log, on_error=lambda: kill(proc))
            try:
                code = proc.wait()
                late = timed_out.is_set()  # not when only what the node left running is stopped below
                over = watch.over
                # On POSIX (especially macOS posix_spawn), a child that was mid-spawn
                # when the first killpg landed can survive in the same process group
                # (#945). Once proc has exited it cannot spawn any more, so a second
                # kill sweeps any straggler before finish() waits on the pipe.
                if late or over or output.failed or req.run_id in self._cancelled:
                    kill(proc)
                left = not output.finish()
                if left:
                    self._leave(proc, output, timer, watch)
                    on_log(
                        "\nexuvia: the runner has ended, but a process the node started is still running, and what it "
                        "prints from now on is not kept: wait for it in the node\n"
                    )
            finally:
                if output.failed:
                    kill(proc)
                    output.thread.join(2)
                if not left:
                    timer.cancel()
                    watch.stop()
                if watcher is not None:
                    watcher.stop()
                if fetcher is not None:
                    fetcher.stop()
                with self._lock:
                    self._procs.pop(req.run_id, None)

            if req.run_id in self._cancelled:
                return ExecResult(ok=False, error="cancelled")
            if late:
                why = "the node's timeout" if req.timeout else "EXUVIA_RUN_TIMEOUT; set timeout= on the node to change it"
                error = f"timed out after {req.time_limit:g}s ({why})"
                on_log(f"\nexuvia: {error}: the attempt was stopped\n")
                return ExecResult(ok=False, error=error)
            if over:
                on_log(f"\nexuvia: {watch.error}: the attempt was stopped\n")
                if over == "memory":
                    on_log(_memory_hint(req, limited=True))
                return ExecResult(ok=False, error=watch.error)
            if not result_path.exists():
                if code == -9:
                    on_log(_memory_hint(req))
                return ExecResult(ok=False, error=exit_reason(code))
            return ExecResult.from_runner(json.loads(result_path.read_text(encoding="utf-8")))

    def _leave(self, proc: Any, output: _Output, timer: threading.Timer, watch: limits.Watch) -> None:
        """The run is over, what its node started is not: it may go on, up to
        the time and the memory and CPU time the run had (``timer`` and ``watch``
        end it), or until this executor closes."""
        with self._lock:
            self._left.add(proc)

        def gone() -> None:
            output.thread.join()
            timer.cancel()
            watch.stop()
            with self._lock:
                self._left.discard(proc)

        threading.Thread(target=gone, daemon=True).start()

    def cancel(self, run_id: str) -> bool:
        """Stop a run: kill its process, or keep it from starting while its
        packages are still installing. False when it is not running here."""
        with self._lock:
            proc = self._procs.get(run_id)
            if proc is None and run_id not in self._starting:
                return False
            self._cancelled.add(run_id)
        if proc is not None:
            kill(proc)
        return True


def _memory_hint(req: ExecRequest, limited: bool = False) -> str:
    """How to need less memory, for the log of a run that ran out of it.
    ``limited``: it reached its own limit, within which DuckDB spills already."""
    spill = "" if limited else "set `EXUVIA_DUCKDB_MEMORY_LIMIT` (e.g. `2GB`) so DuckDB spills large joins and sorts to disk"
    if req.kind != "python":
        spill = spill or "select fewer columns or rows, or raise the limit with `-- memory_mb:`"
        return f"\nexuvia: hint — {spill}\n"
    return (
        "\nexuvia: hint — to avoid running out of memory on large tables, annotate upstream parameters with "
        "`duckdb.DuckDBPyRelation` (query via `duckdb.sql(...)`), move pure table transforms to a `.sql` node, or "
        f"{spill or 'raise the limit with `memory_mb=`'}\n"
    )


def exit_reason(code: int) -> str:
    """Why a runner ended without a result, for the run's error. A negative
    code is the signal that killed it (POSIX); a SIGKILL exuvia did not send
    is nearly always the kernel's out-of-memory killer."""
    if code >= 0:
        return f"runner exited with code {code}"
    import signal

    try:
        name = "SIGKILL" if -code == 9 else signal.Signals(-code).name
    except ValueError:
        name = f"signal {-code}"
    if -code == 9:
        return (
            f"runner was killed ({name}, exit code {code}): most likely it ran out of memory and the system's "
            "out-of-memory killer stopped it, or something outside exuvia killed it"
        )
    return f"runner was killed ({name}, exit code {code})"


def _summary(text: str) -> str:
    """What went wrong in an installer's output, on one line, for a run's
    error; the log has all of it. uv explains a failed resolution over
    several lines, after `╰─▶` (or `cause:` in its plain output), and other
    failures in its last line."""
    lines = [ln.strip() for ln in text.strip().splitlines()]
    for i, line in enumerate(lines):
        if "╰─▶" in line or line.startswith("cause:"):
            parts = [line.split("╰─▶", 1)[1] if "╰─▶" in line else line[len("cause:"):]]
            for more in lines[i + 1:]:
                if not more or more.startswith(("hint:", "help:", "cause:")):
                    break
                parts.append(more)
            if packages.CONFLICT_HINT in text:
                parts.append("(the == versions are the ones exuvia runs with)")
            return " ".join(p.strip() for p in parts)[:500]
    rest = [ln for ln in lines if ln and ln != packages.CONFLICT_HINT]
    return (rest[-1] if rest else text)[:500]


# -- project bundles ----------------------------------------------------------
def bundle_files(root: Path, contained: bool = False) -> list[Path]:
    """Files shipped to a remote executor: the project minus state, VCS,
    hidden files, caches and views (UI code no node can read, so editing a
    view does not ship a new bundle). ``contained``: also minus links to files
    outside the project, which on a hub can be another project's."""
    out: list[Path] = []
    inside = root.resolve()
    for dirpath, dirnames, filenames in os.walk(root):
        skip = SKIP_DIRS | {VIEW_DIR} if Path(dirpath) == root else SKIP_DIRS
        dirnames[:] = sorted(
            d for d in dirnames if not d.startswith(".") and d not in skip and not is_link(os.path.join(dirpath, d))
        )
        for f in sorted(filenames):
            p = Path(dirpath) / f
            if f.startswith(".") or (contained and p.is_symlink() and not p.resolve().is_relative_to(inside)):
                continue
            out.append(p)
    return out


def bundle_hash_of(entries: list[tuple[str, bytes]]) -> str:
    h = hashlib.sha256()
    for rel, data in sorted(entries):
        h.update(rel.encode())
        h.update(b"\0")
        h.update(hashlib.sha256(data).digest())
    return h.hexdigest()[:24]


def make_bundle(root: Path, contained: bool = False) -> tuple[str, bytes]:
    entries: list[tuple[str, bytes]] = []
    total = 0
    for p in bundle_files(root, contained):
        data = p.read_bytes()
        total += len(data)
        if total > BUNDLE_MAX_BYTES:
            raise RuntimeError(
                f"project is larger than EXUVIA_BUNDLE_MAX_MB ({BUNDLE_MAX_BYTES // 2**20} MB); "
                "keep large data in object storage, not the project folder"
            )
        entries.append((p.relative_to(root).as_posix(), data))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for rel, data in entries:
            z.writestr(rel, data)
    return bundle_hash_of(entries), buf.getvalue()


def bundle_hash_of_zip(blob: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        return bundle_hash_of([(n, z.read(n)) for n in z.namelist() if not n.endswith("/")])


# -- remote -------------------------------------------------------------------
OUTPUT_EXT = {"table": "parquet", "json": "json", "multi": "zip"}
POOL_HEADER = "X-Exuvia-Pool"  # the isolated worker pool a request is for (isolation.py)


class RemoteExecutor:
    """Client for ``exuvia executor``. Protocol (all requests control plane → executor):

    HEAD /v1/bundles/{hash}                 is this project version cached?
    PUT  /v1/bundles/{hash}                 upload project zip (verified by hash)
    PUT  /v1/runs/{id}/inputs/{dep}         upload an upstream artifact
    PUT  /v1/runs/{id}/input-files/{fid}    upload an upstream source file
    POST /v1/chunks/missing                 which of a partitioned input's files it lacks
    PUT  /v1/chunks/{hash}                  upload one (verified by hash, cached across runs)
    POST /v1/runs/{id}                      run; response is NDJSON: log lines, then a result
    GET  /v1/runs/{id}/output               download the artifact
    DELETE /v1/runs/{id}                    clean up
    GET /v1/runs/{id}/files/{name}      a file the node attached
    POST /v1/runs/{id}/cancel
    """

    def __init__(self, url: str, token: str | None = None, *, contained: bool = False, pool: str | None = None):
        """``contained``: see bundle_files. ``pool``: the isolated worker pool
        (isolation.py) this must be; a worker of any other, or none, is refused."""
        import httpx

        self.contained, self.pool = contained, pool
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        if pool:
            headers[POOL_HEADER] = pool
        self.url = url.rstrip("/")
        self.http = httpx.Client(
            base_url=self.url, headers=headers, timeout=httpx.Timeout(60.0, read=RUN_TIMEOUT_S + 60)
        )
        self._bundle_cache: tuple[tuple, str, bytes] | None = None
        self._lock = threading.Lock()
        self._chunks_ok: bool | None = None
        self._on_ask: bool | None = None  # whether it asks for source files as they are opened

    def start(self) -> None:
        pass

    def close(self) -> None:
        self.http.close()

    def check(self) -> str | None:
        """Why a run can't go to this pool now, or None when it can."""
        try:
            said = self.http.get("/healthz", timeout=10).json().get("pool")
            if said != self.pool:
                return (f"the executor at its address says it is in {f'the pool {said}' if said else 'no pool'}: "
                        f"start it with EXUVIA_EXECUTOR_POOL={self.pool}")
            status = self.http.post("/v1/chunks/missing", json={"chunks": []}, timeout=10).status_code
        except Exception as e:  # noqa: BLE001 - down, or not an executor
            return f"its worker can't be reached ({type(e).__name__})"
        if status == 401:
            return "its worker does not accept the hub's token for it"
        return None if status == 200 else f"its worker answered HTTP {status}"

    def _bundle(self, root: Path) -> str:
        with self._lock:
            now = time.time_ns()
            sig = tuple(filestamp.stamp(str(p)) for p in bundle_files(root, self.contained))
            if self._bundle_cache and self._bundle_cache[0] == sig:
                digest = self._bundle_cache[1]
                blob = self._bundle_cache[2]
            else:
                digest, blob = make_bundle(root, self.contained)
                self._bundle_cache = (sig, digest, blob) if filestamp.settled(sig, now) else None
        if self.http.head(f"/v1/bundles/{digest}").status_code != 200:
            self.http.put(f"/v1/bundles/{digest}", content=blob).raise_for_status()
        return digest

    def _chunks(self, paths: list[str]) -> list[str] | None:
        """Send the files of a partitioned input that the executor doesn't
        already hold, and return their ids. None when the executor is an
        older one, which takes the input as a single file."""
        if self._chunks_ok is None:
            try:
                self._chunks_ok = bool(self.http.get("/healthz").json().get("chunks"))
            except Exception:  # noqa: BLE001 - an older executor answers /healthz anyhow (or not at all): no chunks then
                self._chunks_ok = False
        ids = [Path(p).stem for p in paths]
        if not self._chunks_ok or not all(CHUNK_ID.match(i) for i in ids):
            return None
        resp = self.http.post("/v1/chunks/missing", json={"chunks": ids})
        resp.raise_for_status()
        missing = set(resp.json()["missing"])
        for p, i in zip(paths, ids, strict=True):
            if i in missing:
                with open(p, "rb") as f:
                    size = os.fstat(f.fileno()).st_size
                    self.http.put(f"/v1/chunks/{i}", content=f, headers={"Content-Length": str(size)}).raise_for_status()
        return ids

    def _sends_on_ask(self) -> bool:
        """Whether the executor asks for a source file when the node opens it."""
        if self._on_ask is None:
            try:
                self._on_ask = bool(self.http.get("/healthz").json().get("files_on_ask"))
            except Exception:  # noqa: BLE001 - an executor that doesn't say so is sent every file first
                return False
        return self._on_ask

    def _send_file(self, req: ExecRequest, fid: str) -> None:
        path = req.input_files[fid].get("path")
        if not path or not os.path.isfile(path):
            path = req.fetch_file(fid) if req.fetch_file else None
        if not path or not os.path.isfile(path):
            raise FileNotFoundError(f"source file {fid} is no longer available")
        try:
            f = open(path, "rb")
        except FileNotFoundError:
            path = req.fetch_file(fid) if req.fetch_file else None
            if not path:
                raise FileNotFoundError(f"source file {fid} is no longer available") from None
            try:
                f = open(path, "rb")
            except FileNotFoundError:
                raise FileNotFoundError(f"source file {fid} is no longer available") from None
        with f:
            size = os.fstat(f.fileno()).st_size
            self.http.put(
                f"/v1/runs/{req.run_id}/input-files/{fid}", content=f, headers={"Content-Length": str(size)}
            ).raise_for_status()

    def _answer_file(self, req: ExecRequest, fid: str) -> None:
        """Send a file the node is waiting for, or say why it can't be had."""
        try:
            self._send_file(req, fid)
        except Exception as e:  # noqa: BLE001 - the node gets the reason, and may go on without the file
            self.http.post(f"/v1/runs/{req.run_id}/input-files/{fid}/failed", json={"error": str(e)[:300]}).raise_for_status()

    def execute(self, req: ExecRequest, on_log: LogFn) -> ExecResult:
        if self.pool and (why := self.check()):
            return ExecResult(
                ok=False,
                error=f"The isolated worker pool {self.pool} can't take this run: {why}. Nothing was run elsewhere.",
            )
        try:
            digest = self._bundle(req.root)
            chunked: dict[str, list[str]] = {}
            for dep, inp in req.inputs.items():
                if inp.get("paths") is not None:
                    ids = self._chunks(inp["paths"])
                    if ids is not None:
                        chunked[dep] = ids
                        continue
                    with _combined_file(inp["paths"]) as combined_path, open(combined_path, "rb") as f:  # an executor without a chunk cache
                        size = os.fstat(f.fileno()).st_size
                        self.http.put(
                            f"/v1/runs/{req.run_id}/inputs/{dep}", content=f, headers={"Content-Length": str(size)}
                        ).raise_for_status()
                elif inp.get("path"):
                    src_path = Path(inp["path"])
                    from .runner import is_manifest, pack_manifest_zip

                    if inp.get("kind") == "multi" and is_manifest(src_path):
                        fd, ztmp = tempfile.mkstemp(prefix="exuvia-remote-in-", suffix=".zip")
                        os.close(fd)
                        try:
                            pack_manifest_zip(src_path, Path(ztmp))
                            with open(ztmp, "rb") as f:
                                size = os.fstat(f.fileno()).st_size
                                self.http.put(
                                    f"/v1/runs/{req.run_id}/inputs/{dep}", content=f, headers={"Content-Length": str(size)}
                                ).raise_for_status()
                        finally:
                            if os.path.exists(ztmp):
                                os.unlink(ztmp)
                    else:
                        with open(src_path, "rb") as f:
                            size = os.fstat(f.fileno()).st_size
                            self.http.put(
                                f"/v1/runs/{req.run_id}/inputs/{dep}", content=f, headers={"Content-Length": str(size)}
                            ).raise_for_status()
            # A file goes there when the node opens it; an older executor takes them all first.
            on_ask = bool(req.input_files) and self._sends_on_ask()
            if not on_ask:
                for fid in req.input_files:
                    self._send_file(req, fid)
            spec = {
                "bundle": digest,
                "node": req.node,
                "kind": req.kind,
                "path": req.path,
                "inputs": {
                    d: {
                        **(
                            {"kind": i["kind"], "chunks": chunked[d]}
                            if d in chunked
                            else {"kind": i["kind"], "has_file": bool(i.get("path")) or i.get("paths") is not None}
                        ),
                        **({"view": i["view"]} if "view" in i else {}),
                        **({"transitive": True} if i.get("transitive") else {}),
                    }
                    for d, i in req.inputs.items()
                },
                "input_files": {
                    fid: {**{k: v for k, v in meta.items() if k != "path"}, **({"on_ask": True} if on_ask else {})}
                    for fid, meta in req.input_files.items()
                },
                "code": req.code,
                "params": req.params,
                "env": req.env,
                "partition_by": req.partition_by,
                "merge": req.merge,
                "partitions": req.partitions,
                "state": req.state,
                "run_identity": req.run_identity,
                "timeout": req.timeout,
                "memory_mb": req.memory_mb,
                "cpu_seconds": req.cpu_seconds,
            }
            result: dict[str, Any] | None = None
            if req.is_cancelled():
                return ExecResult(ok=False, error="cancelled")
            import httpx

            wait = httpx.Timeout(60.0, read=req.time_limit + 60)
            with self.http.stream("POST", f"/v1/runs/{req.run_id}", json=spec, timeout=wait) as resp:
                if resp.status_code != 200:
                    resp.read()
                    return ExecResult(ok=False, error=f"executor HTTP {resp.status_code}: {resp.text[:300]}")
                for line in resp.iter_lines():
                    if not line:
                        continue
                    ev = json.loads(line)
                    if ev["type"] == "log":
                        on_log(ev["text"])
                    elif ev["type"] == "progress" and req.on_progress is not None:
                        if isinstance(ev.get("progress"), dict):
                            req.on_progress(ev["progress"])
                    elif ev["type"] == "file" and ev.get("id") in req.input_files:  # only what the run was given
                        self._answer_file(req, ev["id"])
                    elif ev["type"] == "result":
                        result = ev["result"]
            if result is None:
                return ExecResult(ok=False, error="executor closed the stream without a result")
            res = ExecResult.from_runner(result)
            # Node code can answer in its worker's place, so nothing in the
            # answer may name a file here: only a hash and a kind we know.
            res.artifact_path = None
            if res.ok and res.kind not in (None, "none"):
                if res.kind not in OUTPUT_EXT or not _HEX16.fullmatch(str(res.artifact_id)):
                    return ExecResult(ok=False, error="the executor's answer does not describe an output")
                res.artifact_path = self._download(req, res)
            if res.ok:
                for sf in res.source_files or []:
                    self._download_attached(req, sf)
            res.saved = saved_rows.checked(result.get("saved")) if req.partition_by else []
            try:
                for name in res.saved:
                    self._download_saved(req, name)
            except Exception as e:  # a run that failed keeps its own error
                if res.ok:
                    raise
                res.saved = []
                on_log(f"exuvia: the rows the node had saved could not be fetched from the executor: {type(e).__name__}: {e}\n")
            return res
        except Exception as e:  # noqa: BLE001 - network / protocol errors become run failures
            return ExecResult(ok=False, error=f"executor error: {type(e).__name__}: {e}")
        finally:
            try:
                self.http.delete(f"/v1/runs/{req.run_id}")
            except Exception:  # noqa: BLE001 - best effort: cleaning up must not change the run's result
                pass

    def _download(self, req: ExecRequest, res: ExecResult) -> str:
        req.out_dir.mkdir(parents=True, exist_ok=True)
        if res.kind == "multi":
            existing_manifest = req.out_dir / f"{res.artifact_id}.manifest.json"
            if existing_manifest.is_file():
                from .runner import manifest_part_path, read_manifest

                if all(manifest_part_path(existing_manifest, e).is_file() for e in read_manifest(existing_manifest)["parts"]):
                    return str(existing_manifest)
        ext = OUTPUT_EXT[res.kind or ""]
        final = req.out_dir / f"{res.artifact_id}.{ext}"
        if res.kind != "multi" and final.exists():
            return str(final)
        fd, tmp = tempfile.mkstemp(dir=req.out_dir, suffix=".part")
        os.close(fd)
        h = hashlib.sha256()
        is_bundle = False
        try:
            with self.http.stream("GET", f"/v1/runs/{req.run_id}/output") as resp, open(tmp, "wb") as f:
                resp.raise_for_status()
                is_bundle = resp.headers.get("x-exuvia-format") == "manifest-bundle"
                for chunk in resp.iter_bytes():
                    if not is_bundle:
                        h.update(chunk)
                    f.write(chunk)
            if is_bundle:
                return self._unpack_manifest_bundle(Path(tmp), req.out_dir, res.artifact_id or "")
            if h.hexdigest()[:16] != res.artifact_id:
                raise RuntimeError("artifact hash mismatch after download")
            os.replace(tmp, final)
            return str(final)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def _download_saved(self, req: ExecRequest, name: str) -> None:
        """Fetch rows the node saved (exuvia.save) to where a run here leaves them."""
        folder = req.out_dir / saved_rows.FOLDER
        folder.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=folder, suffix=".part")
        try:
            with os.fdopen(fd, "wb") as f, self.http.stream("GET", f"/v1/runs/{req.run_id}/saved/{name}") as resp:
                resp.raise_for_status()
                for chunk in resp.iter_bytes():
                    f.write(chunk)
            os.replace(tmp, folder / name)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def _download_attached(self, req: ExecRequest, sf: dict[str, Any]) -> None:
        """Fetch a file the node attached (exuvia.attach_file) to where a run
        here leaves it, for Workspace._commit_source_files. One that can't be
        had fails the run: its output may name it."""
        from .source_files import MAX_SOURCE_FILE_BYTES, sent_file

        name, digest = sent_file(sf)
        folder = req.out_dir / "files"
        folder.mkdir(parents=True, exist_ok=True)
        if (folder / name).is_file():  # named by its content
            return
        fd, tmp = tempfile.mkstemp(dir=folder, suffix=".part")
        h, size = hashlib.sha256(), 0
        try:
            with os.fdopen(fd, "wb") as f, self.http.stream("GET", f"/v1/runs/{req.run_id}/files/{name}") as resp:
                if resp.status_code == 404:
                    raise RuntimeError(
                        f"the executor did not send the attached file {sf.get('filename')}: an executor older than "
                        "this server can't, so update it"
                    )
                resp.raise_for_status()
                for chunk in resp.iter_bytes():
                    size += len(chunk)
                    if size > MAX_SOURCE_FILE_BYTES:
                        raise RuntimeError("an attached file is too large")
                    h.update(chunk)
                    f.write(chunk)
            if h.hexdigest() != digest:
                raise RuntimeError("attached file hash mismatch after download")
            os.replace(tmp, folder / name)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    @staticmethod
    def _unpack_manifest_bundle(bundle_path: Path, out_dir: Path, artifact_id: str) -> str:
        return unpack_manifest_bundle(bundle_path, out_dir, artifact_id)

    def cancel(self, run_id: str) -> bool:
        try:
            return self.http.post(f"/v1/runs/{run_id}/cancel").json().get("ok", False)
        except Exception:  # noqa: BLE001 - best effort: an executor that can't be reached has nothing to stop
            return False


_SAFE_PART_FILE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_HEX16 = re.compile(r"^[0-9a-f]{16}$")


def pack_manifest_bundle(manifest_path: Path, dest: Path) -> Path:
    """Atomically bundle a manifest-backed multi-output (the manifest plus its
    referenced part files) into a ``ZIP_STORED`` archive at ``dest``."""
    from .runner import manifest_part_path, read_manifest

    mpath = manifest_path.resolve()
    manifest = read_manifest(mpath)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix=".bundle-", suffix=".zip")
    os.close(fd)
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:
            z.write(mpath, mpath.name)
            seen_files: set[str] = set()
            for entry in manifest["parts"]:
                fname = str(entry["file"])
                if fname in seen_files:
                    continue
                seen_files.add(fname)
                z.write(manifest_part_path(mpath, entry), f"parts/{fname}")
        os.replace(tmp, dest)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return dest


def unpack_manifest_bundle(bundle_path: Path, out_dir: Path, artifact_id: str) -> str:
    """Verify and atomically unpack a manifest-bundle zip into ``out_dir``,
    returning the path to ``<artifact_id>.manifest.json``."""
    if not _HEX16.fullmatch(artifact_id):
        raise RuntimeError(f"invalid manifest artifact_id: {artifact_id!r}")
    mname = f"{artifact_id}.manifest.json"
    parts_dir = (out_dir / "parts").resolve()
    parts_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(bundle_path) as z:
        raw_manifest = z.read(mname)
        if hashlib.sha256(raw_manifest).hexdigest()[:16] != artifact_id:
            raise RuntimeError("manifest hash mismatch after download")
        manifest = json.loads(raw_manifest)
        if not isinstance(manifest, dict) or not isinstance(manifest.get("parts"), list):
            raise RuntimeError("malformed manifest in bundle")
        for entry in manifest["parts"]:
            if not isinstance(entry, dict):
                raise RuntimeError("malformed manifest part entry")
            fname = entry.get("file")
            if not isinstance(fname, str) or not _SAFE_PART_FILE.fullmatch(fname) or ".." in fname:
                raise RuntimeError(f"unsafe part filename in manifest: {fname!r}")
            sha = str(entry.get("sha256") or fname.split(".", 1)[0])
            if not _HEX16.fullmatch(sha) or fname.split(".", 1)[0] != sha:
                raise RuntimeError(f"invalid part hash for {fname!r}")
            dest = (parts_dir / fname).resolve()
            if not dest.is_relative_to(parts_dir):
                raise RuntimeError(f"unsafe part path in manifest: {fname!r}")
            if dest.is_file():
                continue
            fd, ptmp = tempfile.mkstemp(dir=parts_dir, suffix=".part")
            os.close(fd)
            ph = hashlib.sha256()
            try:
                with z.open(f"parts/{fname}") as src, open(ptmp, "wb") as dst:
                    while chunk := src.read(1024 * 1024):
                        ph.update(chunk)
                        dst.write(chunk)
                if ph.hexdigest()[:16] != sha:
                    raise RuntimeError(f"part hash mismatch for {fname}")
                os.replace(ptmp, dest)
            finally:
                if os.path.exists(ptmp):
                    os.unlink(ptmp)
    mfinal = out_dir / mname
    if not mfinal.is_file():
        fd, mtmp = tempfile.mkstemp(dir=out_dir, suffix=".manifest.tmp")
        os.close(fd)
        try:
            Path(mtmp).write_bytes(raw_manifest)
            os.replace(mtmp, mfinal)
        finally:
            if os.path.exists(mtmp):
                os.unlink(mtmp)
    return str(mfinal)


CHUNK_ID = re.compile(r"^[0-9a-f]{16}$")


@contextlib.contextmanager
def _combined_file(paths: list[str]):
    """A partitioned output's chunk files combined into a temporary Parquet file."""
    import duckdb

    with tempfile.TemporaryDirectory(prefix="exuvia-") as tmp:
        out = Path(tmp) / "combined.parquet"
        con = duckdb.connect()
        try:
            if paths:
                files = ", ".join("'" + p.replace("'", "''") + "'" for p in paths)
                con.execute(
                    f"copy (select * from read_parquet([{files}], union_by_name = true)) to '{out.as_posix()}' ({DUCKDB_PARQUET})"
                ).fetchall()
            else:
                import pandas as pd

                pd.DataFrame().to_parquet(out)
        finally:
            con.close()
        yield out


class NoExecutor:
    """Runs nothing: a hub that keeps node code off its own machine
    (isolation.py) and has no executor for the projects without a pool."""

    def start(self) -> None:
        pass

    def close(self) -> None:
        pass

    def execute(self, req: ExecRequest, on_log: LogFn) -> ExecResult:
        from .isolation import NO_LOCAL

        return ExecResult(ok=False, error=NO_LOCAL)

    def cancel(self, run_id: str) -> bool:
        return False


def make_executor(root: Path, workers: int, pool: WarmPool | None = None) -> Executor:
    url = os.environ.get("EXUVIA_EXECUTOR_URL")
    if url:
        return RemoteExecutor(url, os.environ.get("EXUVIA_EXECUTOR_TOKEN"))
    return LocalExecutor(root, workers, pool=pool)
