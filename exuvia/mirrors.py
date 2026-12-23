"""Each person's own code mirror: the projects they pick, pushed to a git
repository of their own.

The hub backup (backup.py) is the admin's low-level backup of every project.
A mirror is one person's choice of where *their* projects' code goes: one
repository and branch, their own token, and which projects. Both push the
same way (backup.GitTarget): each project in a folder of its own on one
branch, never force-pushed, a while after its code changes
(``EXUVIA_BACKUP_DELAY``), with the same retries, and one last push before a
project is deleted.

* **Whose.** Every person signed in to the hub has one mirror, set up from
  their account menu ("Mirror my code"). On a hub nobody signs in to, and for
  callers with the hub's API token, it is the operator's. An agent token can
  read a mirror and push it now, but not change it: it holds a credential.
* **Which projects.** Any project the person can edit (owner or editor,
  sharing.py; an admin's own access, not what the admin page reaches). The
  ones they own are in it from the start (on a hub without sharing, where
  everyone owns everything: all of them); one they can only edit is left out
  until they add it. Edit
  access is checked again at every run: a project whose access is gone is
  skipped, and its folder stays.
* **The credential.** An ``https://`` repository and a token that can push to
  it (a GitHub fine-grained token with Contents: read and write on that one
  repository, a GitLab project token, ...), sealed with the hub's secrets
  key. Never the hub machine's own: git runs with no system or global
  configuration and no credential helper, and SSH URLs are refused, so one
  person's mirror can never push with the operator's keys.
* **A host that keeps credentials out of the hub** sets ``EXUVIA_MIRROR_REMOTE``
  to a proxy of its own that adds them (``http://git.internal/repo.git``), on
  a hub of one person's projects: every mirror then goes there, on the branch
  ``exuvia``, and nobody can change either. ``EXUVIA_MIRROR_MANAGE_URL`` is
  the host's page where the person picks the repository, shown as a link.
* ``EXUVIA_MIRRORS=off`` turns mirrors off on a hub.
* **Deleting a project** first pushes it to every mirror that has it. When the
  mirror of the person deleting it fails, the project is kept (as with the
  hub backup); another person's failure only shows on their mirror.

Mirrors' records live beside the hub backup's (``mirror_*`` tables in
``.exuvia/hub.db`` or ``EXUVIA_DB``), one row set per person, and do not travel
in hub exports. Their local repositories share the backup's cache folder.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path
from typing import Any

from . import auth
from .auth import Identity
from .backup import (
    _PROJECT_COLS,
    _SETTINGS_COLS,
    _STATE_COLS,
    ATTENTION_AFTER,
    NO_PROMPT,
    WORK_ENV,
    WORK_REL,
    BackupError,
    BackupRefused,
    GitTarget,
    Scheduler,
    TargetStore,
    check_branch,
    check_remote,
    check_token,
    check_username,
)
from .db import Database
from .mirror import BRANCH

MIRRORS_ENV = "EXUVIA_MIRRORS"
REMOTE_ENV = "EXUVIA_MIRROR_REMOTE"
MANAGE_URL_ENV = "EXUVIA_MIRROR_MANAGE_URL"
# The user id of the operator's mirror (nobody signed in, or the hub's API token).
OPERATOR = ""
EDIT_ROLES = ("editor", "owner")

TABLES = {
    "mirror_settings": f"""create table if not exists mirror_settings (
    scope text not null default '',
    user_id text not null,          -- users.py; '' the operator
    {_SETTINGS_COLS},
    primary key (scope, user_id)
)""",
    "mirror_projects": f"""create table if not exists mirror_projects (
    scope text not null default '',
    user_id text not null,
    {_PROJECT_COLS},
    primary key (scope, user_id, project)
)""",
    "mirror_state": f"""create table if not exists mirror_state (
    scope text not null default '',
    user_id text not null,
    {_STATE_COLS},
    primary key (scope, user_id)
)""",
}
INDEXES = ("create unique index if not exists mirror_projects_folder on mirror_projects(scope, user_id, folder)",)


def enabled() -> bool:
    """Whether the hub has mirrors (``EXUVIA_MIRRORS=off``: none)."""
    return os.environ.get(MIRRORS_ENV, "").strip().lower() not in ("off", "0", "false", "no")


def managed_remote() -> str | None:
    """``EXUVIA_MIRROR_REMOTE``: the host's repository proxy, or None."""
    return os.environ.get(REMOTE_ENV, "").strip() or None


