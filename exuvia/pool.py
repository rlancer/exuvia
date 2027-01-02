"""A pool of pre-warmed, single-use runner processes.

Importing pandas/pyarrow/duckdb can take seconds (much longer on Windows with
on-access antivirus). Each idle worker has already paid that cost and is
blocked on stdin; ``take()`` hands one out and immediately starts warming a
replacement. Workers are never reused, so node isolation is unchanged. If the
parent dies, the workers' stdin closes and they exit on their own.

Workers start without exuvia's own settings and keys (``node_environ``):
node code, which the agent may have written, has no use for the API or
executor token, the database URL, package index credentials, the agent's
model provider key or the output bucket's credentials (or anything that
points at them, such as AWS_PROFILE or a web identity token file), so it
never sees them.
The one exception is the model endpoint a host gives nodes (NODE_SETTINGS).
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Mapping

from . import winjob
from .artifacts import CREDENTIAL_ENV
from .llm import NODE_LLM_BASE_URL, NODE_LLM_MODEL

# exuvia's own settings, which node code never needs: its tokens, database
# URL, failure webhook and Portkey gateway (EXUVIA_*, PORTKEY_*), and a package
# index's credentials, which only the installer uses. Each `_FILE` form too.
OWN_PREFIXES = ("EXUVIA_", "PORTKEY_")
# exuvia settings that are for nodes: the keyless model endpoint a host gives
# them for llm.complete() and llm.run_tools() (llm.host_endpoint). They hold no
# secret, and only the server's environment sets them (a project cannot,
# envvars.RESERVED_PREFIXES), so they pass through unchanged.
NODE_SETTINGS = frozenset({NODE_LLM_BASE_URL, NODE_LLM_MODEL})
INDEX_CREDENTIAL = re.compile(r"^UV_INDEX_[A-Z0-9_]+_(USERNAME|PASSWORD)(_FILE)?$")
# The keys exuvia itself spends: the agent's model provider (llm.py), and,
# when outputs or the hub's backups go to a bucket (EXUVIA_ARTIFACT_STORE,
# EXUVIA_BACKUP_S3), that bucket's credentials: every variable botocore finds them through, the keys
# themselves, the profile and files, web identity and the container endpoint
# (artifacts.CREDENTIAL_ENV). Node code, which the agent may have written,
# would otherwise read the server's keys. A node that needs one of its own
# gets it as a project, group or hub variable (envvars.py), which a run sets
# on top of this environment. Without a bucket the AWS_* settings are not
# exuvia's but the nodes' own, and they stay.
PROVIDER_KEYS = frozenset({"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENROUTER_API_KEY", "OPEN_ROUTER_KEY", "OPENAI_API_KEY"})
STORE_KEYS = CREDENTIAL_ENV
BUCKET_SETTINGS = ("EXUVIA_ARTIFACT_STORE", "EXUVIA_BACKUP_S3")


def server_keys(env: Mapping[str, str]) -> frozenset[str]:
    """The names in ``env`` that hold exuvia's own keys (see PROVIDER_KEYS),
    each with its ``_FILE`` form."""
    names = PROVIDER_KEYS | (STORE_KEYS if any(env.get(s, "").strip() for s in BUCKET_SETTINGS) else frozenset())
    return names | {f"{n}_FILE" for n in names}


def node_environ(base: Mapping[str, str] | None = None, *, index: bool = True) -> dict[str, str]:
    """``base`` (default: this process's environment) without exuvia's own
    settings and keys: what a node's process starts from. ``index=False``
    keeps package index credentials, for the installer (packages.py)."""
    env = os.environ if base is None else base
    keys = server_keys(env)
    return {
        k: v for k, v in env.items()
        if (k in NODE_SETTINGS or not k.startswith(OWN_PREFIXES)) and k not in keys and not (index and INDEX_CREDENTIAL.match(k))
    }


def kill(proc: "subprocess.Popen[bytes]") -> None:
    """Kill a runner and every process it started. A node that shells out
    (``subprocess.run``, a database client, ``curl``) leaves a child holding
    the runner's output pipe: killing the runner alone leaves the run
    waiting on that pipe for as long as the child lives, which is exactly
    when a timeout or a cancel is needed. Each runner leads a process group
    of its own, or on Windows has a job object (``_spawn``), so all of it
    goes at once, also when the runner itself has already ended."""
    if winjob.kill(proc):
        return
    if sys.platform != "win32":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
            return
        except (ProcessLookupError, PermissionError):
            pass  # no such group any more, or not one of ours: the runner itself, below
    proc.kill()


def _stacks_args() -> list[str]:
    """For exuvia's own test suite (tests/conftest.py), off otherwise: the
    file in the folder EXUVIA_TEST_RUNNER_STACKS where a runner notes what it
    is doing, and its threads' stacks every EXUVIA_TEST_RUNNER_STACKS_AFTER
    seconds that it goes on doing it (``runner._Stacks``). As arguments: the
    environment is the node's, and its output is the run's log. The first
    line is written here, so a runner that never got as far as its own code
    is seen too."""
    folder = os.environ.get("EXUVIA_TEST_RUNNER_STACKS")
    if not folder:
        return []
    path = Path(folder) / f"{uuid.uuid4().hex}.txt"
    path.write_text(f"{time.strftime('%H:%M:%S')} started for {os.environ.get('PYTEST_CURRENT_TEST', '?')}\n", encoding="utf-8")
    return [str(path), os.environ.get("EXUVIA_TEST_RUNNER_STACKS_AFTER", "10")]


class WarmPool:
    """``size`` idle runners, started in ``cwd``. A runner holds nothing of a
    project until it is handed a spec (runner.execute moves into the
    project's folder and takes its packages and variables from the spec), so
    one pool can serve many projects: a hub's projects share one
    (Hub.pool). Its ``cwd`` is then a folder of its own, not the hub's: the
    warm imports search the folder a runner starts in, where a project
    folder named like a library would shadow it."""

    def __init__(self, cwd: Path, size: int):
        self.cwd = cwd
        self.size = max(0, size)
        self._idle: list[subprocess.Popen[bytes]] = []
        self._lock = threading.Lock()
        self._closed = False
        # One thread refills at a time: with one per take(), a burst of
        # takes from many projects each saw the pool short and each started
        # a runner, leaving far more than ``size`` idle afterwards.
        self._refilling: threading.Thread | None = None

    def _spawn_mode(self, mode: str) -> subprocess.Popen[bytes]:
        env = {**node_environ(), "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        self.cwd.mkdir(parents=True, exist_ok=True)
        # Its own session (or, on Windows, its own job), so `kill` can end it
        # with whatever it started. Ctrl-C in the terminal then reaches
        # exuvia alone, which kills its runners as it closes
        # (LocalExecutor.close).
        popen = winjob.popen if sys.platform == "win32" else subprocess.Popen
        return popen(
            [sys.executable, "-m", "exuvia.runner", mode, *_stacks_args()],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            cwd=self.cwd,
            env=env,
            creationflags=flags,
            start_new_session=sys.platform != "win32",
        )

    def _spawn(self) -> subprocess.Popen[bytes]:
        return self._spawn_mode("--warm")

    def _refill(self) -> None:
        try:
            while True:
                with self._lock:
                    self._idle = [p for p in self._idle if p.poll() is None]
                    if self._closed or len(self._idle) >= self.size:
                        self._refilling = None
                        return
                proc = self._spawn()
                with self._lock:
                    self._idle.append(proc)
        except BaseException:
            with self._lock:
                self._refilling = None
            raise

    def _start_refill(self) -> None:
        with self._lock:
            if self._refilling or self._closed or not self.size:
                return
            self._refilling = threading.Thread(target=self._refill, daemon=True)
            self._refilling.start()

    def start(self) -> None:
        self._start_refill()

    def idle(self) -> int:
        """Runners waiting, warm or still warming."""
        with self._lock:
            return sum(1 for p in self._idle if p.poll() is None)

    def take(self) -> subprocess.Popen[bytes]:
        """A worker waiting for a spec path on stdin (warm if one is ready)."""
        with self._lock:
            while self._idle:
                proc = self._idle.pop(0)
                if proc.poll() is None:
                    break
            else:
                proc = None
        self._start_refill()
        if proc is not None:
            return proc
        # On-demand spawn (pool empty or size 0): skip eager WARM_IMPORTS so
        # SQL and plain-Python nodes don't wait ~1s to import pandas. Respect
        # test monkeypatches of `_spawn`.
        if type(self)._spawn is WarmPool._spawn and "_spawn" not in self.__dict__:
            return self._spawn_mode("--stdin")
        return self._spawn()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            refill = self._refilling
        # Let a refill finish adding the runner it may already be starting.
        if refill is not None:
            refill.join()
        with self._lock:
            idle, self._idle = self._idle, []
        for p in idle:
            kill(p)
        # On Windows wait() can return when the venv launcher exits but
        # Python still holds the project directory. Close stdin and wait
        # for the runner's end of the output pipe to close too.
        for p in idle:
            p.communicate()
