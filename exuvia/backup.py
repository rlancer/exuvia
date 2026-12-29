"""Back up every project's code to a git repository, from the hub itself.

This is the hub backup: the admin's low-level backup of the whole hub. Each
person can also mirror the projects they can edit to a repository of their
own (mirrors.py); the two run the same way (``GitTarget`` below) and know
nothing of each other.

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
import stat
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
from .mirror import BRANCH, Git, MirrorError, MirrorSession, check_prefix, find, mirror, open_repo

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
# What git runs with, always: never a prompt for a credential.
NO_PROMPT = {"GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "", "SSH_ASKPASS": ""}

# How many times ``ensure`` tries to give a project a folder that another
# caller takes meanwhile (each try sees the folders taken before it).
ENSURE_ATTEMPTS = 10
PUSHED = "a folder stays as it is once the project is pushed into it"

FOLDER = re.compile(r"[^A-Za-z0-9_-]+")
USERNAME = re.compile(r"^[A-Za-z0-9._@+-]{1,100}$")

_SETTINGS_COLS = """remote text,                   -- null: none yet, or the host's (EXUVIA_*_REMOTE)
    branch text not null,
    username text,                 -- for the token; default x-access-token
    token text,                    -- sealed with the hub's keyring
    enabled integer not null default 0,
    updated_at double precision not null,
    updated_by text"""
_PROJECT_COLS = """project text not null,
    folder text not null,          -- given once, never changed after its first backup
    included integer not null default 1,
    head text,                     -- the code and tags last backed up (head_key)
    revision text,                 -- the last revision backed up
    commit_sha text,
    ok integer,                    -- the last attempt's outcome (null: none yet)
    error text,
    attempted_at double precision,
    deleted_at double precision"""   # the project is gone; its folder stays its own
_STATE_COLS = """pending_since double precision,
    due_at double precision,
    failures integer not null default 0,
    last_run_at double precision,
    last_ok_at double precision,
    last_error text,
    tip text"""

TABLES = {
    "backup_settings": f"""create table if not exists backup_settings (
    scope text not null default '' primary key,
    {_SETTINGS_COLS}
)""",
    "backup_projects": f"""create table if not exists backup_projects (
    scope text not null default '',
    {_PROJECT_COLS},
    primary key (scope, project)
)""",
    "backup_state": f"""create table if not exists backup_state (
    scope text not null default '' primary key,
    {_STATE_COLS}
)""",
}
INDEXES = ("create unique index if not exists backup_projects_folder on backup_projects(scope, folder)",)


def rmtree(path: Path, *, ignore_errors: bool = False) -> None:
    """Remove a directory tree, clearing read-only bits (e.g. git objects on Windows)."""

    def _clear_readonly(func: Any, p: str, _exc: Any) -> None:
        try:
            os.chmod(p, stat.S_IMODE(os.lstat(p).st_mode) | stat.S_IWRITE)
            func(p)
        except OSError:
            if not ignore_errors:
                raise

    kw: dict[str, Any] = {"onexc": _clear_readonly} if sys.version_info >= (3, 12) else {"onerror": _clear_readonly}
    try:
        shutil.rmtree(path, **kw)
    except OSError:
        if not ignore_errors:
            raise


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


def check_remote(remote: str, *, ssh: bool = True) -> str:
    """A repository URL a page may set: ``https://host/path`` with no
    credential in it, or (``ssh``) an SSH one (``ssh://`` or ``git@host:path``)."""
    r = remote.strip()
    if not r or len(r) > 500 or any(c.isspace() for c in r) or r.startswith("-"):
        raise BackupError("the repository is a URL like https://github.com/you/workflows-backup.git")
    if r.startswith("https://"):
        host = r[len("https://"):].split("/", 1)[0]
        if "@" in host:
            raise BackupError("put the token in the token field, not in the URL: the URL is shown on the page")
        if not host or "/" not in r[len("https://"):]:
            raise BackupError(f"not a repository URL: {r}")
        return r
    if ssh and (r.startswith("ssh://") or re.fullmatch(r"[A-Za-z0-9._-]+@[A-Za-z0-9.-]+:[^:].*", r)):
        return r
    if not ssh:
        raise BackupError("the repository must be an https:// URL (your token goes in the token field)")
    raise BackupError("the repository must be an https:// or SSH URL (http:// would send the token in the clear)")


def check_branch(branch: str) -> str:
    b = branch.strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,99}", b) or ".." in b or b.endswith((".", "/", ".lock")):
        raise BackupError(f"not a branch name: {branch!r}")
    return b


