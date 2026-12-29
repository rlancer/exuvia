"""Who may fill in an editable table without being an editor of its project (#952).

A project's owner gives a person named tables (tables.py) of one project: they
may open those tables' editor, change the rows, and so start the runs that
follow from an edit. The grant is for nothing else: no code, no graph, no other
node or table, no run of their choosing. It is modelled on scoped data
publishers (publishers.py), and like theirs is kept in the hub's database, read
at each request, and gone the moment it is revoked.

What makes it narrower than a role:

- It is a person's, used by that person signed in. Their agent's token, a
  share link or a run that acts for them is not them (``BY_HAND``). Whether
  agents may change a table's rows is said in its code (``agents=True``), and
  is for those of the project's editors (``agent_refusal``).
- A table shows the rows of the node it is about (``rows_from``) beside what is
  entered. The owner approves that node with the table; when the code later
  names another, its rows stay hidden until the owner approves that one too.
- A table an app's data policy covers (app_policy.py: rows that depend on who
  reads) is not given, nor one that decides what a policy lets people see.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Iterable, Mapping

from . import auth
from .app_policy import policy_private_nodes
from .db import Database, HubRecordStore

if TYPE_CHECKING:
    from .project import Graph
    from .workspace import Workspace

MAX_TABLES = 200
BY_HAND = ("oidc", "headers")  # auth.Identity.method of a person signed in, in their browser
AGENT_TOKEN = "token"  # and of an agent with a person's own agent token

TABLES = {
    "project_table_editors": """create table if not exists project_table_editors (
    scope text not null default '',
    id text not null,
    project text not null,
    user_id text not null,        -- users.py id
    tables text not null,         -- json {table: the node its rows were about when the owner gave it, or null}
    created_at double precision not null,
    created_by text,
    created_by_user text,
    revoked_at double precision,
    last_used double precision,   -- the last time they saved a row
    primary key (scope, id)
)""",
}

INDEXES = (
    "create index if not exists project_table_editors_project on project_table_editors(scope, project)",
    "create index if not exists project_table_editors_user on project_table_editors(scope, user_id)",
    "create unique index if not exists project_table_editors_one on project_table_editors(scope, project, user_id) where revoked_at is null",
)

COLS = "id, project, user_id, tables, created_at, created_by, created_by_user, revoked_at, last_used"


@dataclass(frozen=True)
class Given:
    """What lets a request at one table's editor in, when a role on the project doesn't."""

    table: str
    source: str | None  # the node approved with it, whose rows may be shown beside
    reads_project: bool  # a viewer of the project, who sees the rest of it anyway


def _row(r: dict[str, Any]) -> dict[str, Any]:
    return {**r, "tables": json.loads(r["tables"])}


def is_person(ident: Any) -> bool:
    """Whether a request is a signed-in person's own (None: the operator's, or nobody signs in here)."""
    return ident is not None and ident.method in BY_HAND


class TableGrantStore(HubRecordStore):
    TABLES, INDEXES = TABLES, INDEXES
    ARCHIVE_WHAT = "editable tables' editors"

    def __init__(self, db: Database, scope: str = "", owns_db: bool = False):
        super().__init__(db, scope, owns_db)

    def give(
        self, project: str, user_id: str, tables: Mapping[str, str | None], *, created_by: str | None = None,
        created_by_user: str | None = None,
    ) -> tuple[dict[str, Any], list[str]]:
        """Let ``user_id`` fill in ``tables`` too, beside those they have: the
        grant, and the tables they did not have before. ``tables`` is each
        one's name and the node its rows are about."""
        for attempt in range(3):
            try:
                return self._give(project, user_id, tables, created_by, created_by_user)
            except Exception as e:  # another server gave this person their first table at the same moment
                if type(e).__name__ not in ("IntegrityError", "UniqueViolation") or attempt == 2:
                    raise
        raise AssertionError("unreachable")

    def _give(
        self, project: str, user_id: str, tables: Mapping[str, str | None], by: str | None, by_user: str | None,
    ) -> tuple[dict[str, Any], list[str]]:
        with self.db.transaction():
            lock = " for update" if self.db.dialect == "postgres" else ""
            have = self._q(
                f"select {COLS} from project_table_editors where scope=? and project=? and user_id=? and revoked_at is null{lock}",
                (self.scope, project, user_id),
            )
            before = json.loads(have[0]["tables"]) if have else {}
            after = {**before, **tables}
            if len(after) > MAX_TABLES:
                raise ValueError(f"a person can be given up to {MAX_TABLES} tables of a project")
            if have:
                gid = have[0]["id"]
                self._q("update project_table_editors set tables=? where scope=? and id=?", (json.dumps(after, sort_keys=True), self.scope, gid))
            else:
                gid = uuid.uuid4().hex[:12]
                self._q(
                    f"insert into project_table_editors (scope, {COLS}) values (?,?,?,?,?,?,?,?,?,?)",
                    (self.scope, gid, project, user_id, json.dumps(after, sort_keys=True), time.time(), by, by_user, None, None),
                )
        row = self.get(project, gid)
        assert row is not None
        return row, sorted(set(tables) - set(before))

    def keep(self, project: str, grant_id: str, tables: Iterable[str]) -> dict[str, Any] | None:
        """Leave a grant these of its tables. None: there is no such grant
        now; ValueError when it lacks one. It never adds: a list read before
        a table was taken back would give it again."""
        with self.db.transaction():
            lock = " for update" if self.db.dialect == "postgres" else ""
            have = self._q(
                f"select tables from project_table_editors where scope=? and project=? and id=? and revoked_at is null{lock}",
                (self.scope, project, grant_id),
            )
            if not have:
                return None
            before, names = json.loads(have[0]["tables"]), set(tables)
            if lacks := sorted(names - set(before)):
                raise ValueError(f"they don't have {', '.join(lacks)}: somebody may have taken it back since")
            self._q("update project_table_editors set tables=? where scope=? and id=?",
                    (json.dumps({t: before[t] for t in names}, sort_keys=True), self.scope, grant_id))
        return self.get(project, grant_id)

    def get(self, project: str, grant_id: str) -> dict[str, Any] | None:
        rows = self._q(f"select {COLS} from project_table_editors where scope=? and project=? and id=?", (self.scope, project, grant_id))
        return _row(rows[0]) if rows else None

    def list_for_project(self, project: str) -> list[dict[str, Any]]:
        return [_row(r) for r in self._q(
            f"select {COLS} from project_table_editors where scope=? and project=? and revoked_at is null order by created_at, id",
            (self.scope, project),
        )]

    def revoke(self, project: str, grant_id: str) -> bool:
        row = self.get(project, grant_id)
        if row is None or row["revoked_at"] is not None:
            return False
        self._q("update project_table_editors set revoked_at=? where scope=? and project=? and id=? and revoked_at is null",
                (time.time(), self.scope, project, grant_id))
        return True

    def forget_project(self, project: str) -> None:
        self._q("delete from project_table_editors where scope=? and project=?", (self.scope, project))

    def given(self, project: str, ident: Any) -> dict[str, str | None]:
        """The tables of ``project`` the request's own person was given, each
        with the node approved beside it; nothing for anyone but a person."""
        if not is_person(ident) or not ident.uid:
            return {}
        rows = self._q(
            "select tables from project_table_editors where scope=? and project=? and user_id=? and revoked_at is null",
            (self.scope, project, ident.uid),
        )
        return json.loads(rows[0]["tables"]) if rows else {}

    def all_given(self, ident: Any) -> dict[str, list[str]]:
        """``project -> tables`` the request's own person was given on the hub: their home page's."""
        if not is_person(ident) or not ident.uid:
            return {}
        rows = self._q(
            "select project, tables from project_table_editors where scope=? and user_id=? and revoked_at is null order by project",
            (self.scope, ident.uid),
        )
        return {r["project"]: sorted(json.loads(r["tables"])) for r in rows if r["tables"] != "{}"}

    def used(self, project: str, ident: Any) -> None:
        self._q("update project_table_editors set last_used=? where scope=? and project=? and user_id=? and revoked_at is null",
                (time.time(), self.scope, project, ident.uid))


