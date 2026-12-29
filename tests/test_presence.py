"""Who else is in a project (exuvia/presence.py), and a save that would put
one person's edit over another's (PUT /nodes/{name} with ``base``)."""

import pytest
from fastapi.testclient import TestClient

from exuvia import auth
from exuvia.auth import Identity
from exuvia.db import close_shared
from exuvia.presence import Presence, valid_session
from exuvia.server import create_app, create_hub_app

NODE = '''import exuvia


@exuvia.node()
def nums():
    return {"n": 1}
'''
THEIRS = NODE.replace('"n": 1', '"n": 2')
MINE = NODE.replace('"n": 1', '"n": 3')

ALICE = Identity(user="alice", email="alice@example.com", method="headers", uid="u-alice")
BOB = Identity(user="bob", email="bob@example.com", method="headers", uid="u-bob")


@pytest.fixture
def heard():
    events: list[dict] = []
    return events, Presence(events.append, delay=0)  # each change announced at once


def test_a_session_is_here_while_its_stream_is_open(heard):
    events, p = heard
    with auth.signed_in(ALICE):
        p.join("tab-a")
    with auth.signed_in(BOB):
        p.join("tab-b")
    assert [s["name"] for s in p.sessions()] == ["alice", "bob"]
    assert events[-1] == {"type": "presence", "sessions": p.sessions()}

    with auth.signed_in(BOB):
        assert p.update("tab-b", "nums", True)
    [_, bob] = p.sessions()
    assert (bob["node"], bob["editing"], bob["user"]) == ("nums", True, "u-bob")

    p.leave("tab-b")
    assert [s["session"] for s in p.sessions()] == ["tab-a"]
    assert events[-1]["sessions"] == p.sessions()


def test_a_reconnect_that_overlaps_the_old_stream_keeps_the_session(heard):
    events, p = heard
    with auth.signed_in(ALICE):
        p.join("tab-a")
        p.join("tab-a")  # the new stream opened before the old one was seen to close
    assert len(events) == 1
    p.leave("tab-a")
    assert [s["session"] for s in p.sessions()] == ["tab-a"]
    p.leave("tab-a")
    assert p.sessions() == [] and len(events) == 2


def test_only_whoever_opened_a_session_says_what_it_is_on(heard):
    _, p = heard
    with auth.signed_in(ALICE):
        p.join("tab-a")
    with auth.signed_in(BOB):
        assert not p.update("tab-a", "nums", True)
        assert not p.join("tab-a")  # someone else's id adds nobody
    [s] = p.sessions()
    assert (s["name"], s["node"]) == ("alice", None)
    assert not p.update("nobody-here", "nums", False)


def test_nothing_new_is_not_announced(heard):
    events, p = heard
    p.join("t")
    p.update("t", "nums", False)
    n = len(events)
    p.update("t", "nums", False)
    p.update("t", None, True)  # editing nothing is not editing
    assert p.sessions()[0]["editing"] is False
    assert len(events) == n + 1


def test_session_ids_are_the_pages_own():
    assert valid_session("0b6f2c1e-4d1a-4b8e-9a5e-2f9c3d7a1b00")
    assert not valid_session("")
    assert not valid_session(None)
    assert not valid_session("a" * 65)
    assert not valid_session("../x")


@pytest.fixture
def client(tmp_path):
    root = tmp_path / "p"
    (root / "nodes").mkdir(parents=True)
    (root / "nodes" / "nums.py").write_text(NODE, encoding="utf-8")
    with TestClient(create_app(root)) as c:
        yield c


def test_a_save_from_an_old_copy_is_refused_with_what_is_there_now(client):
    base = client.get("/api/nodes/nums").json()["source_hash"]
    # Someone else saves first; their save answers the hash it saved, their next base.
    saved = client.put("/api/nodes/nums", json={"source": THEIRS, "base": base})
    assert saved.status_code == 200
    assert saved.json()["source_hash"] == client.get("/api/nodes/nums").json()["source_hash"] != base

    r = client.put("/api/nodes/nums", json={"source": MINE, "base": base})
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["conflict"] is True and detail["source"] == THEIRS
    assert detail["source_hash"] == client.get("/api/nodes/nums").json()["source_hash"]
    assert detail["revision"]["hash"] == detail["source_hash"]
    assert client.get("/api/nodes/nums").json()["source"] == THEIRS

    # Saving on top of what is there now, or without a base ("Keep mine"), goes through.
    assert client.put("/api/nodes/nums", json={"source": MINE, "base": detail["source_hash"]}).status_code == 200
    assert client.put("/api/nodes/nums", json={"source": NODE}).status_code == 200
    assert client.get("/api/nodes/nums").json()["source"] == NODE


