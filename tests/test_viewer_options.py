"""What a project's owner can let its viewers do (sharing.VIEWER_OPTIONS): run
what a view offers, and chat with the agent, which then only reads. Off until
the owner turns them on, and a viewer can ask for either.
"""

import json
import sqlite3
import time
from contextlib import closing
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from exuvia import mail
from exuvia.agent import VIEWER_CHAT_TOOLS
from exuvia.db import close_shared
from exuvia.llm import Turn
from exuvia.server import create_hub_app
from exuvia.sharing import open_sharing
from exuvia.users import open_users

NODES = {
    "src": "import exuvia\n\n\n@exuvia.node()\ndef src():\n    return {'n': 1}\n",
    "shown": "import exuvia\n\n\n@exuvia.node()\ndef shown(src):\n    return {'n': src['n'] + 1}\n",
    "other": "import exuvia\n\n\n@exuvia.node()\ndef other():\n    return {'n': 3}\n",
}


def who(name):
    return {"X-Forwarded-User": name, "X-Forwarded-Email": f"{name}@example.com"}


ALICE, BOB, EVE, DAN = who("alice"), who("bob"), who("eve"), who("dan")


class Scripted:
    """Makes the calls in ``calls``, a round each, then answers; keeps what it was given."""

    label = "scripted"
    project = None

    def __init__(self):
        self.calls, self.system, self.tools, self.results = [], "", [], []

    def add_user(self, history, text):
        history.append({"role": "user", "content": text})

    def add_tool_results(self, history, results):
        self.results += [(r[1], r[2]) for r in results]
        history.append({"role": "tool", "content": "done"})

    async def turn(self, system, tools, history):
        self.system, self.tools = system, [t["name"] for t in tools]
        if self.calls:
            name, args = self.calls.pop(0)
            call = SimpleNamespace(id="c1", name=name, args=args, parse_error=None)
            yield {"type": "turn_end", "turn": Turn(status="tools", calls=[call])}
            return
        yield {"type": "text", "text": "the answer"}
        yield {"type": "turn_end", "turn": Turn(status="end", calls=[])}


@pytest.fixture(autouse=True)
def signed_in_by_headers(monkeypatch):
    for name in ("EXUVIA_API_TOKEN", "EXUVIA_BROWSER_AUTH", "EXUVIA_AUTH_USER_HEADER", "EXUVIA_AUTH_EMAIL_HEADER",
                 "EXUVIA_AUTH_TRUSTED_PROXIES", "EXUVIA_DB", "EXUVIA_DB_SCOPE", "EXUVIA_DEFAULT_ACCESS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_ADMINS", "root")
    close_shared()
    yield
    close_shared()


@pytest.fixture
def hub(tmp_path):
    """Alice's project ``a``, which everyone signed in can view and Bob edits. View ``board`` offers runs, ``plain`` does not."""
    with TestClient(create_hub_app(tmp_path / "hub")) as client:
        for h in (ALICE, BOB, EVE, DAN, who("root")):
            client.get("/api/me", headers=h)
        assert client.post("/api/projects", headers=ALICE, json={"id": "a", "access": "view"}).status_code == 200
        client.put("/api/projects/a/sharing/people", headers=ALICE, json={"email": "bob@example.com", "role": "editor"})
        for name, source in NODES.items():
            r = client.post("/p/a/api/nodes", headers=ALICE, json={"name": name, "lang": "py"})
            assert r.status_code == 200, r.text
            base = r.json().get("source_hash")
            r = client.put(f"/p/a/api/nodes/{name}", headers=ALICE, json={"source": source, "base": base} if base else {"source": source})
            assert r.status_code == 200, r.text
        for name, actions in (("board", ["run"]), ("plain", [])):
            manifest = {"title": name, "runtime": "react", "entry": "App.tsx", "reads": ["shown"], "actions": actions}
            r = client.put(f"/p/a/api/views/{name}", headers=ALICE, json=manifest)
            assert r.status_code == 200, r.text
        yield client


def uid(client, h):
    return client.get("/api/me", headers=h).json()["user"]["uid"]


