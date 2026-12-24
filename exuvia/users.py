"""People who have signed in, whichever way they signed in.

A *user* is a person as exuvia knows them: a stable id, the name and email
their latest sign-in gave, a role (``admin`` or ``member``) and whether they
are disabled. An *identity* is one way of signing in: a method (``headers``
or ``oidc``) and the subject that method names them by (the user header's
value; an OIDC provider's ``iss`` and ``sub``). Every identity belongs to one
user, so a new sign-in method adds identities to the people already here and
their history stays theirs.

Anyone the sign-in method lets in is recorded on their first request (no
approval step). A new header identity joins the user that already has its
email, since the proxy vouches for it; otherwise it starts a new user. A new
OIDC identity never joins by email: it joins a user only through a *link* an
admin made beforehand (a claim and the value it must have, such as
``windows_username=jdoe``), which its first sign-in consumes, and otherwise
starts a new user. So two users can share an email. ``EXUVIA_ADMINS``
(user names or emails, comma-separated) are admins
whenever they sign in, and the API can neither demote nor disable them, so a
hub can't lock out its last admin. Admins can make others admins and disable
or re-enable anyone else; a disabled user is turned away even when the
sign-in proxy lets them through.

A user can also hold *agent tokens*: personal bearer tokens for MCP clients
and scripts that can't pass through the sign-in proxy. A request with one is
signed in as its user (method ``token``), so a disabled user's tokens stop
working with them. Only a hash of each token is kept; the token itself is
shown once, when it is created.

Users belong to the server, not to a project: one table for a whole hub (in
``.exuvia/hub.db`` under the hub's directory, or the shared ``EXUVIA_DB``
under ``EXUVIA_DB_SCOPE``), the project's own database for ``exuvia serve``.
"""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

from .auth import Identity
from .db import Database, HubRecordStore, database_url, scope_prefix, shared_database

ROLES = ("admin", "member")
# How long a sign-in is answered from memory before the database is read
# (and last_seen written) again. Also how long another replica can take to
# notice that a user was disabled.
SEEN_EVERY = 60.0
# Agent tokens start with this, so a bearer token is looked up in the user
# list only when it can be one (the shared EXUVIA_API_TOKEN is anything else).
TOKEN_PREFIX = "exv_"
MAX_TOKEN_NAME = 80
MAX_LINK_VALUE = 256

TABLES = {
    "users": """create table if not exists users (
    scope text not null default '',
    id text not null,
    name text not null,          -- what their latest sign-in called them: user name, else email
    email text,                  -- lower case
    role text not null default 'member',
    disabled integer not null default 0,
    created_at double precision not null,
    last_seen double precision not null,
    primary key (scope, id)
)""",
    "user_identities": """create table if not exists user_identities (
    scope text not null default '',
    method text not null,        -- how they signed in: headers, ...
    subject text not null,       -- who that method says they are
    user_id text not null,
    email text,
    created_at double precision not null,
    last_seen double precision not null,
    primary key (scope, method, subject)
)""",
    "user_links": """create table if not exists user_links (
    scope text not null default '',
    claim text not null,         -- an OIDC claim: preferred_username, windows_username, ...
    value text not null,         -- the value it must have, lower case
    user_id text not null,       -- the user the first OIDC sign-in with it joins
    created_at double precision not null,
    created_by text,
    taken text,                  -- set by the sign-in that consumes it (then deleted)
    primary key (scope, claim, value)
)""",
    "user_tokens": """create table if not exists user_tokens (
    scope text not null default '',
    id text not null,
    user_id text not null,
    name text not null,          -- what it is for: "laptop", "Claude Code", ...
    hash text not null,          -- sha256 of the token; the token itself is never kept
    hint text not null,          -- its last 4 characters, to tell tokens apart
    created_at double precision not null,
    last_used double precision,
    primary key (scope, id)
)""",
}
INDEXES = (
    "create index if not exists users_email on users(scope, email)",
    "create index if not exists user_identities_user on user_identities(scope, user_id)",
    "create unique index if not exists user_tokens_hash on user_tokens(scope, hash)",
    "create index if not exists user_tokens_user on user_tokens(scope, user_id)",
    "create index if not exists user_links_user on user_links(scope, user_id)",
)
TOKEN_COLS = "id, name, hint, created_at, last_used"
USER_COLS = "id, name, email, role, disabled, created_at, last_seen"