def test_a_new_node_conflicts_with_one_made_meanwhile(client):
    assert client.put("/api/nodes/fresh", json={"source": NODE.replace("nums", "fresh"), "base": ""}).status_code == 200
    r = client.put("/api/nodes/fresh", json={"source": MINE.replace("nums", "fresh"), "base": ""})
    assert r.status_code == 409


@pytest.mark.parametrize("url, rel, mine, theirs", [
    ("/api/docs/docs/plan.md", "docs/plan.md", "# Plan\n\n- [x] mine\n", "# Plan\n\n- [x] theirs\n"),
    ("/api/docs/plan", "docs/plan.md", "# Plan\n\nmine\n", "# Plan\n\ntheirs\n"),
    ("/api/files/lib/util.py", "lib/util.py", "X = 'mine'\n", "X = 'theirs'\n"),
])
def test_a_document_or_helper_saved_from_an_old_copy_is_refused(client, url, rel, mine, theirs):
    # A new file: an empty base, and its GET answers the hash a save starts from.
    first = client.put(url, json={"source": "start\n", "base": ""})
    assert first.status_code == 200
    base = client.get(url).json()["source_hash"]
    assert first.json()["source_hash"] == base

    saved = client.put(url, json={"source": theirs, "base": base})
    assert saved.status_code == 200 and saved.json()["source_hash"] == client.get(url).json()["source_hash"] != base

    r = client.put(url, json={"source": mine, "base": base})
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["conflict"] is True and detail["source"] == theirs
    assert detail["source_hash"] == client.get(url).json()["source_hash"]
    assert detail["revision"]["hash"] == detail["source_hash"] and detail["revision"]["path"] == rel
    assert rel in detail["message"]
    assert client.get(url).json()["source"] == theirs

    # On top of what is there now, or without a base (as before), it goes through.
    assert client.put(url, json={"source": mine, "base": detail["source_hash"]}).status_code == 200
    assert client.put(url, json={"source": theirs}).status_code == 200
    assert client.get(url).json()["source"] == theirs
    # An edit of a file that was not there conflicts with the one that is.
    assert client.put(url, json={"source": mine, "base": ""}).status_code == 409


def test_a_bad_path_with_a_base_is_still_a_400(client):
    assert client.put("/api/docs/lib/x.py", json={"source": "x", "base": ""}).status_code == 400
    assert client.put("/api/files/nodes/x.py", json={"source": "x", "base": ""}).status_code == 400


def test_presence_needs_an_open_stream(client):
    r = client.post("/api/presence", json={"session": "tab-a", "node": "nums"})
    assert r.status_code == 409
    assert client.post("/api/presence", json={"session": "../x"}).status_code == 400
    # What a tab is on is shown to everyone here: a node's name, never free text.
    assert client.post("/api/presence", json={"session": "tab-a", "node": "Visit evil.example now"}).status_code == 400
    assert client.get("/api/presence").json() == []


