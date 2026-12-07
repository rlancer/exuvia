"""Back up every project's code to a git repository, from the hub itself.

An admin gives the hub a repository (an ``https://`` URL, or an SSH one) and
a branch, on the admin page. From then on the hub runs ``exuvia mirror``
(mirror.py) for every project into that branch, each project in a folder of
its own, a while after its code changes. What it backs up is the saved code
(code revisions): a file changed on disk while its project was not open is
saved, and backed up, when the project next opens.

* **When.** A save, a code tag made or removed, marks a backup pending, due
  ``EXUVIA_BACKUP_DELAY`` seconds (default 300) after the first save not
  backed up yet, so a burst of edits is one run. A run that fails is tried
  again after 5, 10, 20, 40, then every 60 minutes; three failures in a row
  show the backup as needing attention. "Back up now" runs it at once. A
  project whose code and tags did not change since its last backup is
  skipped without touching the network.
* **Where.** One branch (``exuvia`` by default), never force-pushed: each
  project's commits go under its folder (``--prefix``), named from the
  project's name when it is first backed up (``-2`` on a clash) and never
  changed after, so a renamed project keeps its folder and a deleted
  project's folder is never handed to another. A project can be left out.
* **Deleting a project** first backs it up one last time; when that fails
  the project is not deleted (the error says why), so its history is never
  lost with it. Leave the project out of the backup to delete it anyway.
* **The credential.** One of:

  - a token saved on the admin page (a GitHub fine-grained token with
    Contents: read and write on that one repository, a GitLab project
    token, ...), sealed with the hub's secrets key like secret variables;
  - ``EXUVIA_BACKUP_TOKEN`` (or ``EXUVIA_BACKUP_TOKEN_FILE``), when the
    admin page has none;
  - none: git's own (SSH keys, a credential helper) on the hub's machine;
  - ``EXUVIA_BACKUP_REMOTE``: the host decides where backups go, and the
    admin page cannot change it. A host that keeps credentials out of the
    hub points it at a proxy of its own that adds them on the way
    (``http://git.internal/repo.git``); ``EXUVIA_BACKUP_MANAGE_URL`` is
    where the host's own page for it is, shown as a link.

  The token reaches git as an ``http.extraHeader`` in the git process's
  environment, never on disk, and never in a node's run: runs get no
  ``EXUVIA_*`` variable (pool.py).
* **State** lives beside the hub's groups (``.exuvia/hub.db`` or the shared
  ``EXUVIA_DB``): the settings, each project's folder and last backup, and
  the run state. It does not travel in hub exports (a token sealed with one
  hub's key is no use to another). The local repository is a cache in
  ``EXUVIA_BACKUP_WORK`` (default ``.exuvia/backup`` in the hub's folder):
  delete it any time; the next run fetches what it needs from the remote,
  as little as it can (mirror.py).

The admin page can also download every project's history as one ``git
bundle``, with or without a repository set up.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator

from .db import HubRecordStore
from .mirror import BRANCH, Git, MirrorError, check_prefix, find, mirror

DELAY_ENV = "EXUVIA_BACKUP_DELAY"
REMOTE_ENV = "EXUVIA_BACKUP_REMOTE"
TOKEN_ENV = "EXUVIA_BACKUP_TOKEN"
MANAGE_URL_ENV = "EXUVIA_BACKUP_MANAGE_URL"
WORK_ENV = "EXUVIA_BACKUP_WORK"
WORK_REL = ".exuvia/backup"

DEFAULT_DELAY_S = 300.0
# After the 1st, 2nd, ... failure in a row: the wait before the next try.
BACKOFF_S = (300.0, 600.0, 1200.0, 2400.0, 3600.0)
ATTENTION_AFTER = 3
# How long the loop sleeps when nothing wakes it (a save wakes it at once).
IDLE_CHECK_S = 60.0
ERROR_CHARS = 2000
TOKEN_USER = "x-access-token"

FOLDER = re.compile(r"[^A-Za-z0-9_-]+")
USERNAME = re.compile(r"^[A-Za-z0-9._@+-]{1,100}$")

TABLES = {
    "backup_settings": """create table if not exists backup_settings (
    scope text not null default '' primary key,
    remote text,                   -- null: none yet, or EXUVIA_BACKUP_REMOTE's
    branch text not null,
    username text,                 -- for the token; default x-access-token
    token text,                    -- sealed with the hub's keyring
    enabled integer not null default 0,
    updated_at double precision not null,
    updated_by text
)""",
    "backup_projects": """create table if not exists backup_projects (
    scope text not null default '',
    project text not null,
    folder text not null,          -- given once, never changed after its first backup
    included integer not null default 1,
    head text,                     -- the code and tags last backed up (head_key)
    revision text,                 -- the last revision backed up
    commit_sha text,
    ok integer,                    -- the last attempt's outcome (null: none yet)
    error text,
    attempted_at double precision,
    deleted_at double precision,   -- the project is gone; its folder stays its own
    primary key (scope, project)
)""",
    "backup_state": """create table if not exists backup_state (
    scope text not null default '' primary key,
    pending_since double precision,
    due_at double precision,
    failures integer not null default 0,
    last_run_at double precision,
    last_ok_at double precision,
    last_error text,
    tip text
)""",
}
INDEXES = ("create unique index if not exists backup_projects_folder on backup_projects(scope, folder)",)


class BackupError(ValueError):
    """A setting the hub cannot use; the message says which and why."""


class BackupRefused(RuntimeError):
    """The last backup of a project to be deleted failed: it is kept."""


def delay_s() -> float:
    raw = os.environ.get(DELAY_ENV, "").strip()
    try:
        return max(0.0, float(raw)) if raw else DEFAULT_DELAY_S
    except ValueError:
        return DEFAULT_DELAY_S


def managed_remote() -> str | None:
    """``EXUVIA_BACKUP_REMOTE``: the host's choice of repository, or None."""
    return os.environ.get(REMOTE_ENV, "").strip() or None


