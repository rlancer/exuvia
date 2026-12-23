"""App addresses: a hub view as an app at <name>.<EXUVIA_APPS_DOMAIN>
(exuvia/apphosts.py), routed by the Host header."""

import html
import json
import re
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from exuvia.apphosts import AppStore, NameTaken, apps_config, check_name
from exuvia.db import SQLiteDatabase, close_shared
from exuvia.server import create_hub_app

APP_HOST = "board.apps.example.com"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("EXUVIA_API_TOKEN", "EXUVIA_BROWSER_AUTH", "EXUVIA_AUTH", "EXUVIA_AUTH_USER_HEADER",
                 "EXUVIA_AUTH_EMAIL_HEADER", "EXUVIA_AUTH_TRUSTED_PROXIES", "EXUVIA_DB", "EXUVIA_DB_SCOPE",
                 "EXUVIA_DEFAULT_ACCESS", "EXUVIA_ADMINS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("EXUVIA_APPS_DOMAIN", "apps.example.com")
    monkeypatch.setenv("EXUVIA_PUBLIC_URL", "https://exuvia.example.com/")
    close_shared()
    yield
    close_shared()


def fake_ui(tmp_path, monkeypatch) -> None:
    from exuvia import server

    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<!doctype html><html><head><title>workbench</title></head></html>", encoding="utf-8")
    (static / "assets" / "app.js").write_text("/*app*/", encoding="utf-8")
    monkeypatch.setattr(server, "STATIC", static)


def add_view(hub_dir: Path, project: str, view: str) -> None:
    d = hub_dir / project / "views" / view
    d.mkdir(parents=True)
    (d / "view.json").write_text("{}", encoding="utf-8")
    (d / "App.tsx").write_text("export default () => null;\n", encoding="utf-8")


def app_meta(page: str) -> dict:
    m = re.search(r'<meta name="exuvia-app" content="([^"]*)">', page)
    assert m, page
    return json.loads(html.unescape(m.group(1)))


# -- settings and names ----------------------------------------------------------


def test_the_domain_needs_the_hubs_own_address(monkeypatch):
    cfg = apps_config()
    assert cfg is not None and cfg.domain == "apps.example.com" and cfg.hub_url == "https://exuvia.example.com"
    assert cfg.url("board") == "https://board.apps.example.com/"
    monkeypatch.setenv("EXUVIA_PUBLIC_URL", "http://exuvia.example.com:8080")
    assert apps_config().url("board") == "http://board.apps.example.com:8080/"  # the same proxy, the same port
    monkeypatch.setenv("EXUVIA_PUBLIC_URL", "https://exuvia.example.com/")
    monkeypatch.setenv("EXUVIA_APPS_DOMAIN", "*.Apps.Example.com.")
    assert apps_config().domain == "apps.example.com"  # a wildcard as written for the proxy is fine

    monkeypatch.delenv("EXUVIA_PUBLIC_URL")
    with pytest.raises(SystemExit, match="EXUVIA_PUBLIC_URL"):
        apps_config()
    monkeypatch.setenv("EXUVIA_PUBLIC_URL", "https://exuvia.example.com")
    monkeypatch.setenv("EXUVIA_APPS_DOMAIN", "not a domain")
    with pytest.raises(SystemExit, match="domain name"):
        apps_config()
    monkeypatch.delenv("EXUVIA_APPS_DOMAIN")
    assert apps_config() is None


def test_a_host_names_an_app_by_its_first_label():
    cfg = apps_config()
    assert cfg.name_of("board.apps.example.com") == "board"
    assert cfg.name_of("Board.Apps.Example.com:8443") == "board"
    assert cfg.name_of("board.apps.example.com.") == "board"
    assert cfg.name_of("board.apps.example.com.:8443") == "board"  # a trailing dot before the port
    assert cfg.name_of("apps.example.com") is None
    assert cfg.name_of("a.b.apps.example.com") is None  # one level only, as the wildcard certificate
    assert cfg.name_of("exuvia.example.com") is None
    assert cfg.name_of("boardapps.example.com") is None
    assert cfg.name_of("[::1]:7420") is None
    assert cfg.name_of(None) is None


def test_the_hub_can_be_a_sibling_of_its_apps(monkeypatch):
    # The hub at exuvia-dev.example.com, its apps at <name>.example.com (#333).
    monkeypatch.setenv("EXUVIA_PUBLIC_URL", "https://Exuvia-Dev.example.com.")
    monkeypatch.setenv("EXUVIA_APPS_DOMAIN", "example.com")
    cfg = apps_config()
    assert cfg.hub_label == "exuvia-dev" and "exuvia-dev" in cfg.reserved and "www" in cfg.reserved
    assert cfg.name_of("exuvia-dev.example.com:443") is None  # the hub's
    assert cfg.name_of("repo-dash.example.com") == "repo-dash"
    with pytest.raises(ValueError, match="reserved"):
        check_name("Exuvia-Dev", cfg.reserved)
    assert check_name("exuvia-dev") == "exuvia-dev"  # only this hub's label
    # Deeper in the domain, or the domain itself: no app host could be the hub's.
    monkeypatch.setenv("EXUVIA_PUBLIC_URL", "https://hub.eu.example.com")
    assert apps_config().hub_label is None
    monkeypatch.setenv("EXUVIA_PUBLIC_URL", "https://example.com")
    assert apps_config().hub_label is None and apps_config().name_of("example.com") is None


def test_names_are_dns_labels_and_some_are_reserved():
    assert check_name(" Sales-Board ") == "sales-board"
    for bad in ("", "-a", "a-", "a_b", "a.b", "x" * 64):
        with pytest.raises(ValueError, match="can't be an app name"):
            check_name(bad)
    with pytest.raises(ValueError, match="reserved"):
        check_name("www")


def test_the_store_keeps_one_project_per_name(tmp_path):
    store = AppStore(SQLiteDatabase(tmp_path / "hub.db"), owns_db=True)
    assert store.lookup("board") is None  # remembered as missing ...
    store.put("sales", "Board", "vol_board", by="u1")
    assert store.lookup("board").project == "sales"  # ... until a change
    store.put("sales", "board", "other_view")  # the owner points it elsewhere
    assert store.lookup("board").view == "other_view"
    with pytest.raises(NameTaken):
        store.put("ops", "board", "x")
    store.put("sales", "kpis", "kpis")
    assert [r["name"] for r in store.of_project("sales")] == ["board", "kpis"]
    assert store.remove("sales", "kpis") and not store.remove("sales", "kpis")
    store.forget_project("sales")
    assert store.lookup("board") is None and store.of_project("sales") == []
    store.close()


# -- on a hub ----------------------------------------------------------------------


@pytest.fixture
def open_hub(tmp_path, monkeypatch):
    """A hub nobody signs in to, with project sales and its view vol_board."""
    fake_ui(tmp_path, monkeypatch)
    with TestClient(create_hub_app(tmp_path / "hub"), base_url="https://exuvia.example.com") as client:
        assert client.post("/api/projects", json={"id": "sales", "name": "Sales"}).status_code == 200
        client.post("/api/projects", json={"id": "ops"})
        add_view(tmp_path / "hub", "sales", "vol_board")
        add_view(tmp_path / "hub", "sales", "kpis")
        yield client


def on_app(client, path, host=APP_HOST, **kw):
    return client.get(path, headers={"Host": host, **kw.pop("headers", {})}, **kw)


def test_an_app_host_serves_its_view_and_the_projects_api(open_hub):
    hub = open_hub
    assert on_app(hub, "/").status_code == 404  # no such name yet

    r = hub.put("/api/projects/sales/apps/Board", json={"view": "vol_board"})
    assert r.status_code == 200, r.text
    assert r.json()["apps"][0] | {"created_at": 0} == {
        "name": "board", "view": "vol_board", "url": "https://board.apps.example.com/", "created_at": 0, "created_by": None,
    }
    assert r.json()["domain"] == "apps.example.com" and r.json()["can_manage"]

    page = on_app(hub, "/")
    assert page.status_code == 200 and "workbench" in page.text
    assert app_meta(page.text) == {"name": "board", "project": "sales", "view": "vol_board", "hub": "https://exuvia.example.com"}
    assert on_app(hub, "/?p.as_of=2026-01-01").status_code == 200
    # The project's API, the hub's API and the static files work from the app's host ...
    assert on_app(hub, "/p/sales/api/project").json()["name"] == "Sales"
    assert on_app(hub, "/api/projects/sales/apps").json()["apps"][0]["name"] == "board"
    assert on_app(hub, "/assets/app.js").text == "/*app*/"
    assert on_app(hub, "/healthz").status_code == 200
    # ... and nothing else: the workbench and other projects stay on the hub's address.
    for path in ("/p/sales/", "/p/sales/views", "/p/ops/api/project", "/admin", "/anything"):
        assert on_app(hub, path).status_code == 404, path
    # The hub's own address is as it was.
    assert "exuvia-app" not in hub.get("/p/sales/").text and hub.get("/").status_code == 200
    # An unknown name, or another domain, is not an app.
    assert on_app(hub, "/", host="nope.apps.example.com").status_code == 404
    assert on_app(hub, "/", host="board.other.example.com").status_code == 200  # the hub's home


def test_mcp_on_an_app_host_links_to_the_hubs_own_address(open_hub):
    """The workbench is not served on an app's host: the links MCP gives an
    agent there go to the hub's address (EXUVIA_PUBLIC_URL), not the app's."""
    from tests.test_mcp import mcp_call

    hub = open_hub
    assert hub.put("/api/projects/sales/apps/board", json={"view": "vol_board"}).status_code == 200
    asked = mcp_call(hub, "/p/sales/mcp", "request_secret", {"name": "API_KEY", "reason": "x"},
                     headers={"Host": APP_HOST}, token=None)
    assert asked["workbench"] == "https://exuvia.example.com/p/sales/#env=API_KEY"
    assert asked["terminal"] == "exuvia env set API_KEY --url https://exuvia.example.com/p/sales"


def test_names_point_at_existing_views_and_belong_to_one_project(open_hub):
    hub = open_hub
    assert hub.put("/api/projects/sales/apps/board", json={"view": "nope"}).status_code == 404
    assert hub.put("/api/projects/sales/apps/www", json={"view": "kpis"}).status_code == 400
    assert hub.put("/api/projects/sales/apps/board", json={"view": "vol_board"}).status_code == 200
    add_view(Path(hub.app.state.hub.root), "ops", "board")
    taken = hub.put("/api/projects/ops/apps/board", json={"view": "board"})
    assert taken.status_code == 409 and "another project" in taken.json()["detail"]
    # The owner moves the name to another view.
    assert hub.put("/api/projects/sales/apps/board", json={"view": "kpis"}).json()["apps"][0]["view"] == "kpis"
    assert app_meta(on_app(hub, "/").text)["view"] == "kpis"

    assert hub.delete("/api/projects/sales/apps/board").json()["apps"] == []
    assert hub.delete("/api/projects/sales/apps/board").status_code == 404
    assert on_app(hub, "/").status_code == 404

    hub.put("/api/projects/sales/apps/board", json={"view": "vol_board"})
    assert hub.delete("/api/projects/sales").status_code == 200
    assert on_app(hub, "/").status_code == 404
    # A new project under the old id doesn't inherit the name.
    hub.post("/api/projects", json={"id": "sales"})
    assert hub.get("/api/projects/sales/apps").json()["apps"] == []


def test_the_admin_page_lists_every_address(open_hub):
    hub = open_hub
    assert hub.get("/api/admin/apps").json() == {"domain": "apps.example.com", "apps": []}
    hub.put("/api/projects/sales/apps/board", json={"view": "vol_board"})
    hub.put("/api/projects/sales/apps/kpi", json={"view": "kpis"})
    add_view(Path(hub.app.state.hub.root), "ops", "status")
    assert hub.put("/api/projects/ops/apps/ops-status", json={"view": "status"}).status_code == 200
    # A view deleted under its address: the address stays, and shows as missing.
    shutil.rmtree(Path(hub.app.state.hub.root) / "sales" / "views" / "kpis")

    apps = hub.get("/api/admin/apps").json()["apps"]
    assert [(a["name"], a["project"], a["project_name"], a["view"], a["missing"]) for a in apps] == [
        ("board", "sales", "Sales", "vol_board", False),
        ("kpi", "sales", "Sales", "kpis", True),
        ("ops-status", "ops", "ops", "status", False),
    ]
    assert apps[0]["url"] == "https://board.apps.example.com/" and apps[0]["created_by"] is None
    assert apps[0]["created_at"] > 0


def test_only_an_admin_lists_them_and_an_admin_removes_any(tmp_path, monkeypatch):
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_ADMINS", "ada")
    fake_ui(tmp_path, monkeypatch)
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        for u in ("ada", "alice"):
            hub.get("/api/me", headers=who(u))
        hub.post("/api/projects", json={"id": "sales", "access": "private"}, headers=who("alice"))
        add_view(tmp_path / "hub", "sales", "vol_board")
        hub.put("/api/projects/sales/apps/board", json={"view": "vol_board"}, headers=who("alice"))

        assert hub.get("/api/admin/apps", headers=who("alice")).status_code == 403
        [app] = hub.get("/api/admin/apps", headers=who("ada")).json()["apps"]
        assert app["created_by"]["name"] == "alice" and app["project_name"] == "sales"
        assert hub.delete("/api/projects/sales/apps/board", headers=who("ada")).status_code == 403
        as_admin = {**who("ada"), "X-Exuvia-Admin": "*"}  # as the admin page asks
        assert hub.delete("/api/projects/sales/apps/board", headers=as_admin).status_code == 200
        assert hub.get("/api/admin/apps", headers=who("ada")).json()["apps"] == []


def test_without_the_domain_there_are_no_app_hosts(tmp_path, monkeypatch):
    monkeypatch.delenv("EXUVIA_APPS_DOMAIN")
    fake_ui(tmp_path, monkeypatch)
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        hub.post("/api/projects", json={"id": "sales"})
        add_view(tmp_path / "hub", "sales", "vol_board")
        assert hub.get("/api/projects/sales/apps").json() == {"project": "sales", "domain": None, "can_manage": False, "apps": []}
        assert hub.put("/api/projects/sales/apps/board", json={"view": "vol_board"}).status_code == 404
        assert "exuvia-app" not in on_app(hub, "/").text  # just the hub's home
        assert hub.get("/api/admin/apps").json() == {"domain": None, "apps": []}


def test_the_names_travel_in_a_hub_export(tmp_path, monkeypatch):
    fake_ui(tmp_path, monkeypatch)
    with TestClient(create_hub_app(tmp_path / "a")) as a:
        a.post("/api/projects", json={"id": "sales"})
        add_view(tmp_path / "a", "sales", "vol_board")
        a.put("/api/projects/sales/apps/board", json={"view": "vol_board"})
        blob = a.get("/api/hub/export").content
    with TestClient(create_hub_app(tmp_path / "b")) as b:
        assert b.post("/api/hub/import", content=blob).status_code == 200
        assert [x["name"] for x in b.get("/api/projects/sales/apps").json()["apps"]] == ["board"]
        assert app_meta(on_app(b, "/").text)["project"] == "sales"


def test_a_hub_beside_its_apps_keeps_its_own_host(tmp_path, monkeypatch):
    monkeypatch.setenv("EXUVIA_PUBLIC_URL", "https://exuvia-dev.example.com")
    monkeypatch.setenv("EXUVIA_APPS_DOMAIN", "example.com")
    fake_ui(tmp_path, monkeypatch)
    with TestClient(create_hub_app(tmp_path / "hub"), base_url="https://exuvia-dev.example.com") as hub:
        hub.post("/api/projects", json={"id": "sales", "name": "Sales"})
        add_view(tmp_path / "hub", "sales", "vol_board")
        taken = hub.put("/api/projects/sales/apps/exuvia-dev", json={"view": "vol_board"})
        assert taken.status_code == 400 and "reserved" in taken.json()["detail"]
        r = hub.put("/api/projects/sales/apps/repo-dash", json={"view": "vol_board"})
        assert r.status_code == 200 and r.json()["apps"][0]["url"] == "https://repo-dash.example.com/"

        # The hub's host is the hub: its home, the workbench and the project's API.
        assert hub.get("/").status_code == 200
        page = hub.get("/p/sales/")
        assert page.status_code == 200 and "exuvia-app" not in page.text
        assert hub.get("/p/sales/api/project").json()["name"] == "Sales"
        # The app's host opens the view, and links back to the hub's address.
        meta = app_meta(on_app(hub, "/", host="repo-dash.example.com").text)
        assert meta == {"name": "repo-dash", "project": "sales", "view": "vol_board", "hub": "https://exuvia-dev.example.com"}
        assert on_app(hub, "/p/sales/", host="repo-dash.example.com").status_code == 404
        assert on_app(hub, "/", host="other.example.com").status_code == 404  # no such app

    # A name stored for the hub's label before (an import, an older hub) doesn't take its host.
    store = AppStore(SQLiteDatabase(tmp_path / "other.db"), owns_db=True)
    store.put("sales", "exuvia-dev", "vol_board")
    assert store.lookup("exuvia-dev") is not None and apps_config().name_of("exuvia-dev.example.com") is None
    store.close()


# -- signing in on an app's host --------------------------------------------------------


def who(user):
    return {"X-Forwarded-User": user, "X-Forwarded-Email": f"{user}@example.com"}


def test_owners_name_apps_and_access_is_the_projects(tmp_path, monkeypatch):
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    fake_ui(tmp_path, monkeypatch)
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        for u in ("alice", "bob"):
            hub.get("/api/me", headers=who(u))
        hub.post("/api/projects", json={"id": "sales", "access": "private"}, headers=who("alice"))
        add_view(tmp_path / "hub", "sales", "vol_board")
        assert hub.put("/api/projects/sales/apps/board", json={"view": "vol_board"}, headers=who("bob")).status_code == 403
        assert hub.put("/api/projects/sales/apps/board", json={"view": "vol_board"}, headers=who("alice")).status_code == 200
        assert hub.get("/api/projects/sales/apps", headers=who("alice")).json()["can_manage"] is True

        # The app's host lets in who the project's address does.
        assert on_app(hub, "/p/sales/api/project", headers=who("alice")).status_code == 200
        assert on_app(hub, "/p/sales/api/project", headers=who("bob")).status_code == 403
        assert on_app(hub, "/p/sales/api/project").status_code == 401  # the sign-in proxy said nobody

        # A share link opened on the app's host lets bob's browser in there, read-only.
        link = hub.post("/api/projects/sales/sharing/links", json={"name": "board"}, headers=who("alice")).json()
        token = link["token"]
        r = on_app(hub, f"/s/{token}", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/"
        cookie = r.headers["set-cookie"]
        assert "Path=/;" in cookie and "exuvia_link=" in cookie
        assert on_app(hub, f"/s/{token}?app=kpis", follow_redirects=False).headers["location"] == "/?app=kpis"
        assert on_app(hub, f"/s/{token}?app=vol_board", follow_redirects=False).headers["location"] == "/"
        hub.cookies.clear()
        r = hub.get("/p/sales/api/project", headers={"Host": APP_HOST, "Cookie": f"exuvia_link={token}"})
        assert r.status_code == 200

        # A link to another project doesn't open on this app's host.
        hub.post("/api/projects", json={"id": "ops"}, headers=who("alice"))
        other = hub.post("/api/projects/ops/sharing/links", json={}, headers=who("alice")).json()["token"]
        assert on_app(hub, f"/s/{other}", follow_redirects=False).status_code == 404


def test_the_api_token_signs_a_browser_in_on_the_apps_host(tmp_path, monkeypatch):
    monkeypatch.setenv("EXUVIA_API_TOKEN", "s3cret")
    fake_ui(tmp_path, monkeypatch)
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        auth = {"Authorization": "Bearer s3cret"}
        hub.post("/api/projects", json={"id": "sales"}, headers=auth)
        add_view(tmp_path / "hub", "sales", "vol_board")
        hub.put("/api/projects/sales/apps/board", json={"view": "vol_board"}, headers=auth)
        r = on_app(hub, "/?token=s3cret", follow_redirects=False)
        assert r.status_code == 307 and r.headers["location"] == "/"  # back to the app, not /p/sales/
        assert "exuvia_token=s3cret" in r.headers["set-cookie"]
        hub.cookies.clear()
        assert on_app(hub, "/p/sales/api/project").status_code == 401
        assert on_app(hub, "/p/sales/api/project", headers={"Cookie": "exuvia_token=s3cret"}).status_code == 200
