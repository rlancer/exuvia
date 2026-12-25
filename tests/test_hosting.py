"""Settings for a hub another app hosts (hosting.py): sharing and people's
own tokens off, a link home, the host's project actions, generated ids."""

import re

import pytest
from fastapi.testclient import TestClient

from exuvia import hosting
from exuvia.db import close_shared
from exuvia.server import create_hub_app

ALICE = {"X-Forwarded-User": "alice", "X-Forwarded-Email": "alice@example.com"}
HOSTING = (
    "EXUVIA_SHARING",
    "EXUVIA_TOKENS",
    "EXUVIA_HOME_URL",
    "EXUVIA_HOME_LABEL",
    "EXUVIA_ACTIONS",
    "EXUVIA_ACCOUNT_LINKS",
    "EXUVIA_HOST_CONFIG",
    "EXUVIA_PLUGINS",
    "EXUVIA_PROJECT_IDS",
)


@pytest.fixture(autouse=True)
def headers_mode(monkeypatch):
    for name in ("EXUVIA_API_TOKEN", "EXUVIA_BROWSER_AUTH", "EXUVIA_AUTH_USER_HEADER", "EXUVIA_AUTH_EMAIL_HEADER",
                 "EXUVIA_AUTH_TRUSTED_PROXIES", "EXUVIA_DB", "EXUVIA_DB_SCOPE", "EXUVIA_ADMINS", *HOSTING):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    close_shared()
    yield
    close_shared()


def hosted(monkeypatch):
    monkeypatch.setenv("EXUVIA_SHARING", "off")
    monkeypatch.setenv("EXUVIA_TOKENS", "off")
    monkeypatch.setenv("EXUVIA_HOME_URL", "https://app.example/")
    monkeypatch.setenv("EXUVIA_HOME_LABEL", "App")
    monkeypatch.setenv("EXUVIA_ACTIONS", '[{"label": "Post", "url": "https://app.example/w/{project}/post?p={params}"}]')
    monkeypatch.setenv(
        "EXUVIA_ACCOUNT_LINKS",
        '[{"label": "Connections", "url": "https://app.example/account/connections", "description": "Linked brokerages"}]',
    )
    monkeypatch.setenv("EXUVIA_PROJECT_IDS", "generated")


def test_a_hub_says_nothing_of_a_host_by_default(tmp_path):
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        me = hub.get("/api/me", headers=ALICE).json()
        assert me["tokens"] is True
        assert me["host"] == {"home": None, "actions": [], "account_links": [], "project_ids": "chosen"}
        assert hub.get("/api/projects", headers=ALICE).json()["sharing"] is not None


def test_a_hosted_hub(tmp_path, monkeypatch):
    hosted(monkeypatch)
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        me = hub.get("/api/me", headers=ALICE).json()
        assert me["tokens"] is False
        assert me["host"] == {
            "home": {"label": "App", "url": "https://app.example/", "description": None},
            "actions": [{"label": "Post", "url": "https://app.example/w/{project}/post?p={params}", "description": None}],
            "account_links": [
                {"label": "Connections", "url": "https://app.example/account/connections", "description": "Linked brokerages"}
            ],
            "project_ids": "generated",
        }

        # No sharing: everyone who gets in owns every project, as on a hub nobody signs in to.
        listing = hub.get("/api/projects", headers=ALICE).json()
        assert listing["sharing"] is None
        made = hub.post("/api/projects", json={"name": "Market research"}, headers=ALICE)
        assert made.status_code == 200, made.text
        pid = made.json()["id"]
        assert re.fullmatch(r"market-research-[0-9a-f]{6}", pid)
        off = hub.get(f"/api/projects/{pid}/sharing", headers=ALICE)
        assert off.status_code == 404 and "EXUVIA_SHARING=off" in off.json()["detail"]
        assert hub.get(f"/p/{pid}/api/access", headers=ALICE).json()["sharing"] is False
        bob = {"X-Forwarded-User": "bob"}
        assert hub.get(f"/p/{pid}/api/project", headers=bob).status_code == 200

        # A copy gets an id of its own too; a chosen one is still taken as given.
        copy = hub.post(f"/api/projects/{pid}/fork", json={}, headers=ALICE)
        assert copy.status_code == 200, copy.text
        assert re.fullmatch(r"copy-of-market-research-[0-9a-f]{6}", copy.json()["id"])
        assert hub.post("/api/projects", json={"id": "mine"}, headers=ALICE).json()["id"] == "mine"

        # Nobody makes tokens or data keys, and the data API takes none.
        assert hub.get("/api/me/tokens", headers=ALICE).status_code == 404
        assert hub.post("/api/me/tokens", json={"name": "laptop"}, headers=ALICE).status_code == 404
        assert hub.get("/api/data-keys", headers=ALICE).status_code == 404
        assert hub.post("/api/data-keys", json={"name": "app", "projects": [pid]}, headers=ALICE).status_code == 404
        assert hub.get("/api/data/projects", headers={"Authorization": "Bearer exd_" + "a" * 40}).status_code == 404