def pinned_admins() -> set[str]:
    """``EXUVIA_ADMINS``, lower case (``*`` makes every signed-in user an admin)."""
    return {a.strip().lower() for a in os.environ.get("EXUVIA_ADMINS", "").split(",") if a.strip()}


def _is_pinned_admin(name: str, email: str | None) -> bool:
    admins = pinned_admins()
    return "*" in admins or name.lower() in admins or (email or "").lower() in admins


def _subject(ident: Identity) -> str:
    return ident.user or ident.email or ""


def _email(ident: Identity) -> str | None:
    return ident.email.lower() if ident.email else None


# A claim's name as a link names it (an OIDC claim name: letters, digits, _ . : -).
CLAIM = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")


class LinkConflict(Exception):
    """An OIDC sign-in that links of two different users match."""


class LinkTaken(ValueError):
    """A claim value already linked to another user."""


def oidc_subject(issuer: str, sub: str) -> str:
    """An OIDC identity's subject: the issuer, a space, the ``sub`` (an
    issuer is a URL, so it has no space in it)."""
    return f"{issuer} {sub}"


def _claim_value(value: Any) -> str | None:
    """A claim's value as links compare it: a string (or number) trimmed, lower case."""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    v = str(value).strip().lower()
    return v if v and len(v) <= MAX_LINK_VALUE else None


def check_link(claim: str, value: str) -> tuple[str, str]:
    """A link's claim and value as stored; ValueError when they can't be one."""
    claim = (claim or "").strip()
    if not CLAIM.match(claim):
        raise ValueError(f"{claim!r} is not a claim name (letters, digits, _ . : -)")
    v = (value or "").strip().lower()
    if not v or len(v) > MAX_LINK_VALUE or any(ord(c) < 32 or ord(c) == 127 for c in v):
        raise ValueError(f"the value of {claim} must be 1 to {MAX_LINK_VALUE} printable characters")
    return claim, v


@dataclass(frozen=True)
class User:
    id: str
    name: str
    email: str | None
    role: str
    disabled: bool
    created_at: float
    last_seen: float

    @property
    def pinned(self) -> bool:
        """Listed in EXUVIA_ADMINS (or EXUVIA_ADMINS=*): always an admin, never disabled."""
        return _is_pinned_admin(self.name, self.email)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "email": self.email, "role": self.role,
            "disabled": self.disabled, "pinned_admin": self.pinned,
            "created_at": self.created_at, "last_seen": self.last_seen,
        }


def _user(r: dict[str, Any]) -> User:
    return User(r["id"], r["name"], r["email"], r["role"], bool(r["disabled"]), r["created_at"], r["last_seen"])


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def looks_like_token(value: str) -> bool:
    """Whether a bearer value can be an agent token (and so is worth a lookup)."""
    return value.startswith(TOKEN_PREFIX) and 20 < len(value) <= 200