class MirrorStore(TargetStore):
    TABLES, INDEXES = TABLES, INDEXES
    ARCHIVE_WHAT = "code mirrors"
    PREFIX = "mirror"
    KEY = ("scope", "user_id")

    def __init__(self, db: Database, scope: str = "", user: str = OPERATOR):
        super().__init__(db, scope)
        self.user = user

    @property
    def key(self) -> tuple[Any, ...]:
        return (self.scope, self.user)

    # -- every person's ------------------------------------------------------------
    def people(self) -> list[dict[str, Any]]:
        """Every mirror on the hub: its settings and run state."""
        return self._q(
            "select s.user_id, s.remote, s.branch, s.enabled, s.updated_at, st.due_at, st.failures, st.last_ok_at, "
            "st.last_run_at, st.last_error from mirror_settings s left join mirror_state st "
            "on st.scope = s.scope and st.user_id = s.user_id where s.scope=? order by s.user_id",
            (self.scope,),
        )

    def holders(self, project: str) -> dict[str, dict[str, Any]]:
        """Each person's row for ``project`` (user id -> row)."""
        return {
            r["user_id"]: r
            for r in self._q("select * from mirror_projects where scope=? and project=?", (self.scope, project))
        }

    def counts(self) -> dict[str, int]:
        """How many live projects each person's mirror includes."""
        return {
            r["user_id"]: int(r["n"])
            for r in self._q(
                "select user_id, count(*) as n from mirror_projects where scope=? and included=1 and deleted_at is null "
                "group by user_id",
                (self.scope,),
            )
        }

    def forget_everywhere(self, project: str, now: float) -> None:
        """The project is deleted: its folder stays taken in every mirror."""
        self._q("update mirror_projects set deleted_at=? where scope=? and project=?", (now, self.scope, project))


