"""Test-only in-process execution for LocalExecutor.

Production ``exuvia/pool.py`` always runs each node in a fresh subprocess.
In the test suite, most tests only run tiny nodes to exercise higher-level
logic (DAG caching, partitions, merges, keys, params, timeline, email, push,
S3, views, hub API), and spawning ~1,000+ Python interpreters dominates wall
time. Running those nodes in-process via ``exuvia.runner.execute`` (while
saving/restoring cwd, env, stdio, ``sys.path``, project modules, and runtime
globals under a lock) cuts node execution from ~500 ms to ~10 ms.

Tests that exercise real process isolation, timeouts, cancellation, kills,
signals, stack dumps, packages, remote executors, or custom WarmPool mocks
automatically run through the real subprocess ``LocalExecutor._execute`` path.
Set ``EXUVIA_TEST_REAL_RUNNER=1`` to force real subprocesses everywhere.
"""

from __future__ import annotations

import io
import os
import re
import sys
import tempfile
import threading
import traceback
from pathlib import Path
from typing import Any

import exuvia
from exuvia import executor as executor_mod
from exuvia import pool as pool_mod
from exuvia import runner as runner_mod
from exuvia.executor import ExecRequest, ExecResult, LocalExecutor, LogFn
from exuvia.run_progress import ProgressWatcher

# Test files that specifically exercise subprocess isolation, timeouts, kills,
# stack dumps, package installs, WarmPool mechanics, or external runners.
REAL_SUBPROCESS_FILES: frozenset[str] = frozenset(
    {
        "test_hub_loading.py",
        "test_isolation.py",
        "test_lazy_streaming.py",
        "test_limits.py",
        "test_logs.py",
        "test_packages.py",
        "test_remote_executor.py",
        "test_retries.py",
        "test_run_control.py",
        "test_runner_stacks.py",
        "test_runners.py",
    }
)

# Source patterns in Python node files that require a real OS subprocess
# (process signals/exit, child processes, env/LLM access, sleeps/concurrency
# gates, or interpreter-global mutations like sys.modules / sys.stdout).
_UNSAFE_NODE_RE = re.compile(
    r"\b("
    r"subprocess|multiprocessing|signal|faulthandler|ctypes|atexit|tracemalloc|resource"
    r"|os\._exit|os\.kill|os\.fork|os\.exec\w*|os\.write|os\.dup\w*|os\.chdir|os\.putenv|os\.unsetenv"
    r"|os\.environ|os\.getenv|exuvia\.(?:ask|model)"
    r"|sys\.exit|sys\.modules|sys\.stdout|sys\.stderr|sys\.stdin|sys\.setrecursionlimit|sys\.path"
    r"|time\.sleep|asyncio\.sleep|threading\."
    r")\b"
)

_INPROC_LOCK = threading.RLock()
_current_test_file: str = ""
_current_force_subprocess: bool = False
_real_execute = LocalExecutor._execute


def set_current_test(filename: str, *, force_subprocess: bool = False) -> None:
    global _current_test_file, _current_force_subprocess
    _current_test_file = filename
    _current_force_subprocess = force_subprocess


class _LogWriter(io.TextIOBase):
    """Forwards output one line at a time to ``on_log`` (matching ``executor._Output``
    so secret redaction sees the exact same line boundaries)."""

    encoding = "utf-8"

    def __init__(self, on_log: LogFn):
        self._on_log = on_log
        self._rest = ""

    def write(self, s: str) -> int:
        if not s:
            return 0
        text = self._rest + s
        lines = text.splitlines(keepends=True)
        if lines and not lines[-1].endswith(("\n", "\r")):
            self._rest = lines.pop()
        else:
            self._rest = ""
        for line in lines:
            self._on_log(line)
        return len(s)

    def flush(self) -> None:
        pass

    def finish(self) -> None:
        if self._rest:
            self._on_log(self._rest)
            self._rest = ""

    def isatty(self) -> bool:
        return False


def _format_traceback(e: BaseException) -> str:
    tb = e.__traceback__
    skip = {__file__, runner_mod.__file__}
    while tb is not None and tb.tb_next is not None and tb.tb_frame.f_code.co_filename in skip:
        tb = tb.tb_next
    if tb is None or tb.tb_frame.f_code.co_filename in skip:
        tb = e.__traceback__
    return "".join(traceback.format_exception(type(e), e, tb))


def _is_under(path_str: Any, root: Path, root_prefix: str) -> bool:
    if not path_str:
        return False
    s = str(path_str)
    if s.startswith(root_prefix):
        return True
    if os.path.isabs(s) and "/tmp" not in s and "\\temp\\" not in s.lower():
        return False
    try:
        return Path(s).resolve().is_relative_to(root)
    except (OSError, ValueError, TypeError):
        return False