class UserStore(HubRecordStore):
    TABLES, INDEXES = TABLES, INDEXES
    ARCHIVE_WHAT = "user list"
    # An archive from before agent tokens or OIDC links: nobody has one.
    OPTIONAL = frozenset({"user_tokens", "user_links"})

    def __init__(self, db: Database, scope: str = "", owns_db: bool = False):
        super().__init__(db, scope, owns_db)
        self._lock = threading.Lock()
        self._seen: dict[tuple[str, str], tuple[User, float]] = {}
        # Agent tokens answered from memory: token hash -> (user, when read).
        self._tokens: dict[str, tuple[User, float]] = {}
        # Called whenever users change here (a role, disabled, an import), so
        # what else answers from memory (oidc.SessionStore) reads them again.
        self.on_change: list[Callable[[], None]] = []

    def _changed(self) -> None:
        with self._lock:
            self._seen.clear()
            self._tokens.clear()
        for fn in self.on_change:
            fn()

    def _replaced(self, data: dict[str, list[dict[str, Any]]]) -> int:
        """After a hub import: forget the users read before it. Returns how many users there are now."""
        self._changed()
        return len(data["users"])

    # -- signing in ----------------------------------------------------------
    def recent(self, ident: Identity, now: float | None = None) -> User | None:
        """The user this identity signed in as less than SEEN_EVERY ago, from
        memory (None: ask ``sign_in``)."""
        now = time.time() if now is None else now
        with self._lock:
            hit = self._seen.get((ident.method, _subject(ident)))
        if hit and now - hit[1] < SEEN_EVERY and hit[0].name == ident.id and hit[0].email == (_email(ident) or hit[0].email):
            return hit[0]
        return None

    def sign_in(self, ident: Identity, now: float | None = None) -> User:
        """The user behind this identity, recorded (or brought up to date)
        now: created on first sight, linked by email to a user who already
        has it, and an admin when EXUVIA_ADMINS names them."""
        now = time.time() if now is None else now
        cached = self.recent(ident, now)
        if cached is not None:
            return cached
        method, subject, email = ident.method, _subject(ident), _email(ident)
        pinned = _is_pinned_admin(ident.id, email)
        with self.db.transaction():
            uid = self._identity_owner(method, subject)
            if uid is None:
                found = (
                    self._q(
                        "select id from users where scope=? and email=? order by created_at, id limit 1",
                        (self.scope, email),
                    )
                    if email else []
                )
                uid = found[0]["id"] if found else uuid.uuid4().hex[:12]
                if not found:
                    self._q(
                        f"insert into users (scope, {USER_COLS}) values (?,?,?,?,?,?,?,?)",
                        (self.scope, uid, ident.id, email, "admin" if pinned else "member", 0, now, now),
                    )
                # Two replicas can meet the same new identity at once: the
                # first insert wins and the other one follows it.
                self._q(
                    "insert into user_identities (scope, method, subject, user_id, email, created_at, last_seen) "
                    "values (?,?,?,?,?,?,?) on conflict (scope, method, subject) do nothing",
                    (self.scope, method, subject, uid, email, now, now),
                )
                winner = self._identity_owner(method, subject)
                if winner != uid and not found:
                    self._q("delete from users where scope=? and id=?", (self.scope, uid))
                uid = winner or uid
            self._q(
                "update user_identities set email=coalesce(?, email), last_seen=? where scope=? and method=? and subject=?",
                (email, now, self.scope, method, subject),
            )
            self._q(
                "update users set name=?, email=coalesce(?, email), last_seen=?"
                + (", role='admin', disabled=0" if pinned else "")
                + " where scope=? and id=?",
                (ident.id, email, now, self.scope, uid),
            )
            rows = self._q(f"select {USER_COLS} from users where scope=? and id=?", (self.scope, uid))
        user = _user(rows[0])
        with self._lock:
            self._seen[(method, subject)] = (user, now)
        return user

    def _identity_owner(self, method: str, subject: str) -> str | None:
        rows = self._q(
            "select user_id from user_identities where scope=? and method=? and subject=?", (self.scope, method, subject)
        )
        if rows and self._q("select 1 from users where scope=? and id=?", (self.scope, rows[0]["user_id"])):
            return rows[0]["user_id"]
        if rows:  # its user is gone: start over
            self._q("delete from user_identities where scope=? and method=? and subject=?", (self.scope, method, subject))
        return None

    # -- OIDC ------------------------------------------------------------------
    def oidc_sign_in(
        self, issuer: str, sub: str, name: str, email: str | None, claims: Mapping[str, Any], now: float | None = None,
        admin: bool | None = None,
    ) -> User:
        """The user an OIDC sign-in is (oidc.py), recorded now. ``issuer`` and
        ``sub`` are the identity; ``name`` is the user name the username claim
        gave; ``email`` is a verified email or None (an unverified one is never
        passed here). An identity seen before is its user's. A new one joins
        the user an admin linked to one of its ``claims`` (consuming the link),
        or starts a new user: never one by email. ``admin``: the role the
        provider's groups give (None: the user keeps the one they have); an
        admin EXUVIA_ADMINS names stays one. LinkConflict: links of two
        different users match it."""
        now = time.time() if now is None else now
        subject = oidc_subject(issuer, sub)
        email = email.lower() if email else None
        pinned = _is_pinned_admin(name, email)
        with self.db.transaction():
            uid = self._identity_owner("oidc", subject)
            if uid is None:
                uid = self._take_link(claims, now)
                created = None
                if uid is None:
                    created = uuid.uuid4().hex[:12]
                    self._q(
                        f"insert into users (scope, {USER_COLS}) values (?,?,?,?,?,?,?,?)",
                        (self.scope, created, name, email, "admin" if pinned else "member", 0, now, now),
                    )
                    uid = created
                self._q(
                    "insert into user_identities (scope, method, subject, user_id, email, created_at, last_seen) "
                    "values (?,?,?,?,?,?,?) on conflict (scope, method, subject) do nothing",
                    (self.scope, "oidc", subject, uid, email, now, now),
                )
                winner = self._identity_owner("oidc", subject)
                if winner != uid and created is not None:  # another replica recorded it first
                    self._q("delete from users where scope=? and id=?", (self.scope, created))
                uid = winner or uid
            self._q(
                "update user_identities set email=coalesce(?, email), last_seen=? where scope=? and method=? and subject=?",
                (email, now, self.scope, "oidc", subject),
            )
            before = self._q("select role from users where scope=? and id=?", (self.scope, uid))[0]["role"]
            self._q(
                "update users set name=?, email=coalesce(?, email), last_seen=?"
                + (", role='admin', disabled=0" if pinned else "")
                + " where scope=? and id=?",
                (name, email, now, self.scope, uid),
            )
            if admin is not None and not pinned:
                self._q("update users set role=? where scope=? and id=?", ("admin" if admin else "member", self.scope, uid))
            rows = self._q(f"select {USER_COLS} from users where scope=? and id=?", (self.scope, uid))
        if rows[0]["role"] != before:
            self._changed()  # their other sessions and agent tokens get the new role at once
        return _user(rows[0])

    def _take_link(self, claims: Mapping[str, Any], now: float) -> str | None:
        """The user whose link one of these claims matches, the link consumed
        (inside sign-in's transaction). None: no link matches."""
        values = {c: _claim_value(v) for c, v in claims.items()}
        wanted = sorted({v for v in values.values() if v is not None})
        if not wanted:
            return None
        rows = self._q(
            f"select claim, value, user_id from user_links where scope=? and taken is null "
            f"and value in ({', '.join('?' * len(wanted))})",
            (self.scope, *wanted),
        )
        hits = [r for r in rows if values.get(r["claim"]) == r["value"] and self.get(r["user_id"]) is not None]
        owners = {r["user_id"] for r in hits}
        if len(owners) > 1:
            names = ", ".join(f"{r['claim']}={r['value']}" for r in hits)
            raise LinkConflict(f"links to more than one exuvia account match this sign-in ({names}): ask an admin to remove one")
        if not owners:
            return None
        # Each link once, even when two replicas meet it together: the claim that sticks wins.
        mark = uuid.uuid4().hex
        for r in hits:
            self._q(
                "update user_links set taken=? where scope=? and claim=? and value=? and taken is null",
                (mark, self.scope, r["claim"], r["value"]),
            )
        won = self._q("select user_id from user_links where scope=? and taken=?", (self.scope, mark))
        self._q("delete from user_links where scope=? and taken=?", (self.scope, mark))
        return won[0]["user_id"] if won else None

    def links(self, uid: str | None = None) -> list[dict[str, Any]]:
        """Links waiting for a first OIDC sign-in, oldest first (one user's, or everyone's)."""
        where, args = ("and user_id=? ", (uid,)) if uid else ("", ())
        return self._q(
            "select user_id, claim, value, created_at, created_by from user_links where scope=? and taken is null "
            f"{where}order by created_at, claim, value",
            (self.scope, *args),
        )

    def add_link(self, uid: str, claim: str, value: str, by: str | None = None, now: float | None = None) -> dict[str, Any]:
        """Link a user to the OIDC claim value their first OIDC sign-in will
        have. KeyError: no such user; ValueError: a bad claim or value, or
        that value already linked to someone else (LinkTaken)."""
        now = time.time() if now is None else now
        claim, value = check_link(claim, value)
        if self.get(uid) is None:
            raise KeyError(uid)
        with self.db.transaction():
            rows = self._q(
                "select user_id from user_links where scope=? and claim=? and value=?", (self.scope, claim, value)
            )
            if rows and rows[0]["user_id"] != uid:
                raise LinkTaken(f"{claim}={value} is already linked to another user ({rows[0]['user_id']})")
            if not rows:
                self._q(
                    "insert into user_links (scope, claim, value, user_id, created_at, created_by, taken) "
                    "values (?,?,?,?,?,?,null)",
                    (self.scope, claim, value, uid, now, by),
                )
        return {"user_id": uid, "claim": claim, "value": value}

    def remove_link(self, uid: str, claim: str, value: str) -> bool:
        """Remove one of a user's links; False when they have no such link."""
        value = (value or "").strip().lower()
        with self.db.transaction():
            found = self._q(
                "select 1 from user_links where scope=? and user_id=? and claim=? and value=?",
                (self.scope, uid, claim, value),
            )
            if found:
                self._q(
                    "delete from user_links where scope=? and user_id=? and claim=? and value=?",
                    (self.scope, uid, claim, value),
                )
        return bool(found)

    def identities(self, uid: str) -> list[dict[str, Any]]:
        """How a user has signed in: method and subject, oldest first."""
        return self._q(
            "select method, subject, created_at, last_seen from user_identities where scope=? and user_id=? "
            "order by created_at, method, subject",
            (self.scope, uid),
        )

    # -- administration --------------------------------------------------------
    def get(self, uid: str) -> User | None:
        rows = self._q(f"select {USER_COLS} from users where scope=? and id=?", (self.scope, uid))
        return _user(rows[0]) if rows else None

    def by_email(self, email: str) -> User | None:
        """The user with this email. Should two share it (an OIDC sign-in
        that nobody linked to the header user who had it), an enabled one
        before a disabled one, then the one seen most recently."""
        rows = self._q(
            f"select {USER_COLS} from users where scope=? and email=? order by disabled, last_seen desc, created_at, id limit 1",
            (self.scope, email.strip().lower()),
        )
        return _user(rows[0]) if rows else None

    def search(self, q: str = "", limit: int = 20) -> list[dict[str, Any]]:
        """Enabled users whose name or email contains ``q`` (any case), for
        picking someone to share a project with: id, name and email only."""
        needle = q.strip().lower()
        out = []
        for r in self._q(f"select {USER_COLS} from users where scope=? and disabled=0 order by name, id", (self.scope,)):
            if needle and needle not in r["name"].lower() and needle not in (r["email"] or ""):
                continue
            out.append({"id": r["id"], "name": r["name"], "email": r["email"]})
            if len(out) >= limit:
                break
        return out

    def list(self) -> list[dict[str, Any]]:
        """Every user, most recently seen first, with the identities they
        signed in with."""
        users = [_user(r) for r in self._q(f"select {USER_COLS} from users where scope=? order by last_seen desc, id", (self.scope,))]
        links: dict[str, list[dict[str, Any]]] = {}
        for r in self.links():
            links.setdefault(r.pop("user_id"), []).append(r)
        idents: dict[str, list[dict[str, Any]]] = {}
        for r in self._q(
            "select user_id, method, subject, email, created_at, last_seen from user_identities where scope=? "
            "order by created_at",
            (self.scope,),
        ):
            idents.setdefault(r.pop("user_id"), []).append(r)
        return [{**u.as_dict(), "identities": idents.get(u.id, []), "links": links.get(u.id, [])} for u in users]

    def update(self, uid: str, *, role: str | None = None, disabled: bool | None = None) -> User:
        """Change a user's role or disable / re-enable them. KeyError: no such
        user; ValueError: not allowed (an unknown role, or demoting or
        disabling someone EXUVIA_ADMINS names)."""
        user = self.get(uid)
        if user is None:
            raise KeyError(uid)
        if role is not None and role not in ROLES:
            raise ValueError(f"role must be one of {', '.join(ROLES)}")
        if user.pinned and (role == "member" or disabled):
            raise ValueError(f"{user.name} is listed in EXUVIA_ADMINS: always an admin, and cannot be disabled")
        sets, args = [], []
        if role is not None:
            sets.append("role=?")
            args.append(role)
        if disabled is not None:
            sets.append("disabled=?")
            args.append(1 if disabled else 0)
        if sets:
            self._q(f"update users set {', '.join(sets)} where scope=? and id=?", (*args, self.scope, uid))
            self._changed()  # the next request reads the change
        return self.get(uid)  # type: ignore[return-value]

    # -- agent tokens ------------------------------------------------------------
    def create_token(self, uid: str, name: str = "", now: float | None = None) -> tuple[dict[str, Any], str]:
        """A new agent token for this user: its row, and the token itself,
        which is not kept and so can't be shown again. KeyError: no such user."""
        now = time.time() if now is None else now
        if self.get(uid) is None:
            raise KeyError(uid)
        name = " ".join(name.split())[:MAX_TOKEN_NAME] or "agent"
        token = TOKEN_PREFIX + secrets.token_urlsafe(32)
        tid = uuid.uuid4().hex[:12]
        self._q(
            "insert into user_tokens (scope, id, user_id, name, hash, hint, created_at, last_used) "
            "values (?,?,?,?,?,?,?,?)",
            (self.scope, tid, uid, name, _hash(token), token[-4:], now, None),
        )
        return {"id": tid, "name": name, "hint": token[-4:], "created_at": now, "last_used": None}, token

    def tokens(self, uid: str) -> list[dict[str, Any]]:
        """This user's agent tokens, newest first (never the tokens themselves)."""
        return self._q(
            f"select {TOKEN_COLS} from user_tokens where scope=? and user_id=? order by created_at desc, id",
            (self.scope, uid),
        )

    def revoke_token(self, uid: str, tid: str) -> bool:
        """Delete one of this user's tokens; False when they have no such token."""
        with self.db.transaction():
            found = self._q("select 1 from user_tokens where scope=? and user_id=? and id=?", (self.scope, uid, tid))
            if found:
                self._q("delete from user_tokens where scope=? and user_id=? and id=?", (self.scope, uid, tid))
        with self._lock:
            self._tokens.clear()  # this replica turns it away at once; others within SEEN_EVERY
        return bool(found)

    def by_token(self, token: str, now: float | None = None) -> User | None:
        """The user an agent token belongs to (None: no such token). Answered
        from memory for SEEN_EVERY, like a sign-in, and ``last_used`` is
        written at most that often."""
        if not looks_like_token(token):
            return None
        now = time.time() if now is None else now
        h = _hash(token)
        with self._lock:
            hit = self._tokens.get(h)
        if hit and now - hit[1] < SEEN_EVERY:
            return hit[0]
        rows = self._q(
            "select t.id as token_id, " + ", ".join(f"u.{c}" for c in USER_COLS.split(", ")) +
            " from user_tokens t join users u on u.scope=t.scope and u.id=t.user_id where t.scope=? and t.hash=?",
            (self.scope, h),
        )
        if not rows:
            return None
        self._q("update user_tokens set last_used=? where scope=? and id=?", (now, self.scope, rows[0]["token_id"]))
        user = _user(rows[0])
        with self._lock:
            self._tokens[h] = (user, now)
        return user