def env_token() -> str | None:
    return os.environ.get(TOKEN_ENV, "").strip() or None


def check_remote(remote: str) -> str:
    """A repository URL the admin page may set: ``https://host/path`` with
    no credential in it, or SSH (``ssh://`` or ``git@host:path``)."""
    r = remote.strip()
    if not r or len(r) > 500 or any(c.isspace() for c in r) or r.startswith("-"):
        raise BackupError("the repository is a URL like https://github.com/you/workflows-backup.git")
    if r.startswith("https://"):
        host = r[len("https://"):].split("/", 1)[0]
        if "@" in host:
            raise BackupError("put the token in the token field, not in the URL: the URL is shown to every admin")
        if not host or "/" not in r[len("https://"):]:
            raise BackupError(f"not a repository URL: {r}")
        return r
    if r.startswith("ssh://") or re.fullmatch(r"[A-Za-z0-9._-]+@[A-Za-z0-9.-]+:[^:].*", r):
        return r
    raise BackupError("the repository must be an https:// or SSH URL (http:// would send the token in the clear)")


def check_branch(branch: str) -> str:
    b = branch.strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,99}", b) or ".." in b or b.endswith((".", "/", ".lock")):
        raise BackupError(f"not a branch name: {branch!r}")
    return b


def folder_for(name: str, taken: set[str]) -> str:
    """A folder for a project called ``name``: its slug, ``-2`` and up on a clash."""
    base = FOLDER.sub("-", name.strip().lower()).strip("-_")[:60] or "project"
    if not re.match(r"[A-Za-z0-9_]", base):
        base = f"p{base}"
    folder, n = base, 1
    while folder in taken:
        n += 1
        folder = f"{base}-{n}"
    return folder


def head_key(store: Any) -> str:
    """What the code and tags of a project's store are now: a backup is due
    when this differs from the one last backed up."""
    head = store.code_head()
    tags = ",".join(f"{t['name']}={t['revision']}" for t in sorted(head["tags"], key=lambda t: t["name"]))
    return f"{head['revision'] or ''}|{tags}"


