"""Groups of hub projects (exuvia/groups.py): anyone signed in creates one,
its owner adds people with roles, a group role is also a role on each of its
projects, and its projects inherit its environment variables and secrets.
"""

import io
import json
import os
import tarfile
import uuid

import pytest
from fastapi.testclient import TestClient

from exuvia import envvars
from exuvia.auth import Identity
from exuvia.db import close_shared
from exuvia.groups import open_groups
from exuvia.server import create_hub_app
from exuvia.sharing import open_sharing
from exuvia.users import open_users

ENV_NODE = '''import os

import exuvia


@exuvia.node()
def env():
    print("calling with key", os.environ.get("FRED_API_KEY"), "and", os.environ.get("SHARED_TOKEN"))
    return {"key": os.environ.get("FRED_API_KEY"), "region": os.environ.get("REGION"),
            "shared": os.environ.get("SHARED_TOKEN"), "server": os.environ.get("FROM_SERVER")}
'''


def headers(user, email=None):
    h = {"X-Forwarded-User": user}
    if email:
        h["X-Forwarded-Email"] = email
    return h


ALICE = headers("alice", "alice@example.com")
BOB = headers("bob", "bob@example.com")
CAROL = headers("carol", "carol@example.com")
ROOT = headers("root", "root@example.com")
AS_ADMIN = {**ROOT, "X-Exuvia-Admin": "*"}

PG_URL = os.environ.get("EXUVIA_TEST_POSTGRES_URL", "")
BACKENDS = ["sqlite-local", "sqlite-shared"] + (["postgres"] if PG_URL else [])