# Create the user list's tables once per database (HubRecordStore.prepare).
_prepare = UserStore.prepare


def open_users(local: Path | Database) -> UserStore:
    """The user list: in the shared ``EXUVIA_DB`` when one is set, else in
    ``local`` (a SQLite file for a hub, the project's database for serve)."""
    url = database_url()
    if url:
        return UserStore(shared_database(url), scope=scope_prefix())
    if isinstance(local, Path):
        from .db import SQLiteDatabase

        local.parent.mkdir(parents=True, exist_ok=True)
        return UserStore(SQLiteDatabase(local), owns_db=True)
    return UserStore(local)


def _strip_domain(value: str) -> str:
    """``CORP\\jdoe`` and ``jdoe@CORP.EXAMPLE`` as ``jdoe``."""
    return value.rsplit("\\", 1)[-1].split("@", 1)[0]


def propose_links(store: UserStore, claim: str, source: str = "subject", strip_domain: bool = False) -> dict[str, Any]:
    """OIDC links for the users who have never signed in with OIDC
    (``exuvia users link-oidc``): each to ``claim`` with the value their
    header sign-in gave (``source``: ``subject``, the user header's value;
    ``name``; or ``email``). ``links``: what would be made; ``skipped``:
    who is left out, and why. Nothing is written."""
    claim, _ = check_link(claim, "x")
    pending = {(r["claim"], r["value"]): r["user_id"] for r in store.links()}
    links: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for u in store.list():
        who = {"user_id": u["id"], "name": u["name"]}
        idents = u["identities"]
        if any(i["method"] == "oidc" for i in idents):
            skipped.append({**who, "why": "already signs in with OIDC"})
            continue
        if u["links"]:
            have = ", ".join(f"{r['claim']}={r['value']}" for r in u["links"])
            skipped.append({**who, "why": f"already has a link ({have})"})
            continue
        if source == "subject":
            header = sorted((i for i in idents if i["method"] == "headers"), key=lambda i: i["last_seen"])
            raw = header[-1]["subject"] if header else None
        else:
            raw = u["name"] if source == "name" else u["email"]
        if not raw:
            skipped.append({**who, "why": "never signed in through the proxy" if source == "subject" else f"no {source}"})
            continue
        try:
            _, value = check_link(claim, _strip_domain(raw) if strip_domain else raw)
        except ValueError as e:
            skipped.append({**who, "why": str(e)})
            continue
        owner = pending.get((claim, value))
        if owner is not None and owner != u["id"]:
            skipped.append({**who, "why": f"{claim}={value} is already linked to another user ({owner})"})
            continue
        links.append({**who, "from": raw, "claim": claim, "value": value})
    shared = {v for v in (r["value"] for r in links) if sum(r["value"] == v for r in links) > 1}
    for r in [r for r in links if r["value"] in shared]:
        links.remove(r)
        skipped.append({"user_id": r["user_id"], "name": r["name"],
                        "why": f"more than one user would get {claim}={r['value']}: link the right one by hand"})
    return {"claim": claim, "links": links, "skipped": skipped}
