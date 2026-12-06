"""The live workspace: graph + run store + executor + scheduler + file watcher.

Execution model
---------------
* Every node's output is a content-addressed artifact. A node is **fresh** when
  its code is unchanged since its last successful run *and* every upstream's
  current artifact is the one that run consumed. Otherwise it is **stale**.
* ``run(targets)`` runs each target plus any stale ancestors, in dependency
  order, in parallel where the graph allows. Each node runs in its own
  subprocess (see ``runner.py``).
* When a run produces a *different* artifact, downstream nodes with
  ``cascade=True`` are refreshed automatically. Unchanged output stops the
  cascade, so a scheduled source that returns the same data costs nothing
  downstream.
* Each node may carry its own cron ``schedule``; the scheduler forces that
  node to re-run on its cadence and lets the cascade carry the result. A
  scheduled run is pinned to its cron slot: a ``date`` parameter whose default
  is ``today`` gets the slot's date, so a late or catch-up run still computes
  the day it was due for. A fire that comes while the node is still running
  waits for that run to end (``overlap="queue"``) or is dropped (``"skip"``).
* A node with ``retries`` tries a failed run again, after ``retry_delay``
  seconds, doubling each time. The attempts share one run row and one log.
* A **push** node (``push=True``) is never run here: its output is uploaded
  from another machine (``push()``, behind ``exuvia push``), recorded as a run
  triggered ``push``, and cascades like any other. Runs leave it out, and
  its output stays current until the next push, whatever its code says.

Run parameters
--------------
A project may declare parameters in ``exuvia.json`` (``as_of`` is the classic
one). Every run resolves them to concrete values, and a node's "current
output" is tracked **per value of the parameters it depends on** (its own and
its ancestors'). So replaying ``as_of=2026-03-02`` neither overwrites nor is
overwritten by today's run, replaying it again is a cache hit, and nodes that
depend on no parameter are computed once and shared by every replay.
"""

from __future__ import annotations

import ast
import asyncio
import contextlib
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from contextlib import contextmanager, suppress
from contextvars import Context, ContextVar, copy_context
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Coroutine, Iterator

from croniter import croniter

from . import auth, envvars, mail
from .arrowstream import ArrowStream
from .artifacts import artifact_key, artifact_store, cache_limit, trim_cache
from .events import EventBus
from .presence import Presence
from . import runners as runners_mod
from .executor import CappedLog, ExecRequest, ExecResult, LocalExecutor, make_executor
from .pool import WarmPool
from .notify import failure_webhook, payload, send
from .npm import Npm, bare_imports
from . import sqlcatalog
from .packages import Packages, missing_package
from .keys import KeyViolation, enforce_file
from .partitioned import Manifest, PartitionError, Writer, commit, in_range, prune, sort_values
from .pushing import UnreadablePush, save_pushed
from .project import (
    NODE_SUFFIXES, VIEW_DIR, VIEW_MANIFEST, Graph, Node, Project, View, _hash, _validate_cron, check_stage, clean_name,
    doc_links, doc_name, doc_path, doc_title, same_code,
)
from . import outputs, timeline
from .outputs import jsonable, lock_outputs, output_parts, outputs_connection  # noqa: F401 - lock_outputs, outputs_connection: re-exported
from .runner import PART_EXT, PART_NAME, finite
from .runners import Broker
from .store import CodeChange, clean_origin, open_store

MAX_PARALLEL = int(os.environ.get("EXUVIA_MAX_PARALLEL", "4"))
# "internal": a loop in this process evaluates schedules every few seconds.
# "external": something else POSTs /api/schedule/tick (Durable Object alarm,
# k8s CronJob, system cron) — for hosts that sleep or scale to zero.
SCHEDULER = os.environ.get("EXUVIA_SCHEDULER", "internal")
_ALL_ROWS = 2**62  # the limit of an offset-only read
# How soon an external scheduler should tick again while a fire waits for the
# node's run in progress to end (overlap="queue"; see next_fire_at).
QUEUED_RECHECK_S = 30
# How often the local copies of outputs are trimmed to EXUVIA_ARTIFACT_CACHE_MB.
CACHE_TRIM_EVERY_S = 10 * 60
# The longest GET /project serves one computed snapshot while no event says
# anything changed (shared_snapshot).
SNAPSHOT_SECONDS = 1.0
# What _execute returns for a failed attempt that will be tried again.
RETRY = "retry"
# Run statuses that leave a node's output good to read: "cached" is a run
# that found its output already current, as good as one that just made it.
OK = ("success", "cached")
# Project files besides nodes/ whose versions are kept as code revisions.
VERSIONED_FILES = ("exuvia.json", "AGENTS.md", "pyproject.toml", "package.json")
# The root files a change on disk reloads the project for, as soon as it is
# made (Workspace._watch_files); the others are seen at the next reload.
WATCHED_ROOT_FILES = frozenset({"README.md", "AGENTS.md", "exuvia.json"})
# A code tag's name: what git takes as a tag (`exuvia mirror` makes one of
# each), kept short and plain: v1, v1.2.0, q3-review, before_refactor.
TAG_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,62}[A-Za-z0-9_])?")
TAG_MESSAGE_CHARS = 2000
# A view's console as a browser reports it (Workspace.log_view): the levels
# kept, how many entries of one frame, how long one may be, and how many
# frames' logs are kept for a version (the workbench's check out of sight,
# the Views pane, someone else's page).
VIEW_LOG_LEVELS = ("debug", "log", "info", "warn", "error")
VIEW_LOG_MAX = 300
VIEW_LOG_TEXT_CHARS = 2000
VIEW_LOG_RENDERS = 4
# A script replayed in a view by an open workbench (Workspace.run_view_script):
# how long it waits for a page to take it, how long the page then has, how
# many steps one may hold, and the frame it runs in.
VIEW_TASK_CLAIM_S = 6.0
VIEW_TASK_RUN_S = 70.0
VIEW_STEPS_MAX = 40
VIEW_STEP_ACTIONS = ("click", "hover", "fill", "press", "drag", "wait_for", "wait_ms", "eval", "read")
VIEW_TASK_SIZE = (1024, 720)

# Who is changing the code right now (the agent, an API caller, ...). Code
# revisions record it; a change nobody claimed came from editing the files.
_ORIGIN: ContextVar[str | None] = ContextVar("exuvia_origin", default=None)


@contextmanager
def acting_as(origin: str) -> Iterator[None]:
    """Attribute code changes made inside this block to ``origin``."""
    token = _ORIGIN.set(clean_origin(origin, "api"))
    try:
        yield
    finally:
        _ORIGIN.reset(token)


def _log_entry(e: dict[str, Any]) -> dict[str, Any]:
    """One entry of a view's console as ``Workspace.log_view`` keeps it.
    Raises ValueError when it is not one."""
    level, phase = e.get("level"), e.get("phase")
    if level not in VIEW_LOG_LEVELS:
        raise ValueError(f"unknown level {level!r}: one of {', '.join(VIEW_LOG_LEVELS)}")
    if phase not in (None, "compile", "runtime"):
        raise ValueError(f"unknown phase {phase!r}")
    text = str(e.get("text") or "")
    if len(text) > VIEW_LOG_TEXT_CHARS:
        text = text[:VIEW_LOG_TEXT_CHARS] + "…"
    line, ms = e.get("line"), e.get("ms")
    return {
        "level": level,
        "text": text,
        "file": str(e["file"])[:512] if e.get("file") else None,
        "line": int(line) if isinstance(line, (int, float)) and line > 0 else None,
        "ms": max(0, int(ms)) if isinstance(ms, (int, float)) else None,
        "phase": phase,
    }


def _place(value: Any, what: str) -> list[Any]:
    """A point of an element, `[x, y]`: each a number of pixels from its left
    or top edge, or a share of it (`"25%"`)."""
    ok = isinstance(value, (list, tuple)) and len(value) == 2 and all(
        (isinstance(c, (int, float)) and not isinstance(c, bool)) or (isinstance(c, str) and re.fullmatch(r"\s*-?\d+(\.\d+)?\s*(%|px)?\s*", c))
        for c in value
    )
    if not ok:
        raise ValueError(f'{what} is [x, y] within the element: pixels from its left and top (120), or a share ("25%")')
    return list(value)


def check_view_steps(steps: Any) -> list[dict[str, Any]]:
    """The steps of a script to replay in a view (``Workspace.run_view_script``;
    the browser's side is ui/src/views/script.ts), checked: each names one
    action of ``VIEW_STEP_ACTIONS`` and what goes with it. Raises ValueError
    saying which step is wrong and how to write it."""
    if not isinstance(steps, list) or not steps:
        raise ValueError("`steps` is a list of at least one step")
    if len(steps) > VIEW_STEPS_MAX:
        raise ValueError(f"at most {VIEW_STEPS_MAX} steps")
    out = []
    for i, step in enumerate(steps, 1):
        try:
            if not isinstance(step, dict):
                raise ValueError("a step is an object")
            named = [a for a in VIEW_STEP_ACTIONS if a in step]
            if len(named) != 1:
                raise ValueError(f"a step names one of {', '.join(VIEW_STEP_ACTIONS)}")
            action = named[0]
            also = {"click": ("at",), "hover": ("at",), "fill": ("value",), "press": ("on",), "drag": ("from", "to", "moves"), "wait_for": ("timeout",)}
            unknown = sorted(set(step) - {action, *also.get(action, ())})
            if unknown:
                raise ValueError(f"{action} does not take {', '.join(unknown)}")
            what = step[action]
            if action == "wait_ms":
                if isinstance(what, bool) or not isinstance(what, (int, float)) or not 0 <= what <= 15000:
                    raise ValueError("wait_ms is a number of milliseconds, at most 15000")
            elif not isinstance(what, str) or not what.strip():
                kind = "an expression" if action == "eval" else "a key (Enter, Escape, a)" if action == "press" else "a selector"
                raise ValueError(f"{action} takes {kind}")
            clean = {action: what}
            if "at" in step:
                clean["at"] = _place(step["at"], "at")
            if action == "fill":
                if not isinstance(step.get("value"), str):
                    raise ValueError("fill takes `value`, the text to type")
                clean["value"] = step["value"]
            if "on" in step:
                if not isinstance(step["on"], str) or not step["on"].strip():
                    raise ValueError("`on` is a selector")
                clean["on"] = step["on"]
            if action == "drag":
                if "from" not in step or "to" not in step:
                    raise ValueError("drag takes `from` and `to`, each [x, y] within the element")
                clean["from"], clean["to"] = _place(step["from"], "from"), _place(step["to"], "to")
                if "moves" in step:
                    if isinstance(step["moves"], bool) or not isinstance(step["moves"], int) or not 1 <= step["moves"] <= 60:
                        raise ValueError("`moves` is a whole number from 1 to 60")
                    clean["moves"] = step["moves"]
            if "timeout" in step:
                if isinstance(step["timeout"], bool) or not isinstance(step["timeout"], (int, float)) or not 0 <= step["timeout"] <= 15000:
                    raise ValueError("`timeout` is a number of milliseconds, at most 15000")
                clean["timeout"] = step["timeout"]
            out.append(clean)
        except ValueError as e:
            raise ValueError(f"step {i}: {e}") from None
    return out


def params_key(params: dict[str, Any]) -> str:
    """Stable id for a parameter set; empty when there are no parameters."""
    if not params:
        return ""
    canon = json.dumps(params, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canon.encode()).hexdigest()[:12]


