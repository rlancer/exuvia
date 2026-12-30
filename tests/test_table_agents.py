"""Agents changing the rows of an editable table: only where its code says agents=True, only for an editor, and always said to be an agent."""

from __future__ import annotations

import asyncio
import json
import uuid

from fastapi.testclient import TestClient

from exuvia import auth, tables
from exuvia.agent import TOOLS, VIEWER_CHAT_TOOLS
from exuvia.db import SQLiteDatabase
from exuvia.mcp_server import LocalBackend
from exuvia.server import create_app
from exuvia.store import Store
from exuvia.table_grants import agent_refusal
from exuvia.tablespec import version
from tests.test_table_grants import ADA, BOB, CAT, lab  # noqa: F401 - `lab` is a fixture
from tests.test_tables import NOTES, Desk, declared, ok, project, until, write  # noqa: F401 - `project` is a fixture
from tests.test_viewer_options import Scripted

OPEN = NOTES.replace('rows_from="themes",', 'rows_from="themes", agents=True,')
AI = {"key": {"theme_id": "ai"}, "set": {"note": "by a machine"}}


def open_table(lab, project="lab", body=OPEN):  # noqa: F811
    write(lab.root / project, "nodes/notes.py", body)
    until(lambda: ok(lab.page(ADA, project=project))["agents"] is ("agents=True" in body))


def token(lab, who):  # noqa: F811
    return {"Authorization": f"Bearer {ok(lab.c.post('/api/me/tokens', json={'name': 'agent'}, headers=who))['token']}"}


def tool(lab, headers, name="edit_rows", project="lab", **args):  # noqa: F811
    return lab.c.post(f"/p/{project}/api/tools/{name}", json={"name": "notes", **args}, headers={**headers, "X-Exuvia-Origin": "mcp"})


def editor(lab, who="cat", role="editor"):  # noqa: F811
    ok(lab.c.put("/api/projects/lab/sharing/people", json={"email": f"{who}@example.com", "role": role}, headers=ADA))


def said(r):
    got = ok(r)
    return json.loads(got["text"]) if got["ok"] else got["text"]


def saves(lab, project="lab"):  # noqa: F811
    return ok(lab.c.get(f"/p/{project}/api/tables/notes/changes", headers=ADA))["saves"]


# -- the setting -----------------------------------------------------------------------

def test_the_setting(tmp_path):
    base = 'key="id", editable={"id": "text", "note": "text"}'
    shut, open_ = (declared(tmp_path, base + more).editable for more in ("", ", agents=True"))
    assert shut["agents"] is False and open_["agents"] is True
    assert version(shut) == version(open_), "letting agents in publishes nothing again"
    assert "`agents` is True" in declared(tmp_path, base + ', agents="yes"').parse_error
    assert "for an editable table" in declared(tmp_path, "agents=True").parse_error


# -- what it lets them do ----------------------------------------------------------------

def test_an_editors_agent_changes_rows_and_the_history_says_so(lab):  # noqa: F811
    open_table(lab)
    mine = token(lab, ADA)
    ok(lab.save("gold", who=ADA, note="by hand"))
    got = said(tool(lab, mine, "read_rows"))
    assert got["agents"] and got["total"] == 3 and got["rows"][0] == {"key": {"theme_id": "ai"}, "source": {"name": "AI", "exposure": 10.0}}
    assert got["rows"][1]["values"]["note"] == "by hand" and got["rows"][1]["by"] == "ada" and got["rows"][1]["revision"] == 1
    done = said(tool(lab, mine, edits=[AI, {"key": {"theme_id": "gold"}, "revision": 1, "set": {"note": "both"}}], apply=True))
    assert done["revision"] == 2 and done["state"]["status"] == "applied" and [r["revision"] for r in done["rows"]] == [2, 2]
    assert ok(lab.c.post("/p/lab/api/query", json={"sql": "select note from notes order by 1"}, headers=ADA))["rows"] == [["both"], ["by a machine"]]
    row = next(r["row"] for r in ok(lab.page(ADA))["rows"] if r["key"]["theme_id"] == "ai")
    assert (row["updated_by"], row["by_agent"]) == ("ada", "mcp")
    assert said(tool(lab, mine, "read_rows", find="machine"))["rows"][0]["by"] == "an agent of ada"
    # Over the API with the same token, and a person's next edit is theirs again.
    ok(lab.save("rates", headers=mine, note="api"))
    ok(lab.save("ai", who=ADA, base=2, note="mine now"))
    assert [(s["saved_by"], s["by_agent"]) for s in saves(lab)] == [("ada", None), ("ada", "api"), ("ada", "mcp"), ("ada", None)]
    row = next(r["row"] for r in ok(lab.page(ADA))["rows"] if r["key"]["theme_id"] == "ai")
    assert row["by_agent"] is None