EDITORS = "editors of the project"


def refusal(app_access: Any, project: str, graph: Graph, table: str, *, who: str = EDITORS) -> str | None:
    """Why ``table`` can't be filled in by someone who is not an editor, or None.
    Asked when it is given and at every request: a policy may come later.
    ``who`` can, in the words of the answer."""
    if app_access is None:
        return None
    node = graph.nodes.get(table)
    source = node.editable["rows_from"] if node is not None and node.editable else None
    protected = app_access.protected_nodes(project)
    if table in protected or (source and source in protected):
        return (
            f"{table} can only be filled in by {who}: "
            "an app's data policy decides who sees its rows, or those shown beside them"
        )
    for rec in app_access.policies_for(project).values():
        for private in policy_private_nodes(rec["policy"]):
            if private in graph.nodes and table in graph.ancestors(private):
                return f"{table} can only be filled in by {who}: it decides what an app's data policy lets people see"
    return None


def agent_refusal(ws: Workspace, table: str) -> str | None:
    """Why the request can't change rows of ``table`` as an agent, or None. It
    is asked beside the role every request needs, an editor's, and beside the
    table's own ``agents=True`` (tables.open_to_agents), and lets in the agent
    of a person: the workbench's, with them signed in, or one with their agent
    token. A run that acts for somebody, a share link or a publisher is not one."""
    ident = auth.current()
    if ident is not None and ident.method not in (*BY_HAND, AGENT_TOKEN):
        return "only a signed-in person, or an agent of theirs, can change an editable table's rows"
    return ws.table_refusal(table) if ws.table_refusal is not None else None
