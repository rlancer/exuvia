"""Forking a hub project (Hub.fork, POST /api/projects/{project}/fork): a
copy of its code as a new project, owned by whoever made it, that takes
nothing acting for or revealing more of the original (secrets, group,
sharing, failure webhook, run history) and starts with its schedules paused.
"""

import json
import time

import pytest
from fastapi.testclient import TestClient

from exuvia import envvars
from exuvia.db import close_shared
from exuvia.server import create_hub_app

NUMS = '''import exuvia


@exuvia.node(schedule="0 18 * * 1-5")
def nums():
    """Some numbers."""
    from lib.helpers import base

    return {"n": base()}
'''

DESK = '''import exuvia


@exuvia.node(push=True)
def desk():
    """Pushed from a desktop."""
'''


def headers(user, email=None):
    return {"X-Forwarded-User": user, "X-Forwarded-Email": email or f"{user}@example.com"}


ALICE, BOB, CAROL = headers("alice"), headers("bob"), headers("carol")


def wait_idle(client: TestClient, timeout: float = 120) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not client.get("/api/hub/state").json()["busy"]:
            return
        time.sleep(0.1)
    raise AssertionError("hub stayed busy")


def source_project(client: TestClient, who: dict | None = None, pid: str = "src", access: str | None = None) -> None:
    """A project with a node per kind, a helper, a view, documents, settings and a .env."""
    h = who or {}
    body = {"id": pid, "name": "Sales"} | ({"access": access} if access else {})
    assert client.post("/api/projects", json=body, headers=h).status_code == 200, "create"
    root = client.app.state.hub.root / pid
    (root / "lib").mkdir(exist_ok=True)
    (root / "lib" / "helpers.py").write_text("def base():\n    return 7\n", encoding="utf-8")
    (root / "views" / "board").mkdir(parents=True)
    (root / "views" / "board" / "view.json").write_text(json.dumps({"title": "Board", "reads": ["nums"]}), encoding="utf-8")
    (root / "views" / "board" / "App.tsx").write_text("export default function App() { return null; }\n", encoding="utf-8")
    (root / "README.md").write_text("# Sales\n\nThe sales numbers.\n", encoding="utf-8")
    (root / "docs").mkdir(exist_ok=True)
    (root / "docs" / "plan.md").write_text("# Plan\n", encoding="utf-8")
    (root / ".env").write_text("FRED_API_KEY=from-dotenv\n", encoding="utf-8")
    (root / "notes.txt").write_text("not code\n", encoding="utf-8")
    cfg = json.loads((root / "exuvia.json").read_text(encoding="utf-8"))
    cfg.update(timezone="America/New_York", failure_webhook="https://hooks.example.com/secret",
               schedules={"desk_report": "0 9 * * 1"})
    (root / "exuvia.json").write_text(json.dumps(cfg), encoding="utf-8")
    for name, src in (("nums", NUMS), ("desk", DESK)):
        assert client.put(f"/p/{pid}/api/nodes/{name}", json={"source": src}, headers=h).status_code == 200


@pytest.fixture(params=["sqlite-local", "sqlite-shared"])
def open_hub(request, tmp_path, monkeypatch):
    """A hub nobody signs in to: everyone is the operator. Its records in
    each project's own database, or in one they share (EXUVIA_DB)."""
    for name in ("EXUVIA_API_TOKEN", "EXUVIA_AUTH", "EXUVIA_DB", "EXUVIA_DB_SCOPE", envvars.KEY_ENV):
        monkeypatch.delenv(name, raising=False)
    if request.param == "sqlite-shared":
        monkeypatch.setenv("EXUVIA_DB", f"sqlite:///{(tmp_path / 'shared.db').as_posix()}")
    close_shared()
    with TestClient(create_hub_app(tmp_path / "hub")) as client:
        yield client
    close_shared()