def test_applied_is_said_while_another_look_at_the_table_waits(lab, monkeypatch):  # noqa: F811
    """#985: the look that follows a change to the code has its turn after the
    tool's own, with nothing left to publish, and is no reason to say `publishing`."""
    open_table(lab)
    mine = token(lab, ADA)
    until(lambda: ok(lab.page(ADA))["state"]["status"] == "applied")
    now, overlapped = tables.Publisher.now, []

    async def then_another(self, name):
        st = await now(self, name)
        if not overlapped:
            overlapped.append(name)
            await self.lock(name).acquire()  # it waits here until the tool has answered
            self._soon(name, 0.0)
            while name not in self.busy:
                await asyncio.sleep(0.001)
            asyncio.get_running_loop().call_later(1.0, self.lock(name).release)
        return st

    monkeypatch.setattr(tables.Publisher, "now", then_another)
    state = said(tool(lab, mine, edits=[AI], apply=True))["state"]
    assert overlapped and (state["status"], state["published"]) == ("applied", 1)
    until(lambda: not ok(lab.page(ADA))["state"]["updating"])
    assert ok(lab.page(ADA))["state"]["status"] == "applied"


def test_it_deletes_clears_and_undoes_anything(lab):  # noqa: F811
    open_table(lab)
    mine = token(lab, ADA)
    ok(lab.save("ai", who=ADA, note="a person's", exposure=3))
    said(tool(lab, mine, edits=[{"key": {"theme_id": "ai"}, "revision": 1, "unset": ["exposure"]}]))
    said(tool(lab, mine, edits=[{"key": {"theme_id": "ai"}, "revision": 2, "delete": True}]))
    assert said(tool(lab, mine, "read_rows", show="entered"))["rows"] == []
    assert said(tool(lab, mine, undo=3))["rows"] == [{"key": {"theme_id": "ai"}, "revision": 4}]
    refused = tool(lab, mine, undo=1)  # the save after it is there still
    assert ok(refused)["ok"] is False and "CONFLICT" in said(refused)
    said(tool(lab, mine, undo=2))
    log = said(tool(lab, mine, "read_rows", history=True))["saves"]
    assert [(s["revision"], s.get("reverts"), s.get("by_agent")) for s in log] == [(5, 2, "mcp"), (4, 3, "mcp"), (3, None, "mcp"), (2, None, "mcp"), (1, None, None)]
    ok(lab.c.post("/p/lab/api/tables/notes/revert", json={"request_id": "undo-by-api", "revision": 5}, headers=mine))
    ok(lab.c.post("/p/lab/api/tables/notes/publish", headers=mine))
    assert saves(lab)[0]["by_agent"] == "api"


