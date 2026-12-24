"""App-scoped reader access to published apps (#739).

An owner can grant a signed-in user or a group read access to one specific
published app (``(project, view)``) with an explicit list of owner-approved
current outputs (``approved_reads`` and optional ``approved_docs``).

Security invariants:
- App-scoped access alone grants NO project-wide viewer role: the reader
  cannot open the workbench, query other nodes, inspect run history or
  ``<node>__runs`` tables, download raw project data/code, or call agent/MCP
  tools.
- If an editor later adds another node to ``view.json``'s ``reads`` (or doc
  to ``docs``), that input is NOT exposed to app-scoped readers until the
  project owner explicitly approves it.
- Revocation takes effect immediately on subsequent requests.
- Projects that do not opt in keep their existing sharing behavior untouched.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
import uuid
import weakref
from typing import Any, Callable

from .app_policy import ROLE_NAME_RE, policy_protected_nodes
from .auth import RENDER_PASS_HEADER, RENDER_PASS_SECONDS, RenderPass
from .db import Database, HubRecordStore

TABLES = {
    "app_output_approvals": """create table if not exists app_output_approvals (
    scope text not null default '',
    project text not null,
    view text not null,
    approved_reads text not null,   -- json sorted list of approved node names
    approved_docs text not null,    -- json sorted list of approved doc names
    approved_at double precision not null,
    approved_by text,
    approved_by_user text,
    primary key (scope, project, view)
)""",
    "app_reader_grants": """create table if not exists app_reader_grants (
    scope text not null default '',
    id text not null,
    project text not null,
    view text not null,
    principal_kind text not null,   -- 'user' | 'group'
    principal_id text not null,     -- user uid or group id
    role text,                      -- optional app role name (e.g. employee, manager, org_analyst, app_admin)
    created_at double precision not null,
    created_by text,
    created_by_user text,
    revoked_at double precision,
    primary key (scope, id)
)""",
    "app_data_policies": """create table if not exists app_data_policies (
    scope text not null default '',
    project text not null,
    view text not null,
    policy text not null,           -- normalized json data policy (#778)
    version integer not null default 1,
    updated_at double precision not null,
    updated_by text,
    updated_by_user text,
    primary key (scope, project, view)
)""",
}

INDEXES = (
    "create index if not exists app_reader_grants_proj on app_reader_grants(scope, project, view)",
    "create index if not exists app_reader_grants_principal on app_reader_grants(scope, principal_kind, principal_id)",
)

_SCHEMA_LOCK_KEY = 42077801


def _clean_names(values: Any, label: str) -> list[str]:
    if values is None:
        return []
    if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
        raise ValueError(f"{label} must be a list of names")
    return sorted(dict.fromkeys(v.strip() for v in values if v.strip()))


def _clean_role(role: str | None) -> str | None:
    if role is None:
        return None
    val = str(role).strip()
    if not val:
        return None
    if not ROLE_NAME_RE.match(val):
        raise ValueError(f"invalid app role {role!r}: use letters, digits, '-' or '_'")
    return val


class AppAccessStore(HubRecordStore):
    TABLES, INDEXES = TABLES, INDEXES
    ARCHIVE_WHAT = "app reader access"
    OPTIONAL = frozenset({"app_output_approvals", "app_reader_grants", "app_data_policies"})
    _migrated_dbs: "weakref.WeakSet[Any]" = weakref.WeakSet()

    def __init__(self, db: Database, scope: str = "", owns_db: bool = False):
        super().__init__(db, scope, owns_db)
        if db not in self._migrated_dbs:
            cols = self.db.columns("app_reader_grants")
            if cols and "role" not in cols:
                with self.db.transaction():
                    if self.db.dialect == "postgres":
                        self.db.query(f"select pg_advisory_xact_lock({_SCHEMA_LOCK_KEY})")
                    cols = self.db.columns("app_reader_grants")
                    if "role" not in cols:
                        self._q("alter table app_reader_grants add column role text")
            self._migrated_dbs.add(db)
        self._lock = threading.Lock()
        self._version = 0

    def _replaced(self, data: dict[str, list[dict[str, Any]]]) -> None:
        self._changed()

    def _changed(self) -> None:
        with self._lock:
            self._version += 1

    # -- approved outputs per (project, view) --------------------------------
    def set_approved_outputs(
        self,
        project: str,
        view: str,
        reads: list[str],
        docs: list[str] | None = None,
        *,
        approved_by: str | None = None,
        approved_by_user: str | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        when = time.time() if now is None else now
        clean_reads = _clean_names(reads, "reads")
        clean_docs = _clean_names(docs or [], "docs")
        self._q(
            "insert into app_output_approvals "
            "(scope, project, view, approved_reads, approved_docs, approved_at, approved_by, approved_by_user) "
            "values (?,?,?,?,?,?,?,?) "
            "on conflict(scope, project, view) do update set "
            "approved_reads=excluded.approved_reads, approved_docs=excluded.approved_docs, "
            "approved_at=excluded.approved_at, approved_by=excluded.approved_by, "
            "approved_by_user=excluded.approved_by_user",
            (
                self.scope, project, view, json.dumps(clean_reads), json.dumps(clean_docs),
                when, approved_by, approved_by_user,
            ),
        )
        self._changed()
        out = self.approved_outputs(project, view)
        assert out is not None
        return out

    def approved_outputs(self, project: str, view: str) -> dict[str, Any] | None:
        rows = self._q(
            "select project, view, approved_reads, approved_docs, approved_at, approved_by, approved_by_user "
            "from app_output_approvals where scope=? and project=? and view=?",
            (self.scope, project, view),
        )
        if not rows:
            return None
        r = rows[0]
        return {
            "project": r["project"],
            "view": r["view"],
            "reads": json.loads(r["approved_reads"]),
            "docs": json.loads(r["approved_docs"]),
            "approved_at": r["approved_at"],
            "approved_by": r["approved_by"],
            "approved_by_user": r["approved_by_user"],
        }

    # -- data policies per (project, view) (#778) ----------------------------
    def set_policy(
        self,
        project: str,
        view: str,
        policy: dict[str, Any],
        *,
        updated_by: str | None = None,
        updated_by_user: str | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        when = time.time() if now is None else now
        payload = json.dumps(policy, sort_keys=True, separators=(",", ":"))
        with self.db.transaction():
            existing = self._q(
                "select version from app_data_policies where scope=? and project=? and view=?",
                (self.scope, project, view),
            )
            next_ver = (int(existing[0]["version"]) + 1) if existing else 1
            self._q(
                "insert into app_data_policies "
                "(scope, project, view, policy, version, updated_at, updated_by, updated_by_user) "
                "values (?,?,?,?,?,?,?,?) "
                "on conflict(scope, project, view) do update set "
                "policy=excluded.policy, version=excluded.version, "
                "updated_at=excluded.updated_at, updated_by=excluded.updated_by, "
                "updated_by_user=excluded.updated_by_user",
                (self.scope, project, view, payload, next_ver, when, updated_by, updated_by_user),
            )
        self._changed()
        out = self.get_policy(project, view)
        assert out is not None
        return out

    def get_policy(self, project: str, view: str) -> dict[str, Any] | None:
        rows = self._q(
            "select project, view, policy, version, updated_at, updated_by, updated_by_user "
            "from app_data_policies where scope=? and project=? and view=?",
            (self.scope, project, view),
        )
        if not rows:
            return None
        r = rows[0]
        return {
            "project": r["project"],
            "view": r["view"],
            "policy": json.loads(r["policy"]),
            "version": int(r["version"]),
            "updated_at": r["updated_at"],
            "updated_by": r["updated_by"],
            "updated_by_user": r["updated_by_user"],
        }

    def delete_policy(self, project: str, view: str) -> bool:
        rows = self._q(
            "select 1 from app_data_policies where scope=? and project=? and view=?",
            (self.scope, project, view),
        )
        if not rows:
            return False
        self._q(
            "delete from app_data_policies where scope=? and project=? and view=?",
            (self.scope, project, view),
        )
        self._changed()
        return True

    def policies_for(self, project: str) -> dict[str, dict[str, Any]]:
        rows = self._q(
            "select project, view, policy, version, updated_at, updated_by, updated_by_user "
            "from app_data_policies where scope=? and project=?",
            (self.scope, project),
        )
        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            out[r["view"]] = {
                "project": r["project"],
                "view": r["view"],
                "policy": json.loads(r["policy"]),
                "version": int(r["version"]),
                "updated_at": r["updated_at"],
                "updated_by": r["updated_by"],
                "updated_by_user": r["updated_by_user"],
            }
        return out

    def protected_nodes(self, project: str) -> frozenset[str]:
        """Nodes protected by (or private entitlement/role sources of) any app
        data policy on ``project``. Used to fail closed for anonymous links."""
        policies = self.policies_for(project)
        if not policies:
            return frozenset()
        nodes: set[str] = set()
        for view_name, prec in policies.items():
            nodes.update(policy_protected_nodes(prec["policy"]))
            ap = self.approved_outputs(project, view_name)
            if ap is not None:
                nodes.update(ap["reads"])
        return frozenset(nodes)

    # -- reader grants -------------------------------------------------------
    def grant(
        self,
        project: str,
        view: str,
        principal_kind: str,
        principal_id: str,
        *,
        role: str | None = None,
        created_by: str | None = None,
        created_by_user: str | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        if principal_kind not in ("user", "group"):
            raise ValueError("principal_kind must be 'user' or 'group'")
        if not principal_id:
            raise ValueError("principal_id is required")
        clean_role = _clean_role(role)
        when = time.time() if now is None else now
        existing = self._q(
            "select id, role from app_reader_grants "
            "where scope=? and project=? and view=? and principal_kind=? and principal_id=? and revoked_at is null limit 1",
            (self.scope, project, view, principal_kind, principal_id),
        )
        if existing:
            gid = existing[0]["id"]
            if role is not None and existing[0]["role"] != clean_role:
                self._q(
                    "update app_reader_grants set role=? where scope=? and project=? and id=?",
                    (clean_role, self.scope, project, gid),
                )
                self._changed()
            row = self.get_grant(project, gid)
            assert row is not None
            return row
        gid = uuid.uuid4().hex[:12]
        self._q(
            "insert into app_reader_grants "
            "(scope, id, project, view, principal_kind, principal_id, role, created_at, created_by, created_by_user, revoked_at) "
            "values (?,?,?,?,?,?,?,?,?,?,?)",
            (
                self.scope, gid, project, view, principal_kind, principal_id, clean_role,
                when, created_by, created_by_user, None,
            ),
        )
        self._changed()
        row = self.get_grant(project, gid)
        assert row is not None
        return row

    def update_grant_role(self, project: str, view: str, grant_id: str, role: str | None) -> dict[str, Any] | None:
        clean_role = _clean_role(role)
        rows = self._q(
            "select 1 from app_reader_grants "
            "where scope=? and project=? and view=? and id=? and revoked_at is null",
            (self.scope, project, view, grant_id),
        )
        if not rows:
            return None
        self._q(
            "update app_reader_grants set role=? "
            "where scope=? and project=? and view=? and id=? and revoked_at is null",
            (clean_role, self.scope, project, view, grant_id),
        )
        self._changed()
        return self.get_grant(project, grant_id)

    def get_grant(self, project: str, grant_id: str) -> dict[str, Any] | None:
        rows = self._q(
            "select id, project, view, principal_kind, principal_id, role, created_at, created_by, created_by_user, revoked_at "
            "from app_reader_grants where scope=? and project=? and id=?",
            (self.scope, project, grant_id),
        )
        if not rows:
            return None
        r = dict(rows[0])
        r["active"] = r.get("revoked_at") is None
        return r

    def grants_for(self, project: str, view: str | None = None, *, include_revoked: bool = False) -> list[dict[str, Any]]:
        where = ["scope=?", "project=?"]
        args: list[Any] = [self.scope, project]
        if view is not None:
            where.append("view=?")
            args.append(view)
        if not include_revoked:
            where.append("revoked_at is null")
        rows = self._q(
            "select id, project, view, principal_kind, principal_id, role, created_at, created_by, created_by_user, revoked_at "
            f"from app_reader_grants where {' and '.join(where)} order by created_at desc, id",
            tuple(args),
        )
        out = []
        for r in rows:
            d = dict(r)
            d["active"] = d.get("revoked_at") is None
            out.append(d)
        return out

    def revoke(self, project: str, view: str, grant_id: str, *, now: float | None = None) -> bool:
        rows = self._q(
            "select 1 from app_reader_grants "
            "where scope=? and project=? and view=? and id=? and revoked_at is null",
            (self.scope, project, view, grant_id),
        )
        if not rows:
            return False
        when = time.time() if now is None else now
        self._q(
            "update app_reader_grants set revoked_at=? "
            "where scope=? and project=? and view=? and id=? and revoked_at is null",
            (when, self.scope, project, view, grant_id),
        )
        self._changed()
        return True

    def forget_project(self, project: str) -> None:
        with self.db.transaction():
            self._q("delete from app_reader_grants where scope=? and project=?", (self.scope, project))
            self._q("delete from app_output_approvals where scope=? and project=?", (self.scope, project))
            self._q("delete from app_data_policies where scope=? and project=?", (self.scope, project))
        self._changed()

    def forget_group(self, group_id: str) -> None:
        self._q(
            "delete from app_reader_grants where scope=? and principal_kind='group' and principal_id=?",
            (self.scope, group_id),
        )
        self._changed()

    def has_active_grants(self, project: str) -> bool:
        return bool(
            self._q(
                "select 1 from app_reader_grants where scope=? and project=? and revoked_at is null limit 1",
                (self.scope, project),
            )
        )

    def projects_for_group(self, group_id: str) -> list[str]:
        rows = self._q(
            "select distinct project from app_reader_grants "
            "where scope=? and principal_kind='group' and principal_id=? and revoked_at is null",
            (self.scope, group_id),
        )
        return [r["project"] for r in rows]

    def reader_scope(self, project: str, ident: Any, groups: Any = None) -> dict[str, dict[str, Any]]:
        """Map ``view -> {view, approved_reads, approved_docs, grant_roles, policy}``
        for every app in ``project`` that signed-in user ``ident`` has an active
        app-scoped reader grant for (directly or via a group)."""
        if ident is None or not getattr(ident, "uid", None):
            return {}
        if getattr(ident, "method", None) in ("link", "publisher"):
            return {}
        grants = self.grants_for(project, include_revoked=False)
        if not grants:
            return {}
        matched_views: dict[str, set[str]] = {}
        uid = ident.uid
        for g in grants:
            matched = False
            if g["principal_kind"] == "user" and g["principal_id"] == uid:
                matched = True
            elif g["principal_kind"] == "group" and groups is not None:
                if groups.role(g["principal_id"], ident) is not None:
                    matched = True
            if matched:
                roles = matched_views.setdefault(g["view"], set())
                if g.get("role"):
                    roles.add(g["role"])
        if not matched_views:
            return {}
        policies = self.policies_for(project)
        out: dict[str, dict[str, Any]] = {}
        for v in sorted(matched_views):
            ap = self.approved_outputs(project, v)
            if ap is None:
                # Fail closed: never grant access without an explicit approved output list.
                continue
            out[v] = {
                "view": v,
                "approved_reads": frozenset(ap["reads"]),
                "approved_docs": frozenset(ap["docs"]),
                "grant_roles": frozenset(matched_views[v]),
                "policy": policies.get(v),
            }
        return out


class RenderPassStore(HubRecordStore):
    """DB-backed short-lived principal- and view-scoped render passes for
    multi-replica hubs (``X-Exuvia-Render``). Only SHA-256 hashes are stored,
    rows expire after a few minutes, and passes are revoked as soon as the
    picture is taken. Ephemeral: omitted from hub archives."""

    ARCHIVE_TABLES = ()
    TABLES = {
        "hub_render_passes": """create table if not exists hub_render_passes (
            scope text not null default '',
            hash text not null,
            project text not null,
            view text not null,
            uid text not null,
            acting text not null default '[]',
            expires_at double precision not null,
            primary key (scope, hash)
        )""",
    }
    INDEXES = (
        "create index if not exists hub_render_passes_exp on hub_render_passes(scope, expires_at)",
    )

    @staticmethod
    def _hash(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def issue(
        self,
        seconds: float = RENDER_PASS_SECONDS,
        *,
        project: str,
        view: str,
        uid: str,
        acting: tuple[str, ...] = (),
        now: float | None = None,
    ) -> tuple[dict[str, str], Callable[[], None]]:
        """Issue a short-lived ``X-Exuvia-Render`` pass bound to ``(project, view, uid, acting)``."""
        ts = time.time() if now is None else now
        token = "exr_" + secrets.token_urlsafe(32)
        h = self._hash(token)
        self._q("delete from hub_render_passes where scope=? and expires_at <= ?", (self.scope, ts))
        self._q(
            "insert into hub_render_passes (scope, hash, project, view, uid, acting, expires_at) "
            "values (?,?,?,?,?,?,?)",
            (self.scope, h, project, view, uid, json.dumps(list(acting)), ts + seconds),
        )

        def revoke() -> None:
            self._q("delete from hub_render_passes where scope=? and hash=?", (self.scope, h))

        return {RENDER_PASS_HEADER: token}, revoke

    def lookup(self, token: str | None, *, now: float | None = None) -> RenderPass | None:
        """Return the live ``RenderPass`` for ``token``, or None when invalid, expired, or revoked."""
        if not token or not token.startswith("exr_"):
            return None
        ts = time.time() if now is None else now
        h = self._hash(token)
        rows = self._q(
            "select project, view, uid, acting, expires_at from hub_render_passes where scope=? and hash=?",
            (self.scope, h),
        )
        if not rows:
            return None
        r = rows[0]
        if float(r["expires_at"]) <= ts:
            return None
        raw_acting = json.loads(r["acting"] or "[]")
        acting = tuple(str(a) for a in raw_acting if isinstance(a, str))
        return RenderPass(project=r["project"], view=r["view"], uid=r["uid"], acting=acting)

    def admits(self, token: str | None) -> bool:
        return self.lookup(token) is not None

    def forget_project(self, project: str) -> None:
        self._q("delete from hub_render_passes where scope=? and project=?", (self.scope, project))

