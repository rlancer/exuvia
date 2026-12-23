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

import json
import threading
import time
import uuid
from typing import Any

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
    created_at double precision not null,
    created_by text,
    created_by_user text,
    revoked_at double precision,
    primary key (scope, id)
)""",
}

INDEXES = (
    "create index if not exists app_reader_grants_proj on app_reader_grants(scope, project, view)",
    "create index if not exists app_reader_grants_principal on app_reader_grants(scope, principal_kind, principal_id)",
)


def _clean_names(values: Any, label: str) -> list[str]:
    if values is None:
        return []
    if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
        raise ValueError(f"{label} must be a list of names")
    return sorted(dict.fromkeys(v.strip() for v in values if v.strip()))


class AppAccessStore(HubRecordStore):
    TABLES, INDEXES = TABLES, INDEXES
    ARCHIVE_WHAT = "app reader access"
    OPTIONAL = frozenset({"app_output_approvals", "app_reader_grants"})

    def __init__(self, db: Database, scope: str = "", owns_db: bool = False):
        super().__init__(db, scope, owns_db)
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

    # -- reader grants -------------------------------------------------------
    def grant(
        self,
        project: str,
        view: str,
        principal_kind: str,
        principal_id: str,
        *,
        created_by: str | None = None,
        created_by_user: str | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        if principal_kind not in ("user", "group"):
            raise ValueError("principal_kind must be 'user' or 'group'")
        if not principal_id:
            raise ValueError("principal_id is required")
        when = time.time() if now is None else now
        existing = self._q(
            "select id from app_reader_grants "
            "where scope=? and project=? and view=? and principal_kind=? and principal_id=? and revoked_at is null limit 1",
            (self.scope, project, view, principal_kind, principal_id),
        )
        if existing:
            row = self.get_grant(project, existing[0]["id"])
            assert row is not None
            return row
        gid = uuid.uuid4().hex[:12]
        self._q(
            "insert into app_reader_grants "
            "(scope, id, project, view, principal_kind, principal_id, created_at, created_by, created_by_user, revoked_at) "
            "values (?,?,?,?,?,?,?,?,?,?)",
            (self.scope, gid, project, view, principal_kind, principal_id, when, created_by, created_by_user, None),
        )
        self._changed()
        row = self.get_grant(project, gid)
        assert row is not None
        return row

    def get_grant(self, project: str, grant_id: str) -> dict[str, Any] | None:
        rows = self._q(
            "select id, project, view, principal_kind, principal_id, created_at, created_by, created_by_user, revoked_at "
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
            "select id, project, view, principal_kind, principal_id, created_at, created_by, created_by_user, revoked_at "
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
        """Map ``view -> {view, approved_reads: frozenset, approved_docs: frozenset}``
        for every app in ``project`` that signed-in user ``ident`` has an active
        app-scoped reader grant for (directly or via a group)."""
        if ident is None or not getattr(ident, "uid", None):
            return {}
        if getattr(ident, "method", None) in ("link", "publisher"):
            return {}
        grants = self.grants_for(project, include_revoked=False)
        if not grants:
            return {}
        matched_views: set[str] = set()
        uid = ident.uid
        for g in grants:
            if g["principal_kind"] == "user" and g["principal_id"] == uid:
                matched_views.add(g["view"])
            elif g["principal_kind"] == "group" and groups is not None:
                if groups.role(g["principal_id"], ident) is not None:
                    matched_views.add(g["view"])
        if not matched_views:
            return {}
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
            }
        return out
