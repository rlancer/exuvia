"""Scoped data publisher permissions for named push nodes (#740).

A project owner can grant a revocable publishing permission for named push
nodes within one project, either to a signed-in user (``kind="user"``) or to
an automation identity authenticated by a scoped bearer token
(``kind="token"``, ``exp_...``).

Publishing permission alone grants NO project reads, NO code edits, and NO
arbitrary runs: it permits only pushing/retracting the approved push nodes
(including atomic push batches whose targets are all approved) and triggering
their normal downstream cascade.

Tokens start with ``exp_``. Only their SHA-256 hash is stored; the token
itself is returned once when created. Revocation invalidates the in-memory
lookup cache immediately.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any

from .db import Database, HubRecordStore

PREFIX = "exp_"
MAX_NAME = 80
MAX_NODES = 200
SEEN_EVERY = 60.0
SEEN_MAX = 4096

TABLES = {
    "project_publishers": """create table if not exists project_publishers (
    scope text not null default '',
    id text not null,
    project text not null,
    kind text not null,           -- 'user' or 'token'
    name text not null,           -- label for token, or note/name for user grant
    user_id text,                 -- users.py id for kind='user'; null for kind='token'
    nodes text not null,          -- json sorted list of approved push node names
    token_hash text,              -- sha256 of exp_... token; null for kind='user'
    token_hint text,              -- last 4 characters of token; null for kind='user'
    created_at double precision not null,
    created_by text,
    created_by_user text,
    revoked_at double precision,
    last_used double precision,
    primary key (scope, id)
)""",
}

INDEXES = (
    "create index if not exists project_publishers_project on project_publishers(scope, project)",
    "create index if not exists project_publishers_user on project_publishers(scope, project, user_id)",
    "create unique index if not exists project_publishers_token on project_publishers(scope, token_hash)",
)

COLS = (
    "id, project, kind, name, user_id, nodes, token_hint, "
    "created_at, created_by, created_by_user, revoked_at, last_used"
)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def looks_like_token(value: str | None) -> bool:
    return bool(value) and value.startswith(PREFIX) and 20 <= len(value) <= 200  # type: ignore[union-attr]


def clean_nodes(nodes: Any) -> list[str]:
    if not isinstance(nodes, list) or not all(isinstance(n, str) for n in nodes):
        raise ValueError("nodes must be a list of push node names")
    out = sorted(dict.fromkeys(n.strip() for n in nodes if n.strip()))
    if not out:
        raise ValueError("at least one push node name is required")
    if len(out) > MAX_NODES:
        raise ValueError(f"a publisher grant covers at most {MAX_NODES} push nodes")
    return out


@dataclass(frozen=True)
class PublisherGrant:
    id: str
    project: str
    kind: str  # "user" | "token"
    name: str
    user_id: str | None
    nodes: tuple[str, ...]

    def as_identity_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "project": self.project,
            "kind": self.kind,
            "name": self.name,
            "nodes": list(self.nodes),
        }


def _row_dict(r: dict[str, Any]) -> dict[str, Any]:
    out = dict(r)
    raw = out.get("nodes")
    out["nodes"] = json.loads(raw) if isinstance(raw, str) else list(raw or [])
    out["active"] = out.get("revoked_at") is None
    return out


class PublisherStore(HubRecordStore):
    TABLES, INDEXES = TABLES, INDEXES
    ARCHIVE_WHAT = "project publishers"
    OPTIONAL = frozenset({"project_publishers"})

    def __init__(self, db: Database, scope: str = "", owns_db: bool = False):
        super().__init__(db, scope, owns_db)
        self._lock = threading.Lock()
        self._seen: dict[str, tuple[PublisherGrant | None, float]] = {}
        self._version = 0

    def _replaced(self, data: dict[str, list[dict[str, Any]]]) -> None:
        self._changed()

    def _changed(self) -> None:
        with self._lock:
            self._version += 1
            self._seen.clear()

    def create_token(
        self,
        project: str,
        name: str,
        nodes: list[str],
        *,
        created_by: str | None = None,
        created_by_user: str | None = None,
        now: float | None = None,
    ) -> tuple[dict[str, Any], str]:
        """Create a scoped automation publisher token for ``nodes`` in ``project``."""
        now = time.time() if now is None else now
        clean = clean_nodes(nodes)
        label = " ".join((name or "").split())[:MAX_NAME] or "publisher"
        token = PREFIX + secrets.token_urlsafe(32)
        gid = uuid.uuid4().hex[:12]
        self._q(
            "insert into project_publishers "
            "(scope, id, project, kind, name, user_id, nodes, token_hash, token_hint, "
            "created_at, created_by, created_by_user, revoked_at, last_used) "
            "values (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                self.scope, gid, project, "token", label, None, json.dumps(clean),
                _hash(token), token[-4:], now, created_by, created_by_user, None, None,
            ),
        )
        self._changed()
        row = self.get(project, gid)
        assert row is not None
        return row, token

    def create_user_grant(
        self,
        project: str,
        user_id: str,
        nodes: list[str],
        *,
        name: str = "",
        created_by: str | None = None,
        created_by_user: str | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        """Grant a signed-in user permission to push to ``nodes`` in ``project``.

        If the user already has an active grant on this project, replaces its
        node list rather than creating a duplicate row.
        """
        now = time.time() if now is None else now
        clean = clean_nodes(nodes)
        label = " ".join((name or "").split())[:MAX_NAME]
        existing = self._q(
            f"select {COLS} from project_publishers "
            "where scope=? and project=? and kind='user' and user_id=? and revoked_at is null limit 1",
            (self.scope, project, user_id),
        )
        if existing:
            gid = existing[0]["id"]
            self._q(
                "update project_publishers set nodes=?, name=?, created_by=?, created_by_user=? "
                "where scope=? and project=? and id=?",
                (json.dumps(clean), label or existing[0]["name"], created_by, created_by_user, self.scope, project, gid),
            )
            self._changed()
            row = self.get(project, gid)
            assert row is not None
            return row
        gid = uuid.uuid4().hex[:12]
        self._q(
            "insert into project_publishers "
            "(scope, id, project, kind, name, user_id, nodes, token_hash, token_hint, "
            "created_at, created_by, created_by_user, revoked_at, last_used) "
            "values (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                self.scope, gid, project, "user", label, user_id, json.dumps(clean),
                None, None, now, created_by, created_by_user, None, None,
            ),
        )
        self._changed()
        row = self.get(project, gid)
        assert row is not None
        return row

    def get(self, project: str, grant_id: str) -> dict[str, Any] | None:
        rows = self._q(
            f"select {COLS} from project_publishers where scope=? and project=? and id=?",
            (self.scope, project, grant_id),
        )
        return _row_dict(rows[0]) if rows else None

    def list_for_project(self, project: str, *, include_revoked: bool = False) -> list[dict[str, Any]]:
        where = "scope=? and project=?"
        if not include_revoked:
            where += " and revoked_at is null"
        rows = self._q(
            f"select {COLS} from project_publishers where {where} order by created_at desc, id",
            (self.scope, project),
        )
        return [_row_dict(r) for r in rows]

    def update(
        self,
        project: str,
        grant_id: str,
        *,
        nodes: list[str] | None = None,
        name: str | None = None,
    ) -> dict[str, Any] | None:
        row = self.get(project, grant_id)
        if row is None or row.get("revoked_at") is not None:
            return None
        new_nodes = clean_nodes(nodes) if nodes is not None else row["nodes"]
        new_name = " ".join((name or "").split())[:MAX_NAME] if name is not None else row["name"]
        self._q(
            "update project_publishers set nodes=?, name=? where scope=? and project=? and id=? and revoked_at is null",
            (json.dumps(new_nodes), new_name, self.scope, project, grant_id),
        )
        self._changed()
        return self.get(project, grant_id)

    def revoke(self, project: str, grant_id: str, *, now: float | None = None) -> bool:
        row = self.get(project, grant_id)
        if row is None or row.get("revoked_at") is not None:
            return False
        when = time.time() if now is None else now
        self._q(
            "update project_publishers set revoked_at=? where scope=? and project=? and id=? and revoked_at is null",
            (when, self.scope, project, grant_id),
        )
        self._changed()
        return True

    def forget_project(self, project: str) -> None:
        self._q("delete from project_publishers where scope=? and project=?", (self.scope, project))
        self._changed()

    def by_token(self, token: str) -> PublisherGrant | None:
        """Resolve an active ``exp_...`` publisher token, updating ``last_used``."""
        if not looks_like_token(token):
            return None
        digest = _hash(token)
        now = time.time()
        with self._lock:
            ver = self._version
            hit = self._seen.get(digest)
            if hit is not None and now - hit[1] < SEEN_EVERY:
                return hit[0]
        rows = self._q(
            "select id, project, kind, name, user_id, nodes, revoked_at "
            "from project_publishers where scope=? and token_hash=? and kind='token' limit 1",
            (self.scope, digest),
        )
        grant: PublisherGrant | None = None
        if rows and rows[0].get("revoked_at") is None:
            r = rows[0]
            grant = PublisherGrant(
                id=r["id"],
                project=r["project"],
                kind="token",
                name=r["name"],
                user_id=None,
                nodes=tuple(json.loads(r["nodes"])),
            )
            self._q(
                "update project_publishers set last_used=? where scope=? and id=?",
                (now, self.scope, grant.id),
            )
        with self._lock:
            if self._version == ver:
                if len(self._seen) >= SEEN_MAX:
                    self._seen.clear()
                self._seen[digest] = (grant, now)
        return grant

    def user_allowed_nodes(self, project: str, user_id: str) -> set[str]:
        """Push nodes ``user_id`` is explicitly authorized to publish to in ``project``."""
        if not user_id:
            return set()
        rows = self._q(
            "select id, nodes from project_publishers "
            "where scope=? and project=? and kind='user' and user_id=? and revoked_at is null",
            (self.scope, project, user_id),
        )
        out: set[str] = set()
        for r in rows:
            out.update(json.loads(r["nodes"]))
        return out

    def touch_user_grant(self, project: str, user_id: str) -> None:
        if not user_id:
            return
        self._q(
            "update project_publishers set last_used=? "
            "where scope=? and project=? and kind='user' and user_id=? and revoked_at is null",
            (time.time(), self.scope, project, user_id),
        )

    def allowed_nodes(self, project: str, ident: Any) -> set[str]:
        """Set of push node names ``ident`` has explicit publisher grants for on ``project``."""
        if ident is None:
            return set()
        if getattr(ident, "method", None) == "publisher":
            pub = getattr(ident, "publisher", None) or {}
            if pub.get("project") == project:
                return set(pub.get("nodes") or ())
            return set()
        uid = getattr(ident, "uid", None)
        if uid:
            return self.user_allowed_nodes(project, uid)
        return set()