@pytest.fixture(autouse=True)
def headers_mode(monkeypatch):
    for name in ("EXUVIA_API_TOKEN", "EXUVIA_BROWSER_AUTH", "EXUVIA_AUTH_USER_HEADER", "EXUVIA_AUTH_EMAIL_HEADER",
                 "EXUVIA_AUTH_TRUSTED_PROXIES", "EXUVIA_DB", "EXUVIA_DB_SCOPE", "EXUVIA_DEFAULT_ACCESS",
                 envvars.KEY_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_ADMINS", "root")
    close_shared()
    yield
    close_shared()


def backend(name, tmp_path, monkeypatch):
    if name == "sqlite-shared":
        monkeypatch.setenv("EXUVIA_DB", f"sqlite:///{(tmp_path / 'shared.db').as_posix()}")
    elif name == "postgres":
        monkeypatch.setenv("EXUVIA_DB", PG_URL)
    if name != "sqlite-local":
        monkeypatch.setenv("EXUVIA_DB_SCOPE", f"t{uuid.uuid4().hex[:8]}/")


@pytest.fixture(params=BACKENDS)
def hub(request, tmp_path, monkeypatch):
    """A hub where people sign in, on each backend, with alice, bob, carol
    and root (an admin) in its user list."""
    backend(request.param, tmp_path, monkeypatch)
    with TestClient(create_hub_app(tmp_path / "hub")) as client:
        for who in (ALICE, BOB, CAROL, ROOT):
            client.get("/api/me", headers=who)
        yield client


def uid(client, who):
    return client.get("/api/me", headers=who).json()["user"]["uid"]


def ids(client, who):
    return [p["id"] for p in client.get("/api/projects", headers=who).json()["projects"]]


def new_group(client, who=ALICE, name="Research"):
    r = client.post("/api/groups", json={"name": name}, headers=who)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def ws_of(client, pid):
    return client.app.state.hub._ctxs[pid].ws


def run_env_node(client, pid, who=ALICE):
    assert client.put(f"/p/{pid}/api/nodes/env", json={"source": ENV_NODE, "kind": "python"}, headers=who).status_code == 200
    done = client.post(f"/p/{pid}/api/nodes/env/run", json={"wait": 60, "force": True}, headers=who).json()
    assert done["ok"], done
    ws = ws_of(client, pid)
    last = ws.store.last_success("env", "")
    log = ws.store.run(done["run_id"])["log"] or ""
    return json.loads((ws.project.root / last["artifact_path"]).read_text(encoding="utf-8")), log


# -- the store -----------------------------------------------------------------------


@pytest.mark.parametrize("name", BACKENDS)
def test_roles_from_the_owner_people_and_email_invites(name, tmp_path, monkeypatch):
    backend(name, tmp_path, monkeypatch)
    users = open_users(tmp_path / "hub.db")
    sharing = open_sharing(tmp_path / "hub.db", users)
    groups = open_groups(tmp_path / "hub.db", users, sharing)
    sharing.groups = groups

    def person(n):
        u = users.sign_in(Identity(user=n, email=f"{n}@example.com", method="headers"))
        return Identity(user=n, email=f"{n}@example.com", method="headers", uid=u.id, role=u.role)

    alice, bob, carol, dave = (person(n) for n in ("alice", "bob", "carol", "dave"))
    gid = groups.create("Research", alice.uid)
    groups.grant(gid, "editor", user_id=bob.uid)
    groups.grant(gid, "viewer", email="Carol@Example.com")  # in the user list: stored as her user
    groups.grant(gid, "viewer", email="erin@example.com")  # not signed in yet: waits for her
    assert [groups.role(gid, p) for p in (alice, bob, carol, dave)] == ["owner", "editor", "viewer", None]
    assert groups.role(gid, None) == "owner"  # the operator
    assert [m["pending"] for m in groups.members(gid)] == [False, False, True]
    erin = users.sign_in(Identity(user="erin", email="erin@example.com", method="headers"))
    assert groups.role(gid, Identity(user="erin", email="erin@example.com", method="headers", uid=erin.id)) == "viewer"

    # Folder-style: the group's roles reach its projects; the owner edits.
    sharing.init_project("p", dave.uid, "private")
    assert sharing.role("p", alice) is None
    groups.set_project_group("p", gid)
    assert [sharing.role("p", x) for x in (alice, bob, carol, dave)] == ["editor", "editor", "viewer", "owner"]

    # A project is in one group at most.
    other = groups.create("Other", dave.uid)
    groups.set_project_group("p", other)
    assert groups.group_of("p", fresh=True)["id"] == other and groups.projects(gid) == []
    assert sharing.role("p", alice) is None

    groups.set_owner(gid, bob.uid)
    assert groups.role(gid, bob) == "owner" and groups.role(gid, alice) == "editor"
    with pytest.raises(ValueError):
        groups.grant(gid, "owner", user_id=carol.uid)
    assert groups.delete(other) == ["p"]
    assert groups.group_of("p", fresh=True) is None and not groups.exists(other)
    users.close()
    close_shared()


# -- the API -------------------------------------------------------------------------


def test_anyone_signed_in_creates_a_group_and_owns_it(hub):
    gid = new_group(hub, BOB)
    got = hub.get(f"/api/groups/{gid}", headers=BOB).json()
    assert got["owner"]["name"] == "bob" and got["you"] == "owner" and got["can_manage"]
    assert [g["id"] for g in hub.get("/api/groups", headers=BOB).json()["groups"]] == [gid]
    # Others don't see it, and can't tell it exists.
    assert hub.get("/api/groups", headers=ALICE).json()["groups"] == []
    assert hub.get(f"/api/groups/{gid}", headers=ALICE).status_code == 404
    # Nor does an admin, until they use their admin access (the admin page does).
    assert hub.get("/api/groups", headers=ROOT).json()["groups"] == []
    assert hub.get(f"/api/groups/{gid}", headers=ROOT).status_code == 404
    assert [g["id"] for g in hub.get("/api/groups", headers=AS_ADMIN).json()["groups"]] == [gid]
    assert hub.get(f"/api/groups/{gid}", headers=AS_ADMIN).json()["you"] == "owner"
    assert hub.post("/api/groups", json={"name": "  "}, headers=BOB).status_code == 400


def test_only_the_owner_manages_people_and_anyone_can_leave(hub):
    gid = new_group(hub)
    bob, carol = uid(hub, BOB), uid(hub, CAROL)
    assert hub.put(f"/api/groups/{gid}/people", json={"user": bob, "role": "editor"}, headers=ALICE).status_code == 200
    assert hub.put(f"/api/groups/{gid}/people", json={"user": carol, "role": "viewer"}, headers=BOB).status_code == 403
    assert hub.patch(f"/api/groups/{gid}", json={"name": "Renamed"}, headers=BOB).status_code == 403
    assert hub.delete(f"/api/groups/{gid}", headers=BOB).status_code == 403
    assert hub.get(f"/api/groups/{gid}", headers=BOB).json()["you"] == "editor"
    assert hub.delete(f"/api/groups/{gid}/people/user:{bob}", headers=BOB).json() == {"ok": True, "left": True}
    assert hub.get(f"/api/groups/{gid}", headers=BOB).status_code == 404
    # Handing it over keeps the old owner on as an editor.
    hub.patch(f"/api/groups/{gid}", json={"owner": carol}, headers=ALICE)
    assert hub.get(f"/api/groups/{gid}", headers=ALICE).json()["you"] == "editor"
    assert hub.get(f"/api/groups/{gid}", headers=CAROL).json()["you"] == "owner"


def test_a_group_role_is_a_role_on_its_projects(hub):
    hub.post("/api/projects", json={"id": "a", "access": "private"}, headers=ALICE)
    gid = new_group(hub)
    hub.put(f"/api/groups/{gid}/people", json={"user": uid(hub, BOB), "role": "viewer"}, headers=ALICE)
    hub.put(f"/api/groups/{gid}/people", json={"user": uid(hub, CAROL), "role": "editor"}, headers=ALICE)
    assert ids(hub, BOB) == [] and hub.get("/p/a/api/project", headers=BOB).status_code == 403
    assert hub.put("/api/projects/a/group", json={"group": gid}, headers=ALICE).status_code == 200

    # The viewer opens it read-only; the editor changes it.
    assert ids(hub, BOB) == ["a"] and hub.get("/p/a/api/project", headers=BOB).status_code == 200
    node = {"source": ENV_NODE, "kind": "python"}
    assert hub.put("/p/a/api/nodes/env", json=node, headers=BOB).status_code == 403
    assert hub.put("/p/a/api/nodes/env", json=node, headers=CAROL).status_code == 200
    listed = {p["id"]: p for p in hub.get("/api/projects", headers=CAROL).json()["projects"]}
    assert listed["a"]["access"] == "editor" and listed["a"]["group"] == {"id": gid, "name": "Research"}
    access = hub.get("/p/a/api/access", headers=BOB).json()
    assert access["role"] == "viewer" and access["group"] == {"id": gid, "name": "Research", "access": "viewer"}

    # A group's owner edits its projects but does not own them: deleting one
    # and its sharing stay with the project's owner.
    bobs = new_group(hub, BOB, "Bob's")
    hub.post("/api/projects", json={"id": "b", "access": "private"}, headers=CAROL)
    hub.put(f"/api/groups/{bobs}/people", json={"user": uid(hub, CAROL), "role": "editor"}, headers=BOB)
    assert hub.put("/api/projects/b/group", json={"group": bobs}, headers=CAROL).status_code == 200
    assert hub.get("/p/b/api/access", headers=BOB).json()["role"] == "editor"
    assert hub.delete("/api/projects/b", headers=BOB).status_code == 403
    assert hub.patch("/api/projects/b/sharing", json={"general": "edit"}, headers=BOB).status_code == 403


def test_adding_a_project_needs_its_owner_and_an_editor_of_the_group(hub):
    hub.post("/api/projects", json={"id": "a", "access": "edit"}, headers=ALICE)  # everyone can edit
    gid = new_group(hub, BOB)
    hub.put(f"/api/groups/{gid}/people", json={"user": uid(hub, CAROL), "role": "viewer"}, headers=BOB)
    # Bob edits the project and owns the group, but the project is Alice's.
    r = hub.put("/api/projects/a/group", json={"group": gid}, headers=BOB)
    assert r.status_code == 403 and "owner of project a" in r.json()["detail"]
    # Alice owns the project but has no role on the group.
    assert hub.put("/api/projects/a/group", json={"group": gid}, headers=ALICE).status_code == 404
    hub.put(f"/api/groups/{gid}/people", json={"user": uid(hub, ALICE), "role": "viewer"}, headers=BOB)
    r = hub.put("/api/projects/a/group", json={"group": gid}, headers=ALICE)
    assert r.status_code == 403 and "editor of group" in r.json()["detail"]
    hub.put(f"/api/groups/{gid}/people", json={"user": uid(hub, ALICE), "role": "editor"}, headers=BOB)
    assert hub.put("/api/projects/a/group", json={"group": gid}, headers=ALICE).json()["group"]["id"] == gid
    assert [p["id"] for p in hub.get(f"/api/groups/{gid}", headers=CAROL).json()["projects"]] == ["a"]

    # Taking it out: the group's editor (Bob) or the project's owner, not a group viewer.
    assert hub.put("/api/projects/a/group", json={"group": None}, headers=CAROL).status_code == 403
    assert hub.put("/api/projects/a/group", json={"group": None}, headers=BOB).json()["group"] is None
    hub.put("/api/projects/a/group", json={"group": gid}, headers=ALICE)
    assert hub.put("/api/projects/a/group", json={"group": None}, headers=ALICE).json()["group"] is None


def test_a_project_is_created_in_a_group_by_an_editor_of_it(hub):
    gid = new_group(hub, BOB)
    hub.put(f"/api/groups/{gid}/people", json={"user": uid(hub, CAROL), "role": "viewer"}, headers=BOB)
    # Nobody else's group, and only an editor of it: the project is not made.
    assert hub.post("/api/projects", json={"id": "a", "group": gid}, headers=ALICE).status_code == 404
    r = hub.post("/api/projects", json={"id": "a", "group": gid}, headers=CAROL)
    assert r.status_code == 403 and "editor of group" in r.json()["detail"]
    assert "a" not in [p["id"] for p in hub.get("/api/projects", headers=BOB).json()["projects"]]
    r = hub.post("/api/projects", json={"id": "a", "access": "private", "group": gid}, headers=BOB)
    assert r.status_code == 200 and r.json()["group"] == {"id": gid, "name": "Research"}
    # The group's viewer opens it through the group.
    assert [p["id"] for p in hub.get(f"/api/groups/{gid}", headers=CAROL).json()["projects"]] == ["a"]
    assert hub.get("/p/a/api/access", headers=CAROL).json()["role"] == "viewer"


def test_group_variables_editors_set_viewers_see_names_and_secrets_stay_hidden(hub):
    gid = new_group(hub)
    hub.put(f"/api/groups/{gid}/people", json={"user": uid(hub, BOB), "role": "viewer"}, headers=ALICE)
    hub.put(f"/api/groups/{gid}/people", json={"user": uid(hub, CAROL), "role": "editor"}, headers=ALICE)
    assert hub.put(f"/api/groups/{gid}/env/SHARED_TOKEN", json={"value": "x" * 8}, headers=BOB).status_code == 403
    r = hub.put(f"/api/groups/{gid}/env/SHARED_TOKEN", json={"value": "  group-secret-777\r\n"}, headers=CAROL)
    assert r.status_code == 200 and r.json()["variables"][0]["value"] is None
    hub.put(f"/api/groups/{gid}/env/REGION", json={"value": "eu-west-1", "secret": False}, headers=CAROL)
    seen = hub.get(f"/api/groups/{gid}", headers=BOB).json()
    assert {v["name"]: v["value"] for v in seen["variables"]} == {"REGION": "eu-west-1", "SHARED_TOKEN": None}
    assert "group-secret-777" not in json.dumps(seen)
    # The same rules as a project's.
    assert hub.put(f"/api/groups/{gid}/env/EXUVIA_X", json={"value": "1"}, headers=CAROL).status_code == 400
    assert hub.put(f"/api/groups/{gid}/env/SHARED_TOKEN", json={"secret": False}, headers=CAROL).status_code == 400
    assert hub.delete(f"/api/groups/{gid}/env/REGION", headers=BOB).status_code == 403
    assert [v["name"] for v in hub.delete(f"/api/groups/{gid}/env/REGION", headers=CAROL).json()["variables"]] == ["SHARED_TOKEN"]


def test_projects_inherit_group_variables_and_their_own_win(hub, monkeypatch):
    monkeypatch.setenv("FROM_SERVER", "server")
    monkeypatch.setenv("REGION", "server-region")
    hub.post("/api/projects", json={"id": "a"}, headers=ALICE)
    gid = new_group(hub)
    hub.put(f"/api/groups/{gid}/env/SHARED_TOKEN", json={"value": "group-secret-777"}, headers=ALICE)
    hub.put(f"/api/groups/{gid}/env/REGION", json={"value": "group-region", "secret": False}, headers=ALICE)
    hub.put(f"/api/groups/{gid}/env/FRED_API_KEY", json={"value": "group-fred-key"}, headers=ALICE)
    hub.put("/p/a/api/env/FRED_API_KEY", json={"value": "project-fred-key"}, headers=ALICE)

    out, _ = run_env_node(hub, "a")
    assert out["shared"] is None and out["region"] == "server-region"  # not in the group yet

    hub.put("/api/projects/a/group", json={"group": gid}, headers=ALICE)
    out, log = run_env_node(hub, "a")
    # The project's own wins, then the group's, then the server's environment.
    assert out == {"key": "project-fred-key", "region": "group-region", "shared": "group-secret-777", "server": "server"}
    assert "group-secret-777" not in log and "project-fred-key" not in log and "calling with key *** and ***" in log

    state = hub.get("/p/a/api/env", headers=ALICE).json()
    assert [v["name"] for v in state["variables"]] == ["FRED_API_KEY"]
    assert state["group"] == {"id": gid, "name": "Research"}
    inherited = {v["name"]: v for v in state["inherited"]}
    assert inherited["FRED_API_KEY"]["overridden"] and not inherited["SHARED_TOKEN"]["overridden"]
    assert inherited["SHARED_TOKEN"]["value"] is None and inherited["REGION"]["value"] == "group-region"
    assert "group-secret-777" not in json.dumps(state) and "group-fred-key" not in json.dumps(state)

    # The agent's list_env says where each comes from.
    listed = hub.post("/p/a/api/tools/list_env", json={}, headers=ALICE).json()
    variables = {v["name"]: v for v in json.loads(listed["text"])["variables"]}
    assert variables["FRED_API_KEY"] == {"name": "FRED_API_KEY", "secret": True, "value": None, "source": "project",
                                         "overrides_group": "Research"}
    assert variables["SHARED_TOKEN"]["source"] == "group" and variables["SHARED_TOKEN"]["group"] == "Research"
    # A request for a variable the group has is answered at once.
    asked = hub.post("/p/a/api/tools/request_secret", json={"name": "SHARED_TOKEN", "reason": "x"}, headers=ALICE).json()
    assert json.loads(asked["text"])["status"] == "set"

    # Out of the group, the next run goes without.
    hub.put("/api/projects/a/group", json={"group": None}, headers=ALICE)
    out, _ = run_env_node(hub, "a")
    assert out["shared"] is None and out["key"] == "project-fred-key"


def test_group_secrets_are_encrypted_with_the_hubs_key(hub, tmp_path):
    gid = new_group(hub)
    hub.put(f"/api/groups/{gid}/env/SHARED_TOKEN", json={"value": "group-secret-777"}, headers=ALICE)
    h = hub.app.state.hub
    stored = h.groups.env_rows(gid)[0]["value"]
    assert stored.startswith("enc:v1:") and "group-secret-777" not in stored
    assert (tmp_path / "hub" / ".exuvia" / "secrets.key").is_file()
    assert h.group_env(gid).rows()[0]["value"] == "group-secret-777"


def test_a_server_key_encrypts_group_secrets_and_rotates(tmp_path, monkeypatch):
    old, new = envvars.new_key(), envvars.new_key()
    monkeypatch.setenv(envvars.KEY_ENV, old)
    with TestClient(create_hub_app(tmp_path / "hub")) as client:
        client.get("/api/me", headers=ALICE)
        gid = new_group(client)
        client.put(f"/api/groups/{gid}/env/SHARED_TOKEN", json={"value": "group-secret-777"}, headers=ALICE)
    assert not (tmp_path / "hub" / ".exuvia" / "secrets.key").exists()
    monkeypatch.setenv(envvars.KEY_ENV, f"{new},{old}")
    with TestClient(create_hub_app(tmp_path / "hub")) as client:
        h = client.app.state.hub
        assert h.groups.env_rows(gid)[0]["value"].startswith(f"enc:v1:{envvars.key_id(new.encode())}:")
        assert h.group_env(gid).rows()[0]["value"] == "group-secret-777"


def test_deleting_projects_and_groups(hub):
    hub.post("/api/projects", json={"id": "a"}, headers=ALICE)
    gid = new_group(hub)
    hub.put("/api/projects/a/group", json={"group": gid}, headers=ALICE)
    hub.delete("/api/projects/a", headers=ALICE)
    hub.post("/api/projects", json={"id": "a"}, headers=BOB)  # the id again, someone else's
    assert hub.get(f"/api/groups/{gid}", headers=ALICE).json()["projects"] == []
    assert hub.get("/p/a/api/env", headers=BOB).json()["group"] is None

    hub.post("/api/projects", json={"id": "b"}, headers=ALICE)
    hub.put("/api/projects/b/group", json={"group": gid}, headers=ALICE)
    assert hub.delete(f"/api/groups/{gid}", headers=ALICE).json() == {"ok": True, "projects": ["b"]}
    assert hub.get("/p/b/api/env", headers=ALICE).json()["group"] is None and "b" in ids(hub, ALICE)


def test_hub_export_and_import_carry_groups_and_the_hubs_key(tmp_path):
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        for who in (ALICE, BOB, ROOT):
            hub.get("/api/me", headers=who)
        hub.post("/api/projects", json={"id": "a", "access": "private"}, headers=ALICE)
        gid = new_group(hub)
        hub.put(f"/api/groups/{gid}/people", json={"user": uid(hub, BOB), "role": "viewer"}, headers=ALICE)
        hub.put(f"/api/groups/{gid}/env/SHARED_TOKEN", json={"value": "group-secret-777"}, headers=ALICE)
        hub.put("/api/projects/a/group", json={"group": gid}, headers=ALICE)
        blob = hub.get("/api/hub/export", headers=ROOT).content
    names = tarfile.open(fileobj=io.BytesIO(blob)).getnames()
    assert ".exuvia/hub.db" in names and ".exuvia/secrets.key" in names
    with TestClient(create_hub_app(tmp_path / "fresh")) as fresh:
        assert fresh.post("/api/hub/import", content=blob, headers=ROOT).status_code == 200
        assert ids(fresh, BOB) == ["a"]
        assert fresh.get(f"/api/groups/{gid}", headers=BOB).json()["you"] == "viewer"
        out, _ = run_env_node(fresh, "a")
        assert out["shared"] == "group-secret-777"


def test_with_a_server_key_the_export_carries_no_key(tmp_path, monkeypatch):
    monkeypatch.setenv(envvars.KEY_ENV, envvars.new_key())
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        hub.get("/api/me", headers=ALICE)
        gid = new_group(hub)
        hub.put(f"/api/groups/{gid}/env/SHARED_TOKEN", json={"value": "group-secret-777"}, headers=ALICE)
        hub.get("/api/me", headers=ROOT)
        blob = hub.get("/api/hub/export", headers=ROOT).content
    names = tarfile.open(fileobj=io.BytesIO(blob)).getnames()
    assert ".exuvia/hub.db" in names and ".exuvia/secrets.key" not in names


def test_a_hub_nobody_signs_in_to_still_shares_variables(tmp_path, monkeypatch):
    monkeypatch.setenv("EXUVIA_AUTH", "token")
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        hub.post("/api/projects", json={"id": "a"})
        gid = new_group(hub, {})
        assert hub.get("/api/groups").json()["people"] is False
        assert hub.put(f"/api/groups/{gid}/people", json={"email": "x@example.com"}).status_code == 400
        hub.put(f"/api/groups/{gid}/env/SHARED_TOKEN", json={"value": "group-secret-777"})
        hub.put("/api/projects/a/group", json={"group": gid})
        out, _ = run_env_node(hub, "a", {})
        assert out["shared"] == "group-secret-777"


def test_exuvia_env_sets_a_groups_variables_over_the_hubs_api(tmp_path, monkeypatch):
    from tests.test_env_cli import cli
    from tests.test_mcp import _serve

    monkeypatch.setenv("EXUVIA_AUTH", "token")
    monkeypatch.setenv("EXUVIA_API_TOKEN", "s3cret")
    url, server, thread = _serve(create_hub_app(tmp_path / "hub"))
    try:
        import httpx

        op = {"Authorization": "Bearer s3cret"}
        httpx.post(f"{url}/api/projects", json={"id": "a"}, headers=op)
        gid = httpx.post(f"{url}/api/groups", json={"name": "Research"}, headers=op).json()["id"]
        httpx.put(f"{url}/api/projects/a/group", json={"group": gid}, headers=op)
        auth = {"EXUVIA_API_TOKEN": "s3cret"}
        out = cli("set", "SHARED_TOKEN", "--url", url, "--group", gid, "--stdin", stdin="group-secret-777", env=auth).stdout
        assert "Every project in the group gets it" in out
        assert "SHARED_TOKEN  secret (hidden)" in cli("list", "--url", url, "--group", gid, env=auth).stdout
        listing = cli("list", "--url", f"{url}/p/a", env=auth).stdout
        assert "SHARED_TOKEN  secret (hidden)  (from group Research)" in listing and "group-secret" not in listing
        assert "--url" in cli("list", "--group", gid, check=False).stderr
        assert "Removed SHARED_TOKEN" in cli("rm", "SHARED_TOKEN", "--url", url, "--group", gid, env=auth).stdout
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def test_a_run_that_cannot_read_the_groups_variables_fails(hub):
    hub.post("/api/projects", json={"id": "a"}, headers=ALICE)
    gid = new_group(hub)
    hub.put("/api/projects/a/group", json={"group": gid}, headers=ALICE)
    node = 'import exuvia\n\n\n@exuvia.node()\ndef n():\n    return {"x": 1}\n'
    assert hub.put("/p/a/api/nodes/n", json={"source": node, "kind": "python"}, headers=ALICE).status_code == 200

    def locked(pid):
        raise RuntimeError("database is locked")

    hub.app.state.hub.inherited_env = locked  # what Hub.get's closure calls
    done = hub.post("/p/a/api/nodes/n/run", json={"wait": 30, "force": True}, headers=ALICE).json()
    ws = ws_of(hub, "a")
    run = ws.store.run(done["run_id"])
    assert run["status"] == "failed" and "database is locked" in run["error"]
    assert not ws._inflight


def test_a_change_made_while_the_groups_are_read_is_not_lost(hub):
    gs = hub.app.state.hub.groups
    hub.post("/api/projects", json={"id": "a"}, headers=ALICE)
    gid = new_group(hub)
    hub.put("/api/projects/a/group", json={"group": gid}, headers=ALICE)
    bob = uid(hub, BOB)
    hub.put(f"/api/groups/{gid}/people", json={"user": bob, "role": "editor"}, headers=ALICE)
    read, armed = gs._q, [True]

    def q(sql, args=()):
        rows = read(sql, args)
        if armed[0] and sql.startswith("select project, group_id from project_group_projects"):
            armed[0] = False
            gs.revoke(gid, f"user:{bob}")  # another request, while this one reads
        return rows

    gs._q = q
    gs.snapshot(fresh=True)
    gs._q = read
    ident = Identity(user="bob", email="bob@example.com", method="headers", uid=bob, role="member")
    assert gs.project_role("a", ident) is None


def test_a_new_project_is_in_no_group_whatever_was_left_under_its_id(hub):
    hub.post("/api/projects", json={"id": "a"}, headers=ALICE)
    gid = new_group(hub)
    hub.put("/api/projects/a/group", json={"group": gid}, headers=ALICE)
    gs = hub.app.state.hub.groups
    forget, gs.forget_project = gs.forget_project, lambda pid: None  # a delete that stopped half way
    assert hub.delete("/api/projects/a", headers=ALICE).status_code == 200
    gs.forget_project = forget
    assert hub.post("/api/projects", json={"id": "a"}, headers=BOB).status_code == 200
    assert gs.group_of("a", fresh=True) is None


# -- the hub's own variables -----------------------------------------------------------


def test_hub_variables_admins_set_everyone_sees_names_and_secrets_stay_hidden(hub):
    r = hub.put("/api/hub/env/SHARED_TOKEN", json={"value": "hub-secret-999"}, headers=ALICE)
    assert r.status_code == 403 and "admin" in r.json()["detail"]
    r = hub.put("/api/hub/env/SHARED_TOKEN", json={"value": "  hub-secret-999\n"}, headers=ROOT)
    assert r.status_code == 200 and r.json()["variables"][0]["value"] is None and r.json()["can_edit"]
    hub.put("/api/hub/env/REGION", json={"value": "hub-region", "secret": False}, headers=ROOT)
    seen = hub.get("/api/hub/env", headers=ALICE).json()
    assert {v["name"]: v["value"] for v in seen["variables"]} == {"REGION": "hub-region", "SHARED_TOKEN": None}
    assert seen["can_edit"] is False and "hub-secret-999" not in json.dumps(seen)
    assert hub.get("/api/projects", headers=ALICE).json()["hub_env"] == {"variables": 2, "can_edit": False}
    assert hub.get("/api/projects", headers=ROOT).json()["hub_env"]["can_edit"] is True
    # Encrypted with the hub's key, with a project's rules.
    stored = {r["name"]: r["value"] for r in hub.app.state.hub.groups.hub_env_rows()}
    assert stored["SHARED_TOKEN"].startswith("enc:v1:") and "hub-secret-999" not in stored["SHARED_TOKEN"]
    assert hub.put("/api/hub/env/EXUVIA_X", json={"value": "1"}, headers=ROOT).status_code == 400
    assert hub.delete("/api/hub/env/REGION", headers=ALICE).status_code == 403
    assert [v["name"] for v in hub.delete("/api/hub/env/REGION", headers=ROOT).json()["variables"]] == ["SHARED_TOKEN"]


def test_projects_inherit_hub_variables_under_their_groups_and_their_own(hub, monkeypatch):
    monkeypatch.setenv("FROM_SERVER", "server")
    hub.post("/api/projects", json={"id": "a"}, headers=ALICE)
    hub.put("/api/hub/env/SHARED_TOKEN", json={"value": "hub-secret-999"}, headers=ROOT)
    hub.put("/api/hub/env/REGION", json={"value": "hub-region", "secret": False}, headers=ROOT)
    hub.put("/api/hub/env/FROM_SERVER", json={"value": "hub-server", "secret": False}, headers=ROOT)
    hub.put("/api/hub/env/FRED_API_KEY", json={"value": "hub-fred-key"}, headers=ROOT)

    # Outside any group: the hub's, over the server's environment.
    out, log = run_env_node(hub, "a")
    assert out == {"key": "hub-fred-key", "region": "hub-region", "shared": "hub-secret-999", "server": "hub-server"}
    assert "hub-secret-999" not in log and "calling with key *** and ***" in log
    state = hub.get("/p/a/api/env", headers=ALICE).json()
    assert state["group"] is None
    assert {v["name"]: (v["source"], v["overridden"]) for v in state["inherited"]} == {
        "FRED_API_KEY": ("hub", False), "FROM_SERVER": ("hub", False), "REGION": ("hub", False),
        "SHARED_TOKEN": ("hub", False)}
    assert "hub-secret-999" not in json.dumps(state) and "hub-fred-key" not in json.dumps(state)

    # The group's wins over the hub's, the project's over both.
    gid = new_group(hub)
    hub.put(f"/api/groups/{gid}/env/REGION", json={"value": "group-region", "secret": False}, headers=ALICE)
    hub.put("/api/projects/a/group", json={"group": gid}, headers=ALICE)
    hub.put("/p/a/api/env/FRED_API_KEY", json={"value": "project-fred-key"}, headers=ALICE)
    out, log = run_env_node(hub, "a")
    assert out == {"key": "project-fred-key", "region": "group-region", "shared": "hub-secret-999", "server": "hub-server"}
    assert "hub-secret-999" not in log and "project-fred-key" not in log
    state = hub.get("/p/a/api/env", headers=ALICE).json()
    inherited = {(v["source"], v["name"]): v["overridden"] for v in state["inherited"]}
    assert inherited[("group", "REGION")] is False and inherited[("hub", "REGION")] is True
    assert inherited[("hub", "FRED_API_KEY")] is True and inherited[("hub", "SHARED_TOKEN")] is False

    # The agent's list_env says where each comes from, and what it replaces.
    listed = hub.post("/p/a/api/tools/list_env", json={}, headers=ALICE).json()
    variables = {v["name"]: v for v in json.loads(listed["text"])["variables"]}
    assert variables["FRED_API_KEY"] == {"name": "FRED_API_KEY", "secret": True, "value": None, "source": "project",
                                         "overrides_hub": True}
    assert variables["REGION"]["source"] == "group" and variables["REGION"]["overrides_hub"] is True
    assert variables["SHARED_TOKEN"]["source"] == "hub" and variables["SHARED_TOKEN"]["value"] is None
    asked = hub.post("/p/a/api/tools/request_secret", json={"name": "SHARED_TOKEN", "reason": "x"}, headers=ALICE).json()
    asked = json.loads(asked["text"])
    assert asked["status"] == "set" and asked["from"] == "hub"

    # Removed, the next run goes without.
    hub.delete("/api/hub/env/SHARED_TOKEN", headers=ROOT)
    out, _ = run_env_node(hub, "a")
    assert out["shared"] is None


def test_restricted_secrets_require_project_grants(hub):
    admin = "/api/admin/resources"
    catalog = "/api/projects/a/resources"
    hub.post("/api/projects", json={"id": "a", "access": "view"}, headers=ALICE)
    body = {"kind": "secret", "name": "SHARED_TOKEN", "value": "only-by-grant"}
    assert hub.post(admin, json=body, headers=ALICE).status_code == 403
    assert hub.get(admin, headers=ALICE).status_code == 403
    assert hub.get(catalog, headers=BOB).status_code == 403
    made = hub.post(admin, json=body, headers=ROOT)
    assert made.status_code == 200 and body["value"] not in made.text
    rid = made.json()[0]["id"]
    assert hub.post(admin, json=body, headers=ROOT).status_code == 400
    assert hub.get(catalog, headers=ALICE).json() == [
        {"kind": "secret", "name": "SHARED_TOKEN", "id": rid, "status": None}]
    request = f"{catalog}/{rid}/request"
    grant = f"{admin}/{rid}/grants/a"
    assert hub.put(request, headers=BOB).status_code == 403
    assert hub.put(request, headers=ALICE).json()[0]["status"] == "pending"
    assert hub.put(grant, headers=ALICE).status_code == 403
    assert hub.get("/p/a/api/env", headers=ALICE).json()["inherited"] == []
    assert hub.delete(f"{admin}/{rid}/requests/a", headers=ROOT).json()[0]["access"] == []
    assert hub.put(request, headers=ALICE).json()[0]["status"] == "pending"
    assert hub.put(grant, headers=ROOT).json()[0]["access"][0]["status"] == "granted"
    assert hub.put(request, headers=ALICE).json()[0]["status"] == "granted"
    assert hub.delete(request, headers=ALICE).json()[0]["status"] == "granted"
    out, log = run_env_node(hub, "a")
    assert out["shared"] == body["value"] and body["value"] not in log
    assert body["value"] not in hub.get("/p/a/api/env", headers=ALICE).text
    assert hub.post("/api/projects/a/fork", json={"id": "copy"}, headers=ALICE).status_code == 200
    assert hub.get("/api/projects/copy/resources", headers=ALICE).json()[0]["status"] is None
    assert hub.get("/p/copy/api/env", headers=ALICE).json()["inherited"] == []
    assert hub.put(f"{admin}/{rid}", json={**body, "value": "replacement"}, headers=ROOT).status_code == 200
    assert ws_of(hub, "a")._run_rows()[0][0]["value"] == "replacement"
    assert hub.delete(grant, headers=ROOT).status_code == 200
    assert not ws_of(hub, "a")._run_rows()[0]
    assert hub.put(grant, headers=ROOT).status_code == 200
    assert hub.delete("/api/projects/a", headers=ALICE).status_code == 200
    assert not hub.get(admin, headers=ROOT).json()[0]["access"]


def test_hub_export_and_import_carry_the_hubs_variables(tmp_path):
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        for who in (ALICE, ROOT):
            hub.get("/api/me", headers=who)
        hub.post("/api/projects", json={"id": "a"}, headers=ALICE)
        hub.put("/api/hub/env/SHARED_TOKEN", json={"value": "hub-secret-999"}, headers=ROOT)
        blob = hub.get("/api/hub/export", headers=ROOT).content
    with TestClient(create_hub_app(tmp_path / "fresh")) as fresh:
        assert fresh.post("/api/hub/import", content=blob, headers=ROOT).status_code == 200
        out, _ = run_env_node(fresh, "a")
        assert out["shared"] == "hub-secret-999"


def test_a_server_key_rotates_the_hubs_secrets(tmp_path, monkeypatch):
    old, new = envvars.new_key(), envvars.new_key()
    monkeypatch.setenv(envvars.KEY_ENV, old)
    with TestClient(create_hub_app(tmp_path / "hub")) as client:
        client.get("/api/me", headers=ROOT)
        client.put("/api/hub/env/SHARED_TOKEN", json={"value": "hub-secret-999"}, headers=ROOT)
    monkeypatch.setenv(envvars.KEY_ENV, f"{new},{old}")
    with TestClient(create_hub_app(tmp_path / "hub")) as client:
        h = client.app.state.hub
        assert h.groups.hub_env_rows()[0]["value"].startswith(f"enc:v1:{envvars.key_id(new.encode())}:")
        assert h.hub_env().rows()[0]["value"] == "hub-secret-999"


def test_on_a_hub_nobody_signs_in_to_the_operator_sets_the_hubs_variables(tmp_path, monkeypatch):
    monkeypatch.setenv("EXUVIA_AUTH", "token")
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        hub.post("/api/projects", json={"id": "a"})
        assert hub.put("/api/hub/env/SHARED_TOKEN", json={"value": "hub-secret-999"}).json()["can_edit"]
        out, _ = run_env_node(hub, "a", {})
        assert out["shared"] == "hub-secret-999"


def test_exuvia_env_sets_the_hubs_variables_over_its_api(tmp_path, monkeypatch):
    from tests.test_env_cli import cli
    from tests.test_mcp import _serve

    monkeypatch.setenv("EXUVIA_AUTH", "token")
    monkeypatch.setenv("EXUVIA_API_TOKEN", "s3cret")
    url, server, thread = _serve(create_hub_app(tmp_path / "hub"))
    try:
        import httpx

        httpx.post(f"{url}/api/projects", json={"id": "a"}, headers={"Authorization": "Bearer s3cret"})
        auth = {"EXUVIA_API_TOKEN": "s3cret"}
        out = cli("set", "SHARED_TOKEN", "--url", url, "--hub", "--stdin", stdin="hub-secret-999", env=auth).stdout
        assert "Every project on the hub gets it" in out
        assert "SHARED_TOKEN  secret (hidden)" in cli("list", "--url", url, "--hub", env=auth).stdout
        listing = cli("list", "--url", f"{url}/p/a", env=auth).stdout
        assert "SHARED_TOKEN  secret (hidden)  (from the hub)" in listing and "hub-secret" not in listing
        assert "--url" in cli("list", "--hub", check=False).stderr
        assert "not both" in cli("list", "--url", url, "--hub", "--group", "x", check=False).stderr
        assert "Removed SHARED_TOKEN" in cli("rm", "SHARED_TOKEN", "--url", url, "--hub", env=auth).stdout
    finally:
        server.should_exit = True
        thread.join(timeout=10)