class Mirror(GitTarget):
    """One person's mirror (``user``: their user id, '' the operator)."""

    WORK_PREFIX = "m-"

    def __init__(self, hub: Any, store: MirrorStore, work: Path, user: str):
        super().__init__(hub, store, work)
        self.user = user

    # -- who and what --------------------------------------------------------------
    def person(self) -> Any:
        """The person (users.User), None for the operator or someone unknown."""
        users = self.hub.users
        return users.get(self.user) if self.user != OPERATOR and users is not None else None

    def label(self) -> str:
        if self.user == OPERATOR:
            return "the operator's mirror"
        who = self.person()
        return f"{who.name if who else self.user}'s mirror"

    def _identity(self) -> Identity | None | bool:
        """The person as a request would be (None: the operator), or False
        when they cannot get in (unknown or disabled)."""
        if self.user == OPERATOR:
            return None
        who = self.person()
        if who is None or who.disabled:
            return False
        return Identity(user=who.name, email=who.email, method="mirror", uid=who.id, role=who.role)

    def _roles(self, ids: list[str]) -> dict[str, tuple[str | None, bool]]:
        """Each project's (role, owned) for this person."""
        ident = self._identity()
        if ident is False:
            return {pid: (None, False) for pid in ids}
        sharing = self.hub.sharing
        if ident is None or sharing is None:
            return {pid: ("owner", True) for pid in ids}
        return {pid: (sharing.role(pid, ident), sharing.rules(pid).owner_id == ident.uid) for pid in ids}

    def eligible(self) -> list[dict[str, Any]]:
        """The projects this person can edit: id, name, role, owned."""
        ids = self.hub.ids()
        roles = self._roles(ids)
        return [
            {"id": pid, "name": self.hub.project_name(pid), "role": roles[pid][0], "owned": roles[pid][1]}
            for pid in ids
            if roles[pid][0] in EDIT_ROLES
        ]

    def candidates(self) -> list[tuple[str, str, bool]]:
        return [(p["id"], p["name"], p["owned"]) for p in self.eligible()]

    def allowed(self, project_id: str) -> bool:
        return self.hub.exists(project_id) and self._roles([project_id])[project_id][0] in EDIT_ROLES

    # -- where to, with what ----------------------------------------------------------
    def remote(self, settings: dict[str, Any] | None = None) -> str | None:
        managed = managed_remote()
        if managed:
            return managed
        settings = self.store.settings() if settings is None else settings
        return settings["remote"] if settings else None

    def branch(self, settings: dict[str, Any] | None) -> str:
        return BRANCH if managed_remote() else super().branch(settings)

    def token(self, settings: dict[str, Any] | None) -> str | None:
        if managed_remote() or not settings or not settings["token"]:
            return None
        return self.hub.keyring.open(settings["token"])

    def enabled(self, settings: dict[str, Any] | None = None) -> bool:
        settings = self.store.settings() if settings is None else settings
        if not settings:
            return False
        return super().enabled(settings) and (managed_remote() is not None or bool(settings["token"]))

    def base_env(self) -> dict[str, str]:
        # Nothing of the hub machine's git setup: no credential helper, no
        # stored credentials, no url rewrites. Only this person's token.
        return {
            **NO_PROMPT,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "credential.helper",
            "GIT_CONFIG_VALUE_0": "",
        }

    def configure(self, *, remote: str | None = None, branch: str | None = None, username: str | None = None,
                  token: str | None = None, enabled: bool | None = None, by: str | None = None) -> None:
        """Change the settings; a value left None stays as it is. ``token``
        "" removes the saved one, ``username`` "" goes back to the default."""
        managed = managed_remote()
        values: dict[str, Any] = {}
        current = self.store.settings()
        if remote is not None:
            if managed:
                raise BackupError("this hub's host sets where your code is mirrored: choose the repository on its page")
            values["remote"] = check_remote(remote, ssh=False) if remote.strip() else None
        if branch is not None:
            if managed:
                raise BackupError(f"this hub's host mirrors to the branch {BRANCH}")
            values["branch"] = check_branch(branch)
        if username is not None:
            values["username"] = check_username(username)
        if token is not None:
            t = check_token(token)
            values["token"] = self.hub.keyring.seal(t) if t else None
        if enabled is not None:
            values["enabled"] = enabled
        merged = {**(current or {"remote": None, "branch": BRANCH, "token": None, "enabled": 0}), **values}
        if merged.get("enabled") and not managed:
            if not merged.get("remote"):
                raise BackupError("give the repository to mirror to first")
            if not merged.get("token"):
                raise BackupError("give a token that can push to the repository first")
        self._saved(values, current, enabled, by)

    # -- what the person sees -------------------------------------------------------------
    def status(self) -> dict[str, Any]:
        settings = self.store.settings()
        eligible = self.eligible()
        rows = self.store.ensure([(p["id"], p["name"], p["owned"]) for p in eligible])
        projects = [
            {**self._project_row(p["id"], p["name"], rows[p["id"]]), "role": p["role"], "owned": p["owned"], "allowed": True}
            for p in eligible
        ]
        # Mirrored once, and no longer this person's to edit: shown, skipped.
        for pid, r in self.store.projects().items():
            if pid not in rows and r["deleted_at"] is None and r["included"] and self.hub.exists(pid):
                projects.append({**self._project_row(pid, self.hub.project_name(pid), r), "role": None,
                                 "owned": False, "allowed": False})
        managed = managed_remote()
        return {
            **self._status(projects, settings),
            "remote": None if managed else (settings or {}).get("remote"),
            "managed": managed is not None,
            "manage_url": os.environ.get(MANAGE_URL_ENV, "").strip() or None,
            "token": "saved" if settings and settings["token"] else None,
            "user": None if self.user == OPERATOR else self.user,
        }