def test_the_same_checks_as_a_persons(lab, monkeypatch):  # noqa: F811
    open_table(lab)
    mine = token(lab, ADA)
    edit = lambda **e: tool(lab, mine, edits=[{"key": {"theme_id": "ai"}, **e}])  # noqa: E731
    assert "must be one of pending, reviewed" in said(edit(set={"status": "maybe"}))
    ok(lab.save("ai", who=ADA, note="hers"))
    clash = said(edit(set={"note": "over it"}))  # it never read the row
    assert "CONFLICT" in clash and "hers" in clash
    once = {"edits": [{"key": {"theme_id": "gold"}, "set": {"note": "x"}}], "request_id": "request-1"}
    assert said(tool(lab, mine, **once))["revision"] == said(tool(lab, mine, **once))["revision"] == 2
    assert "one save changes a row once" in said(tool(lab, mine, edits=[AI, AI]))
    monkeypatch.setattr(tables, "MAX_ROWS", 2)
    assert "up to 2 rows" in said(tool(lab, mine, edits=[{"key": {"theme_id": "rates"}, "set": {}}]))
    monkeypatch.setattr(tables, "MAX_EDITS", 1)
    assert "1 to 1 rows" in said(tool(lab, mine, edits=[AI, {"key": {"theme_id": "rates"}}]))
    for args in ({}, {"edits": [AI], "undo": 1}, {"edits": [{"set": {}}]}, {"edits": [{"key": {"theme_id": "ai"}, "note": "x"}]}, {"edits": [{**AI, "revision": -1}]},
                 {"edits": [{**AI, "delete": True}]}, {"edits": [AI], "request_id": "short"}):
        assert "INVALID_INPUT" in said(tool(lab, mine, **args)), args
    assert len(saves(lab)) == 2


def test_long_tables_are_read_on(lab):  # noqa: F811
    open_table(lab)
    mine = token(lab, ADA)
    said(tool(lab, mine, edits=[{"key": {"theme_id": f"t{i:03}"}, "set": {"note": "n" * 100}} for i in range(200)]))
    keys, at = [], 0
    while at is not None:
        page = said(tool(lab, mine, "read_rows", show="entered", offset=at))
        keys += [r["key"]["theme_id"] for r in page["rows"]]
        at = page.get("next_offset")
    assert keys == [f"t{i:03}" for i in range(200)]


def test_manual_tables_wait_for_apply(lab):  # noqa: F811
    open_table(lab, body=OPEN.replace("agents=True,", 'agents=True, apply="manual",'))
    mine = token(lab, ADA)
    until(lambda: ok(lab.page(ADA))["state"]["published"] == 0)
    assert said(tool(lab, mine, edits=[AI]))["state"]["status"] == "waiting"
    st = said(tool(lab, mine, apply=True))["state"]
    assert (st["status"], st["revision"], st["published"]) == ("applied", 1, 1)


def test_a_project_on_ones_own_machine(project):  # noqa: F811
    """No sign-in: the agent's tools are an agent, over `exuvia mcp` and in the workbench."""
    with TestClient(create_app(project)) as c:
        desk = Desk(c, project)
        call = lambda **a: ok(c.post("/api/tools/edit_rows", json={"name": "notes", **a}))  # noqa: E731
        shut = call(edits=[AI])
        assert not shut["ok"] and "PERMISSION: only people can change the rows of notes" in shut["text"]
        desk.put("gold", note="by hand")
        write(project, "nodes/notes.py", OPEN)
        until(lambda: desk.page()["agents"])
        assert call(edits=[AI])["ok"]
        assert desk.row("ai")["by_agent"] == "api" and desk.row("gold")["by_agent"] is None
        run = ok(c.post("/api/tools/run_node", json={"name": "notes"}))
        assert not run["ok"] and "edit_rows" in run["text"]

    async def local():
        b = LocalBackend(project)
        await b.start()
        try:
            return await b.call_tool("edit_rows", {"name": "notes", "edits": [{"key": {"theme_id": "rates"}, "set": {"note": "mcp"}}]}), tables.rows(b.ws, "notes")
        finally:
            await b.stop()

    (done, _), rows = asyncio.run(local())
    assert done and rows[-1]["by_agent"] == "mcp"


# -- all it doesn't -----------------------------------------------------------------------

