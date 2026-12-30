"""EXUVIA_AUTH=headers: a sign-in proxy says who each request is from, and
runs and code revisions record that person."""

import asyncio
import sqlite3

import pytest
from fastapi.testclient import TestClient

from exuvia import admin, auth, server
from exuvia.server import create_app, create_hub_app
from exuvia.workspace import Workspace

NODE = '''import exuvia


@exuvia.node()
def nums():
    return {"n": 1}
'''
ALICE = {"X-Forwarded-User": "alice", "X-Forwarded-Email": "alice@example.com"}
NO_HOST = {"home": None, "actions": [], "account_links": [], "project_ids": "chosen"}  # no app hosts it (test_hosting.py)


@pytest.fixture
def headers_mode(monkeypatch):
    for name in ("EXUVIA_API_TOKEN", "EXUVIA_BROWSER_AUTH", "EXUVIA_AUTH_USER_HEADER",
                 "EXUVIA_AUTH_EMAIL_HEADER", "EXUVIA_AUTH_TRUSTED_PROXIES", "EXUVIA_DB"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("EXUVIA_AUTH", "headers")


def fake_ui(tmp_path, monkeypatch):
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<!doctype html><title>workbench</title>", encoding="utf-8")
    monkeypatch.setattr(server, "STATIC", static)


def test_an_unknown_api_route_is_a_404_not_the_workbench(tmp_path, monkeypatch):
    """With the UI built, `exuvia serve` answers any other path with the
    workbench's page; a path under /api/ stays a 404, as on a hub, so a
    client given a wrong --url (exuvia mirror, env, a script) is told so."""
    for name in ("EXUVIA_API_TOKEN", "EXUVIA_BROWSER_AUTH", "EXUVIA_AUTH", "EXUVIA_DB"):
        monkeypatch.delenv(name, raising=False)
    fake_ui(tmp_path, monkeypatch)
    with TestClient(create_app(tmp_path / "p")) as client:
        for path in ("/api", "/api/nope", "/api/api/code/revisions"):
            r = client.get(path)
            assert r.status_code == 404 and r.json() == {"detail": "not found"}, path
        assert client.get("/nodes/report").text.endswith("<title>workbench</title>")
        assert client.get("/apiary").text.endswith("<title>workbench</title>")


def test_nobody_gets_in_without_the_headers(headers_mode, tmp_path, monkeypatch):
    fake_ui(tmp_path, monkeypatch)
    with TestClient(create_app(tmp_path / "p")) as client:
        r = client.get("/api/project")
        assert r.status_code == 401 and "X-Forwarded-User" in r.json()["detail"]
        assert client.get("/").status_code == 401
        assert client.get("/api/me").status_code == 401
        assert client.get("/healthz").status_code == 200  # liveness stays open

        assert client.get("/api/project", headers=ALICE).status_code == 200
        assert client.get("/", headers=ALICE).text.endswith("<title>workbench</title>")
        me = client.get("/api/me", headers=ALICE).json()
        assert me["auth"] == "headers"
        assert {k: me["user"][k] for k in ("user", "email", "method", "id", "role")} == {
            "user": "alice", "email": "alice@example.com", "method": "headers", "id": "alice", "role": "member",
        }
        assert len(me["user"]["uid"]) == 12  # recorded in the user list (test_users.py)
        # Either header is enough; the email names the person when there is no user name.
        me = client.get("/api/me", headers={"X-Forwarded-Email": "bob@example.com"}).json()["user"]
        assert me["id"] == "bob@example.com" and me["user"] is None
        # Blank or malformed values are not an identity.
        assert client.get("/api/project", headers={"X-Forwarded-User": "  "}).status_code == 401
        assert client.get("/api/project", headers={"X-Forwarded-User": "a" * 300}).status_code == 401


def test_runs_and_revisions_record_who(headers_mode, tmp_path):
    with TestClient(create_app(tmp_path / "p")) as client:
        assert client.put("/api/nodes/nums", json={"source": NODE, "kind": "python"}, headers=ALICE).status_code == 200
        bob = {"X-Forwarded-Email": "bob@example.com"}
        r = client.post("/api/nodes/nums/run", json={"wait": 60}, headers=bob)
        assert r.status_code == 200

        revs = client.get("/api/code/revisions", params={"node": "nums"}, headers=ALICE).json()
        assert [(x["origin"], x["author"]) for x in revs] == [("api", "alice")]
        runs = client.get("/api/nodes/nums/runs", headers=ALICE).json()
        assert [(x["status"], x["started_by"]) for x in runs] == [("success", "bob@example.com")]
        recent = client.get("/api/runs", headers=ALICE).json()
        assert recent[0]["started_by"] == "bob@example.com"


def test_each_person_lists_their_own_conversations(headers_mode, tmp_path):
    with TestClient(create_app(tmp_path / "p")) as client:
        bob = {"X-Forwarded-Email": "bob@example.com"}
        alice_uid = client.get("/api/me", headers=ALICE).json()["user"]["uid"]
        bob_uid = client.get("/api/me", headers=bob).json()["user"]["uid"]
        store = client.app.state.ws.store
        store.save_agent_session("a1", [], [{"type": "user", "text": "alice asks"}], "alice", alice_uid)
        store.save_agent_session("b1", [], [{"type": "user", "text": "bob asks"}], "bob@example.com", bob_uid)
        mine = client.get("/api/agent", headers=ALICE).json()["sessions"]
        assert [(s["id"], s["title"], s["started_by"]) for s in mine] == [("a1", "alice asks", "alice")]
        assert [s["id"] for s in client.get("/api/agent", headers=bob).json()["sessions"]] == ["b1"]


def test_a_hand_edit_names_nobody(headers_mode, tmp_path):
    root = tmp_path / "p"
    (root / "nodes").mkdir(parents=True)
    ws = Workspace(root)
    (root / "nodes" / "nums.py").write_text(NODE, encoding="utf-8")
    with auth.signed_in(auth.Identity("alice", None, "headers")):
        ws.reload()  # no origin claimed: an edit made to the file, not by alice
    assert [(r["origin"], r["author"]) for r in ws.code_revisions("nums")] == [("file", None)]

    ws.store.close()


def test_a_scheduled_run_names_nobody_whoever_ticks(headers_mode, tmp_path):
    root = tmp_path / "p"
    (root / "nodes").mkdir(parents=True)
    (root / "nodes" / "nums.py").write_text(NODE.replace("node()", 'node(schedule="* * * * *")'), encoding="utf-8")
    ws = Workspace(root)
    started: list[str | None] = []

    async def fake_run(targets, **kw):
        started.append(auth.current_id())
        return {}

    ws.run = fake_run

    async def go():
        ws.bus.bind(asyncio.get_running_loop())
        with auth.signed_in(auth.Identity("alice", None, "headers")):  # alice calls /api/schedule/tick
            assert await ws.tick(0) == []  # first sight: starts the clock
            assert await ws.tick(120) == ["nums"]
        await asyncio.sleep(0)  # let the run task start

    asyncio.run(go())
    ws.store.close()
    assert started == [None]


def test_the_api_token_still_lets_agents_in(headers_mode, tmp_path, monkeypatch):
    fake_ui(tmp_path, monkeypatch)
    monkeypatch.setenv("EXUVIA_API_TOKEN", "s3cret")
    with TestClient(create_app(tmp_path / "p")) as client:
        assert client.get("/api/project").status_code == 401
        bearer = {"Authorization": "Bearer s3cret"}
        assert client.get("/api/project", headers=bearer).status_code == 200
        assert client.get("/api/me", headers=bearer).json() == {
            "auth": "headers", "user": None, "tokens": True, "mirrors": False, "agent_mcp": True,
            "host": NO_HOST, "run_identity": {"enabled": False},
        }
        assert client.get("/api/project", headers={"Authorization": "Bearer wrong"}).status_code == 401
        assert client.get("/api/project", headers=ALICE).status_code == 200
        # The token's browser sign-in still works, for someone outside the proxy.
        assert client.get("/?token=s3cret", follow_redirects=False).status_code in (302, 307)
        assert client.get("/api/project").status_code == 200


TABLE = '''import exuvia
import pandas as pd


@exuvia.node()
def nums():
    return pd.DataFrame({"n": [1]})
'''


def view_project(root):
    """A project with a view ``board`` that reads ``nums``, which has run."""
    (root / "views" / "board").mkdir(parents=True)
    (root / "views" / "board" / "view.json").write_text('{"title": "Board", "reads": ["nums"]}', encoding="utf-8")
    (root / "views" / "board" / "App.tsx").write_text("export default function App() { return <p>hi</p>; }\n",
                                                       encoding="utf-8")
    (root / "README.md").write_text("# Board\n", encoding="utf-8")
    return root


def test_a_render_pass_lets_the_browser_read_a_view_and_nothing_else(headers_mode, tmp_path, monkeypatch):
    """#376: behind a sign-in proxy with no API token, the headless browser
    drawing a view gets a pass of its own (mail.render_access), as a hub's
    browser gets a five-minute share link: the view's page and what it
    reads, until the picture is taken or five minutes pass."""
    from exuvia import mail

    fake_ui(tmp_path, monkeypatch)
    (tmp_path / "static" / "assets" / "index.js").write_text("ui()", encoding="utf-8")
    with TestClient(create_app(view_project(tmp_path / "p"))) as client:
        client.put("/api/nodes/nums", json={"source": TABLE, "kind": "python"}, headers=ALICE)
        assert client.post("/api/nodes/nums/run", json={"wait": 60}, headers=ALICE).status_code == 200
        ws = client.app.state.ws
        given, done = mail.render_access(ws)
        [(name, token)] = given.items()
        assert name == "X-Exuvia-Render" and token.startswith("exr_") and len(token) > 40
        other, _ = mail.render_access(ws)
        assert other != given  # one for each picture

        # What the page of the view as an app loads to draw it.
        assert client.get("/?app=board", headers=given).text.endswith("<title>workbench</title>")
        assert client.get("/assets/index.js", headers=given).text == "ui()"
        for path in ("/api/project", "/api/views/board", "/api/views/board/bundle", "/api/views/board/packages", "/api/views/board/data/nums"):
            assert client.get(path, headers=given).status_code == 200, path
        r = client.post("/api/views/board/query", json={"sql": "select n from nums"}, headers=given)
        assert r.status_code == 200 and r.json()["rows"] == [[1]]
        assert client.post("/api/views/board/refresh", json={}, headers=given).status_code == 200
        # A document, for a view's useDoc: read, never written or listed.
        assert client.get("/api/docs/README", headers=given).status_code == 200
        assert client.put("/api/docs/README", json={"source": "x"}, headers=given).status_code == 403
        assert client.get("/api/docs", headers=given).status_code == 403
        assert client.get("/api/docs/../env", headers=given).status_code in (403, 404)
        # As nobody in particular: never the operator, whom nobody signed in would be.
        assert client.get("/api/views/board/data/nums", headers=given).status_code == 200

        # Nothing else: no change, no other read, no agent, no settings (403: the page carries on).
        refused = [
            ("put", "/api/nodes/nums", {"source": NODE, "kind": "python"}),
            ("post", "/api/nodes/nums/run", {}),
            ("post", "/api/views/board/report", {"hash": "x", "phase": "rendered"}),
            ("put", "/api/views/board/files/App.tsx", {"content": "x"}),
            ("post", "/api/agent", {"message": "hi"}),
            ("post", "/api/query", {"sql": "select 1"}),
            ("get", "/api/views/board/files/App.tsx", None),
            ("get", "/api/views/board/log", None),
            ("get", "/api/nodes/nums/data", None),
            ("get", "/api/env", None),
            ("get", "/api/agent", None),
            ("get", "/api/me", None),
            ("get", "/api/config", None),
            ("get", "/workbench", None),
            ("get", "/assets/../api/env", None),
        ]
        for method, path, body in refused:
            r = client.request(method.upper(), path, json=body, headers=given)
            assert r.status_code == 403, (method, path, r.status_code)
            assert r.json()["detail"] == "a render pass only reads a view's page"
        assert client.get("/mcp", headers=given).status_code == 403

        # A pass that is not one changes nothing: not signed in.
        for wrong in ("exr_" + "x" * 43, token[:-1], token + "x", ""):
            assert client.get("/api/project", headers={"X-Exuvia-Render": wrong}).status_code == 401
        # The proxy's sign-in is as it was, beside a pass.
        assert client.put("/api/nodes/nums", json={"source": NODE, "kind": "python"},
                          headers={**ALICE, **given}).status_code == 200

        done()  # the picture is taken
        assert client.get("/api/project", headers=given).status_code == 401
        assert client.get("/api/project", headers=other).status_code == 200

        # Five minutes on, no pass lets anyone in.
        import time as time_mod
        later = time_mod.monotonic() + auth.RENDER_PASS_SECONDS + 1
        monkeypatch.setattr(auth.time, "monotonic", lambda: later)
        assert client.get("/api/project", headers=other).status_code == 401


def test_any_auth_makes_render_passes_and_none_needs_nothing(headers_mode, tmp_path, monkeypatch):
    """A single project with any auth (a sign-in proxy, an API token or both)
    lets the browser in with a pass, never the API token; a server nobody
    signs in to needs nothing (a hub uses its share link: test_node_email.py)."""
    from exuvia import mail

    for mode, token in (("headers", None), ("headers", "s3cret"), ("token", "s3cret")):
        monkeypatch.setenv("EXUVIA_AUTH", mode)
        if token:
            monkeypatch.setenv("EXUVIA_API_TOKEN", token)
        with TestClient(create_app(tmp_path / f"{mode}{token}")) as client:
            assert client.app.state.ws.render_access is not None, (mode, token)
            given, done = mail.render_access(client.app.state.ws)
            assert list(given) == ["X-Exuvia-Render"], (mode, token)
            done()
    # A process that is not the server (`exuvia run`) knows no passes: its token, if it has one.
    from types import SimpleNamespace
    assert mail.render_access(SimpleNamespace())[0] == {"Authorization": "Bearer s3cret"}
    monkeypatch.delenv("EXUVIA_API_TOKEN")
    monkeypatch.setenv("EXUVIA_AUTH", "token")
    with TestClient(create_app(tmp_path / "q")) as client:
        assert client.app.state.ws.render_access is None
        assert mail.render_access(client.app.state.ws)[0] == {}
    passes = auth.RenderPasses()
    given, done = passes.issue(seconds=-1)
    assert not passes.admits(given["X-Exuvia-Render"])  # expired at once
    given, done = passes.issue()
    assert passes.admits(given["X-Exuvia-Render"]) and not passes.admits(None) and not passes.admits("")
    done()
    done()  # twice is fine
    assert not passes.admits(given["X-Exuvia-Render"])


@pytest.mark.parametrize("mode", ["token", "headers"])
def test_with_an_api_token_the_browser_gets_a_pass_not_the_token(mode, headers_mode, tmp_path, monkeypatch):
    """With EXUVIA_API_TOKEN (alone, or beside a sign-in proxy) the headless
    browser gets a pass, not the token: the view's own code runs in that
    browser and would otherwise send the operator's token with each of its
    requests. The pass reads the view's page and its data, as behind a proxy;
    the token works as it did."""
    from exuvia import mail

    monkeypatch.setenv("EXUVIA_AUTH", mode)
    monkeypatch.setenv("EXUVIA_API_TOKEN", "s3cret")
    operator = {"Authorization": "Bearer s3cret"}
    fake_ui(tmp_path, monkeypatch)
    with TestClient(create_app(view_project(tmp_path / "p"))) as client:
        client.put("/api/nodes/nums", json={"source": TABLE, "kind": "python"}, headers=operator)
        assert client.post("/api/nodes/nums/run", json={"wait": 60}, headers=operator).status_code == 200
        given, done = mail.render_access(client.app.state.ws)
        assert list(given) == ["X-Exuvia-Render"] and not any("s3cret" in v for v in given.values())

        # The view's page and what it reads.
        assert client.get("/?app=board", headers=given).text.endswith("<title>workbench</title>")
        for path in ("/api/project", "/api/views/board", "/api/views/board/bundle", "/api/views/board/packages", "/api/views/board/data/nums"):
            assert client.get(path, headers=given).status_code == 200, path
        r = client.post("/api/views/board/query", json={"sql": "select n from nums"}, headers=given)
        assert r.status_code == 200 and r.json()["rows"] == [[1]]
        # Nothing else: no change, no other read (403, as behind a proxy).
        for method, path, body in (("put", "/api/nodes/nums", {"source": NODE, "kind": "python"}),
                                   ("post", "/api/nodes/nums/run", {}),
                                   ("post", "/api/query", {"sql": "select 1"}),
                                   ("get", "/api/env", None),
                                   ("get", "/api/nodes/nums/data", None),
                                   ("get", "/api/views/board/files/App.tsx", None)):
            r = client.request(method.upper(), path, json=body, headers=given)
            assert r.status_code == 403 and r.json()["detail"] == "a render pass only reads a view's page", path

        # No pass, or one that is not one: as before.
        assert client.get("/api/project").status_code == 401
        for wrong in ("exr_" + "x" * 43, given["X-Exuvia-Render"] + "x"):
            assert client.get("/api/project", headers={"X-Exuvia-Render": wrong}).status_code == 401
        # The token works as it did, beside a pass too.
        assert client.get("/api/env", headers=operator).status_code == 200
        assert client.put("/api/nodes/nums", json={"source": TABLE, "kind": "python"},
                          headers={**operator, **given}).status_code == 200

        done()  # the picture is taken
        assert client.get("/api/project", headers=given).status_code == 401


def test_the_token_sign_in_redirects_to_a_path_on_this_host(tmp_path, monkeypatch):
    fake_ui(tmp_path, monkeypatch)
    monkeypatch.setenv("EXUVIA_API_TOKEN", "s3cret")
    with TestClient(create_app(tmp_path / "p")) as client:
        # ``//host/`` in a Location is another site: the redirect keeps one slash.
        for path, to in (("//evil.example/", "/evil.example/"), ("///evil.example", "/evil.example"),
                         ("/%5C%5Cevil.example/", "/%5C%5Cevil.example/"), ("/", "/")):
            r = client.get(f"http://testserver{path}?token=s3cret", follow_redirects=False)
            assert r.status_code in (302, 307) and r.headers["location"] == to, (path, r.headers.get("location"))


def test_custom_header_names(headers_mode, tmp_path, monkeypatch):
    monkeypatch.setenv("EXUVIA_AUTH_USER_HEADER", "Remote-User")
    monkeypatch.setenv("EXUVIA_AUTH_EMAIL_HEADER", "Remote-Email")
    with TestClient(create_app(tmp_path / "p")) as client:
        assert client.get("/api/project", headers=ALICE).status_code == 401
        me = client.get("/api/me", headers={"remote-user": "carol", "remote-email": "c@example.com"}).json()
        assert me["user"]["id"] == "carol" and me["user"]["email"] == "c@example.com"


def _sign_in_messages(client):
    """What a request without the headers is told, from the API (JSON) and
    from a page (HTML)."""
    api = client.get("/api/project")
    page = client.get("/")
    assert api.status_code == 401 and page.status_code == 401
    return api.json()["detail"], page.text


def test_the_sign_in_message_names_each_header(headers_mode, tmp_path, monkeypatch):
    fake_ui(tmp_path, monkeypatch)
    with TestClient(create_app(tmp_path / "p")) as client:
        for text in _sign_in_messages(client):
            assert "expects the X-Forwarded-User or X-Forwarded-Email header from the sign-in proxy" in text


def test_one_header_for_user_and_email_is_named_once(headers_mode, tmp_path, monkeypatch):
    """Behind Cloudflare Access both settings name the same header (#522);
    header names are case-insensitive, so a difference in case is the same
    header too."""
    fake_ui(tmp_path, monkeypatch)
    monkeypatch.setenv("EXUVIA_AUTH_USER_HEADER", "Cf-Access-Authenticated-User-Email")
    monkeypatch.setenv("EXUVIA_AUTH_EMAIL_HEADER", "cf-access-authenticated-user-email")
    with TestClient(create_app(tmp_path / "p")) as client:
        for text in _sign_in_messages(client):
            assert "expects the Cf-Access-Authenticated-User-Email header from the sign-in proxy" in text
            assert text.lower().count("cf-access-authenticated-user-email") == 1
        me = client.get("/api/me", headers={"Cf-Access-Authenticated-User-Email": "dan@example.com"}).json()
        assert me["user"]["id"] == "dan@example.com"
    group = next(g for g in admin.settings("headers") if g["title"] == "Sign-in")
    row = next(i for i in group["items"] if i["env"] == "EXUVIA_AUTH_USER_HEADER")
    assert row["value"] == "Cf-Access-Authenticated-User-Email"


def test_a_missing_email_header_is_not_named(headers_mode, tmp_path, monkeypatch):
    fake_ui(tmp_path, monkeypatch)
    monkeypatch.setattr(auth, "header_auth", lambda: auth.HeaderAuth("Remote-User", "", ()))
    with TestClient(create_app(tmp_path / "p")) as client:
        for text in _sign_in_messages(client):
            assert "expects the Remote-User header from the sign-in proxy" in text
            assert " or " not in text.split("header from")[0] and "None" not in text


def test_the_admin_page_shows_both_identity_headers(headers_mode):
    group = next(g for g in admin.settings("headers") if g["title"] == "Sign-in")
    row = next(i for i in group["items"] if i["env"] == "EXUVIA_AUTH_USER_HEADER")
    assert row["value"] == "X-Forwarded-User / X-Forwarded-Email"


def test_headers_from_an_untrusted_peer_are_ignored(headers_mode, tmp_path, monkeypatch):
    monkeypatch.setenv("EXUVIA_AUTH_TRUSTED_PROXIES", "10.0.0.0/8, 192.168.1.5")
    with TestClient(create_app(tmp_path / "p")) as client:  # its peer is "testclient"
        assert client.get("/api/project", headers=ALICE).status_code == 401
    h = auth.header_auth()
    assert h is not None
    assert h.identify(ALICE, "10.1.2.3") is not None
    assert h.identify(ALICE, "192.168.1.5") is not None
    assert h.identify(ALICE, "192.168.1.6") is None
    assert h.identify(ALICE, None) is None


def test_bad_settings_stop_the_server(headers_mode, tmp_path, monkeypatch):
    monkeypatch.setenv("EXUVIA_AUTH_TRUSTED_PROXIES", "10.0.0.0/33")
    with pytest.raises(SystemExit, match="EXUVIA_AUTH_TRUSTED_PROXIES"):
        create_app(tmp_path / "p")
    monkeypatch.delenv("EXUVIA_AUTH_TRUSTED_PROXIES")
    monkeypatch.setenv("EXUVIA_AUTH", "saml")
    with pytest.raises(SystemExit, match="EXUVIA_AUTH must be one of token, headers"):
        create_app(tmp_path / "p")


def test_me_without_auth(tmp_path, monkeypatch):
    for name in ("EXUVIA_AUTH", "EXUVIA_API_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    with TestClient(create_app(tmp_path / "p")) as client:
        assert client.get("/api/me", headers=ALICE).json() == {
            "auth": "none", "user": None, "tokens": False, "mirrors": False, "agent_mcp": True,
            "host": NO_HOST, "run_identity": {"enabled": False},
        }  # headers not trusted


def test_hub_with_header_auth(headers_mode, tmp_path, monkeypatch):
    fake_ui(tmp_path, monkeypatch)
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        assert hub.get("/api/projects").status_code == 401
        assert hub.get("/").status_code == 401
        assert hub.post("/api/projects", json={"id": "wf"}, headers=ALICE).status_code == 200
        assert hub.get("/p/wf/api/project", headers=ALICE).status_code == 200
        assert hub.get("/p/wf/api/project").status_code == 401
        assert hub.get("/p/nope/", headers=ALICE).status_code == 404  # signed in: a missing project is reported
        assert hub.get("/api/me", headers=ALICE).json()["user"]["id"] == "alice"
        hub.put("/p/wf/api/nodes/nums", json={"source": NODE, "kind": "python"}, headers=ALICE)
        revs = hub.get("/p/wf/api/code/revisions", params={"node": "nums"}, headers=ALICE).json()
        assert revs[0]["author"] == "alice"


def test_a_database_from_before_users_gains_the_columns(tmp_path, monkeypatch):
    monkeypatch.delenv("EXUVIA_DB", raising=False)
    root = tmp_path / "p"
    (root / "nodes").mkdir(parents=True)
    (root / "nodes" / "nums.py").write_text(NODE, encoding="utf-8")
    Workspace(root).store.close()
    con = sqlite3.connect(root / ".exuvia" / "exuvia.db")
    con.execute("alter table code_revisions drop column author")
    con.execute("alter table runs drop column started_by")
    con.execute("drop table exuvia_schema")  # it is older than recorded schema versions too
    con.commit()
    con.close()

    ws = Workspace(root)
    assert [r["author"] for r in ws.code_revisions("nums")] == [None]
    run_id = ws.store.create_run("nums", "b", "manual", started_by="dave")
    assert ws.store.run(run_id)["started_by"] == "dave"
    ws.store.close()


def test_rejected_bearer_401_distinguishes_missing_exv_and_placeholder(headers_mode, tmp_path, monkeypatch):
    """An API/MCP request carrying a rejected Authorization: Bearer token gets
    a diagnostic 401 instead of the generic proxy-header message, without ever
    echoing the token value."""
    monkeypatch.setenv("EXUVIA_PUBLIC_URL", "https://exuvia.dunderquest.com")
    bad_exv = "exv_secret_revoked_value_1234567890"
    placeholder = "AGY_PROXY_PLACEHOLDER_DO_NOT_ECHO"
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        # 1. No auth header: existing sign-in proxy message.
        r = hub.get("/api/projects")
        assert r.status_code == 401
        detail = r.json()["detail"]
        assert "not signed in" in detail and "X-Forwarded-User" in detail

        # 2. Invalid exv_... token on API and MCP routes.
        for path in ("/api/projects", "/mcp"):
            r = hub.get(path, headers={"Authorization": f"Bearer {bad_exv}"})
            assert r.status_code == 401, path
            detail = r.json()["detail"]
            assert "Authorization: Bearer" in detail and "rejected" in detail
            assert "agent token" in detail
            assert "not signed in" not in detail
            assert bad_exv not in detail

        # 3. Non-exv_ placeholder Bearer token (e.g. unswapped Antigravity Network secret).
        for path in ("/api/projects", "/mcp"):
            r = hub.get(path, headers={"Authorization": f"Bearer {placeholder}"})
            assert r.status_code == 401, path
            detail = r.json()["detail"]
            assert "Authorization: Bearer" in detail and "rejected" in detail
            assert "set its Allowed host to exuvia.dunderquest.com." in detail
            assert "proxy-injected secret" in detail
            assert "not signed in" not in detail
            assert placeholder not in detail

        # 4. Without EXUVIA_PUBLIC_URL, falls back to X-Forwarded-Host / Host.
        monkeypatch.delenv("EXUVIA_PUBLIC_URL")
        r = hub.get(
            "/api/projects",
            headers={"Authorization": f"Bearer {placeholder}", "X-Forwarded-Host": "hub.internal.example"},
        )
        assert r.status_code == 401
        detail = r.json()["detail"]
        assert "set its Allowed host to hub.internal.example." in detail and placeholder not in detail


def test_rejected_bearer_401_with_api_token_mode(tmp_path, monkeypatch):
    """Token-only mode (EXUVIA_API_TOKEN without sign-in headers) also returns
    the rejected Bearer diagnostic and Allowed host hint without echoing the token."""
    for name in ("EXUVIA_AUTH", "EXUVIA_PUBLIC_URL", "EXUVIA_DB"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("EXUVIA_API_TOKEN", "real-hub-secret")
    placeholder = "UNSWAPPED_PROXY_TOKEN_XYZ"
    with TestClient(create_app(tmp_path / "p")) as client:
        # No auth header -> existing unauthorized response.
        r = client.get("/api/project")
        assert r.status_code == 401 and r.json() == {"detail": "unauthorized"}

        # Non-exv_ Bearer token -> rejected Bearer + Allowed host hint, never echoes token.
        r = client.get(
            "/api/project",
            headers={"Authorization": f"Bearer {placeholder}", "Host": "exuvia.example.com"},
        )
        assert r.status_code == 401
        detail = r.json()["detail"]
        assert "Authorization: Bearer" in detail and "rejected" in detail
        assert "set its Allowed host to exuvia.example.com." in detail
        assert placeholder not in detail

        # Invalid exv_ token in token-only mode -> rejected Bearer, never echoes token.
        bad_exv = "exv_not_a_server_api_token_123456"
        r = client.get("/api/project", headers={"Authorization": f"Bearer {bad_exv}"})
        assert r.status_code == 401
        detail = r.json()["detail"]
        assert "Authorization: Bearer" in detail and "rejected" in detail
        assert bad_exv not in detail



def test_empty_or_unexpanded_bearer_says_no_token_was_sent(headers_mode, tmp_path, monkeypatch):
    """A client whose config fills the token from an unset environment variable
    (e.g. a committed .mcp.json with ``Bearer ${EXUVIA_API_TOKEN:-}``) sends an
    empty or literal ``${...}`` Bearer: the 401 says no token was sent, rather
    than that a wrong one was."""
    monkeypatch.setenv("EXUVIA_PUBLIC_URL", "https://exuvia.dunderquest.com")
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        for sent, var in (("", "EXUVIA_API_TOKEN"), ("${EXUVIA_API_TOKEN:-}", "EXUVIA_API_TOKEN"),
                          ("${MY_TOKEN}", "MY_TOKEN"), ("$OTHER_TOKEN", "OTHER_TOKEN")):
            for path in ("/api/projects", "/mcp", "/p/wf/mcp"):
                r = hub.get(path, headers={"Authorization": f"Bearer {sent}"})
                assert r.status_code == 401, (sent, path)
                detail = r.json()["detail"]
                assert detail.startswith("No token was sent (Authorization: Bearer was "), detail
                assert f"Is {var} set in this environment?" in detail
                assert "non-exv_" not in detail and "not signed in" not in detail


def test_empty_bearer_with_api_token_mode(tmp_path, monkeypatch):
    for name in ("EXUVIA_AUTH", "EXUVIA_PUBLIC_URL", "EXUVIA_DB"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("EXUVIA_API_TOKEN", "real-hub-secret")
    with TestClient(create_app(tmp_path / "p")) as client:
        r = client.get("/api/project", headers={"Authorization": "Bearer "})
        assert r.status_code == 401
        assert r.json()["detail"].startswith("No token was sent (Authorization: Bearer was empty).")
        r = client.get("/api/project", headers={"Authorization": "Bearer ${EXUVIA_API_TOKEN:-}"})
        assert r.status_code == 401
        assert "unexpanded $EXUVIA_API_TOKEN" in r.json()["detail"]
        # The right token still gets in.
        assert client.get("/api/project", headers={"Authorization": "Bearer real-hub-secret"}).status_code == 200
        assert "it must hold the server's API token." in r.json()["detail"]