def allow(client, **options):
    r = client.patch("/api/projects/a/sharing", headers=ALICE, json={"viewers": options})
    assert r.status_code == 200, r.text
    return r.json()


def access(client, h):
    return client.get("/p/a/api/access", headers=h).json()


def run(client, h, view="board", **body):
    return client.post(f"/p/a/api/views/{view}/run", headers=h, json={"wait": 60, **body})


def chat(client, h, message="hello", session=None):
    return client.post("/p/a/api/agent", headers=h, json={"message": message, "session_id": session})


def share_link(client):
    url = client.post("/api/projects/a/sharing/links", headers=ALICE, json={"name": "l"}).json()["url"]
    opened = client.get(url, follow_redirects=False)
    cookie = {"Cookie": "; ".join(f"{k}={v}" for k, v in opened.cookies.items())}
    client.cookies.clear()
    return cookie


def scripted(client):
    agent = client.portal.call(client.app.state.hub.get, "a").agent
    agent.provider = Scripted()
    return agent.provider


def runs_of(client, node):
    return client.get(f"/p/a/api/nodes/{node}/runs", headers=ALICE).json()


# -- off until the owner turns them on --------------------------------------------


def test_both_are_off_and_only_the_owner_turns_them_on(hub):
    provider = scripted(hub)
    assert hub.get("/api/projects/a/sharing", headers=EVE).json()["viewers"] == {"run": False, "chat": False}
    assert access(hub, EVE)["may"] == {"run": False, "chat": False}
    assert access(hub, BOB)["may"] == {"run": True, "chat": True}
    refused = run(hub, EVE)
    assert refused.status_code == 403 and "run what the views offer" in refused.json()["detail"]
    assert chat(hub, EVE).status_code == 403 and provider.tools == []
    for h in (EVE, BOB):
        assert hub.patch("/api/projects/a/sharing", headers=h, json={"viewers": {"run": True}}).status_code == 403

    assert allow(hub, run=True)["viewers"] == {"run": True, "chat": False}  # one left out stays as it is
    assert allow(hub, chat=True)["viewers"] == {"run": True, "chat": True}
    assert access(hub, EVE)["may"] == {"run": True, "chat": True}
    assert allow(hub, run=False)["viewers"] == {"run": False, "chat": True}
    assert run(hub, EVE).status_code == 403


# -- run --------------------------------------------------------------------------


def test_the_audit_log_says_which_option_changed_and_what_was_asked_for(hub):
    allow(hub, run=True)
    assert hub.post("/api/projects/a/sharing/requests", json={"option": "chat"}, headers=EVE).status_code == 201
    entries = hub.get("/api/admin/audit", headers=who("root")).json()["entries"]
    said = {e["action"]: e["detail"] for e in reversed(entries)}
    assert said["share.update"] == {"viewers": {"run": True}} and said["access.request"] == {"option": "chat"}


def test_a_viewer_runs_only_what_a_view_offers(hub):
    allow(hub, run=True)
    r = run(hub, EVE)
    assert r.status_code == 200, r.text
    assert r.json()["ok"] and r.json()["targets"] == ["shown"]
    assert sorted(r.json()["started"]) == ["shown", "src"]  # and what it depends on that is out of date
    # What is fresh does not run again, whatever the request asks for.
    again = run(hub, EVE, force=True, force_upstream=True)
    assert again.status_code == 200 and again.json()["started"] == []
    assert not runs_of(hub, "other")

    assert run(hub, EVE, view="plain").status_code == 403  # its author offers no runs
    assert run(hub, EVE, nodes=["other"]).status_code == 403  # nor one the view does not read
    assert run(hub, EVE, nodes=["src"]).status_code == 403
    assert run(hub, EVE, view="nope").status_code == 404
    # Every other way to run, and to change anything, is an editor's still.
    for method, path, body in (
        ("POST", "/run", {}), ("POST", "/run-stale", {}), ("POST", "/nodes/shown/run", {}), ("POST", "/backfill", {"param": "x"}),
        ("POST", "/cascade", {"nodes": ["src"]}), ("PUT", "/nodes/shown", {"source": ""}), ("PUT", "/views/board", {"title": "x"}),
        ("POST", "/nodes/shown/filter", {"prompt": "x"}), ("POST", "/actions/x", {}), ("PUT", "/env/X", {"value": "1"}),
    ):
        assert hub.request(method, f"/p/a/api{path}", headers=EVE, json=body).status_code == 403, path


