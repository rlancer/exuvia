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
    return events, Presence(events.append)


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
        p.join("tab-a")  # someone else's id adds nobody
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


def test_presence_needs_an_open_stream(client):
    r = client.post("/api/presence", json={"session": "tab-a", "node": "nums"})
    assert r.status_code == 409
    assert client.post("/api/presence", json={"session": "../x"}).status_code == 400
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


@pytest.mark.parametrize("url", ["/api/docs/docs/plan.md", "/api/files/lib/stats.py"])
def test_a_document_or_helper_save_from_an_old_copy_is_refused(client, url):
    a, b, c = "# Plan\n\nA\n", "# Plan\n\nB\n", "# Plan\n\nC\n"
    if "lib" in url:
        a, b, c = "A = 1\n", "A = 2\n", "A = 3\n"
    # A file that is not there yet: the base is "" (an edit that started from nothing).
    first = client.put(url, json={"source": a, "base": ""})
    assert first.status_code == 200
    base = client.get(url).json()["source_hash"]
    assert first.json()["source_hash"] == base
    assert client.put(url, json={"source": c, "base": ""}).status_code == 409

    # Someone saves meanwhile: a save from the copy read before is refused, and changes nothing.
    assert client.put(url, json={"source": b, "base": base}).status_code == 200
    r = client.put(url, json={"source": c, "base": base})
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["conflict"] is True and detail["source"] == b
    assert detail["source_hash"] == client.get(url).json()["source_hash"]
    assert detail["revision"]["hash"] == detail["source_hash"]
    assert client.get(url).json()["source"] == b

    # On top of what is there now, or with no base at all, it goes through.
    assert client.put(url, json={"source": c, "base": detail["source_hash"]}).status_code == 200
    assert client.put(url, json={"source": a}).status_code == 200
    assert client.get(url).json()["source"] == a


def test_a_document_base_is_checked_by_its_short_name(client):
    client.put("/api/docs/docs/plan.md", json={"source": "# Plan\n"})
    base = client.get("/api/docs/plan").json()["source_hash"]
    client.put("/api/docs/docs/plan.md", json={"source": "# Plan\n\nnew\n"})
    assert client.put("/api/docs/plan", json={"source": "# Mine\n", "base": base}).status_code == 409
    assert client.put("/api/docs/../x.md", json={"source": "x", "base": ""}).status_code in (400, 404)