def test_turning_tokens_off_shuts_out_the_ones_already_made(tmp_path, monkeypatch):
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        token = hub.post("/api/me/tokens", json={"name": "laptop"}, headers=ALICE).json()["token"]
        assert hub.get("/api/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    monkeypatch.setenv("EXUVIA_TOKENS", "off")
    close_shared()
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        r = hub.get("/api/me", headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 401 and "agent token" not in r.json()["detail"]


@pytest.mark.parametrize(
    ("name", "value", "error"),
    [
        ("EXUVIA_SHARING", "maybe", "EXUVIA_SHARING must be on or off"),
        ("EXUVIA_TOKENS", "nope", "EXUVIA_TOKENS must be on or off"),
        ("EXUVIA_PROJECT_IDS", "random", "EXUVIA_PROJECT_IDS must be chosen or generated"),
        ("EXUVIA_HOME_URL", "javascript:alert(1)", "not an http(s) URL"),
        ("EXUVIA_ACTIONS", "{", "not JSON"),
        ("EXUVIA_ACTIONS", '{"label": "x"}', "must be a list"),
        ("EXUVIA_ACTIONS", '[{"label": "x"}]', "needs a label and a url"),
        ("EXUVIA_ACTIONS", '[{"label": "", "url": "https://a.example/"}]', "the label must be"),
        ("EXUVIA_ACTIONS", '[{"label": "x", "url": "{project}"}]', "not an http(s) URL"),
        ("EXUVIA_ACTIONS", '[{"label": "x", "url": "https://a.example/", "description": 3}]', "description must be a string"),
        ("EXUVIA_ACCOUNT_LINKS", "{", "not JSON"),
        ("EXUVIA_ACCOUNT_LINKS", '{"label": "x"}', "must be a list"),
        ("EXUVIA_ACCOUNT_LINKS", '[{"label": "x", "url": "javascript:alert(1)"}]', "not an http(s) URL"),
        ("EXUVIA_PLUGINS", "{", "not valid JSON"),
        ("EXUVIA_PLUGINS", '[{"id": "bad"}]', "EXUVIA_PLUGINS[0]"),
    ],
)
def test_a_bad_setting_stops_the_server(tmp_path, monkeypatch, name, value, error):
    monkeypatch.setenv(name, value)
    with pytest.raises(SystemExit, match=re.escape(error)):
        create_hub_app(tmp_path / "hub")


def test_the_home_label_defaults_to_the_host_name(monkeypatch):
    monkeypatch.setenv("EXUVIA_HOME_URL", "https://app.example/start")
    assert hosting.home() == hosting.Link(label="app.example", url="https://app.example/start")


def test_new_project_ids():
    assert re.fullmatch(r"q4-p-l-[0-9a-f]{6}", hosting.new_project_id("  Q4 P&L! ", set()))
    assert re.fullmatch(r"project-[0-9a-f]{6}", hosting.new_project_id(None, set()))
    assert len(hosting.new_project_id("x" * 100, set())) == 47
    assert hosting.new_project_id("a", {"a-000000"}) != "a-000000"


def test_the_admin_page_reports_the_settings(tmp_path, monkeypatch):
    hosted(monkeypatch)
    from exuvia import admin

    section = next(s for s in admin.settings("headers") if s["title"] == "Hosting app")
    values = {i["env"]: i["value"] for i in section["items"]}
    assert values["EXUVIA_SHARING"].startswith("off")
    assert values["EXUVIA_TOKENS"] == "off"
    assert values["EXUVIA_HOME_URL"] == "App: https://app.example/"
    assert values["EXUVIA_ACTIONS"] == "Post"
    assert values["EXUVIA_ACCOUNT_LINKS"] == "Connections"


def test_wildcard_admins_and_host_plugin_override(tmp_path, monkeypatch):
    import json

    monkeypatch.setenv("EXUVIA_ADMINS", "*")
    monkeypatch.setenv(
        "EXUVIA_PLUGINS",
        json.dumps(
            [
                {
                    "schema_version": 1,
                    "id": "moomoo",
                    "name": "Moomoo (Gateway)",
                    "env_var": "MOOMOO_ACCESS_TOKEN",
                    "config": {
                        "authorize_url": "https://webapi.moomoo.com/oauth2/authorize/confirm",
                        "token_url": "http://moomoo.internal/oauth2/token",
                        "registration_url": "http://moomoo.internal/oauth2/register",
                        "scopes": "quote:read trade:read",
                        "env": {"MOOMOO_API": "http://moomoo.internal"},
                    },
                }
            ]
        ),
    )
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        me = hub.get("/api/me", headers=ALICE).json()
        assert me["user"]["role"] == "admin"
        plugins_res = hub.get("/api/admin/integrations/plugins", headers=ALICE)
        assert plugins_res.status_code == 200
        moomoo = next(p for p in plugins_res.json() if p["id"] == "moomoo")
        assert moomoo["name"] == "Moomoo (Gateway)"
        assert moomoo["source"] == "host"
        assert moomoo["config"]["token_url"] == "http://moomoo.internal/oauth2/token"
        assert moomoo["config"]["env"] == {"MOOMOO_API": "http://moomoo.internal"}


def test_host_config_inline_and_env_precedence(tmp_path, monkeypatch):
    import json

    cfg = {
        "schema_version": 1,
        "brand": {
            "name": "Acme Research",
            "mark_url": "/assets/mark.svg",
            "footer_notice": "Internal research workspace.",
        },
        "nav": [
            {
                "id": "portfolio",
                "label": "Portfolio",
                "href": "/p/portfolio/?app=portfolio&frame=hub",
                "icon": "graph",
                "description": "Positions and P&L",
                "match_prefix": "/p/portfolio",
            },
            {
                "id": "ops",
                "label": "Operations",
                "href": "/p/ops/?app=status&frame=hub",
                "icon": "activity",
                "admin_only": True,
            },
        ],
        "admin_links": [
            {
                "id": "etl",
                "label": "Lake ETL",
                "href": "/p/lake-etl/",
                "icon": "disk",
                "description": "Pipeline runs",
                "group": "Data",
            },
        ],
        "home": {"label": "Config Home", "url": "https://cfg.example/"},
        "actions": [{"label": "Config Action", "url": "https://cfg.example/{project}"}],
        "account_links": [{"label": "Config Account", "url": "https://cfg.example/account"}],
    }
    monkeypatch.setenv("EXUVIA_HOST_CONFIG", json.dumps(cfg))
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        me = hub.get("/api/me", headers=ALICE).json()
        assert me["host"]["brand"] == {
            "name": "Acme Research",
            "mark_url": "/assets/mark.svg",
            "footer_notice": "Internal research workspace.",
        }
        assert me["host"]["nav"] == [
            {
                "id": "portfolio",
                "label": "Portfolio",
                "href": "/p/portfolio/?app=portfolio&frame=hub",
                "icon": "graph",
                "description": "Positions and P&L",
                "admin_only": False,
                "match_prefix": "/p/portfolio",
            },
            {
                "id": "ops",
                "label": "Operations",
                "href": "/p/ops/?app=status&frame=hub",
                "icon": "activity",
                "description": None,
                "admin_only": True,
                "match_prefix": None,
            },
        ]
        assert me["host"]["admin_links"] == [
            {
                "id": "etl",
                "label": "Lake ETL",
                "href": "/p/lake-etl/",
                "icon": "disk",
                "description": "Pipeline runs",
                "group": "Data",
            },
        ]
        assert me["host"]["home"] == {"label": "Config Home", "url": "https://cfg.example/", "description": None}
        assert me["host"]["actions"] == [{"label": "Config Action", "url": "https://cfg.example/{project}", "description": None}]
        assert me["host"]["account_links"] == [{"label": "Config Account", "url": "https://cfg.example/account", "description": None}]

    # Explicit env vars still take precedence over EXUVIA_HOST_CONFIG fallbacks.
    monkeypatch.setenv("EXUVIA_HOME_URL", "https://override.example/")
    monkeypatch.setenv("EXUVIA_HOME_LABEL", "Override")
    assert hosting.home() == hosting.Link(label="Override", url="https://override.example/")


def test_host_config_from_file_and_admin_settings(tmp_path, monkeypatch):
    import json
    from exuvia import admin

    cfg_path = tmp_path / "host.json"
    cfg_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "brand": {"name": "Desk"},
                "nav": [{"id": "home-app", "label": "Overview", "href": "/p/main/?app=overview&frame=hub"}],
                "admin_links": [{"id": "monitor", "label": "Monitor", "href": "/p/mon/?app=mon&frame=hub"}],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("EXUVIA_HOST_CONFIG", str(cfg_path))
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        me = hub.get("/api/me", headers=ALICE).json()
        assert me["host"]["brand"] == {"name": "Desk", "mark_url": None, "footer_notice": None}
        assert [n["id"] for n in me["host"]["nav"]] == ["home-app"]
        assert [a["id"] for a in me["host"]["admin_links"]] == ["monitor"]

    section = next(s for s in admin.settings("headers") if s["title"] == "Hosting app")
    values = {i["env"]: i["value"] for i in section["items"]}
    assert "brand: Desk" in values["EXUVIA_HOST_CONFIG"]
    assert "nav: Overview" in values["EXUVIA_HOST_CONFIG"]
    assert "admin: Monitor" in values["EXUVIA_HOST_CONFIG"]


@pytest.mark.parametrize(
    ("value", "error"),
    [
        ("{bad", "EXUVIA_HOST_CONFIG is not JSON"),
        ('{"schema_version": 2}', "unsupported schema_version"),
        ('{"unknown_key": 1}', "unknown key"),
        ('{"brand": {"mark_url": "javascript:alert(1)"}}', "not an http(s) URL"),
        ('{"brand": {"mark_url": "//evil.example/a.svg"}}', "protocol-relative"),
        ('{"nav": [{"id": "x", "label": "X", "href": "/p/x/", "icon": "bogus"}]}', "icon must be one of"),
        ('{"nav": [{"id": "x", "label": "X", "href": "/p/x/"}, {"id": "x", "label": "Y", "href": "/p/y/"}]}', "duplicate nav id"),
        ('{"nav": [{"id": "x", "label": "X", "href": "//evil.example/"}]}', "protocol-relative"),
        ('{"nav": [{"id": "x", "label": "X", "href": "/p/x/", "match_prefix": "no-slash"}]}', "root-relative path"),
        ('{"admin_links": [{"id": "a", "label": "A", "href": "/p/a/"}, {"id": "a", "label": "B", "href": "/p/b/"}]}', "duplicate admin link id"),
        ("/nonexistent/host-config.json", "could not read"),
    ],
)
def test_bad_host_config_stops_the_server(tmp_path, monkeypatch, value, error):
    monkeypatch.setenv("EXUVIA_HOST_CONFIG", value)
    with pytest.raises(SystemExit, match=re.escape(error)):
        create_hub_app(tmp_path / "hub")

