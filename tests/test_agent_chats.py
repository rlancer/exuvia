"""A conversation with the agent belongs to whoever started it (agent.Starter)."""

import asyncio
import json
import socket
import threading
import time

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

from exuvia import auth
from exuvia.agent import Starter
from exuvia.auth import Identity
from exuvia.db import close_shared
from exuvia.llm import Turn
from exuvia.server import create_app, create_hub_app


def who(name):
    return {"X-Forwarded-User": name, "X-Forwarded-Email": f"{name}@example.com"}


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


ALICE, BOB, EVE = who("alice"), who("bob"), who("eve")


class Scripted:
    """Answers every message with the same text, after ``gate`` when there is one."""

    label = "scripted"
    project = None

    def __init__(self):
        self.gate = None
        self.asked = []

    def add_user(self, history, text):
        history.append({"role": "user", "content": text})

    async def turn(self, system, tools, history):
        self.asked.append(json.dumps(history))
        yield {"type": "text", "text": "the answer"}
        if self.gate is not None:
            await self.gate.wait()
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
def shared(tmp_path):
    """A hub with Alice's project: Bob edits it, Eve may look, and ``link`` is the headers of someone with a share link alone."""
    app = create_hub_app(tmp_path / "hub")
    with TestClient(app) as client:
        for h in (ALICE, BOB, EVE, who("root")):
            client.get("/api/me", headers=h)
        assert client.post("/api/projects", headers=ALICE, json={"id": "a", "access": "view"}).status_code == 200
        r = client.put("/api/projects/a/sharing/people", headers=ALICE, json={"email": "bob@example.com", "role": "editor"})
        assert r.status_code == 200
        url = client.post("/api/projects/a/sharing/links", headers=ALICE, json={"name": "l"}).json()["url"]
        opened = client.get("/s/" + url.rsplit("/s/", 1)[1], follow_redirects=False)
        link = {"Cookie": "; ".join(f"{k}={v}" for k, v in opened.cookies.items())}
        client.cookies.clear()
        assert client.get("/p/a/api/access", headers=link).json()["role"] == "viewer"
        agent = client.portal.call(app.state.hub.get, "a").agent
        agent.provider = Scripted()
        yield client, link, agent


def ask(client, headers, message, session=None):
    r = client.post("/p/a/api/agent", headers=headers, json={"message": message, "session_id": session})
    assert r.status_code == 200
    return next(json.loads(line[6:])["session_id"] for line in r.text.splitlines() if '"session"' in line)


def test_a_conversation_is_its_starters_alone(shared):
    client, link, agent = shared
    sid = ask(client, ALICE, "a private question")
    url = f"/p/a/api/agent/{sid}"
    mine = client.get(url, headers=ALICE).json()["events"]
    assert [e["type"] for e in mine] == ["user", "text"]

    nothing = {"session_id": sid, "running": False, "events": []}
    for h in (BOB, EVE, link, who("root")):
        assert client.get(url, headers=h).json() == nothing
    # An editor, who may use the agent, cannot go on with it: the model would repeat what was said.
    asked = len(agent.provider.asked)
    assert client.post("/p/a/api/agent", headers=BOB, json={"message": "repeat it", "session_id": sid}).status_code == 404
    assert client.post(url + "/cancel", headers=BOB).status_code == 404
    assert client.delete(url, headers=BOB).status_code == 404
    assert len(agent.provider.asked) == asked

    # As after a restart: known only from the database.
    for kept in (agent.sessions, agent.transcripts, agent._starters):
        kept.clear()
    assert client.get(url, headers=BOB).json() == nothing
    assert client.get(url, headers=ALICE).json()["events"] == mine
    assert ask(client, ALICE, "and then?", sid) == sid
    assert client.delete(url, headers=ALICE).status_code == 200
    assert client.get(url, headers=ALICE).json()["events"] == []