def test_a_viewers_run_is_theirs_and_does_not_count_as_a_change(hub):
    allow(hub, run=True)
    assert run(hub, EVE).status_code == 200
    [last] = runs_of(hub, "shown")
    assert last["started_by"] == "eve"
    [mine] = [p for p in hub.get("/api/projects", headers=EVE).json()["projects"] if p["id"] == "a"]
    assert mine["opened_at"] and not mine["edited_at"]


# -- chat -------------------------------------------------------------------------


def test_a_viewers_chat_only_reads(hub):
    provider = scripted(hub)
    allow(hub, chat=True)
    assert chat(hub, EVE).status_code == 200
    assert "write" not in provider.tools and "run_node" not in provider.tools and "write_node" not in provider.tools
    assert "can only view this project" in provider.system
    assert chat(hub, BOB).status_code == 200
    assert "write_node" in provider.tools and "can only view this project" not in provider.system

    before = hub.get("/p/a/api/nodes/shown", headers=ALICE).json()
    provider.calls = [
        ("write_node", {"name": "shown", "source": "x"}), ("run_node", {"name": "shown"}),
        ("write", {"tool": "delete_node", "args": {"name": "shown"}}), ("interact_view", {"name": "board", "steps": []}),
        ("read_data_file", {"path": "data/x.csv"}), ("list_nodes", {}),
    ]
    provider.results = []
    assert chat(hub, EVE).status_code == 200
    *refused, listed = provider.results
    assert len(refused) == 5 and all(error and text.startswith("PERMISSION") for text, error in refused)
    assert not listed[1] and "shown" in listed[0]
    assert hub.get("/p/a/api/nodes/shown", headers=ALICE).json() == before and not runs_of(hub, "shown")


def test_access_lost_while_the_agent_works_stops_its_calls(hub):
    provider = scripted(hub)
    calls = [("list_nodes", {}), ("list_nodes", {})]
    turn = provider.turn

    async def then_closed(system, tools, history):
        if len(provider.results) == 1:  # made private between the two calls
            hub.app.state.hub.sharing.set_general("a", "private")
        async for ev in turn(system, tools, history):
            yield ev

    provider.turn, provider.calls = then_closed, calls
    allow(hub, chat=True)
    assert chat(hub, EVE).status_code == 200
    [first, second] = provider.results
    assert not first[1] and second[1] and "no access" in second[0]


def test_a_viewers_chat_is_their_own(hub):
    scripted(hub)
    allow(hub, chat=True)
    sid = next(json.loads(x[6:])["session_id"] for x in chat(hub, EVE).text.splitlines() if '"session"' in x)
    assert chat(hub, DAN, session=sid).status_code == 404
    assert hub.delete(f"/p/a/api/agent/{sid}", headers=DAN).status_code == 404
    assert hub.delete(f"/p/a/api/agent/{sid}", headers=EVE).status_code == 200


def test_the_viewers_tools_change_nothing():
    from exuvia.agent import READ_TOOLS

    assert VIEWER_CHAT_TOOLS - {"guide", "show", "ask"} <= READ_TOOLS


# -- a view's own chat ------------------------------------------------------------


def ask_in(client, h, view="desk", message="hello", session=None):
    r = client.post("/p/a/api/agent", headers=h, json={
        "message": message, "session_id": session, "view": {"name": view, "params": {}, "context": {"region": "north"}}, "in_view": True,
    })
    assert '"type": "error"' not in r.text, r.text
    return r


def session_of(answer):
    return next(json.loads(x[6:])["session_id"] for x in answer.text.splitlines() if '"session"' in x)


@pytest.fixture
def desk(hub):
    """``hub`` with a view ``desk`` that has a chat of its own."""
    manifest = {"title": "desk", "runtime": "react", "entry": "App.tsx", "reads": ["shown"], "actions": ["ask"]}
    assert hub.put("/p/a/api/views/desk", headers=ALICE, json=manifest).status_code == 200
    return hub