@pytest.fixture
def hub(tmp_path, monkeypatch):
    for name in ("EXUVIA_API_TOKEN", "EXUVIA_BROWSER_AUTH", "EXUVIA_AUTH_USER_HEADER", "EXUVIA_AUTH_EMAIL_HEADER",
                 "EXUVIA_AUTH_TRUSTED_PROXIES", "EXUVIA_DB", "EXUVIA_DB_SCOPE", "EXUVIA_DEFAULT_ACCESS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    close_shared()
    with TestClient(create_hub_app(tmp_path / "hub")) as c:
        yield c
    close_shared()


def test_a_viewer_says_where_they_are_but_cannot_save(hub):
    alice, bob = {"X-Forwarded-User": "alice"}, {"X-Forwarded-User": "bob"}
    hub.get("/api/me", headers=bob)
    assert hub.post("/api/projects", json={"id": "a"}, headers=alice).status_code == 200  # bob can view it
    # Not a 403: looking is not changing (a 409 only because no stream is open in this test).
    assert hub.post("/p/a/api/presence", json={"session": "tab-b", "node": "nums"}, headers=bob).status_code == 409
    assert hub.put("/p/a/api/nodes/nums", json={"source": NODE, "base": ""}, headers=bob).status_code == 403


def test_a_stream_opened_with_someone_elses_session_does_not_take_them_away(heard):
    """Session ids are in every presence list. A stream that borrows one is
    not counted (join answers False), so the /events route does not call
    leave when it closes, which would take its owner away."""
    _, p = heard
    with auth.signed_in(ALICE):
        assert p.join("tab-a")
    with auth.signed_in(BOB):
        assert not p.join("tab-a")
    assert [s["name"] for s in p.sessions()] == ["alice"]
    p.leave("tab-a")  # alice's own stream closing: hers was the only one counted
    assert p.sessions() == []


@pytest.mark.parametrize("url", ["/api/nodes/nums", "/api/docs/docs/plan.md", "/api/files/lib/util.py"])
def test_a_save_with_crlf_answers_the_hash_a_get_gives(client, url):
    """A file reads back with \\n for \\r\\n: the hash a save answers (the base
    of the next save) must be that one, or the next save is a false 409."""
    saved = client.put(url, json={"source": NODE.replace("\n", "\r\n")})
    assert saved.status_code == 200
    assert saved.json()["source_hash"] == client.get(url).json()["source_hash"]
    assert client.put(url, json={"source": MINE, "base": saved.json()["source_hash"]}).status_code == 200


@pytest.mark.parametrize("read, write, edit, args, url", [
    ("read_node", "write_node", "edit_node", {"name": "nums"}, "/api/nodes/nums"),
    ("read_doc", "write_doc", "edit_doc", {"path": "docs/plan.md"}, "/api/docs/docs/plan.md"),
    ("read_file", "write_file", "edit_file", {"path": "lib/util.py"}, "/api/files/lib/util.py"),
])
def test_the_agent_does_not_write_over_a_save_made_since_it_read(client, read, write, edit, args, url):
    """A whole-file write by the agent is refused, as a PUT with a stale base
    is, when the file was saved since the agent last read it; an edit (a
    replacement) goes into that save and says so."""
    def tool(name, headers=None, **more):
        body = {**args, **more}
        if name == "write_node":
            body["kind"] = "python"
        return client.post(f"/api/tools/{name}", json=body, headers=headers).json()

    client.put(url, json={"source": NODE})
    assert tool(read)["ok"]
    assert client.put(url, json={"source": THEIRS}).status_code == 200  # a person saves meanwhile

    r = tool(write, source=MINE)
    assert not r["ok"] and "since you last read it" in r["text"] and "Read it again" in r["text"]
    assert client.get(url).json()["source"] == THEIRS

    # An edit is a replacement: it goes into their save, and the agent hears of it.
    r = tool(edit, old_string='"n": 2', new_string='"n": 4')
    assert r["ok"] and "since you last read it" in r["text"]
    assert not tool(write, source=MINE)["ok"]  # it still has not read their save whole

    assert tool(read)["ok"]
    assert tool(write, source=MINE)["ok"] and tool(write, source=NODE)["ok"]  # what it wrote, it has seen
    assert client.get(url).json()["source"] == NODE
    # An edit of the version it read leaves it up to date.
    assert tool(edit, old_string='"n": 1', new_string='"n": 5')["ok"]
    assert tool(write, source=MINE)["ok"]

    # A caller that never read the file replaces it, as before.
    client.put(url, json={"source": THEIRS})
    assert tool(write, headers={"X-Exuvia-Origin": "mcp"}, source=NODE)["ok"]
    assert client.get(url).json()["source"] == NODE


def test_the_agent_does_not_write_over_a_view_file_saved_since_it_read(tmp_path):
    import asyncio

    from exuvia.agent import Agent
    from exuvia.workspace import Workspace

    agent = Agent(Workspace(tmp_path))

    def tool(name, args, reader="chat:a"):
        return asyncio.run(agent.call_tool(name, args, reader=reader))

    app = "export default function App() { return <div>one</div>; }\n"
    assert tool("write_view", {"name": "board", "title": "Board"})[0]
    assert tool("write_view_file", {"name": "board", "path": "App.tsx", "source": app})[0]
    agent.ws.write_view_file("board", "App.tsx", app.replace("one", "theirs"))  # someone else saves
    ok, text, _ = tool("write_view_file", {"name": "board", "path": "App.tsx", "source": app.replace("one", "mine")})
    assert not ok and "views/board/App.tsx not written" in text
    # Another conversation that never read it replaces it; this one reads first.
    assert tool("write_view_file", {"name": "board", "path": "App.tsx", "source": app}, reader="chat:b")[0]
    assert tool("read_view", {"name": "board"})[0]
    assert tool("write_view_file", {"name": "board", "path": "App.tsx", "source": app.replace("one", "mine")})[0]


def test_an_event_stream_cleans_up_when_the_client_goes_mid_send():
    """A client gone while a chunk is being sent leaves the generator at its
    yield: the response still closes it, so the tab leaves presence then,
    not whenever the garbage collector gets to it."""
    import asyncio

    from starlette.requests import ClientDisconnect

    from exuvia.server import _ClosingStream

    done: list[str] = []

    async def gen():
        try:
            yield "data: 1\n\n"
            yield "data: 2\n\n"
        finally:
            done.append("left")

    async def send(message):
        if message["type"] == "http.response.body":
            raise OSError("the client went away")

    async def receive():
        await asyncio.sleep(3600)

    async def respond() -> list[str]:
        stream = gen()  # held, as a traceback's frames hold it in a server
        with pytest.raises(ClientDisconnect):
            await _ClosingStream(stream)({"type": "http", "asgi": {"spec_version": "2.4"}}, receive, send)
        return list(done)  # before the loop's shutdown closes what is left

    assert asyncio.run(respond()) == ["left"]


LINKED = Identity(user=None, email=None, method="link", link="a")


def test_someone_with_a_share_link_sees_who_is_here_but_not_who_they_are(heard):
    _, p = heard
    with auth.signed_in(ALICE):
        p.join("tab-a")
        p.update("tab-a", "nums", True)
    with auth.signed_in(LINKED):
        p.join("tab-l1")
        p.join("tab-l2")
        assert p.by_link()
    with auth.signed_in(ALICE):
        assert not p.by_link()
    everyone = p.sessions()
    assert p.shown(everyone, by_link=False) == everyone  # a signed-in person sees it all
    alice, l1, l2 = p.shown(everyone, by_link=True, own="tab-l1")
    # Others: no name, user id or session id; still here and on their node.
    assert (alice["name"], alice["user"], alice["node"], alice["editing"], alice["link"]) == (None, None, "nums", True, False)
    assert alice["session"] != "tab-a" and l2["session"] != "tab-l2" and l1["session"] == "tab-l1"
    assert valid_session(alice["session"])
    # The same tab keeps the same id from one list to the next.
    assert p.shown(p.sessions(), by_link=True)[0]["session"] == alice["session"]
    # One link visitor can't say what another's tab is on: they never see its id.
    with auth.signed_in(LINKED):
        assert not p.update(l2["session"], "nums", False)


def test_a_share_link_lists_presence_without_names(hub):
    alice = {"X-Forwarded-User": "alice", "X-Forwarded-Email": "alice@example.com"}
    assert hub.post("/api/projects", json={"id": "a"}, headers=alice).status_code == 200
    link = hub.post("/api/projects/a/sharing/links", json={}, headers=alice).json()["token"]
    assert hub.get("/p/a/api/presence", headers=alice).json() == []
    ws = hub.app.state.hub._ctxs["a"].ws
    with auth.signed_in(Identity(user="alice", email="alice@example.com", method="headers", uid="u-alice")):
        ws.presence.join("tab-a")
    [seen] = hub.get("/p/a/api/presence", headers=alice).json()
    assert (seen["session"], seen["name"]) == ("tab-a", "alice")
    [seen] = hub.get("/p/a/api/presence", headers={"X-Exuvia-Link": link}).json()
    assert (seen["name"], seen["user"]) == (None, None) and seen["session"] != "tab-a"
    assert "alice" not in str(seen)


def test_a_tab_not_heard_from_is_taken_off_until_it_is_heard_again(heard):
    """A laptop put to sleep leaves its stream open on the server for up to
    a quarter of an hour. Its tab's heartbeat (POST /presence, the same
    again) stops: after AWAY_S any stream's sweep takes it off the list."""
    import time

    from exuvia import presence as presence_mod

    events, p = heard
    p.join("tab-a")
    p.join("tab-b")
    p.update("tab-a", "nums", False)
    p.sweep()
    assert len(p.sessions()) == 2  # both heard from just now
    n = len(events)
    p._sessions["tab-a"].heard = time.monotonic() - presence_mod.AWAY_S - 1  # asleep
    p._next_away = 0.0
    p.sweep()
    assert [s["session"] for s in p.sessions()] == ["tab-b"]
    assert events[-1]["sessions"] == p.sessions() and len(events) == n + 1
    p.sweep()  # nothing more to take off: not announced again
    assert len(events) == n + 1

    assert p.update("tab-a", "nums", False)  # it wakes: its heartbeat brings it back, as it was
    [a, _] = p.sessions()
    assert (a["session"], a["node"]) == ("tab-a", "nums") and len(events) == n + 2

    p._sessions["tab-a"].heard -= presence_mod.AWAY_S + 1
    p._next_away = 0.0
    p.sweep()
    assert p.join("tab-a")  # a new stream from it (EventSource reconnects) brings it back too
    assert [s["session"] for s in p.sessions()] == ["tab-a", "tab-b"]
    p.leave("tab-a")
    assert [s["session"] for s in p.sessions()] == ["tab-a", "tab-b"]  # its first stream closing: one is left
    p._sessions["tab-a"].heard -= presence_mod.AWAY_S + 1
    p._next_away = 0.0
    p.sweep()
    n = len(events)
    p.leave("tab-a")  # the dead stream's write failing at last: it is gone already, nothing to say
    assert len(events) == n and [s["session"] for s in p.sessions()] == ["tab-b"]
    assert p.join("tab-a") and len(p.sessions()) == 2  # and the id can come again


def test_changes_that_come_together_are_announced_once():
    """A restart reconnects every tab at once: each join sent the whole list
    to every tab, so the work grew with the cube of the tabs. Changes within
    ``delay`` of the first go out as one list."""
    import time

    events: list[dict] = []
    p = Presence(events.append, delay=0.1)
    for i in range(50):
        p.join(f"tab-{i}")
    p.update("tab-3", "nums", False)
    deadline = time.time() + 5
    while not events and time.time() < deadline:
        time.sleep(0.02)
    time.sleep(0.2)
    assert len(events) == 1 and len(events[0]["sessions"]) == 50
    by_id = {s["session"]: s for s in events[0]["sessions"]}
    assert by_id["tab-3"]["node"] == "nums"
    p.leave("tab-0")
    deadline = time.time() + 5
    while len(events) < 2 and time.time() < deadline:
        time.sleep(0.02)
    assert len(events) == 2 and len(events[1]["sessions"]) == 49


def test_an_event_for_every_stream_is_serialized_once(monkeypatch):
    """The bus hands one dict to every open stream: its text is made once."""
    from exuvia import server

    made: list[dict] = []
    sse = server._sse
    monkeypatch.setattr(server, "_sse", lambda e: made.append(e) or sse(e))
    event = {"type": "presence", "sessions": [{"session": "tab-a"}]}
    texts = {server._sse_shared(event) for _ in range(300)}
    assert texts == {sse(event)} and len(made) == 1
    same = {"type": "presence", "sessions": [{"session": "tab-a"}]}  # equal, but another event
    server._sse_shared(same)
    assert len(made) == 2
