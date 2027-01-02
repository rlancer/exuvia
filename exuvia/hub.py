"""Many projects behind one server.

A hub is a directory whose sub-directories are exuvia projects. Projects are
loaded on first use, each with its own workspace, scheduler state and agent.
A host application (one that treats each of its documents as a project) gets:

* create / delete / list projects, optionally from a template directory;
* one ``tick()`` that advances every project's schedules and says when the
  next one is due, so the host can sleep in between;
* ``state()`` — a change counter and a busy flag — plus ``export()`` /
  ``restore()`` of everything (code, run history, artifacts), so a host with
  an ephemeral disk can persist the hub somewhere durable and bring it back.
  With a remote artifact store (``artifacts.py``) the export leaves out the
  outputs the store already holds; with a shared database (``EXUVIA_DB``,
  see ``db.py``) it leaves out the records, which already live there.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import os
import re
import shutil
import sqlite3
import sys
import tarfile
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from . import auth, delegation, envvars, filestamp, isolation, locks, run_identity
from .artifacts import artifact_store
from .db import HUB_STORES, database_url, shared_database
from .executor import Executor, NoExecutor, RemoteExecutor
from .pool import WarmPool
from .sources import SourcePool
from .project import ACTION_DIR, VIEW_DIR, Project, clean_name, is_link
from .store import Store, project_scope, stored_paths_at
from .table_grants import refusal

PROJECT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
SKIP_DIRS = {"__pycache__", "node_modules"}
DB_REL = ".exuvia/exuvia.db"
PACKAGES_REL = ".exuvia/packages/"
# A project's own secrets key (envvars.Keyring), when the server has none.
SECRETS_KEY_REL = f".exuvia/{envvars.KEY_FILE}"
# A project's run-identity signing key (run_identity.py): never exported.
RUN_IDENTITY_KEY_REL = f".exuvia/{run_identity.KEY_FILENAME}"
# A standalone project's instance ID file (#585): never exported or accepted from archives.
PROJECT_INSTANCE_REL = ".exuvia/project-instance"
# Parts extracted from multi-output artifacts (node_outputs.part_file): a cache.
PARTS_REL = ".exuvia/parts/"
# Rows a partitioned node's run returned, until they are committed (node_outputs._staging).
STAGING_REL = ".exuvia/staging/"
# The hub's user list (users.py), under the hub's directory beside the
# projects, unless EXUVIA_DB holds it. Exports carry it at the same path.
HUB_USERS_DB = ".exuvia/hub.db"
# How long the share link the headless browser (render.py) opens a project with, for an
# email's picture or the agent's screenshot_view, lasts at most (Hub.render_access): it
# is revoked as soon as the picture is taken.
RENDER_LINK_SECONDS = 300
# Its name in the project's Share dialog, which lists it while it lasts.
RENDER_LINK_LABEL = "picture (headless browser)"
# The hub's own secrets key (envvars.Keyring), for its groups' secrets
# (groups.py) when the server has no EXUVIA_SECRETS_KEY. Exports carry it then.
HUB_SECRETS_KEY = f".exuvia/{envvars.KEY_FILE}"
# Package installs shared by the hub's projects (packages.py), beside them.
# Projects that resolve to the same packages share an install, and it outlives
# restarts and exuvia upgrades that leave the packages as they were.
HUB_PACKAGES = ".exuvia/packages"
# The modules of the npm packages the hub's projects' views import (npm.py): a
# cache shared by them, beside them.
HUB_NPM = ".exuvia/npm"
NPM_REL = ".exuvia/npm/"
# Where the hub's warm runners (Hub.pool) start: a folder of their own, so
# their warm imports never search the hub's folder, where a project named
# like a library would shadow it.
HUB_RUNNERS = ".exuvia/runners"
# Pauses between attempts to remove a folder (see _remove_tree).
REMOVE_RETRY_DELAYS = (0.05, 0.1, 0.2, 0.4, 0.8)
# How often a hub with the internal scheduler looks for projects not loaded
# whose files now hold a schedule (Hub.load_scheduled).
SCHEDULE_SCAN_S = 60


class StillInUse(OSError):
    """A folder could not be removed because a file in it is still open."""


class Hub:
    def __init__(self, root: str | Path, templates: str | Path | None = None):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.templates_dir = Path(templates).resolve() if templates else None
        self._ctxs: dict[str, Any] = {}
        # Held by create / delete / apply_template / restore / close; each of
        # them that changes a project also holds that project's lock.
        self._lock = asyncio.Lock()
        # project id -> the lock held while it loads (get) or changes under
        # the hub lock: projects load side by side, and never while one of
        # those changes it.
        self._project_locks: dict[str, asyncio.Lock] = {}
        self._structural = 0  # creates / deletes / restores
        self._retired = 0  # change counts of workspaces that were unloaded
        self._export_path: Path | None = None
        # How to label code changes found when a project next loads.
        self._load_origin: dict[str, str] = {}
        # Who made those changes (name, user id), when someone did (fork).
        self._load_author: dict[str, tuple[str | None, str | None]] = {}
        # Everyone who has signed in (set by create_hub_app when people sign in).
        self.users: Any = None
        # Who can open and change each project (sharing.py; set by
        # create_hub_app when the hub has any auth). None: everyone can.
        self.sharing: Any = None
        # The people's MCP servers for the built-in agent (agent_mcp.py).
        self.mcp: Any = None
        # Groups of projects and the variables they share (groups.py; set by
        # create_hub_app), and the keyring for those variables' secrets.
        self.groups: Any = None
        self.resources: Any = None
        self.turns: Any = None  # on its connections (turns.py; set with it)
        self.integrations: Any = None
        # When each person last opened and changed each project (activity.py;
        # set by create_hub_app, in the groups' database).
        self.activity: Any = None
        self.audit: Any = None  # the audit log (audit.py)
        # Read-only keys for the data API (datakeys.py; set by create_hub_app).
        self.data_keys: Any = None
        # The names that open a view as an app at a hostname of its own
        # (apphosts.py; set by create_hub_app).
        self.apps: Any = None
        # Scoped push publisher grants (publishers.py; set by create_hub_app).
        self.publishers: Any = None
        # Who may fill in an editable table without editing its project (table_grants.py; set by create_hub_app).
        self.table_grants: Any = None
        # App-scoped reader access grants and output approvals (app_access.py; set by create_hub_app).
        self.app_access: Any = None
        # Short-lived principal- and view-scoped render passes (app_access.RenderPassStore; set by create_hub_app).
        self.render_passes: Any = None
        # Every project's code backed up to a git repository (backup.py; set
        # by create_hub_app).
        self.backup: Any = None
        # Scheduled exports to a bucket (s3backup.py; EXUVIA_BACKUP_S3, None: off).
        self.s3_backup: Any = None
        # Each person's own mirror of the projects they pick (mirrors.py; set
        # by create_hub_app unless EXUVIA_MIRRORS=off).
        self.mirrors: Any = None
        # Short-lived ES256 run-identity assertion issuer (run_identity.py; set
        # by create_hub_app when EXUVIA_RUN_IDENTITY_AUDIENCES is configured).
        self.run_identity: Any = None
        # Opaque, hub-managed project instance IDs (#585) and user-confirmed
        # identity handoffs (#587), stored in the hub DB outside project archives.
        self.project_instances: Any = None
        self.handoffs: Any = None
        self.active_attempts: Any = None
        self.keyring = envvars.Keyring(self.root / ".exuvia")
        # Projects whose code is managed outside the hub (locks.py).
        self.locks = locks.from_env()
        # The isolated worker pools the operator defined, and which project
        # must run in which (isolation.py; set by create_hub_app).
        self.executor_pools = isolation.pools_from_env()
        self.isolation: Any = None
        # The runs of runs_on nodes, waiting for or held by runners on
        # people's machines, for every project (runners.py).
        from .runners import Broker

        self.runners = Broker()
        # The projects a request may see (create_hub_app filters by sharing).
        self.visible: Any = self.list
        # The hub's ASGI app (set by create_hub_app): its MCP endpoint calls
        # the hub's API in process (mcp_http.HubLocalBackend).
        self.app: Any = None
        # Warm runners for every project's runs (pool.py), started with the
        # hub (start) and closed with it; a project stopping leaves them be.
        # None when nodes run on a remote executor (EXUVIA_EXECUTOR_URL).
        self.pool: WarmPool | None = (
            None if os.environ.get("EXUVIA_EXECUTOR_URL") or self.executor_pools else WarmPool(self.root / HUB_RUNNERS, warm_runners())
        )
        self.source_pool = SourcePool()
        self._pool_started = False
        # Whether each project not loaded has a schedule, by the stamp of the
        # files that say (_has_schedule): loaded only when it does.
        self._schedules: dict[str, tuple[tuple[filestamp.Stamp, ...], bool]] = {}
        self._scanning: asyncio.Task[None] | None = None

    def start(self) -> None:
        """Warm the shared runners (once; get() does it too)."""
        if self.pool is not None and not self._pool_started:
            self._pool_started = True
            self.pool.start()
        if self.resources is not None and any(r["kind"] != "secret" for r in self.resources.catalog()):
            self.source_pool.start()

    # -- projects ------------------------------------------------------------
    def exists(self, project_id: str) -> bool:
        return (self.root / project_id / "nodes").is_dir()

    def ids(self) -> list[str]:
        return sorted(p.name for p in self.root.iterdir() if p.is_dir() and PROJECT_ID.match(p.name) and self.exists(p.name))

    def list(self) -> list[dict[str, Any]]:
        out = []
        for pid in self.ids():
            ctx = self._ctxs.get(pid)
            project = ctx.ws.project if ctx else Project(self.root / pid)
            out.append({
                "id": pid,
                "name": project.name,
                "nodes": len(project.node_files()),
                "loaded": ctx is not None,
                # What its settings say it is about, else how its README begins.
                "description": project.description or project.readme_summary(),
                "tags": project.tags,
                # An outside agent working in it now (agentwork.py): only a loaded project can have one.
                "working": ctx.ws.agent_work.busy() if ctx else None,
            })
        return out

    def working(self) -> dict[str, dict[str, Any]]:
        """The projects an outside agent is working in now, by id (agentwork.py)."""
        out = {}
        for pid, ctx in list(self._ctxs.items()):
            busy = ctx.ws.agent_work.busy()
            if busy is not None:
                out[pid] = busy
        return out

    def files_changed(self, project_id: str) -> float | None:
        """When the project's code last changed on disk: its newest node file
        or ``exuvia.json`` (the time it changed for anyone, before activity.py
        noted it)."""
        project = Project(self.root / project_id)
        times = []
        for f in (*project.node_files(), project.root / "exuvia.json"):
            try:
                times.append(f.stat().st_mtime)
            except OSError:
                pass
        return max(times, default=None)

    def project_name(self, project_id: str) -> str:
        ctx = self._ctxs.get(project_id)
        return (ctx.ws.project if ctx else Project(self.root / project_id)).name

    def view_names(self, project_id: str) -> list[str]:
        """The project's views, read from its folder when it isn't loaded."""
        ctx = self._ctxs.get(project_id)
        return (ctx.ws.project if ctx else Project(self.root / project_id)).view_names()

    def templates(self) -> list[str]:
        if not self.templates_dir or not self.templates_dir.is_dir():
            return []
        return sorted(p.name for p in self.templates_dir.iterdir() if p.is_dir() and PROJECT_ID.match(p.name))

    def _project_lock(self, project_id: str) -> asyncio.Lock:
        return self._project_locks.setdefault(project_id, asyncio.Lock())

    def code_saved(self, project_id: str) -> None:
        """A project's code or tags changed (revisions.py, any thread): the hub
        backup and the mirrors that have it push in a while."""
        if self.backup is not None:
            self.backup.note_saved(project_id)
        if self.mirrors is not None:
            self.mirrors.note_saved(project_id)

    def project_instance(self, project_id: str) -> str | None:
        """Opaque hub-managed instance ID for ``project_id`` (#585)."""
        if self.project_instances is None or not self.exists(project_id):
            return None
        return self.project_instances.ensure(project_id)

    def redeem_handoff(
        self,
        *,
        code: str,
        audience: str,
        callback_url: str | None = None,
        destination_origin: str | None = None,
        tx: str | None = None,
        project: str | None = None,
        project_instance: str | None = None,
        now: float | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """Atomically redeem a user-confirmed project identity handoff (#587)
        and recheck live user status, project instance, and editor access."""
        if self.handoffs is None:
            return None, "handoff_unavailable"
        rec, reason = self.handoffs.consume(
            code=code,
            audience=audience,
            callback_url=callback_url,
            destination_origin=destination_origin,
            tx=tx,
            project=project,
            project_instance=project_instance,
            now=now,
        )
        if rec is None:
            return None, reason

        pid = rec["project"]
        if not PROJECT_ID.match(pid) or not self.exists(pid):
            return None, "project_not_found"
        cur_instance = self.project_instance(pid)
        if cur_instance != rec["project_instance"]:
            return None, "project_mismatch"

        user_info: dict[str, Any] = {
            "id": rec["sub"],
            "name": rec["user_name"],
            "email": rec["user_email"],
        }
        if self.users is not None:
            user = self.users.get(rec["sub"])
            if user is None or user.disabled:
                return None, "user_disabled"
            role = delegation.fresh_user_role(self, pid, user)
            from .sharing import at_least

            if not at_least(role, "editor"):
                return None, "access_lost"
            user_info = {"id": user.id, "name": user.name, "email": user.email}

        issuer = (
            self.run_identity.issuer
            if self.run_identity is not None
            else run_identity.configured_issuer()
        )
        return (
            {
                "valid": True,
                "iss": issuer,
                "aud": rec["audience"],
                "sub": rec["sub"],
                "user": user_info,
                "project": pid,
                "project_instance": rec["project_instance"],
                "action": rec["action"],
                "confirmed_at": rec["confirmed_at"],
                "tx": rec["tx"],
            },
            "ok",
        )

    def _project_store_ro(self, project_id: str) -> tuple[Store, bool]:
        """Return ``(store, should_close)`` for ``project_id`` whether loaded or not."""
        ctx = self._ctxs.get(project_id)
        if ctx is not None:
            return ctx.ws.store, False
        from .store import open_store

        return open_store(Project(self.root / project_id)), True

    def restricted_summary(self, project_id: str) -> dict[str, Any]:
        """Summary of private delegated runs/outputs/state/posts for ``project_id`` (#588)."""
        if not PROJECT_ID.match(project_id) or not self.exists(project_id):
            return {"has_data": False, "owners": [], "runs": 0, "in_flight": 0, "nodes": [], "state_nodes": [], "posts": 0}
        st, close_it = self._project_store_ro(project_id)
        try:
            return st.restricted_summary()
        finally:
            if close_it:
                st.close()

    def _matches_sole_owner(self, owners: set[str], *, user_id: str | None = None, email: str | None = None) -> bool:
        if len(owners) != 1:
            return False
        sole = next(iter(owners))
        if user_id:
            return user_id == sole
        if email and self.users is not None:
            u = self.users.get(sole)
            if u is not None and u.email:
                return email.strip().lower() == u.email.strip().lower()
        return False

    def check_sharing_broadening(
        self,
        project_id: str,
        *,
        proposed_general: str | None = None,
        add_user_id: str | None = None,
        add_email: str | None = None,
        add_link: bool = False,
        target_group: str | None = None,
        new_owner: str | None = None,
    ) -> str | None:
        """Return a block reason when ``EXUVIA_DELEGATED_OUTPUT_POLICY=private``
        forbids broadening access to ``project_id`` while restricted delegated
        outputs, derived state, or in-flight runs exist (#588)."""
        if delegation.output_policy() != "private":
            return None
        summary = self.restricted_summary(project_id)
        if not summary["has_data"]:
            return None
        owners = set(summary["owners"])
        if not owners and self.sharing is not None:
            cur_owner = self.sharing.rules(project_id, fresh=True).owner_id
            if cur_owner:
                owners = {cur_owner}

        blocked = False
        if proposed_general is not None and proposed_general != "private":
            blocked = True
        if add_link:
            blocked = True
        if new_owner is not None:
            cur_owner = self.sharing.rules(project_id, fresh=True).owner_id if self.sharing is not None else None
            if new_owner != cur_owner or not self._matches_sole_owner(owners, user_id=new_owner):
                blocked = True
        if add_user_id is not None or add_email is not None:
            if not self._matches_sole_owner(owners, user_id=add_user_id, email=add_email):
                blocked = True
        if target_group is not None and self.groups is not None:
            desc = self.groups.describe(target_group)
            g_owner = (desc.get("owner") or {}).get("id")
            if g_owner and not self._matches_sole_owner(owners, user_id=g_owner):
                blocked = True
            for m in self.groups.members(target_group):
                pr = m["principal"]
                if pr.startswith("user:"):
                    if not self._matches_sole_owner(owners, user_id=pr[len("user:"):]):
                        blocked = True
                        break
                elif pr.startswith("email:"):
                    if not self._matches_sole_owner(owners, email=pr[len("email:"):]):
                        blocked = True
                        break
                else:
                    blocked = True
                    break
        if not blocked:
            return None
        parts: list[str] = []
        if summary["in_flight"]:
            parts.append(f"{summary['in_flight']} in-flight delegated run(s)")
        saved = summary["runs"] - summary["in_flight"]
        if saved > 0:
            parts.append(f"{saved} restricted run(s)")
        if summary["state_nodes"]:
            parts.append(f"derived state on {', '.join(summary['state_nodes'][:5])}")
        if summary["posts"]:
            parts.append(f"{summary['posts']} timeline post(s)")
        detail = ", ".join(parts) or "restricted delegated data"
        hint = delegation.CLEAR_RESTRICTED_HINT.format(project=project_id)
        return (
            f"Cannot broaden access to project {project_id!r} under EXUVIA_DELEGATED_OUTPUT_POLICY=private "
            f"while private delegated results remain ({detail}). {hint}"
        )

    def check_group_broadening(
        self,
        gid: str,
        *,
        add_user_id: str | None = None,
        add_email: str | None = None,
        new_owner: str | None = None,
    ) -> str | None:
        """Block adding another person or changing owner on a group that holds
        a project with private delegated outputs or derived state (#588)."""
        if delegation.output_policy() != "private" or self.groups is None:
            return None
        pids = list(self.groups.projects(gid))
        if self.app_access is not None:
            for pid in self.app_access.projects_for_group(gid):
                if pid not in pids:
                    pids.append(pid)
        for pid in pids:
            if not self.exists(pid):
                continue
            reason = self.check_sharing_broadening(
                pid, add_user_id=add_user_id, add_email=add_email, new_owner=new_owner
            )
            if reason is not None:
                return reason
        return None

    def verify_live_attempt(self, claims: dict[str, Any]) -> tuple[bool, str]:
        """Fail-closed live check for ``POST /api/identity/verify`` with
        ``check_active=True`` (#584). Uses the shared hub database so it works
        across replicas even when ``project`` is not loaded in memory here."""
        from .sharing import at_least

        sub = claims.get("sub")
        project = claims.get("project")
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
            or not isinstance(project, str)
            or not isinstance(node, str)
            or not isinstance(run_id, str)
            or isinstance(attempt, bool)
            or not isinstance(attempt, int)
            or not isinstance(trigger, str)
            or not isinstance(aud, str)
            or not isinstance(jti, str)
        ):
            return False, "state_unavailable"
        user = None
        if self.users is not None:
            user = self.users.get(sub)
            if user is None or user.disabled:
                return False, "user_disabled"
        if not PROJECT_ID.match(project) or not self.exists(project):
            return False, "project_not_found"
        cur_instance = self.project_instance(project)
        if cur_instance is not None and claimed_instance != cur_instance:
            return False, "project_mismatch"

        ctx = self._ctxs.get(project)
        st, close_it = self._project_store_ro(project)
        try:
            run = st.run(run_id)
            if run is None or run.get("node") != node:
                return False, "run_not_found"
            if (ctx is not None and run_id in ctx.ws._cancelled) or run.get("status") == "cancelled":
                return False, "run_cancelled"
            if run.get("status") in ("success", "cached", "failed"):
                return False, "run_completed"

            active = (
                self.active_attempts.get(project, run_id)
                if self.active_attempts is not None
                else (ctx.ws._get_active_attempt(run_id) if ctx is not None else None)
            )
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

            if user is not None and not at_least(delegation.fresh_user_role(self, project, user), "editor"):
                return False, "access_lost"

            if trigger in delegation.USER_TRIGGERS:
                if delegated or run.get("started_by_user") != sub:
                    return False, "subject_mismatch"
                return True, "active"

            if trigger == "schedule":
                if not delegated or run.get("authorized_by_user") != sub:
                    return False, "subject_mismatch"
                graph = ctx.ws.graph if ctx is not None else Project(self.root / project).load()
                ev = delegation.evaluate_project(
                    self.root / project,
                    graph,
                    st,
                    node,
                    user_lookup=self.users.get if self.users is not None else None,
                    user_role=(lambda u, pid=project: delegation.fresh_user_role(self, pid, u)) if self.users is not None else None,
                    visibility_info=lambda uid=None, pid=project: delegation.hub_visibility(self, pid, uid),
                )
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
        finally:
            if close_it:
                st.close()

    async def get(self, project_id: str) -> Any:
        """The loaded project (workspace + agent), starting it on first use.
        A loaded project is returned at once; loading one waits only for
        that project (another load of it, or a change to it), not for other
        projects' loads."""
        ctx = self._ctxs.get(project_id)
        if ctx is not None:
            return ctx
        from .agent import Agent
        from .server import Ctx
        from .workspace import Workspace

        self.start()
        async with self._project_lock(project_id):
            ctx = self._ctxs.get(project_id)
            if ctx is None:
                ws = Workspace(
                    self.root / project_id,
                    origin=self._load_origin.pop(project_id, "load"),
                    author=self._load_author.pop(project_id, (None, None)),
                    packages_store=self.root / HUB_PACKAGES,
                    npm_store=self.root / HUB_NPM,
                    pool=self.pool,
                    executor=self._executor(),
                    active_attempts=self.active_attempts,
                )
                ws.api_prefix = f"/p/{project_id}/api"
                ws.runners, ws.project_id = self.runners, project_id
                if self.isolation is not None:
                    ws.isolation = lambda local, pid=project_id: self.isolation.pool_for(pid, local=local)
                ws.packages.builds = ws.packages.local  # a build runs a package's code: not here, when nodes don't
                if self.project_instances is not None:
                    ws.project_instance_id = self.project_instances.ensure(project_id)
                ws.lock = self.locks.get(project_id)
                ws.render_access = (
                    lambda view=None, params=None, pid=project_id, _ws=ws: self.render_access(
                        pid, view=view, ws=_ws, params=params
                    )
                )
                if self.groups is not None:
                    ws.inherited_env = lambda pid=project_id: self.inherited_env(pid)
                if self.resources is not None:
                    ws.connection = lambda name, pid=project_id: self.resources.connection(pid, name, self.keyring)
                    ws.resources = self.resources
                    ws.source_pool = self.source_pool
                    ws.turns = self.turns
                if self.integrations is not None:
                    ws.integrations = self.integrations
                    ws.refresh_integrations = lambda pid=project_id: self.integrations.refresh_expiring(pid, self.keyring)
                if self.users is not None:
                    ws.user_lookup = self.users.get
                    ws.user_role = lambda user, pid=project_id: delegation.fresh_user_role(self, pid, user)
                if self.sharing is not None:
                    ws.caller_role = lambda pid=project_id: self.sharing.current_role(pid)
                ws.table_refusal = lambda name, pid=project_id, _ws=ws: refusal(
                    self.app_access, pid, _ws.graph, name, who="the people who edit the project, not by an agent")
                ws.visibility_info = lambda uid=None, pid=project_id: delegation.hub_visibility(self, pid, uid)
                ws.run_identity = self.run_identity
                ws.active_attempts = self.active_attempts
                if self.backup is not None or self.mirrors is not None:
                    ws.code_saved = lambda pid=project_id: self.code_saved(pid)
                try:
                    await ws.start()
                except BaseException:
                    await ws.stop()
                    ws.store.close()
                    raise
                ctx = Ctx(ws, Agent(ws, command="hub"))
                ctx.agent.mcp = self.mcp
                self._ctxs[project_id] = ctx
            return ctx

    def _executor(self) -> Executor | None:
        """Where a project's nodes run unless it must run in a pool. None: on
        this machine, with the warm runners of ``self.pool``."""
        url = os.environ.get("EXUVIA_EXECUTOR_URL")
        if url:
            return RemoteExecutor(url, os.environ.get("EXUVIA_EXECUTOR_TOKEN"), contained=True)
        if self.isolation is not None and self.isolation.local_off():
            return NoExecutor()
        return None

    async def create(
        self, project_id: str, name: str | None = None, template: str | None = None,
        access: str | None = None, owner: str | None = None,
    ) -> None:
        """A new project. With sharing on, ``owner`` (a user id; default: the
        signed-in person, nobody for the operator) owns it and ``access`` is
        what everyone else signed in gets (default: sharing.new_project_general)."""
        name = clean_name(name) if name else None
        owner = self._new_owner(project_id, access, owner)
        target = self.root / project_id
        if target.exists():
            raise FileExistsError(project_id)
        if template:
            if template not in self.templates():
                raise ValueError(f"unknown template {template!r}")
            assert self.templates_dir is not None
            shutil.copytree(
                self.templates_dir / template, target, ignore=shutil.ignore_patterns("__pycache__", ".exuvia")
            )
        project = Project(target)  # creates nodes/ and .exuvia/
        if name:
            project.update_config(lambda cfg: cfg.__setitem__("name", name))
        self._init_access(project_id, owner, access)

    def _new_owner(self, project_id: str, access: str | None, owner: str | None) -> str | None:
        """Check a new project's id and access; its owner (default: the
        signed-in person, nobody for the operator)."""
        from . import auth
        from .sharing import GENERAL

        if not PROJECT_ID.match(project_id):
            raise ValueError("project ids are 1-64 letters, digits, `-` or `_`")
        if access is not None and access not in GENERAL:
            raise ValueError(f"access must be one of {', '.join(GENERAL)}")
        if owner is None:
            return auth.current_uid()
        if self.users is None or self.users.get(owner) is None:
            raise ValueError(f"no user {owner} to own the project")
        return owner

    def _init_access(self, project_id: str, owner: str | None, access: str | None) -> None:
        """A new project's sharing, and nothing left under its id from one deleted before."""
        if self.project_instances is not None:
            self.project_instances.rotate(project_id)
        if self.sharing is not None:
            self.sharing.init_project(project_id, owner, access)
        if self.groups is not None:  # nor a group membership left under that id
            self.groups.forget_project(project_id)
        if self.resources is not None:
            self.resources.forget_project(project_id)
        if self.integrations is not None:
            self.integrations.forget_project(project_id)
        if self.isolation is not None:
            self.isolation.forget_project(project_id)
        self.source_pool.invalidate([project_id])
        self._structural += 1

    async def fork(
        self, source_id: str, project_id: str, name: str | None = None,
        access: str | None = None, owner: str | None = None,
    ) -> dict[str, Any]:
        """A new project ``project_id`` with a copy of ``source_id``'s code:
        what its code download holds (exports.code_files), as it is now.

        The copy is the new owner's to change, so it takes nothing that would
        act for, or reveal more of, the original: no run history or outputs,
        no sharing, no group (whose secrets its editors could read), no
        secret (a variable's plain value comes along, which anyone who can
        open the original can read already), no failure webhook (its
        failures would be reported as the original's). Every schedule
        starts paused, so the copy doesn't fetch alongside the original.
        ``exuvia.json`` records where it came from (``forked_from``). Its
        code history starts with one save, origin ``fork``, by whoever made
        it. What is done after the copy is ``_finish_new``'s, which an
        import (``import_archive``) shares.

        Returns what the copy still needs: ``needs`` (the variables to set
        again: the original's secrets and what its group gave it, each
        requested in the copy's Environment), ``paused`` (scheduled nodes)
        and ``no_data`` (push and runs_on nodes, whose data comes from
        someone's machine)."""
        from .exports import code_files

        if not self.exists(source_id):
            raise KeyError(source_id)
        src = (await self.get(source_id)).ws

        def copy(target: Path) -> dict[str, Any]:
            if self._ctxs.get(source_id) is None or self._ctxs[source_id].ws is not src:
                raise KeyError(source_id)  # deleted (or replaced) while this waited
            root = src.project.root.resolve()
            with src.editing():  # no save lands halfway through the copy
                latest = src.store.code_revisions(limit=1)
                for rel in dict.fromkeys(code_files(src.project, src.graph)):
                    path = (src.project.root / rel).resolve()
                    # A symlink in the project must not carry a file from elsewhere into the copy.
                    if not path.is_file() or not path.is_relative_to(root):
                        continue
                    dest = target / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(path, dest)
            return {"project": source_id, "name": src.project.name,
                    "revision": latest[0]["id"] if latest else None}

        # The original's variables: a plain value comes along; a secret, and
        # what its group gives it, are asked for again.
        def env(origin: dict[str, Any]) -> list[tuple[str, str | None, str]]:
            out: list[tuple[str, str | None, str]] = []
            why = f"{origin['name']} has it as a secret, and a copy doesn't take secrets"
            for r in src.env.rows():
                if not r["secret"] and r["readable"]:
                    out.append((r["name"], r["value"], ""))
                else:
                    out.append((r["name"], None, why))
            group, inherited = src.inherited_vars()
            if group is not None:
                why = f"{origin['name']} gets it from the group {group['name']}, and a copy doesn't take a group's variables"
                out += [(v["name"], None, why) for v in inherited if v["source"] == "group" and not v["overridden"]]
            return out

        out, _ = await self._finish_new(project_id, name, access, owner, copy=copy, env=env, how="fork")
        return out

    async def import_archive(
        self, archive: Any, project_id: str, name: str | None = None,
        access: str | None = None, owner: str | None = None,
    ) -> dict[str, Any]:
        """A new project ``project_id`` made from an export (transfer.py,
        checked with ``transfer.read_archive``), as a fork is made from a
        project on this hub (``_finish_new``): every schedule paused, no
        failure webhook, no group, and each of its variables asked for again
        by name (an export carries no value). ``exuvia.json`` records where
        it came from (``forked_from``, with ``hub`` and ``tier``).

        A full export also brings its records (code history, runs, the
        timeline, node state), its outputs and who it was shared with: each
        person found here by email gets their role, and its owner owns it
        when they are on this hub (``owner`` and ``access`` given here win).
        Who could not be matched is returned as ``not_shared``.

        Returns fork's answer, with ``tier`` and, from a full export,
        ``records`` (rows brought in), ``outputs``, ``missing_outputs`` (what
        the source could not include) and ``not_shared``."""
        from . import transfer

        meta = archive.manifest
        tier = archive.tier
        src = meta.get("source") if isinstance(meta.get("source"), dict) else {}
        sharing = meta.get("sharing") if tier == "full" and isinstance(meta.get("sharing"), dict) else None
        if sharing is not None and self.sharing is not None and self.users is not None:
            if owner is None and isinstance(sharing.get("owner"), str):
                found = self.users.by_email(sharing["owner"])
                owner = found.id if found is not None and not found.disabled else None
            if access is None and sharing.get("general") in ("private", "view", "edit"):
                access = sharing["general"]
        counts: dict[str, Any] = {}

        def unpack(target: Path) -> dict[str, Any]:
            archive.extract_to(target)
            return {"hub": src.get("hub") if isinstance(src.get("hub"), str) else None,
                    "project": str(src.get("project") or ""), "name": str(src.get("name") or src.get("project") or "project"),
                    "revision": src.get("revision") if isinstance(src.get("revision"), str) else None, "tier": tier}

        def records(target: Path, store: Any) -> None:
            if tier != "full":
                return
            with tempfile.TemporaryDirectory(prefix="exuvia-import-") as scratch:
                db = Path(scratch) / transfer.RECORDS
                if archive.extract_records(db):
                    counts["records"] = transfer.load_records(db, store)

        def env(origin: dict[str, Any]) -> list[tuple[str, str | None, str]]:
            where = f"{origin['name']} on {origin['hub']}" if origin.get("hub") else origin["name"]
            why = {
                "secret": f"{where} has it as a secret, and an export carries no values",
                "plain": f"{where} sets it, and an export carries no values",
                "group": f"{where} gets it from its group, and an export carries no values",
                "hub": f"{where} gets it from its hub, and an export carries no values",
            }
            return [(e["name"], None, why.get(e["kind"], why["secret"])) for e in transfer.env_needed(meta)]

        out, how = await self._finish_new(
            project_id, name, access, owner, copy=unpack, env=env, how="import", records=records,
        )
        out["tier"] = tier
        if tier == "full":
            out["records"] = counts.get("records", 0)
            out["outputs"] = sum(1 for rel in archive.files if rel.startswith(transfer.ARTIFACTS_DIR))
            out["missing_outputs"] = [m for m in meta.get("missing_outputs") or [] if isinstance(m, str)]
            out["not_shared"] = self._share_from(project_id, sharing) if sharing is not None else []
        return out

    def _share_from(self, project_id: str, sharing: dict[str, Any]) -> list[str]:
        """Give each member of an export's sharing their role on the project
        made from it, matched by email; returns the emails nobody here has."""
        from . import auth

        members = sharing.get("members") if isinstance(sharing.get("members"), list) else []
        missing: list[str] = []
        owner_email = sharing.get("owner") if isinstance(sharing.get("owner"), str) else None
        if owner_email and (self.users is None or self.users.by_email(owner_email) is None):
            missing.append(owner_email)
        if self.sharing is None or self.users is None:
            return missing + [m["email"] for m in members if isinstance(m, dict) and isinstance(m.get("email"), str)]
        owner_id = self.sharing.rules(project_id, fresh=True).owner_id
        for m in members:
            if not isinstance(m, dict) or not isinstance(m.get("email"), str):
                continue
            found = self.users.by_email(m["email"])
            if found is None:
                missing.append(m["email"])
                continue
            if found.id == owner_id or m.get("role") not in ("viewer", "editor"):
                continue
            try:
                self.sharing.grant(project_id, m["role"], user_id=found.id, by=auth.current_uid())
            except (KeyError, ValueError):
                missing.append(m["email"])
        return missing

    async def _finish_new(
        self, project_id: str, name: str | None, access: str | None, owner: str | None, *,
        copy: Any, env: Any, how: str, records: Any = None,
    ) -> tuple[dict[str, Any], str]:
        """Make a new project ``project_id`` as a copy of something else (a
        project here: fork; an export: import_archive), and finish it the
        same way whatever it came from. ``copy(target)`` writes its files and
        returns where it came from; ``records(target, store)`` (an import's)
        puts records in its store before it first loads; ``env(origin)``
        lists its variables as (name, plain value or None to ask for it,
        why).

        Finishing it: named ``name`` (default "Copy of <the original's>"), no
        failure webhook, ``forked_from`` recorded, every schedule paused,
        nothing in the database left by a deleted project of the same id,
        fresh sharing and no group, its code history's next save labelled
        ``how`` by whoever made it, and each variable set or asked for.
        Returns (the answer: id, name, forked_from, needs, paused, no_data;
        ``how``)."""
        from . import auth
        from .store import open_store

        name = clean_name(name) if name else None
        owner = self._new_owner(project_id, access, owner)
        target = self.root / project_id
        if target.exists():
            raise FileExistsError(project_id)
        async with self._lock, self._project_lock(project_id):
            if target.exists():
                raise FileExistsError(project_id)
            try:
                target.mkdir(parents=True)
                origin = await asyncio.to_thread(copy, target)

                def mutate(cfg: dict[str, Any]) -> None:
                    cfg.pop("failure_webhook", None)
                    cfg["name"] = name or f"Copy of {origin['name']}"
                    cfg["forked_from"] = origin

                project = Project(target)  # creates nodes/ and .exuvia/
                project.update_config(mutate)
                graph = project.load()
                paused = sorted(n.name for n in graph.nodes.values() if n.schedule and not n.parse_error)
                store = open_store(project)
                try:
                    store.delete_all()  # nothing a deleted project of this id left in a shared database
                    if records is not None:
                        await asyncio.to_thread(records, target, store)
                    for node in paused:
                        store.set_paused(node, True)
                finally:
                    store.close()
            except BaseException:
                await _remove_tree(target)
                raise
            self._init_access(project_id, owner, access)
            if how == "fork" and self.isolation is not None:
                self.isolation.inherit(origin["project"], project_id)
            self._load_origin[project_id] = how
            self._load_author[project_id] = (auth.current_id(), auth.current_uid())
        copy_ws = (await self.get(project_id)).ws
        needs: list[str] = []
        for var, value, why in env(origin):
            if value is not None:
                copy_ws.env.set(var, value, False, auth.current_id())
            elif var not in needs and copy_ws.request_env_var(var, why, how)["status"] == "requested":
                needs.append(var)
        copy_ws.bus.publish({"type": "env"})
        no_data = sorted(n.name for n in copy_ws.graph.nodes.values() if n.push or n.runs_on)
        return {"id": project_id, "name": copy_ws.project.name, "forked_from": origin,
                "needs": needs, "paused": paused, "no_data": no_data}, how

    async def apply_template(self, project_id: str, template: str) -> None:
        """Bring an existing project's code in line with a template: its node
        files, views, ``exuvia.json`` and notes are replaced by the template's,
        and node files and views the template does not have are removed (a
        view is replaced as a whole folder, so no stale file of an old version
        lingers). The project keeps its name, its description and tags (when it
        has any), run history and stored outputs, and every removed file stays
        restorable from its code revisions. For projects whose code is
        maintained somewhere else (a host that ships it as a template)."""
        if template not in self.templates():
            raise ValueError(f"unknown template {template!r}")
        if not self.exists(project_id):
            raise KeyError(project_id)
        assert self.templates_dir is not None
        source = self.templates_dir / template
        target = self.root / project_id
        async with self._lock, self._project_lock(project_id):
            await self._unload(project_id)
            before = Project(target)
            own = {"name": before.name, "description": before.description, "tags": before.tags}
            source_nodes = source / "nodes"
            keep = {p.name for p in source_nodes.iterdir() if p.is_file()} if source_nodes.is_dir() else set()
            for path in (target / "nodes").iterdir():
                if path.is_file() and path.name not in keep:
                    path.unlink()
            await _remove_tree(target / VIEW_DIR)
            await _remove_tree(target / ACTION_DIR)
            shutil.copytree(
                source, target, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__", ".exuvia")
            )
            Project(target).update_config(lambda cfg: cfg.update({k: v for k, v in own.items() if v}))
            self._load_origin[project_id] = "template"
            self._structural += 1

    # -- groups (groups.py) --------------------------------------------------------
    def group_env(self, gid: str) -> envvars.Env:
        """A group's variables, with a project's rules (envvars.Env)."""
        return envvars.Env(self.groups.vars(gid), self.keyring)

    def hub_env(self) -> envvars.Env:
        """The hub's own variables, every project's (groups.HubVars), with a
        project's rules."""
        return envvars.Env(self.groups.hub_vars(), self.keyring)

    def render_access(
        self,
        project_id: str,
        *,
        view: str | None = None,
        ws: Any = None,
        params: dict[str, Any] | None = None,
    ) -> tuple[dict[str, str], Any]:
        """Headers that let the headless browser (render.py), drawing an email's
        picture or the agent's screenshot_view, open one project/view, read-only,
        and what revokes them.

        For a signed-in user previewing a view on a hub with ``render_passes``,
        issues a short-lived ``X-Exuvia-Render`` pass bound to ``(project_id,
        view, uid, acting)`` after checking the principal's effective access
        (project role or app-scoped reader grant + data policy), so the browser
        renders with that principal's exact permissions without ever elevating
        an app reader to project access.

        For views protected by an app data policy, anonymous links and
        unauthenticated callers are refused (``PermissionError``) rather than
        rendering an access-denied error page. For views without a policy and
        no signed-in user (e.g. background email pictures or API-token callers),
        falls back to a temporary share link (revoked once the picture is taken).
        Without sharing (a hub with no auth), no headers are needed."""
        app_access = getattr(self, "app_access", None)
        policy_rec = app_access.get_policy(project_id, view) if (app_access is not None and view) else None
        ident = auth.current()
        signed_in_user = (
            ident is not None
            and bool(ident.uid)
            and ident.method not in ("link", "publisher")
        )
        role = self.sharing.role(project_id, ident) if self.sharing is not None else "owner"
        render_passes = getattr(self, "render_passes", None)

        if signed_in_user and view and render_passes is not None:
            assert ident is not None and ident.uid is not None
            if role is not None:
                acting = (project_id,) if ident.acts_on(project_id) else ()
                return render_passes.issue(
                    RENDER_LINK_SECONDS,
                    project=project_id,
                    view=view,
                    uid=ident.uid,
                    acting=acting,
                )
            scope = (
                app_access.reader_scope(project_id, ident, getattr(self, "groups", None))
                if app_access is not None
                else {}
            )
            entry = scope.get(view)
            if entry is None:
                raise PermissionError(f"you do not have access to view {view} in project {project_id}")
            if entry.get("policy") is not None:
                if ws is None:
                    ctx = self._ctxs.get(project_id)
                    ws = ctx.ws if ctx is not None else None
                if ws is None:
                    raise PermissionError(
                        f"view {view} is protected by an app data policy and cannot be previewed before the project is loaded"
                    )
                from .app_policy import PolicyDeniedError, evaluate_policy

                resolved = ws.resolve_params(params or None)
                try:
                    rp = evaluate_policy(
                        ws,
                        project_id,
                        view,
                        entry["policy"],
                        entry["approved_reads"],
                        entry["approved_docs"],
                        ident,
                        entry.get("grant_roles") or frozenset(),
                        resolved,
                    )
                except PolicyDeniedError as e:
                    raise PermissionError(str(e)) from e
                if not rp.roles or (not rp.outputs and not rp.docs):
                    raise PermissionError(
                        f"you do not have access to any outputs or documents in view {view} under its data policy"
                    )
            return render_passes.issue(
                RENDER_LINK_SECONDS,
                project=project_id,
                view=view,
                uid=ident.uid,
                acting=(),
            )

        if policy_rec is not None:
            if ident is not None and ident.method == "link":
                raise PermissionError(
                    f"view {view} is protected by an app data policy; anonymous links cannot access it — "
                    "sign in with an authorized account for a signed-in preview"
                )
            raise PermissionError(
                f"view {view} is protected by an app data policy and requires a signed-in preview "
                "with an authorized account"
            )
        if self.sharing is None:
            return {}, (lambda: None)
        if role is None:
            raise PermissionError(f"you do not have access to project {project_id}")
        row, token = self.sharing.create_link(project_id, RENDER_LINK_LABEL, time.time() + RENDER_LINK_SECONDS, by=None)
        return {"X-Exuvia-Link": token}, (lambda: self.sharing.revoke_link(project_id, row["id"]))

    def inherited_env(self, project_id: str) -> dict[str, Any] | None:
        """What a project gets from above it: ``{group, rows}``, ``group``
        its group (None outside one) and ``rows`` its group's variables then
        the hub's, values decrypted, each with ``source`` (``group`` or
        ``hub``); the group's comes first, and wins. None when there are
        none and no group. Read from the database every time, so a change on
        another replica reaches the next run."""
        group = self.groups.group_of(project_id, fresh=True)
        rows: list[dict[str, Any]] = []
        if self.integrations is not None:
            rows.extend(self.integrations.secrets(project_id, self.keyring))
        if group is not None:
            for r in self.group_env(group["id"]).rows():
                r["source"] = "group"
                if not r["readable"]:
                    r["problem"] = (
                        f"it is group {group['name']}'s, and was encrypted with a key this hub does not have: set "
                        "EXUVIA_SECRETS_KEY to that key (or put the hub's .exuvia/secrets.key back), or enter it again"
                    )
                rows.append(r)
        if self.resources is not None:
            rows.extend(self.resources.secrets(project_id, self.keyring))
        for r in self.hub_env().rows():
            r["source"] = "hub"
            if not r["readable"]:
                r["problem"] = (
                    "it is the hub's, and was encrypted with a key this hub does not have: set EXUVIA_SECRETS_KEY "
                    "to that key (or put the hub's .exuvia/secrets.key back), or have an admin enter it again"
                )
            rows.append(r)
        if group is None and not rows:
            return None
        return {"group": group, "rows": rows}

    def seal_group_env(self) -> None:
        """Encrypt again, with the current key, the group and hub secrets
        saved with another (rotation), as projects do when they load."""
        if self.groups is None:
            return
        if self.resources is not None:
            for name in self.resources.reseal(self.keyring):
                print(f"exuvia: cannot decrypt hub resource {name}", file=sys.stderr)
        if self.integrations is not None:
            for name in self.integrations.reseal(self.keyring):
                print(f"exuvia: cannot decrypt hub integration {name}", file=sys.stderr)
        for gid in self.groups.all_env_groups():
            for name in self.group_env(gid).seal_all():
                print(f"exuvia: group {gid}'s secret {name} cannot be decrypted with this hub's key", file=sys.stderr)
        for name in self.hub_env().seal_all():
            print(f"exuvia: the hub's secret {name} cannot be decrypted with this hub's key", file=sys.stderr)

    def env_changed(self, projects: list[str] | None = None) -> None:
        """Tell the loaded projects among ``projects`` (None: all of them)
        that their variables changed (their workbench's Environment panel
        reloads)."""
        self.source_pool.invalidate(projects)
        for pid in list(self._ctxs) if projects is None else projects:
            ctx = self._ctxs.get(pid)
            if ctx is not None:
                ctx.ws.bus.publish({"type": "env"})

    async def _unload(self, project_id: str) -> None:
        ctx = self._ctxs.pop(project_id, None)
        if ctx is None:
            return
        for sid in list(ctx.agent.running):
            ctx.agent.cancel(sid)
        await ctx.ws.stop()
        ctx.ws.store.close()
        self._retired += ctx.ws.bus.version

    async def delete(self, project_id: str) -> None:
        """Delete a project, after its last backup when the hub backs up and
        its last push to every mirror that has it (backup.BackupRefused when
        the backup or the deleting person's own mirror fails: the project is kept)."""
        if self.backup is not None:
            await self.backup.final(project_id)
        if self.mirrors is not None:
            await self.mirrors.final(project_id)
        async with self._lock, self._project_lock(project_id):
            await self._unload(project_id)
            try:
                await _remove_tree(self.root / project_id)
            finally:
                self._structural += 1
            shared = _shared_store(project_id)
            if shared is not None:
                shared.delete_all()
            if self.sharing is not None:
                self.sharing.forget(project_id)
            if self.groups is not None:
                self.groups.forget_project(project_id)
            if self.resources is not None:
                self.resources.forget_project(project_id)
            if self.integrations is not None:
                self.integrations.forget_project(project_id)
            if self.isolation is not None:
                self.isolation.forget_project(project_id)
            if self.project_instances is not None:
                self.project_instances.forget(project_id)
            if self.active_attempts is not None:
                self.active_attempts.forget_project(project_id)
            self.source_pool.invalidate([project_id])
            if self.activity is not None:
                self.activity.forget(project_id)
            if self.data_keys is not None:
                self.data_keys.forget_project(project_id)
            if self.apps is not None:
                self.apps.forget_project(project_id)
            if self.publishers is not None:
                self.publishers.forget_project(project_id)
            if self.table_grants is not None:
                self.table_grants.forget_project(project_id)
            if self.app_access is not None:
                self.app_access.forget_project(project_id)
            if self.render_passes is not None:
                self.render_passes.forget_project(project_id)
            if self.backup is not None:
                self.backup.deleted(project_id)
            if self.mirrors is not None:
                self.mirrors.deleted(project_id)
            self._load_origin.pop(project_id, None)
            self._load_author.pop(project_id, None)
        from .artifacts import memory_cache
        from .outputs import invalidate_project

        invalidate_project(project_id)
        memory_cache().drop_project(project_id)
        store = artifact_store()
        if store is not None:
            try:
                await asyncio.to_thread(store.delete_under, f"{project_id}/")
            except Exception as e:  # noqa: BLE001 - the project is gone either way; say what was left behind
                print(f"exuvia: could not delete {project_id}'s outputs from {store.describe()}: {e}", file=sys.stderr)

    async def close(self) -> None:
        if self.backup is not None:
            await self.backup.close()
        if self.s3_backup is not None:
            await self.s3_backup.close()
        if self.mirrors is not None:
            await self.mirrors.close()
        if self._scanning is not None:
            self._scanning.cancel()
            await asyncio.gather(self._scanning, return_exceptions=True)
            self._scanning = None
        async with self._lock:
            for pid in list(self._project_locks):
                async with self._project_lock(pid):  # a load in progress finishes first
                    await self._unload(pid)
        if self.pool is not None:
            self.pool.close()
        self.source_pool.close()
        if self.data_keys is not None:
            self.data_keys.close()  # writes the usage still counted in memory, before the database closes
        if self.sharing is not None:
            self.sharing.close()
        if self.groups is not None:
            self.groups.close()
        if self.users is not None:
            self.users.close()
        if self.mcp is not None:
            self.mcp.close()

    # -- scheduling ------------------------------------------------------------
    def _with_schedules(self, project_ids: list[str]) -> set[str]:
        """Those of ``project_ids`` whose nodes have a schedule, from their
        files: each parsed again only when its node files or exuvia.json
        changed since. A project that cannot be read counts: loading it
        says what is wrong. Blocking: run it on a thread."""
        out = set()
        for pid in project_ids:
            root = self.root / pid
            try:
                now = time.time_ns()
                stamp = _schedule_stamp(root)
                kept = self._schedules.get(pid)
                if kept is None or kept[0] != stamp:
                    kept = (stamp, any(n.schedule for n in Project(root).load().nodes.values()))
                    if filestamp.settled(stamp, now):
                        self._schedules[pid] = kept
                if kept[1]:
                    out.add(pid)
            except Exception:  # noqa: BLE001 - see above
                out.add(pid)
        return out

    async def _scheduled_ids(self) -> list[str]:
        """The projects a tick has to look at: those loaded (a schedule set
        since is in their graph), and those not loaded that have a schedule.
        Loading the others would start their file watchers for nothing (two
        inotify instances each, and Linux allows 128 by default)."""
        ids = self.ids()
        found = await asyncio.to_thread(self._with_schedules, [p for p in ids if p not in self._ctxs])
        return [p for p in ids if p in self._ctxs or p in found]

    async def load_scheduled(self) -> None:
        """For the internal scheduler, where each project's workspace runs its
        own schedule: load every project with a schedule, now and then every
        SCHEDULE_SCAN_S for one whose files gained a schedule on disk. The
        others load on first use. Runs until cancelled (close)."""
        while True:
            for pid in await self._scheduled_ids():
                if pid in self._ctxs:
                    continue
                try:
                    await self.get(pid)
                except Exception as e:  # noqa: BLE001 - one broken project must not keep the others' schedules from loading
                    print(f"exuvia: could not load {pid} to run its schedule: {type(e).__name__}: {e}", file=sys.stderr)
            await asyncio.sleep(SCHEDULE_SCAN_S)

    def start_loading_scheduled(self) -> None:
        """Start load_scheduled in the background: the server answers while
        the projects load. close() stops it."""
        if self._scanning is None:
            self._scanning = asyncio.create_task(self.load_scheduled())

    async def tick(self) -> dict[str, Any]:
        """Advance every project's schedules. A project that fails to load or
        tick is reported under ``errors`` (project id → reason) and skipped;
        it never stops the other projects' schedules. A project not loaded
        with no schedule has nothing to advance, and is left unloaded."""
        started: dict[str, list[str]] = {}
        upcoming: list[float] = []
        errors: dict[str, str] = {}
        for pid in await self._scheduled_ids():
            try:
                ctx = await self.get(pid)
                due = await ctx.ws.tick()
                nxt = ctx.ws.next_fire_at()
            except Exception as e:  # noqa: BLE001 - one broken project must not stall the hub
                errors[pid] = f"{type(e).__name__}: {e}"[:500]
                print(f"exuvia: schedule tick failed for {pid}: {errors[pid]}", file=sys.stderr)
                continue
            if due:
                started[pid] = due
            if nxt is not None:
                upcoming.append(nxt)
        out: dict[str, Any] = {"started": started, "next": min(upcoming) if upcoming else None}
        if errors:
            out["errors"] = errors
        return out

    # -- persistence -------------------------------------------------------------
    def state(self) -> dict[str, Any]:
        ctxs = list(self._ctxs.values())
        return {
            "version": self._structural + self._retired + sum(c.ws.bus.version for c in ctxs),
            "busy": any(c.ws.busy or c.agent.running for c in ctxs),
            "projects": len(self.ids()),
            "loaded": len(ctxs),
            # A host that stops an idle hub wakes it for a pending backup
            # (backup.py), and keeps it up while one runs.
            "backup_due_at": self.backup.due_at() if self.backup is not None else None,
            "backing_up": any(b is not None and b.running for b in (self.backup, self.s3_backup)),
            # The same for people's own mirrors (mirrors.py).
            "mirror_due_at": self.mirrors.due_at() if self.mirrors is not None else None,
            "mirroring": bool(self.mirrors is not None and self.mirrors.running),
        }

    def export(self) -> Path:
        """``dump()``, for a download: the file is the hub's, which deletes
        it at the next export."""
        out = self.dump()
        if self._export_path and self._export_path != out:
            self._export_path.unlink(missing_ok=True)
        self._export_path = out
        return out

    def dump(self) -> Path:
        """Write every project to a .tar.gz and return its path; the caller
        deletes it. Run databases are copied through SQLite's backup API, so
        this is safe mid-run. Outputs already in a remote artifact store (see
        artifacts.py) are left out: the restored project downloads them when
        it reads them."""
        fd, name = tempfile.mkstemp(prefix="exuvia-hub-", suffix=".tar.gz")
        os.close(fd)
        out = Path(name)
        try:
            self._dump_to(out)
        except BaseException:
            out.unlink(missing_ok=True)  # a full disk is not filled further by the part written
            raise
        return out

    def _dump_to(self, out: Path) -> None:
        remote = artifact_store() is not None
        # With EXUVIA_SECRETS_KEY the export carries encrypted secrets only;
        # without it, each project's own key goes along so a restore keeps them.
        own_key_stays = bool(envvars.server_keys())
        with tempfile.TemporaryDirectory(prefix="exuvia-export-") as scratch, tarfile.open(out, "w:gz") as tar:
            for pid in self.ids():
                base = self.root / pid
                # The database first: it says which outputs the store already has.
                db = base / DB_REL
                copy: Path | None = None
                # With a shared database the records live there, not in the archive.
                shared = _shared_store(pid)
                if shared is None and db.is_file():
                    copy = Path(scratch) / f"{pid}.db"
                    ctx = self._ctxs.get(pid)
                    if ctx is not None:
                        ctx.ws.store.backup_to(copy)
                    else:
                        _backup_db(db, copy)
                if not remote:
                    stored: set[str] = set()
                elif shared is not None:
                    stored = shared.stored_paths(include_parts=True)
                else:
                    stored = stored_paths_at(copy) if copy is not None else set()
                # nodes/ marks a project folder for restore(); it is added on its
                # own because a project with no nodes has no file inside it.
                try:
                    tar.add(base / "nodes", arcname=f"{pid}/nodes", recursive=False)
                except FileNotFoundError:
                    continue  # deleted since it was listed
                for path in sorted(_files_in(base)):
                    rel = path.relative_to(base)
                    if not path.is_file() or SKIP_DIRS & set(rel.parts):
                        continue
                    posix = rel.as_posix()
                    if posix.startswith(DB_REL):
                        continue  # the live database (and its -wal/-shm) is copied above
                    if posix.startswith(PACKAGES_REL):
                        continue  # installed packages: rebuilt from pyproject.toml when the project loads
                    if posix.startswith(NPM_REL):
                        continue  # fetched npm modules: fetched again from package.json when a view needs them
                    if posix.startswith(PARTS_REL):
                        continue  # extracted from the artifacts on the next read
                    if posix.startswith(STAGING_REL):
                        continue  # a run in progress: its rows are committed, or dropped, when it ends
                    if posix == SECRETS_KEY_REL and own_key_stays:
                        continue  # the server's EXUVIA_SECRETS_KEY encrypts: the archive holds no key
                    if posix == RUN_IDENTITY_KEY_REL:
                        continue  # signing keys never leave the hub or enter exports
                    if posix == PROJECT_INSTANCE_REL:
                        continue  # project instance IDs are hub-managed and never taken from archives
                    if rel.name.endswith((".tmp", ".part")):
                        continue  # half-written artifacts
                    if posix in stored:
                        continue  # durable in the remote artifact store
                    with contextlib.suppress(FileNotFoundError):  # removed since it was listed, as an old output is
                        tar.add(path, arcname=f"{pid}/{posix}")
                if copy is not None:
                    tar.add(copy, arcname=f"{pid}/{DB_REL}")
            # The user list, the projects' sharing, the groups, the data keys and the
            # app addresses, unless a shared database holds them.
            stores = [s for s in (getattr(self, name) for name in HUB_STORES) if s is not None]
            if stores and not database_url():
                users = Path(scratch) / "hub.db"
                for s in stores:
                    s.dump_to(users)
                tar.add(users, arcname=HUB_USERS_DB)
            # The hub's own key, for its groups' secrets: as a project's, only
            # when EXUVIA_SECRETS_KEY does not encrypt them.
            hub_key = self.root / HUB_SECRETS_KEY
            if not own_key_stays and hub_key.is_file():
                tar.add(hub_key, arcname=HUB_SECRETS_KEY)

    async def restore(self, blob: bytes) -> list[str]:
        """Replace the projects found in an export archive."""
        with tempfile.TemporaryDirectory(prefix="exuvia-import-") as scratch:
            try:
                with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
                    tar.extractall(scratch, filter="data")  # refuses links and paths outside
            except (tarfile.TarError, OSError, EOFError) as e:
                raise ValueError(f"not a exuvia hub export: {e}") from e
            found = sorted(
                p.name for p in Path(scratch).iterdir() if p.is_dir() and PROJECT_ID.match(p.name) and (p / "nodes").is_dir()
            )
            users = Path(scratch) / HUB_USERS_DB
            if not found:
                raise ValueError("the archive contains no projects")
            # The archive's user list and sharing replace this hub's (roles,
            # disabled users and who can open what included), unless a shared
            # database holds them.
            if users.is_file() and not database_url():
                has_users = "users" in _sqlite_tables(users)
                for name in HUB_STORES:
                    store = getattr(self, name)
                    # An archive without a user list keeps this hub's people (and so their names).
                    if store is not None and (name != "users" or has_users):
                        store.replace_from(users)
            # The hub's key comes along with the groups it encrypts; with a
            # shared database (whose groups the archive does not replace) it
            # only fills in a key this hub does not have yet.
            key = Path(scratch) / HUB_SECRETS_KEY
            target = self.root / HUB_SECRETS_KEY
            if key.is_file() and (not database_url() or not target.is_file()):
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(key, target)
                os.chmod(target, 0o600)
                self.keyring = envvars.Keyring(self.root / ".exuvia")
            async with self._lock:
                try:
                    for pid in found:
                        async with self._project_lock(pid):
                            await self._unload(pid)
                            # The target must be gone: moving onto a folder that
                            # survived would put the project inside it, at pid/pid.
                            await _remove_tree(self.root / pid)
                            shutil.move(str(Path(scratch) / pid), str(self.root / pid))
                            (self.root / pid / PROJECT_INSTANCE_REL).unlink(missing_ok=True)
                            if self.project_instances is not None:
                                self.project_instances.rotate(pid)
                            self._load_origin[pid] = "import"
                finally:
                    self._structural += 1
        return found


def _schedule_stamp(root: Path) -> tuple[filestamp.Stamp, ...]:
    """The stamp (filestamp.py) of a project's node files and exuvia.json:
    what says whether it has a schedule (Hub._with_schedules)."""
    out = []
    for p in (root / "exuvia.json", root / "nodes"):
        with contextlib.suppress(OSError):
            out.append(filestamp.stamp(str(p)))
    with contextlib.suppress(OSError), os.scandir(root / "nodes") as it:
        for e in it:
            out.append(filestamp.stamp(e.path))
    return tuple(sorted(out))


def warm_runners() -> int:
    """How many runners a hub keeps warm for all its projects together:
    ``EXUVIA_HUB_WARM_RUNNERS``, by default ``EXUVIA_MAX_PARALLEL`` (4)."""
    raw = os.environ.get("EXUVIA_HUB_WARM_RUNNERS") or os.environ.get("EXUVIA_MAX_PARALLEL") or "4"
    try:
        return max(0, int(raw))
    except ValueError:
        raise ValueError(f"EXUVIA_HUB_WARM_RUNNERS must be a whole number, not {raw!r}") from None


def _files_in(folder: Path) -> Iterator[Path]:
    """Every file under ``folder``, without going through links to other folders."""
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames[:] = [d for d in dirnames if not is_link(os.path.join(dirpath, d))]
        for name in filenames:
            yield Path(dirpath, name)


async def _remove_tree(path: Path) -> None:
    """Remove ``path`` completely, or raise ``StillInUse``. On Windows a file
    closed a moment ago (the run database, a file watcher's handle, a virus
    scanner reading a new file) can stay locked briefly, so removal is retried
    with a short backoff. A folder that survives every attempt is an error,
    never a silent half-removal that a later copy or move lands inside."""
    for delay in (*REMOVE_RETRY_DELAYS, None):
        shutil.rmtree(path, ignore_errors=True)
        if not path.exists():
            return
        if delay is not None:
            await asyncio.sleep(delay)
    raise StillInUse(f"could not remove {path.name}: a file in it is still in use; try again")


def _sqlite_tables(path: Path) -> set[str]:
    """The tables in a SQLite file (an archive's hub.db may hold only some)."""
    con = sqlite3.connect(path)
    try:
        return {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
    except sqlite3.DatabaseError:
        return set()
    finally:
        con.close()


def _backup_db(src: Path, dst: Path) -> None:
    source = sqlite3.connect(src)
    dest = sqlite3.connect(dst)
    try:
        source.backup(dest)
    finally:
        dest.close()
        source.close()


def _shared_store(project_id: str) -> Store | None:
    """The project's records in the shared database, when ``EXUVIA_DB`` names
    one (None: each project keeps its own SQLite file)."""
    url = database_url()
    if not url:
        return None
    return Store(shared_database(url), scope=project_scope(project_id), owns_db=False)