def test_the_first_turn_is_private_while_it_runs(shared):
    """A new conversation is saved only as its first turn ends: until then its starter is known from memory."""
    client, link, agent = shared
    uid = client.get("/api/me", headers=ALICE).json()["user"]["uid"]

    async def start():
        agent.provider.gate = asyncio.Event()  # never set: the turn runs until it is stopped
        with auth.signed_in(Identity("alice", "alice@example.com", "headers", uid=uid)):
            agent.start("s1", "a private question", None)

    client.portal.call(start)
    url = "/p/a/api/agent/s1"
    assert client.get(url, headers=ALICE).json()["running"] is True
    for h in (BOB, EVE, link):
        assert client.get(url, headers=h).json() == {"session_id": "s1", "running": False, "events": []}
    assert client.post(url + "/cancel", headers=BOB).status_code == 404
    assert client.post(url + "/cancel", headers=ALICE).json() == {"ok": True}


def test_live_updates_carry_only_your_own_conversations(shared):
    """Over a real server: every stream is open while Alice asks, and hears the project's other news."""
    client, link, agent = shared
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(create_hub_app(client.app.state.hub.root), host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    heard = {}

    async def go():
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=30) as http:
            deadline = time.monotonic() + 30
            while not server.started and time.monotonic() < deadline:
                await asyncio.sleep(0.05)
            await http.get("/p/a/api/project", headers=ALICE)  # loads it
            ctx = await asyncio.wrap_future(
                asyncio.run_coroutine_threadsafe(server.config.app.state.hub.get("a"), server.servers[0].get_loop())
            )
            ctx.agent.provider = Scripted()
            open_, all_open = [], asyncio.Event()

            async def listen(name, headers):
                heard[name] = []
                async with http.stream("GET", "/p/a/api/events", headers=headers) as r:
                    async for line in r.aiter_lines():
                        if not line.startswith("data: "):
                            continue
                        e = json.loads(line[6:])
                        heard[name].append(e)
                        if e["type"] == "hello":
                            open_.append(name)
                            if len(open_) == 4:
                                all_open.set()
                        if e["type"] == "log" and e["text"] == "last":
                            return

            people = {"alice": ALICE, "bob": BOB, "eve": EVE, "link": link}
            listening = [asyncio.create_task(listen(n, h)) for n, h in people.items()]
            await asyncio.wait_for(all_open.wait(), 20)
            r = await http.post("/p/a/api/agent", headers=ALICE, json={"message": "a private question"})
            assert r.status_code == 200 and "the answer" in r.text
            ctx.ws.bus.publish({"type": "log", "text": "last"})
            await asyncio.wait_for(asyncio.gather(*listening), 20)

    try:
        asyncio.run(go())
    finally:
        server.should_exit = True
        thread.join(10)
    chats = {n: [e for e in es if e["type"] in ("agent", "agent_event")] for n, es in heard.items()}
    assert [e["event"]["type"] for e in chats["alice"] if e["type"] == "agent_event"] == ["session", "text", "done", "done"]
    assert all("starter" not in e for e in chats["alice"])  # for the server, not the page
    assert chats["bob"] == chats["eve"] == chats["link"] == []


def test_who_a_conversation_is_for():
    by_id, by_name, nobody = Starter("u1", "alice"), Starter(None, "alice"), Starter(None, None)
    alice = Identity("alice", None, "headers", uid="u1")
    assert by_id.is_for(alice) and not by_id.is_for(Identity("alice", None, "headers", uid="u2"))
    assert not by_name.is_for(alice)  # as in the list: a server with a user list goes by id
    assert by_name.is_for(Identity("alice", None, "headers")) and not by_name.is_for(Identity("bob", None, "headers"))
    link = Identity(None, None, "link", link="a")
    for s in (by_id, by_name, nobody):
        assert s.is_for(None)  # nobody signs in here
        assert not s.is_for(link)
    assert not nobody.is_for(alice) and not nobody.is_for(Identity("", None, "headers"))


def test_with_nobody_signed_in_every_conversation_opens(tmp_path, monkeypatch):
    monkeypatch.delenv("EXUVIA_AUTH")
    with TestClient(create_app(tmp_path / "p")) as client:
        client.app.state.ws.store.save_agent_session("s1", [], [{"type": "user", "text": "hi"}], "alice", "u1")
        assert client.get("/api/agent/s1").json()["events"] == [{"type": "user", "text": "hi"}]