class StoreSource:
    """mirror.py's source over a project's store in this process."""

    def __init__(self, store: Any, where: str):
        self.store = store
        self.where = where

    def revisions_after(self, after: str | None) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        while True:
            page = self.store.code_revisions_after(after, 1000)
            out += page
            if len(page) < 1000:
                return out
            after = page[-1]["id"]

    def source(self, digest: str) -> str | None:
        return self.store.code_source(digest)

    def tags(self) -> list[dict[str, Any]]:
        return self.store.code_tags()


class BackupStore(HubRecordStore):
    TABLES, INDEXES = TABLES, INDEXES
    ARCHIVE_WHAT = "backup settings"

    # -- settings ------------------------------------------------------------------
    def settings(self) -> dict[str, Any] | None:
        rows = self._q("select * from backup_settings where scope=?", (self.scope,))
        return rows[0] if rows else None

    def put_settings(self, values: dict[str, Any], by: str | None, now: float) -> None:
        current = self.settings() or {"remote": None, "branch": BRANCH, "username": None, "token": None, "enabled": 0}
        row = {**{k: current[k] for k in ("remote", "branch", "username", "token", "enabled")}, **values}
        with self.db.transaction():
            self._q("delete from backup_settings where scope=?", (self.scope,))
            self._q(
                "insert into backup_settings (scope, remote, branch, username, token, enabled, updated_at, updated_by) "
                "values (?, ?, ?, ?, ?, ?, ?, ?)",
                (self.scope, row["remote"], row["branch"], row["username"], row["token"], int(bool(row["enabled"])), now, by),
            )

    def clear(self) -> None:
        """Forget the repository and the run state. The folders stay given,
        but every project is backed up again next time."""
        with self.db.transaction():
            self._q("delete from backup_settings where scope=?", (self.scope,))
            self._q("delete from backup_state where scope=?", (self.scope,))
            self.clear_heads()

    def clear_heads(self) -> None:
        """Every project is backed up again next time (another repository or branch)."""
        self._q(
            "update backup_projects set head=null, revision=null, commit_sha=null, ok=null, error=null, "
            "attempted_at=null where scope=?",
            (self.scope,),
        )

    # -- projects ------------------------------------------------------------------
    def projects(self) -> dict[str, dict[str, Any]]:
        return {r["project"]: r for r in self._q("select * from backup_projects where scope=?", (self.scope,))}

    def ensure(self, projects: list[tuple[str, str]]) -> dict[str, dict[str, Any]]:
        """Each of ``projects`` (id, name) with its row, a folder given to a new one."""
        rows = self.projects()
        missing = [(pid, name) for pid, name in projects if pid not in rows or rows[pid]["deleted_at"] is not None]
        if missing:
            with self.db.transaction():
                taken = {r["folder"] for r in self.projects().values()}
                for pid, name in missing:
                    if pid in rows:  # deleted, and a project of that id made again: a folder of its own
                        self._q("delete from backup_projects where scope=? and project=?", (self.scope, pid))
                    folder = folder_for(name, taken)
                    taken.add(folder)
                    self._q(
                        "insert into backup_projects (scope, project, folder, included) values (?, ?, ?, 1)",
                        (self.scope, pid, folder),
                    )
            rows = self.projects()
        return {pid: rows[pid] for pid, _ in projects}

    def set_project(self, project: str, *, included: bool | None = None, folder: str | None = None) -> None:
        row = self.projects().get(project)
        if row is None or row["deleted_at"] is not None:
            raise KeyError(project)
        if folder is not None and folder != row["folder"]:
            if row["revision"] is not None:
                raise BackupError("a folder stays as it is once the project is backed up into it")
            try:
                checked = check_prefix(folder)
            except MirrorError as e:
                raise BackupError(str(e).replace("--prefix takes", "a folder is")) from None
            if checked is None or "/" in checked:
                raise BackupError("a folder is one folder name, like sales")
            if any(r["folder"] == checked for p, r in self.projects().items() if p != project):
                raise BackupError(f"the folder {checked} is another project's")
            self._q("update backup_projects set folder=? where scope=? and project=?", (checked, self.scope, project))
        if included is not None:
            self._q("update backup_projects set included=? where scope=? and project=?", (int(included), self.scope, project))

    def record(self, project: str, *, ok: bool, head: str | None, revision: str | None, commit: str | None,
               error: str | None, now: float) -> None:
        if ok:
            self._q(
                "update backup_projects set ok=1, error=null, head=?, revision=coalesce(?, revision), "
                "commit_sha=coalesce(?, commit_sha), attempted_at=? where scope=? and project=?",
                (head, revision, commit, now, self.scope, project),
            )
        else:
            self._q(
                "update backup_projects set ok=0, error=?, attempted_at=? where scope=? and project=?",
                ((error or "the backup failed")[-ERROR_CHARS:], now, self.scope, project),
            )

    def forget_project(self, project: str, now: float) -> None:
        """The project is deleted: its folder stays taken."""
        self._q("update backup_projects set deleted_at=? where scope=? and project=?", (now, self.scope, project))

    # -- run state -----------------------------------------------------------------
    def state(self) -> dict[str, Any]:
        rows = self._q("select * from backup_state where scope=?", (self.scope,))
        return rows[0] if rows else {
            "pending_since": None, "due_at": None, "failures": 0, "last_run_at": None,
            "last_ok_at": None, "last_error": None, "tip": None,
        }

    def put_state(self, **values: Any) -> None:
        row = {**self.state(), **values}
        cols = ("pending_since", "due_at", "failures", "last_run_at", "last_ok_at", "last_error", "tip")
        with self.db.transaction():
            self._q("delete from backup_state where scope=?", (self.scope,))
            self._q(
                f"insert into backup_state (scope, {', '.join(cols)}) values (?{', ?' * len(cols)})",
                (self.scope, *(row[c] for c in cols)),
            )