def test_a_table_its_code_does_not_open(lab):  # noqa: F811
    """A table people fill in, one of them given it: neither lets an agent in, whichever way it asks."""
    ok(lab.give("notes"))
    ok(lab.save(note="his"))
    mine = token(lab, ADA)
    assert said(tool(lab, mine, "read_rows"))["agents"] is False
    for args in ({"edits": [AI]}, {"undo": 1}, {"apply": True}):
        assert "PERMISSION: only people can change the rows of notes" in said(tool(lab, mine, **args))
    write(lab.root / "lab", "views/desk/view.json", '{"runtime": "react", "entry": "App.tsx", "edits": ["notes"]}')
    write(lab.root / "lab", "views/desk/App.tsx", "export default () => null;")
    until(lambda: lab.c.get("/p/lab/api/views/desk/tables/notes", headers=ADA).status_code == 200)
    body = {"request_id": uuid.uuid4().hex, "edits": [{**AI, "base": 1}]}
    for at in ("/tables/notes", "/views/desk/tables/notes"):
        for what, sent in (("rows", body), ("revert", {"request_id": uuid.uuid4().hex, "revision": 1}), ("publish", None)):
            r = lab.c.post(f"/p/lab/api{at}/{what}", json=sent, headers=mine)
            assert r.status_code == 403 and "only people can" in r.text, (at, what)
    # Another table that is open opens only itself, and closing it works at once.
    open_table(lab)
    r = lab.c.post("/p/lab/api/tools/edit_rows", json={"name": "other", "edits": [{"key": {"id": "a"}, "set": {"note": "x"}}]}, headers=mine)
    assert "only people can change the rows of other" in said(r)
    for name in ("themes", "nothing"):
        assert not ok(lab.c.post("/p/lab/api/tools/edit_rows", json={"name": name, "edits": [AI]}, headers=mine))["ok"]
    open_table(lab, body=NOTES)
    assert "only people can" in said(tool(lab, mine, edits=[AI])) and len(saves(lab)) == 1


def test_only_for_an_editor(lab):  # noqa: F811
    """Not for somebody given the table, a viewer, a stranger, a share link or a publisher; nor in another project."""
    open_table(lab)
    ok(lab.give("notes"))
    editor(lab)
    ok(lab.save(note="his"))  # by hand he may
    link = {"X-Exuvia-Link": ok(lab.c.post("/api/projects/lab/sharing/links", json={}, headers=ADA))["token"]}
    write(lab.root / "lab", "nodes/feed.py", "import exuvia\n\n@exuvia.node(push=True)\ndef feed():\n    ...\n")
    _, secret = lab.c.app.state.hub.publishers.create_token("lab", "etl", ["feed"])
    his, hers = token(lab, BOB), token(lab, CAT)

    def shut(who):
        for r in (lab.save("gold", headers=who), tool(lab, who, edits=[AI]), tool(lab, who, "read_rows")):
            assert r.status_code in (401, 403), r.text

    for who in (his, link, {"Authorization": f"Bearer {secret}"}, {}):
        shut(who)
    editor(lab, "bob", "viewer")
    shut(his)
    assert tool(lab, hers, project="locked", edits=[AI]).status_code == 403  # she edits the other project
    assert said(tool(lab, hers, edits=[{"key": {"theme_id": "gold"}, "set": {"note": "x"}}]))["revision"] == 2
    editor(lab, "cat", "viewer")
    shut(hers)


def test_a_run_acting_for_somebody(lab):  # noqa: F811
    open_table(lab)
    ws = lab.c.portal.call(lab.c.app.state.hub.get, "lab").ws
    uid = ok(lab.c.get("/api/me", headers=ADA))["user"]["uid"]
    for method, may in {"headers": True, "oidc": True, "token": True, "link": False, "render": False, "publisher": False, "delegation": False, "data_key": False,
                        "mirror": False, "run": False}.items():
        with auth.signed_in(auth.Identity(user="ada", email=None, method=method, uid=uid)):
            assert (agent_refusal(ws, "notes") is None) is may, method
    headers, revoke = lab.c.app.state.hub.render_passes.issue(project="lab", view="v", uid=uid)  # a picture's browser
    assert lab.save(headers=headers).status_code == 403 and tool(lab, headers, edits=[AI]).status_code == 403
    revoke()


def test_a_table_a_data_policy_covers(lab, monkeypatch):  # noqa: F811
    open_table(lab)
    mine = token(lab, ADA)
    said(tool(lab, mine, edits=[AI]))
    monkeypatch.setattr(lab.c.app.state.hub.app_access, "protected_nodes", lambda _pid: {"themes"})  # whose rows it shows
    for r in (tool(lab, mine, edits=[{**AI, "revision": 1}]), tool(lab, mine, undo=1), tool(lab, mine, apply=True)):
        assert "PERMISSION" in said(r) and "data policy" in said(r) and "not by an agent" in said(r)
    assert lab.save(headers=mine, base=1).status_code == 403
    ok(lab.save(who=ADA, base=1, note="by hand"))


