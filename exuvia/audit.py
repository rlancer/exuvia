"""The hub's audit log: who changed who can get in, what they can reach and
which secrets they use.

* **What is recorded** is the table below (``RULES``): sign-ins, users and
  roles, sharing, groups, app-only readers, credentials people make, secrets
  and database grants, isolation, integrations, projects made, exported and
  deleted, and an admin opening a project with their admin access. A test
  (test_audit.py) goes through every route that changes something, so a new
  one is either in the table or listed there with the reason it isn't.
* **What is not**: code saves and runs, which keep a history of their own
  that names who did them (revisions and runs), and reads of data.
* **How**: ``AuditMiddleware`` sits inside the sign-in, so it sees who each
  request is from, whichever way it came (the UI, a script's token, the hub's
  MCP calling its own API in process). It writes the entry before the answer
  leaves. A change that went through is ``ok``, one that was refused for want
  of access (403) is ``denied``; anything else changed nothing and is not
  kept.
* **Never a secret.** Only the fields a rule names are read from a request,
  and none of them holds a value, a password, a token or a link.

The entries live beside the groups (the hub's ``.exuvia/hub.db``, or the
shared ``EXUVIA_DB``). No route changes or deletes one; those older than
``EXUVIA_AUDIT_DAYS`` go by themselves. A hub export leaves the log out and an
import leaves this hub's alone. ``EXUVIA_AUDIT_STDOUT=on`` also prints each
entry as a line of JSON, for a log collector to keep out of the hub's reach.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import os
import re
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Iterator, Mapping
from urllib.parse import parse_qs

from . import auth
from .db import Database, HubRecordStore

DEFAULT_DAYS = 365.0
# Old entries are looked for at most this often (seconds).
PRUNE_EVERY = 3600.0
# The largest request body a rule's fields are read from.
MAX_BODY = 1 << 18
MAX_TEXT = 300
MAX_ITEMS = 50
MAX_PAGE = 500

COLS = "id, at, actor_id, actor, via, admin, action, project, target, target_name, outcome, detail"
TABLES = {
    "audit_log": """create table if not exists audit_log (
    scope text not null default '',
    id text not null,
    at double precision not null,
    actor_id text,               -- users.py id; null for the operator and for a sign-in that was refused
    actor text not null,         -- their name then
    via text not null,           -- how the request was signed in: oidc, headers, token (an agent's), operator, ...
    admin integer not null default 0,  -- made on a project with an admin's access (auth.Identity.acting)
    action text not null,        -- RULES: share.add, user.update, ...
    project text,
    target text,                 -- what was changed: an id or a name
    target_name text,            -- what the id was called then
    outcome text not null,       -- ok | denied
    detail text not null default '{}',  -- the rule's fields, as JSON
    primary key (scope, id)
)""",
}
INDEXES = ("create index if not exists audit_log_at on audit_log(scope, at)",)


@dataclass(frozen=True)
class Rule:
    method: str
    path: str  # {project} is the project; any other name is the target, {_} neither
    action: str
    fields: tuple[str, ...] = ()  # read from the request's JSON body or its query
    made: tuple[str, ...] = ()  # the target, for what the request makes: the first of these in the answer
    kind: str | None = None  # what the target is, to give its name (AuditMiddleware's ``names``)


_P = "/api/projects/{project}"  # the hub's routes about a project
_W = "/p/{project}/api"  # the project's own routes
_PERSON = ("user", "email", "role")
RULES: tuple[Rule, ...] = (
    # People and what they sign in with
    Rule("PATCH", "/api/users/{uid}", "user.update", ("role", "disabled"), kind="user"),
    Rule("POST", "/api/users/{uid}/links", "user.link", ("claim",), kind="user"),
    Rule("DELETE", "/api/users/{uid}/links", "user.unlink", ("claim",), kind="user"),
    Rule("POST", "/api/me/tokens", "agent_token.create", ("name",), ("id",)),
    Rule("DELETE", "/api/me/tokens/{id}", "agent_token.revoke"),
    Rule("POST", "/api/data-keys", "data_key.create", ("name", "projects"), ("id",)),
    Rule("PATCH", "/api/data-keys/{id}", "data_key.update", ("name", "projects")),
    Rule("DELETE", "/api/data-keys/{id}", "data_key.revoke"),
    # Who can open a project
    Rule("PATCH", _P + "/sharing", "share.update", ("general", "owner", "viewers")),
    Rule("PUT", _P + "/sharing/people", "share.add", _PERSON),
    Rule("DELETE", _P + "/sharing/people/{principal}", "share.remove", kind="principal"),
    Rule("POST", _P + "/sharing/links", "share_link.create", ("name", "expires_in_days"), ("id",)),
    Rule("DELETE", _P + "/sharing/links/{id}", "share_link.revoke"),
    Rule("POST", _P + "/sharing/requests", "access.request", ("role", "option")),
    Rule("POST", _P + "/sharing/requests/{uid}/approve", "access.approve", ("role",), kind="user"),
    Rule("DELETE", _P + "/sharing/requests/{uid}", "access.dismiss", ("option",), kind="user"),
    Rule("PUT", _P + "/apps/{view}/access/outputs", "app_access.outputs", ("reads", "docs")),
    Rule("PUT", _P + "/apps/{view}/access/policy", "app_access.set_policy"),
    Rule("DELETE", _P + "/apps/{view}/access/policy", "app_access.remove_policy"),
    Rule("POST", _P + "/apps/{view}/access/grants", "app_access.grant", ("kind", "group", *_PERSON)),
    Rule("PATCH", _P + "/apps/{view}/access/grants/{_}", "app_access.update", ("role",)),
    Rule("DELETE", _P + "/apps/{view}/access/grants/{_}", "app_access.revoke"),
    Rule("PUT", _P + "/apps/{name}", "app_address.set", ("view",)),
    Rule("DELETE", _P + "/apps/{name}", "app_address.remove"),
    Rule("POST", _P + "/publishers", "publisher.create", ("kind", "name", "user", "email", "nodes"), ("id",)),
    Rule("PATCH", _P + "/publishers/{id}", "publisher.update", ("name", "nodes")),
    Rule("DELETE", _P + "/publishers/{id}", "publisher.revoke"),
    Rule("POST", _P + "/table-editors", "table_editor.add", ("user", "email", "tables"), ("id",)),
    Rule("PATCH", _P + "/table-editors/{id}", "table_editor.update", ("tables",)),
    Rule("DELETE", _P + "/table-editors/{id}", "table_editor.remove"),
    Rule("GET", "/p/{project}/", "admin_access.open"),  # ?admin=1 only: AuditMiddleware
    # Groups
    Rule("POST", "/api/groups", "group.create", ("name",), ("id",)),
    Rule("PATCH", "/api/groups/{gid}", "group.update", ("name", "owner"), kind="group"),
    Rule("DELETE", "/api/groups/{gid}", "group.delete", kind="group"),
    Rule("PUT", "/api/groups/{gid}/people", "group.add", _PERSON, kind="group"),
    Rule("DELETE", "/api/groups/{gid}/people/{principal}", "group.remove", kind="group"),
    Rule("PUT", _P + "/group", "project.group", ("group",)),
    # Secrets, databases and integrations
    Rule("PUT", "/api/hub/env/{name}", "hub_variable.set", ("secret",)),
    Rule("DELETE", "/api/hub/env/{name}", "hub_variable.remove"),
    Rule("PUT", "/api/groups/{gid}/env/{variable}", "group_variable.set", ("secret",), kind="group"),
    Rule("DELETE", "/api/groups/{gid}/env/{variable}", "group_variable.remove", kind="group"),
    Rule("PUT", _W + "/env/{name}", "variable.set", ("secret",)),
    Rule("DELETE", _W + "/env/{name}", "variable.remove"),
    Rule("POST", _W + "/env/changes/{name}", "variable.approve"),
    Rule("POST", "/api/admin/resources", "resource.create", ("name", "kind", "file", "max_queries")),
    Rule("PUT", "/api/admin/resources/{rid}", "resource.replace", ("kind", "file"), kind="resource"),
    Rule("PUT", "/api/admin/resources/{rid}/limit", "resource.limit", ("max_queries",), kind="resource"),
    Rule("DELETE", "/api/admin/resources/{rid}", "resource.delete", kind="resource"),
    Rule("PUT", "/api/admin/resources/{rid}/grants/{project}", "resource.grant", kind="resource"),
    Rule("DELETE", "/api/admin/resources/{rid}/grants/{project}", "resource.revoke", kind="resource"),
    Rule("DELETE", "/api/admin/resources/{rid}/requests/{project}", "resource.dismiss", kind="resource"),
    Rule("PUT", _P + "/resources/{rid}/request", "resource.request", kind="resource"),
    Rule("DELETE", _P + "/resources/{rid}/request", "resource.withdraw", kind="resource"),
    Rule("POST", "/api/admin/integrations", "integration.create", ("name", "env_var"), ("id",)),
    Rule("POST", "/api/admin/integrations/install", "integration.install", ("plugin", "name", "env_var"), ("id",)),
    Rule("PUT", "/api/admin/integrations/{id}", "integration.update", ("name", "env_var")),
    Rule("DELETE", "/api/admin/integrations/{id}", "integration.delete"),
    Rule("POST", _P + "/integrations/{id}/start", "integration.connect"),
    Rule("DELETE", _P + "/integrations/{id}", "integration.disconnect"),
    Rule("PUT", "/api/mcp/presets/{name}", "mcp_server.offer"),
    Rule("DELETE", "/api/mcp/presets/{name}", "mcp_server.remove"),
    # Projects, and what leaves the hub
    Rule("POST", "/api/projects", "project.create", ("id", "name", "template", "access", "owner", "group"), ("id",)),
    Rule("POST", "/api/projects/import", "project.import", ("id", "name", "access", "group"), ("id",)),
    Rule("POST", _P + "/fork", "project.copy", ("name", "access", "group"), ("id",)),
    Rule("PUT", _P + "/template", "project.template", ("template",)),
    Rule("PATCH", _P, "project.rename", ("name",)),
    Rule("DELETE", _P, "project.delete"),
    Rule("POST", _P + "/export", "project.export", ("tier",)),
    Rule("POST", _P + "/actions/handoff", "project.handoff", ("label",)),
    Rule("POST", _W + "/actions/{name}", "project.action"),
    Rule("GET", "/api/hub/export", "hub.export"),
    Rule("POST", "/api/hub/import", "hub.import"),
    Rule("PUT", "/api/admin/backup", "backup.update", ("branch", "enabled")),
    Rule("DELETE", "/api/admin/backup", "backup.remove"),
    Rule("PATCH", "/api/admin/backup/projects/{project}", "backup.project", ("included", "folder")),
    Rule("GET", "/api/admin/backup/bundle", "backup.download"),
    Rule("GET", "/api/admin/s3-backup/{target}", "s3_backup.download"),
    Rule("PUT", "/api/mirror", "mirror.update", ("branch", "enabled")),
    Rule("DELETE", "/api/mirror", "mirror.remove"),
    Rule("PATCH", "/api/mirror/projects/{project}", "mirror.project", ("included", "folder")),
    Rule("GET", "/api/mirror/bundle", "mirror.download"),
    Rule("GET", "/api/admin/audit/export", "audit.export", ("format",)),
    # Rules a project runs under
    Rule("PUT", "/api/admin/isolation/{project}", "isolation.require", ("pool",)),
    Rule("DELETE", "/api/admin/isolation/{project}", "isolation.lift"),
    Rule("POST", _W + "/nodes/{node}/schedule/authorization", "delegation.authorize"),
    Rule("DELETE", _W + "/nodes/{node}/schedule/authorization", "delegation.revoke"),
    Rule("POST", _W + "/delegation/clear-outputs", "delegation.clear_outputs"),
    Rule("POST", _W + "/packages/requests/{id}/approve", "packages.approve"),
    Rule("PUT", _W + "/project/external-links", "external_links.update", ("domains", "allow_direct_urls")),
    Rule("PUT", _W + "/storage/retention", "retention.update"),
    Rule("POST", _W + "/storage/retention/apply", "retention.apply"),
    Rule("POST", _W + "/folders/{folder}/erase", "file.erase", ("name",)),
)


def _compiled(rule: Rule) -> re.Pattern[str]:
    parts = re.split(r"\{(\w+)\}", rule.path)
    out = ""
    for i, part in enumerate(parts):
        if i % 2 == 0:
            out += re.escape(part)
        else:
            out += "[^/]+" if part == "_" else f"(?P<{part}>[^/]+)"
    return re.compile(out)


_BY_METHOD: dict[str, list[tuple[re.Pattern[str], Rule]]] = {}
for _rule in RULES:
    _BY_METHOD.setdefault(_rule.method, []).append((_compiled(_rule), _rule))


def rule_for(method: str, path: str) -> tuple[Rule, dict[str, str]] | None:
    """The rule a request falls under, and what its path names."""
    for pattern, rule in _BY_METHOD.get(method, ()):
        m = pattern.fullmatch(path)
        if m:
            return rule, m.groupdict()
    return None


def audit_days() -> float:
    """``EXUVIA_AUDIT_DAYS``: how long entries are kept (0: for good)."""
    raw = os.environ.get("EXUVIA_AUDIT_DAYS", "").strip()
    try:
        days = float(raw) if raw else DEFAULT_DAYS
    except ValueError:
        days = -1.0
    if not 0 <= days <= 36_500:
        raise SystemExit(f"EXUVIA_AUDIT_DAYS must be a number of days, or 0 to keep the audit log for good, not {raw!r}")
    return days


def audit_stdout() -> bool:
    """``EXUVIA_AUDIT_STDOUT``: whether each entry is printed too."""
    raw = os.environ.get("EXUVIA_AUDIT_STDOUT", "").strip().lower() or "off"
    if raw not in ("on", "off", "true", "false", "1", "0", "yes", "no"):
        raise SystemExit(f"EXUVIA_AUDIT_STDOUT must be on or off, not {raw!r}")
    return raw in ("on", "true", "1", "yes")


def _clean(value: Any) -> Any:
    """A request's field as kept: a short string, a number, a boolean, a list of short strings, or the yes-or-no's of an object."""
    if isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value[:MAX_TEXT]
    if isinstance(value, list):
        return [str(v)[:MAX_TEXT] for v in value[:MAX_ITEMS]]
    if isinstance(value, dict):
        return {str(k)[:MAX_TEXT]: v for k, v in list(value.items())[:MAX_ITEMS] if isinstance(v, bool)}
    return None


class AuditStore(HubRecordStore):
    TABLES, INDEXES = TABLES, INDEXES
    ARCHIVE_WHAT = "audit log"

    def __init__(self, db: Database, scope: str = "", owns_db: bool = False):
        super().__init__(db, scope, owns_db)
        self.days = audit_days()
        self.stdout = audit_stdout()
        self._lock = threading.Lock()
        self._pruned = 0.0

    def add(
        self, action: str, *, actor: str, actor_id: str | None = None, via: str, admin: bool = False,
        project: str | None = None, target: str | None = None, target_name: str | None = None, outcome: str = "ok",
        detail: Mapping[str, Any] | None = None, now: float | None = None,
    ) -> None:
        """Record one entry. The change it is about has been made by now, so
        a write that fails is reported on stderr and does not fail the request."""
        now = time.time() if now is None else now
        entry = {
            "id": uuid.uuid4().hex, "at": now, "actor_id": actor_id, "actor": actor[:MAX_TEXT], "via": via, "admin": admin,
            "action": action, "project": project, "target": target and target[:MAX_TEXT],
            "target_name": target_name and target_name[:MAX_TEXT], "outcome": outcome,
            "detail": {k: v for k, raw in (detail or {}).items() if (v := _clean(raw)) is not None},
        }
        if self.stdout:
            print(json.dumps({"exuvia": "audit", **entry}, ensure_ascii=False), flush=True)
        try:
            self._q(
                f"insert into audit_log (scope, {COLS}) values (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (self.scope, entry["id"], now, actor_id, entry["actor"], via, int(admin), action, project,
                 entry["target"], entry["target_name"], outcome, json.dumps(entry["detail"], ensure_ascii=False)),
            )
            self._prune(now)
        except Exception as e:  # noqa: BLE001 - see the docstring
            print(f"exuvia: could not write the audit log ({action}): {e}", file=sys.stderr, flush=True)

    def _prune(self, now: float) -> None:
        if not self.days:
            return
        with self._lock:
            if now - self._pruned < PRUNE_EVERY:
                return
            self._pruned = now
        self._q("delete from audit_log where scope=? and at<?", (self.scope, now - self.days * 86_400))

    def signed_in(self, name: str, uid: str | None, outcome: str, detail: Mapping[str, Any]) -> None:
        """An OIDC sign-in, let in or not (routes_auth.py)."""
        self.add("sign_in", actor=name, actor_id=uid, via="oidc", outcome=outcome, detail=detail)

    def page(
        self, *, q: str = "", outcome: str | None = None, since: float | None = None, until: float | None = None,
        before: str | None = None, limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Entries, newest first. ``q``: every word of it in the entry, any
        case. ``before``: the id of the entry to go on from."""
        where, args = ["scope=?"], [self.scope]  # type: list[str], list[Any]
        for word in q.lower().split()[:10]:
            needle = "%" + re.sub(r"([\\%_])", r"\\\1", word) + "%"
            cols = ("actor", "action", "project", "target", "target_name", "detail")
            where.append("(" + " or ".join(f"lower(coalesce({c}, '')) like ? escape '\\'" for c in cols) + ")")
            args += [needle] * len(cols)
        if outcome:
            where.append("outcome=?")
            args.append(outcome)
        if since is not None:
            where.append("at>=?")
            args.append(since)
        if until is not None:
            where.append("at<?")
            args.append(until)
        if before:
            last = self._q("select at, id from audit_log where scope=? and id=?", (self.scope, before))
            if not last:
                return []
            where.append("(at<? or (at=? and id<?))")
            args += [last[0]["at"], last[0]["at"], last[0]["id"]]
        rows = self._q(
            f"select {COLS} from audit_log where {' and '.join(where)} order by at desc, id desc limit ?",
            (*args, max(1, min(limit, MAX_PAGE))),
        )
        return [{**r, "admin": bool(r["admin"]), "detail": json.loads(r["detail"] or "{}")} for r in rows]

    def each(self, **filters: Any) -> Iterator[dict[str, Any]]:
        """Every entry that matches, a page at a time."""
        before = None
        while rows := self.page(**filters, before=before, limit=MAX_PAGE):
            yield from rows
            before = rows[-1]["id"]


def _iso(at: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(at)) + f".{int(at * 1000) % 1000:03d}Z"


def _cell(value: Any) -> Any:
    """A CSV cell no spreadsheet runs as a formula: people pick names, and ``=...`` is one."""
    return "'" + value if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


CSV_COLS = ("time", "actor", "actor_id", "via", "admin", "action", "project", "target", "target_name", "outcome", "detail")


def as_csv(entries: Iterator[dict[str, Any]]) -> Iterator[str]:
    buf = io.StringIO()
    out = csv.writer(buf)

    def line(cells: Any) -> str:
        buf.seek(0)
        buf.truncate()
        out.writerow(cells)
        return buf.getvalue()

    yield line(CSV_COLS)
    for e in entries:
        row = {**e, "time": _iso(e["at"]), "admin": "yes" if e["admin"] else "",
               "detail": json.dumps(e["detail"], ensure_ascii=False) if e["detail"] else ""}
        yield line([_cell(row[c] if row[c] is not None else "") for c in CSV_COLS])


def as_jsonl(entries: Iterator[dict[str, Any]]) -> Iterator[str]:
    for e in entries:
        yield json.dumps({"time": _iso(e["at"]), **e}, ensure_ascii=False) + "\n"


class AuditMiddleware:
    """ASGI middleware, inside the sign-in: records what RULES name.
    ``names`` gives what an id was called, by a rule's ``kind``."""

    def __init__(self, app: Any, store: AuditStore, names: Mapping[str, Callable[[str], str | None]]):
        self.app, self.store, self.names = app, store, names

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        found = rule_for(scope["method"], scope["path"]) if scope["type"] == "http" else None
        if found is None:
            return await self.app(scope, receive, send)
        rule, named = found
        query = {k: v[0] for k, v in parse_qs(scope.get("query_string", b"").decode("latin-1")).items()}
        ident = auth.current()
        if rule.action == "admin_access.open" and (
            query.get("admin") != "1" or ident is None or ident.role != "admin"
        ):
            return await self.app(scope, receive, send)
        project = named.pop("project", None)
        # The target is the path's first other name; one more (the person taken
        # out of a group, a group's variable) goes with the detail.
        extra = dict(named)
        target = extra.pop(next(iter(extra))) if extra else None
        # Asked before the change: a deleted group has no name after it.
        label = await asyncio.to_thread(self._name, rule.kind, target) if target else None
        if "principal" in extra and (name := await asyncio.to_thread(self._name, "principal", extra["principal"])):
            extra["principal_name"] = name

        body = bytearray()
        wants_body = bool(rule.fields) and scope["method"] != "GET" and b"json" in dict(scope["headers"]).get(b"content-type", b"")

        async def reading() -> Any:
            message = await receive()
            if wants_body and message["type"] == "http.request" and len(body) <= MAX_BODY:
                body.extend(message.get("body", b""))
            return message

        status, start = 0, None
        answer = bytearray()

        async def sending(message: Any) -> None:
            nonlocal status, start
            if message["type"] == "http.response.start":
                status = message["status"]
                if rule.made and 200 <= status < 300:
                    start = message  # held until its body says what was made
                    return
                await self._record(rule, status, ident, project, target, label, {**extra, **self._fields(rule, body, query)})
            elif start is not None:
                if len(answer) <= MAX_BODY:
                    answer.extend(message.get("body", b""))
                first, start = start, None
                made = _object(answer)
                named_by = next((str(made[k]) for k in rule.made if made.get(k)), None)
                detail = {**extra, **self._fields(rule, body, query)}
                detail.pop("id", None)
                # What a project's fork made is the target; the project is the original.
                if rule.action in ("project.create", "project.import"):
                    await self._record(rule, status, ident, named_by, None, None, detail)
                else:
                    await self._record(rule, status, ident, project, named_by, None, detail)
                await send(first)
            await send(message)

        await self.app(scope, reading, sending)

    def _name(self, kind: str | None, target: str) -> str | None:
        if kind == "principal":
            kind, _, target = target.partition(":")
        find = self.names.get(kind or "")
        try:
            return find(target) if find else None
        except Exception as e:  # noqa: BLE001 - a name is a nicety
            print(f"exuvia: audit log: no name for {kind}: {e}", file=sys.stderr, flush=True)
            return None

    def _fields(self, rule: Rule, body: bytearray, query: Mapping[str, str]) -> dict[str, Any]:
        given = {**query, **(_object(body) if len(body) <= MAX_BODY else {})}
        out: dict[str, Any] = {k: given[k] for k in rule.fields if given.get(k) not in (None, "")}
        for key, kind in (("user", "user"), ("owner", "user"), ("group", "group")):
            if key in out and (name := self._name(kind, str(out[key]))):
                out[f"{key}_name"] = name
        return out

    async def _record(
        self, rule: Rule, status: int, ident: auth.Identity | None, project: str | None, target: str | None,
        target_name: str | None, detail: dict[str, Any],
    ) -> None:
        if 200 <= status < 400:
            outcome = "ok"
        elif status == 403:
            outcome = "denied"
        else:
            return
        actor, via = (ident.id or "someone with a share link", ident.method) if ident is not None else (
            "the operator" if os.environ.get("EXUVIA_API_TOKEN") else "anyone (nobody signs in)", "operator")
        await asyncio.to_thread(
            self.store.add, rule.action, actor=actor, actor_id=ident.uid if ident is not None else None, via=via,
            admin=bool(ident is not None and project and ident.acts_on(project)),
            project=project, target=target, target_name=target_name, outcome=outcome, detail=detail,
        )


def _object(raw: bytes | bytearray) -> dict[str, Any]:
    try:
        value = json.loads(bytes(raw) or b"{}")
    except (ValueError, UnicodeDecodeError):
        return {}
    return value if isinstance(value, dict) else {}