@pytest.fixture
def people_hub(tmp_path, monkeypatch):
    """A hub where alice, bob and carol sign in through a proxy."""
    for name in ("EXUVIA_API_TOKEN", "EXUVIA_BROWSER_AUTH", "EXUVIA_AUTH_USER_HEADER", "EXUVIA_AUTH_EMAIL_HEADER",
                 "EXUVIA_AUTH_TRUSTED_PROXIES", "EXUVIA_DB", "EXUVIA_DB_SCOPE", "EXUVIA_DEFAULT_ACCESS", envvars.KEY_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    close_shared()
    with TestClient(create_hub_app(tmp_path / "hub")) as client:
        for who in (ALICE, BOB, CAROL):
            client.get("/api/me", headers=who)
        yield client
    close_shared()


def test_a_fork_copies_the_code_and_nothing_that_acts_for_the_original(open_hub):
    hub = open_hub
    source_project(hub)
    assert hub.post("/p/src/api/nodes/nums/run", json={"wait": 60}).json()["ok"]
    wait_idle(hub)
    hub.put("/p/src/api/env/REGION", json={"value": "eu", "secret": False})
    hub.put("/p/src/api/env/FRED_API_KEY", json={"value": "s3cret-value", "secret": True})
    hub.post("/api/schedule/tick")  # the original's clocks start

    r = hub.post("/api/projects/src/fork", json={"id": "mine"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["id"] == "mine" and out["name"] == "Copy of Sales"
    assert out["forked_from"]["project"] == "src" and out["forked_from"]["name"] == "Sales"
    assert out["forked_from"]["revision"]
    assert out["needs"] == ["FRED_API_KEY"] and out["paused"] == ["nums"] and out["no_data"] == ["desk"]

    src, dst = hub.app.state.hub.root / "src", hub.app.state.hub.root / "mine"
    for rel in ("nodes/nums.py", "nodes/desk.py", "lib/helpers.py", "views/board/view.json", "views/board/App.tsx",
                "README.md", "docs/plan.md"):
        assert (dst / rel).read_bytes() == (src / rel).read_bytes(), rel
    # Not code: the .env (secrets), other files, and the original's records and outputs.
    assert not (dst / ".env").exists() and not (dst / "notes.txt").exists()
    assert not list((dst / ".exuvia").glob("artifacts/**/*.*"))
    cfg = json.loads((dst / "exuvia.json").read_text(encoding="utf-8"))
    assert "failure_webhook" not in cfg and cfg["name"] == "Copy of Sales"
    assert cfg["timezone"] == "America/New_York" and cfg["schedules"] == {"desk_report": "0 9 * * 1"}
    assert cfg["forked_from"] == out["forked_from"]
    assert "failure_webhook" in json.loads((src / "exuvia.json").read_text(encoding="utf-8"))  # the original keeps it

    # No run history: the node is there to run, not fresh from the original's run.
    snap = hub.get("/p/mine/api/project").json()
    assert {n["name"]: n["state"] for n in snap["nodes"]}["nums"] != "fresh"
    assert hub.get("/p/mine/api/nodes/nums/history").json() == []
    # Its schedule is paused, and runs in the copy work.
    sched = {n["name"]: n for n in hub.get("/p/mine/api/schedule").json()["nodes"]}
    assert sched["nums"]["paused"] is True
    assert hub.post("/p/mine/api/nodes/nums/run", json={"wait": 60}).json()["ok"]
    assert hub.get("/p/src/api/schedule").json()["nodes"][0]["paused"] is False

    # The plain variable comes along; the secret is asked for, never copied.
    env = hub.get("/p/mine/api/env").json()
    assert [(v["name"], v["value"], v["secret"]) for v in env["variables"]] == [("REGION", "eu", False)]
    assert [(q["name"], q["origin"]) for q in env["requests"]] == [("FRED_API_KEY", "fork")]
    assert env["requests"][0]["reason"] == "Sales has it as a secret, and a copy doesn't take secrets"
    ws = hub.app.state.hub._ctxs["mine"].ws
    assert not any(r["name"] == "FRED_API_KEY" for r in ws.store.env_vars())

    # Its history starts with one save, made by the fork.
    revs = hub.get("/p/mine/api/code/revisions").json()
    assert revs and {r["origin"] for r in revs} == {"fork"}
    assert {r["path"] for r in revs} >= {"nodes/nums.py", "lib/helpers.py", "views/board/App.tsx", "exuvia.json"}

    assert [p["id"] for p in hub.get("/api/projects").json()["projects"]] == ["mine", "src"]


def test_fork_checks_its_ids_and_a_name_can_be_given(open_hub):
    hub = open_hub
    source_project(hub)
    assert hub.post("/api/projects/src/fork", json={"id": "src"}).status_code == 409
    assert hub.post("/api/projects/src/fork", json={"id": "../x"}).status_code == 400
    assert hub.post("/api/projects/nope/fork", json={"id": "x"}).status_code == 404
    assert hub.post("/api/projects/src/fork", json={"id": "x", "access": "loud"}).status_code == 400
    assert not (hub.app.state.hub.root / "x").exists()
    r = hub.post("/api/projects/src/fork", json={"id": "trial", "name": "Sales, trial"})
    assert r.json()["name"] == "Sales, trial"
    assert hub.get("/p/trial/api/project").json()["name"] == "Sales, trial"
    # A copy of a copy names the one it came from.
    again = hub.post("/api/projects/trial/fork", json={"id": "trial2"}).json()
    assert again["forked_from"]["project"] == "trial" and again["name"] == "Copy of Sales, trial"


def test_a_viewer_forks_into_a_project_of_their_own(people_hub):
    hub = people_hub
    source_project(hub, ALICE)  # general access: view
    carol = hub.get("/api/me", headers=CAROL).json()["user"]["uid"]
    hub.put("/api/projects/src/sharing/people", json={"user": carol, "role": "editor"}, headers=ALICE)
    assert hub.put("/p/src/api/nodes/nums", json={"source": NUMS}, headers=BOB).status_code == 403

    r = hub.post("/api/projects/src/fork", json={"id": "bobs", "access": "private"}, headers=BOB)
    assert r.status_code == 200, r.text
    bobs = hub.get("/api/projects/bobs/sharing", headers=BOB).json()
    assert bobs["you"] == "owner" and bobs["general"] == "private"
    assert [m for m in bobs["people"] if m.get("user", {}).get("id") == carol] == []
    # Bob can change his copy; the original's people can't open it.
    assert hub.put("/p/bobs/api/nodes/nums", json={"source": NUMS + "\n"}, headers=BOB).status_code == 200
    assert hub.get("/p/bobs/api/project", headers=CAROL).status_code == 403
    assert hub.get("/p/bobs/api/project", headers=ALICE).status_code == 403
    revs = hub.get("/p/bobs/api/code/revisions", headers=BOB).json()
    bob = hub.get("/api/me", headers=BOB).json()["user"]["uid"]
    assert {r["author_user"] for r in revs if r["origin"] == "fork"} == {bob}


def test_only_people_who_can_open_a_project_and_are_signed_in_fork_it(people_hub):
    hub = people_hub
    source_project(hub, ALICE, access="private")
    assert hub.post("/api/projects/src/fork", json={"id": "x"}, headers=BOB).status_code == 403
    link = hub.post("/api/projects/src/sharing/links", json={}, headers=ALICE).json()["url"]
    anon = hub  # no proxy headers: someone with the link
    anon.get(link, follow_redirects=False)
    assert anon.get("/p/src/api/project").status_code == 200
    assert anon.post("/api/projects/src/fork", json={"id": "x"}).status_code in (401, 403)
    assert not (hub.app.state.hub.root / "x").exists()


def test_a_fork_leaves_the_group_and_asks_for_its_variables(people_hub):
    hub = people_hub
    source_project(hub, ALICE)
    gid = hub.post("/api/groups", json={"name": "Research"}, headers=ALICE).json()["id"]
    assert hub.put("/api/projects/src/group", json={"group": gid}, headers=ALICE).status_code == 200
    hub.put(f"/api/groups/{gid}/env/SHARED_TOKEN", json={"value": "group-secret", "secret": True}, headers=ALICE)
    hub.put(f"/api/groups/{gid}/env/WAREHOUSE", json={"value": "wh1", "secret": False}, headers=ALICE)

    out = hub.post("/api/projects/src/fork", json={"id": "bobs"}, headers=BOB).json()
    assert sorted(out["needs"]) == ["SHARED_TOKEN", "WAREHOUSE"] and "group" not in out
    env = hub.get("/p/bobs/api/env", headers=BOB).json()
    assert env["group"] is None and env["inherited"] == []
    assert sorted(q["name"] for q in env["requests"]) == ["SHARED_TOKEN", "WAREHOUSE"]
    reason = {q["name"]: q["reason"] for q in env["requests"]}["SHARED_TOKEN"]
    assert reason == "Sales gets it from the group Research, and a copy doesn't take a group's variables"

    # Into a group needs editor on it, as creating a project there does.
    assert hub.post("/api/projects/src/fork", json={"id": "x", "group": gid}, headers=BOB).status_code == 404
    bob = hub.get("/api/me", headers=BOB).json()["user"]["uid"]
    hub.put(f"/api/groups/{gid}/people", json={"user": bob, "role": "viewer"}, headers=ALICE)
    assert hub.post("/api/projects/src/fork", json={"id": "x", "group": gid}, headers=BOB).status_code == 403
    assert not (hub.app.state.hub.root / "x").exists()
    alices = hub.post("/api/projects/src/fork", json={"id": "alices", "group": gid}, headers=ALICE).json()
    assert alices["group"]["id"] == gid and alices["needs"] == []
    # In the group, its variables are there, and nothing waits for them.
    assert hub.get("/p/alices/api/env", headers=ALICE).json()["requests"] == []