def test_a_locked_project(lab):  # noqa: F811
    """The setting is its code's, which nobody changes on the hub: shut as it comes, open where it says so."""
    mine = token(lab, ADA)
    assert "only people can" in said(tool(lab, mine, project="locked", edits=[AI]))
    r = lab.c.post("/p/locked/api/tools/write_node", json={"name": "notes", "kind": "python", "source": OPEN}, headers=mine)
    assert "LOCKED" in said(r)
    open_table(lab, "locked")
    assert said(tool(lab, mine, project="locked", edits=[AI]))["revision"] == 1


def test_people_fill_in_a_locked_projects_table_in_its_app(lab):  # noqa: F811
    write(lab.root / "locked", "views/desk/view.json", '{"runtime": "react", "entry": "App.tsx", "edits": ["notes"]}')
    write(lab.root / "locked", "views/desk/App.tsx", "export default () => null;")
    until(lambda: lab.c.get("/p/locked/api/views/desk/tables/notes", headers=ADA).status_code == 200)
    at = "/p/locked/api/views/desk/tables/notes"
    ok(lab.c.post(f"{at}/rows", json={"request_id": "request-1", "edits": [{**AI, "base": 0}]}, headers=ADA))
    ok(lab.c.post(f"{at}/revert", json={"request_id": "request-2", "revision": 1}, headers=ADA))
    ok(lab.c.post(f"{at}/publish", headers=ADA))


# -- the workbench's agent ------------------------------------------------------------------

def test_the_workbenchs_agent_for_an_editor_and_a_viewer(lab):  # noqa: F811
    open_table(lab)
    editor(lab)
    editor(lab, "bob", "viewer")
    ok(lab.give("notes"))  # a viewer who may fill it in by hand still can't through the chat
    ok(lab.c.patch("/api/projects/lab/sharing", json={"viewers": {"chat": True, "run": True}}, headers=ADA))
    agent = lab.c.portal.call(lab.c.app.state.hub.get, "lab").agent
    chat = lambda who: ok_text(lab.c.post("/p/lab/api/agent", json={"message": "label them", "session_id": None}, headers=who))  # noqa: E731

    def ok_text(r):
        assert r.status_code == 200, r.text
        return r.text

    for direct in (True, False):  # by its name, and through `write`
        agent.provider = Scripted()
        args = {"name": "notes", "edits": [AI]}
        agent.provider.calls = [("edit_rows", args) if direct else ("write", {"tool": "edit_rows", "args": args}), ("read_rows", {"name": "notes"})]
        chat(BOB)
        assert [r[1] for r in agent.provider.results] == [True, True] and all("PERMISSION" in r[0] for r in agent.provider.results)
    assert saves(lab) == []
    agent.provider = Scripted()
    agent.provider.calls = [("write", {"tool": "edit_rows", "args": {"name": "notes", "edits": [AI]}})]
    chat(CAT)
    assert [r[1] for r in agent.provider.results] == [False], agent.provider.results
    assert [(s["saved_by"], s["by_agent"]) for s in saves(lab)] == [("cat", "agent")]
    assert not {"read_rows", "edit_rows"} & VIEWER_CHAT_TOOLS and {"read_rows", "edit_rows"} <= {t["name"] for t in TOOLS}


def test_an_older_database_gets_the_columns(tmp_path):
    """Rows saved before agents could are people's."""
    db = SQLiteDatabase(tmp_path / "old.db")
    store = Store(db)
    for t in ("table_rows", "table_saves"):
        db.query(f"alter table {t} drop column by_agent")
    db.query("insert into table_saves (project, node, revision, request_id, request_hash, saved_at) values ('', 'n', 1, 'r', 'h', 1)")
    from exuvia.store import _editable_tables_add_by_agent
    _editable_tables_add_by_agent(db)
    _editable_tables_add_by_agent(db)
    assert db.query("select by_agent from table_saves") == [{"by_agent": None}]
    store.close()
