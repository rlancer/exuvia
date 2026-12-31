"""Editable tables: rows people enter in the workbench, as a node's output.

``@exuvia.node(editable={...}, key=...)`` is a push node whose table is typed
in by people: labels, review status, notes, manual corrections (tablespec.py
says how one is declared). There are two copies of its rows:

1. **What was saved**, in the project's records database: ``table_rows`` as
   they are now, and every save that led there (``table_saves``,
   ``table_changes``). A save is one numbered revision, stored in one
   transaction before anybody is told it is saved.
2. **What is published**: a run of the node, whose Parquet output holds one
   whole revision. That is all SQL, Python and views ever read, so it has what
   every output has: versions, inputs pinned by each run, a cascade, and the
   last good one staying when the next can't be made.

Which revision is published is read from the last good run's receipt, so
there is no second record of it to disagree with. Whatever is not published
yet (the server stopped, storage was down, the code changed) is found by
comparing the two, and published by ``Publisher.look``.

The rows belong to the node's name. No refresh, retention or change to its
code removes them; rows its declaration doesn't allow (any more) are kept, and
publishing says what is wrong with them instead.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import tempfile
import time
import uuid
from contextlib import suppress
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable

from . import auth, tablespec

if TYPE_CHECKING:
    from .workspace import Workspace

log = logging.getLogger(__name__)

MAX_ROWS = 10_000  # in one table
MAX_BYTES = 20 * 1024 * 1024  # of all its rows as JSON
MAX_ROW_BYTES = 64 * 1024
MAX_EDITS = 2_000  # rows in one save
PAGE_MAX = 500
SHOW_COLUMNS = 6  # of the node a table is about, when it doesn't say which
SHOW_CHARS = 300  # of one of its values
SAID_PROBLEMS = 50

# How long after the last edit a table is published, and the longest an edit
# waits while others keep coming.
QUIET_S = 3.0
WAIT_MOST_S = 30.0
RETRY_S = (30.0, 120.0, 600.0)  # after publishing failed for a reason that may pass

SHOWS = ("all", "missing", "entered", "unmatched")


class TableError(ValueError):
    """Something asked of a table that can't be done, in words for a person."""


class InvalidRows(TableError):
    """A save with values the table doesn't take: ``errors`` says which, by the edit's place."""

    def __init__(self, errors: list[dict[str, Any]]):
        n = len({e["index"] for e in errors})
        super().__init__(f"nothing was saved: {n} row{'s have' if n != 1 else ' has'} values this table doesn't take")
        self.errors = errors


class Conflict(TableError):
    """Rows somebody else changed since they were read: ``rows`` is what they are now."""

    def __init__(self, rows: list[dict[str, Any]]):
        n = len(rows)
        super().__init__(f"nothing was saved: {n} row{'s were' if n != 1 else ' was'} changed since you opened {'them' if n != 1 else 'it'}")
        self.rows = rows


class NotForAgents(TableError):
    """An agent asked to change rows only people may."""


def open_to_agents(name: str, spec: dict[str, Any]) -> None:
    """NotForAgents, unless the table's code lets agents change its rows."""
    if not spec["agents"]:
        raise NotForAgents(
            f"only people can change the rows of {name}: agents may once its @exuvia.node(...) says agents=True, "
            "which is for the people of the project to decide"
        )


def table(ws: Workspace, name: str) -> Any:
    """The node ``name``, an editable table. KeyError, or TableError when it is another kind of node."""
    ws.graph = ws.project.load()
    node = ws.graph.nodes.get(name)
    if node is None:
        raise KeyError(f"no table named {name}")
    if node.parse_error:
        raise TableError(f"{name} has an error: {node.parse_error}")
    if not node.editable:
        raise TableError(f"{name} is not an editable table: declare its columns with editable={{...}} in its @exuvia.node(...)")
    return node


# -- what was saved -------------------------------------------------------------

def _q(ws: Workspace, sql: str, *args: Any) -> list[dict[str, Any]]:
    return ws.store.db.query(sql, args)


def revision(ws: Workspace, name: str) -> int:
    """The last save's number, 0 before the first."""
    scope = ws.store.scope
    return int(_q(ws, "select coalesce(max(revision), 0) as n from table_saves where project=? and node=?", scope, name)[0]["n"])


def _loaded(r: dict[str, Any]) -> dict[str, Any]:
    return {**r, "data": json.loads(r["data"])}


def rows(ws: Workspace, name: str) -> list[dict[str, Any]]:
    """Every row as saved, by its key. Blocking."""
    return [_loaded(r) for r in _q(ws, "select * from table_rows where project=? and node=? order by row_key", ws.store.scope, name)]


def snapshot(ws: Workspace, name: str) -> tuple[int, list[dict[str, Any]]]:
    """The last revision and the rows it left, read as one. Blocking."""
    while True:
        # Not a transaction: a Postgres one reads each statement's own moment.
        # The number moves with every save, so the same before and after is the same rows.
        n = revision(ws, name)
        got = rows(ws, name)
        if revision(ws, name) == n:
            return n, got


def _some_rows(ws: Workspace, name: str, keys: Iterable[str]) -> dict[str, dict[str, Any]]:
    keys = list(dict.fromkeys(keys))
    out: dict[str, dict[str, Any]] = {}
    for i in range(0, len(keys), 200):
        part = keys[i : i + 200]
        marks = ",".join("?" * len(part))
        for r in _q(ws, f"select * from table_rows where project=? and node=? and row_key in ({marks})", ws.store.scope, name, *part):
            out[r["row_key"]] = _loaded(r)
    return out