def test_a_views_own_chat_only_reads_for_an_editor_too(desk):
    provider = scripted(desk)
    before = desk.get("/p/a/api/nodes/shown", headers=ALICE).json()
    for h in (BOB, ALICE):  # an editor, the owner
        provider.results = []
        provider.calls = [
            ("write_node", {"name": "shown", "source": "x"}), ("write", {"tool": "delete_node", "args": {"name": "shown"}}),
            ("run_node", {"name": "shown"}), ("request_env", {"name": "X", "value": "1", "reason": "r"}),
            ("read_data_file", {"path": "data/x.csv"}), ("ask", {"question": "q", "options": ["a", "b"]}), ("list_nodes", {}),
        ]
        assert ask_in(desk, h).status_code == 200
        *refused, listed = provider.results
        assert len(refused) == 6 and all(error and text.startswith("PERMISSION") for text, error in refused)
        assert not listed[1]
        assert {"write", "write_node", "run_node", "ask"}.isdisjoint(provider.tools) and "show" in provider.tools
        assert 'inside a view' in provider.system and '"desk"' in provider.system
    assert desk.get("/p/a/api/nodes/shown", headers=ALICE).json() == before and not runs_of(desk, "shown")
    # A view is no figure to show in an answer.
    provider.calls, provider.results = [("show", {"view": "board"})], []
    ask_in(desk, BOB)
    assert provider.results[0][1] and "INVALID_INPUT" in provider.results[0][0]


def test_a_views_own_chat_reaches_no_mcp_server(desk):
    provider = scripted(desk)
    agent = desk.portal.call(desk.app.state.hub.get, "a").agent
    opened = []

    async def toolbox():
        opened.append(1)

    agent._toolbox = toolbox
    assert provider and ask_in(desk, BOB).status_code == 200 and not opened
    assert chat(desk, BOB).status_code == 200 and opened


def test_a_views_own_chat_is_for_views_that_offer_it_and_people_who_may_chat(desk):
    scripted(desk)
    assert ask_in(desk, EVE).status_code == 403  # the owner has not let viewers chat
    allow(desk, chat=True)
    assert ask_in(desk, EVE).status_code == 200
    r = ask_in(desk, EVE, view="plain")
    assert r.status_code == 403 and '"ask"' in r.json()["detail"]
    assert ask_in(desk, EVE, view="nope").status_code == 404
    assert ask_in(desk, share_link(desk)).status_code == 403


def test_a_view_can_not_go_on_with_a_conversation_from_outside_it(desk):
    """What was said in the workbench may hold what the person's own MCP servers answered."""
    scripted(desk)
    outside = session_of(chat(desk, BOB))
    assert ask_in(desk, BOB, session=outside).status_code == 409
    mine = session_of(ask_in(desk, BOB))
    assert ask_in(desk, BOB, session=mine).status_code == 200
    assert ask_in(desk, EVE, session=mine).status_code in (403, 404)
    assert chat(desk, BOB, session=mine).status_code == 200  # the person may, in the workbench
    assert ask_in(desk, BOB, session=mine).status_code == 409


# -- not by a link ----------------------------------------------------------------


def test_a_share_link_gives_neither(hub):
    scripted(hub)
    allow(hub, run=True, chat=True)
    link = share_link(hub)
    assert access(hub, link)["may"] == {"run": False, "chat": False}
    assert run(hub, link).status_code == 403 and chat(hub, link).status_code == 403
    # Nor to someone signed in who sees the project by the link alone.
    hub.patch("/api/projects/a/sharing", headers=ALICE, json={"general": "private"})
    both = {**DAN, **link}
    assert access(hub, both)["role"] == "viewer" and access(hub, both)["may"] == {"run": False, "chat": False}
    assert run(hub, both).status_code == 403 and chat(hub, both).status_code == 403
    r = hub.post("/api/projects/a/sharing/requests", headers=DAN, json={"option": "run"})
    assert r.status_code == 400 and "view access" in r.json()["detail"]


# -- asking for them --------------------------------------------------------------