class Workspace:
    def __init__(
        self, root: str | Path, origin: str = "load", packages_store: Path | None = None, npm_store: Path | None = None,
        pool: WarmPool | None = None, author: tuple[str | None, str | None] = (None, None),
    ):
        """``origin`` labels code found changed since the last recorded
        revision when the project loads (a template applied, an import, edits
        made while nothing was watching), and ``author`` (name, user id) who
        made it, when someone did (a fork: Hub.fork). ``packages_store`` is where a
        server shared by many projects (a hub) keeps their package installs
        (see packages.py), and ``npm_store`` the modules its views' npm
        packages are made of (npm.py); without them the project keeps its own.
        ``pool`` is the warm runners a hub shares between its projects
        (Hub.pool); without it the project warms its own as it loads."""
        self.project = Project(root)
        # Held while project files are written and reloaded (see editing()).
        self._edit_lock = threading.RLock()
        self.store = open_store(self.project)
        self.store.fail_interrupted()
        # Encrypts the project's secrets (envvars.py). A malformed
        # EXUVIA_SECRETS_KEY stops the project from loading.
        self.keyring = envvars.Keyring(self.project.state_dir)
        self.env = envvars.Env(self.store, self.keyring)
        # Variables someone asked a person to set (request_secret), by name.
        self._env_requests: dict[str, dict[str, Any]] = {}
        # On a hub: the variables the project's group gives it (groups.py),
        # as ``{"group": {id, name}, "rows": [decrypted rows]}``, or None
        # outside a group. Set by Hub.get; read for every run.
        self.inherited_env: Callable[[], dict[str, Any] | None] | None = None
        self._seal_env_vars()
        self.bus = EventBus()
        # Who has the workbench open, on which node (presence.py).
        self.presence = Presence(self.bus.publish)
        # sql_tables' last answer, with the (bus version, params) it is for.
        self._sql_tables: tuple[tuple[int, str], list[dict[str, Any]]] | None = None
        self._sql_tables_lock = threading.Lock()
        # shared_snapshot's last answer: ((bus version, graph, params key), when, snapshot).
        self._snapshot: tuple[tuple[int, int, str], float, dict[str, Any]] | None = None
        self._snapshot_lock = threading.Lock()
        self.graph: Graph = self.project.load()
        self.record_code(origin, author=author[0], author_user=author[1])
        self._node_locks: dict[tuple[str, str], asyncio.Lock] = {}
        self._slots = asyncio.Semaphore(MAX_PARALLEL)
        self._inflight: dict[tuple[str, str], str] = {}  # (node, params_key) -> run_id
        # Every run of it that has not ended, oldest first: a second one can be
        # queued behind the first, and when either ends the other is still in flight.
        self._unfinished: dict[tuple[str, str], list[str]] = {}
        # Live refreshes started but whose runs may not have registered yet
        # (see refresh_view): (node, params_key).
        self._live_pending: set[tuple[str, str]] = set()
        # What a browser saw when it rendered each view (report_view): by view
        # name, for the version (hash) it rendered. In memory: it is about the
        # code as it is now, and the next page to open the view says it again.
        self._view_reports: dict[str, dict[str, Any]] = {}
        self._last_view_report = 0.0
        # What each view wrote to a browser's console (log_view): by view name,
        # the version it is about and, per frame that rendered it, its entries.
        self._view_logs: dict[str, dict[str, Any]] = {}
        # Scripts waiting for an open workbench to replay them (run_view_script), by id.
        self._view_tasks: dict[str, dict[str, Any]] = {}
        self._tasks: list[asyncio.Task[Any]] = []  # cancelled by stop()
        self._cancelled: set[str] = set()  # runs asked to stop: never retried
        # Runs waiting to retry: run_id -> (loop, event that cuts the wait short).
        self._retry_waits: dict[str, tuple[asyncio.AbstractEventLoop, asyncio.Event]] = {}
        # Every run not finished yet: run_id -> (loop, its task). One waiting
        # for its upstream nodes, the node's lock or a slot is cancelled by
        # cancelling the task; one in _executing by its executor.
        self._run_tasks: dict[str, tuple[asyncio.AbstractEventLoop, asyncio.Task[str]]] = {}
        self._executing: set[str] = set()
        self._stop_watching: threading.Event | None = None
        self._backfill: dict[str, Any] | None = None
        # Its runners (pool.py): a pool of its own, warmed as it loads, or the
        # hub's, shared by every project on it. Each warm runner is a Python
        # process with pandas, pyarrow and duckdb imported (about 55 MB PSS,
        # a second of CPU): a pool per project put 160 of them on a hub of 40.
        self.executor = make_executor(self.project.root, MAX_PARALLEL, pool)
        # Where runs_on nodes go (runners.py): set by the server that serves
        # the project (one broker per hub); None when nothing serves it, and
        # then nothing can hand them to a runner.
        self.runners: Broker | None = None
        self.project_id = ""  # its id on a hub (Hub.get)
        # The packages the project lists in its pyproject.toml (packages.py).
        local = isinstance(self.executor, LocalExecutor)
        self.packages = Packages(self.project.root, publish=self.bus.publish, local=local, store=packages_store)
        if local:
            self.executor.packages = self.packages
        self.packages.on_edit = self.reload  # records pyproject.toml as a revision
        # The npm packages the project's views import, from its package.json (npm.py).
        self.npm = Npm(self.project.root, store=npm_store)
        self.npm.on_edit = self.reload  # records package.json; view hashes change
        # Where this project's API is mounted: "/api" alone, "/p/<id>/api" in a
        # hub (set by Hub.get). Used for the run link in failure webhooks.
        self.api_prefix = "/api"
        # What lets the email renderer open this project's pages (render.py,
        # mail.render_access): a hub sets it to a short-lived share link;
        # None means the API token, or nothing on a server without auth.
        self.render_access: Callable[[], tuple[dict[str, str], Callable[[], None]]] | None = None

    # -- lifecycle ---------------------------------------------------------
    async def start(self) -> None:
        self.bus.bind(asyncio.get_running_loop())
        self.executor.start()  # a pool of its own: a shared one is its owner's to start
        self.packages.prebuild()  # install a changed list now, not at the next run
        # Fresh contexts: a change the watcher sees was made by editing files,
        # and a scheduled run was started by the clock, not by whichever
        # request (and signed-in person) happened to load the project.
        self._stop_watching = threading.Event()
        self.spawn(self._watch_files(self._stop_watching), context=Context())
        if artifact_store() is not None:
            self.spawn(self._sync_artifacts(), context=Context())
            if cache_limit() is not None:  # a bad EXUVIA_ARTIFACT_CACHE_MB stops the start here
                self.spawn(self._trim_cache_loop(), context=Context())
        if SCHEDULER == "internal":
            self.spawn(self._schedule_loop(), context=Context())

    def spawn(self, coro: Coroutine[Any, Any, Any], *, context: Context | None = None) -> asyncio.Task[Any]:
        """Start a background task and keep a reference to it until it ends:
        the event loop only holds tasks weakly, and stop() cancels them."""
        task = asyncio.create_task(coro, context=context)
        self._tasks.append(task)
        task.add_done_callback(self._forget)
        return task

    def _forget(self, task: asyncio.Task[Any]) -> None:
        with suppress(ValueError):
            self._tasks.remove(task)

    async def stop(self) -> None:
        """Stop the background tasks and wait for them to finish. Once this
        returns the file watcher has no project file open, so the caller may
        replace or delete the project's files (on Windows a file another
        thread is reading cannot be deleted; see Hub.apply_template)."""
        if self._stop_watching is not None:
            self._stop_watching.set()  # the watch thread checks it every 50 ms
        tasks = list(self._tasks)
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks = []
        self.executor.close()

    @contextmanager
    def editing(self) -> Iterator[None]:
        """Hold while writing project files and reloading. The file watcher
        reloads under the same lock, so it cannot record a change made through
        the API or the agent as a hand edit ("file") in the moment between the
        write and the caller's own reload; by the time it gets the lock, that
        reload has recorded the change with the caller's origin."""
        with self._edit_lock:
            yield

    def reload(self) -> None:
        with self._edit_lock:
            self.graph = self.project.load()
            origin = _ORIGIN.get()
            # A change nobody claimed was a hand edit, whoever is signed in.
            if origin:
                self.record_code(origin, author=auth.current_id(), author_user=auth.current_uid())
            else:
                self.record_code("file")
        self.bus.publish({"type": "graph"})

    # -- code revisions ------------------------------------------------------
    def _code_files(self) -> dict[str, tuple[str | None, str | None, Path]]:
        """Every versioned file: relative path -> (node, view, path), where
        node / view name what the file belongs to (None for neither)."""
        root = self.project.root
        files: dict[str, tuple[str | None, str | None, Path]] = {}
        for p in sorted(self.project.nodes_dir.iterdir()):
            if p.is_file() and p.suffix in NODE_SUFFIXES:
                node = None if p.name.startswith("_") else p.stem
                files[p.relative_to(root).as_posix()] = (node, None, p)
        for rel in self.project.helper_files():  # shared modules under lib/
            files[rel] = (None, None, root / rel)
        for view, rel in self.project.all_view_files():  # views/<name>/...
            files[rel] = (None, view, root / rel)
        for rel in self.project.doc_files():  # README.md and docs/**/*.md
            files[rel] = (None, None, root / rel)
        for name in VERSIONED_FILES:
            p = root / name
            if p.is_file():
                files[name] = (None, None, p)
        return files

    def record_code(self, origin: str, author: str | None = None, author_user: str | None = None) -> int:
        """Store a revision for every versioned file whose content differs
        from its latest revision, and for every one that disappeared, saved
        by ``author`` (a signed-in person's name; ``author_user`` their user
        id) through ``origin``. Returns how
        many were recorded."""
        latest = self.store.latest_code()
        changes: list[CodeChange] = []
        files = self._code_files()
        for rel, (node, view, path) in files.items():
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue  # mid-write or not text; the next reload sees it
            digest = _hash(text)
            if latest.get(rel) != digest:
                changes.append((rel, node, view, digest, text))
        for rel, digest in latest.items():
            if digest is not None and rel not in files:
                changes.append((rel, _node_of(rel), _view_of(rel), None, None))
        n = self.store.record_code(changes, origin, author=author, author_user=author_user)
        if n:
            self.bus.touch()
        return n

    def code_revisions(
        self, node: str | None = None, limit: int = 200, *, view: str | None = None, path: str | None = None
    ) -> list[dict[str, Any]]:
        """Saved versions newest first (one node's, one view's files, one file's, or every file's)."""
        current = self._current_hashes()
        return [
            {**r, "current": r["hash"] is not None and current.get(r["path"]) == r["hash"]}
            for r in self.store.code_revisions(node=node, view=view, path=path, limit=limit)
        ]

    def code_source(self, digest: str) -> str | None:
        return self.store.code_source(digest)

    def run_source(self, run_id: str) -> dict[str, Any] | None:
        """The code a run executed, when its version was recorded."""
        run = self.store.run(run_id)
        if run is None:
            return None
        digest = run.get("code_hash")
        return {
            "run_id": run_id,
            "node": run["node"],
            "code_hash": digest,
            "source": self.store.code_source(digest) if digest else None,
            "code_current": bool(
                digest and (n := self.graph.nodes.get(run["node"])) is not None and n.code_hash == digest
            ),
        }

    def _current_hashes(self) -> dict[str, str]:
        """Each code file's content hash as it is on disk now, by path."""
        out = {}
        for rel, (_, _, p) in self._code_files().items():
            try:
                out[rel] = _hash(p.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError):
                continue
        return out

    # -- code tags ---------------------------------------------------------
    def create_tag(self, name: str, message: str | None = None, revision: str | None = None) -> dict[str, Any]:
        """Name the whole project's code as it is now, or as of ``revision``
        (the save it belongs to, whole). ValueError for a bad or taken name,
        KeyError when there is no such revision (or no code at all yet)."""
        name = (name or "").strip()
        if not TAG_NAME.fullmatch(name) or ".." in name or name.endswith(".lock"):
            raise ValueError(
                f"not a tag name: {name!r}. Use letters, digits, '.', '_' and '-' (up to 64, starting and ending "
                "with a letter or digit), e.g. v1, v1.2.0 or q3-review"
            )
        message = (message or "").strip()
        if len(message) > TAG_MESSAGE_CHARS:
            raise ValueError(f"the message is {len(message)} characters: keep it under {TAG_MESSAGE_CHARS}")
        with self._edit_lock:
            if not revision:
                # Edits on disk nobody recorded yet are part of "now".
                self.record_code("file")
            end = self.store.save_end(revision or "")
            if end is None:
                raise KeyError(f"no revision {revision}" if revision else "there is no saved code to tag yet")
            tag = self.store.create_tag(name, end, message, author=auth.current_id(), author_user=auth.current_uid())
        self.bus.publish({"type": "tags"})
        return tag

    def code_tags(self) -> list[dict[str, Any]]:
        """Every tag, newest first, each with how many files it holds and how
        many of them differ from the code now (changed, deleted or added since)."""
        current = self._current_hashes()
        out = []
        for t in self.store.code_tags():
            files = self.store.code_at(t["revision"])
            changed = sum(1 for p, r in files.items() if current.get(p) != r["hash"])
            changed += sum(1 for p in current if p not in files)
            out.append({**t, "files": len(files), "changed_since": changed})
        return out

    def code_tag(self, name: str) -> dict[str, Any]:
        """One tag and every file it holds, each beside the file now:
        ``status`` is ``same``, ``changed``, ``deleted`` (gone since) or
        ``added`` (new since; ``hash`` is null). KeyError when there is no such tag."""
        tag = self.store.code_tag(name)
        if tag is None:
            raise KeyError(f"no tag {name}")
        files = self.store.code_at(tag["revision"])
        current = self._current_hashes()
        rows = []
        for path in sorted(set(files) | set(current)):
            r = files.get(path)
            now = current.get(path)
            status = "added" if r is None else "deleted" if now is None else "same" if now == r["hash"] else "changed"
            rows.append({
                "path": path,
                "node": r["node"] if r else _node_of(path),
                "view": r["view"] if r else _view_of(path),
                "hash": r["hash"] if r else None,
                "revision": r["id"] if r else None,
                "saved_at": r["saved_at"] if r else None,
                "current_hash": now,
                "status": status,
            })
        return {**tag, "files": rows}

    def tag_source(self, name: str, path: str) -> str:
        """The text of ``path`` as tag ``name`` holds it. KeyError when there
        is no such tag, or the tag holds no such file."""
        tag = self.store.code_tag(name)
        if tag is None:
            raise KeyError(f"no tag {name}")
        r = self.store.code_at(tag["revision"]).get(path)
        source = self.store.code_source(r["hash"]) if r else None
        if source is None:
            raise KeyError(f"tag {name} holds no file {path}")
        return source

    def delete_tag(self, name: str) -> None:
        """Remove a tag (the code it named stays in the history). KeyError when there is none."""
        if not self.store.delete_tag(name):
            raise KeyError(f"no tag {name}")
        self.bus.publish({"type": "tags"})

    def restore_node(self, name: str, digest: str) -> None:
        """Write a recorded version of node ``name`` back as its current
        code. A restore is itself a new revision; history only grows."""
        rev = self.store.code_revision_of(digest, node=name)
        source = self.store.code_source(digest)
        if rev is None or source is None:
            raise KeyError(f"no saved version {digest} of {name}")
        kind = NODE_SUFFIXES.get(Path(rev["path"]).suffix, "python")
        with acting_as("restore"):
            with self.editing():
                self.project.write_node(name, source, kind)
                self.reload()

    def restore_view_file(self, name: str, rel: str, digest: str) -> dict[str, Any]:
        """Write a recorded version of file ``rel`` of view ``name`` back (a
        deleted file or view comes back). Raises KeyError when no such version
        was recorded, ValueError for a bad name or path."""
        self.project.view_file_path(name, rel)
        path = f"{VIEW_DIR}/{name}/{rel}"
        source = self.store.code_source(digest)
        if source is None or self.store.code_revision_of(digest, path=path) is None:
            raise KeyError(f"no saved version {digest} of {path}")
        with acting_as("restore"):
            with self.editing():
                self.project.write_view_file(name, rel, source)
                self.reload()
        return self.view_info(name)

    _said_polling = False  # _watch_files fell back to polling, and said so (once a process)

    async def _watch_files(self, stop: threading.Event) -> None:
        """Reload when a project file changes. The watcher waits in Rust for
        up to 5 seconds at a time, so it runs on a thread of its own: on
        anyio's (``awatch``), every loaded project's watcher would hold one
        of the 40 tokens that every sync route and streamed answer of the
        server shares, and with 40 projects loaded each of those would wait
        for a watcher's 5 seconds to run out."""
        from watchfiles import Change, watch

        # Helpers count too: an edit in lib/ changes the code hash of every
        # node that imports it.
        # Views too: their files are versioned like node files.
        # Documents too (docs/).
        dirs = (self.project.nodes_dir, self.project.lib_dir, self.project.views_dir, self.project.docs_dir)
        root = self.project.root

        # And the files at the root that people edit by hand: the README,
        # AGENTS.md and exuvia.json. The root is watched on its own and not
        # recursively, since under it .exuvia/ (run history, outputs) changes
        # all the time. pyproject.toml and package.json are left to the
        # reload that follows exuvia's own edits of them: `uv add` rewrites
        # pyproject.toml while it resolves (and puts it back on a failure),
        # without the edit lock, so a watcher would record those steps as
        # hand edits.
        def at_root(change: Change, path: str) -> bool:
            p = Path(path)
            return p.parent == root and p.name in WATCHED_ROOT_FILES

        loop = asyncio.get_running_loop()

        def watching(paths: tuple[Path, ...], name: str, **options: Any) -> asyncio.Future[None]:
            done: asyncio.Future[None] = loop.create_future()

            def ended(error: BaseException | None) -> None:
                if done.done():
                    return
                if error is None:
                    done.set_result(None)
                else:
                    done.set_exception(error)

            def run() -> None:
                error: BaseException | None = None
                polling: dict[str, Any] = {}
                while True:
                    watching = False
                    try:
                        # The reload runs on this thread: it may wait for an API
                        # or agent edit to finish.
                        for _ in watch(*paths, debounce=200, stop_event=stop, raise_interrupt=False, **options, **polling):
                            watching = True
                            self.reload()
                    except BaseException as e:  # noqa: BLE001 - handed to the task that awaits it
                        # Each watcher is an inotify instance, and Linux allows
                        # 128 per user by default: past that, look by polling.
                        text = str(e)
                        if polling or watching or not any(s in text for s in ("os error 24", "os error 28")):
                            error = e
                        else:
                            polling = {"force_polling": True, "poll_delay_ms": 1000}
                            if not Workspace._said_polling:
                                Workspace._said_polling = True
                                print(
                                    f"exuvia: no more file watchers ({text}): projects loaded from now on look for "
                                    "changes to their files every second instead. Raise the limit "
                                    "(sysctl fs.inotify.max_user_instances, fs.inotify.max_user_watches) to watch them.",
                                    file=sys.stderr,
                                )
                            continue
                    break
                with suppress(RuntimeError):  # the loop closed first
                    loop.call_soon_threadsafe(ended, error)

            threading.Thread(target=run, daemon=True, name=f"exuvia-{name}-{root.name}").start()
            return done

        done = asyncio.gather(
            watching(dirs, "watch"),
            watching((root,), "watch-root", recursive=False, watch_filter=at_root),
        )
        try:
            await asyncio.shield(done)
        except asyncio.CancelledError:
            # A thread cannot be cancelled: when the workspace stops
            # mid-reload, wait for the reload to finish instead of leaving it
            # reading files that the caller of stop() is about to delete.
            stop.set()
            await done
            raise

    @property
    def busy(self) -> bool:
        """True while any node is queued/running or a backfill is in progress."""
        return bool(self._inflight) or bool(self._backfill and self._backfill["state"] == "running")

    # -- parameters ----------------------------------------------------------
    def resolve_params(self, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Concrete values for every declared parameter (raises ValueError)."""
        return self.project.resolve_params(params)

    def node_params(self, name: str, params: dict[str, Any]) -> tuple[dict[str, Any], str]:
        """The slice of a resolved parameter set ``name`` depends on, and its key."""
        own = {k: params.get(k) for k in self.graph.effective_params(name)}
        return own, params_key(own)

    def partitioned_params(self, name: str, params: dict[str, Any]) -> dict[str, Any]:
        """What a run of ``name`` records as its parameters: the slice its
        output is kept under, and, for a partitioned node, the values of its
        own parameters too (an as_of run of it is one of many filling one
        output, and freshness asks which values have run)."""
        own, _ = self.node_params(name, params)
        node = self.graph.nodes[name]
        if node.partition_by:
            own = {**own, **{p: params.get(p) for p in node.params}}
        return own

    def param_values(self) -> dict[str, list[Any]]:
        """Every value each parameter has been run with (for history pickers)."""
        seen: dict[str, set[Any]] = {name: set() for name in self.project.params}
        for used in self.store.param_sets():
            for k, v in used.items():
                if k in seen and v is not None:
                    seen[k].add(v)
        return {k: sorted(v, key=str, reverse=True) for k, v in seen.items()}

    def set_param(self, name: str, spec: dict[str, Any] | None) -> None:
        """Declare, change, or (``spec=None``) remove a project parameter."""

        def mutate(cfg: dict[str, Any]) -> None:
            params = cfg.get("params") if isinstance(cfg.get("params"), dict) else {}
            if spec is None:
                params.pop(name, None)
            else:
                params[name] = spec
            if params:
                cfg["params"] = params
            else:
                cfg.pop("params", None)

        with self.editing():
            self.project.update_config(mutate)
            self.reload()

    # -- stages: steps of the graph on the canvas (exuvia.json `stages`) --------
    def set_stage(
        self, name: str, nodes: list[str] | None, title: str | None = None, description: str | None = None
    ) -> dict[str, Any]:
        """Create or change a stage, or (``nodes=None``) remove it. A node
        moves into it from any other stage it was in. Stages only arrange the
        canvas: no node file changes, so no output goes stale."""
        spec: dict[str, Any] = {"nodes": nodes or []}
        if title is not None:
            spec["title"] = title
        if description is not None:
            spec["description"] = description
        clean, problem = check_stage(name, spec)
        if problem:
            raise ValueError(problem)
        unknown = [n for n in clean["nodes"] if n not in self.graph.nodes]
        if nodes is not None and unknown:
            raise ValueError(f"no node named {', '.join(unknown)}")

        def mutate(cfg: dict[str, Any]) -> None:
            stages = cfg.get("stages") if isinstance(cfg.get("stages"), dict) else {}
            if nodes is None:
                stages.pop(name, None)
            else:
                moved = set(clean["nodes"])
                for other, ospec in stages.items():
                    if other == name:
                        continue
                    if isinstance(ospec, list):
                        stages[other] = [n for n in ospec if n not in moved]
                    elif isinstance(ospec, dict) and isinstance(ospec.get("nodes"), list):
                        ospec["nodes"] = [n for n in ospec["nodes"] if n not in moved]
                old = stages.get(name) if isinstance(stages.get(name), dict) else {}
                entry: dict[str, Any] = {}
                for key in ("title", "description"):
                    value = clean[key] if key in spec else old.get(key)
                    if value:
                        entry[key] = value
                entry["nodes"] = clean["nodes"]
                stages[name] = entry
            if stages:
                cfg["stages"] = stages
            else:
                cfg.pop("stages", None)

        with self.editing():
            self.project.update_config(mutate)
            self.reload()
        return {"stages": [g.to_dict() for g in self.graph.stages.values()]}

    # -- environment variables (envvars.py) ----------------------------------------
    def _env_rows(self) -> list[dict[str, Any]]:
        """Every variable with its value decrypted, for runs and nothing else."""
        return self.env.rows()

    def _seal_env_vars(self) -> None:
        for name in self.env.seal_all():
            print(f"exuvia: the secret {name} cannot be decrypted with this server's key", file=sys.stderr)

    def _inherited(self) -> dict[str, Any] | None:
        return self.inherited_env() if self.inherited_env is not None else None

    def _run_rows(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """(what a run sets, what its logs mask). The project's own variable
        wins over its group's of the same name, the group's over the hub's
        (and all of them over the server's environment, which the executor
        starts from). Every secret is masked, one a closer layer overrides
        too."""
        own = self._env_rows()
        inherited = self._inherited()
        above = inherited["rows"] if inherited else []  # the group's, then the hub's
        seen = {r["name"] for r in own}
        run = list(own)
        for r in above:
            if r["name"] not in seen:
                seen.add(r["name"])
                run.append(r)
        return run, own + above

    def env_vars(self) -> list[dict[str, Any]]:
        """The project's variables as a client may see them: no secret's value."""
        return envvars.public(self._env_rows())

    def inherited_vars(self) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        """(the project's group, the variables its group and then the hub
        give the project, as a client may see them). Each has ``source``
        (``group`` or ``hub``) and is marked ``overridden`` when a closer
        layer sets the same name: the project for a group's, the project or
        its group for the hub's."""
        inherited = self._inherited()
        if not inherited:
            return None, []
        group = inherited["group"]
        closer = {r["name"] for r in self.store.env_vars()}
        group_names = {r["name"] for r in inherited["rows"] if r["source"] == "group"}
        out = []
        for r, v in zip(inherited["rows"], envvars.public(inherited["rows"]), strict=True):
            if r["source"] == "group":
                out.append({**v, "source": "group", "group": group, "overridden": v["name"] in closer})
            else:
                out.append({**v, "source": "hub", "overridden": v["name"] in closer or v["name"] in group_names})
        return group, out

    def effective_env(self) -> list[dict[str, Any]]:
        """Every variable a run gets, by name, with where it comes from
        (``source``: project, group or hub), as a client may see them. One
        that replaces a group's says so (``overrides``: the group), one
        that replaces a hub variable too (``overrides_hub``)."""
        group, inherited = self.inherited_vars()
        by_source: dict[str, set[str]] = {"group": set(), "hub": set()}
        for v in inherited:
            by_source[v["source"]].add(v["name"])

        def shadows(v: dict[str, Any], *sources: str) -> dict[str, Any]:
            out: dict[str, Any] = {}
            if "group" in sources and v["name"] in by_source["group"]:
                out["overrides"] = group
            if v["name"] in by_source["hub"]:
                out["overrides_hub"] = True
            return out

        own = [{**v, "source": "project", **shadows(v, "group", "hub")} for v in self.env_vars()]
        above = [
            {**{k: x for k, x in v.items() if k != "overridden"}, **(shadows(v, "hub") if v["source"] == "group" else {})}
            for v in inherited if not v["overridden"]
        ]
        return sorted(own + above, key=lambda v: v["name"])

    def env_state(self) -> dict[str, Any]:
        """``GET /api/env``: the project's own variables, the ones its group
        and the hub give it (``inherited``, each with its ``source``), and
        the requests for ones that are not set yet (a request is answered by
        setting its variable, from the workbench, the API or ``exuvia env
        set``, or by the group's or the hub's)."""
        variables = self.env_vars()
        group, inherited = self.inherited_vars()
        ready = {v["name"] for v in (*variables, *inherited) if v["readable"]}
        for name in [n for n in self._env_requests if n in ready]:
            self._env_requests.pop(name, None)
        return {
            "variables": variables, "requests": list(self._env_requests.values()),
            "group": group, "inherited": inherited,
        }

    def set_env_var(self, name: str, value: str | None, secret: bool) -> list[dict[str, Any]]:
        """Add or change a variable (``envvars.Env.set``)."""
        self.env.set(name, value, secret, auth.current_id())
        self._env_requests.pop(name, None)
        self.bus.publish({"type": "env"})
        return self.env_vars()

    def delete_env_var(self, name: str) -> list[dict[str, Any]]:
        if self.env.delete(name):
            self.bus.publish({"type": "env"})
        return self.env_vars()

    def request_env_var(self, name: str, reason: str, origin: str) -> dict[str, Any]:
        """Someone (the agent, an MCP client) asks a person to set a secret.
        Only the name and why travel: the value is entered by the person, in
        the workbench or with ``exuvia env set``. Waits in memory until the
        variable is set or the request dismissed."""
        envvars.check_name(name)
        reason = " ".join((reason or "").split())[:300]
        have = next((v for v in self.effective_env() if v["name"] == name), None)
        if have is not None and have["readable"]:
            out = {"status": "set", "name": name, "secret": have["secret"]}
            if have["source"] == "group":
                out["group"] = have["group"]["name"]
            elif have["source"] == "hub":
                out["from"] = "hub"
            return out
        if name not in self._env_requests and len(self._env_requests) >= envvars.MAX_VARIABLES:
            raise envvars.EnvError("Too many variables are already waiting to be set.")
        self._env_requests[name] = {"name": name, "reason": reason, "origin": origin, "at": time.time()}
        self.bus.publish({"type": "env"})
        return {"status": "requested", "name": name, "reason": reason}

    def dismiss_env_request(self, name: str) -> None:
        if self._env_requests.pop(name, None) is not None:
            self.bus.publish({"type": "env"})

    def set_settings(self, *, name: str | None = None, timezone: str | None = None) -> None:
        """Rename the project (``name``; empty goes back to its id) or set its
        timezone (empty: the host's). The id, its folder and URL, stays."""
        if name is not None:
            name = clean_name(name)
        if timezone:
            from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

            try:
                ZoneInfo(timezone)
            except (ZoneInfoNotFoundError, ValueError) as e:
                raise ValueError(f"unknown timezone {timezone!r}") from e

        def mutate(cfg: dict[str, Any]) -> None:
            if name:
                cfg["name"] = name
            elif name is not None:
                cfg.pop("name", None)
            if timezone is not None:
                if timezone:
                    cfg["timezone"] = timezone
                else:
                    cfg.pop("timezone", None)

        with self.editing():
            self.project.update_config(mutate)
            self.reload()

    # -- status ------------------------------------------------------------
    def status(
        self, params: dict[str, Any] | None = None, only: str | None = None,
        known: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Per-node status for one parameter set (the defaults when omitted),
        computed in topological order so staleness propagates. ``only``: just
        that node and its ancestors, all its own status depends on; with
        ``known``, the statuses of some of those ancestors, taken as they are
        instead of computed again with their own ancestors (see run)."""
        g = self.graph
        params = self.resolve_params(params)
        out: dict[str, dict[str, Any]] = {}
        current: dict[str, str | None] = {}
        need: set[str] | None = None
        if only is not None:
            need, stack = {only}, list(g.upstream(only))
            while stack:
                cur = stack.pop()
                if cur in need or cur in out:
                    continue
                if known and cur in known:
                    out[cur] = known[cur]
                    current[cur] = known[cur]["artifact_id"]
                    continue
                need.add(cur)
                stack.extend(g.upstream(cur))
        try:
            order = g.topo_order(need)
        except ValueError:
            order = sorted(g.nodes)
        paused = self.store.paused()
        sched_state = self.store.schedule_states()
        for name in order:
            node = g.nodes[name]
            own, key = self.node_params(name, params)
            ls = self.store.last_success(name, key)
            lr = self.store.last_run(name, key)
            la = self.store.last_attempt(name, key)
            current[name] = ls["artifact_id"] if ls else None
            reason = None
            if node.parse_error:
                state, reason = "error", node.parse_error
            elif ls is None:
                state, reason = "new", ("waiting for a push" if node.push else "never run")
            elif not node.push and not same_code(ls, node):
                state, reason = "stale", "code changed"
            elif ls.get("kind") == "pickle":
                # Never read (see runner.load_artifact): re-run before use.
                state, reason = "stale", "output saved with pickle, a retired format"
            else:
                state = "fresh"
                for dep in g.upstream(name):
                    dep_state = out.get(dep, {}).get("state")
                    if current.get(dep) != (ls.get("inputs") or {}).get(dep):
                        state, reason = "stale", f"{dep} has new output"
                        break
                    if dep_state in ("stale", "new", "error"):
                        state, reason = "stale", f"{dep} is {dep_state}"
                        break
            # A partitioned node's own parameters (as_of) don't split its output,
            # but each value is a run of its own: one that has not run for this
            # value has not fetched what it holds (a backfill or a run for a
            # past day would otherwise find it fresh and fill nothing).
            if state == "fresh" and node.partition_by and node.params and not node.push:
                mine = self.partitioned_params(name, params)
                if self.store.ran_with(name, key, mine) is False:
                    state = "stale"
                    reason = "never run for " + ", ".join(f"{p}={mine.get(p)}" for p in node.params)
            # Fresh apart from a later failed run: the last good output is still
            # what the code and the inputs would produce, so it can be read.
            output_current = state == "fresh"
            # A failure stands until the code runs again: a later run that was
            # cached, skipped or is only queued doesn't clear it.
            if la and la["status"] == "failed" and (ls is None or la["queued_at"] > ls["queued_at"]):
                if state != "error":
                    state, reason = "failed", la.get("error")
            if (name, key) in self._inflight:
                run = self.store.run(self._inflight[(name, key)])
                state = run["status"] if run else "running"
            sched = None
            if node.schedule:
                st = sched_state.get(name)
                nxt = None
                if name not in paused and st and st["cron"] == node.schedule:
                    nxt = self._next_fire(node.schedule, st["last_fired"])
                sched = {
                    "cron": node.schedule,
                    "paused": name in paused,
                    "next": nxt,
                    "source": node.schedule_source,
                }
            out[name] = {
                "state": state,
                "reason": reason,
                "last_run": lr,
                "rows": ls.get("rows") if ls else None,
                "schema": ls.get("schema") if ls else None,
                "output_kind": ls.get("kind") if ls else None,
                "artifact_id": ls.get("artifact_id") if ls else None,
                "finished_at": ls.get("finished_at") if ls else None,
                "schedule": sched,
                "run_params": own,
                "params_key": key,
                "output_current": output_current,
                # A run that failed importing something not installed: the
                # package to offer to install (see packages.missing_package).
                "missing_package": missing_package(reason) if state == "failed" else None,
            }
        return out

    def snapshot(self, params: dict[str, Any] | None = None) -> dict[str, Any]:
        resolved = self.resolve_params(params)
        st = self.status(resolved)
        posted = timeline.latest_per_node(self)  # each node's newest post, for its card
        return {
            # The id (its folder; on a hub, its URL) is what stays when the project is renamed.
            "id": self.project.root.name,
            "name": self.project.name,
            "root": str(self.project.root),
            "timezone": self.project.config.get("timezone"),
            "params": [{"name": n, **spec, "value": resolved.get(n)} for n, spec in self.project.params.items()],
            "backfill": self.backfill_status(),
            "nodes": [
                {**n.to_dict(), **st.get(n.name, {}), "posted": posted.get(n.name)} for n in self.graph.nodes.values()
            ],
            "views": [self._view_dict(v, st) for v in self.graph.views.values()],
            "stages": [g.to_dict() for g in self.graph.stages.values()],
        }

    def shared_snapshot(self, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """``snapshot`` for ``GET /project``, which every open workbench
        fetches after each event: one computed answer serves them all until
        the next event (or SNAPSHOT_SECONDS, for what changes without one,
        such as another process's runs). Concurrent asks wait for the one
        computing it. Not to be changed by the caller."""
        resolved = self.resolve_params(params)
        key = (self.bus.version, id(self.graph), params_key(resolved))
        with self._snapshot_lock:
            kept = self._snapshot
            if kept is not None and kept[0] == key and time.monotonic() - kept[1] < SNAPSHOT_SECONDS:
                return kept[2]
            snap = self.snapshot(resolved)
            self._snapshot = (key, time.monotonic(), snap)
            return snap

    # -- views ---------------------------------------------------------------
    def _view_dict(self, view: View, status: dict[str, dict[str, Any]]) -> dict[str, Any]:
        """A view with its state for one parameter set, derived from the nodes
        it reads: ``ready`` when each has a fresh output, ``missing`` when one
        has none yet, ``stale`` when one has an output that is out of date
        (or being refreshed), ``error`` when the view itself is broken.
        ``outputs`` lists, per read node, the output the view would show now
        (``artifact_id`` names its stored file, see /artifacts)."""
        outputs = []
        for n in view.reads:
            st = status.get(n)
            if st is None:
                continue  # an unknown node: already the view's parse_error
            out = {"node": n, "state": st["state"], "artifact_id": st["artifact_id"], "kind": st["output_kind"]}
            if st["output_kind"] == "multi":
                out["parts"] = output_parts(st["schema"])
            outputs.append(out)
        live = self._view_live(view)
        missing = [o["node"] for o in outputs if not o["artifact_id"]]
        stale = [f"{o['node']} ({o['state']})" for o in outputs if o["artifact_id"] and o["state"] != "fresh"]
        if view.parse_error:
            state, reason = "error", view.parse_error
        elif missing:
            state, reason = "missing", f"no output yet: {', '.join(missing)}"
        elif stale:
            state, reason = "stale", f"out of date: {', '.join(stale)}"
        else:
            state, reason = "ready", None
        out = {**view.to_dict(), "state": state, "reason": reason, "outputs": outputs, "live": live}
        sig = self.npm.signature()
        if sig:  # the npm packages a view may import are part of what it runs
            out["hash"] = hashlib.sha256(f"{out['hash']}\0{sig}".encode()).hexdigest()[: len(out["hash"]) or 16]
        rep = self._view_reports.get(view.name)
        seen = ("phase", "error", "file", "line", "at")
        out["browser"] = {k: rep.get(k) for k in seen} if rep and rep["hash"] == out["hash"] else None
        return out

    def report_view(
        self, name: str, digest: str, phase: str, error: str | None = None, file: str | None = None, line: int | None = None
    ) -> None:
        """What a browser saw rendering version ``digest`` of a view (its
        ``hash`` in ``views``): ``rendered``, or a ``compile`` or ``runtime``
        error with its message, file and line. A view's code runs only in a
        browser, so this is how the server (and the agent, through
        ``browser`` in ``views``) learns that it crashed. An error stands
        until the view changes: a later ``rendered`` of the same version
        (another page, or the same page after the error) does not clear it.
        Raises KeyError when there is no such view."""
        if name not in self.graph.views:
            raise KeyError(name)
        if phase not in ("rendered", "compile", "runtime"):
            raise ValueError(f"unknown phase {phase!r}")
        now = time.time()
        self._last_view_report = now
        was = self._view_reports.get(name)
        if phase == "rendered" and was and was["hash"] == digest and was["phase"] != "rendered":
            return
        self._view_reports[name] = {
            "hash": digest, "phase": phase, "error": (error or "")[:2000] or None, "file": file, "line": line, "at": now,
        }
        self.bus.touch()  # a view's ``browser`` in the snapshot changed (shared_snapshot)

    def log_view(self, name: str, digest: str, render: str, entries: list[dict[str, Any]]) -> None:
        """What version ``digest`` of a view wrote to the console of the
        frame ``render`` (an id the page makes up for each frame it loads),
        and the errors it threw there, in order: each entry is ``{level,
        text, file, line, ms, phase}``, ``level`` one of ``VIEW_LOG_LEVELS``,
        ``ms`` since the frame loaded, ``phase`` (``compile`` or ``runtime``)
        on an error that was thrown rather than logged. Like ``report_view``,
        this is how the server learns what only a browser sees. An entry the
        same as the one before it is counted, not kept twice; a frame's log
        holds ``VIEW_LOG_MAX`` entries and says how many came after.
        Raises KeyError when there is no such view, ValueError on a bad entry."""
        if name not in self.graph.views:
            raise KeyError(name)
        clean = [_log_entry(e) for e in entries]
        now = time.time()
        self._last_view_report = now
        log = self._view_logs.get(name)
        if log is None or log["hash"] != digest:
            log = self._view_logs[name] = {"hash": digest, "renders": {}}
        renders = log["renders"]
        one = renders.setdefault(render, {"entries": [], "more": 0, "started": now, "at": now})
        one["at"] = now
        for e in clean:
            last = one["entries"][-1] if one["entries"] else None
            if last and all(last[k] == e[k] for k in ("level", "text", "file", "line", "phase")):
                last["count"] += 1
            elif len(one["entries"]) >= VIEW_LOG_MAX:
                one["more"] += 1
            else:
                one["entries"].append({**e, "count": 1})
        while len(renders) > VIEW_LOG_RENDERS:  # the frames heard from longest ago go
            del renders[min(renders, key=lambda r: renders[r]["at"])]

    def view_log(self, name: str) -> dict[str, Any]:
        """The console of a view's current version: ``browser`` (what a
        browser saw rendering it, as in ``views``; null when none has) and
        the ``entries`` of the frame heard from last (``log_view``), with
        ``more`` (entries past ``VIEW_LOG_MAX``, not kept), ``at`` (when it
        last wrote) and ``renders`` (how many frames reported a console for
        this version). A frame that wrote nothing reports nothing, so no
        entries for a version that rendered means a silent console.
        Raises KeyError when there is no such view."""
        info = self.view_info(name)
        log = self._view_logs.get(name)
        renders = log["renders"] if log and log["hash"] == info["hash"] else {}
        last = max(renders.values(), key=lambda r: r["at"]) if renders else None
        return {
            "name": name,
            "hash": info["hash"],
            "state": info["state"],
            "browser": info["browser"],
            "entries": [dict(e) for e in last["entries"]] if last else [],
            "more": last["more"] if last else 0,
            "at": last["at"] if last else None,
            "renders": len(renders),
        }

    async def run_view_script(
        self, name: str, steps: list[dict[str, Any]], width: int | None = None, height: int | None = None, dark: bool | None = None
    ) -> dict[str, Any]:
        """Replay ``steps`` (``check_view_steps``) in the view's current
        version, in a frame of ``width`` by ``height`` pixels that an open
        workbench loads out of sight, and return what happened: ``{view,
        hash, width, height, dark, steps, requests, console}``, ``steps``
        holding ``{ok, ms, said, value, error}`` for each step that ran (the
        first to fail is the last), ``requests`` what the view asked the
        page for from when the steps began, ``console`` what the frame
        wrote to its console and threw, from its load. ``error`` instead of
        ``steps`` says why nothing was replayed: the view did not render,
        or no page took the script (``claimed`` false: no workbench is open
        on this project for someone who can edit it).

        A view's code runs only in a browser, so the server asks one: every
        open workbench hears of the script (a ``view_task`` event), the
        first to claim it runs it and posts the result. The steps happen in
        the view's sandboxed frame, as events the browser does not take for
        a person's, so they can set off none of the view's actions.
        Raises KeyError (no such view) or ValueError (bad steps or size, or
        a view that can't be rendered)."""
        steps = check_view_steps(steps)
        info = self.view_info(name)
        if info["state"] == "error":
            raise ValueError(f"view {name} can't be rendered: {info['reason']}")
        size = []
        for given, default, word in ((width, VIEW_TASK_SIZE[0], "width"), (height, VIEW_TASK_SIZE[1], "height")):
            if given is None:
                given = default
            if isinstance(given, bool) or not isinstance(given, int) or not 200 <= given <= 2400:
                raise ValueError(f"`{word}` is a number of pixels from 200 to 2400")
            size.append(given)
        task_id = uuid.uuid4().hex[:12]
        task: dict[str, Any] = {
            "id": task_id, "view": name, "hash": info["hash"], "steps": steps, "width": size[0], "height": size[1],
            "dark": dark if isinstance(dark, bool) else None, "claimed": None, "result": None,
        }
        self._view_tasks[task_id] = task
        base = {"view": name, "hash": info["hash"], "width": size[0], "height": size[1]}
        try:
            self.bus.publish({"type": "view_task", "id": task_id, "view": name})
            started = time.monotonic()
            while task["result"] is None:
                waited = time.monotonic() - started
                if task["claimed"] is None and waited >= VIEW_TASK_CLAIM_S:
                    return {**base, "claimed": False, "error": "no open workbench took the script"}
                if waited >= VIEW_TASK_CLAIM_S + VIEW_TASK_RUN_S:
                    return {**base, "claimed": True, "error": "the page that took the script did not answer"}
                await asyncio.sleep(0.05)
            return {**base, "claimed": True, **task["result"]}
        finally:
            self._view_tasks.pop(task_id, None)

    def claim_view_task(self, name: str, task_id: str) -> dict[str, Any]:
        """Take a script to replay (``run_view_script``): the page that calls
        first gets ``{id, view, steps, width, height, dark}``. Raises
        KeyError when it is not waiting any more, ValueError when another
        page has it."""
        task = self._view_tasks.get(task_id)
        if task is None or task["view"] != name:
            raise KeyError(task_id)
        if task["claimed"] is not None:
            raise ValueError("another page is running this script")
        task["claimed"] = time.time()
        return {k: task[k] for k in ("id", "view", "steps", "width", "height", "dark")}

    def finish_view_task(self, name: str, task_id: str, result: dict[str, Any]) -> None:
        """What the page that claimed a script made of it: ``{error}`` or
        ``{steps, requests}``, with ``console`` (entries as ``log_view``
        takes them) and ``dark``. Raises KeyError when nobody waits for it
        any more, ValueError on a result that is not one."""
        task = self._view_tasks.get(task_id)
        if task is None or task["view"] != name or task["claimed"] is None:
            raise KeyError(task_id)
        clean: dict[str, Any] = {"dark": bool(result.get("dark")), "console": [_log_entry(e) for e in (result.get("console") or [])[:VIEW_LOG_MAX]]}
        if result.get("error"):
            clean["error"] = str(result["error"])[:VIEW_LOG_TEXT_CHARS]
        else:
            done = result.get("steps")
            if not isinstance(done, list) or len(done) > len(task["steps"]):
                raise ValueError("`steps` holds a result for each step that ran")
            clean["steps"] = [
                {
                    "ok": bool(s.get("ok")),
                    "ms": max(0, int(s["ms"])) if isinstance(s.get("ms"), (int, float)) else None,
                    **{k: str(s[k])[:6000] for k in ("said", "value", "error") if s.get(k) is not None},
                }
                for s in done
            ]
            clean["requests"] = [
                {
                    "method": str(r.get("method"))[:40],
                    "what": str(r.get("what") or "")[:400],
                    "ms": max(0, int(r["ms"])) if isinstance(r.get("ms"), (int, float)) else None,
                    **({"error": str(r["error"])[:400]} if r.get("error") else {}),
                }
                for r in (result.get("requests") or [])[:200]
                if isinstance(r, dict)
            ]
        task["result"] = clean

    def views_watched(self, within: float = 1800) -> bool:
        """Whether a browser has reported rendering a view lately: a workbench
        that renders each new version of a view is open."""
        return time.time() - self._last_view_report < within

    def _view_live(self, view: View) -> list[str]:
        """The live nodes a view depends on: those it reads and those
        upstream of them (see ``Node.live``), in run order."""
        g = self.graph
        reads = [n for n in view.reads if n in g.nodes]
        around = set(reads).union(*(g.ancestors(n) for n in reads)) if reads else set()
        live = {n for n in around if g.nodes[n].live is not None and not g.nodes[n].parse_error}
        try:
            return g.topo_order(live) if live else []
        except ValueError:
            return sorted(live)

    def refresh_view(self, name: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Re-run the live nodes a view depends on, for one parameter set, as
        the view is opened: the view shows what is stored now and updates
        when the new outputs land. A live node runs unless it is already
        running (or about to) for these parameters, or its output is newer
        than its ``live`` seconds; the nodes between it and what the view
        reads are rechecked after it, so the view's reads come up to date
        in the same batch. Never waits for the runs. Raises KeyError when
        there is no such view.

        Returns ``{"live", "started", "skipped", "params"}``: the view's live
        nodes, the ones re-run now, and why each other one was not."""
        self.graph = self.project.load()
        view = self.graph.views.get(name)
        if view is None:
            raise KeyError(name)
        g = self.graph
        params = self.resolve_params(params)
        live = self._view_live(view)
        status = self.status(params) if live else {}
        now = time.time()
        started: list[str] = []
        skipped: dict[str, str] = {}
        keys: dict[str, str] = {}
        for n in live:
            st = status[n]
            keys[n] = st["params_key"]
            age = now - st["finished_at"] if st.get("finished_at") else None
            if (n, keys[n]) in self._inflight or (n, keys[n]) in self._live_pending:
                skipped[n] = "already running"
            elif st["state"] == "fresh" and age is not None and age < (g.nodes[n].live or 0):
                skipped[n] = f"refreshed {int(age)}s ago"
            else:
                started.append(n)
        if started:
            reads = {n for n in view.reads if n in g.nodes}
            # What the view reads, between a live node and the view: re-run
            # after it when its output changed, cached otherwise.
            below = set().union(*(g.descendants(n) for n in started))
            between = (reads.union(*(g.ancestors(r) for r in reads)) & below) - set(started)
            pending = {(n, keys[n]) for n in started}
            self._live_pending |= pending

            async def go() -> None:
                try:
                    await self.run(
                        sorted(set(started) | between), params=params, force=set(started), recheck=between, trigger="live"
                    )
                finally:
                    self._live_pending -= pending

            self.spawn(go())
        return {"live": live, "started": started, "skipped": skipped, "params": params}

    def views(self, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        st = self.status(params)
        return [self._view_dict(v, st) for v in self.graph.views.values()]

    def view_info(self, name: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """One view as ``views`` lists it. Raises KeyError when it does not exist."""
        view = self.graph.views.get(name)
        if view is None:
            raise KeyError(name)
        return self._view_dict(view, self.status(params))

    def read_view(self, name: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """A view, its parsed manifest (null when ``view.json`` is missing or
        not JSON) and the source of every file. Raises KeyError / ValueError."""
        self.project.view_dir(name)
        info = self.view_info(name, params)
        sources = []
        for rel in info["files"]:
            try:
                sources.append({"path": rel, "source": self.project.read_view_file(name, rel)})
            except (KeyError, OSError, UnicodeDecodeError):
                continue  # removed or not text since the last reload
        text = next((f["source"] for f in sources if f["path"] == VIEW_MANIFEST), None)
        try:
            manifest = json.loads(text) if text is not None else None
        except json.JSONDecodeError:
            manifest = None
        return {**info, "manifest": manifest, "sources": sources}

    def view_packages(self, name: str) -> dict[str, Any]:
        """The npm modules a view needs: for each bare import of its code of
        a package in the project's package.json, the modules it is made of,
        fetched through the cache (npm.Npm.modules). Raises KeyError / ValueError."""
        self.project.view_dir(name)
        view = self.graph.views.get(name)
        if view is None:
            raise KeyError(name)
        sources: dict[str, str] = {}
        for rel in view.files:
            try:
                sources[rel] = self.project.read_view_file(name, rel)
            except (KeyError, OSError, UnicodeDecodeError):
                continue
        return self.npm.modules(bare_imports(sources))

    def write_view_manifest(self, name: str, manifest: dict[str, Any]) -> dict[str, Any]:
        """Create or replace a view's manifest (creates the view)."""
        with self.editing():
            self.project.write_view_manifest(name, manifest)
            self.reload()
        return self.view_info(name)

    def write_view_file(self, name: str, rel: str, source: str) -> dict[str, Any]:
        """Write one file of a view (creating the view folder if needed)."""
        with self.editing():
            self.project.write_view_file(name, rel, source)
            self.reload()
        return self.view_info(name)

    def delete_view_file(self, name: str, rel: str) -> dict[str, Any]:
        with self.editing():
            self.project.delete_view_file(name, rel)
            self.reload()
        return self.view_info(name)

    def delete_view(self, name: str) -> dict[str, Any]:
        with self.editing():
            self.project.delete_view(name)
            self.reload()
        return {"deleted": name}

    # -- helper files ------------------------------------------------------
    def helper_users(self, rel: str) -> list[str]:
        """Nodes that import the helper ``rel``, directly or through other helpers."""
        return sorted(n.name for n in self.graph.nodes.values() if rel in n.helpers)

    def helpers(self) -> list[dict[str, Any]]:
        return [
            {"path": rel, "bytes": self.project.helper_path(rel).stat().st_size, "used_by": self.helper_users(rel)}
            for rel in self.project.helper_files()
        ]

    def read_helper(self, rel: str) -> dict[str, Any]:
        """Raises KeyError (no such file) or ValueError (not a helper path)."""
        source = self.project.read_helper(rel)
        # source_hash: what a save that starts from this text says it did (PUT's ``base``).
        return {"path": rel, "source": source, "source_hash": _hash(source), "used_by": self.helper_users(rel)}

    def write_helper(self, rel: str, source: str) -> dict[str, Any]:
        """Write a helper and reload the graph. ``used_by`` are the nodes that
        import it (now stale when it changed); ``parse_error`` is set when it is
        not valid Python (the file is still written, like a node file)."""
        with self.editing():
            self.project.write_helper(rel, source)
            self.reload()
            saved = self.project.read_helper(rel)  # as a GET reads it (a \r\n reads as \n)
        try:
            ast.parse(source)
            error = None
        except SyntaxError as e:
            error = f"SyntaxError line {e.lineno}: {e.msg}"
        return {
            "path": rel, "bytes": len(source.encode("utf-8")), "source_hash": _hash(saved),
            "used_by": self.helper_users(rel), "parse_error": error,
        }

    def delete_helper(self, rel: str) -> dict[str, Any]:
        users = self.helper_users(rel)
        with self.editing():
            self.project.delete_helper(rel)
            self.reload()
        return {"deleted": rel, "was_used_by": users}

    # -- documents (README.md, docs/**/*.md) --------------------------------
    def doc_link_problems(self, text: str) -> list[str]:
        """The `[[kind:target]]` links in ``text`` that name nothing in the project."""
        docs = {doc_name(p) for p in self.project.doc_files()}
        out = []
        for link in doc_links(text):
            kind, target = link["kind"], link["target"]
            if kind == "node":
                ok = target in self.graph.nodes
            elif kind == "view":
                ok = target in self.graph.views
            else:
                try:
                    ok = doc_name(doc_path(target)) in docs
                except ValueError:
                    ok = False
            if not ok:
                out.append(f"[[{kind}:{target}]]")
        return out

    def docs(self) -> list[dict[str, Any]]:
        """Every document: path, short name, title and size."""
        out = []
        for rel in self.project.doc_files():
            try:
                text = (self.project.root / rel).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            out.append({
                "path": rel,
                "name": doc_name(rel),
                "title": doc_title(text, rel),
                "bytes": len(text.encode("utf-8")),
            })
        return out

    def read_doc(self, ref: str) -> dict[str, Any]:
        """Raises KeyError (no such document) or ValueError (not a document path)."""
        rel, text = self.project.read_doc(ref)
        # source_hash: what a save that starts from this text says it did (PUT's ``base``).
        return {"path": rel, "name": doc_name(rel), "title": doc_title(text, rel), "source": text, "source_hash": _hash(text)}

    def write_doc(self, ref: str, text: str) -> dict[str, Any]:
        """Write a document. ``broken_links`` are its `[[…]]` links that name
        nothing (it is still written, so a plan can name a node before it exists)."""
        with self.editing():
            rel = self.project.write_doc(ref, text)
            self.reload()
            saved = self.project.read_doc(rel)[1]  # as a GET reads it (a \r\n reads as \n)
        return {
            "path": rel,
            "name": doc_name(rel),
            "bytes": len(text.encode("utf-8")),
            "source_hash": _hash(saved),
            "broken_links": self.doc_link_problems(text),
        }

    def delete_doc(self, ref: str) -> dict[str, Any]:
        with self.editing():
            rel = self.project.delete_doc(ref)
            self.reload()
        return {"deleted": rel}

    def restore_doc(self, ref: str, digest: str) -> dict[str, Any]:
        """Write a recorded version of a document back (a deleted one comes
        back). KeyError when no such version was recorded."""
        rel = doc_path(ref)
        source = self.store.code_source(digest)
        if source is None or self.store.code_revision_of(digest, path=rel) is None:
            raise KeyError(f"no saved version {digest} of {rel}")
        with acting_as("restore"):
            with self.editing():
                self.project.write_doc(rel, source)
                self.reload()
        return self.read_doc(rel)

    def is_fresh(
        self, name: str, params: dict[str, Any] | None = None, known: dict[str, dict[str, Any]] | None = None
    ) -> bool:
        only = name if name in self.graph.nodes else None
        return self.status(params, only=only, known=known).get(name, {}).get("state") == "fresh"

    # -- execution ---------------------------------------------------------
    async def run(
        self,
        targets: list[str],
        *,
        params: dict[str, Any] | None = None,
        force: set[str] | None = None,
        trigger: str = "manual",
        pull_upstream: bool = True,
        cascade: bool = True,
        recheck: set[str] | None = None,
        full_refresh: set[str] | None = None,
        on_queued: Callable[[dict[str, str]], None] | None = None,
    ) -> dict[str, Any]:
        """Run targets (and stale ancestors) for one parameter set.
        ``recheck`` are targets to queue even while they are fresh, and to
        check again once what they read has run: they run only if that
        changed their inputs, and are cached otherwise. ``full_refresh``
        are partitioned nodes to rebuild from an empty output (they run
        even when fresh): what the run returns becomes the whole output.
        ``on_queued`` is called with {node: run id} once the runs are
        queued, before any of them starts (not at all when nothing runs).
        Returns {node: final run row}."""
        self.graph = self.project.load()
        g = self.graph
        full_refresh = set(full_refresh or ())
        unpartitioned = sorted(n for n in full_refresh if n in g.nodes and not g.nodes[n].partition_by)
        if unpartitioned:
            raise ValueError(
                f"a full refresh is for partitioned nodes (partition_by); not: {', '.join(unpartitioned)}"
            )
        force = set(force or ()) | full_refresh
        recheck = set(recheck or ())
        unknown = [t for t in targets if t not in g.nodes]
        if unknown:
            raise KeyError(f"unknown node(s): {', '.join(unknown)}")
        # Resolved once, so "today" cannot roll over in the middle of a batch.
        params = self.resolve_params(params)
        status = self.status(params)
        wanted: set[str] = set()
        for t in targets:
            wanted.add(t)
            if pull_upstream:
                wanted |= {a for a in g.ancestors(t) if self._pull(status[a])}
        # A push node's output only comes from a push: nothing here runs it.
        plan = [
            n for n in g.topo_order(wanted)
            if (n in force or n in recheck or status[n]["state"] != "fresh") and not g.nodes[n].push
        ]
        if not plan:
            return {}

        batch = uuid.uuid4().hex[:8]
        # Whoever is signed in started it; a cascade task inherits the context
        # of the run it follows, so it names the same person.
        started_by, started_by_user = auth.current_id(), auth.current_uid()
        run_ids: dict[str, str] = {}
        keys: dict[str, str] = {}
        for n in plan:
            keys[n] = self.node_params(n, params)[1]
            own = self.partitioned_params(n, params)
            run_ids[n] = self.store.create_run(n, batch, trigger, own, keys[n], started_by, started_by_user)
            self._in_flight(n, keys[n], run_ids[n])
            self._emit_run(run_ids[n])
        prev_artifacts = {n: status[n]["artifact_id"] for n in plan}

        # Statuses carried through the batch, so that each node's check before
        # it runs computes its own status and not again its ancestors' (a
        # chain of n nodes cost O(n²) store queries): those outside the plan
        # as the batch found them, and each planned one's once it has ended.
        carried = {n: st for n, st in status.items() if n not in run_ids}

        def known_for(name: str) -> dict[str, dict[str, Any]] | None:
            """``carried``, less any of ``name``'s inputs whose output has
            changed since (another batch ran it); None once the graph has
            changed, when every status is computed again."""
            if self.graph is not g:
                return None
            for d in g.upstream(name):
                kept = carried.get(d)
                if kept is not None:
                    ls = self.store.last_success(d, kept["params_key"])
                    if (ls["artifact_id"] if ls else None) != kept["artifact_id"]:
                        del carried[d]
            return carried

        def ended(name: str) -> None:
            known = known_for(name)
            if known is not None:
                with suppress(Exception):  # without it, the nodes downstream compute it themselves
                    carried[name] = self.status(params, only=name, known=known)[name]

        tasks: dict[str, asyncio.Task[str]] = {}

        async def run_one(name: str) -> str:
            run_id, key = run_ids[name], keys[name]
            try:
                result = await attempts_of(name)
                ended(name)
                return result
            except asyncio.CancelledError:
                if run_id not in self._cancelled:  # the workspace is stopping
                    raise
                task = asyncio.current_task()
                if task is not None:
                    task.uncancel()
                return self._finish(run_id, name, key, status="failed", error="cancelled")
            finally:
                self._run_tasks.pop(run_id, None)

        async def attempts_of(name: str) -> str:
            deps_in_plan = [d for d in g.upstream(name) if d in tasks]
            # asyncio.wait, not gather: cancelling this run must not cancel
            # the upstream runs it waits for.
            if deps_in_plan:
                await asyncio.wait([tasks[d] for d in deps_in_plan])
            results = [
                "failed" if tasks[d].cancelled() or tasks[d].exception() is not None else tasks[d].result()
                for d in deps_in_plan
            ]
            run_id, key = run_ids[name], keys[name]
            bad = [d for d, r in zip(deps_in_plan, results, strict=True) if r not in OK]
            if bad:
                return self._finish(run_id, name, key, status="skipped", error=f"upstream failed: {', '.join(bad)}")
            lock = self._node_locks.setdefault((name, key), asyncio.Lock())
            node = g.nodes[name]
            attempts = 1 + node.retries
            # The node's lock is held across retries, so another run of the
            # same output waits for the last attempt; the parallelism slot is
            # given back while waiting to retry.
            async with lock:
                for attempt in range(1, attempts + 1):
                    # A runs_on node runs on someone's machine: waiting for
                    # it takes none of this machine's run slots.
                    async with self._slots if not node.runs_on else contextlib.nullcontext():
                        if attempt == 1 and name not in force and self._is_fresh_ignoring_inflight(
                            name, key, params, known_for(name)
                        ):
                            return self._finish(run_id, name, key, status="cached")
                        if run_id in self._cancelled:
                            return self._finish(run_id, name, key, status="failed", error="cancelled")
                        self._executing.add(run_id)
                        try:
                            result = await self._execute(
                                run_id, name, key, params, attempt=attempt, attempts=attempts,
                                full_refresh=name in full_refresh,
                            )
                        finally:
                            self._executing.discard(run_id)
                    if result != RETRY:
                        return result
                    if not await self._wait_to_retry(run_id, node.retry_delay * 2 ** (attempt - 1)):
                        return self._finish(run_id, name, key, status="failed", error="cancelled")
                return self._finish(run_id, name, key, status="failed", error="no attempts left")  # unreachable

        loop = asyncio.get_running_loop()
        for n in plan:
            tasks[n] = asyncio.create_task(run_one(n))
            self._run_tasks[run_ids[n]] = (loop, tasks[n])
        if on_queued is not None:
            on_queued(dict(run_ids))
        await asyncio.gather(*tasks.values(), return_exceptions=True)
        finals = {n: self.store.run(run_ids[n]) for n in plan}

        if cascade:
            changed = [
                n for n in plan
                if finals[n] and finals[n]["status"] == "success"
                and finals[n]["artifact_id"] != prev_artifacts.get(n)
            ]
            downstream = self._cascade_set(changed) - set(plan)
            if downstream:
                # The cascade emails and posts as this run does (timeline.as_trigger).
                context = copy_context()
                context.run(timeline.CASCADE_OF.set, trigger)
                self.spawn(
                    self.run(
                        sorted(downstream), params=params, trigger="cascade", pull_upstream=False, cascade=False
                    ),
                    context=context,
                )
        return finals

    async def push(
        self, name: str, data: Path, fmt: str, *, params: dict[str, Any] | None = None, note: str | None = None,
        cascade: bool = True,
    ) -> dict[str, Any]:
        """Record ``data`` (a ``parquet`` or ``json`` file, per ``fmt``) as
        push node ``name``'s output, for one parameter set: one run,
        triggered ``push``, whose new output cascades like a computed one.
        Returns the run, with ``cascade``: the nodes downstream it started
        (none when the output did not change). ``cascade=False`` starts none,
        for a client pushing several related nodes that then cascades once
        from all of them (``cascade_from``), so nothing downstream is built
        from half-updated inputs. KeyError: no such node; ValueError: not a
        push node, or parameters that don't resolve. Data that can't be read
        is a failed run, as a node that raises is."""
        self.graph = self.project.load()
        g = self.graph
        node = g.nodes.get(name)
        if node is None:
            raise KeyError(f"no node named {name}")
        if not node.push:
            raise ValueError(
                f"{name} is not a push node: add push=True to its @exuvia.node(...) to upload its output"
            )
        if node.parse_error:
            raise ValueError(f"{name} has an error: {node.parse_error}")
        params = self.resolve_params(params)
        own, key = self.node_params(name, params)
        started_by, started_by_user = auth.current_id(), auth.current_uid()
        run_id = self.store.create_run(name, uuid.uuid4().hex[:8], "push", own, key, started_by, started_by_user)
        self._emit_run(run_id)
        # Two pushes of the same output are recorded one after the other.
        async with self._node_locks.setdefault((name, key), asyncio.Lock()):
            prev = self.store.last_success(name, key)
            self._in_flight(name, key, run_id)
            self.store.update_run(
                run_id,
                status="running",
                code_hash=node.code_hash,
                logic_hash=node.logic_hash,
                inputs={},
                started_at=time.time(),
            )
            self._emit_run(run_id)
            by = f" by {started_by}" if started_by else ""
            said = f": {note}" if note else ""
            self.store.append_log(run_id, f"exuvia: output pushed{by}{said}\n")
            out_dir = self._staging(run_id) if node.partition_by else self.project.state_dir / "artifacts" / name
            try:
                res = await asyncio.to_thread(save_pushed, data, fmt, out_dir)
                if node.partition_by and res["kind"] not in ("table", "none"):
                    raise PartitionError(f"{name} is partitioned by `{node.partition_by}`: push a table")
            except Exception as e:  # noqa: BLE001 - unreadable data fails the run, as a node that raises does
                error = str(e) if isinstance(e, UnreadablePush) else f"{type(e).__name__}: {e}"
                self.store.append_log(run_id, f"exuvia: could not read the pushed {fmt}: {error}\n")
                self._finish(run_id, name, key, status="failed", error=error)
                return self.store.run(run_id) or {}
            except BaseException:  # the request went away: the run must not stay "running"
                self._finish(run_id, name, key, status="failed", error="the push was interrupted")
                raise
            try:
                if res["kind"] == "table":
                    self.store.append_log(run_id, f"exuvia: {res['rows']} rows, {len(res['schema'])} columns\n")
                if node.partition_by:
                    fields = await asyncio.to_thread(
                        self._commit_partitions, run_id, name, key, prev, res.get("artifact_path"), False
                    )
                else:
                    keyed = await asyncio.to_thread(self._enforce_key, run_id, name, res["kind"], res.get("artifact_path"))
                    if keyed:
                        res["artifact_path"], res["artifact_id"], res["rows"] = keyed
                    rel = self._rel(res["artifact_path"])
                    await asyncio.to_thread(self._upload, rel)
                    fields = {
                        "artifact_id": res["artifact_id"], "artifact_path": rel,
                        "kind": res["kind"], "rows": res["rows"], "schema": res["schema"],
                    }
            except (PartitionError, KeyViolation) as e:
                self.store.append_log(run_id, f"exuvia: {e}\n")
                self._finish(run_id, name, key, status="failed", error=f"{type(e).__name__}: {e}")
                return self.store.run(run_id) or {}
            except BaseException as e:  # the object store failed, or the request went away
                error = "the push was interrupted" if isinstance(e, asyncio.CancelledError) else f"{type(e).__name__}: {e}"
                self._finish(run_id, name, key, status="failed", error=error)
                raise
            finally:
                if node.partition_by:
                    shutil.rmtree(self._staging(run_id), ignore_errors=True)
            if not cascade:
                self.store.append_log(
                    run_id, "exuvia: not cascaded: the push asked to hold the nodes downstream until the others are in\n"
                )
            self._finish(run_id, name, key, status="success", **fields)
        started: list[str] = []
        if cascade and (prev is None or prev["artifact_id"] != fields["artifact_id"]):
            started, _, _ = self.cascade_from([name], params)
        return {**(self.store.run(run_id) or {}), "cascade": started}

    def cascade_from(
        self, names: list[str], params: dict[str, Any] | None = None
    ) -> tuple[list[str], asyncio.Task[Any] | None, list[str]]:
        """Start one cascade from all of ``names`` together: every node
        downstream of any of them that cascades, in one run, as a push or a
        run does from one node. Only what is not fresh runs, so naming a
        node whose output did not change costs nothing. Returns the nodes the
        run takes in, its task (None when there are none), and the nodes
        downstream that were already up to date and are left as they are.
        KeyError: no such node."""
        self.graph = self.project.load()
        for name in names:
            if name not in self.graph.nodes:
                raise KeyError(f"no node named {name}")
        downstream = sorted(self._cascade_set(list(names)) - set(names))
        status = self.status(params) if downstream else {}
        # As run() plans: a fresh node is left alone (one below a stale node
        # is stale too, so it is taken in).
        targets = [n for n in downstream if status[n]["state"] != "fresh"]
        up_to_date = [n for n in downstream if n not in targets]
        if not targets:
            return [], None, up_to_date
        # A push's cascade (and this one, after several pushes) is news, as a
        # schedule's is: it emails and posts to everyone (timeline.as_trigger).
        context = copy_context()
        context.run(timeline.CASCADE_OF.set, "push")
        task = self.spawn(
            self.run(targets, params=params, trigger="cascade", pull_upstream=False, cascade=False), context=context
        )
        return targets, task, up_to_date

    async def _wait_to_retry(self, run_id: str, delay: float) -> bool:
        """Sleep before a retry. False when the run was cancelled meanwhile."""
        wake = asyncio.Event()
        self._retry_waits[run_id] = (asyncio.get_running_loop(), wake)
        try:
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(wake.wait(), delay)
        finally:
            self._retry_waits.pop(run_id, None)
        return run_id not in self._cancelled

    @staticmethod
    def _pull(st: dict[str, Any]) -> bool:
        """Whether a run must also run this ancestor first. Not when it is
        fresh, nor when only its latest run failed and its last good output is
        still current: that output is read instead, so a source that fails
        (an API outage, say) does not retry on every run downstream and block
        them. It retries on its own schedule or when run by name."""
        if st["state"] == "fresh":
            return False
        return not (st["state"] == "failed" and st["output_current"])

    def _in_flight(self, name: str, key: str, run_id: str) -> None:
        """Record a run that has begun (queued or running) until ``_finish``."""
        self._inflight[(name, key)] = run_id
        self._unfinished.setdefault((name, key), []).append(run_id)

    def _is_fresh_ignoring_inflight(
        self, name: str, key: str, params: dict[str, Any], known: dict[str, dict[str, Any]] | None = None
    ) -> bool:
        run_id = self._inflight.pop((name, key), None)
        try:
            return self.is_fresh(name, params, known)
        finally:
            if run_id:
                self._inflight[(name, key)] = run_id

    def _cascade_set(self, changed: list[str]) -> set[str]:
        out: set[str] = set()
        stack = list(changed)
        while stack:
            cur = stack.pop()
            for child in self.graph.downstream(cur):
                if child not in out and self.graph.nodes[child].cascade:
                    out.add(child)
                    stack.append(child)
        return out

    def _emit_run(self, run_id: str) -> None:
        run = self.store.run(run_id)
        if run:
            run.pop("log", None)
            self.bus.publish({"type": "run", "run": run})

    def _finish(
        self, run_id: str, name: str, key: str, *, status: str, error: str | None = None, **fields: Any
    ) -> str:
        self.store.update_run(run_id, status=status, error=error, finished_at=time.time(), **fields)
        self._cancelled.discard(run_id)
        # The node is in flight for as long as any run of it is: when this was
        # the one shown, the one before it (still running or queued) is again.
        left = [r for r in self._unfinished.get((name, key), []) if r != run_id]
        if left:
            self._unfinished[(name, key)] = left
        else:
            self._unfinished.pop((name, key), None)
        if self._inflight.get((name, key)) == run_id:
            if left:
                self._inflight[(name, key)] = left[-1]
            else:
                del self._inflight[(name, key)]
        self._emit_run(run_id)
        self.bus.publish({"type": "graph"})
        if status == "failed" and error != "cancelled":  # someone stopped it: nothing to tell them
            self._notify_failure(run_id)
        return status

    def _notify_failure(self, run_id: str) -> None:
        """POST the failure webhook and send the failure email, each if one is
        configured for this run's trigger (see notify.py and mail.py). Never
        raises: notifying is not the run."""
        try:
            hook = failure_webhook(self.project.config)
            emails = mail.failure_email(self.project.config)
            if hook is None and emails is None:
                return
            run = self.store.run(run_id)
            if run is None:
                return
            base = os.environ.get("EXUVIA_PUBLIC_URL", "").strip().rstrip("/")
            link = f"{base}{self.api_prefix}/runs/{run_id}" if base else None
        except Exception as e:  # noqa: BLE001 - a report that fails must never fail the run it reports
            print(f"exuvia: failure reports skipped for run {run_id}: {e}", file=sys.stderr)
            return
        try:
            if hook is not None:
                url, triggers = hook
                if triggers is None or run.get("trigger") in triggers:
                    send(url, payload(self.project.name, run, link))
        except Exception as e:  # noqa: BLE001 - nor may one channel's failure stop the other
            print(f"exuvia: failure webhook skipped for run {run_id}: {e}", file=sys.stderr)
        try:
            if emails is not None:
                to, triggers = emails
                if triggers is None or run.get("trigger") in triggers:
                    ui = f"{base}{self.api_prefix.removesuffix('api')}" if base else None
                    mail.run_failed(to, self.project.name, run, ui=ui, api=link)
        except Exception as e:  # noqa: BLE001 - nor may one channel's failure stop the other
            print(f"exuvia: failure email skipped for run {run_id}: {e}", file=sys.stderr)

    def _rel(self, path: str | None) -> str | None:
        """Artifact paths are stored relative to the project root so a project
        (with its history) can be moved, exported and restored elsewhere."""
        if not path:
            return path
        try:
            return Path(path).resolve().relative_to(self.project.root).as_posix()
        except ValueError:
            return path

    def artifact_path(self, run: dict[str, Any]) -> str | None:
        """Local path of a run's output, downloading it from the remote
        artifact store first when this process does not have it yet.
        Blocking: call it off the event loop."""
        p = run.get("artifact_path")
        return self._local_file(p) if p else None

    def _local_file(self, rel: str) -> str:
        """Local path of an output file recorded at ``rel``, downloaded from
        the remote artifact store first when this process lacks it. Blocking."""
        local = Path(rel) if Path(rel).is_absolute() else self.project.root / rel
        if not local.exists():
            self._download(rel, local)
        elif cache_limit() is not None:
            # Read now: the cache keeps what was read most recently (trim_cache).
            with suppress(OSError):
                os.utime(local)
        return str(local)

    @staticmethod
    def is_partitioned(run: dict[str, Any] | None) -> bool:
        """Whether ``run``'s output is a partitioned one (a manifest version)."""
        return bool(run) and run.get("version") is not None  # type: ignore[union-attr]

    def manifest_files(self, run: dict[str, Any], lo: str | None = None, hi: str | None = None) -> list[dict[str, Any]]:
        """The chunk files of a partitioned run's output ([{file, partitions,
        rows}]), only those holding a partition in [lo, hi] when given."""
        return prune(self.store.manifest_files(run["node"], run.get("params_key") or "", run.get("version")), lo, hi)

    def table_files(self, run: dict[str, Any], lo: str | None = None, hi: str | None = None) -> list[str]:
        """The local files of a table output: one for an ordinary output,
        the manifest's chunks (pruned to [lo, hi]) for a partitioned one.
        Downloads what this process lacks. Blocking."""
        if self.is_partitioned(run):
            return [self._local_file(f["file"]) for f in self.manifest_files(run, lo, hi)]
        p = self.artifact_path(run)
        return [p] if p else []

    def _staging(self, run_id: str) -> Path:
        """Where a partitioned node's run leaves the rows it returned, until they are committed."""
        return self.project.state_dir / "staging" / run_id

    def _enforce_key(self, run_id: str, name: str, kind: str | None, path: str | None) -> tuple[str, str, int] | None:
        """Check an ordinary (not partitioned) output against its node's key
        (keys.py). Raises KeyViolation when it breaks it. With on_duplicate
        "last" and repeated keys, the output rewritten with one row per key:
        (path, artifact id, rows). None when there is nothing to change. Blocking."""
        node = self.graph.nodes[name]
        if not node.key or kind in (None, "none"):
            return None
        if kind != "table" or not path:
            raise KeyViolation(
                f"{name} declares a key ({', '.join(node.key)}), but its output is {kind}, not one table"
            )
        done = enforce_file(path, node.key, node.on_duplicate)
        if done is None:
            return None
        new_path, artifact_id, rows, dropped = done
        self.store.append_log(
            run_id, f"exuvia: kept the last row for each key ({', '.join(node.key)}); "
            f"dropped {dropped} row{'s' if dropped != 1 else ''} that repeated one\n",
        )
        return new_path, artifact_id, rows

    def _commit_partitions(
        self, run_id: str, name: str, key: str, prev: dict[str, Any] | None, staged: str | None, full_refresh: bool
    ) -> dict[str, Any]:
        """Commit the rows a partitioned node's run returned (the Parquet file
        ``staged``; None for none) on top of its current output ``prev``:
        write the changed partitions' chunks, compact, upload, and record the
        new version with the run. Returns the run's output fields. Raises
        PartitionError for rows that can't be committed. Blocking."""
        node = self.graph.nodes[name]
        column = node.partition_by or ""
        was = prev.get("partition_by") if self.is_partitioned(prev) else None
        if was and was != column and not full_refresh:
            raise PartitionError(
                f"{name} was partitioned by `{was}` and is now partitioned by `{column}`: "
                "run it with a full refresh to rebuild its output"
            )
        version = prev.get("version") if prev and was == column else None
        parts, files = self.store.manifest(name, key, version)
        base = Manifest(column, parts, files, version)
        w = Writer(self.project.state_dir / "artifacts" / name, lambda p: self._rel(str(p)) or "", self._local_file)
        unique_key = json.dumps(node.key) if node.key else None
        done = commit(
            base, staged, w, full_refresh=full_refresh, unique=node.key or None, on_duplicate=node.on_duplicate,
            # The stored output was checked against this key when it was written.
            verified=bool(version) and (prev or {}).get("unique_key") == unique_key,
            merge=node.merge,
            log=lambda text: self.store.append_log(run_id, text),
        )
        if done is None:  # identical rows, or none: the output stays as it is
            self.store.append_log(run_id, "exuvia: no partition changed\n")
            return {
                "artifact_id": base.logical_id, "artifact_path": None, "kind": "table", "rows": base.rows,
                "schema": (prev or {}).get("schema") if version else [], "version": version or 0,
                "partition_by": column, "unique_key": unique_key,
            }
        m = done.manifest
        for rel in done.written:
            self._upload(rel)
        changed = sort_values(v for v in set(m.partitions) | set(parts) if m.partitions.get(v) != parts.get(v))
        shown = ", ".join(changed[:5]) + (f" and {len(changed) - 5} more" if len(changed) > 5 else "")
        self.store.append_log(
            run_id, f"exuvia: {len(changed)} partition(s) written ({shown}); {len(m.files)} file(s), {m.rows} rows\n"
        )
        fields = {
            "artifact_id": m.logical_id, "artifact_path": None, "kind": "table", "rows": m.rows,
            "schema": w.schema([f["file"] for f in m.files]), "partition_by": column, "unique_key": unique_key,
        }
        fields["version"] = self.store.record_manifest(
            name, key, (m.partitions, m.files), run_id,
            **{k: v for k, v in fields.items() if k != "version"}, finished_at=time.time(),
        )
        return fields

    def part_file(self, run: dict[str, Any], part: str) -> tuple[Path, str] | None:
        """The local file of one part of a run with several outputs, and its
        kind (``table`` or ``json``); None when the run has no such part.

        DuckDB cannot read inside a zip, so a part is extracted once under
        ``.exuvia/parts/<node>/<artifact_id>/`` (a cache: hub exports leave
        it out, and it is rebuilt from the artifact when missing). Blocking."""
        if run.get("kind") != "multi" or not PART_NAME.match(part or ""):
            return None
        kind = dict((p["name"], p["kind"]) for p in output_parts(run.get("schema"))).get(part)
        if kind is None:
            return None
        member = f"{part}.{PART_EXT[kind]}"
        local = self.project.state_dir / "parts" / run["node"] / run["artifact_id"] / member
        if local.is_file():
            return local, kind
        src = self.artifact_path(run)
        if not src or not Path(src).is_file():
            return None
        local.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=local.parent, suffix=".part")
        os.close(fd)
        try:
            with zipfile.ZipFile(src) as z, z.open(member) as f_in, open(tmp, "wb") as f_out:
                shutil.copyfileobj(f_in, f_out)
            os.replace(tmp, local)
        except KeyError:
            return None
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        return local, kind

    # -- remote artifact store (see artifacts.py) ------------------------------
    def _download(self, rel: str, local: Path) -> None:
        store = artifact_store()
        key = artifact_key(self.project.root.name, rel)
        if store is None or key is None:
            return
        try:
            if not store.fetch(key, local):
                print(f"exuvia: output {rel} is not in {store.describe()}", file=sys.stderr)
        except Exception as e:  # noqa: BLE001 - the read that needed it reports the missing file
            print(f"exuvia: could not download {rel} from {store.describe()}: {e}", file=sys.stderr)

    def _upload(self, rel: str | None) -> bool:
        """Copy one output to the remote store. On failure it stays local only:
        hub exports keep carrying it and the next sync retries."""
        store = artifact_store()
        if store is None or not rel:
            return False
        key = artifact_key(self.project.root.name, rel)
        local = self.project.root / rel
        if key is None or not local.is_file():
            return False
        try:
            store.put(key, local)
        except Exception as e:  # noqa: BLE001 - the output stays local; False says it was not stored
            print(f"exuvia: could not upload {rel} to {store.describe()}: {e}", file=sys.stderr)
            return False
        self.store.mark_stored(rel)
        return True

    async def _sync_artifacts(self) -> None:
        """Upload outputs that are only on local disk: ones recorded before a
        store was configured, or whose upload failed."""
        uploaded = 0
        for rel in self.store.unstored_outputs():
            if await asyncio.to_thread(self._upload, rel):
                uploaded += 1
        if uploaded:
            # Nothing a client needs to hear, but the next export is smaller.
            self.bus.touch()

    def trim_cache(self) -> tuple[int, int]:
        """Keep the local copies of outputs within EXUVIA_ARTIFACT_CACHE_MB,
        dropping what the remote store has and was read longest ago
        (artifacts.trim_cache). (files, bytes) deleted. Blocking."""
        limit = cache_limit()
        if limit is None:
            return 0, 0
        return trim_cache(self.project.root, self.store.stored_paths(), limit)

    async def _trim_cache_loop(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.trim_cache)
            except Exception as e:  # noqa: BLE001 - a failed trim keeps the files; the next one retries
                print(f"exuvia: could not trim the output cache: {e}", file=sys.stderr)
            await asyncio.sleep(CACHE_TRIM_EVERY_S)

    async def _execute(
        self,
        run_id: str,
        name: str,
        key: str,
        params: dict[str, Any],
        *,
        attempt: int = 1,
        attempts: int = 1,
        full_refresh: bool = False,
    ) -> str:
        """Run one attempt of ``name``. Returns the run's final status, or
        RETRY when the attempt failed and the caller should try again (the
        run row is then back to ``queued``)."""
        g = self.graph
        node = g.nodes[name]
        if node.parse_error:
            return self._finish(run_id, name, key, status="failed", error=node.parse_error)
        inputs, input_ids = {}, {}
        for dep in g.upstream(name):
            ls = self.store.last_success(dep, self.node_params(dep, params)[1])
            if ls is None:
                why = "has not been pushed yet (exuvia push)" if g.nodes[dep].push else "has no output yet"
                return self._finish(run_id, name, key, status="failed", error=f"upstream {dep} {why}")
            if self.is_partitioned(ls):  # the whole partitioned output, as its chunk files
                paths = await asyncio.to_thread(self.table_files, ls)
                inputs[dep] = {"path": None, "paths": paths, "kind": "table", "artifact_id": ls["artifact_id"]}
            else:
                path = await asyncio.to_thread(self.artifact_path, ls)
                inputs[dep] = {"path": path, "kind": ls["kind"], "artifact_id": ls["artifact_id"]}
            input_ids[dep] = ls["artifact_id"]
        prev = self.store.last_success(name, key) if node.partition_by else None
        have: list[str] = []
        if node.partition_by and not full_refresh and self.is_partitioned(prev) and prev.get("partition_by") == node.partition_by:
            have = sort_values(self.store.manifest(name, key, prev.get("version"))[0])

        # A retry keeps the first attempt's start time, so the run's duration
        # covers every attempt.
        started = {"started_at": time.time()} if attempt == 1 else {}
        self.store.update_run(
            run_id, status="running", code_hash=node.code_hash, logic_hash=node.logic_hash, inputs=input_ids, **started
        )
        self._emit_run(run_id)

        # The project's variables, its group's and the hub's, read for each attempt so a
        # key fixed between retries is used. A secret's value never reaches
        # the log.
        try:
            env_rows, secret_rows = self._run_rows()
        except Exception as e:  # noqa: BLE001 - the hub's database, for the group's: the run must not stay "running"
            error = f"could not read the project's variables: {type(e).__name__}: {e}"
            return self._finish(run_id, name, key, status="failed", error=error)
        redact = envvars.Redactor(secret_rows)

        def emit(text: str) -> None:
            self.store.append_log(run_id, text)
            self.bus.publish({"type": "log", "run_id": run_id, "node": name, "text": text})

        def on_log(text: str) -> None:
            """exuvia's own lines: short, and never capped (some come after the node's output is closed)."""
            emit(redact(text) or "")

        # The node's output is capped (EXUVIA_MAX_LOG_KB), so the store and the
        # UI get the same bounded text; redacted first, so a cut never keeps
        # part of a secret.
        capped = CappedLog(emit)

        def node_log(text: str) -> None:
            capped(redact(text) or "")

        for r in env_rows:
            if not r["readable"]:
                on_log(f"exuvia: the secret {r['name']} is not set for this run: {r['problem']}.\n")

        req = ExecRequest(
            run_id=run_id,
            node=name,
            kind=node.kind,
            path=node.path,
            root=self.project.root,
            out_dir=self._staging(run_id) if node.partition_by else self.project.state_dir / "artifacts" / name,
            inputs=inputs,
            # Only what the node declared: reading anything else is an error,
            # because the output would not be keyed by it.
            params={p: params.get(p) for p in node.params},
            env=envvars.run_env(env_rows),
            partition_by=node.partition_by,
            partitions=have,
            timeout=node.timeout,
            cancelled=lambda: run_id in self._cancelled,
        )
        if node.partition_by and full_refresh:
            on_log("exuvia: full refresh: what this run returns becomes the whole output\n")
        # Executors block (subprocess pipes / HTTP streams); keep them off the loop.
        try:
            try:
                if node.runs_on:
                    res = await asyncio.to_thread(self._on_runner, node, req, node_log)
                else:
                    res = await asyncio.to_thread(self.executor.execute, req, node_log)
            finally:
                capped.close()  # the kept tail, where a traceback lands, before anything exuvia adds
            if node.partition_by and res.ok:
                staged = res.artifact_path if res.kind == "table" else None
                try:
                    fields = await asyncio.to_thread(self._commit_partitions, run_id, name, key, prev, staged, full_refresh)
                except Exception as e:  # noqa: BLE001 - rows that can't be committed, or a write that failed
                    error = redact(f"{type(e).__name__}: {e}") or ""
                    on_log(f"exuvia: the output was not stored: {error}\n")
                    return self._finish(run_id, name, key, status="failed", error=error)
                status = self._finish(run_id, name, key, status="success", **fields)
                await self._published(run_id, res, params)
                return status
        finally:
            if node.partition_by:
                shutil.rmtree(self._staging(run_id), ignore_errors=True)
        res.error = redact(res.error)
        if not res.ok:
            if attempt < attempts and run_id not in self._cancelled and res.error != "cancelled":
                delay = node.retry_delay * 2 ** (attempt - 1)
                on_log(f"\nexuvia: attempt {attempt} of {attempts} failed: {res.error}. Retrying in {delay:g}s.\n\n")
                self.store.update_run(run_id, status="queued")
                self._emit_run(run_id)
                return RETRY
            return self._finish(run_id, name, key, status="failed", error=res.error)
        if node.key:
            try:
                keyed = await asyncio.to_thread(self._enforce_key, run_id, name, res.kind, res.artifact_path)
            except KeyViolation as e:  # the same rows would break it again: no retry
                error = redact(f"KeyViolation: {e}") or ""
                on_log(f"exuvia: the output was not stored: {error}\n")
                return self._finish(run_id, name, key, status="failed", error=error)
            if keyed:
                res.artifact_path, res.artifact_id, res.rows = keyed
        rel = self._rel(res.artifact_path)
        await asyncio.to_thread(self._upload, rel)
        status = self._finish(
            run_id,
            name,
            key,
            status="success",
            artifact_id=res.artifact_id,
            artifact_path=rel,
            kind=res.kind,
            rows=res.rows,
            schema=res.schema,
        )
        await self._published(run_id, res, params)
        return status

    async def _published(self, run_id: str, res: ExecResult, params: dict[str, Any]) -> None:
        """What a node published, now that its run succeeded: its posts are
        kept (timeline.py) and its emails sent (mail.send_run)."""
        if res.posts:
            await asyncio.to_thread(timeline.record, self, run_id, res.posts, params)
        if res.emails:
            await asyncio.to_thread(mail.send_run, self, run_id, res.emails, params)

    def _on_runner(self, node: Node, req: ExecRequest, on_log: Callable[[str], None]) -> ExecResult:
        """Hand a runs_on node's run to a runner (runners.py) and wait for it."""
        if self.runners is None:
            return ExecResult(
                ok=False,
                error=f"{node.name} runs on a runner labelled {node.runs_on}: only a served project "
                "(exuvia serve, exuvia hub) can hand it to one",
            )
        files = runners_mod.run_files(self.project.root, node.path, node.helpers)
        return self.runners.execute(self.project_id, node.runs_on or "", req, files, on_log)

    def cancel(self, run_id: str) -> bool:
        """Stop a run that has not finished. A queued one (waiting for its
        upstream nodes, the node's lock or a free slot) ends at once, an
        attempt in progress is killed, a wait to retry is cut short. Either
        way it is not tried again, and it ends failed with the error
        ``cancelled``. False when it is not a run still going here. Safe to
        call from any thread."""
        # Marked first: the killed attempt must not find itself retryable.
        self._cancelled.add(run_id)
        waiting = self._retry_waits.get(run_id)
        if waiting is not None:
            loop, wake = waiting
            loop.call_soon_threadsafe(wake.set)
            return True
        entry = self._run_tasks.get(run_id)
        if entry is not None:
            loop, task = entry
            loop.call_soon_threadsafe(self._cancel_on_loop, run_id, task)
            return True
        if self.executor.cancel(run_id) or (self.runners is not None and self.runners.cancel(run_id)):
            return True
        self._cancelled.discard(run_id)
        return False

    def _cancel_on_loop(self, run_id: str, task: asyncio.Task[str]) -> None:
        """The rest of ``cancel``, on the run's own loop, where whether it is
        executing cannot change underneath: an attempt in progress is the
        executor's to stop (the task must not be cancelled while a thread
        runs it), anything else is the task's."""
        if task.done():
            return
        waiting = self._retry_waits.get(run_id)
        if waiting is not None:
            waiting[1].set()
        elif run_id in self._executing:
            # Before its process starts, the executor sees it in _cancelled
            # (ExecRequest.cancelled) and does not start it.
            threading.Thread(target=self.executor.cancel, args=(run_id,), daemon=True).start()
        else:
            task.cancel()

    # -- backfill ------------------------------------------------------------
    def backfill(
        self,
        param: str,
        *,
        values: list[Any] | None = None,
        start: str | None = None,
        end: str | None = None,
        weekdays: bool = True,
        targets: list[str] | None = None,
        params: dict[str, Any] | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """``start_backfill`` with the values given either as a list or, for
        a date parameter, as an inclusive range (``weekdays``: Monday to
        Friday only). What ``POST /backfill``, ``exuvia backfill`` and the
        agent's ``backfill`` tool call. Raises ValueError, KeyError, and
        RuntimeError while another backfill runs."""
        if values is None:
            if not start or not end:
                raise ValueError("give `values`, or `start` and `end`")
            values = date_range(start, end, weekdays)
        if not values:
            raise ValueError("nothing to backfill in that range")
        if len(values) > BACKFILL_MAX:
            raise ValueError(f"at most {BACKFILL_MAX} values per backfill")
        return self.start_backfill(param, values, targets=targets, params=params, force=force)

    def backfill_status(self) -> dict[str, Any] | None:
        if self._backfill is None:
            return None
        return {k: v for k, v in self._backfill.items() if k != "cancel"}

    def start_backfill(
        self,
        param: str,
        values: list[Any],
        *,
        targets: list[str] | None = None,
        params: dict[str, Any] | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Replay the graph once per value of ``param`` (e.g. a range of
        ``as_of`` dates), one value at a time, in the order given. Values that
        already have fresh outputs are cache hits unless ``force``."""
        if self._backfill and self._backfill["state"] == "running":
            raise RuntimeError("a backfill is already running")
        if param not in self.project.params:
            raise ValueError(f"unknown parameter `{param}`")
        base = dict(params or {})
        resolved = list(dict.fromkeys(self.resolve_params({**base, param: v})[param] for v in values))
        if not resolved:
            raise ValueError("no values to backfill")
        unknown = [t for t in targets or [] if t not in self.graph.nodes]
        if unknown:
            raise KeyError(f"unknown node(s): {', '.join(unknown)}")
        self._backfill = {
            "id": uuid.uuid4().hex[:8],
            "param": param,
            "values": resolved,
            "done": 0,
            "failed": [],
            "current": None,
            "state": "running",
            "error": None,
            "started_at": time.time(),
            "finished_at": None,
        }
        self.spawn(self._run_backfill(param, resolved, targets, base, force))
        self.bus.publish({"type": "backfill", "backfill": self.backfill_status()})
        return self.backfill_status() or {}

    def cancel_backfill(self) -> bool:
        if self._backfill and self._backfill["state"] == "running":
            self._backfill["cancel"] = True
            return True
        return False

    async def _run_backfill(
        self, param: str, values: list[Any], targets: list[str] | None, base: dict[str, Any], force: bool
    ) -> None:
        bf = self._backfill
        assert bf is not None
        try:
            for value in values:
                if bf.get("cancel"):
                    bf["state"] = "cancelled"
                    break
                bf["current"] = value
                self.bus.publish({"type": "backfill", "backfill": self.backfill_status()})
                names = [n for n in (targets or list(self.graph.nodes)) if n in self.graph.nodes]
                finals = await self.run(
                    names,
                    params={**base, param: value},
                    force=set(names) if force else None,
                    trigger="backfill",
                    cascade=False,
                )
                if any(r and r["status"] in ("failed", "skipped") for r in finals.values()):
                    bf["failed"].append(value)
                bf["done"] += 1
            else:
                bf["state"] = "done"
        except Exception as e:  # noqa: BLE001 - a bad value or a vanished node must not kill the server
            bf["state"], bf["error"] = "failed", f"{type(e).__name__}: {e}"
        finally:
            bf["current"] = None
            bf["finished_at"] = time.time()
            self.bus.publish({"type": "backfill", "backfill": self.backfill_status()})
            self.bus.publish({"type": "graph"})

    # -- scheduling --------------------------------------------------------
    async def _schedule_loop(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception as e:  # noqa: BLE001 - never let the scheduler die
                print(f"[exuvia] scheduler error: {e}", file=sys.stderr)
            await asyncio.sleep(5)

    async def tick(self, now: float | None = None) -> list[str]:
        """Start every scheduled node that is due; returns their names.

        Idempotent and restart-safe: the last fire time is persisted, so an
        external caller can tick as often or as rarely as it likes. Fires
        missed while the host was asleep are coalesced into one catch-up run,
        for the latest missed slot. A newly seen (or changed) schedule starts
        counting from now rather than firing immediately; paused schedules
        skip their backlog.

        A scheduled run uses the default parameters, except that a ``date``
        parameter defaulting to ``today`` gets the date of the cron slot the
        run is for, in the project timezone: a run that starts late, or a
        catch-up run after a weekend asleep, still computes the day it was
        due for. A fire that comes while the node is running waits until the
        run ends (``overlap="queue"``, at most one waits) or is dropped
        (``overlap="skip"``).

        Every change to a schedule's clock is announced on the bus, so the
        change counter moves and a host that persists on change saves it.
        """
        now = time.time() if now is None else now
        self.graph = self.project.load()
        paused = self.store.paused()
        states = self.store.schedule_states()
        running = {name for name, _ in self._inflight}
        due: list[str] = []
        clock_moved = False
        for node in self.graph.nodes.values():
            if not node.schedule or node.parse_error:
                continue
            st = states.get(node.name)
            if st is None or st["cron"] != node.schedule:
                self.store.set_schedule_state(node.name, node.schedule, now)
                clock_moved = True
                continue
            nxt = self._next_fire(node.schedule, st["last_fired"])
            if nxt > now:
                continue
            if node.name in running and node.name not in paused and node.overlap == "queue":
                continue  # still due at the next tick, once the run has ended
            self.store.set_schedule_state(node.name, node.schedule, now)
            clock_moved = True
            if node.name in paused:
                continue
            if node.name in running:
                print(f"[exuvia] {node.name}: scheduled run skipped, the last one is still running", file=sys.stderr)
                continue
            due.append(node.name)
            slot = max(nxt, self._prev_fire(node.schedule, now))
            # The clock started it, not whoever called /api/schedule/tick.
            self.spawn(
                self.run([node.name], params=self._slot_params(slot), force={node.name}, trigger="schedule"),
                context=Context(),
            )
        if clock_moved:
            self.bus.publish({"type": "graph"})
        return due

    def schedule(self, upcoming: int = 5, now: float | None = None) -> dict[str, Any]:
        """The project's schedule at a glance: every node with a cron, soonest
        first, with its next ``upcoming`` fire times (none while paused or
        broken), its last scheduled run, and the nodes a new output from it
        cascades to; and the live nodes, which run when a view that depends
        on them is opened rather than on a clock. Times are Unix seconds;
        ``timezone`` is the clock the crons are read on (null: the host's)."""
        now = time.time() if now is None else now
        g = self.graph
        paused = self.store.paused()
        states = self.store.schedule_states()
        status = self.status()
        nodes: list[dict[str, Any]] = []
        for node in g.nodes.values():
            if not node.schedule:
                continue
            times: list[float] = []
            if not node.parse_error and node.name not in paused:
                st = states.get(node.name)
                # Before a tick has started its clock, it fires from now on.
                t = self._next_fire(node.schedule, st["last_fired"] if st and st["cron"] == node.schedule else now)
                for _ in range(upcoming):
                    times.append(t)
                    t = self._next_fire(node.schedule, t)
            nodes.append({
                "name": node.name,
                "cron": node.schedule,
                "source": node.schedule_source,
                "paused": node.name in paused,
                "overlap": node.overlap,
                "next": times[0] if times else None,
                "upcoming": times,
                "last": self.store.last_by_trigger(node.name, "schedule"),
                "cascades": sorted(self._cascade_set([node.name])),
                "state": status.get(node.name, {}).get("state"),
                "parse_error": node.parse_error,
            })
        nodes.sort(key=lambda n: (n["next"] is None, n["next"] or 0, n["name"]))
        live = []
        for node in g.nodes.values():
            if node.live is None:
                continue
            views = sorted(v.name for v in g.views.values() if node.name in self._view_live(v))
            live.append({
                "name": node.name,
                "live": node.live,
                "views": views,
                "last": self.store.last_by_trigger(node.name, "live"),
                "state": status.get(node.name, {}).get("state"),
            })
        return {
            "timezone": self.project.config.get("timezone"),
            "scheduler": SCHEDULER,
            "nodes": nodes,
            "live": sorted(live, key=lambda n: n["name"]),
        }

    def next_fire_at(self, now: float | None = None) -> float | None:
        """When the next ``tick`` has work to do (None: nothing is scheduled).
        Lets an external scheduler sleep until then instead of polling. A
        fire queued behind a run still in progress is asked about again in
        QUEUED_RECHECK_S, not "now", so the host does not tick in a loop."""
        now = time.time() if now is None else now
        paused = self.store.paused()
        states = self.store.schedule_states()
        running = {name for name, _ in self._inflight}
        times: list[float] = []
        for node in self.graph.nodes.values():
            if not node.schedule or node.parse_error or node.name in paused:
                continue
            st = states.get(node.name)
            if st is None or st["cron"] != node.schedule:
                times.append(now)  # a tick has to see it once to start its clock
            else:
                nxt = self._next_fire(node.schedule, st["last_fired"])
                if nxt <= now and node.name in running and node.overlap == "queue":
                    nxt = now + QUEUED_RECHECK_S
                times.append(nxt)
        return min(times) if times else None

    def _local(self, ts: float) -> datetime:
        """``ts`` on the project's clock (its timezone, else the host's). From UTC,
        as a naive local time near the epoch is an OSError on Windows."""
        tz = self.project.tz
        return datetime.fromtimestamp(ts, tz) if tz else datetime.fromtimestamp(ts, timezone.utc).astimezone()

    def _next_fire(self, cron: str, after: float) -> float:
        return croniter(cron, self._local(after)).get_next(datetime).timestamp()

    def _prev_fire(self, cron: str, before: float) -> float:
        return croniter(cron, self._local(before)).get_prev(datetime).timestamp()

    def _slot_params(self, slot: float) -> dict[str, Any]:
        """The parameters a run for the cron slot at ``slot`` overrides: each
        ``date`` parameter whose default is ``today`` gets the slot's date."""
        day = self._local(slot).date().isoformat()
        return {
            name: day
            for name, spec in self.project.params.items()
            if spec.get("type") == "date" and str(spec.get("default") or "").strip().lower() == "today"
        }

    def set_paused(self, name: str, paused: bool) -> None:
        self.store.set_paused(name, paused)
        self.bus.publish({"type": "graph"})

    def set_schedule(self, name: str, cron: str | None) -> None:
        """Set a node's schedule from outside its code (stored in
        ``exuvia.json``). ``""`` turns scheduling off for the node; ``None``
        drops the override and falls back to the schedule in the node file."""
        node = self.graph.nodes.get(name)
        if cron and node is not None and node.push:
            raise ValueError(
                f"{name} is a push node: its output arrives when it is pushed. "
                "Schedule the script that pushes it on the machine that has the data."
            )
        if cron:
            _validate_cron(cron)

        def mutate(cfg: dict[str, Any]) -> None:
            schedules = cfg.get("schedules") if isinstance(cfg.get("schedules"), dict) else {}
            if cron is None:
                schedules.pop(name, None)
            else:
                schedules[name] = cron
            if schedules:
                cfg["schedules"] = schedules
            else:
                cfg.pop("schedules", None)

        with self.editing():
            self.project.update_config(mutate)
            self.reload()

    # -- data access -------------------------------------------------------
    def _output_run(self, name: str, params: dict[str, Any] | None, run_id: str | None) -> dict[str, Any] | None:
        """The successful run whose output is ``name``'s current one for a
        parameter set, or the run ``run_id`` when it is a success of ``name``."""
        if run_id:
            ls = self.store.run(run_id)
            return ls if ls is not None and ls["node"] == name and ls["status"] == "success" else None
        if name in self.graph.nodes:
            return self.store.last_success(name, self.node_params(name, self.resolve_params(params))[1])
        return None

    def _partitioned_read(
        self, ls: dict[str, Any], partitions: tuple[str | None, str | None] | None
    ) -> tuple[Any, Any, int, dict[str, Any]] | None:
        """For a partitioned run: (connection, relation over its files, total
        rows, meta), keeping only the partitions in ``partitions`` (lo, hi)
        when given. The relation is None for an empty output. None for a run
        that isn't partitioned."""
        if not self.is_partitioned(ls):
            return None
        lo, hi = partitions or (None, None)
        files = self.manifest_files(ls, lo, hi)
        meta: dict[str, Any] = {"partition_by": ls.get("partition_by")}
        con = outputs.reader()
        if partitions is None:
            total = int(ls.get("rows") or 0)
            keep = None
        else:
            keep = [p for f in files for p in f["partitions"] if in_range(p, lo, hi)]
            parts = self.store.manifest(ls["node"], ls.get("params_key") or "", ls.get("version"))[0]
            total = sum(parts[p][1] for p in keep if p in parts)
            meta["partitions"] = [lo, hi]
        if not files:
            every = self.manifest_files(ls) if partitions is not None else []
            if not every:
                return con, None, total, meta
            # No partition in the range: no rows, but the output's columns.
            return con, con.read_parquet([self._local_file(f["file"]) for f in every], union_by_name=True).limit(0), total, meta
        rel = con.read_parquet([self._local_file(f["file"]) for f in files], union_by_name=True)
        if keep is not None:
            column = '"' + str(ls.get("partition_by")).replace('"', '""') + '"'
            con.execute("create or replace temp table __keep (v varchar)")
            con.executemany("insert into __keep values (?)", [(p,) for p in keep])
            rel = rel.filter(f"cast({column} as varchar) in (select v from __keep)")
        return con, rel, total, meta

    def preview(
        self,
        name: str,
        limit: int = 200,
        offset: int = 0,
        params: dict[str, Any] | None = None,
        run_id: str | None = None,
        part: str | None = None,
        partitions: tuple[str | None, str | None] | None = None,
        raw: bool = False,
    ) -> dict[str, Any]:
        """A node's current output for a parameter set, or the output of one
        specific historical run. ``raw`` leaves a table's rows as DuckDB
        fetched them, for ``outputs.encode_json`` (FastJSON) to write. For a node with several outputs, ``part``
        picks one; without it the answer lists them (``parts``). For a
        partitioned output, ``partitions`` (lo, hi) keeps only those
        partitions, reading only the files that hold them.
        Raises KeyError for a ``part`` the output does not have."""
        ls = self._output_run(name, params, run_id)
        if ls is None:
            return {"kind": None, "rows": [], "columns": [], "total": 0}
        meta = {"run_id": ls["id"], "run_params": ls.get("params") or {}, "finished_at": ls.get("finished_at")}
        kind = ls["kind"]
        total = ls.get("rows")
        read = self._partitioned_read(ls, partitions)
        if read is not None:
            if part is not None:
                raise KeyError(f"{name} has a single output, not several: leave out part")
            con, rel, total, extra = read
            if rel is None:
                return {"kind": "table", "columns": [], "rows": [], "total": total, **meta, **extra}
            rel = rel.limit(int(limit), int(offset))
            return {
                "kind": "table",
                "columns": [{"name": c, "type": str(t)} for c, t in zip(rel.columns, rel.types, strict=True)],
                "rows": rel.fetchall() if raw else jsonable([list(r) for r in rel.fetchall()]),
                "total": total,
                **meta,
                **extra,
            }
        if kind == "multi":
            parts = output_parts(ls.get("schema"))
            meta["parts"] = parts
            if part is None:
                return {"kind": "multi", **meta}
            found = self.part_file(ls, part)
            if found is None:
                raise KeyError(f"{name} has no output {part!r} (it has {', '.join(p['name'] for p in parts)})")
            path, kind = str(found[0]), found[1]
            meta["part"] = part
            total = next((p["rows"] for p in parts if p["name"] == part), None)
        elif part is not None:
            raise KeyError(f"{name} has a single output, not several: leave out part")
        elif kind not in ("table", "json"):
            return {"kind": "none", "value": None, **meta}  # incl. a retired pickle output: never read
        else:
            path = self.artifact_path(ls)
        if kind == "table":
            con = outputs.reader()
            rel = con.sql(f"select * from read_parquet(?) limit {int(limit)} offset {int(offset)}", params=[path])
            cols = rel.columns
            rows = rel.fetchall()
            return {
                "kind": "table",
                "columns": [{"name": c, "type": str(t)} for c, t in zip(cols, rel.types, strict=True)],
                "rows": rows if raw else jsonable([list(r) for r in rows]),
                "total": total,
                **meta,
            }
        if kind == "json":
            # finite(): an output stored before NaN became null when written
            return {"kind": "json", "value": finite(json.loads(Path(path or "").read_text(encoding="utf-8"))), **meta}
        return {"kind": "none", "value": None, **meta}

    def preview_arrow(
        self,
        name: str,
        limit: int | None = None,
        offset: int = 0,
        params: dict[str, Any] | None = None,
        run_id: str | None = None,
        part: str | None = None,
        partitions: tuple[str | None, str | None] | None = None,
    ) -> ArrowStream | None:
        """The table ``preview`` would answer with, as an Arrow stream: every
        row unless ``limit`` is given. None when there is no table output
        (``preview`` then answers, or says what is wrong with ``part``)."""
        ls = self._output_run(name, params, run_id)
        if ls is None:
            return None
        total = ls.get("rows")
        extra: dict[str, Any] = {}
        read = self._partitioned_read(ls, partitions)
        if read is not None:
            con, rel, total, extra = read
            if rel is None or part is not None:
                return None  # nothing to stream: preview answers
            if limit is not None or offset:
                rel = rel.limit(_ALL_ROWS if limit is None else int(limit), int(offset))
            meta = {
                "kind": "table", "total": total, "run_id": ls["id"], "run_params": ls.get("params") or {},
                "finished_at": ls.get("finished_at"), **extra,
            }
            return ArrowStream(rel, meta, owner=con)
        if ls["kind"] == "multi" and part is not None:
            found = self.part_file(ls, part)
            if found is None or found[1] != "table":
                return None
            path = str(found[0])
            total = next((p["rows"] for p in output_parts(ls.get("schema")) if p["name"] == part), None)
            extra["part"] = part
        elif ls["kind"] == "table" and part is None:
            path = self.artifact_path(ls)
        else:
            return None
        con = outputs.reader()
        rel = con.sql("select * from read_parquet(?)", params=[path])
        if limit is not None or offset:
            rel = rel.limit(_ALL_ROWS if limit is None else int(limit), int(offset))
        meta = {
            "kind": "table",
            "total": total,
            "run_id": ls["id"],
            "run_params": ls.get("params") or {},
            "finished_at": ls.get("finished_at"),
            **extra,
        }
        return ArrowStream(rel, meta, owner=con)

    def table_stats(
        self,
        name: str,
        params: dict[str, Any] | None = None,
        run_id: str | None = None,
        part: str | None = None,
    ) -> dict[str, Any] | None:
        """What a table output's Parquet footers say (tablestats.py): its
        rows, row groups, sizes and compression, and each column's type (as
        SQL has it), nulls, min and max. Reads no rows. None when the output
        (or ``part``) is not a table. Blocking: call it off the event loop."""
        ls = self._output_run(name, params, run_id)
        if ls is None:
            return None
        if ls["kind"] == "multi" and part is not None:
            found = self.part_file(ls, part)
            if found is None or found[1] != "table":
                return None
            files = [str(found[0])]
        elif part is None and (ls["kind"] == "table" or self.is_partitioned(ls)):
            files = self.table_files(ls)
        else:
            return None
        if not files:
            return None
        from .tablestats import parquet_stats

        out = parquet_stats(files)
        by_name = out.pop("columns")
        # The types the Data tab and SQL show (DuckDB's), from the footers too.
        con = outputs.reader()
        try:
            rel = con.read_parquet(files, union_by_name=True).limit(0)
            out["columns"] = [
                {"name": c, "type": str(t), **by_name.get(c, {})} for c, t in zip(rel.columns, rel.types, strict=True)
            ]
        finally:
            con.close()
        return {"kind": "table", "run_id": ls["id"], "finished_at": ls.get("finished_at"), **out}

    def artifact_file(self, node: str, artifact_id: str, part: str | None = None) -> tuple[Path, str] | None:
        """The stored file of one of ``node``'s outputs and its kind (``table``,
        ``json`` or ``multi``), fetched from the remote artifact store first
        when this process does not have it. With ``part``, that part of an
        output with several (kind ``table`` or ``json``). None when no
        successful run produced it. Blocking: call it off the event loop."""
        run = self.store.run_with_artifact(node, artifact_id)
        if run is not None and part is not None:
            return self.part_file(run, part)
        if run is None or self.is_partitioned(run):
            # One chunk of a partitioned output (a partitioned output's own
            # id names no single file: GET /nodes/{node}/partitions lists them).
            rel = self.store.chunk(node, f"{artifact_id}.parquet") if part is None else None
            if rel is None:
                return None
            local = Path(self._local_file(rel))
            return (local, "table") if local.is_file() else None
        if run["kind"] not in ("table", "json", "multi"):
            return None
        path = self.artifact_path(run)
        if not path or not Path(path).is_file():
            return None
        return Path(path), run["kind"]

    def partitions_of(self, name: str, params: dict[str, Any] | None = None, run_id: str | None = None) -> dict[str, Any] | None:
        """A partitioned output's manifest: its partitions (value, digest,
        rows) and the chunk files that hold them. None when ``name``'s output
        for these parameters (or run ``run_id``) is not a partitioned one."""
        ls = self._output_run(name, params, run_id)
        if not self.is_partitioned(ls):
            return None
        assert ls is not None
        parts, files = self.store.manifest(name, ls.get("params_key") or "", ls.get("version"))
        files = prune(files, None, None)  # in partition order
        return {
            "node": name,
            "partition_by": ls.get("partition_by"),
            "artifact_id": ls["artifact_id"],
            "version": ls.get("version"),
            "run_id": ls["id"],
            "run_params": ls.get("params") or {},
            "rows": ls.get("rows"),
            "partitions": [{"value": v, "digest": parts[v][0], "rows": parts[v][1]} for v in sort_values(parts)],
            "files": [
                {"artifact_id": Path(f["file"]).stem, "partitions": sort_values(f["partitions"]), "rows": f["rows"]}
                for f in files
            ],
        }

    def history(self, name: str) -> list[dict[str, Any]]:
        """Every parameter set ``name`` has an output for, newest first."""
        node = self.graph.nodes.get(name)
        return [
            {
                "run_id": r["id"],
                "run_params": r.get("params") or {},
                "params_key": r["params_key"],
                "artifact_id": r["artifact_id"],
                "kind": r["kind"],
                "rows": r["rows"],
                "trigger": r["trigger"],
                "finished_at": r["finished_at"],
                "code_hash": r["code_hash"],
                "code_current": bool(node and r["code_hash"] == node.code_hash),
            }
            for r in self.store.history(name)
        ]

    def _outputs_db(self, params: dict[str, Any] | None, only: list[str] | None = None) -> Any:
        """outputs.outputs_db for this project: the locked DuckDB sandbox
        with every table output (or only ``only``'s) as a view."""
        return outputs.outputs_db(self, params, only)

    def sql_tables(self, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """``sqlcatalog.tables`` of the outputs ``query`` reads for
        ``params``: what the SQL editors complete. Kept until the next
        change the event bus counts (a run, an edit), as the editors ask
        again each time they start completing."""
        key = (self.bus.version, json.dumps(self.resolve_params(params), sort_keys=True, default=str))
        with self._sql_tables_lock:
            if self._sql_tables is not None and self._sql_tables[0] == key:
                return self._sql_tables[1]
        con = self._outputs_db(params)
        try:
            found = sqlcatalog.tables(con)
        finally:
            con.close()
        with self._sql_tables_lock:
            self._sql_tables = (key, found)
        return found

    def add_output_views(
        self, con: Any, params: dict[str, Any] | None, only: list[str] | None = None, catalog: str | None = None
    ) -> list[str]:
        """outputs.add_output_views for this project."""
        return outputs.add_output_views(self, con, params, only, catalog)

    def _view_reads(self, view: str) -> list[str]:
        """The nodes a view may read: those in its manifest's ``reads`` that
        exist. Raises KeyError when there is no such view."""
        v = self.graph.views.get(view)
        if v is None:
            raise KeyError(view)
        return [n for n in v.reads if n in self.graph.nodes]

    def view_node(self, view: str, node: str) -> None:
        """Raise KeyError for a missing view, PermissionError when ``node`` is
        not one the view declares in ``reads``."""
        if node not in self._view_reads(view):
            raise PermissionError(f"view {view} does not read {node} (add it to reads in view.json)")

    def view_query(self, view: str, sql: str, limit: int = 500, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """``query`` for a view: only the nodes in its ``reads`` exist."""
        return outputs.query_json(self._outputs_db(params, only=self._view_reads(view)), sql, limit)

    def view_query_arrow(
        self, view: str, sql: str, limit: int | None = None, params: dict[str, Any] | None = None
    ) -> ArrowStream:
        return outputs.query_arrow(self._outputs_db(params, only=self._view_reads(view)), sql, limit)

    def post_query(self, post_id: str, sql: str, limit: int = 500) -> dict[str, Any]:
        """``view_query`` for a timeline post's view: the nodes it reads, each
        at the run the post pinned, and their history up to the post."""
        return outputs.query_json(self._post_db(post_id), sql, limit)

    def post_query_arrow(self, post_id: str, sql: str, limit: int | None = None) -> ArrowStream:
        return outputs.query_arrow(self._post_db(post_id), sql, limit)

    def _post_db(self, post_id: str) -> Any:
        runs, at = timeline.pinned_runs(self, post_id)
        snap = timeline.view_snapshot(self, post_id)
        reads = [n for n in snap["reads"] if n in self.graph.nodes]
        return outputs.outputs_db(self, snap["params"], only=reads, pinned=runs, until=at)

    def query(
        self, sql: str, limit: int = 500, params: dict[str, Any] | None = None, offset: int = 0, raw: bool = False
    ) -> dict[str, Any]:
        """Ad-hoc DuckDB SQL over node outputs (the views of ``_outputs_db``):
        ``limit`` rows of the result from row ``offset`` on (``raw``: see
        ``outputs.query_json``)."""
        return outputs.query_json(self._outputs_db(params), sql, limit, offset, raw=raw, explain=self._no_table(params))

    def query_arrow(
        self, sql: str, limit: int | None = None, params: dict[str, Any] | None = None, offset: int = 0
    ) -> ArrowStream:
        """``query`` as an Arrow stream: every row unless ``limit`` is given."""
        return outputs.query_arrow(self._outputs_db(params), sql, limit, offset, explain=self._no_table(params))

    def _no_table(self, params: dict[str, Any] | None) -> outputs.Explain:
        """``outputs.no_table`` for a query over this project's outputs."""
        return lambda name: outputs.no_table(self, name, params)


# The most values one backfill replays.
BACKFILL_MAX = 400


def date_range(start: str, end: str, weekdays: bool) -> list[str]:
    """The dates from ``start`` to ``end`` (YYYY-MM-DD, both included);
    ``weekdays``: Monday to Friday only. Raises ValueError."""
    try:
        d0, d1 = date.fromisoformat(start), date.fromisoformat(end)
    except ValueError as e:
        raise ValueError("start and end must be YYYY-MM-DD dates") from e
    if d1 < d0:
        raise ValueError("end is before start")
    out = []
    cur = d0
    while cur <= d1:
        if not weekdays or cur.weekday() < 5:
            out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


def _view_of(rel: str) -> str | None:
    parts = rel.split("/")
    return parts[1] if len(parts) >= 3 and parts[0] == VIEW_DIR else None


def _node_of(rel: str) -> str | None:
    p = Path(rel)
    if p.parent.as_posix() == "nodes" and p.suffix in NODE_SUFFIXES and not p.name.startswith("_"):
        return p.stem
    return None