class Mirrors:
    """Every person's mirror on a hub, and the one loop that runs them."""

    def __init__(self, hub: Any, db: Database, scope: str = "", work: Path | None = None):
        self.hub = hub
        self.db = db
        self.scope = scope
        configured = os.environ.get(WORK_ENV, "").strip()
        self.work = Path(configured) if configured else (work or hub.root / WORK_REL)
        self.store = MirrorStore(db, scope)  # the hub-wide queries
        self._mirrors: dict[str, Mirror] = {}
        self.scheduler = Scheduler(self._due)

    def of(self, user: str | None) -> Mirror:
        """``user``'s mirror (None or '': the operator's)."""
        key = user or OPERATOR
        m = self._mirrors.get(key)
        if m is None:
            m = Mirror(self.hub, MirrorStore(self.db, self.scope, key), self.work, key)
            m.poke = self.scheduler.poke
            self._mirrors[key] = m
        return m

    @property
    def running(self) -> bool:
        return any(m.running for m in self._mirrors.values())

    def _due(self) -> list[tuple[GitTarget, float]]:
        out: list[tuple[GitTarget, float]] = []
        for p in self.store.people():
            if p["enabled"] and p["due_at"] is not None:
                m = self.of(p["user_id"])
                if m.enabled():
                    out.append((m, p["due_at"]))
        return out

    def due_at(self) -> float | None:
        """When the next pending mirror push runs (None: none pending)."""
        return min((at for _, at in self._due()), default=None)

    def start(self) -> None:
        self.scheduler.start()

    async def close(self) -> None:
        await self.scheduler.close()

    # -- saves and deletes ----------------------------------------------------------------
    def note_saved(self, project_id: str) -> None:
        """A project's code or tags changed (any thread): each mirror that
        has it, or may (a new project), pushes in a while."""
        try:
            holders = self.store.holders(project_id)
            for p in self.store.people():
                if not p["enabled"]:
                    continue
                row = holders.get(p["user_id"])
                if row is None or (row["included"] and row["deleted_at"] is None):
                    self.of(p["user_id"]).note_saved(project_id)
        except Exception as e:  # noqa: BLE001 - a save never fails because of a mirror
            print(f"exuvia: mirrors: could not note a save of {project_id}: {e}", file=sys.stderr)

    async def final(self, project_id: str) -> None:
        """Push the project to every mirror that has it, before it is
        deleted. BackupRefused when the deleting person's own mirror fails
        (the project is to be kept); another person's failure is theirs."""
        ident = auth.current()
        by = OPERATOR if ident is None else ident.uid
        holders = await asyncio.to_thread(self.store.holders, project_id)
        for user in holders:
            m = self.of(user)
            if not await asyncio.to_thread(lambda m=m: m.enabled() and m.includes(project_id)):
                continue
            outcome = await m.run([project_id])
            if outcome.ok:
                continue
            if user == by:
                raise BackupRefused(
                    f"{project_id} was not deleted: its last push to your mirror failed ({outcome.error}). Fix "
                    "the mirror, or leave the project out of it (Mirror my code), then delete it"
                )
            print(f"exuvia: {m.label()}: the last push of {project_id} failed: {outcome.error}", file=sys.stderr)

    def deleted(self, project_id: str) -> None:
        self.store.forget_everywhere(project_id, time.time())

    # -- what an admin sees ----------------------------------------------------------------
    def overview(self) -> list[dict[str, Any]]:
        """Every person's mirror: whose, where to, how many projects, how it goes."""
        counts = self.store.counts()
        managed = managed_remote() is not None
        out = []
        for p in self.store.people():
            m = self.of(p["user_id"])
            who = m.person()
            out.append({
                "user": p["user_id"] or None,
                "name": "the operator" if p["user_id"] == OPERATOR else (who.name if who else p["user_id"]),
                "email": who.email if who else None,
                "remote": None if managed else p["remote"],
                "managed": managed,
                "branch": BRANCH if managed else p["branch"],
                "enabled": m.enabled(),
                "projects": counts.get(p["user_id"], 0),
                "last_ok_at": p["last_ok_at"],
                "last_run_at": p["last_run_at"],
                "attention": (p["failures"] or 0) >= ATTENTION_AFTER,
                "last_error": p["last_error"],
            })
        return out