def test_a_viewer_asks_and_turning_it_on_answers_everyone(hub, monkeypatch):
    sent = []
    monkeypatch.setattr(mail, "enabled", lambda: True)
    monkeypatch.setattr(mail, "send", lambda to, subject, body, what, **kw: sent.append((to, subject, body)) or True)
    url = "/api/projects/a/sharing/requests"
    r = hub.post(url, headers=EVE, json={"option": "run", "message": "for the weekly numbers"})
    assert r.status_code == 201 and r.json()["requested_options"] == ["run"]
    assert sent[0][0] == ["alice@example.com"] and "run what the views offer" in sent[0][2] and "weekly numbers" in sent[0][2]
    hub.post(url, headers=EVE, json={"option": "run"})  # asking again tells nobody again
    assert len(sent) == 1
    hub.post(url, headers=EVE, json={"option": "chat"})  # one does not replace the other
    hub.post(url, headers=DAN, json={"option": "run"})
    # Nor does either replace a request for a role.
    assert hub.post(url, headers=EVE, json={"role": "editor"}).status_code == 201
    mine = access(hub, EVE)
    assert mine["requested_options"] == ["run", "chat"] and mine["requested"]["role"] == "editor"
    assert hub.post(url, headers=EVE, json={"option": "fly"}).status_code == 400
    assert hub.post(url, headers=BOB, json={"option": "run"}).status_code == 400  # an editor can already

    asked = hub.get("/api/projects/a/sharing", headers=ALICE).json()["option_requests"]
    assert [(a["user"]["name"], a["option"]) for a in asked] == [("eve", "run"), ("eve", "chat"), ("dan", "run")]
    assert "option_requests" not in hub.get("/api/projects/a/sharing", headers=EVE).json()
    [listed] = [p for p in hub.get("/api/projects", headers=ALICE).json()["projects"] if p["id"] == "a"]
    assert listed["requests"] == 4

    sent.clear()
    left = allow(hub, run=True)["option_requests"]
    assert [(a["user"]["name"], a["option"]) for a in left] == [("eve", "chat")]
    assert sorted(to for to, _, _ in sent) == ["dan@example.com", "eve@example.com"]
    assert all("can now run what the views offer" in body for _, _, body in sent)
    assert access(hub, DAN)["may"]["run"]


def test_a_request_is_dismissed_by_the_owner_or_withdrawn(hub):
    url = "/api/projects/a/sharing/requests"
    eve = uid(hub, EVE)
    for option in ("run", "chat"):
        hub.post(url, headers=EVE, json={"option": option})
    assert hub.delete(f"{url}/{eve}?option=run", headers=DAN).status_code == 403
    r = hub.delete(f"{url}/{eve}?option=run", headers=ALICE)
    assert [a["option"] for a in r.json()["option_requests"]] == ["chat"] and r.json()["viewers"]["run"] is False
    assert hub.delete(f"{url}/{eve}?option=chat", headers=EVE).status_code == 200
    assert hub.delete(f"{url}/{eve}?option=chat", headers=EVE).status_code == 404
    # Made an editor, they have what they asked for.
    hub.post(url, headers=EVE, json={"option": "run"})
    r = hub.put("/api/projects/a/sharing/people", headers=ALICE, json={"user": eve, "role": "editor"})
    assert r.json()["option_requests"] == []


# -- the rules' tables ------------------------------------------------------------


def test_a_hub_made_before_the_options_gets_them(tmp_path):
    path = tmp_path / "hub.db"
    users = open_users(path)
    sh = open_sharing(path, users)
    sh.init_project("p", None, "view")
    users.close()
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("drop table project_viewer_options")
        con.execute("drop table project_option_requests")
    users = open_users(path)
    sh = open_sharing(path, users)
    assert sh.describe("p")["viewers"] == {"run": False, "chat": False}
    sh.set_viewer_option("p", "chat", True, now=time.time())
    assert sh.describe("p") == {"owner": None, "general": "view", "default": False, "viewers": {"run": False, "chat": True}}
    sh.forget("p")
    assert sh.describe("p")["viewers"] == {"run": False, "chat": False}
    users.close()