def check_username(username: str) -> str | None:
    u = username.strip()
    if u and not USERNAME.fullmatch(u):
        raise BackupError("the user name has letters, digits and . _ @ + - only")
    return u or None


def check_token(token: str) -> str:
    t = token.strip()
    if any(c.isspace() for c in t) or len(t) > 1000:
        raise BackupError("that does not look like a token")
    return t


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


def _unique_violation(e: BaseException) -> bool:
    """A unique key or index refused a write (sqlite3's or psycopg's IntegrityError)."""
    return any(c.__name__ == "IntegrityError" for c in type(e).__mro__)


def head_key(store: Any) -> str:
    """What the code and tags of a project's store are now: a backup is due
    when this differs from the one last backed up."""
    head = store.code_head()
    tags = ",".join(f"{t['name']}={t['revision']}" for t in sorted(head["tags"], key=lambda t: t["name"]))
    return f"{head['revision'] or ''}|{tags}"


def token_header(user: str | None, token: str) -> dict[str, str]:
    """``token`` as an Authorization header for git's processes (environment only)."""
    basic = base64.b64encode(f"{user or TOKEN_USER}:{token}".encode()).decode()
    return {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.extraHeader",
        "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
    }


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


class TargetStore(HubRecordStore):
    """A git target's records: its settings, each project's folder and last
    push, and the run state, in three tables named ``<PREFIX>_settings``,
    ``_projects`` and ``_state``. ``KEY`` are the columns that pick this
    target's rows (the hub's ``scope``, and a person's ``user_id`` for a
    mirror); ``key`` their values."""

    PREFIX = ""
    KEY: tuple[str, ...] = ("scope",)

    @property
    def key(self) -> tuple[Any, ...]:
        return (self.scope,)

    def _where(self, extra: str = "") -> str:
        return " and ".join([*(f"{c}=?" for c in self.KEY), *([extra] if extra else [])])

    def _insert(self, table: str, cols: tuple[str, ...], values: tuple[Any, ...], *, unless_taken: bool = False) -> None:
        """One row of this target's. ``unless_taken``: none when its key or
        folder is already another row's (``on conflict do nothing``)."""
        names = (*self.KEY, *cols)
        self._q(
            f"insert into {self.PREFIX}_{table} ({', '.join(names)}) values ({', '.join('?' * len(names))})"
            + (" on conflict do nothing" if unless_taken else ""),
            (*self.key, *values),
        )

    def _upsert(self, table: str, row: dict[str, Any], changed: tuple[str, ...]) -> None:
        """This target's one row of ``table``: ``row`` when there is none yet,
        else only its ``changed`` columns set, in one statement, so two
        writers at once neither clash nor undo each other's other columns."""
        names = (*self.KEY, *row)
        sets = ", ".join(f"{c}=excluded.{c}" for c in changed)
        self._q(
            f"insert into {self.PREFIX}_{table} ({', '.join(names)}) values ({', '.join('?' * len(names))}) "
            f"on conflict ({', '.join(self.KEY)}) do " + (f"update set {sets}" if sets else "nothing"),
            (*self.key, *row.values()),
        )

    # -- settings ------------------------------------------------------------------
    def settings(self) -> dict[str, Any] | None:
        rows = self._q(f"select * from {self.PREFIX}_settings where {self._where()}", self.key)
        return rows[0] if rows else None

    def put_settings(self, values: dict[str, Any], by: str | None, now: float) -> None:
        """Change the settings in ``values``; the others stay as they are."""
        defaults = {"remote": None, "branch": BRANCH, "username": None, "token": None, "enabled": 0}
        changed = {k: (int(bool(v)) if k == "enabled" else v) for k, v in values.items() if k in defaults}
        row = {**defaults, **changed, "updated_at": now, "updated_by": by}
        self._upsert("settings", row, (*changed, "updated_at", "updated_by"))

    def clear(self) -> None:
        """Forget the repository and the run state. The folders stay given,
        but every project is pushed again next time."""
        with self.db.transaction():
            self._q(f"delete from {self.PREFIX}_settings where {self._where()}", self.key)
            self._q(f"delete from {self.PREFIX}_state where {self._where()}", self.key)
            self.clear_heads()

    def clear_heads(self) -> None:
        """Every project is pushed again next time (another repository or branch)."""
        self._q(
            f"update {self.PREFIX}_projects set head=null, revision=null, commit_sha=null, ok=null, error=null, "
            f"attempted_at=null where {self._where()}",
            self.key,
        )

    # -- projects ------------------------------------------------------------------
    def projects(self) -> dict[str, dict[str, Any]]:
        return {r["project"]: r for r in self._q(f"select * from {self.PREFIX}_projects where {self._where()}", self.key)}

    def ensure(self, projects: list[tuple[str, str, bool]]) -> dict[str, dict[str, Any]]:
        """Each of ``projects`` (id, name, included at first) with its row, a
        folder given to a new one.

        Two callers at once (a request's status and a run in the background,
        two replicas of a hub) may both find a project missing: the rows are
        read again inside the transaction, and an insert whose project or
        folder another caller has taken meanwhile is skipped (a Postgres
        transaction does not see another's rows until they commit), then
        tried again with the folders as they are by then."""
        rows = self.projects()
        for _ in range(ENSURE_ATTEMPTS):
            if not any(p[0] not in rows or rows[p[0]]["deleted_at"] is not None for p in projects):
                break
            with self.db.transaction():
                rows = self.projects()
                taken = {r["folder"] for r in rows.values()}
                for pid, name, included in projects:
                    row = rows.get(pid)
                    if row is not None and row["deleted_at"] is None:
                        continue
                    if row is not None:
                        # Deleted, and a project of that id made again: a folder of its own. Only
                        # the deleted row goes, never one another caller has made again since.
                        self._q(
                            f"delete from {self.PREFIX}_projects where {self._where('project=? and deleted_at is not null')}",
                            (*self.key, pid),
                        )
                    folder = folder_for(name, taken)
                    taken.add(folder)
                    self._insert("projects", ("project", "folder", "included"), (pid, folder, int(included)),
                                 unless_taken=True)
            rows = self.projects()
            # One with no row lost its folder to another caller's: given another.
            if all(p[0] in rows for p in projects):
                break
        else:
            missing = ", ".join(p[0] for p in projects if p[0] not in rows)
            raise RuntimeError(f"{self.PREFIX}: no folder could be given to {missing}")
        return {p[0]: rows[p[0]] for p in projects}

    def set_project(self, project: str, *, included: bool | None = None, folder: str | None = None) -> None:
        where = self._where("project=?")
        checked: str | None = None
        try:
            # Read inside the transaction: a run may push the project, or give
            # its folder to a new one, at the same time.
            with self.db.transaction():
                rows = self.projects()
                row = rows.get(project)
                if row is None or row["deleted_at"] is not None:
                    raise KeyError(project)
                if folder is not None and folder != row["folder"]:
                    if row["revision"] is not None:
                        raise BackupError(PUSHED)
                    try:
                        checked = check_prefix(folder)
                    except MirrorError as e:
                        raise BackupError(str(e).replace("--prefix takes", "a folder is")) from None
                    if checked is None or "/" in checked:
                        raise BackupError("a folder is one folder name, like sales")
                    if any(r["folder"] == checked for p, r in rows.items() if p != project):
                        raise BackupError(f"the folder {checked} is another project's")
                    # Pushed meanwhile by another replica, whose commit this did not see: it stays.
                    # (Read back rather than ``returning``, which needs SQLite 3.35.)
                    self._q(
                        f"update {self.PREFIX}_projects set folder=? where {where} and revision is null",
                        (checked, *self.key, project),
                    )
                    now = self._q(f"select folder from {self.PREFIX}_projects where {where}", (*self.key, project))
                    if not now or now[0]["folder"] != checked:
                        raise BackupError(PUSHED)
                if included is not None:
                    self._q(f"update {self.PREFIX}_projects set included=? where {where}", (int(included), *self.key, project))
        except Exception as e:
            # Given meanwhile to a new project by another replica, whose commit this did not see.
            if checked is not None and _unique_violation(e):
                raise BackupError(f"the folder {checked} is another project's") from None
            raise

    def record(self, project: str, *, ok: bool, head: str | None, revision: str | None, commit: str | None,
               error: str | None, now: float) -> None:
        where = self._where("project=?")
        if ok:
            self._q(
                f"update {self.PREFIX}_projects set ok=1, error=null, head=?, revision=coalesce(?, revision), "
                f"commit_sha=coalesce(?, commit_sha), attempted_at=? where {where}",
                (head, revision, commit, now, *self.key, project),
            )
        else:
            self._q(
                f"update {self.PREFIX}_projects set ok=0, error=?, attempted_at=? where {where}",
                ((error or "the push failed")[-ERROR_CHARS:], now, *self.key, project),
            )

    def forget_project(self, project: str, now: float) -> None:
        """The project is deleted: its folder stays taken."""
        self._q(f"update {self.PREFIX}_projects set deleted_at=? where {self._where('project=?')}", (now, *self.key, project))

    # -- run state -----------------------------------------------------------------
    def state(self) -> dict[str, Any]:
        rows = self._q(f"select * from {self.PREFIX}_state where {self._where()}", self.key)
        return rows[0] if rows else {
            "pending_since": None, "due_at": None, "failures": 0, "last_run_at": None,
            "last_ok_at": None, "last_error": None, "tip": None,
        }

    def put_state(self, **values: Any) -> None:
        """Change the run state's ``values``; the others stay as they are."""
        cols = ("pending_since", "due_at", "failures", "last_run_at", "last_ok_at", "last_error", "tip")
        unknown = set(values) - set(cols)
        if unknown:
            raise TypeError(f"no run state {', '.join(sorted(unknown))}")
        self._upsert("state", {"failures": 0, **values}, tuple(values))