@dataclass
class Outcome:
    ok: bool
    error: str | None
    projects: list[dict[str, Any]]


class Backup:
    """The hub's backup: settings, the run loop and its state. ``hub`` gives
    the projects (``ids``, ``project_name``, ``_ctxs``) and the keyring."""

    def __init__(self, hub: Any, store: BackupStore, work: Path | None = None):
        self.hub = hub
        self.store = store
        configured = os.environ.get(WORK_ENV, "").strip()
        self.work = Path(configured) if configured else (work or hub.root / WORK_REL)
        self._task: asyncio.Task[None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake: asyncio.Event | None = None
        self._run_lock = asyncio.Lock()
        self._sync_lock = threading.Lock()
        self.running = False

    # -- settings ------------------------------------------------------------------
    def remote(self, settings: dict[str, Any] | None = None) -> str | None:
        managed = managed_remote()
        if managed:
            return managed
        settings = self.store.settings() if settings is None else settings
        return settings["remote"] if settings else None

    def enabled(self, settings: dict[str, Any] | None = None) -> bool:
        settings = self.store.settings() if settings is None else settings
        return bool(settings and settings["enabled"] and self.remote(settings))

    def configure(self, *, remote: str | None = None, branch: str | None = None, username: str | None = None,
                  token: str | None = None, enabled: bool | None = None, by: str | None = None) -> None:
        """Change the settings; a value left None stays as it is. ``token``
        "" removes the saved one, ``username`` "" goes back to the default."""
        values: dict[str, Any] = {}
        current = self.store.settings()
        if remote is not None:
            if managed_remote():
                raise BackupError(f"this hub's host sets where backups go ({REMOTE_ENV})")
            values["remote"] = check_remote(remote) if remote.strip() else None
        if branch is not None:
            values["branch"] = check_branch(branch)
        if username is not None:
            u = username.strip()
            if u and not USERNAME.fullmatch(u):
                raise BackupError("the user name has letters, digits and . _ @ + - only")
            values["username"] = u or None
        if token is not None:
            t = token.strip()
            if any(c.isspace() for c in t) or len(t) > 1000:
                raise BackupError("that does not look like a token")
            values["token"] = self.hub.keyring.seal(t) if t else None
        if enabled is not None:
            values["enabled"] = enabled
        merged = {**(current or {"remote": None, "branch": BRANCH, "enabled": 0}), **values}
        if merged.get("enabled") and not (managed_remote() or merged.get("remote")):
            raise BackupError("give the repository to back up to first")
        moved = current is not None and (
            ("remote" in values and values["remote"] != current["remote"])
            or ("branch" in values and values["branch"] != current["branch"])
        )
        self.store.put_settings(values, by, time.time())
        if moved:
            # Another repository or branch has none of it: back up every project.
            self.store.clear_heads()
        if self.enabled():
            self.mark_pending(due_now=enabled is True or moved)

    def disconnect(self) -> None:
        self.store.clear()

    def _token(self, settings: dict[str, Any] | None) -> str | None:
        if managed_remote():
            return None  # the host's proxy authorizes
        if settings and settings["token"]:
            return self.hub.keyring.open(settings["token"])
        return env_token()

    def git_env(self, settings: dict[str, Any] | None) -> dict[str, str]:
        """The environment of the git processes of a run: no prompt, and the
        token, if any, as an Authorization header for this run only."""
        env = {"GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "", "SSH_ASKPASS": ""}
        token = self._token(settings)
        if token:
            user = (settings or {}).get("username") or TOKEN_USER
            basic = base64.b64encode(f"{user}:{token}".encode()).decode()
            env |= {
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": "http.extraHeader",
                "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
            }
        return env

    # -- what the admin page shows -----------------------------------------------------
    def status(self) -> dict[str, Any]:
        settings = self.store.settings()
        state = self.store.state()
        rows = self.store.ensure([(pid, self.hub.project_name(pid)) for pid in self.hub.ids()])
        projects = [
            {
                "id": pid, "name": self.hub.project_name(pid), "folder": r["folder"], "included": bool(r["included"]),
                "ok": None if r["ok"] is None else bool(r["ok"]), "error": r["error"], "revision": r["revision"],
                "commit": r["commit_sha"], "attempted_at": r["attempted_at"],
                "folder_fixed": r["revision"] is not None,
            }
            for pid, r in rows.items()
        ]
        managed = managed_remote()
        return {
            "enabled": self.enabled(settings),
            "remote": None if managed else (settings or {}).get("remote"),
            "managed": managed is not None,
            "manage_url": os.environ.get(MANAGE_URL_ENV, "").strip() or None,
            "branch": (settings or {}).get("branch") or BRANCH,
            "username": (settings or {}).get("username"),
            "token": "saved" if settings and settings["token"] else ("environment" if env_token() and not managed else None),
            "pending": state["due_at"] is not None,
            "due_at": state["due_at"],
            "running": self.running,
            "failures": state["failures"],
            "attention": state["failures"] >= ATTENTION_AFTER,
            "last_run_at": state["last_run_at"],
            "last_ok_at": state["last_ok_at"],
            "last_error": state["last_error"],
            "tip": state["tip"],
            "projects": projects,
            "git": find("git") is not None,
        }

    # -- when -----------------------------------------------------------------------------
    def note_saved(self, project_id: str) -> None:
        """A project's code or tags changed (any thread): a backup is due in a while."""
        try:
            if self.enabled():
                self.mark_pending()
        except Exception as e:  # noqa: BLE001 - a save never fails because of the backup
            print(f"exuvia: backup: could not note a save of {project_id}: {e}", file=sys.stderr)

    def mark_pending(self, due_now: bool = False) -> None:
        now = time.time()
        state = self.store.state()
        if due_now:
            self.store.put_state(pending_since=state["pending_since"] or now, due_at=now)
        elif state["due_at"] is None:
            self.store.put_state(pending_since=now, due_at=now + delay_s())
        else:
            return
        self._poke()

    def _poke(self) -> None:
        loop, wake = self._loop, self._wake
        if loop is not None and wake is not None and not loop.is_closed():
            loop.call_soon_threadsafe(wake.set)

    def due_at(self) -> float | None:
        """When the pending backup runs (None: none pending), for a host that
        stops an idle hub and has to wake it for this."""
        return self.store.state()["due_at"] if self.enabled() else None

    def start(self) -> None:
        if self._task is None:
            self._loop = asyncio.get_running_loop()
            self._wake = asyncio.Event()
            self._task = asyncio.create_task(self._run_forever())

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _run_forever(self) -> None:
        assert self._wake is not None
        while True:
            due = await asyncio.to_thread(self.due_at)
            now = time.time()
            if due is not None and due <= now:
                try:
                    await self.run()
                except Exception as e:  # noqa: BLE001 - the loop goes on; run() records what it can
                    print(f"exuvia: backup failed: {type(e).__name__}: {e}", file=sys.stderr)
                continue
            wait = IDLE_CHECK_S if due is None else min(IDLE_CHECK_S, max(0.0, due - now))
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=wait)
            except asyncio.TimeoutError:
                pass

    # -- a run ----------------------------------------------------------------------------
    async def run(self, only: list[str] | None = None, *, force: bool = False) -> Outcome:
        """Back up the projects whose code changed since their last backup
        (``only``: those, ``force``: even unchanged). With ``only``, the
        pending backup of the others stays pending."""
        async with self._run_lock:
            self.running = True
            try:
                return await asyncio.to_thread(self._run_sync, only, force)
            finally:
                self.running = False

    def _run_sync(self, only: list[str] | None, force: bool) -> Outcome:
        with self._sync_lock:
            now = time.time()
            settings = self.store.settings()
            if not self.enabled(settings):
                if only is None:
                    self.store.put_state(pending_since=None, due_at=None)
                return Outcome(True, None, [])
            assert settings is not None
            remote = self.remote(settings)
            assert remote is not None
            ids = [pid for pid in self.hub.ids() if only is None or pid in only]
            rows = self.store.ensure([(pid, self.hub.project_name(pid)) for pid in ids])
            results: list[dict[str, Any]] = []
            error: str | None = None
            try:
                repo = self._repo(remote, settings["branch"])
            except (MirrorError, OSError) as e:
                repo, error = None, str(e)
            if repo is not None:
                env = self.git_env(settings)
                for pid, row in rows.items():
                    if not row["included"]:
                        continue
                    result = self._one(pid, row, repo, remote, settings["branch"], env, force, now)
                    if result is not None:
                        results.append(result)
            ok = error is None and all(r["ok"] for r in results)
            message = error or "; ".join(f"{r['folder']}: {r['error']}" for r in results if not r["ok"])
            if only is not None:
                # Some projects only (one about to be deleted): each one's row
                # says how it went; the regular run's state is left as it is.
                return Outcome(ok, None if ok else message[:ERROR_CHARS], results)
            state = self.store.state()
            if ok:
                tip = next((r["commit"] for r in reversed(results) if r.get("commit")), state["tip"])
                self.store.put_state(pending_since=None, due_at=None, failures=0, last_run_at=now,
                                     last_ok_at=now, last_error=None, tip=tip)
            else:
                failures = state["failures"] + 1
                wait = BACKOFF_S[min(failures, len(BACKOFF_S)) - 1]
                self.store.put_state(
                    pending_since=state["pending_since"] or now, due_at=now + wait, failures=failures,
                    last_run_at=now, last_error=message[-ERROR_CHARS:],
                )
            return Outcome(ok, None if ok else message[:ERROR_CHARS], results)

    def _one(self, pid: str, row: dict[str, Any], repo: Path, remote: str, branch: str, env: dict[str, str],
             force: bool, now: float) -> dict[str, Any] | None:
        """Back up one project; None when it had nothing new."""
        with self._project_store(pid) as store:
            try:
                head = head_key(store)
            except Exception as e:  # noqa: BLE001 - an unreadable project is that project's failure
                head, error = None, f"its records could not be read: {e}"
            else:
                if not force and row["ok"] and row["head"] == head:
                    return None
                error = None
            revision = commit = None
            if head is not None:
                try:
                    out = mirror(StoreSource(store, pid), repo, branch=branch, remote=remote, prefix=row["folder"], env=env)
                    revision = store.code_head()["revision"]
                    commit = out["tip"] if out["commits"] else row["commit_sha"]
                except MirrorError as e:
                    error = str(e)
        ok = error is None
        self.store.record(pid, ok=ok, head=head, revision=revision, commit=commit, error=error, now=now)
        return {"id": pid, "folder": row["folder"], "ok": ok, "revision": revision, "commit": commit, "error": error}

    @contextmanager
    def _project_store(self, pid: str) -> Iterator[Any]:
        ctx = self.hub._ctxs.get(pid)
        if ctx is not None:
            yield ctx.ws.store
            return
        from .project import Project
        from .store import open_store

        store = open_store(Project(self.hub.root / pid))
        try:
            yield store
        finally:
            store.close()

    def _repo(self, remote: str, branch: str) -> Path:
        """The local bare repository for this remote and branch (a cache)."""
        if find("git") is None:
            raise MirrorError("the hub's machine has no git: install it to back up")
        key = hashlib.sha256(f"{remote}\n{branch}".encode()).hexdigest()[:16]
        repo = self.work / f"{key}.git"
        if not (repo / "HEAD").is_file():
            shutil.rmtree(repo, ignore_errors=True)
            repo.mkdir(parents=True)
            _init_bare(repo, branch)
        return repo

    # -- before a project is deleted ------------------------------------------------------------
    async def final(self, project_id: str) -> None:
        """Back the project up one last time before it is deleted.
        BackupRefused when that fails (the project is to be kept)."""
        if not await asyncio.to_thread(self.enabled):
            return
        rows = await asyncio.to_thread(self.store.projects)
        row = rows.get(project_id)
        if row is not None and not row["included"]:
            return
        outcome = await self.run([project_id])
        if not outcome.ok:
            raise BackupRefused(
                f"{project_id} was not deleted: its last backup failed ({outcome.error}). Fix the backup, "
                "or leave the project out of it on the admin page, then delete it"
            )

    def deleted(self, project_id: str) -> None:
        self.store.forget_project(project_id, time.time())

    # -- the download --------------------------------------------------------------------------
    def bundle(self, log: Callable[[str], None] = lambda _: None) -> tuple[Path, list[str]]:
        """Every project's history, each in its folder on one branch, as a
        ``git bundle`` file (the caller deletes it), and the projects that
        could not be added. MirrorError when there is nothing to bundle."""
        if find("git") is None:
            raise MirrorError("the hub's machine has no git")
        settings = self.store.settings()
        branch = (settings or {}).get("branch") or BRANCH
        ids = self.hub.ids()
        rows = self.store.ensure([(pid, self.hub.project_name(pid)) for pid in ids])
        work = Path(tempfile.mkdtemp(prefix="exuvia-bundle-"))
        try:
            repo = work / "repo.git"
            repo.mkdir()
            _init_bare(repo, branch)
            failed = []
            for pid, row in rows.items():
                with self._project_store(pid) as store:
                    try:
                        mirror(StoreSource(store, pid), repo, branch=branch, prefix=row["folder"], log=log)
                    except MirrorError as e:
                        log(f"{pid}: {e}")
                        failed.append(pid)
            fd, name = tempfile.mkstemp(prefix="exuvia-", suffix=".bundle")
            os.close(fd)
            out = Path(name)
            git = Git(find("git") or "git", repo)
            if git.sha(f"refs/heads/{branch}") is None:
                out.unlink(missing_ok=True)
                raise MirrorError("there is no saved code to put in a bundle yet")
            git.run("bundle", "create", "-q", str(out), "--all")
            return out, failed
        finally:
            shutil.rmtree(work, ignore_errors=True)


def _init_bare(repo: Path, branch: str) -> None:
    subprocess.run([find("git") or "git", "init", "-q", "--bare", "-b", branch, str(repo)], check=True,
                   capture_output=True)
