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

Parts of ``Workspace`` live in modules of their own, as mixins it inherits:
code revisions and tags (revisions.py), views (views.py), and where outputs
are stored and how they are read (node_outputs.py).
"""

from __future__ import annotations

import ast
import asyncio
import contextlib
import hashlib
import json
import os
import secrets
import shutil
import sys
import threading
import time
import uuid
import weakref
from contextlib import contextmanager, suppress
from contextvars import Context, copy_context
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Coroutine, Iterator

from croniter import croniter

from . import auth, delegation, envvars, filestamp, folders, limits, mail, run_identity, saved_rows, tables
from .artifacts import artifact_key, artifact_store
from .agentwork import AgentWork
from .events import EventBus
from .presence import Presence
from .run_progress import RunProgressTracker
from . import runners as runners_mod
from .executor import (
    CappedLog, ExecRequest, ExecResult, Executor, LocalExecutor, NoExecutor, RemoteExecutor, make_executor,
)
from .isolation import Pool, Refused
from .pool import WarmPool, kill as kill_proc, node_environ
from .notify import failure_webhook, payload, reports, send
from .node_outputs import NodeOutputsMixin
from .publishing import PublishMixin
from .npm import PACKAGE_JSON, Npm
from .packages import PYPROJECT, Packages, missing_package
from .keys import KeyViolation
from .locks import Lock
from .partitioned import PartitionError, normalize_drop_partitions, sort_values
from .pushing import SchemaViolation, UnreadablePush, save_pushed, validate_push_schema
from .project import (
    Graph, Node, Project, _hash, _validate_cron, check_stage, clean_description, clean_name, clean_tags, coerce_action_args,
    doc_links, doc_name, doc_path, doc_title, same_code,
)
from .sharing import at_least
from . import timeline
from .outputs import invalidate_workspace, lock_outputs, outputs_connection  # noqa: F401 - lock_outputs, outputs_connection: re-exported
from .revisions import _ORIGIN, RevisionsMixin, acting_as
from .runners import Broker
from .store import open_store
from .views import VIEW_STEP_ACTIONS, ViewsMixin, check_view_steps  # noqa: F401 - VIEW_STEP_ACTIONS, check_view_steps: re-exported

MAX_PARALLEL = int(os.environ.get("EXUVIA_MAX_PARALLEL", "4"))
# "internal": a loop in this process evaluates schedules every few seconds.
# "external": something else POSTs /api/schedule/tick (Durable Object alarm,
# k8s CronJob, system cron) — for hosts that sleep or scale to zero.
def scheduler_mode() -> str:
    return os.environ.get("EXUVIA_SCHEDULER", "internal")


SCHEDULER = scheduler_mode()
# How soon an external scheduler should tick again while a fire waits for the
# node's run in progress to end (overlap="queue"; see next_fire_at).
QUEUED_RECHECK_S = 30
# The longest GET /project serves one computed snapshot while no event says
# anything changed (shared_snapshot).
SNAPSHOT_SECONDS = 1.0
# What _execute returns for a failed attempt that will be tried again.
RETRY = "retry"
# Run statuses that leave a node's output good to read: "cached" is a run
# that found its output already current, as good as one that just made it.
OK = ("success", "cached")
# The root files a change on disk reloads the project for, as soon as it is
# made (Workspace._watch_files); the others are seen at the next reload.
WATCHED_ROOT_FILES = frozenset({"README.md", "AGENTS.md", "exuvia.json"})


def _count(n: int, what: str) -> str:
    return f"{n:,} {what}{'' if n == 1 else 's'}"


def params_key(params: dict[str, Any]) -> str:
    """Stable id for a parameter set; empty when there are no parameters."""
    if not params:
        return ""
    canon = json.dumps(params, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canon.encode()).hexdigest()[:12]


class Workspace(RevisionsMixin, ViewsMixin, NodeOutputsMixin, PublishMixin):
    def __init__(
        self, root: str | Path, origin: str = "load", packages_store: Path | None = None, npm_store: Path | None = None,
        pool: WarmPool | None = None, author: tuple[str | None, str | None] = (None, None),
        active_attempts: Any = None, recover_interrupted: bool = True, executor: Executor | None = None,
    ):
        """``origin`` labels code found changed since the last recorded
        revision when the project loads (a template applied, an import, edits
        made while nothing was watching), and ``author`` (name, user id) who
        made it, when someone did (a fork: Hub.fork). ``packages_store`` is where a
        server shared by many projects (a hub) keeps their package installs
        (see packages.py), and ``npm_store`` the modules its views' npm
        packages are made of (npm.py); without them the project keeps its own.
        ``pool`` is the warm runners a hub shares between its projects
        (Hub.pool); without it the project warms its own as it loads.
        ``executor``: where nodes run, when the hub decides (Hub._executor)."""
        # Pooled DuckDB connections are keyed by id(self). Evict any stale entry
        # from a dead Workspace whose memory address was just reused, and retire
        # this instance's entries when it is garbage collected (#960).
        ws_id = id(self)
        invalidate_workspace(ws_id)
        fin = weakref.finalize(self, invalidate_workspace, ws_id, blocking=False)
        fin.atexit = False
        self.project = Project(root)
        # Held while project files are written and reloaded (see editing()).
        self._edit_lock = threading.RLock()
        self.store = open_store(self.project)
        if recover_interrupted:
            skip_ids = active_attempts.active_run_ids(self.project.root.name) if active_attempts is not None else None
            self.store.fail_interrupted(exclude_run_ids=skip_ids)
            self._recover_saved()
        # Encrypts the project's secrets (envvars.py). A malformed
        # EXUVIA_SECRETS_KEY stops the project from loading.
        self.keyring = envvars.Keyring(self.project.state_dir)
        self.env = envvars.Env(self.store, self.keyring)
        # Variables someone asked a person to set (request_secret), by name.
        self._env_requests: dict[str, dict[str, Any]] = {}
        # Changes to a plain variable someone proposed for a person to
        # approve (request_env), by name, and the person's last answer to
        # each, for the next request_env of the same value to report.
        self._env_changes: dict[str, dict[str, Any]] = {}
        self._env_answers: dict[str, dict[str, Any]] = {}
        # Told of each answer a person gives to a request: (kind, name, when it was asked, status, who).
        self.on_answer: Callable[[str, str, float, str, str | None], None] = lambda *answer: None
        # On a hub: the variables the project's group gives it (groups.py),
        # as ``{"group": {id, name}, "rows": [decrypted rows]}``, or None
        # outside a group. Set by Hub.get; read for every run.
        self.inherited_env: Callable[[], dict[str, Any] | None] | None = None
        self.integrations: Any = None
        self.refresh_integrations: Callable[[], None] | None = None
        self.connection: Callable[[str], tuple[str, str] | None] | None = None
        self.resources: Any = None
        self.source_pool: Any = None
        self.turns: Any = None  # turns.Turns: a limit on a connection's queries, over the hub's projects
        # Per-user hooks wired by create_app / Hub.get for delegated schedules
        # (#576) and external-service run identity verification (#577).
        self.user_lookup: Callable[[str], Any] | None = None
        self.user_role: Callable[[Any], str | None] | None = None
        # The role of whoever a request is from (sharing.py), set by a hub that shares projects.
        self.caller_role: Callable[[], str | None] | None = None
        # Why agents may not change an editable table's rows (table_grants.py), set by a hub: its apps' data policies.
        self.table_refusal: Callable[[str], str | None] | None = None
        self.visibility_info: Callable[[str | None], dict[str, Any]] | None = None
        self.run_identity: run_identity.RunIdentityIssuer | None = None
        self.active_attempts: run_identity.ActiveAttemptStore | None = None
        self.project_instance_id: str | None = None
        self._active_attempts_lock = threading.Lock()
        self._active_attempts: dict[str, dict[str, Any]] = {}
        self._batch_locks: dict[str, asyncio.Lock] = {}
        # On a hub: told when the code or its tags change (backup.py's
        # note_saved; Hub.get sets it). Called from any thread.
        self.code_saved: Callable[[], None] | None = None
        self._seal_env_vars()
        self.bus = EventBus()
        # Live per-attempt application progress from exuvia.progress() (progress.py).
        self.progress = RunProgressTracker()
        # Who has the workbench open, on which node (presence.py).
        self.presence = Presence(self.bus.publish)
        # What an outside agent (MCP) is doing here right now (agentwork.py).
        self.agent_work = AgentWork(self.bus.publish)
        # sql_tables' last answer, with the (bus version, params) it is for.
        self._sql_tables: tuple[tuple[int, str], list[dict[str, Any]]] | None = None
        self._sql_tables_lock = threading.Lock()
        # shared_snapshot's last answer: ((bus version, progress version, graph, params key), when, snapshot).
        self._snapshot: tuple[tuple[int, int, int, str], float, dict[str, Any]] | None = None
        self._snapshot_lock = threading.Lock()
        self.graph: Graph = self.project.load()
        self.record_code(origin, author=author[0], author_user=author[1])
        self._node_locks: dict[tuple[str, str], asyncio.Lock] = {}
        # Folders of files (folders.py): one change at a time to each, and one hand at a time
        # on the stored bytes, so none are deleted while an upload of the same file comes to need them.
        self.folder_locks: dict[str, asyncio.Lock] = {}
        self.tables = tables.Publisher(self)  # editable tables (tables.py)
        self.files_lock = threading.Lock()
        self._slots = asyncio.Semaphore(MAX_PARALLEL)
        self._inflight: dict[tuple[str, str], str] = {}  # (node, params_key) -> run_id
        self._cascading: list[frozenset[str]] = []  # what cascades will run, until its runs are in _inflight
        self._publishing = 0  # publishes in progress (publishing.py)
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
        self.executor = executor or make_executor(self.project.root, MAX_PARALLEL, pool)
        # On a hub: the worker pool this project must run in, if any (isolation.py; Hub.get sets it),
        # the executors for it, and the executor each run in progress is on.
        self.isolation: Callable[[bool], Pool | None] | None = None
        self._pool_executors: dict[Pool, RemoteExecutor] = {}
        self._run_executors: dict[str, Executor] = {}
        # Where runs_on nodes go (runners.py): set by the server that serves
        # the project (one broker per hub); None when nothing serves it, and
        # then nothing can hand them to a runner.
        self.runners: Broker | None = None
        self.project_id = ""  # its id on a hub (Hub.get)
        # Set when the project's code is managed outside the hub (locks.py,
        # Hub.get): its code and settings can't be changed, its runs can.
        self.lock: Lock | None = None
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
        # mail.render_access): a hub sets it to a short-lived share link, a
        # single project with any auth (a sign-in proxy, an API token) to a
        # pass (auth.RenderPasses); None: nothing on a server without auth, the
        # API token in a process that is not the server (`exuvia run`).
        self.render_access: Callable[[], tuple[dict[str, str], Callable[[], None]]] | None = None

    # -- lifecycle ---------------------------------------------------------
    async def start(self) -> None:
        self.bus.bind(asyncio.get_running_loop())
        folders.sweep_temps(self, max_age_s=0.0)
        self.tables.start()
        self.executor.start()  # a pool of its own: a shared one is its owner's to start
        self.packages.prebuild()  # install a changed list now, not at the next run
        # Fresh contexts: a change the watcher sees was made by editing files,
        # and a scheduled run was started by the clock, not by whichever
        # request (and signed-in person) happened to load the project.
        self._stop_watching = threading.Event()
        self.spawn(self._watch_files(self._stop_watching), context=Context())
        if artifact_store() is not None:
            self.spawn(self._sync_artifacts(), context=Context())
            self.spawn(self._trim_cache_loop(), context=Context())
        if scheduler_mode() == "internal":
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
        self.tables.stop()
        if self._stop_watching is not None:
            self._stop_watching.set()  # the watch thread checks it every 50 ms
        tasks = list(self._tasks)
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks = []
        self.executor.close()
        for executor in self._pool_executors.values():
            executor.close()
        from . import outputs as _outputs

        _outputs.invalidate_project(self.project.root.name)
        invalidate_workspace(id(self))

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
        self.tables.look()

    _said_polling = False  # _watch_files fell back to polling, and said so (once a process)

    @staticmethod
    def _use_stamp_watcher() -> bool:
        """On Windows, watchfiles' native ReadDirectoryChangesW watcher can close
        an invalid handle (0xc0000008 / STATUS_INVALID_HANDLE) during teardown
        (fatal under Strict Handle Check in sandboxes and debuggers) and holds
        open directory handles while a workspace stops (#799); watchfiles' own
        PollWatcher truncates mtime to whole seconds and misses same-second
        edits. Poll with ``filestamp.stamp`` (100 ns NTFS timestamps, ChangeTime
        and size, no open directory handles) on Windows unless the caller
        explicitly sets ``WATCHFILES_FORCE_POLLING``."""
        return sys.platform == "win32" and not os.environ.get("WATCHFILES_FORCE_POLLING", "").strip()

    @staticmethod
    def _snapshot_watched(dirs: tuple[Path, ...], root: Path) -> tuple[filestamp.Stamp, ...]:
        """Current file stamps under the watched directories and watched root files."""
        skip = frozenset({".git", "__pycache__", "node_modules", ".venv", ".pytest_cache"})
        out: list[filestamp.Stamp] = []
        for base in dirs:
            if not base.is_dir():
                continue
            stack = [base]
            while stack:
                cur = stack.pop()
                try:
                    with os.scandir(cur) as it:
                        for entry in it:
                            if entry.name in skip:
                                continue
                            try:
                                if entry.is_dir(follow_symlinks=False):
                                    stack.append(Path(entry.path))
                                elif entry.is_file(follow_symlinks=False):
                                    out.append(filestamp.stamp(entry.path))
                            except OSError:
                                pass
                except OSError:
                    pass
        for name in WATCHED_ROOT_FILES:
            p = root / name
            try:
                out.append(filestamp.stamp(str(p)))
            except OSError:
                pass
        out.sort()
        return tuple(out)

    async def _watch_files(self, stop: threading.Event) -> None:
        """Reload when a project file changes. The watcher waits in Rust for
        up to 5 seconds at a time, so it runs on a thread of its own: on
        anyio's (``awatch``), every loaded project's watcher would hold one
        of the 40 tokens that every sync route and streamed answer of the
        server shares, and with 40 projects loaded each of those would wait
        for a watcher's 5 seconds to run out."""
        # Helpers count too: an edit in lib/ changes the code hash of every
        # node that imports it.
        # Views too: their files are versioned like node files.
        # Documents too (docs/).
        dirs = (self.project.nodes_dir, self.project.lib_dir, self.project.views_dir, self.project.docs_dir)
        root = self.project.root
        loop = asyncio.get_running_loop()

        if self._use_stamp_watcher():
            done: asyncio.Future[None] = loop.create_future()

            def ended_stamp(error: BaseException | None) -> None:
                if done.done():
                    return
                if error is None:
                    done.set_result(None)
                else:
                    done.set_exception(error)

            def run_stamp() -> None:
                error: BaseException | None = None
                try:
                    prev = self._snapshot_watched(dirs, root)
                    while not stop.wait(0.2):
                        cur = self._snapshot_watched(dirs, root)
                        if cur != prev:
                            prev = cur
                            self.reload()
                except BaseException as e:  # noqa: BLE001 - handed to the task that awaits it
                    error = e
                with suppress(RuntimeError):  # the loop closed first
                    loop.call_soon_threadsafe(ended_stamp, error)

            threading.Thread(target=run_stamp, daemon=True, name=f"exuvia-watch-{root.name}").start()
            try:
                await asyncio.shield(done)
            except asyncio.CancelledError:
                stop.set()
                await done
                raise
            return

        from watchfiles import Change, watch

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
        """True while any node is queued/running, a publish or a backfill is in progress, or a table's edits are about to be published."""
        return bool(self._inflight) or self.tables.pending or self._publishing > 0 or bool(self._backfill and self._backfill["state"] == "running")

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
        if self.refresh_integrations is not None:
            self.refresh_integrations()
        own = self._env_rows()
        inherited = self._inherited()
        above = inherited["rows"] if inherited else []  # integrations, the group's, then the hub's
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
        out = []
        for r, v in zip(inherited["rows"], envvars.public(inherited["rows"]), strict=True):
            if r["source"] == "group":
                out.append({**v, "source": "group", "group": group, "overridden": v["name"] in closer})
            else:
                if r.get("restricted"):
                    v["restricted"] = True
                if r.get("integration"):
                    v["integration"] = r["integration"]
                if r.get("expired"):
                    v["expired"] = True
                out.append({**v, "source": "hub", "overridden": v["name"] in closer})
            closer.add(r["name"])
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
            "changes": self._pending_env_changes(),
            "group": group, "inherited": inherited,
        }

    def _pending_env_changes(self) -> list[dict[str, Any]]:
        """The proposed changes still waiting (request_env), each with the
        variable's value now (``current``, None when it is not set, and
        ``source`` when it comes from the group or the hub). One whose
        variable got the proposed value meanwhile, or became a secret, no
        longer waits."""
        have = {v["name"]: v for v in self.effective_env()}
        out = []
        for name, c in list(self._env_changes.items()):
            now = have.get(name)
            if now is not None and (now["secret"] or now.get("locked") or now["value"] == c["value"]):
                self._env_changes.pop(name, None)
                continue
            row = {**c, "current": now["value"] if now is not None else None}
            if now is not None and now["source"] != "project":
                row["source"] = now["source"]
            out.append(row)
        return out

    def set_env_var(
        self, name: str, value: str | None, secret: bool, *, locked: bool | None = None
    ) -> list[dict[str, Any]]:
        """Add or change a variable (``envvars.Env.set``)."""
        self.env.set(name, value, secret, auth.current_id(), locked=locked)
        self._answered("secret", self._env_requests.pop(name, None), "set")
        if secret or locked:
            self._env_changes.pop(name, None)
            self._env_answers.pop(name, None)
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
        return {"status": "requested", **{k: self._env_requests[name][k] for k in ("name", "reason", "at")}}

    def dismiss_env_request(self, name: str) -> None:
        waiting = self._env_requests.pop(name, None)
        if waiting is not None:
            self._answered("secret", waiting, "declined")
            self.bus.publish({"type": "env"})

    def _answered(self, kind: str, request: dict[str, Any] | None, status: str) -> None:
        if request is not None:
            self.on_answer(kind, request["name"], request["at"], status, auth.current_id())

    def propose_env_change(self, name: str, value: str, reason: str, origin: str) -> dict[str, Any]:
        """Someone (the agent, an MCP client) proposes a new value for a
        plain variable, for a person to approve in the workbench: nothing
        changes until they do (approve_env_change). Answers with ``status``:
        ``set`` (it already has that value), ``approved`` or ``declined``
        (the person's answer to this same value, reported once), or
        ``pending`` (it waits, with the value now as ``current``). Waits in
        memory, like a request to set a secret. A secret, a locked variable,
        or a variable that becomes one, is refused."""
        envvars.check_name(name)
        value = envvars.normalize(envvars.check_value(value))
        if not value:
            raise envvars.EnvError("Give the value to propose; removing a variable is the user's to do.")
        reason = " ".join((reason or "").split())[:300]
        have = next((v for v in self.effective_env() if v["name"] == name), None)
        if have is not None and have["secret"]:
            raise envvars.EnvError(
                f"{name} is a secret: request_env is for plain settings, whose value is shown. "
                "For a secret, call request_secret."
            )
        if have is not None and have.get("locked"):
            raise envvars.EnvError(
                f"{name} does not allow agent change requests: a person has to change it by hand "
                "on the workbench's Settings page, under Environment."
            )
        current = have["value"] if have is not None else None
        out: dict[str, Any] = {"name": name, "value": value, "current": current}
        if have is not None and have["source"] != "project":
            out["source"] = have["source"]
        answer = self._env_answers.get(name)
        if answer is not None and answer["value"] == value:
            self._env_answers.pop(name, None)
            if answer["status"] == "declined" or current == value:
                self._env_changes.pop(name, None)
                return {**out, "status": answer["status"], **({"by": answer["by"]} if answer.get("by") else {})}
        if current == value:
            self._env_changes.pop(name, None)
            return {**out, "status": "set"}
        waiting = self._env_changes.get(name)
        if waiting is None and len(self._env_changes) >= envvars.MAX_VARIABLES:
            raise envvars.EnvError("Too many variable changes are already waiting for the user.")
        if waiting is None or waiting["value"] != value or waiting["reason"] != reason:
            self._env_changes[name] = {"name": name, "value": value, "reason": reason, "origin": origin, "at": time.time()}
            self._env_answers.pop(name, None)
            self.bus.publish({"type": "env"})
        return {**out, "status": "pending", "reason": reason, "at": self._env_changes[name]["at"]}

    def approve_env_change(self, name: str, value: str) -> None:
        """A person approves the proposed change to ``name``: it is set,
        plain, to the proposed value. ``value`` is the one they were shown;
        if the proposal changed since, nothing is set (KeyError when there
        is none, EnvError when it differs)."""
        waiting = self._env_changes.get(name)
        if waiting is None:
            raise KeyError(name)
        if waiting["value"] != value:
            raise envvars.EnvError(f"The proposed value for {name} changed: look at it again before you approve.")
        have = next((v for v in self.effective_env() if v["name"] == name), None)
        if have is not None and have["secret"]:
            self._env_changes.pop(name, None)
            raise envvars.EnvError(f"{name} is a secret now: change it in the list instead.")
        if have is not None and have.get("locked"):
            self._env_changes.pop(name, None)
            raise envvars.EnvError(f"{name} is locked against agent requests now: change it in the list instead.")
        self.env.set(name, value, False, auth.current_id())
        self._env_changes.pop(name, None)
        self._answered("secret", self._env_requests.pop(name, None), "set")
        self._answered("env", waiting, "approved")
        self._env_answers[name] = {"status": "approved", "value": value, "by": auth.current_id(), "at": time.time()}
        self.bus.publish({"type": "env"})

    def decline_env_change(self, name: str) -> None:
        """A person turns down the proposed change to ``name``: the next
        request_env of the same value is told so."""
        waiting = self._env_changes.pop(name, None)
        if waiting is not None:
            self._answered("env", waiting, "declined")
            self._env_answers[name] = {
                "status": "declined", "value": waiting["value"], "by": auth.current_id(), "at": time.time(),
            }
            self.bus.publish({"type": "env"})

    def set_settings(
        self, *, name: str | None = None, timezone: str | None = None,
        description: str | None = None, tags: list[str] | None = None,
    ) -> None:
        """Rename the project (``name``; empty goes back to its id), say what it
        is about (``description``, ``tags``; empty takes them out) or set its
        timezone (empty: the host's). The id, its folder and URL, stays."""
        if name is not None:
            name = clean_name(name)
        if description is not None:
            description = clean_description(description)
        if tags is not None:
            tags = clean_tags(tags)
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
            for key, value in (("description", description), ("tags", tags)):
                if value:
                    cfg[key] = value
                elif value is not None:
                    cfg.pop(key, None)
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
        known: dict[str, dict[str, Any]] | None = None, at_rest: str | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Per-node status for one parameter set (the defaults when omitted),
        computed in topological order so staleness propagates. ``only``: just
        that node and its ancestors, all its own status depends on; with
        ``known``, the statuses of some of those ancestors, taken as they are
        instead of computed again with their own ancestors (see run).
        ``at_rest``: a node whose run in flight is not looked at, so its state
        is that of its output."""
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
        sched_auths = self.store.schedule_authorizations()
        node_keys = {name: self.node_params(name, params) for name in order}
        if len(order) > 1:
            pairs = [(name, node_keys[name][1]) for name in order]
            successes: dict[tuple[str, str], dict[str, Any]] | None = self.store.last_successes(pairs)
            runs = self.store.last_runs(pairs)
            attempts = self.store.last_attempts(pairs)
        else:
            successes = runs = attempts = None
        for name in order:
            node = g.nodes[name]
            own, key = node_keys[name]
            if successes is not None:
                ls = successes.get((name, key))
                lr = runs.get((name, key))  # type: ignore[union-attr]
                la = attempts.get((name, key))  # type: ignore[union-attr]
            else:
                ls = self.store.last_success(name, key, include_log=False)
                lr = self.store.last_run(name, key)
                la = self.store.last_attempt(name, key)
            current[name] = ls["artifact_id"] if ls else None
            reason = None
            if node.parse_error:
                state, reason = "error", node.parse_error
            elif ls is None:
                state, reason = "new", ("no files yet" if node.files else "not published yet" if node.editable else "waiting for a push" if node.push else "never run")
                if lr and lr["status"] == "skipped" and lr.get("error"):
                    reason = f"skipped, {lr['error']}"  # asked to run, and why it didn't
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
            node_progress = None
            if name != at_rest and (name, key) in self._inflight:
                rid = self._inflight[(name, key)]
                if lr and lr["id"] == rid:
                    state = lr["status"]
                else:
                    run = self.store.run(rid)
                    state = run["status"] if run else "running"
                reason = None  # why it was stale or failed before says nothing of this run
                if state == "running":
                    node_progress = self.progress.get(rid)
            if lr is not None:
                lr = self.progress.enrich_run(lr)
            sched = None
            if node.schedule:
                st = sched_state.get(name)
                nxt = None
                if name not in paused and st and st["cron"] == node.schedule:
                    nxt = self._next_fire(node.schedule, st["last_fired"])
                auth_summary = None
                if name in sched_auths:
                    ev = delegation.evaluate(self, name, record=sched_auths[name])
                    auth_summary = {
                        "status": ev["status"],
                        "reason": ev["reason"],
                        "authorized_by": ev["authorized_by"],
                    }
                sched = {
                    "cron": node.schedule,
                    "paused": name in paused,
                    "next": nxt,
                    "source": node.schedule_source,
                    "authorization": auth_summary,
                }
            out[name] = {
                "state": state,
                "reason": reason,
                "last_run": lr,
                "progress": node_progress,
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
            "description": self.project.description,
            "tags": self.project.tags,
            "root": str(self.project.root),
            "timezone": self.project.config.get("timezone"),
            "params": [{"name": n, **spec, "value": resolved.get(n)} for n, spec in self.project.params.items()],
            "backfill": self.backfill_status(),
            "nodes": [
                {**n.to_dict(), **st.get(n.name, {}), "posted": posted.get(n.name)} for n in self.graph.nodes.values()
            ],
            "views": [self._view_dict(v, st) for v in self.graph.views.values()],
            "actions": [a.to_dict() for a in self.graph.actions.values()],
            "stages": [g.to_dict() for g in self.graph.stages.values()],
            # The files its packages are listed in, those there are.
            "manifests": [f for f in (PYPROJECT, PACKAGE_JSON) if (self.project.root / f).is_file()],
        }

    def shared_snapshot(self, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """``snapshot`` for ``GET /project``, which every open workbench
        fetches after each event: one computed answer serves them all until
        the next event (or SNAPSHOT_SECONDS, for what changes without one,
        such as another process's runs). Concurrent asks wait for the one
        computing it. Not to be changed by the caller."""
        resolved = self.resolve_params(params)
        key = (self.bus.version, self.progress.version, id(self.graph), params_key(resolved))
        with self._snapshot_lock:
            kept = self._snapshot
            if kept is not None and kept[0] == key and time.monotonic() - kept[1] < SNAPSHOT_SECONDS:
                return kept[2]
            snap = self.snapshot(resolved)
            self._snapshot = (key, time.monotonic(), snap)
            return snap

    async def run_action(self, name: str, raw_args: Any = None) -> dict[str, Any]:
        """Run a declared ``@exuvia.action`` under ``actions/<name>.py`` in an
        isolated subprocess, with project/group/hub variables and fresh OAuth
        integration tokens. Refreshes declared ``refreshes`` nodes on success.

        Raises ``KeyError`` if the action does not exist, ``ValueError`` for
        invalid arguments or a broken action file, ``TimeoutError`` if it
        exceeds its timeout, and ``RuntimeError`` if the action fails."""
        self.graph = self.project.load()
        act = self.graph.actions.get(name)
        if act is None:
            raise KeyError(name)
        if act.parse_error:
            raise ValueError(f"Action `{name}` cannot run: {act.parse_error}")
        args = coerce_action_args(act, raw_args)
        env_rows, secret_rows = await asyncio.to_thread(self._run_rows)
        redact = envvars.Redactor(secret_rows)
        env = envvars.run_env(env_rows)

        outcome = await asyncio.to_thread(
            self._exec_action_sync,
            act.name,
            act.path,
            args,
            env,
            act.timeout,
        )
        if outcome.get("timed_out"):
            raise TimeoutError(f"Action `{name}` timed out after {act.timeout:g}s.")
        if not outcome.get("ok"):
            err = redact(str(outcome.get("error") or "Action failed.")) or "Action failed."
            raise RuntimeError(err)

        refreshed: list[str] = []
        if act.refreshes:
            targets = [n for n in act.refreshes if n in self.graph.nodes]
            if targets:
                refreshed = targets
                self.spawn(self.run(targets, force=set(targets), trigger="action"))
        return {"ok": True, "action": name, "result": outcome.get("result"), "refreshed": refreshed}

    def _exec_action_sync(
        self,
        name: str,
        rel_path: str,
        args: dict[str, Any],
        env: dict[str, str],
        timeout: float,
    ) -> dict[str, Any]:
        import subprocess
        import tempfile
        from . import packages as packages_mod
        from . import winjob

        site_dir: Path | None = None
        pkgs = getattr(self.executor, "packages", None)
        if pkgs is not None:
            site_dir = pkgs.ensure_for_run(lambda _line: None)
        else:
            pkgs_dir = getattr(self.executor, "packages_dir", None)
            site_dir = packages_mod.ensure(
                self.project.root,
                pkgs_dir or self.project.root / ".exuvia" / "packages",
                lambda _line: None,
                shared=pkgs_dir is not None,
            )

        with tempfile.TemporaryDirectory(prefix="exuvia-action-", ignore_cleanup_errors=True) as tmp:
            result_path = Path(tmp) / "result.json"
            spec = {
                "kind": "action",
                "root": str(self.project.root),
                "site": str(site_dir) if site_dir else None,
                "action": name,
                "path": rel_path,
                "args": args,
                "env": env,
                "result_path": str(result_path),
            }
            spec_path = Path(tmp) / "spec.json"
            spec_path.write_text(json.dumps(spec), encoding="utf-8")
            proc_env = {**node_environ(), "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
            flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            popen = winjob.popen if sys.platform == "win32" else subprocess.Popen
            proc = popen(
                [sys.executable, "-m", "exuvia.runner", str(spec_path)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                cwd=self.project.root,
                env=proc_env,
                creationflags=flags,
                start_new_session=sys.platform != "win32",
            )
            watch = limits.Watch(proc, None, None, lambda: kill_proc(proc))
            watch.start()
            try:
                out_bytes, _ = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                kill_proc(proc)
                with suppress(Exception):
                    proc.communicate(timeout=5)
                return {"ok": False, "timed_out": True}
            finally:
                watch.stop()
            if watch.over:
                return {"ok": False, "error": f"The action {watch.error}."}
            if result_path.is_file():
                try:
                    data = json.loads(result_path.read_text(encoding="utf-8"))
                    if isinstance(data, dict):
                        return data
                except ValueError:
                    pass
            tail = (out_bytes or b"").decode("utf-8", errors="replace").strip()[-500:]
            return {"ok": False, "error": tail or f"Action exited with status {proc.returncode}."}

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

    # -- execution ---------------------------------------------------------
    async def run(
        self,
        targets: list[str],
        *,
        params: dict[str, Any] | None = None,
        force: set[str] | None = None,
        force_upstream: bool = False,
        trigger: str = "manual",
        pull_upstream: bool = True,
        cascade: bool = True,
        recheck: set[str] | None = None,
        full_refresh: set[str] | None = None,
        on_queued: Callable[[dict[str, str]], None] | None = None,
        cascade_of: dict[str, dict[str, Any]] | None = None,
        authorized_for: dict[str, tuple[str, str]] | None = None,
    ) -> dict[str, Any]:
        """Run targets (and stale ancestors) for one parameter set.
        ``force_upstream`` also re-runs every runnable (non-push) upstream
        ancestor of ``targets``, even when cached outputs are fresh.
        ``recheck`` are targets to queue even while they are fresh, and to
        check again once what they read has run: they run only if that
        changed their inputs, and are cached otherwise. ``full_refresh``
        are partitioned nodes to rebuild from an empty output (they run
        even when fresh): what the run returns becomes the whole output.
        ``on_queued`` is called with {node: run id} once the runs are
        queued, before any of them starts (not at all when nothing runs).
        ``cascade_of``: for a cascade, {node: the run that set it off,
        ``{node, id, trigger}``}, recorded with each node's run.
        ``authorized_for``: for delegated scheduled runs (#576),
        {node: (user_name, user_id)} — applied only to the named scheduled
        node, never inherited by pulled upstream or cascaded downstream nodes.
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
        await tables.first_versions(self, targets)
        # Resolved once, so "today" cannot roll over in the middle of a batch.
        params = self.resolve_params(params)
        status = self.status(params)
        wanted: set[str] = set()
        for t in targets:
            wanted.add(t)
            if force_upstream:
                anc = {a for a in g.ancestors(t) if not g.nodes[a].push}
                wanted |= anc
                force |= anc
                if not g.nodes[t].push:
                    force.add(t)
            elif pull_upstream:
                wanted |= {a for a in g.ancestors(t) if self._pull(status[a])}
        # A push node's output only comes from a push: nothing here runs it.
        plan = [
            n for n in g.topo_order(wanted)
            if (n in force or n in recheck or status[n]["state"] != "fresh" or status[n].get("restricted"))
            and not g.nodes[n].push
        ]
        if not plan:
            return {}

        batch = uuid.uuid4().hex[:8]
        # Whoever is signed in started it; a cascade task inherits the context
        # of the run it follows, so it names the same person.
        started_by, started_by_user = auth.current_id(), auth.current_uid()
        run_ids: dict[str, str] = {}
        keys: dict[str, str] = {}
        policy = delegation.output_policy()
        for n in plan:
            keys[n] = self.node_params(n, params)[1]
            own = self.partitioned_params(n, params)
            auth_pair = (authorized_for or {}).get(n)
            restricted_owner = auth_pair[1] if (auth_pair and trigger == "schedule" and policy == "private") else None
            run_ids[n] = self.store.create_run(
                n, batch, trigger, own, keys[n], started_by, started_by_user, (cascade_of or {}).get(n),
                authorized_by=auth_pair[0] if auth_pair else None,
                authorized_by_user=auth_pair[1] if auth_pair else None,
                restricted_to_user=restricted_owner,
            )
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
                    ls = self.store.last_success(d, kept["params_key"], include_log=False)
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
            except Exception as e:  # noqa: BLE001 - an unexpected host/executor error must not leave a run stuck "running"
                error = f"{type(e).__name__}: {e}"
                with suppress(Exception):
                    self.store.append_log(run_id, f"exuvia: {error}\n")
                if run_id in self._unfinished.get((name, key), ()):
                    result = self._finish(run_id, name, key, status="failed", error=error)
                else:
                    result = "failed"
                ended(name)
                return result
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
                turns = self.turns if node.connection else None
                turn, since, told = f"{self.project_id}/{run_id}", time.time(), False
                for attempt in range(1, attempts + 1):
                    while True:
                        # A runs_on node runs on someone's machine: waiting for
                        # it takes none of this machine's run slots.
                        async with self._slots if not node.runs_on else contextlib.nullcontext():
                            if attempt == 1 and name not in force and self._is_fresh_ignoring_inflight(
                                name, params, known_for(name)
                            ):
                                return self._finish(run_id, name, key, status="cached")
                            if run_id in self._cancelled:
                                return self._finish(run_id, name, key, status="failed", error="cancelled")
                            limit = turns.take(self.project_id, node.connection, turn, since) if turns else None
                            if limit is None:
                                self._executing.add(run_id)
                                try:
                                    async with turns.hold(node.connection, turn) if turns else contextlib.nullcontext():
                                        result = await self._execute(
                                            run_id, name, key, params, attempt=attempt, attempts=attempts,
                                            full_refresh=name in full_refresh,
                                        )
                                finally:
                                    self._executing.discard(run_id)
                                break
                        # The connection is at its limit: wait without the slot,
                        # so the project's other nodes go on.
                        if not told:
                            told = True
                            text = (f"exuvia: waiting for a turn: {node.connection} runs at most "
                                    f"{limit} {'query' if limit == 1 else 'queries'} at once on this hub\n")
                            self.store.append_log(run_id, text)
                            self.bus.publish({"type": "log", "run_id": run_id, "node": name, "text": text})
                        await turns.wait(self.project_id, node.connection, turn, since)
                    if result != RETRY:
                        saved_rows.forget(self._kept_folder(run_id, name, key, True))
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
                # Each node's run names the run that set it off: of the
                # changed nodes it reads from, the last to run in this batch
                # (the nearest upstream), with this run's trigger as its
                # emails and posts go by it.
                by = timeline.as_trigger(trigger)
                parents: dict[str, dict[str, Any]] = {}
                for d in downstream:
                    up = self.graph.ancestors(d)
                    n = next((c for c in reversed(changed) if c in up), None)
                    if n is not None:
                        parents[d] = {"node": n, "id": finals[n]["id"], "trigger": by}
                # The cascade emails and posts as this run does (timeline.as_trigger).
                context = copy_context()
                context.run(timeline.CASCADE_OF.set, trigger)
                self.spawn(
                    self.run(
                        sorted(downstream), params=params, trigger="cascade", pull_upstream=False, cascade=False,
                        cascade_of=parents,
                    ),
                    context=context,
                )
        return finals

    async def push(
        self,
        name: str,
        data: Path | None,
        fmt: str | None,
        *,
        params: dict[str, Any] | None = None,
        note: str | None = None,
        cascade: bool = True,
        retract: list[dict[str, Any]] | None = None,
        drop_partitions: list[Any] | None = None,
        attach_files: list[str] | None = None,
        listed: list[str] | None = None,
        edited: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Record ``data`` (a ``parquet`` or ``json`` file, per ``fmt``),
        explicit key retractions ``retract`` (#741), and/or partition drops
        ``drop_partitions`` (#851) as push node ``name``'s output, for one
        parameter set: one run, triggered ``push``, whose new output cascades
        like a computed one. Validates declared ``schema`` (#740), records a
        structured ``receipt`` on the run, and returns the run with
        ``cascade``, ``up_to_date``, ``already_running``, and ``receipt``.
        ``listed``: every file of a folder's new version (folders.change only):
        they belong to this run from now on.
        ``edited``: which revision of an editable table this is, for its
        receipt (tables.publish only)."""
        self.graph = self.project.load()
        g = self.graph
        node = g.nodes.get(name)
        if node is None:
            raise KeyError(f"no node named {name}")
        if node.files and listed is None:
            raise ValueError(
                f"{name} is a folder of files: its table lists them, so it can't be pushed. "
                "Add files to it in the workbench (Data, Files) or with exuvia.push_file"
            )
        if node.editable and edited is None:
            raise ValueError(f"{name} is an editable table: people enter its rows in the workbench, so it can't be pushed")
        if not node.push:
            raise ValueError(
                f"{name} is not a push node: add push=True to its @exuvia.node(...) to upload its output"
            )
        if node.parse_error:
            raise ValueError(f"{name} has an error: {node.parse_error}")
        if data is None and retract is None and drop_partitions is None:
            raise ValueError("nothing was sent: provide pushed data, retract keys, or drop_partitions")
        if retract is not None:
            if not (node.merge and node.partition_by and node.key):
                raise ValueError(
                    f"{name} does not support key retraction: declare partition_by, key, and merge=True on the push node"
                )
            if not isinstance(retract, list):
                raise ValueError("retract must be a list of key objects")
        if drop_partitions is not None:
            if not node.partition_by:
                raise ValueError(
                    f"{name} is not partitioned: declare partition_by on the push node to use drop_partitions"
                )
            if not isinstance(drop_partitions, list):
                raise ValueError("drop_partitions must be a list of partition values")
        params = self.resolve_params(params)
        own, key = self.node_params(name, params)
        started_by, started_by_user = auth.current_id(), auth.current_uid()
        run_id = self.store.create_run(name, uuid.uuid4().hex[:8], "push", own, key, started_by, started_by_user)
        self._emit_run(run_id)
        # Two pushes of the same output are recorded one after the other.
        async with self._node_locks.setdefault((name, key), asyncio.Lock()):
            prev = self.store.last_success(name, key, include_log=False)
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
            if data is not None:
                action = "output pushed"
            elif retract is not None and drop_partitions is not None:
                action = "keys retracted and partitions dropped"
            elif retract is not None:
                action = "keys retracted"
            else:
                action = "partitions dropped"
            self.store.append_log(run_id, f"exuvia: {action}{by}{said}\n")
            out_dir = self._staging(run_id) if node.partition_by else self.project.state_dir / "artifacts" / name
            res: dict[str, Any] | None = None
            if data is not None:
                assert fmt is not None
                try:
                    res = await asyncio.to_thread(save_pushed, data, fmt, out_dir)
                    if node.partition_by and res["kind"] not in ("table", "none"):
                        raise PartitionError(f"{name} is partitioned by `{node.partition_by}`: push a table")
                    validate_push_schema(name, node.schema, res["kind"], res.get("schema"))
                except Exception as e:  # noqa: BLE001 - unreadable or schema-invalid data fails the run
                    error = str(e) if isinstance(e, UnreadablePush) else f"{type(e).__name__}: {e}"
                    self.store.append_log(run_id, f"exuvia: could not accept the pushed {fmt}: {error}\n")
                    self._finish(run_id, name, key, status="failed", error=error)
                    return self.store.run(run_id) or {}
                except BaseException:  # the request went away: the run must not stay "running"
                    self._finish(run_id, name, key, status="failed", error="the push was interrupted")
                    raise
            stats: dict[str, Any] = {
                "retracted_rows": 0, "changed_partitions": [], "removed_partitions": [], "changed": True,
            }
            try:
                if res is not None and res["kind"] == "table":
                    self.store.append_log(run_id, f"exuvia: {res['rows']} rows, {len(res['schema'])} columns\n")
                manifest: Any = None
                if node.partition_by:
                    staged_path = res.get("artifact_path") if res is not None else None
                    fields, manifest, stats = await asyncio.to_thread(
                        self._prepare_partitions,
                        run_id,
                        name,
                        key,
                        prev,
                        staged_path,
                        False,
                        retract=retract,
                        drop_partitions=drop_partitions,
                    )
                else:
                    assert res is not None
                    keyed = await asyncio.to_thread(self._enforce_key, run_id, name, res["kind"], res.get("artifact_path"))
                    if keyed:
                        res["artifact_path"], res["artifact_id"], res["rows"] = keyed
                    rel = self._rel(res["artifact_path"])
                    await asyncio.to_thread(self._upload, rel)
                    fields = {
                        "artifact_id": res["artifact_id"], "artifact_path": rel,
                        "kind": res["kind"], "rows": res["rows"], "schema": res["schema"],
                    }
                    stats["changed"] = prev is None or prev["artifact_id"] != fields["artifact_id"]
                if node.search and fields.get("kind") == "table":
                    try:
                        search_meta = await asyncio.to_thread(
                            self._build_search_index,
                            name,
                            node.search,
                            kind=fields.get("kind"),
                            artifact_path=fields.get("artifact_path"),
                            run_stub=(
                                {"node": name, "params_key": key, "version": fields.get("version"), "partition_by": node.partition_by}
                                if node.partition_by and manifest is None
                                else None
                            ),
                            manifest_files_override=manifest[1] if manifest is not None else None,
                        )
                    except Exception as e:  # noqa: BLE001
                        self.store.append_log(run_id, f"exuvia: search index build failed: {e}\n")
                        self._finish(run_id, name, key, status="failed", error=f"{type(e).__name__}: {e}")
                        return self.store.run(run_id) or {}
                    if search_meta is not None:
                        fields["search_index"] = search_meta
                if node.partition_by and manifest is not None:
                    fields["version"] = await asyncio.to_thread(
                        self.store.record_manifest,
                        name, key, manifest, run_id,
                        **{k: v for k, v in fields.items() if k != "version"}, finished_at=time.time(),
                    )
            except (PartitionError, KeyViolation, SchemaViolation) as e:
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
            if attach_files or listed:
                await asyncio.to_thread(
                    self.store.rebind_source_files, list(listed if listed is not None else attach_files or []), name, run_id, key
                )
            if not cascade:
                self.store.append_log(
                    run_id, "exuvia: not cascaded: the push asked to hold the nodes downstream until the others are in\n"
                )
            did_change = bool(stats.get("changed", False))
            submitted_at = time.time()
            receipt = {
                "run_id": run_id,
                "node": name,
                "target": name,
                "submitted_by": started_by,
                "submitted_by_user": started_by_user,
                "submitted_at": submitted_at,
                "artifact_id": fields.get("artifact_id"),
                "upserted_rows": int(res["rows"]) if (res is not None and res.get("rows") is not None) else 0,
                "retracted_keys_requested": len(retract) if retract is not None else 0,
                "retracted_rows": int(stats.get("retracted_rows", 0)),
                "total_rows": fields.get("rows"),
                "changed_partitions": list(stats.get("changed_partitions", [])),
                "removed_partitions": list(stats.get("removed_partitions", [])),
                "changed": did_change,
                "attached_files": list(attach_files or []),
                **(edited or {}),
            }
            fields["receipt"] = receipt
            self._finish(run_id, name, key, status="success", **fields)
            await self._publish_after(run_id, name, key)
        started: list[str] = []
        up_to_date: list[str] = []
        running: dict[str, str] = {}
        if cascade and did_change:
            # What people enter is published without being asked for, also before the rest of a new project has run.
            started, _, up_to_date, running = self.cascade_from([name], params, ready_only=edited is not None)
        run_out = self.store.run(run_id) or {}
        return {
            **run_out, "receipt": receipt, "cascade": started, "up_to_date": up_to_date, "already_running": running,
        }

    async def push_file(
        self,
        name: str,
        raw: bytes,
        *,
        filename: str,
        media_type: str | None = None,
        source_key: str | None = None,
        params: dict[str, Any] | None = None,
        note: str | None = None,
        run_id: str | None = None,
        stage: bool = False,
        cascade: bool = True,
    ) -> dict[str, Any]:
        """Store raw versioned source file bytes for push node ``name`` (#737).

        - With ``stage=True``: stores the exact bytes, uploads to S3, and records
          the file under a staged run placeholder so the caller can immediately
          reference its ``id`` (``exf_...``) inside a subsequent ``push(..., attach_files=[id])``.
        - With ``run_id``: attaches the versioned file to that existing run of ``name``.
        - Otherwise: creates a new succeeded push run whose JSON output is the
          versioned ``SourceFile`` descriptor and cascades downstream.
        """
        from .source_files import public_meta, write_bytes_to_dir

        if (folder := self.project.load().nodes.get(name)) is not None and folder.files:
            return await self._push_to_folder(
                name, raw, filename=filename, media_type=media_type, cascade=cascade, other=run_id is not None or stage
            )
        self.graph = self.project.load()
        node = self.graph.nodes.get(name)
        if node is None:
            raise KeyError(f"no node named {name}")
        if node.editable:
            raise ValueError(f"{name} is an editable table: files can't be pushed to it")
        if not node.push:
            raise ValueError(f"{name} is not a push node: add push=True to @exuvia.node(...) to upload files")
        if node.parse_error:
            raise ValueError(f"{name} has an error: {node.parse_error}")

        resolved = self.resolve_params(params)
        own, key = self.node_params(name, resolved)
        files_dir = self.project.state_dir / "artifacts" / name / "files"
        dest, meta = await asyncio.to_thread(
            write_bytes_to_dir, files_dir, raw, filename=filename, media_type=media_type, source_key=source_key
        )
        rel = self._rel(str(dest))
        assert rel is not None
        await asyncio.to_thread(self._upload, rel)

        now = time.time()
        if stage or run_id is not None:
            target_run = run_id or f"staged-{meta['id']}"
            if run_id is not None:
                existing = self.store.run(run_id)
                if existing is None or existing["node"] != name:
                    raise KeyError(f"no run {run_id} for node {name}")
                key = existing.get("params_key") or key
            rec = {
                "id": meta["id"],
                "run_id": target_run,
                "node": name,
                "params_key": key,
                "source_key": meta["source_key"],
                "filename": meta["filename"],
                "media_type": meta["media_type"],
                "size": meta["size"],
                "sha256": meta["sha256"],
                "rel_path": rel,
                "created_at": now,
            }
            await asyncio.to_thread(self.store.add_source_files, [rec])
            return {"ok": True, "file": public_meta(rec), "staged": bool(stage)}

        # Standalone file push: stage the source file record first and rebind it
        # via attach_files inside push() so it is committed before finish/cascade (#852).
        import tempfile

        rec = {
            "id": meta["id"],
            "run_id": f"staged-{meta['id']}",
            "node": name,
            "params_key": key,
            "source_key": meta["source_key"],
            "filename": meta["filename"],
            "media_type": meta["media_type"],
            "size": meta["size"],
            "sha256": meta["sha256"],
            "rel_path": rel,
            "created_at": now,
        }
        await asyncio.to_thread(self.store.add_source_files, [rec])
        descriptor = {k: v for k, v in meta.items() if k != "local_name"}
        fd, tmp = tempfile.mkstemp(dir=self.project.state_dir, prefix="push-file-", suffix=".json")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(json.dumps(descriptor).encode("utf-8"))
            pushed = await self.push(
                name, Path(tmp), "json", params=resolved, note=note, cascade=cascade, attach_files=[meta["id"]]
            )
        finally:
            with suppress(OSError):
                os.unlink(tmp)
        stored = await asyncio.to_thread(self.store.source_file, meta["id"])
        return {"ok": True, "file": public_meta(stored or rec), "run": pushed}

    async def _push_to_folder(
        self, name: str, raw: bytes, *, filename: str, media_type: str | None, cascade: bool, other: bool,
    ) -> dict[str, Any]:
        """``push_file`` for a folder of files: the file joins it, as its next
        version when the folder has one of that name."""
        import tempfile

        from .source_files import public_meta

        if other:
            raise ValueError(f"{name} is a folder of files: a file is added to it, not staged or attached to a run")

        def store() -> dict[str, Any]:
            fd, tmp = tempfile.mkstemp(dir=self.project.state_dir, prefix="upload-")
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(raw)
                return folders.stage(
                    self, name, Path(tmp), filename=filename, media_type=media_type, size=len(raw),
                    sha256=hashlib.sha256(raw).hexdigest(),
                )
            finally:
                with suppress(OSError):
                    os.unlink(tmp)

        staged = await asyncio.to_thread(store)
        done = await folders.change(self, name, add=[{"id": staged["id"]}], cascade=cascade)
        rec = await asyncio.to_thread(self.store.source_file, staged["id"])
        if rec is None:  # the folder already had these contents
            rows = await asyncio.to_thread(folders.listing, self, name)
            there = next(r["file_id"] for r in rows if r["name"] == done["files"][0]["as"])
            rec = await asyncio.to_thread(self.store.source_file, there)
        return {"ok": True, "file": public_meta(rec or staged), **done}

    # -- atomic multi-node push batches (#743) -------------------------------
    def _batch_dir(self, batch_id: str) -> Path:
        return self.project.state_dir / "staging" / f"batch-{batch_id}"

    def create_push_batch(
        self,
        nodes: list[str],
        *,
        params: dict[str, Any] | None = None,
        note: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Start an opt-in atomic multi-node push batch (#743), validating
        every target push node before accepting any uploads."""
        self.graph = self.project.load()
        targets = list(dict.fromkeys(nodes))
        if not targets:
            raise ValueError("name at least one push node for the batch")
        for name in targets:
            node = self.graph.nodes.get(name)
            if node is None:
                raise KeyError(f"no node named {name}")
            if not node.push:
                raise ValueError(f"{name} is not a push node: add push=True to its @exuvia.node(...)")
            if node.files:
                raise ValueError(f"{name} is a folder of files: add files to it in the workbench or with exuvia.push_file")
            if node.editable:
                raise ValueError(f"{name} is an editable table: people enter its rows in the workbench, so it can't be pushed")
            if node.parse_error:
                raise ValueError(f"{name} has an error: {node.parse_error}")
        resolved = self.resolve_params(params)
        pkey = params_key(resolved)
        if idempotency_key:
            existing = self.store.push_batch_by_idempotency(idempotency_key)
            if existing is not None:
                if existing["nodes"] != targets or existing["params_key"] != pkey:
                    raise ValueError(
                        f"idempotency_key {idempotency_key!r} was already used for a different batch"
                    )
                if existing["status"] == "committed" and existing.get("result") is not None:
                    return {
                        "batch_id": existing["id"],
                        "nodes": existing["nodes"],
                        "params": existing["params"],
                        "status": "committed",
                        "already_committed": True,
                        "result": {**existing["result"], "already_committed": True},
                    }
                if existing["status"] == "staging":
                    return {
                        "batch_id": existing["id"],
                        "nodes": existing["nodes"],
                        "params": existing["params"],
                        "status": "staging",
                    }
        batch = self.store.create_push_batch(
            targets,
            resolved,
            pkey,
            note=note,
            idempotency_key=idempotency_key,
            created_by=auth.current_id(),
            created_by_user=auth.current_uid(),
        )
        self._batch_dir(batch["id"]).mkdir(parents=True, exist_ok=True)
        return {
            "batch_id": batch["id"],
            "nodes": batch["nodes"],
            "params": batch["params"],
            "status": batch["status"],
        }

    async def stage_push_batch_node(
        self,
        batch_id: str,
        name: str,
        data: Path | None,
        fmt: str | None,
        *,
        retract: list[dict[str, Any]] | None = None,
        drop_partitions: list[Any] | None = None,
    ) -> dict[str, Any]:
        """Validate and stage one target node's upload inside an open atomic
        push batch without changing any visible output (#743)."""
        from .partitioned import normalize_drop_partitions

        batch = self.store.push_batch(batch_id)
        if batch is None:
            raise KeyError(f"no push batch {batch_id}")
        if batch["status"] != "staging":
            raise RuntimeError(f"push batch {batch_id} is {batch['status']}, not staging")
        if name not in batch["nodes"]:
            raise ValueError(f"{name} is not a target of push batch {batch_id}")
        self.graph = self.project.load()
        node = self.graph.nodes.get(name)
        if node is None or not node.push:
            raise ValueError(f"{name} is no longer a push node")
        if data is None and retract is None and drop_partitions is None:
            raise ValueError("nothing was sent: provide pushed data, retract keys, or drop_partitions")
        if retract is not None and not (node.merge and node.partition_by and node.key):
            raise ValueError(f"{name} does not support key retraction")
        norm_drops: list[str] | None = None
        if drop_partitions is not None:
            if not node.partition_by:
                raise ValueError(
                    f"{name} is not partitioned: declare partition_by on the push node to use drop_partitions"
                )
            if not isinstance(drop_partitions, list):
                raise ValueError("drop_partitions must be a list of partition values")
            norm_drops = normalize_drop_partitions(drop_partitions)

        stage_dir = self._batch_dir(batch_id) / name
        shutil.rmtree(stage_dir, ignore_errors=True)
        stage_dir.mkdir(parents=True, exist_ok=True)
        res: dict[str, Any] | None = None
        if data is not None:
            assert fmt is not None
            res = await asyncio.to_thread(save_pushed, data, fmt, stage_dir)
            if node.partition_by and res["kind"] not in ("table", "none"):
                raise PartitionError(f"{name} is partitioned by `{node.partition_by}`: push a table")
            validate_push_schema(name, node.schema, res["kind"], res.get("schema"))
            if not node.partition_by and node.key and res["kind"] == "table" and res.get("artifact_path"):
                # Validate key constraints early during staging.
                from .keys import enforce_file

                done = await asyncio.to_thread(enforce_file, res["artifact_path"], node.key, node.on_duplicate)
                if done is not None:
                    res["artifact_path"], res["artifact_id"], res["rows"], _ = done

        staged_entry = {
            "artifact_path": res.get("artifact_path") if res is not None else None,
            "artifact_id": res.get("artifact_id") if res is not None else None,
            "kind": res.get("kind") if res is not None else "table",
            "rows": res.get("rows") if res is not None else 0,
            "schema": res.get("schema") if res is not None else [],
            "retract": retract,
            "drop_partitions": norm_drops,
            "staged_at": time.time(),
        }
        async with self._batch_locks.setdefault(batch_id, asyncio.Lock()):
            cur = self.store.push_batch(batch_id)
            if cur is None or cur["status"] != "staging":
                raise RuntimeError(f"push batch {batch_id} is no longer staging")
            staged = dict(cur.get("staged") or {})
            staged[name] = staged_entry
            self.store.update_push_batch(batch_id, staged=staged)
        return {
            "ok": True,
            "batch_id": batch_id,
            "node": name,
            "rows": staged_entry["rows"],
            "artifact_id": staged_entry["artifact_id"],
            "staged_nodes": sorted(staged),
        }

    async def commit_push_batch(self, batch_id: str, *, cascade: bool = True) -> dict[str, Any]:
        """Atomically publish all staged targets of ``batch_id`` together in
        one database transaction, exposing the new snapshot as a unit and
        triggering at most one downstream cascade (#743)."""
        async with self._batch_locks.setdefault(batch_id, asyncio.Lock()):
            batch = self.store.push_batch(batch_id)
            if batch is None:
                raise KeyError(f"no push batch {batch_id}")
            if batch["status"] == "committed" and batch.get("result") is not None:
                return {**batch["result"], "already_committed": True}
            if batch["status"] != "staging":
                raise RuntimeError(f"push batch {batch_id} is {batch['status']}, cannot commit")
            targets: list[str] = list(batch["nodes"])
            staged: dict[str, Any] = dict(batch.get("staged") or {})
            missing = [n for n in targets if n not in staged]
            if missing:
                raise ValueError(f"batch {batch_id} is missing staged uploads for: {', '.join(missing)}")

            self.graph = self.project.load()
            params = batch.get("params") or {}
            resolved = self.resolve_params(params)
            node_keys: list[tuple[str, dict[str, Any], str]] = []
            for name in targets:
                node = self.graph.nodes.get(name)
                if node is None:
                    raise KeyError(f"no node named {name}")
                if not node.push:
                    raise ValueError(f"{name} is not a push node")
                if node.parse_error:
                    raise ValueError(f"{name} has an error: {node.parse_error}")
                own, key = self.node_params(name, resolved)
                node_keys.append((name, own, key))

            # Deterministic lock ordering prevents deadlocks across concurrent publishers.
            sorted_locks = sorted({(n, k) for n, _, k in node_keys})
            started_by, started_by_user = auth.current_id(), auth.current_uid()
            note = batch.get("note")
            by = f" by {started_by}" if started_by else ""
            said = f": {note}" if note else ""

            async with contextlib.AsyncExitStack() as stack:
                for nk in sorted_locks:
                    await stack.enter_async_context(self._node_locks.setdefault(nk, asyncio.Lock()))

                prevs = {
                    (n, k): self.store.last_success(n, k, include_log=False)
                    for n, _, k in node_keys
                }
                committed_at = time.time()
                entries: list[dict[str, Any]] = []
                changed_nodes: list[str] = []
                receipts: dict[str, dict[str, Any]] = {}

                for name, own, key in node_keys:
                    node = self.graph.nodes[name]
                    st = staged[name]
                    prev = prevs[(name, key)]
                    run_id = uuid.uuid4().hex[:12]
                    logs = [f"exuvia: output pushed in atomic batch {batch_id}{by}{said}\n"]
                    retract_keys = st.get("retract")
                    drop_parts = st.get("drop_partitions")
                    staged_path = st.get("artifact_path")
                    if node.partition_by:
                        fields, manifest, pstats = await asyncio.to_thread(
                            self._prepare_partitions,
                            None, name, key, prev, staged_path, False,
                            retract=retract_keys, drop_partitions=drop_parts, log=logs.append,
                        )
                    else:
                        if not staged_path or not Path(staged_path).is_file():
                            raise ValueError(f"staged file for {name} is missing")
                        final_dir = self.project.state_dir / "artifacts" / name
                        final_dir.mkdir(parents=True, exist_ok=True)
                        src = Path(staged_path)
                        dst = final_dir / src.name
                        if not dst.exists():
                            shutil.copy2(src, dst)
                        rel = self._rel(str(dst))
                        assert rel is not None
                        await asyncio.to_thread(self._upload, rel)
                        fields = {
                            "artifact_id": st["artifact_id"],
                            "artifact_path": rel,
                            "kind": st["kind"],
                            "rows": st["rows"],
                            "schema": st["schema"],
                        }
                        manifest = None
                        pstats = {
                            "retracted_rows": 0, "changed_partitions": [], "removed_partitions": [],
                            "changed": prev is None or prev["artifact_id"] != fields["artifact_id"],
                        }
                    did_change = bool(pstats.get("changed", False))
                    if did_change:
                        changed_nodes.append(name)
                    if node.search and fields.get("kind") == "table":
                        search_meta = await asyncio.to_thread(
                            self._build_search_index,
                            name,
                            node.search,
                            kind=fields.get("kind"),
                            artifact_path=fields.get("artifact_path"),
                            run_stub=(
                                {"node": name, "params_key": key, "version": fields.get("version"), "partition_by": node.partition_by}
                                if node.partition_by and manifest is None
                                else None
                            ),
                            manifest_files_override=manifest[1] if manifest is not None else None,
                        )
                        if search_meta is not None:
                            fields["search_index"] = search_meta
                    receipt = {
                        "run_id": run_id,
                        "batch_id": batch_id,
                        "node": name,
                        "target": name,
                        "submitted_by": started_by,
                        "submitted_by_user": started_by_user,
                        "submitted_at": committed_at,
                        "artifact_id": fields.get("artifact_id"),
                        "upserted_rows": int(st.get("rows") or 0),
                        "retracted_keys_requested": len(retract_keys) if retract_keys is not None else 0,
                        "retracted_rows": int(pstats.get("retracted_rows", 0)),
                        "total_rows": fields.get("rows"),
                        "changed_partitions": list(pstats.get("changed_partitions", [])),
                        "removed_partitions": list(pstats.get("removed_partitions", [])),
                        "changed": did_change,
                    }
                    fields["receipt"] = receipt
                    receipts[name] = receipt
                    entries.append({
                        "run_id": run_id,
                        "node": name,
                        "params": own,
                        "params_key": key,
                        "code_hash": node.code_hash,
                        "logic_hash": node.logic_hash,
                        "started_by": started_by,
                        "started_by_user": started_by_user,
                        "log": "".join(logs),
                        "fields": fields,
                        "manifest": manifest,
                    })

                runs = await asyncio.to_thread(
                    self.store.commit_push_batch, batch_id, entries, committed_at=committed_at
                )
                shutil.rmtree(self._batch_dir(batch_id), ignore_errors=True)
                for entry in entries:
                    self._emit_run(entry["run_id"])
                self.bus.publish({"type": "graph"})
                for entry in entries:
                    await self._publish_after(entry["run_id"], entry["node"], entry["params_key"])

            started: list[str] = []
            up_to_date: list[str] = []
            running: dict[str, str] = {}
            if cascade and changed_nodes:
                started, _, up_to_date, running = self.cascade_from(changed_nodes, resolved)
            clean_runs = {n: {k: v for k, v in r.items() if k != "log"} for n, r in runs.items()}
            result = {
                "ok": True,
                "batch_id": batch_id,
                "runs": clean_runs,
                "receipts": receipts,
                "cascade": started,
                "up_to_date": up_to_date,
                "already_running": running,
            }
            self.store.update_push_batch(batch_id, result=result)
            return result

    def abort_push_batch(self, batch_id: str) -> dict[str, Any]:
        """Discard a staging push batch and remove its temporary files."""
        batch = self.store.push_batch(batch_id)
        if batch is None:
            raise KeyError(f"no push batch {batch_id}")
        if batch["status"] == "committed":
            return {"ok": True, "batch_id": batch_id, "status": "committed"}
        self.store.update_push_batch(batch_id, status="aborted")
        shutil.rmtree(self._batch_dir(batch_id), ignore_errors=True)
        return {"ok": True, "batch_id": batch_id, "status": "aborted"}

    def cascade_from(
        self, names: list[str], params: dict[str, Any] | None = None, *, ready_only: bool = False
    ) -> tuple[list[str], asyncio.Task[Any] | None, list[str], dict[str, str]]:
        """Start one cascade from all of ``names`` together: every node
        downstream of any of them that cascades, in one run, as a push or a
        run does from one node. Only what is not fresh runs, so naming a
        node whose output did not change costs nothing. Returns the nodes the
        run takes in, its task (None when there are none), the nodes
        downstream that were already up to date, and those a run in flight
        brings up to date, {node: that run's id}: both are left as they are.
        Each node's run names the run that set it off (``cascade_from``): of
        the latest runs of ``names`` it reads from, the one that ended last.
        ``ready_only`` leaves out the nodes that read one with no output yet
        which this doesn't run either: they could only fail.
        KeyError: no such node."""
        self.graph = self.project.load()
        for name in names:
            if name not in self.graph.nodes:
                raise KeyError(f"no node named {name}")
        downstream = sorted(self._cascade_set(list(names)) - set(names))
        resolved = self.resolve_params(params) if downstream else {}
        status = self.status(resolved) if downstream else {}
        # As run() plans: a fresh node is left alone (one below a stale node
        # is stale too, so it is taken in). So is one a run in flight will
        # bring up to date (#424), unless something it reads is run here or
        # something run here reads it (that run would not wait for it).
        stale = [n for n in downstream if status[n]["state"] != "fresh"]
        held = {n for n in stale if (n, status[n]["params_key"]) in self._inflight}
        while True:
            targets = [n for n in stale if n not in held]
            gone = {d for t in targets for d in self.graph.upstream(t) if d in held}
            gone |= {n for n in held if not self._in_flight_covers(n, resolved, status, set(targets))}
            if not gone:
                break
            held -= gone
        up_to_date = [n for n in downstream if n not in targets and n not in held]
        while ready_only:
            made_here = {*targets, *held}
            ready = [
                t for t in targets
                if all(status[d]["artifact_id"] or d in made_here for d in self.graph.upstream(t))
            ]
            if ready == targets:
                break
            targets = ready
        running = {n: self._inflight[(n, status[n]["params_key"])] for n in sorted(held)}
        if not targets:
            return [], None, up_to_date, running
        found = self.store.last_successes([(n, status[n]["params_key"]) for n in names])
        made = {n: found.get((n, status[n]["params_key"])) for n in names}
        parents: dict[str, dict[str, Any]] = {}
        for t in targets:
            up = self.graph.ancestors(t)
            last = max(
                (r for n, r in made.items() if r and n in up), key=lambda r: r.get("finished_at") or 0, default=None
            )
            if last is not None:
                parents[t] = {"node": last["node"], "id": last["id"], "trigger": timeline.run_trigger(last)}
        # A push's cascade (and this one, after several pushes) is news, as a
        # schedule's is: it emails and posts to everyone (timeline.as_trigger).
        context = copy_context()
        context.run(timeline.CASCADE_OF.set, "push")
        soon = frozenset(targets)
        self._cascading.append(soon)

        def queued(_: Any) -> None:
            nonlocal soon
            if soon:
                self._cascading.remove(soon)
                soon = frozenset()

        task = self.spawn(
            self.run(targets, params=params, trigger="cascade", pull_upstream=False, cascade=False, cascade_of=parents, on_queued=queued),
            context=context,
        )
        task.add_done_callback(queued)  # nothing to run after all, or it failed before
        return targets, task, up_to_date, running

    def _in_flight_covers(
        self, name: str, params: dict[str, Any], status: dict[str, dict[str, Any]], targets: set[str]
    ) -> bool:
        """Whether ``name``'s run in flight makes the output a cascade asked
        for now would. It must run ``name`` for these parameters, and either
        not have read its inputs yet (it reads them once what it waits for in
        its own batch has ended, and is cached or runs on what is there
        then), or be running on the code and the inputs there are now. Not
        when anything it reads runs here, or is in flight in another batch
        (or at all, once it has read them): that output comes after it."""
        g = self.graph
        run_id = self._inflight.get((name, status[name]["params_key"]))
        run = self.store.run(run_id) if run_id else None
        if run is None or run_id in self._cancelled:
            return False
        if (run.get("params") or {}) != self.partitioned_params(name, params):
            return False
        deps = g.upstream(name)
        # A run is in _executing from before it reads its inputs; they are
        # recorded with its status "running" (_execute).
        started = run_id in self._executing
        if started and not (
            run["status"] == "running" and same_code(run, g.nodes[name])
            and (run.get("inputs") or {}) == {d: status[d]["artifact_id"] for d in deps}
        ):
            return False
        for d in deps:
            if d in targets:
                return False
            other = self._inflight.get((d, status[d]["params_key"]))
            if other is None:
                continue
            if started:
                return False
            dep_run = self.store.run(other)
            if dep_run is None or dep_run["batch_id"] != run["batch_id"]:
                return False
        return True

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
        self, name: str, params: dict[str, Any], known: dict[str, dict[str, Any]] | None = None
    ) -> bool:
        # _inflight is not touched: ``busy`` reads it from other threads, and a
        # hub that looks idle here may be stopped with this node still to run.
        only = name if name in self.graph.nodes else None
        return self.status(params, only=only, known=known, at_rest=name).get(name, {}).get("state") == "fresh"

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
            self.bus.publish({"type": "run", "run": self.progress.enrich_run(run)})

    def _finish(
        self, run_id: str, name: str, key: str, *, status: str, error: str | None = None, **fields: Any
    ) -> str:
        self.progress.finish(run_id)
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

    def _notify_failure(self, run_id: str, run: dict[str, Any] | None = None, event: str = "run.failed") -> None:
        """POST the failure webhook and send the failure email, each if one is
        configured for this run's trigger (see notify.py and mail.py). Never
        raises: notifying is not the run. ``run``: the run as reported, when
        not as stored (a publish that failed after its run succeeded, with
        ``event`` "publish.failed")."""
        try:
            hook = failure_webhook(self.project.config)
            emails = mail.failure_email(self.project.config)
            if hook is None and emails is None:
                return
            run = run or self.store.run(run_id)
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
                if reports(triggers, run.get("trigger")):
                    send(url, {**payload(self.project.name, run, link), "event": event})
        except Exception as e:  # noqa: BLE001 - nor may one channel's failure stop the other
            print(f"exuvia: failure webhook skipped for run {run_id}: {e}", file=sys.stderr)
        try:
            if emails is not None:
                to, triggers = emails
                if reports(triggers, run.get("trigger")):
                    ui = f"{base}{self.api_prefix.removesuffix('api')}" if base else None
                    mail.run_failed(to, self.project.name, run, ui=ui, api=link)
        except Exception as e:  # noqa: BLE001 - nor may one channel's failure stop the other
            print(f"exuvia: failure email skipped for run {run_id}: {e}", file=sys.stderr)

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
        run_rec = self.store.run(run_id)
        run_trigger = run_rec["trigger"] if run_rec else "manual"
        run_restricted_owner: str | None = run_rec.get("restricted_to_user") if run_rec else None

        inputs, input_ids = {}, {}
        direct_deps = list(g.upstream(name))
        # Expand any upstream `-- store: view` nodes transitively in topological order
        # so downstream SQL/Python nodes can build live DuckDB TEMP VIEWs with full
        # filter/projection pushdown straight into attached catalogs.
        ordered_deps: list[str] = []
        seen_deps: set[str] = set()

        def _collect_dep(d: str) -> None:
            if d in seen_deps:
                return
            seen_deps.add(d)
            if g.nodes[d].store == "view":
                for up in g.upstream(d):
                    _collect_dep(up)
            ordered_deps.append(d)

        for dep in direct_deps:
            _collect_dep(dep)

        dep_resolved = {dep: self.node_params(dep, params) for dep in ordered_deps}
        dep_keys = {dep: dep_resolved[dep][1] for dep in ordered_deps}
        need_success = [(dep, dep_keys[dep]) for dep in ordered_deps]
        if node.partition_by:
            need_success.append((name, key))
        found = self.store.last_successes(need_success) if need_success else {}
        propagated_owner = run_restricted_owner
        direct_set = set(direct_deps)
        for dep in ordered_deps:
            ls = found.get((dep, dep_keys[dep]))
            if ls is None:
                why = "has not been published yet" if g.nodes[dep].editable else "has not been pushed yet (exuvia push)" if g.nodes[dep].push else "has no output yet"
                return self._finish(run_id, name, key, status="failed", error=f"upstream {dep} {why}")
            up_owner = ls.get("restricted_to_user")
            if up_owner:
                if propagated_owner and propagated_owner != up_owner:
                    return self._finish(
                        run_id, name, key, status="failed",
                        error=f"upstream {dep} belongs to a different private delegated owner",
                    )
                propagated_owner = up_owner
            dep_node = g.nodes[dep]
            if self.is_partitioned(ls):  # the whole partitioned output, as its chunk files
                paths = await asyncio.to_thread(self.table_files, ls)
                entry: dict[str, Any] = {"path": None, "paths": paths, "kind": "table", "artifact_id": ls["artifact_id"]}
            else:
                path = await asyncio.to_thread(self.artifact_path, ls)
                entry = {"path": path, "kind": ls["kind"], "artifact_id": ls["artifact_id"]}
            if dep_node.store == "view":
                dep_p = dep_resolved[dep][0]
                entry["view"] = {
                    "sql": self.project.source(dep),
                    "attach": dict(dep_node.attach),
                    "params": {k: dep_p[k] for k in dep_node.params if k in dep_p},
                }
            if dep not in direct_set:
                entry["transitive"] = True
            inputs[dep] = entry
            if dep in direct_set:
                input_ids[dep] = ls["artifact_id"]

        prev = found.get((name, key)) if node.partition_by else None
        if prev is not None and not full_refresh and prev.get("restricted_to_user"):
            prev_owner = prev["restricted_to_user"]
            if propagated_owner and propagated_owner != prev_owner:
                return self._finish(
                    run_id, name, key, status="failed",
                    error=f"existing output of {name} belongs to a different private delegated owner",
                )
            propagated_owner = prev_owner

        state_row = None if full_refresh else self.store.node_state(name)
        if state_row and state_row.get("run_id"):
            st_run = self.store.run(state_row["run_id"])
            st_owner = st_run.get("restricted_to_user") if st_run else None
            if st_owner:
                if propagated_owner and propagated_owner != st_owner:
                    return self._finish(
                        run_id, name, key, status="failed",
                        error=f"existing state of {name} belongs to a different private delegated owner",
                    )
                propagated_owner = st_owner

        if propagated_owner != run_restricted_owner:
            run_restricted_owner = propagated_owner
            self.store.update_run(run_id, restricted_to_user=run_restricted_owner)

        def _policy_block_reason() -> str | None:
            if delegation.output_policy() != "private":
                return None
            if run_trigger == "schedule" and run_rec and run_rec.get("authorized_by_user"):
                ev_pol = delegation.evaluate(self, name)
                if ev_pol["status"] != "active":
                    return ev_pol.get("message") or "Delegated execution paused by EXUVIA_DELEGATED_OUTPUT_POLICY=private."
            elif run_restricted_owner and self.visibility_info is not None:
                vis_pol = self.visibility_info(run_restricted_owner)
                if not vis_pol.get("enforceable", True) or vis_pol.get("shared"):
                    return vis_pol.get("policy_error") or (
                        "Derived private output blocked by EXUVIA_DELEGATED_OUTPUT_POLICY=private because project access broadened."
                    )
            return None

        if pre_block := _policy_block_reason():
            return self._finish(run_id, name, key, status="failed", error=pre_block)

        try:
            boundary, executor = await asyncio.to_thread(self._place, node)
        except Refused as e:  # only an admin or an edit can change that: no retry
            return self._finish(run_id, name, key, status="failed", error=str(e))
        except Exception as e:  # noqa: BLE001 - the hub's database: not knowing where it may run, it doesn't
            error = f"could not read where this project may run: {type(e).__name__}"
            return self._finish(run_id, name, key, status="failed", error=error)

        have: list[str] = []
        if node.partition_by and not full_refresh and self.is_partitioned(prev) and prev.get("partition_by") == node.partition_by:
            have = sort_values(self.store.manifest(name, key, prev.get("version"))[0])

        # What runs of this output that did not finish saved with exuvia.save(). A
        # full refresh starts without them; its retries start from its own.
        kept: saved_rows.Kept | None = None
        kept_folder = self._kept_folder(run_id, name, key, full_refresh)
        base_version = prev.get("version") if prev is not None and self.is_partitioned(prev) else None
        state_from = (state_row or {}).get("updated_at")
        if node.partition_by:
            kept = await asyncio.to_thread(
                saved_rows.load, kept_folder, partition_by=node.partition_by, version=base_version, owner=run_restricted_owner
            )
        state = {} if full_refresh else (state_row or {}).get("data") or {}
        if kept is not None:
            have = sort_values({*have, *kept.partitions})
            if kept.state is not None and kept.state_from == state_from:
                state = kept.state
            else:  # another run has changed the state since: that one holds
                kept.state = None

        # A retry keeps the first attempt's start time, so the run's duration
        # covers every attempt.
        run_batch_id = run_rec.get("batch_id") if run_rec else None
        self.progress.start_attempt(run_id, attempt, node=name, batch_id=run_batch_id)
        started = {"started_at": time.time()} if attempt == 1 else {}
        self.store.update_run(
            run_id, status="running", code_hash=node.code_hash, logic_hash=node.logic_hash, inputs=input_ids,
            boundary=boundary, **started
        )
        self._emit_run(run_id)

        # The project's variables, its group's and the hub's, read for each attempt so a
        # key fixed between retries is used. Offloaded to a worker thread so OAuth token
        # refresh never blocks the asyncio event loop. A secret's value never reaches the log.
        try:
            env_rows, secret_rows = await asyncio.to_thread(self._run_rows)
        except Exception as e:  # noqa: BLE001 - the hub's database, for the group's: the run must not stay "running"
            error = f"could not read the project's variables: {type(e).__name__}: {e}"
            return self._finish(run_id, name, key, status="failed", error=error)
        identity_payload, identity_secrets, identity_notes, active_meta = self._attempt_run_identity(run_id, node, attempt)
        redact = envvars.Redactor([*secret_rows, *identity_secrets])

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

        def on_progress(payload: dict[str, Any]) -> None:
            self.progress.update(run_id, attempt, payload, redact=redact, on_emit=self.bus.publish)

        for r in env_rows:
            if not r["readable"] or (r.get("secret") and r.get("value") is None):
                problem = r.get("problem") or "value is unavailable"
                on_log(f"exuvia: the secret {r['name']} is not set for this run: {problem}.\n")
        for note in identity_notes:
            on_log(note)
        if boundary.startswith("pool:"):
            on_log(f"exuvia: this attempt runs in the isolated worker pool {boundary[len('pool:'):]}\n")

        input_files = (
            await asyncio.to_thread(self._collect_input_files, direct_deps, found, dep_keys)
            if node.kind == "python" and direct_deps
            else {}
        )

        req = ExecRequest(
            run_id=run_id,
            node=name,
            kind=node.kind,
            path=node.path,
            root=self.project.root,
            out_dir=self._staging(run_id) if node.partition_by else self.project.state_dir / "artifacts" / name,
            inputs=inputs,
            input_files=input_files,
            fetch_file=self.fetch_input_file,
            code=node.logic_hash,
            # Only what the node declared: reading anything else is an error,
            # because the output would not be keyed by it.
            params={p: params.get(p) for p in node.params},
            env=envvars.run_env(env_rows),
            partition_by=node.partition_by,
            partitions=have,
            merge=node.merge,
            # What it kept from its last runs (exuvia.state()); a full refresh starts from nothing.
            state=state,
            run_identity=identity_payload,
            timeout=node.timeout,
            memory_mb=node.memory_mb,
            cpu_seconds=node.cpu_seconds,
            cancelled=lambda: run_id in self._cancelled,
            on_progress=on_progress,
        )
        if node.partition_by and full_refresh:
            on_log("exuvia: full refresh: what this run returns becomes the whole output\n")
        if kept is not None:
            on_log(
                f"exuvia: starting from {_count(kept.rows, 'row')} saved by a run that did not finish "
                f"({_count(len(kept.partitions), 'partition')})\n"
            )
        if active_meta is not None:
            self._register_active_attempt(active_meta)

        def _drop_unpublished(artifact_path: str | None, artifact_id: str | None) -> None:
            if not artifact_path:
                return
            if artifact_id and self.store.run_with_artifact(name, artifact_id) is not None:
                return
            p = Path(artifact_path)
            if p.name.endswith(".manifest.json") and p.is_file():
                try:
                    from .runner import manifest_part_path, read_manifest

                    manifest = read_manifest(p)
                    for entry in manifest.get("parts", []):
                        with suppress(OSError, ValueError):
                            manifest_part_path(p, entry).unlink(missing_ok=True)
                except Exception:  # noqa: BLE001
                    pass
            with suppress(OSError):
                p.unlink(missing_ok=True)

        # Whether the rows saved so far are to be kept for the next attempt or run: until they are, or are stored or refused.
        keep_saved = bool(node.partition_by)
        if node.partition_by:
            saved_rows.note(
                self._staging(run_id), folder=str(kept_folder.relative_to(self.project.state_dir)), full_refresh=full_refresh,
                partition_by=node.partition_by, unique=node.key or None, merge=node.merge, version=base_version,
                owner=run_restricted_owner, state_from=state_from, state=kept is not None and kept.state is not None,
            )

        async def keep_what_was_saved() -> None:
            nonlocal keep_saved
            if keep_saved:
                keep_saved = False
                await asyncio.to_thread(self._keep_saved, run_id, kept, on_log)

        # Executors block (subprocess pipes / HTTP streams); keep them off the loop.
        try:
            try:
                if node.connection:
                    from .sources import read_source

                    res = await asyncio.to_thread(
                        read_source, self.connection, node.connection, req, node_log,
                        self.source_pool, project=self.project_id,
                    )
                elif node.runs_on:
                    res = await asyncio.to_thread(self._on_runner, node, req, node_log, run_restricted_owner)
                else:
                    self._run_executors[run_id] = executor
                    res = await asyncio.to_thread(executor.execute, req, node_log)
            finally:
                self._run_executors.pop(run_id, None)
                self.progress.end_attempt(run_id, attempt)
                if active_meta is not None:
                    self._clear_active_attempt(run_id, attempt)
                capped.close()  # the kept tail, where a traceback lands, before anything exuvia adds
            if node.partition_by and not res.ok:
                if _policy_block_reason():
                    keep_saved = False
                await keep_what_was_saved()
            if node.partition_by and res.ok:
                if post_block := _policy_block_reason():
                    keep_saved = False
                    on_log(f"exuvia: output not saved: {post_block}\n")
                    return self._finish(run_id, name, key, status="failed", error=post_block)
                staged = res.artifact_path if res.kind == "table" else None
                try:
                    staged = await asyncio.to_thread(self._with_saved, run_id, node, kept, staged, res)
                    fields, manifest, _ = await asyncio.to_thread(
                        self._prepare_partitions,
                        run_id,
                        name,
                        key,
                        prev,
                        staged,
                        full_refresh,
                        drop_partitions=res.drop_partitions,
                    )
                except Exception as e:  # noqa: BLE001 - rows that can't be committed, or a write that failed
                    error = redact(f"{type(e).__name__}: {e}") or ""
                    on_log(f"exuvia: the output was not stored: {error}\n")
                    if isinstance(e, (PartitionError, KeyViolation)) and (kept is not None or res.saved):
                        # The saved rows would be refused again by every later run.
                        keep_saved = False
                        await asyncio.to_thread(saved_rows.forget, kept_folder)
                        on_log("exuvia: the rows saved with exuvia.save() were dropped with it\n")
                    return self._finish(run_id, name, key, status="failed", error=error)
                if node.search:
                    try:
                        search_meta = await asyncio.to_thread(
                            self._build_search_index,
                            name,
                            node.search,
                            kind=fields.get("kind"),
                            artifact_path=fields.get("artifact_path"),
                            run_stub=(
                                {"node": name, "params_key": key, "version": fields.get("version"), "partition_by": node.partition_by}
                                if manifest is None
                                else None
                            ),
                            manifest_files_override=manifest[1] if manifest is not None else None,
                        )
                    except Exception as e:  # noqa: BLE001
                        error = redact(f"{type(e).__name__}: {e}") or ""
                        on_log(f"exuvia: search index build failed: {error}\n")
                        return self._finish(run_id, name, key, status="failed", error=error)
                    if search_meta is not None:
                        fields["search_index"] = search_meta
                if manifest is not None:
                    fields["version"] = await asyncio.to_thread(
                        self.store.record_manifest,
                        name, key, manifest, run_id,
                        **{k: v for k, v in fields.items() if k != "version"}, finished_at=time.time(),
                    )
                if res.source_files:
                    await asyncio.to_thread(
                        self._commit_source_files, run_id, name, key, res.source_files, source_dir=self._staging(run_id)
                    )
                keep_saved = False
                await asyncio.to_thread(saved_rows.forget, self._kept_folder(run_id, name, key, False))
                status = self._finish(run_id, name, key, status="success", **fields)
                if res.state is None and kept is not None:
                    res.state = kept.state  # the run left it as the saved rows had it
                self._save_state(run_id, name, res, full_refresh)
                await self._publish_after(run_id, name, key)
                await self._published(run_id, res, params)
                return status
        finally:
            if node.partition_by:
                await keep_what_was_saved()
                shutil.rmtree(self._staging(run_id), ignore_errors=True)
        res.error = redact(res.error)
        if not res.ok:
            if attempt < attempts and run_id not in self._cancelled and res.error != "cancelled":
                delay = node.retry_delay * 2 ** (attempt - 1)
                on_log(f"\nexuvia: attempt {attempt} of {attempts} failed: {res.error}. Retrying in {delay:g}s.\n\n")
                self.progress.end_attempt(run_id, attempt, next_attempt=attempt + 1)
                self.store.update_run(run_id, status="queued")
                self._emit_run(run_id)
                return RETRY
            return self._finish(run_id, name, key, status="failed", error=res.error)
        if post_block := _policy_block_reason():
            _drop_unpublished(res.artifact_path, res.artifact_id)
            on_log(f"exuvia: output not saved: {post_block}\n")
            return self._finish(run_id, name, key, status="failed", error=post_block)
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
        search_meta: dict[str, Any] | None = None
        if node.search:
            try:
                search_meta = await asyncio.to_thread(
                    self._build_search_index,
                    name,
                    node.search,
                    kind=res.kind,
                    artifact_path=rel,
                )
            except Exception as e:  # noqa: BLE001
                _drop_unpublished(res.artifact_path, res.artifact_id)
                error = redact(f"{type(e).__name__}: {e}") or ""
                on_log(f"exuvia: search index build failed: {error}\n")
                return self._finish(run_id, name, key, status="failed", error=error)
        await asyncio.to_thread(self._upload, rel)
        if res.source_files:
            await asyncio.to_thread(
                self._commit_source_files,
                run_id,
                name,
                key,
                res.source_files,
                source_dir=self.project.state_dir / "artifacts" / name,
            )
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
            search_index=search_meta,
        )
        self._save_state(run_id, name, res, full_refresh)
        await self._publish_after(run_id, name, key)
        await self._published(run_id, res, params)
        return status

    def _kept_folder(self, run_id: str, name: str, key: str, full_refresh: bool) -> Path:
        """Where the rows of runs that did not finish wait (saved_rows.py): for
        the output's next run, or a full refresh's for its own retries."""
        if full_refresh:
            return self.project.state_dir / "staging" / f"{run_id}-kept"
        return saved_rows.folder_of(self.project.state_dir, name, key)

    def _keep_saved(self, run_id: str, before: saved_rows.Kept | None, log: Callable[[str], None]) -> bool:
        """A run that did not succeed: keep what it saved for the next one. False when that failed. Blocking."""
        try:
            kept = saved_rows.keep(self.project.state_dir, self._staging(run_id), before)
            if kept is None:
                return True
        except Exception as e:  # noqa: BLE001 - the run has failed already, and says why
            log(f"exuvia: the rows the node had saved could not be kept: {type(e).__name__}: {e}\n")
            return False
        log(
            f"exuvia: kept the {_count(kept.rows, 'row')} saved so far ({_count(len(kept.partitions), 'partition')}): "
            "the next run starts from them\n"
        )
        return True

    def _recover_saved(self) -> None:
        """Rows saved by runs that ended with the process running them: kept for their next run."""
        for staging in saved_rows.noted(self.project.state_dir):
            run = self.store.run(staging.name)
            if run is None or run["status"] in ("queued", "running"):  # another process's
                continue
            if saved_rows.is_full_refresh(staging):  # only its own retries would have used them
                saved_rows.forget(self._kept_folder(staging.name, "", "", True))
            elif run["status"] == "failed" and not self._keep_saved(
                staging.name, None, lambda text, rid=staging.name: self.store.append_log(rid, text)
            ):
                continue  # tried again when the project is opened next
            saved_rows.settled(staging)

    def _with_saved(
        self, run_id: str, node: Node, kept: saved_rows.Kept | None, staged: str | None, res: ExecResult
    ) -> str | None:
        """The rows to commit for a run that succeeded: the kept rows it started
        from, what it saved, then what it returned, the later winning. Blocking."""
        sources = [*([kept.file] if kept else []), *saved_rows.of_run(self._staging(run_id)).files]
        if not sources:
            return staged
        if staged is not None and res.rows:
            sources.append(staged)
        gone = normalize_drop_partitions(res.drop_partitions or []) if kept else []
        dest = self._staging(run_id) / "all-rows.parquet"
        dest.parent.mkdir(parents=True, exist_ok=True)
        saved_rows.combine(sources, dest, node.partition_by or "", (node.key or None) if node.merge else None, without=gone)
        return str(dest)

    def _build_search_index(
        self,
        name: str,
        raw_cfg: Any,
        *,
        kind: str | None,
        artifact_path: str | None,
        run_stub: dict[str, Any] | None = None,
        manifest_files_override: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any] | None:
        """Build and upload a node's declarative search sidecar (if ``search=...`` is declared)."""
        from .search_index import SearchConfigError, build_search_index

        if not raw_cfg:
            return None
        if kind != "table":
            raise SearchConfigError(f"{name} declares search=..., so it must return a table (got {kind or 'none'})")
        parquet_paths: list[Path] = []
        if manifest_files_override is not None:
            # Match store.manifest_files()'s deterministic ORDER BY file so doc_id ordering agrees.
            ordered = sorted(manifest_files_override, key=lambda f: str(f["file"]))
            parquet_paths = [Path(p) for f in ordered if (p := self._local_file(f["file"]))]
        elif run_stub is not None and run_stub.get("partition_by"):
            files = self.manifest_files(run_stub)
            parquet_paths = [Path(p) for f in files if (p := self._local_file(f["file"]))]
        elif artifact_path:
            local_p = self._local_file(artifact_path)
            if local_p:
                parquet_paths = [Path(local_p)]
        out_dir = self.project.state_dir / "artifacts" / name
        meta = build_search_index(
            parquet_paths,
            raw_cfg,
            out_dir,
            project_root=self.project.root,
            remote_store=artifact_store() is not None,
        )
        if meta and meta.get("rel_path"):
            self._upload(meta["rel_path"])
        return meta

    def _commit_source_files(
        self,
        run_id: str,
        name: str,
        params_key: str,
        source_files: list[dict[str, Any]],
        *,
        source_dir: Path,
    ) -> None:
        """Persist attached source files produced by a Python node run into
        ``.exuvia/artifacts/<node>/files/``, upload to S3, and record in store (#737)."""
        dest_dir = self.project.state_dir / "artifacts" / name / "files"
        dest_dir.mkdir(parents=True, exist_ok=True)
        now = time.time()
        records: list[dict[str, Any]] = []
        for sf in source_files:
            local_name = sf.get("local_name")
            if not local_name or local_name != Path(local_name).name:  # a node said it: a name, never a path
                continue
            src = source_dir / "files" / local_name
            dst = dest_dir / local_name
            if src.resolve() != dst.resolve() and src.is_file():
                if not dst.is_file():
                    shutil.copy2(src, dst)
            if not dst.is_file():
                continue
            rel = self._rel(str(dst))
            if not rel:
                continue
            self._upload(rel)
            records.append({
                "id": sf["id"],
                "run_id": run_id,
                "node": name,
                "params_key": params_key,
                "source_key": sf.get("source_key"),
                "filename": sf["filename"],
                "media_type": sf["media_type"],
                "size": int(sf["size"]),
                "sha256": sf["sha256"],
                "rel_path": rel,
                "created_at": now,
            })
        if records:
            self.store.add_source_files(records)

    def _collect_input_files(
        self,
        direct_deps: list[str],
        found: dict[tuple[str, str], dict[str, Any]],
        dep_keys: dict[str, str],
    ) -> dict[str, dict[str, Any]]:
        """Collect non-expired source files attached to direct upstream inputs,
        with the ones this process holds; the rest are fetched as they are opened (#852)."""
        input_files: dict[str, dict[str, Any]] = {}
        for dep in direct_deps:
            ls = found.get((dep, dep_keys[dep]))
            if ls is None or ls.get("expired_at") is not None:
                continue
            if (folder := self.graph.nodes.get(dep)) is not None and folder.files:
                # By what the folder lists: its records move on to the next version's run when one lands.
                recs = self.store.source_files_by_id(r["file_id"] for r in folders.rows_of(self, ls))
            elif self.is_partitioned(ls):
                recs = self.store.source_files_for_node(dep, dep_keys[dep])
            else:
                recs = [
                    r for r in self.store.source_files_for_run(ls["id"])
                    if r.get("expired_at") is None
                ]
            for rec in recs:
                local = self.project.root / rec["rel_path"]
                here = local.is_file()
                if here:
                    with suppress(OSError):
                        os.utime(local)  # not swept from the cache while the run may read it
                elif artifact_store() is None or artifact_key(self.project.root.name, rec["rel_path"]) is None:
                    continue
                input_files[rec["id"]] = {
                    # Not here: fetched from the bucket if the node opens it (fetch_input_file).
                    "path": str(local) if here else None,
                    "filename": rec["filename"],
                    "media_type": rec["media_type"],
                    "size": int(rec["size"]),
                    "sha256": rec["sha256"],
                }
        return input_files

    def fetch_input_file(self, file_id: str) -> str:
        """The local path of a source file a running node opens, downloaded
        first when it is only in the bucket. FileNotFoundError when it is gone. Blocking."""
        recs = self.store.source_files_by_id([file_id])
        path = self._local_file(recs[0]["rel_path"]) if recs else ""
        if not path or not Path(path).is_file():
            raise FileNotFoundError(f"source file {file_id} is no longer available")
        return path

    def project_instance(self) -> str:
        """Opaque, server-managed instance ID for this project (#585).

        On a hub, ``Hub.get`` sets ``self.project_instance_id`` from the hub DB
        (``ProjectInstanceStore``). In standalone ``exuvia serve`` mode, an
        opaque ID is generated once in ``.exuvia/project-instance`` (mode 0600,
        excluded from editable files and exports).
        """
        if self.project_instance_id:
            return self.project_instance_id
        path = self.project.state_dir / "project-instance"
        try:
            existing = path.read_text(encoding="utf-8").strip()
            if existing:
                self.project_instance_id = existing
                return existing
        except OSError:
            pass
        new_id = secrets.token_hex(16)
        self.project.state_dir.mkdir(parents=True, exist_ok=True)
        import tempfile

        fd, tmp_name = tempfile.mkstemp(dir=self.project.state_dir, prefix=".project-instance-", suffix=".tmp")
        tmp = Path(tmp_name)
        try:
            with suppress(OSError):
                os.chmod(tmp, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(new_id + "\n")
                f.flush()
            try:
                os.link(tmp, path)
            except FileExistsError:
                existing = path.read_text(encoding="utf-8").strip()
                if existing:
                    self.project_instance_id = existing
                    return existing
            except OSError:
                os.replace(tmp, path)
        finally:
            with suppress(OSError):
                tmp.unlink(missing_ok=True)
        self.project_instance_id = new_id
        return new_id

    def _active_project_key(self) -> str:
        return self.project_id or self.project.root.name

    def _register_active_attempt(self, meta: dict[str, Any]) -> None:
        if self.active_attempts is not None:
            ttl = self.run_identity.ttl if self.run_identity is not None else run_identity.DEFAULT_TTL
            self.active_attempts.register(self._active_project_key(), meta, ttl=ttl)
            return
        with self._active_attempts_lock:
            self._active_attempts[meta["run_id"]] = meta

    def _clear_active_attempt(self, run_id: str, attempt: int) -> None:
        if self.active_attempts is not None:
            self.active_attempts.clear(self._active_project_key(), run_id, attempt=attempt)
            return
        with self._active_attempts_lock:
            cur = self._active_attempts.get(run_id)
            if cur is not None and cur.get("attempt") == attempt:
                del self._active_attempts[run_id]

    def _get_active_attempt(self, run_id: str) -> dict[str, Any] | None:
        if self.active_attempts is not None:
            return self.active_attempts.get(self._active_project_key(), run_id)
        with self._active_attempts_lock:
            active = self._active_attempts.get(run_id)
            return dict(active) if active is not None else None

    def verify_live_attempt(self, claims: dict[str, Any]) -> tuple[bool, str]:
        """Verify that a signed run-identity assertion belongs to a currently
        running attempt whose subject and (for schedules) original approval
        remain valid right now (#584). Returns ``(is_active, safe_reason)``.
        """
        sub = claims.get("sub")
        node = claims.get("node")
        run_id = claims.get("run_id")
        attempt = claims.get("attempt")
        trigger = claims.get("trigger")
        aud = claims.get("aud")
        jti = claims.get("jti")
        delegated = bool(claims.get("delegated"))
        claimed_instance = claims.get("project_instance")
        if (
            not isinstance(sub, str)
            or not isinstance(node, str)
            or not isinstance(run_id, str)
            or isinstance(attempt, bool)
            or not isinstance(attempt, int)
            or not isinstance(trigger, str)
            or not isinstance(aud, str)
            or not isinstance(jti, str)
        ):
            return False, "state_unavailable"
        if claimed_instance != self.project_instance():
            return False, "project_mismatch"

        run = self.store.run(run_id)
        if run is None or run.get("node") != node:
            return False, "run_not_found"
        if run_id in self._cancelled or run.get("status") == "cancelled":
            return False, "run_cancelled"
        if run.get("status") in ("success", "cached", "failed"):
            return False, "run_completed"

        active = self._get_active_attempt(run_id)
        if active is None:
            return False, "attempt_not_running"
        if active["attempt"] != attempt:
            return False, ("attempt_superseded" if active["attempt"] > attempt else "attempt_not_running")
        if active["node"] != node or active["trigger"] != trigger or active["sub"] != sub:
            return False, "subject_mismatch"
        if active["jtis_by_aud"].get(aud) != jti:
            return False, "attempt_not_running"
        if run.get("status") != "running":
            return False, "attempt_not_running"

        if self.user_lookup is not None:
            user = self.user_lookup(sub)
            if user is None or user.disabled:
                return False, "user_disabled"
            if self.user_role is not None and not at_least(self.user_role(user), "editor"):
                return False, "access_lost"

        if trigger in delegation.USER_TRIGGERS:
            if delegated or run.get("started_by_user") != sub:
                return False, "subject_mismatch"
            return True, "active"

        if trigger == "schedule":
            if not delegated or run.get("authorized_by_user") != sub:
                return False, "subject_mismatch"
            ev = delegation.evaluate(self, node)
            if ev["status"] != "active":
                reason_map = {
                    "revoked": "delegation_revoked",
                    "user_disabled": "user_disabled",
                    "access_lost": "access_lost",
                    "policy_violation": "policy_violation",
                }
                return False, reason_map.get(ev.get("reason") or "", "delegation_inactive")
            ev_user = ev.get("_user")
            if ev_user is None or ev_user.id != sub:
                return False, "subject_mismatch"
            # Revoking and re-granting approval must NOT revive an earlier attempt (#584).
            if (
                ev.get("authorized_at") != active.get("approval_authorized_at")
                or ev.get("approved_code_hash") != active.get("approval_code_hash")
            ):
                return False, "delegation_reauthorized"
            return True, "active"

        return False, "unsupported_trigger"

    def _attempt_run_identity(
        self, run_id: str, node: Node, attempt: int
    ) -> tuple[dict[str, Any] | None, list[dict[str, Any]], list[str], dict[str, Any] | None]:
        """Derive trusted per-attempt run identity strictly from hub state
        (#576, #577, #584, #585). Returns ``(payload_for_spec, redaction_rows,
        log_notes, active_attempt_meta)``.

        * Manual / backfill / agent / MCP runs use the signed-in caller,
          re-verified live (not disabled, still has edit access).
        * Scheduled runs require an active, live-verified schedule
          authorization for this exact node (never inherited from upstream
          or another node). When a delegated authorization is paused, the
          cron still runs without an identity proof so any protected service
          call fails cleanly without falling back to a shared account.
        * Cascades, live view refreshes, pushes, and runs_on desktop runners
          never receive hub run-identity assertions.
        """
        run = self.store.run(run_id)
        trigger = run["trigger"] if run else "manual"
        actor: Any = None
        delegated = False
        approval_authorized_at: float | None = None
        approval_code_hash: str | None = None
        reason: str | None = None
        notes: list[str] = []

        if trigger == "schedule":
            auth_uid = run.get("authorized_by_user") if run else None
            ev = delegation.evaluate(self, node.name)
            if auth_uid and ev["status"] == "active" and ev["_user"] is not None and ev["_user"].id == auth_uid:
                actor = ev["_user"]
                delegated = True
                approval_authorized_at = ev.get("authorized_at")
                approval_code_hash = ev.get("approved_code_hash")
            elif ev["status"] == "paused":
                reason = ev["message"]
                notes.append(f"exuvia: {ev['message']} Running without delegated identity.\n")
            elif auth_uid:
                # Authorization was cleared or changed to a different user between queue and attempt.
                reason = f"delegated schedule authorization for {node.name!r} is no longer valid"
                notes.append(f"exuvia: {reason}. Running without delegated identity.\n")
            else:
                reason = (
                    f"scheduled node {node.name!r} is not authorized to run with a user's identity: "
                    "authorize it in Settings → Schedule"
                )
        elif trigger in delegation.USER_TRIGGERS:
            uid = run.get("started_by_user") if run else None
            if uid and self.user_lookup is not None:
                user = self.user_lookup(uid)
                if user is None or user.disabled:
                    reason = "the user who started this run is disabled or no longer exists"
                elif self.user_role is not None and not at_least(self.user_role(user), "editor"):
                    reason = "the user who started this run does not have edit access to this project"
                else:
                    actor = user
            else:
                reason = "this run has no signed-in user identity (sign in with EXUVIA_AUTH=headers or oidc)"
        else:
            reason = f"runs triggered by {trigger!r} do not carry a user's identity"

        if self.run_identity is None:
            return None, [], notes, None
        audiences = list(self.run_identity.audiences)
        if node.runs_on:
            return (
                {
                    "enabled": True,
                    "audiences": audiences,
                    "tokens": {},
                    "reason": "desktop runner (runs_on) nodes do not receive hub run-identity assertions",
                },
                [],
                notes,
                None,
            )
        if actor is None:
            return (
                {"enabled": True, "audiences": audiences, "tokens": {}, "reason": reason},
                [],
                notes,
                None,
            )
        project_id = self.project_id or self.project.root.name
        project_instance = self.project_instance()
        jtis_by_aud = {aud: secrets.token_hex(16) for aud in audiences}
        tokens = {
            aud: self.run_identity.mint(
                user=actor,
                project=project_id,
                project_instance=project_instance,
                node=node.name,
                run_id=run_id,
                attempt=attempt,
                trigger=trigger,
                delegated=delegated,
                audience=aud,
                jti=jtis_by_aud[aud],
            )
            for aud in audiences
        }
        redaction_rows = [
            {"name": f"__run_identity_{i}", "secret": True, "readable": True, "value": tok}
            for i, tok in enumerate(tokens.values())
        ]
        active_meta = {
            "run_id": run_id,
            "attempt": int(attempt),
            "node": node.name,
            "trigger": trigger,
            "delegated": bool(delegated),
            "sub": actor.id,
            "project": project_id,
            "project_instance": project_instance,
            "jtis_by_aud": jtis_by_aud,
            "approval_authorized_at": approval_authorized_at,
            "approval_code_hash": approval_code_hash,
        }
        return (
            {"enabled": True, "audiences": audiences, "tokens": tokens},
            redaction_rows,
            notes,
            active_meta,
        )

    def _save_state(self, run_id: str, name: str, res: ExecResult, full_refresh: bool) -> None:
        """Keep what a successful run left in exuvia.state() for the node's
        next run. After the run is recorded: a crash between the two runs
        the node again from its old state (the same rows twice, which a
        partitioned node writes once), never past rows it didn't store."""
        if res.state is None and not full_refresh:
            return
        data = res.state or {}
        if res.state is None and not (self.store.node_state(name) or {}).get("data"):
            return  # a full refresh of a node that keeps nothing
        try:
            self.store.set_node_state(name, data, run_id=run_id)
        except Exception as e:  # noqa: BLE001 - the records database: the output is stored, say so in the log
            self.store.append_log(run_id, f"exuvia: the node's state was not saved: {type(e).__name__}: {e}\n")
            return
        self.store.append_log(run_id, f"exuvia: state saved ({len(data)} key{'s' if len(data) != 1 else ''})\n")

    async def _published(self, run_id: str, res: ExecResult, params: dict[str, Any]) -> None:
        """What a node published, now that its run succeeded: its posts are
        kept (timeline.py) and its emails sent (mail.send_run)."""
        if res.posts:
            await asyncio.to_thread(timeline.record, self, run_id, res.posts, params)
        if res.emails:
            await asyncio.to_thread(mail.send_run, self, run_id, res.emails, params)

    def _place(self, node: Node) -> tuple[str, Executor]:
        """Where an attempt of ``node`` runs, as its record says
        (``boundary``), and the executor for it. Asked for every attempt, so
        an admin's change holds from the next one. ``Refused`` when it may
        not run anywhere it could. Blocking (the hub's database)."""
        if node.connection:  # the hub's own reader, which runs no project code (sources.py)
            return "database", self.executor
        local = isinstance(self.executor, LocalExecutor)
        pool = self.isolation(local and not node.runs_on) if self.isolation is not None else None
        if node.runs_on:
            if pool is not None:
                raise Refused(
                    f"This project must run in the isolated worker pool {pool.name}, and runs_on={node.runs_on!r} would "
                    "hand the run to a person's machine: take runs_on out of the node."
                )
            return f"runner:{node.runs_on}", self.executor
        if pool is not None:
            executor = self._pool_executors.get(pool) or self._pool_executors.setdefault(
                pool, RemoteExecutor(pool.url, pool.token, contained=True, pool=pool.name))
            return f"pool:{pool.name}", executor
        return "server" if local else "none" if isinstance(self.executor, NoExecutor) else "executor", self.executor

    def _on_runner(
        self, node: Node, req: ExecRequest, on_log: Callable[[str], None], private_to: str | None = None
    ) -> ExecResult:
        """Hand a runs_on node's run to a runner (runners.py) and wait for
        it. ``private_to``: the one person who may see the run's output, and
        so the only one whose machine may be sent its inputs."""
        if self.runners is None:
            return ExecResult(
                ok=False,
                error=f"{node.name} runs on a runner labelled {node.runs_on}: only a served project "
                "(exuvia serve, exuvia hub) can hand it to one",
            )
        files = runners_mod.run_files(self.project.root, node.path, node.helpers)
        return self.runners.execute(
            self.project_id, node.runs_on or "", req, files, on_log,
            only_uid=private_to if (req.inputs or req.input_files) else None,
        )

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
            self.progress.finish(run_id)
            loop, wake = waiting
            loop.call_soon_threadsafe(wake.set)
            return True
        entry = self._run_tasks.get(run_id)
        if entry is not None:
            self.progress.finish(run_id)
            loop, task = entry
            loop.call_soon_threadsafe(self._cancel_on_loop, run_id, task)
            return True
        if self._run_executors.get(run_id, self.executor).cancel(run_id) or (self.runners is not None and self.runners.cancel(run_id)):
            self.progress.finish(run_id)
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
            executor = self._run_executors.get(run_id, self.executor)
            threading.Thread(target=executor.cancel, args=(run_id,), daemon=True).start()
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
            ev = delegation.evaluate(self, node.name)
            auth_for = (
                {node.name: (ev["_user"].name, ev["_user"].id)}
                if ev["status"] == "active" and ev["_user"] is not None
                else None
            )
            # The clock started it, not whoever called /api/schedule/tick.
            self.spawn(
                self.run(
                    [node.name], params=self._slot_params(slot), force={node.name}, trigger="schedule",
                    authorized_for=auth_for,
                ),
                context=Context(),
            )
        if clock_moved:
            self.bus.publish({"type": "graph"})
        return due

    def schedule(self, upcoming: int = 5, now: float | None = None) -> dict[str, Any]:
        """The project's schedule at a glance: every node with a cron, soonest
        first, with its next ``upcoming`` fire times (none while paused or
        broken), its last scheduled run, its optional delegated identity
        authorization, and the nodes a new output from it cascades to; and the
        live nodes, which run when a view that depends on them is opened rather
        than on a clock. Times are Unix seconds; ``timezone`` is the clock the
        crons are read on (null: the host's)."""
        now = time.time() if now is None else now
        g = self.graph
        paused = self.store.paused()
        states = self.store.schedule_states()
        auths = self.store.schedule_authorizations()
        status = self.status()
        scheduled_names = [node.name for node in g.nodes.values() if node.schedule]
        live_names = [node.name for node in g.nodes.values() if node.live is not None]
        last_scheduled = self.store.last_by_triggers(scheduled_names, "schedule")
        last_live = self.store.last_by_triggers(live_names, "live")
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
            auth_info = delegation.public(delegation.evaluate(self, node.name, record=auths.get(node.name)))
            nodes.append({
                "name": node.name,
                "cron": node.schedule,
                "source": node.schedule_source,
                "paused": node.name in paused,
                "overlap": node.overlap,
                "next": times[0] if times else None,
                "upcoming": times,
                "last": last_scheduled.get(node.name),
                "cascades": sorted(self._cascade_set([node.name])),
                "state": status.get(node.name, {}).get("state"),
                "parse_error": node.parse_error,
                "authorization": auth_info,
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
                "last": last_live.get(node.name),
                "state": status.get(node.name, {}).get("state"),
            })
        return {
            "timezone": self.project.config.get("timezone"),
            "scheduler": scheduler_mode(),
            "can_authorize": self.user_lookup is not None,
            "run_identity_enabled": self.run_identity is not None,
            "output_policy": delegation.output_policy(),
            "restricted_outputs": self.store.restricted_summary(),
            "nodes": nodes,
            "live": sorted(live, key=lambda n: n["name"]),
        }

    def clear_restricted_outputs(self) -> dict[str, Any]:
        """Delete all private delegated runs, their unreferenced artifacts
        (local and remote), derived ``node_state``, and timeline posts so the
        project can safely be shared under ``EXUVIA_DELEGATED_OUTPUT_POLICY=private`` (#588)."""
        from . import outputs as _outputs
        from . import search_index as _search_index
        from .artifacts import artifact_key, artifact_store, memory_cache

        cleared = self.store.clear_restricted_data()
        saved_rows.forget_private(self.project.state_dir)
        unreferenced: list[str] = cleared.pop("unreferenced_paths", [])
        store = artifact_store()
        pid = self.project_id or self.project.root.name
        files_deleted = 0
        deleted_abs: list[str] = []
        for rel in unreferenced:
            local = self.project.root / rel
            deleted_abs.append(str(local.resolve()))
            if local.is_file():
                with suppress(OSError):
                    local.unlink(missing_ok=True)
                    files_deleted += 1
            if store is not None:
                key = artifact_key(pid, rel)
                if key:
                    with suppress(Exception):
                        store.delete(key)
        _outputs.invalidate_project(self.project.root.name)
        memory_cache().drop_project(pid)
        _search_index.evict_search_cache([*unreferenced, *deleted_abs])
        self.bus.publish({"type": "graph"})
        return {"ok": True, **cleared, "files_deleted": files_deleted}

    def schedule_authorization(self, name: str) -> dict[str, Any]:
        """Delegated schedule authorization status for ``name``, including
        covered files, who authorized it, any pause reason and who can see the
        project's saved outputs."""
        self.graph = self.project.load()
        if name not in self.graph.nodes:
            raise KeyError(f"no node named {name}")
        return delegation.public(delegation.evaluate(self, name))

    def authorize_schedule(self, name: str, *, code_hash: str | None = None) -> dict[str, Any]:
        """Authorize scheduled node ``name`` to run with the signed-in editor's
        identity across edits. An optional hash guards the approval preview."""
        self.graph = self.project.load()
        node = self.graph.nodes.get(name)
        if node is None:
            raise KeyError(f"no node named {name}")
        if node.push:
            raise ValueError(f"{name} is a push node and does not run on a schedule")
        if not node.schedule:
            raise ValueError(f"{name} has no schedule: give it a cron schedule before authorizing it")
        if node.parse_error:
            raise ValueError(f"{name} has a syntax or configuration error: {node.parse_error}")
        if self.user_lookup is None:
            raise ValueError(
                "delegated schedules require per-user sign-in (EXUVIA_AUTH=headers or oidc)"
            )
        ident = auth.current()
        if ident is None or not ident.uid:
            raise PermissionError("sign in as a user to authorize a schedule to run with your identity")
        user = self.user_lookup(ident.uid)
        if user is None or user.disabled:
            raise PermissionError("your account is disabled or unknown")
        if self.user_role is not None and not at_least(self.user_role(user), "editor"):
            raise PermissionError("you need edit access to this project to authorize a schedule")
        if delegation.output_policy() == "private":
            vis = (
                self.visibility_info(user.id)
                if self.visibility_info is not None
                else delegation.default_visibility(identifies_people=self.user_lookup is not None)
            )
            if not vis.get("enforceable", True) or vis.get("shared"):
                raise PermissionError(
                    vis.get("policy_error")
                    or "Delegated output policy (EXUVIA_DELEGATED_OUTPUT_POLICY=private) requires a private project."
                )
        files = delegation.covered_files(self.project.root, self.graph, name, store=self.store)
        cur_hash = delegation.code_hash(files)
        if code_hash is not None and code_hash != cur_hash:
            raise RuntimeError(
                "The project changed since you opened this view. Review the updated files and try again."
            )
        self.store.set_schedule_authorization(
            name,
            user_id=user.id,
            user_name=user.name,
            code_hash=cur_hash,
            covered_files=delegation.file_hashes(files),
        )
        self.bus.publish({"type": "graph"})
        return delegation.public(delegation.evaluate(self, name))

    def revoke_schedule_authorization(self, name: str, *, clear: bool = False) -> dict[str, Any]:
        """Revoke delegated schedule authorization for ``name``. By default
        keeps a paused record (``revoked``) so the UI and logs explain how to
        reauthorize; ``clear=True`` removes the record and returns to an
        ordinary schedule."""
        self.graph = self.project.load()
        if name not in self.graph.nodes:
            raise KeyError(f"no node named {name}")
        if clear:
            self.store.delete_schedule_authorization(name)
        else:
            self.store.revoke_schedule_authorization(name, revoked_by=auth.current_id() or auth.current_uid())
        self.bus.publish({"type": "graph"})
        return delegation.public(delegation.evaluate(self, name))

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