def declared(spec: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    """A row without what is kept of columns the code no longer has."""
    names = {c["name"] for c in spec["columns"]}
    return {k: v for k, v in data.items() if k in names}


def _shown(r: dict[str, Any] | None) -> dict[str, Any] | None:
    """A saved row as the API gives it."""
    if r is None:
        return None
    return {"values": r["data"], "revision": r["revision"], "updated_at": r["updated_at"], "updated_by": r["updated_by"], "by_agent": r["by_agent"]}


def _dump(v: Any) -> str:
    return json.dumps(v, sort_keys=True, separators=(",", ":"))


def _key_of(spec: dict[str, Any], key: Any) -> dict[str, Any]:
    """The key an edit names, checked. ValueError-s are collected by the caller."""
    cols = {c["name"]: c for c in spec["columns"]}
    if not isinstance(key, dict) or set(key) != set(spec["key"]):
        raise TableError(f"`key` is {{{', '.join(spec['key'])}}}")
    return {k: tablespec.check_value(cols[k], key[k]) for k in spec["key"]}


def _planned(spec: dict[str, Any], edits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The edits checked one by one: ``row_key``, ``base`` and ``delete``, ``put``
    (a whole row, for a revert) or ``set``/``unset``. InvalidRows says all that is wrong."""
    cols = {c["name"]: c for c in spec["columns"]}
    errors: list[dict[str, Any]] = []
    out: list[dict[str, Any]] = []
    seen: dict[str, int] = {}
    for i, e in enumerate(edits):
        def wrong(column: str | None, message: str, i: int = i) -> None:
            errors.append({"index": i, "column": column, "message": message})

        key: dict[str, Any] = {}
        given = e.get("key") if isinstance(e.get("key"), dict) else {}
        for k in spec["key"]:
            try:
                key[k] = tablespec.check_value(cols[k], given.get(k))
            except ValueError as err:
                wrong(k, str(err))
        for k in set(given) - set(spec["key"]):
            wrong(str(k), "is not in this table's key")
        if len(key) < len(spec["key"]):
            continue
        rk = tablespec.row_key(spec, key)
        if rk in seen:
            wrong(spec["key"][0], f"is the same row as number {seen[rk] + 1}: one save changes a row once")
            continue
        seen[rk] = i
        plan = {"index": i, "row_key": rk, "key": key, "base": int(e.get("base") or 0), "delete": bool(e.get("delete")),
                "put": e.get("put"), "set": {}, "unset": []}
        for name, value in (e.get("set") or {}).items():
            if name in key:
                if value != key[name]:
                    wrong(name, "is in the key: add a row with the new key and delete this one")
            elif name not in cols:
                wrong(name, "is not a column of this table")
            else:
                try:
                    plan["set"][name] = tablespec.check_value(cols[name], value)
                except ValueError as err:
                    wrong(name, str(err))
        for name in e.get("unset") or []:
            if name in key or name not in cols:
                wrong(name, "is not a column that can be cleared")
            else:
                plan["unset"].append(name)
        out.append(plan)
    if errors:
        raise InvalidRows(errors)
    return out


def _after(spec: dict[str, Any], plan: dict[str, Any], before: dict[str, Any] | None) -> dict[str, Any] | None:
    if plan["delete"]:
        return None
    if plan["put"] is not None:
        return plan["put"]
    data = {**(before or {}), **plan["set"]}
    for name in plan["unset"]:
        data.pop(name, None)
    data |= plan["key"]
    return data if before is not None else tablespec.with_defaults(spec, data)


def _clash(e: Exception) -> bool:
    """Another process took the revision's number, or saved the same request, first."""
    return type(e).__name__ in ("IntegrityError", "UniqueViolation")


def save(
    ws: Workspace, name: str, edits: list[dict[str, Any]], *, request_id: str, reverts: int | None = None,
    agent: str | None = None,
) -> dict[str, Any]:
    """Store ``edits`` as the table's next revision, all or none of them. Each
    is ``{"key": {...}, "base": the row's revision as it was read (0: it wasn't
    there), "set": {column: value}, "unset": [column]}``, or with ``"delete":
    true``. InvalidRows or Conflict when any can't be; the same ``request_id``
    sent again answers as the first time and stores nothing. ``agent``: the
    kind of agent saving, for the person signed in (None: they are, by hand);
    NotForAgents unless the table is open to them. Blocking."""
    spec = table(ws, name).editable
    if agent:
        open_to_agents(name, spec)
    if not edits or len(edits) > MAX_EDITS:
        raise TableError(f"a save changes 1 to {MAX_EDITS:,} rows")
    plans = _planned(spec, edits)
    # An undo is asked for by its number: what it changes depends on the rows, which are others once it is done.
    asked = hashlib.sha256(_dump([edits if reverts is None else None, reverts]).encode()).hexdigest()
    for attempt in range(8):
        try:
            return _save_once(ws, name, spec, plans, request_id, asked, reverts, agent)
        except Exception as e:
            if not _clash(e) or attempt == 7:
                raise
            time.sleep(0.01 * (attempt + 1))
    raise AssertionError("unreachable")


class _Unchanged(Exception):
    pass


def _save_once(
    ws: Workspace, name: str, spec: dict[str, Any], plans: list[dict[str, Any]], request_id: str, asked: str,
    reverts: int | None, agent: str | None,
) -> dict[str, Any]:
    scope, now = ws.store.scope, time.time()
    who, uid = auth.current_id(), auth.current_uid()
    keys = [p["row_key"] for p in plans]
    try:
        with ws.store.db.transaction():
            done = _q(ws, "select revision, request_hash from table_saves where project=? and node=? and request_id=?", scope, name, request_id)
            if done:
                if done[0]["request_hash"] != asked:
                    raise TableError("this request_id was already used for another save")
                return _saved(ws, name, int(done[0]["revision"]), keys, replayed=True)
            n = revision(ws, name) + 1
            # Taken before the rows are read: another server on the same
            # database waits here, then clashes and reads them again.
            _q(ws, "insert into table_saves (project, node, revision, request_id, request_hash, saved_at, saved_by, saved_by_user, reverts, by_agent) "
                   "values (?,?,?,?,?,?,?,?,?,?)", scope, name, n, request_id, asked, now, who, uid, reverts, agent)
            have = _some_rows(ws, name, keys)
            stale = [p for p in plans if (have[p["row_key"]]["revision"] if p["row_key"] in have else 0) != p["base"]]
            if stale:
                raise Conflict([{"index": p["index"], "key": p["key"], "now": _shown(have.get(p["row_key"]))} for p in stale])
            errors: list[dict[str, Any]] = []
            changed = 0
            for p in plans:
                before = have[p["row_key"]]["data"] if p["row_key"] in have else None
                after = _after(spec, p, before)
                if after == before and _dump(after) == _dump(before):
                    continue
                text = _dump(after) if after is not None else None
                if after is not None:
                    errors += [{"index": p["index"], **e} for e in tablespec.row_errors(spec, after)]
                    if text is not None and len(text) > MAX_ROW_BYTES:
                        errors.append({"index": p["index"], "column": None, "message": f"is over {MAX_ROW_BYTES // 1024} KB"})
                changed += 1
                _q(ws, "insert into table_changes (project, node, revision, row_key, before, after) values (?,?,?,?,?,?)",
                   scope, name, n, p["row_key"], _dump(before) if before is not None else None, text)
                if text is None:
                    _q(ws, "delete from table_rows where project=? and node=? and row_key=?", scope, name, p["row_key"])
                elif before is None:
                    _q(ws, "insert into table_rows (project, node, row_key, data, revision, updated_at, updated_by, updated_by_user, by_agent) "
                           "values (?,?,?,?,?,?,?,?,?)", scope, name, p["row_key"], text, n, now, who, uid, agent)
                else:
                    _q(ws, "update table_rows set data=?, revision=?, updated_at=?, updated_by=?, updated_by_user=?, by_agent=? "
                           "where project=? and node=? and row_key=?", text, n, now, who, uid, agent, scope, name, p["row_key"])
            if errors:
                raise InvalidRows(errors)
            if not changed:
                raise _Unchanged
            total = _q(ws, "select count(*) as n, coalesce(sum(length(data)), 0) as b from table_rows where project=? and node=?", scope, name)[0]
            if int(total["n"]) > MAX_ROWS:
                raise TableError(f"nothing was saved: a table people edit holds up to {MAX_ROWS:,} rows, and this would make {int(total['n']):,}")
            if int(total["b"]) > MAX_BYTES:
                raise TableError(f"nothing was saved: a table people edit holds up to {MAX_BYTES >> 20} MB")
    except _Unchanged:  # rolled back: a save that changes nothing is not a revision
        return _saved(ws, name, revision(ws, name), keys)
    ws.bus.publish({"type": "table", "node": name, "revision": n})
    return _saved(ws, name, n, keys)


def _saved(ws: Workspace, name: str, n: int, keys: list[str], *, replayed: bool = False) -> dict[str, Any]:
    now = _some_rows(ws, name, keys)
    return {
        "revision": n, "replayed": replayed,
        "rows": [{"key": json.loads(k), "row": _shown(now.get(k))} for k in keys],
    }


def check(ws: Workspace, name: str, given: list[dict[str, Any]]) -> dict[str, Any]:
    """What entering these rows would do, before any is saved: ``given`` holds
    text for each column, as pasted from a spreadsheet. For each row its
    ``status`` (``new``, ``changed``, ``same`` or ``wrong``), the ``edit`` to
    save and what is wrong. An empty cell leaves what is there alone. Blocking."""
    spec = table(ws, name).editable
    if len(given) > MAX_EDITS:
        raise TableError(f"paste up to {MAX_EDITS:,} rows at a time")
    cols = {c["name"]: c for c in spec["columns"]}
    out: list[dict[str, Any]] = []
    seen: dict[str, int] = {}
    for i, row in enumerate(given):
        errors: list[dict[str, Any]] = []
        values: dict[str, Any] = {}
        for col_name, text in row.items():
            col = cols.get(col_name)
            if col is None:
                errors.append({"column": col_name, "message": "is not a column of this table"})
            elif str(text).strip():
                try:
                    values[col_name] = tablespec.from_text(col, str(text))
                except ValueError as e:
                    errors.append({"column": col_name, "message": str(e)})
        bad = {e["column"] for e in errors}
        errors += [{"column": k, "message": "needs a value"} for k in spec["key"] if k not in values and k not in bad]
        item: dict[str, Any] = {"key": {k: values.get(k) for k in spec["key"]}, "errors": errors, "edit": None}
        if all(k in values for k in spec["key"]):
            rk = item["row_key"] = tablespec.row_key(spec, values)
            if rk in seen:
                errors.append({"column": spec["key"][0], "message": f"is the same row as number {seen[rk] + 1}"})
            seen.setdefault(rk, i)
        item["set"] = {k: v for k, v in values.items() if k not in spec["key"]}
        out.append(item)
    have = _some_rows(ws, name, [o["row_key"] for o in out if "row_key" in o])
    for o in out:
        now = have.get(o.pop("row_key", ""))
        new = o.pop("set")
        if not o["errors"]:
            before = now["data"] if now else None
            after = _after(spec, {"delete": False, "put": None, "set": new, "unset": [], "key": o["key"]}, before)
            assert after is not None
            o["errors"] = tablespec.row_errors(spec, after)
            o["edit"] = {"key": o["key"], "base": now["revision"] if now else 0, "set": new}
            same = before is not None and _dump(after) == _dump(before)
            o["status"] = "wrong" if o["errors"] else "same" if same else "changed" if now else "new"
        else:
            o["status"] = "wrong"
    return {"rows": out}


# -- the history ----------------------------------------------------------------

def changes(
    ws: Workspace, name: str, *, before: int | None = None, key: dict[str, Any] | None = None, limit: int = 30, declared_only: bool = False,
) -> dict[str, Any]:
    """The table's saves, newest first, each with the rows it changed; with
    ``key`` only what became of that row. ``before`` a revision: earlier ones.
    ``declared_only``: without the values of columns the code no longer has. Blocking."""
    spec = table(ws, name).editable
    scope = ws.store.scope
    limit = min(max(limit, 1), 100)
    where, args = "s.project=? and s.node=?", [scope, name]
    if before is not None:
        where += " and s.revision < ?"
        args.append(before)
    rk = None
    if key is not None:
        try:
            rk = tablespec.row_key(spec, _key_of(spec, key))
        except ValueError as e:
            raise TableError(f"key: {e}") from e
        where += " and exists (select 1 from table_changes c where c.project=s.project and c.node=s.node and c.revision=s.revision and c.row_key=?)"
        args.append(rk)

    def data(text: str | None) -> dict[str, Any] | None:
        if not text:
            return None
        return declared(spec, json.loads(text)) if declared_only else json.loads(text)

    saves = _q(ws, f"select s.revision, s.saved_at, s.saved_by, s.by_agent, s.reverts from table_saves s where {where} order by s.revision desc limit ?", *args, limit + 1)
    more, saves = len(saves) > limit, saves[:limit]
    undone = {int(r["reverts"]) for r in _q(ws, "select reverts from table_saves where project=? and node=? and reverts is not null", scope, name)}
    out = []
    for s in saves:
        cond, extra = ("and row_key=?", [rk]) if rk is not None else ("", [])
        n = int(s["revision"])
        got = _q(ws, f"select row_key, before, after from table_changes where project=? and node=? and revision=? {cond} order by row_key limit 100",
                 scope, name, n, *extra)
        total = _q(ws, "select count(*) as n from table_changes where project=? and node=? and revision=?", scope, name, n)[0]["n"]
        out.append({
            **s, "reverted": n in undone, "total": int(total),
            "rows": [{"key": json.loads(r["row_key"]), "before": data(r["before"]), "after": data(r["after"])} for r in got],
        })
    return {"saves": out, "more": more}


def revert(ws: Workspace, name: str, n: int, *, request_id: str, agent: str | None = None) -> dict[str, Any]:
    """Undo the save numbered ``n``: a new save that puts its rows back as they
    were. Conflict when any is not as that save left it: one changed again
    since, unless those changes were undone too. ``agent`` as in ``save``. Blocking."""
    spec = table(ws, name).editable
    if agent:
        open_to_agents(name, spec)
    did = _q(ws, "select row_key, before, after from table_changes where project=? and node=? and revision=?", ws.store.scope, name, n)
    if not did:
        raise KeyError(f"{name} has no revision {n}")
    have = _some_rows(ws, name, [r["row_key"] for r in did])
    edits = []
    for r in did:
        key = json.loads(r["row_key"])
        if set(key) != set(spec["key"]):
            raise TableError(f"revision {n} was saved under another key ({', '.join(key)}): it can't be undone under this one")
        was = json.loads(r["before"]) if r["before"] else None
        now = have.get(r["row_key"])
        left = _dump(json.loads(r["after"])) if r["after"] else None
        base = now["revision"] if now and _dump(now["data"]) == left else n if left else 0
        edits.append({"key": key, "base": base, **({"put": was} if was is not None else {"delete": True})})
    return save(ws, name, edits, request_id=request_id, reverts=n, agent=agent)


# -- what is published ----------------------------------------------------------

def problems(spec: dict[str, Any], saved: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Why the saved rows can't be published as the table is declared now."""
    out: list[dict[str, Any]] = []
    for r in saved:
        key = json.loads(r["row_key"])
        if set(key) != set(spec["key"]):
            out.append({"key": key, "column": None, "message": f"was entered under the key {', '.join(key)}, which is now {', '.join(spec['key'])}"})
        else:
            out += [{"key": key, **e} for e in tablespec.row_errors(spec, r["data"])]
    return out


def _receipt(run: dict[str, Any] | None) -> dict[str, Any]:
    got = (run or {}).get("receipt")
    if isinstance(got, str):
        with suppress(ValueError):
            got = json.loads(got)
    return got if isinstance(got, dict) else {}


def state(ws: Workspace, name: str, spec: dict[str, Any]) -> dict[str, Any]:
    """Where the last save is: ``applied`` (in the table everything reads),
    ``publishing``, ``waiting`` or ``failed``, with why. ``updating``: what
    follows from the table is being run; ``behind``: some of that failed, and
    shows older rows. Blocking."""
    # Asked first: a table is applied, and what follows is under way, before it stops being busy.
    busy = name in ws.tables.busy
    st = _settled(ws, name, spec)
    if busy:
        # Busy with a revision that is in the table already: what follows is about to run, or this is
        # another look at the table, waiting its turn with nothing left to publish (#985).
        status = "applied" if st["status"] == "applied" else "publishing"
        return {**st, "status": status, "error": None, "refused": False, "updating": True, "behind": False}
    return {**st, **_followed(ws, name)}


def _followed(ws: Workspace, name: str) -> dict[str, bool]:
    """How what runs after the table is doing, for whoever waits to see their edit in it."""
    follows = ws._cascade_set([name]) if name in ws.graph.nodes else set()
    # In this order: a run is in flight before it is no longer about to be.
    running = set().union(*list(ws._cascading))
    running |= {n for n, _ in list(ws._inflight)}
    if follows & running:
        return {"updating": True, "behind": False}
    params = ws.resolve_params(None) if follows else {}
    tried = ws.store.last_attempts([(n, ws.node_params(n, params)[1]) for n in sorted(follows)])
    return {"updating": False, "behind": any(r["status"] == "failed" for r in tried.values())}


def _settled(ws: Workspace, name: str, spec: dict[str, Any]) -> dict[str, Any]:
    """``state``, by the records alone: whatever is being done about it now."""
    n = revision(ws, name)
    good = ws.store.last_success(name, "", include_log=False)
    said = _receipt(good)
    out: dict[str, Any] = {
        "revision": n, "published": said.get("table_revision") if good else None,
        "published_at": good.get("finished_at") if good else None, "error": None, "refused": False,
    }
    last = ws.store.last_attempt(name)
    failed = bool(last and last["status"] == "failed" and (good is None or last["queued_at"] > good["queued_at"]))
    # One that failed since and was put right as it had been is published again: until then its node says failed.
    if good and not failed and said.get("table_revision") == n and said.get("table_spec") == tablespec.version(spec):
        return {**out, "status": "applied"}
    if last and failed:
        tried = _receipt(ws.store.run(last["id"]))
        # The rows themselves were refused, as they still are: only another edit or other code helps.
        refused = tried.get("table_revision") == n and tried.get("table_spec") == tablespec.version(spec)
        if refused or "table_revision" not in tried:
            return {**out, "status": "failed", "error": last["error"], "refused": refused}
    return {**out, "status": "waiting"}


async def first_versions(ws: Workspace, targets: list[str]) -> None:
    """Publish the tables that what is about to run reads and that never were:
    one declared a moment ago, or a run with no server (``exuvia run``)."""
    g = ws.graph
    for name in [n.name for n in g.nodes.values() if n.editable and not n.parse_error]:
        if any(t == name or name in g.ancestors(t) for t in targets) and ws.store.last_success(name, "", include_log=False) is None:
            try:
                await publish(ws, name, cascade=False)
            except Exception:  # noqa: BLE001 - what reads it says it has no output, and its own failed run says why
                log.warning("could not publish the table %s", name, exc_info=True)


async def publish(ws: Workspace, name: str, *, cascade: bool = True) -> dict[str, Any]:
    """Make the last revision the node's output, unless it is already. Returns
    the table's state. A refusal or a failure is a failed run of the node, and
    its last good output stays."""
    async with ws.tables.lock(name):
        spec = table(ws, name).editable
        st = await asyncio.to_thread(_settled, ws, name, spec)
        if st["status"] == "applied":
            return st
        ws.tables.busy.add(name)
        try:
            n, saved = await asyncio.to_thread(snapshot, ws, name)
            mark = {"table_revision": n, "table_spec": tablespec.version(spec)}
            if wrong := problems(spec, saved):
                _refuse(ws, name, wrong, mark)
            else:
                await _push(ws, name, spec, saved, mark, cascade)
        finally:
            ws.tables.busy.discard(name)
        return await asyncio.to_thread(_settled, ws, name, spec)


def _named(key: dict[str, Any]) -> str:
    return ", ".join(str(v) for v in key.values())


def _refuse(ws: Workspace, name: str, wrong: list[dict[str, Any]], mark: dict[str, Any]) -> None:
    n = len({_dump(w["key"]) for w in wrong})
    first = wrong[0]
    error = (
        f"{n} saved row{'s do' if n != 1 else ' does'} not fit the table as it is declared now, and "
        f"{'are' if n != 1 else 'is'} kept: {_named(first['key'])}: "
        f"{(first['column'] + ' ') if first['column'] else ''}{first['message']}"
        f"{f' (and {len(wrong) - 1} more)' if len(wrong) > 1 else ''}"
    )
    run_id = ws.store.create_run(name, uuid.uuid4().hex[:8], "push", {}, "", auth.current_id(), auth.current_uid())
    ws.store.update_run(run_id, started_at=time.time(), receipt=mark)
    ws.store.append_log(run_id, "exuvia: not published: " + "\n  ".join(
        [f"{n} saved rows do not fit the table's declaration", *(f"{_named(w['key'])}: {w['column'] or 'key'} {w['message']}" for w in wrong[:SAID_PROBLEMS])]) + "\n")
    ws._finish(run_id, name, "", status="failed", error=error)


async def _push(ws: Workspace, name: str, spec: dict[str, Any], saved: list[dict[str, Any]], mark: dict[str, Any], cascade: bool) -> None:
    import pyarrow.parquet as pq

    def write(path: str) -> None:
        pq.write_table(tablespec.arrow_table(spec, [r["data"] for r in saved]), path)

    fd, tmp = tempfile.mkstemp(dir=ws.project.state_dir, prefix="table-", suffix=".parquet")
    os.close(fd)
    try:
        await asyncio.to_thread(write, tmp)
        await ws.push(name, Path(tmp), "parquet", note=f"revision {mark['table_revision']}", edited=mark, cascade=cascade)
    finally:
        with suppress(OSError):
            os.unlink(tmp)


class Publisher:
    """When a workspace's editable tables are published: a little after the
    last edit, again after a failure that may pass, and whatever a stopped
    server or a change to the code left behind. On the event loop."""

    def __init__(self, ws: Workspace):
        self.ws = ws
        self.busy: set[str] = set()
        self._locks: dict[str, asyncio.Lock] = {}
        self._waiting: dict[str, asyncio.Task[Any]] = {}
        self._since: dict[str, float] = {}  # the first edit not published yet
        self._retries: dict[str, asyncio.Task[Any]] = {}
        self._tried: dict[str, int] = {}
        self._loop: asyncio.AbstractEventLoop | None = None

    @property
    def pending(self) -> bool:
        """Something is about to be published: not the time to stop the server."""
        return bool(self._waiting or self.busy)

    def lock(self, name: str) -> asyncio.Lock:
        return self._locks.setdefault(name, asyncio.Lock())

    def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        for old in self.ws.project.state_dir.glob("table-*.parquet"):  # a server killed as it published
            with suppress(OSError):
                old.unlink()
        self.look()

    def stop(self) -> None:
        self._loop = None

    def saved(self, name: str) -> None:
        """An edit was saved: publish it soon, with those that follow it."""
        self._drop(self._retries, name)
        self._tried.pop(name, None)
        if table(self.ws, name).editable["apply"] == "auto":
            self._soon(name, QUIET_S)

    def look(self) -> None:
        """Publish what should be and isn't. From any thread: after a start, and after the code changed."""
        if self._loop is None or not any(n.editable for n in self.ws.graph.nodes.values()):
            return
        with suppress(RuntimeError):  # the loop closed first
            self._loop.call_soon_threadsafe(lambda: self._loop and self.ws.spawn(self._look()))

    async def _look(self) -> None:
        for node in list(self.ws.graph.nodes.values()):
            if not node.editable or node.parse_error or node.name in self._waiting:
                continue
            st = await asyncio.to_thread(_settled, self.ws, node.name, node.editable)
            # What waits for Apply is edits. The first, empty version doesn't, nor does a change to the code.
            edited = st["published"] is not None and st["published"] != st["revision"]
            if st["status"] == "applied" or st["refused"] or (node.editable["apply"] == "manual" and edited):
                continue
            self._soon(node.name, 0.0)

    @staticmethod
    def _drop(tasks: dict[str, asyncio.Task[Any]], name: str) -> None:
        if old := tasks.pop(name, None):
            old.cancel()

    def _soon(self, name: str, quiet: float) -> None:
        now = asyncio.get_running_loop().time()
        since = self._since.setdefault(name, now)
        self._drop(self._waiting, name)
        self._waiting[name] = self.ws.spawn(self._after(name, max(0.0, min(quiet, since + WAIT_MOST_S - now)), self._waiting))

    async def _after(self, name: str, seconds: float, mine: dict[str, asyncio.Task[Any]]) -> None:
        await asyncio.sleep(seconds)
        # From here an edit starts a wait of its own and doesn't stop this one.
        self.busy.add(name)
        mine.pop(name, None)
        self._since.pop(name, None)
        try:
            await self.now(name)
        finally:
            self.busy.discard(name)

    async def now(self, name: str) -> dict[str, Any] | None:
        """Publish ``name`` now; when that fails for a reason that may pass, again later."""
        self._drop(self._waiting, name)
        self._drop(self._retries, name)
        self._since.pop(name, None)
        try:
            st = await publish(self.ws, name)
            again = st["status"] == "failed" and not st["refused"]
        except (KeyError, TableError):
            return None  # the node is gone, or its code has an error: `look` finds it when that changes
        except Exception:  # noqa: BLE001 - storage or the database: the failed run says so
            log.warning("could not publish the table %s", name, exc_info=True)
            st, again = None, True
        tried = self._tried.get(name, 0)
        if again and tried < len(RETRY_S):
            self._tried[name] = tried + 1
            self._retries[name] = self.ws.spawn(self._after(name, RETRY_S[tried], self._retries))
        elif not again:
            self._tried.pop(name, None)
        return st


# -- the page -------------------------------------------------------------------

def _lit(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


_KEY_CAST = {"text": "cast({} as varchar)", "integer": "try_cast({} as bigint)", "date": "try_cast({} as date)"}
_NUMERIC = ("TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT", "UTINYINT", "USMALLINT", "UINTEGER", "UBIGINT", "FLOAT", "DOUBLE", "DECIMAL")


def _plain(v: Any) -> Any:
    """A value of the source's as JSON has it."""
    if isinstance(v, Decimal):
        v = float(v)
    if isinstance(v, float) and not math.isfinite(v):
        return None
    if isinstance(v, int) and not isinstance(v, bool) and abs(v) > tablespec.MAX_INT:
        return str(v)
    return v if v is None or isinstance(v, (bool, int, float, str)) else str(v)


def page(
    ws: Workspace, name: str, *, params: dict[str, Any] | None = None, offset: int = 0, limit: int = 100,
    find: str = "", show: str = "all", approved: set[str | None] | None = None, declared_only: bool = False,
) -> dict[str, Any]:
    """The table for its editor: how it is declared, where its last save is,
    and a page of rows. Each row has its ``key``, what the node it is about
    says of it (``source``, None when that has no such row) and what was
    entered (``row``, None when nothing was). ``show``: ``all``, ``missing``
    (nothing entered), ``entered``, or ``unmatched`` (not in the source).
    ``approved``: the only nodes whose rows may be shown beside what was
    entered (None: any); ``source_hidden`` says it is about another.
    ``declared_only``: as in ``changes``. Blocking."""
    if show not in SHOWS:
        raise TableError(f"show is one of {', '.join(SHOWS)}")
    node = table(ws, name)
    spec = node.editable
    limit, offset = min(max(limit, 1), PAGE_MAX), max(offset, 0)
    _, saved = snapshot(ws, name)
    wrong = problems(spec, saved)
    bad: dict[str, list[dict[str, Any]]] = {}
    for w in wrong:
        bad.setdefault(_dump(w["key"]), []).append({"column": w["column"], "message": w["message"]})
    # Rows entered under another key can't be shown as rows of this one: `problems` names them.
    mine = [r for r in saved if set(json.loads(r["row_key"])) == set(spec["key"])]
    if declared_only:  # before they are searched, or a search would tell
        mine = [{**r, "data": declared(spec, r["data"])} for r in mine]
    hidden = bool(spec["rows_from"]) and approved is not None and spec["rows_from"] not in approved
    source: dict[str, Any] | None = None
    got: list[tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any] | None]]
    counts: dict[str, int]
    if spec["rows_from"] and not hidden:
        try:
            columns, got, counts, total = _joined(ws, spec, mine, params, offset, limit, find, show)
            made = ws.store.last_success(spec["rows_from"], "", include_log=False)
            source = {"node": spec["rows_from"], "columns": columns, "error": None, "made_at": made.get("finished_at") if made else None}
        except TableError as e:
            source = {"node": spec["rows_from"], "columns": [], "error": str(e)}
        except Exception:  # noqa: BLE001 - what was entered is shown whatever became of the source
            log.warning("could not read %s for the table %s", spec["rows_from"], name, exc_info=True)
            source = {"node": spec["rows_from"], "columns": [], "error": "Its rows couldn't be read: the server's log says why."}
    if source is None or source["error"]:
        key = {c["name"]: c for c in spec["columns"]}
        keyed = sorted(((json.loads(r["row_key"]), r) for r in mine), key=lambda kr: tuple(kr[0][k] for k in key if k in spec["key"]))
        low = find.strip().lower()
        hits = [(k, None, r) for k, r in keyed if show not in ("missing", "unmatched") and (not low or low in _words(r["data"]))]
        got, total, counts = hits[offset : offset + limit], len(hits), {"all": len(mine), "entered": len(mine)}
    out = []
    for key, src, r in got:
        row = _shown(r)
        if row is not None and r is not None:
            row["problems"] = bad.get(_dump(json.loads(r["row_key"])), [])
        out.append({"key": key, "source": src, "row": row})
    return {
        "name": name, "description": node.description, "columns": spec["columns"], "key": spec["key"], "apply": spec["apply"],
        "agents": spec["agents"],
        "source": source, "source_hidden": hidden, "state": state(ws, name, spec), "rows": out, "total": total, "offset": offset,
        "counts": counts, "problems": wrong[:SAID_PROBLEMS], "problem_count": len(wrong),
        "read_by": sorted(x.name for x in ws.graph.nodes.values() if name in x.deps),
        "limits": {"rows": MAX_ROWS, "edits": MAX_EDITS},
    }


def _beside(spec: dict[str, Any], has: list[str]) -> list[str]:
    """Which of its source's columns a table shows beside what is entered."""
    cols = {c["name"]: c for c in spec["columns"]}
    wanted = spec["show"] or [c for c in has if c in cols and cols[c]["override"]] + [c for c in has if c not in cols]
    beside = [c for c in dict.fromkeys(wanted) if c not in spec["key"]]
    return beside if spec["show"] else beside[:SHOW_COLUMNS]


def shown_columns(ws: Workspace, spec: dict[str, Any]) -> list[str]:
    """The source's columns a table shows, as far as is known now. Blocking."""
    from .outputs import outputs_db

    src = spec["rows_from"]
    if not src or src not in ws.graph.nodes:
        return []
    if spec["show"]:
        return _beside(spec, spec["show"])
    con = outputs_db(ws, None, only=[src], include_history=False)
    try:
        return _beside(spec, [r[0] for r in con.execute(f"describe select * from {_lit(src)}").fetchall()])
    except Exception:  # noqa: BLE001 - no such view: it has not run
        return []
    finally:
        con.close()


def _words(data: dict[str, Any]) -> str:
    return " ".join(str(v) for v in data.values() if v is not None).lower()


def _joined(
    ws: Workspace, spec: dict[str, Any], mine: list[dict[str, Any]], params: dict[str, Any] | None, offset: int, limit: int,
    find: str, show: str,
) -> tuple[list[dict[str, Any]], list[Any], dict[str, int], int]:
    """The rows of the node a table is about beside what was entered for each."""
    from .outputs import outputs_db

    src = spec["rows_from"]
    if src not in ws.graph.nodes:
        raise TableError(f"there is no node named {src}")
    cols = {c["name"]: c for c in spec["columns"]}
    keys = [cols[k] for k in spec["key"]]
    con = outputs_db(ws, params, only=[src], include_history=False)
    try:
        try:
            has = {r[0]: str(r[1]).upper() for r in con.execute(f"describe select * from {_lit(src)}").fetchall()}
        except Exception:  # noqa: BLE001 - no such view: it has not run, or its output is not a table
            raise TableError(f"{src} has no table yet") from None
        if missing := [k["name"] for k in keys if k["name"] not in has]:
            raise TableError(f"{src} has no column {', '.join(missing)}")
        if gone := [c for c in spec["show"] or [] if c not in has]:
            raise TableError(f"{src} has no column {', '.join(gone)}")
        beside = _beside(spec, list(has))

        def value(c: str) -> str:
            kind = has[c].split("(")[0]
            return _lit(c) if kind == "BOOLEAN" or kind in _NUMERIC else f"left(cast({_lit(c)} as varchar), {SHOW_CHARS})"

        k_of = [f"{_KEY_CAST[k['type']].format(_lit(k['name']))} as k{i}" for i, k in enumerate(keys)]
        ks = [f"k{i}" for i in range(len(keys))]
        con.register("_entered", _entered(spec, mine, keys))
        inner = ", ".join([*k_of, *(f"{value(c)} as v{i}" for i, c in enumerate(beside))])
        # A key the source has on several rows is one row here, with the values they agree on.
        agreed = "".join(f", case when count(distinct v{i}) <= 1 then any_value(v{i}) end as v{i}" for i in range(len(beside)))
        same = " and ".join(f"s.{k} = e.{k}" for k in ks)
        base = (
            f"with src as (select {inner} from {_lit(src)}), "
            f"s as (select {', '.join(ks)}{agreed}, true as there from src where {' and '.join(f'{k} is not null' for k in ks)} group by all), "
            f"j as (select {', '.join(f'coalesce(s.{k}, e.{k}) as {k}' for k in ks)}, "
            f"{''.join(f's.v{i}, ' for i in range(len(beside)))}coalesce(s.there, false) as there, e.i, e.words "
            f"from s full join _entered e on {same}) "
        )
        c = con.execute(base + "select count(*), count(*) filter (i is null), count(i), count(*) filter (not there) from j").fetchone()
        counts = dict(zip(SHOWS, (int(x) for x in c), strict=False))
        tests, args = [], []
        if show != "all":
            tests.append({"missing": "i is null", "entered": "i is not null", "unmatched": "not there"}[show])
        if low := find.strip().lower():
            everything = ", ".join(f"cast({x} as varchar)" for x in [*ks, *(f"v{i}" for i in range(len(beside)))])
            tests.append(f"contains(lower(concat_ws(' ', {everything}, words)), ?)")
            args.append(low)
        where = f"where {' and '.join(tests)} " if tests else ""
        total = int(con.execute(base + f"select count(*) from j {where}", args).fetchone()[0]) if tests else counts["all"]
        found = con.execute(
            base + f"select {', '.join(ks)}, there, i{''.join(f', v{i}' for i in range(len(beside)))} from j {where}"
            f"order by {', '.join(ks)} limit {limit} offset {offset}", args,
        ).fetchall()
    finally:
        con.close()
    out = []
    for r in found:
        key = {k["name"]: str(v) if k["type"] == "date" else v for k, v in zip(keys, r, strict=False)}
        there, i, *values = r[len(keys):]
        out.append((key, {c: _plain(v) for c, v in zip(beside, values, strict=False)} if there else None, mine[i] if i is not None else None))
    return [{"name": c, "type": has[c]} for c in beside], out, counts, total


def _entered(spec: dict[str, Any], mine: list[dict[str, Any]], keys: list[dict[str, Any]]) -> Any:
    """What was entered, for DuckDB to join: its key, its place in ``mine`` and its words to search."""
    from datetime import date

    import pyarrow as pa

    kinds = tablespec.arrow_schema(spec)
    named = [json.loads(r["row_key"]) for r in mine]
    return pa.table({
        **{
            f"k{i}": pa.array([date.fromisoformat(n[k["name"]]) if k["type"] == "date" else n[k["name"]] for n in named], kinds.field(k["name"]).type)
            for i, k in enumerate(keys)
        },
        "i": pa.array(range(len(mine)), pa.int64()), "words": pa.array([_words(r["data"]) for r in mine], pa.string()),
    })