def _should_use_subprocess(ex: LocalExecutor, req: ExecRequest) -> bool:
    if os.environ.get("EXUVIA_TEST_REAL_RUNNER") == "1":
        return True
    if _current_force_subprocess or _current_test_file in REAL_SUBPROCESS_FILES:
        return True
    if req.timeout is not None or req.memory_mb or req.cpu_seconds or req.env:
        return True
    if any(not m.get("path") for m in req.input_files.values()):  # fetched as the node opens it (FileFetcher)
        return True
    if ex.packages_dir is not None or (req.root / "pyproject.toml").exists():
        return True
    if (
        type(ex.pool)._spawn is not pool_mod.WarmPool._spawn
        or type(ex.pool).take is not pool_mod.WarmPool.take
        or "_spawn" in ex.pool.__dict__
        or "take" in ex.pool.__dict__
    ):
        return True
    if req.kind == "python":
        try:
            src = (req.root / req.path).read_text(encoding="utf-8")
        except OSError:
            return True
        if _UNSAFE_NODE_RE.search(src):
            return True
    return False


def _execute_inproc(ex: LocalExecutor, req: ExecRequest, on_log: LogFn) -> ExecResult:
    with _INPROC_LOCK:
        with ex._lock:
            if req.run_id in ex._cancelled or req.is_cancelled():
                return ExecResult(ok=False, error="cancelled")

        with tempfile.TemporaryDirectory(prefix="exuvia-", ignore_cleanup_errors=True) as tmp:
            progress_path = Path(tmp) / "progress.json"
            spec = {
                "root": str(req.root),
                "site": None,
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
                "env": {},
                "partition_by": req.partition_by,
                "merge": req.merge,
                "partitions": req.partitions,
                "state": req.state,
                "run_identity": req.run_identity,
                "code": req.code,
                "duckdb_memory_limit": os.environ.get("EXUVIA_DUCKDB_MEMORY_LIMIT", "").strip() or None,
                "out_dir": str(req.out_dir),
                "result_path": str(Path(tmp) / "result.json"),
                "progress_path": str(progress_path),
            }

            watcher = ProgressWatcher(progress_path, req.on_progress) if req.on_progress is not None else None
            # Only spawn the polling thread if the node uses progress; otherwise check once at exit.
            watch_thread = False
            if watcher is not None and req.kind == "python":
                try:
                    watch_thread = "progress" in (req.root / req.path).read_text(encoding="utf-8")
                except OSError:
                    watch_thread = True
            if watcher is not None and watch_thread:
                watcher.start()

            root_resolved = req.root.resolve()
            root_prefix = str(root_resolved)
            old_cwd = os.getcwd()
            old_stdout, old_stderr = sys.stdout, sys.stderr
            old_path = sys.path.copy()
            old_hooks = sys.path_hooks.copy()
            before_mods = set(sys.modules)
            before_importer_cache = set(sys.path_importer_cache)
            old_runtime = exuvia._runtime
            mail_mod = sys.modules.get("exuvia.mail")
            old_made = dict(mail_mod._made) if mail_mod is not None else None
            if mail_mod is not None:
                mail_mod._made.clear()
            writer = _LogWriter(on_log)
            try:
                sys.stdout = writer
                sys.stderr = writer
                try:
                    result = {"ok": True, **runner_mod.execute(spec)}
                except BaseException as e:  # noqa: BLE001 — mirror runner.main()
                    tb = _format_traceback(e)
                    sys.stdout.flush()
                    sys.stderr.write(tb)
                    result = {"ok": False, "error": f"{type(e).__name__}: {e}", "traceback": tb}
            finally:
                writer.finish()
                sys.stdout, sys.stderr = old_stdout, old_stderr
                exuvia._runtime = old_runtime
                mail_now = sys.modules.get("exuvia.mail")
                if mail_now is not None:
                    mail_now._made.clear()
                    if old_made:
                        mail_now._made.update(old_made)
                try:
                    os.chdir(old_cwd)
                except OSError:
                    pass
                for entry in set(sys.path_importer_cache) - before_importer_cache:
                    if _is_under(entry, root_resolved, root_prefix):
                        sys.path_importer_cache.pop(entry, None)
                # Before sys.path is put back: `lib` has no __init__.py, so its __path__ is worked out from
                # sys.path each time it is read, and would no longer name this project.
                gone = {}
                for name in set(sys.modules) - before_mods:
                    mod = sys.modules.get(name)
                    if name == "exuvia_nodes" or name.startswith("exuvia_nodes."):
                        gone[name] = mod
                    elif mod is not None and (
                        _is_under(getattr(mod, "__file__", None), root_resolved, root_prefix)
                        or any(_is_under(p, root_resolved, root_prefix) for p in getattr(mod, "__path__", None) or ())
                    ):
                        gone[name] = mod
                for name, mod in gone.items():
                    sys.modules.pop(name, None)
                    # A package that was there before keeps its modules as attributes, where `from lib import x` looks first.
                    parent, _, child = name.rpartition(".")
                    if parent in sys.modules and getattr(sys.modules[parent], child, None) is mod:
                        delattr(sys.modules[parent], child)
                sys.path[:] = old_path
                sys.path_hooks[:] = old_hooks
                if watcher is not None:
                    if watch_thread:
                        watcher.stop()
                    else:
                        watcher._check_once()

        if req.run_id in ex._cancelled:
            return ExecResult(ok=False, error="cancelled")
        return ExecResult.from_runner(result)


def _patched_execute(self: LocalExecutor, req: ExecRequest, on_log: LogFn) -> ExecResult:
    if _should_use_subprocess(self, req):
        return _real_execute(self, req, on_log)
    return _execute_inproc(self, req, on_log)


def install() -> None:
    executor_mod.LocalExecutor._execute = _patched_execute  # type: ignore[method-assign]