class BackupStore(TargetStore):
    TABLES, INDEXES = TABLES, INDEXES
    ARCHIVE_WHAT = "backup settings"
    PREFIX = "backup"


@dataclass
class Outcome:
    ok: bool
    error: str | None
    projects: list[dict[str, Any]]


class GitTarget:
    """One repository and branch the hub pushes projects' code to, and the
    run of it: the hub backup (``Backup``) or one person's mirror
    (mirrors.Mirror). A subclass says where to, with what credential, and
    which projects (``candidates``, ``allowed``); the rest is here."""

    WORK_PREFIX = ""

    def __init__(self, hub: Any, store: TargetStore, work: Path):
        self.hub = hub
        self.store = store
        self.work = work
        self._run_lock = asyncio.Lock()
        self._sync_lock = threading.Lock()
        self._gen_lock = threading.Lock()
        self._save_gen = 0
        self._save_due_now = False
        self.running = False
        # Wakes the loop that runs this target (Scheduler.poke), once it runs.
        self.poke: Callable[[], None] = lambda: None

    # -- what a subclass says ---------------------------------------------------------
    def remote(self, settings: dict[str, Any] | None = None) -> str | None:
        raise NotImplementedError

    def branch(self, settings: dict[str, Any] | None = None) -> str:
        return (settings or {}).get("branch") or BRANCH

    def token(self, settings: dict[str, Any] | None) -> str | None:
        raise NotImplementedError

    def base_env(self) -> dict[str, str]:
        """What every git process of a run gets, before the credential."""
        return dict(NO_PROMPT)

    def candidates(self) -> list[tuple[str, str, bool]]:
        """The projects this target may push (id, name, included by default)."""
        raise NotImplementedError

    def allowed(self, project_id: str) -> bool:
        """Whether a project may be pushed now (checked at every run)."""
        return True

    def label(self) -> str:
        return "the backup"

    # -- settings ------------------------------------------------------------------
    def enabled(self, settings: dict[str, Any] | None = None) -> bool:
        settings = self.store.settings() if settings is None else settings
        return bool(settings and settings["enabled"] and self.remote(settings))

    def git_env(self, settings: dict[str, Any] | None) -> dict[str, str]:
        """The environment of the git processes of a run: no prompt, and the
        token, if any, as an Authorization header for this run only."""
        env = self.base_env()
        token = self.token(settings)
        if token:
            extra = token_header((settings or {}).get("username"), token)
            n = int(env.get("GIT_CONFIG_COUNT", "0"))
            env["GIT_CONFIG_COUNT"] = str(n + 1)
            env[f"GIT_CONFIG_KEY_{n}"] = extra["GIT_CONFIG_KEY_0"]
            env[f"GIT_CONFIG_VALUE_{n}"] = extra["GIT_CONFIG_VALUE_0"]
        return env

    def _saved(self, values: dict[str, Any], current: dict[str, Any] | None, enabled: bool | None,
               by: str | None) -> None:
        """Store changed settings; a new repository or branch pushes everything again."""
        moved = current is not None and (
            ("remote" in values and values["remote"] != current["remote"])
            or ("branch" in values and values["branch"] != current["branch"])
        )
        self.store.put_settings(values, by, time.time())
        if moved:
            # Another repository or branch has none of it: push every project.
            self.store.clear_heads()
        if self.enabled():
            self.mark_pending(due_now=enabled is True or moved)

    def disconnect(self) -> None:
        self.store.clear()

    def _status(self, projects: list[dict[str, Any]], settings: dict[str, Any] | None) -> dict[str, Any]:
        state = self.store.state()
        return {
            "enabled": self.enabled(settings),
            "branch": self.branch(settings),
            "username": (settings or {}).get("username"),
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

    @staticmethod
    def _project_row(pid: str, name: str, r: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": pid, "name": name, "folder": r["folder"], "included": bool(r["included"]),
            "ok": None if r["ok"] is None else bool(r["ok"]), "error": r["error"], "revision": r["revision"],
            "commit": r["commit_sha"], "attempted_at": r["attempted_at"], "folder_fixed": r["revision"] is not None,
        }

    # -- when -----------------------------------------------------------------------------
    def note_saved(self, project_id: str) -> None:
        """A project's code or tags changed (any thread): a push is due in a while."""
        try:
            if self.enabled():
                self.mark_pending()
        except Exception as e:  # noqa: BLE001 - a save never fails because of a push
            print(f"exuvia: {self.label()}: could not note a save of {project_id}: {e}", file=sys.stderr)

    def mark_pending(self, due_now: bool = False) -> None:
        with self._gen_lock:
            self._save_gen += 1
            if due_now:
                self._save_due_now = True
        now = time.time()
        state = self.store.state()
        if due_now:
            self.store.put_state(pending_since=state["pending_since"] or now, due_at=now)
        elif state["due_at"] is None:
            self.store.put_state(pending_since=now, due_at=now + delay_s())
        else:
            return
        self.poke()

    def due_at(self) -> float | None:
        """When the pending push runs (None: none pending), for a host that
        stops an idle hub and has to wake it for this."""
        return self.store.state()["due_at"] if self.enabled() else None

    # -- a run ----------------------------------------------------------------------------
    async def run(self, only: list[str] | None = None, *, force: bool = False) -> Outcome:
        """Push the projects whose code changed since their last push
        (``only``: those, ``force``: even unchanged). With ``only``, the
        pending push of the others stays pending."""
        async with self._run_lock:
            self.running = True
            try:
                return await asyncio.to_thread(self._run_sync, only, force)
            finally:
                self.running = False

    def failed(self, message: str) -> None:
        """A run stopped by something it did not expect: tried again later, as a failure."""
        now = time.time()
        state = self.store.state()
        failures = state["failures"] + 1
        self.store.put_state(
            pending_since=state["pending_since"] or now, due_at=now + BACKOFF_S[min(failures, len(BACKOFF_S)) - 1],
            failures=failures, last_run_at=now, last_error=message[-ERROR_CHARS:],
        )

    def _run_sync(self, only: list[str] | None, force: bool) -> Outcome:
        with self._sync_lock:
            with self._gen_lock:
                gen = self._save_gen
                self._save_due_now = False
            now = time.time()
            settings = self.store.settings()
            if not self.enabled(settings):
                if only is None:
                    self.store.put_state(pending_since=None, due_at=None)
                return Outcome(True, None, [])
            assert settings is not None
            remote = self.remote(settings)
            branch = self.branch(settings)
            assert remote is not None
            listed = [c for c in self.candidates() if only is None or c[0] in only]
            rows = self.store.ensure(listed)
            todo = [(pid, row) for pid, row in rows.items() if row["included"]]
            results: list[dict[str, Any]] = []
            error: str | None = None
            if todo:
                try:
                    repo, fresh = self._open_cache(remote, branch)
                except (MirrorError, OSError) as e:
                    repo, fresh, error = None, False, str(e)
                if repo is not None:
                    env = self.git_env(settings)
                    session: MirrorSession | None = (
                        MirrorSession(
                            Git(find("git") or "git", repo, env=env, bare=True, shallow=False, empty=True),
                            branch,
                            remote,
                        )
                        if fresh
                        else None
                    )

                    def get_session() -> MirrorSession:
                        nonlocal session
                        if session is None:
                            git = open_repo(repo, branch)
                            git.env = env
                            session = MirrorSession(git, branch, remote)
                        return session

                    staged: list[tuple[dict[str, Any], str]] = []
                    for pid, row in todo:
                        # Checked as each one is pushed: access can change while a run goes.
                        if not self.allowed(pid):
                            continue
                        result = self._one(
                            pid, row, repo, remote, branch, env, force, now,
                            get_session=get_session, staged=staged,
                        )
                        if result is not None:
                            results.append(result)
                    if staged:
                        assert session is not None
                        try:
                            session.flush()
                        except MirrorError as e:
                            err = str(e)
                            for res, head in staged:
                                res["ok"] = False
                                res["revision"] = None
                                res["commit"] = None
                                res["error"] = err
                                self.store.record(
                                    res["id"], ok=False, head=head, revision=None, commit=None, error=err, now=now
                                )
                        else:
                            for res, head in staged:
                                self.store.record(
                                    res["id"], ok=True, head=head, revision=res["revision"], commit=res["commit"],
                                    error=None, now=now,
                                )
            ok = error is None and all(r["ok"] for r in results)
            message = error or "; ".join(f"{r['folder']}: {r['error']}" for r in results if not r["ok"])
            if only is not None:
                # Some projects only (one about to be deleted): each one's row
                # says how it went; the regular run's state is left as it is.
                return Outcome(ok, None if ok else message[:ERROR_CHARS], results)
            state = self.store.state()
            if ok:
                tip = next((r["commit"] for r in reversed(results) if r.get("commit")), state["tip"])
                with self._gen_lock:
                    changed_during_run = self._save_gen != gen
                    due_now_again = self._save_due_now
                if changed_during_run:
                    next_due = now if due_now_again else now + delay_s()
                    self.store.put_state(
                        pending_since=state["pending_since"] or now, due_at=next_due, failures=0,
                        last_run_at=now, last_ok_at=now, last_error=None, tip=tip,
                    )
                    self.poke()
                else:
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

    def _one(
        self,
        pid: str,
        row: dict[str, Any],
        repo: Path,
        remote: str,
        branch: str,
        env: dict[str, str],
        force: bool,
        now: float,
        *,
        get_session: Callable[[], MirrorSession] | None = None,
        staged: list[tuple[dict[str, Any], str]] | None = None,
    ) -> dict[str, Any] | None:
        """Push one project; None when it had nothing new."""
        with project_store(self.hub, pid) as store:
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
                    session = get_session() if get_session is not None else None
                    out = mirror(
                        StoreSource(store, pid), repo, branch=branch, remote=remote, prefix=row["folder"], env=env,
                        session=session,
                    )
                    revision = store.code_head()["revision"]
                    commit = out["tip"] if out["commits"] else row["commit_sha"]
                except MirrorError as e:
                    error = str(e)
        ok = error is None
        res = {"id": pid, "folder": row["folder"], "ok": ok, "revision": revision, "commit": commit, "error": error}
        if ok and staged is not None and head is not None:
            # Recorded once the shared session's push succeeds (or fails) in _run_sync.
            staged.append((res, head))
        else:
            self.store.record(pid, ok=ok, head=head, revision=revision, commit=commit, error=error, now=now)
        return res

    def _open_cache(self, remote: str, branch: str) -> tuple[Path, bool]:
        """The local bare repository for this target's remote and branch, and
        whether it was freshly initialized."""
        if find("git") is None:
            raise MirrorError("the hub's machine has no git: install it to push code")
        key = hashlib.sha256("\n".join((*map(str, self.store.key[1:]), remote, branch)).encode()).hexdigest()[:16]
        repo = self.work / f"{self.WORK_PREFIX}{key}.git"
        if not (repo / "HEAD").is_file():
            rmtree(repo, ignore_errors=True)
            repo.mkdir(parents=True)
            init_bare(repo, branch)
            return repo, True
        return repo, False

    def _repo(self, remote: str, branch: str) -> Path:
        """The local bare repository for this target's remote and branch (a cache)."""
        return self._open_cache(remote, branch)[0]

    # -- the download --------------------------------------------------------------------------
    def bundle(self, log: Callable[[str], None] = lambda _: None) -> tuple[Path, list[str]]:
        """Every project this target may push (``candidates``, whether in it
        or left out), its history in its folder on one branch, as a ``git
        bundle`` file (the caller deletes it), and the projects that could
        not be added. MirrorError when there is nothing to bundle."""
        exe = find("git")
        if exe is None:
            raise MirrorError("the hub's machine has no git")
        settings = self.store.settings()
        branch = self.branch(settings)
        rows = self.store.ensure(self.candidates())
        work = Path(tempfile.mkdtemp(prefix="exuvia-bundle-"))
        try:
            repo = work / "repo.git"
            repo.mkdir()
            init_bare(repo, branch)
            session = MirrorSession(Git(exe, repo, bare=True, shallow=False, empty=True), branch)
            failed = []
            for pid, row in rows.items():
                with project_store(self.hub, pid) as store:
                    try:
                        mirror(StoreSource(store, pid), repo, branch=branch, prefix=row["folder"], log=log, session=session)
                    except MirrorError as e:
                        log(f"{pid}: {e}")
                        failed.append(pid)
            fd, name = tempfile.mkstemp(prefix="exuvia-", suffix=".bundle")
            os.close(fd)
            out = Path(name)
            try:
                if session.local is None:
                    raise MirrorError("there is no saved code to put in a bundle yet")
                session.git.run("bundle", "create", "-q", str(out), "--all")
            except BaseException:
                out.unlink(missing_ok=True)
                raise
            return out, failed
        finally:
            rmtree(work, ignore_errors=True)

    def includes(self, project_id: str) -> bool:
        """Whether a run would push this project now."""
        row = self.store.projects().get(project_id)
        return row is not None and row["deleted_at"] is None and bool(row["included"]) and self.allowed(project_id)

    def deleted(self, project_id: str) -> None:
        self.store.forget_project(project_id, time.time())


class Scheduler:
    """The loop that runs whichever of some targets are due. ``due`` lists
    them with when each is due (from the database, in a thread); a save
    wakes the loop at once (``poke``, from any thread)."""

    def __init__(self, due: Callable[[], list[tuple[GitTarget, float]]]):
        self.due = due
        self._task: asyncio.Task[None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake: asyncio.Event | None = None

    def poke(self) -> None:
        loop, wake = self._loop, self._wake
        if loop is not None and wake is not None and not loop.is_closed():
            loop.call_soon_threadsafe(wake.set)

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
            # Clear before reading due targets so a poke() that arrives while
            # ``due()`` runs in a worker thread wakes wait_for() immediately
            # instead of being lost until IDLE_CHECK_S.
            self._wake.clear()
            items = await asyncio.to_thread(self.due)
            now = time.time()
            ready = [t for t, at in items if at <= now]
            for target in ready:
                try:
                    await target.run()
                except Exception as e:  # noqa: BLE001 - the loop goes on; the target tries again later
                    message = f"{type(e).__name__}: {e}"
                    print(f"exuvia: {target.label()} failed: {message}", file=sys.stderr)
                    await asyncio.to_thread(target.failed, message)
            if ready:
                continue
            nxt = min((at for _, at in items), default=None)
            wait = IDLE_CHECK_S if nxt is None else min(IDLE_CHECK_S, max(0.0, nxt - now))
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=wait)
            except asyncio.TimeoutError:
                pass


class Backup(GitTarget):
    """The hub backup: every project, the admin's settings. ``hub`` gives
    the projects (``ids``, ``project_name``, ``_ctxs``) and the keyring."""

    def __init__(self, hub: Any, store: BackupStore, work: Path | None = None):
        configured = os.environ.get(WORK_ENV, "").strip()
        super().__init__(hub, store, Path(configured) if configured else (work or hub.root / WORK_REL))
        self.scheduler = Scheduler(self._due)
        self.poke = self.scheduler.poke

    def _due(self) -> list[tuple[GitTarget, float]]:
        at = self.due_at()
        return [] if at is None else [(self, at)]

    def start(self) -> None:
        self.scheduler.start()

    async def close(self) -> None:
        await self.scheduler.close()

    def remote(self, settings: dict[str, Any] | None = None) -> str | None:
        managed = managed_remote()
        if managed:
            return managed
        settings = self.store.settings() if settings is None else settings
        return settings["remote"] if settings else None

    def token(self, settings: dict[str, Any] | None) -> str | None:
        if managed_remote():
            return None  # the host's proxy authorizes
        if settings and settings["token"]:
            return self.hub.keyring.open(settings["token"])
        return env_token()

    def candidates(self) -> list[tuple[str, str, bool]]:
        return [(pid, self.hub.project_name(pid), True) for pid in self.hub.ids()]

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
            values["username"] = check_username(username)
        if token is not None:
            t = check_token(token)
            values["token"] = self.hub.keyring.seal(t) if t else None
        if enabled is not None:
            values["enabled"] = enabled
        merged = {**(current or {"remote": None, "branch": BRANCH, "enabled": 0}), **values}
        if merged.get("enabled") and not (managed_remote() or merged.get("remote")):
            raise BackupError("give the repository to back up to first")
        self._saved(values, current, enabled, by)

    # -- what the admin page shows -----------------------------------------------------
    def status(self) -> dict[str, Any]:
        settings = self.store.settings()
        rows = self.store.ensure(self.candidates())
        projects = [self._project_row(pid, self.hub.project_name(pid), r) for pid, r in rows.items()]
        managed = managed_remote()
        return {
            **self._status(projects, settings),
            "remote": None if managed else (settings or {}).get("remote"),
            "managed": managed is not None,
            "manage_url": os.environ.get(MANAGE_URL_ENV, "").strip() or None,
            "token": "saved" if settings and settings["token"] else ("environment" if env_token() and not managed else None),
        }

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


@contextmanager
def project_store(hub: Any, pid: str) -> Iterator[Any]:
    """A project's store: the open one when the project is loaded, else one
    opened for this and closed after."""
    ctx = hub._ctxs.get(pid)
    if ctx is not None:
        yield ctx.ws.store
        return
    from .project import Project
    from .store import open_store

    store = open_store(Project(hub.root / pid))
    try:
        yield store
    finally:
        store.close()


def init_bare(repo: Path, branch: str) -> None:
    subprocess.run([find("git") or "git", "init", "-q", "--bare", "-b", branch, str(repo)], check=True,
                   capture_output=True)
