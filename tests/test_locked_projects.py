"""Projects whose code is managed outside the hub (exuvia/locks.py,
EXUVIA_LOCKED_PROJECTS): nothing changes their code or settings, over HTTP,
the agent's tools or MCP, while reads, runs and the template sync still work."""

import json

import pytest
from fastapi.testclient import TestClient

from exuvia import locks
from exuvia.server import create_hub_app

from test_hub import template, wait_idle

SOURCE = "git: acme/pipelines, folder etl"
LOCKED = {"etl": {"source": SOURCE, "run_confirm": "Runs write the warehouse."}}


@pytest.fixture
def hub(tmp_path, monkeypatch):
    monkeypatch.setenv(locks.ENV, json.dumps(LOCKED))
    app = create_hub_app(tmp_path / "hub", template(tmp_path))
    with TestClient(app) as client:
        assert client.post("/api/projects", json={"id": "etl", "template": "dated"}).status_code == 200
        assert client.post("/api/projects", json={"id": "free", "template": "dated"}).status_code == 200
        yield client


def refused(r) -> None:
    assert r.status_code == 403, r.text
    detail = r.json()["detail"]
    assert SOURCE in detail["message"]
    assert detail["locked"]["source"] == SOURCE


def test_parse_the_setting():
    assert locks.parse("") == {}
    assert locks.parse('{"a": "git: x"}') == {"a": locks.Lock("git: x")}
    assert locks.parse('{"a": {"source": "x", "run_confirm": "sure?"}}')["a"].run_confirm == "sure?"
    for bad in ("[1]", "{", '{"a b": "x"}', '{"a": ""}', '{"a": {"source": "x", "other": 1}}', '{"a": 3}'):
        with pytest.raises(SystemExit):
            locks.parse(bad)


def test_access_says_where_the_code_comes_from(hub):
    assert hub.get("/p/etl/api/access").json()["locked"] == {"source": SOURCE, "run_confirm": "Runs write the warehouse."}
    assert hub.get("/p/free/api/access").json()["locked"] is None


def test_code_and_settings_cant_change_over_http(hub):
    src = hub.get("/p/etl/api/nodes/prices").json()["source"]
    refused(hub.put("/p/etl/api/nodes/prices", json={"source": src + "\n# changed\n"}))
    refused(hub.post("/p/etl/api/nodes", json={"name": "more", "kind": "python"}))
    refused(hub.delete("/p/etl/api/nodes/prices"))
    refused(hub.put("/p/etl/api/files/lib/x.py", json={"source": "x = 1\n"}))
    refused(hub.put("/p/etl/api/docs/README.md", json={"source": "# hi\n"}))
    refused(hub.put("/p/etl/api/params/other", json={"type": "string", "default": "x"}))
    refused(hub.patch("/p/etl/api/project", json={"timezone": "UTC"}))
    refused(hub.post("/p/etl/api/nodes/prices/schedule", json={"cron": "0 * * * *"}))
    refused(hub.put("/p/etl/api/env/KEY", json={"value": "x"}))
    refused(hub.post("/p/etl/api/packages", json={"add": ["requests"]}))
    refused(hub.put("/p/etl/api/views/board", json={"files": {}}))
    refused(hub.put("/p/etl/api/nodes/prices/state", json={"state": {}}))
    refused(hub.patch("/api/projects/etl", json={"name": "Renamed"}))
    refused(hub.delete("/api/projects/etl"))
    # Nothing changed; the unlocked project takes the same edit.
    assert hub.get("/p/etl/api/nodes/prices").json()["source"] == src
    assert hub.put("/p/free/api/nodes/prices", json={"source": src + "\n# changed\n"}).status_code == 200


def test_reads_runs_and_the_template_sync_still_work(hub):
    assert hub.get("/p/etl/api/project").status_code == 200
    r = hub.post("/p/etl/api/nodes/prices/run", json={"force": True})
    assert r.status_code == 200, r.text
    wait_idle(hub)
    runs = hub.get("/p/etl/api/nodes/prices/runs").json()
    assert runs and runs[0]["status"] == "success"
    assert hub.post("/p/etl/api/query", json={"sql": "select count(*) as n from prices"}).status_code == 200
    # The operator's sync from the source is how a locked project's code changes.
    assert hub.put("/api/projects/etl/template", json={"template": "dated"}).status_code == 200


def test_agent_tools_respect_the_lock(hub):
    src = hub.get("/p/etl/api/nodes/prices").json()["source"]
    r = hub.post("/p/etl/api/tools/write_node", json={"name": "prices", "kind": "python", "source": src + "# x\n"})
    assert r.status_code == 200
    assert r.json()["ok"] is False and r.json()["text"].startswith("LOCKED:") and SOURCE in r.json()["text"]
    assert hub.post("/p/etl/api/tools/read_node", json={"name": "prices"}).json()["ok"] is True
    assert hub.post("/p/etl/api/tools/list_nodes", json={}).json()["ok"] is True
    assert hub.get("/p/etl/api/nodes/prices").json()["source"] == src
    # The agent is told, and offered only the tools that read or run.
    guide = hub.get("/p/etl/api/guide").json()
    assert SOURCE in guide["instructions"]
    assert "This project's code is locked" not in hub.get("/p/free/api/guide").json()["instructions"]


def test_mcp_offers_only_what_the_lock_allows(hub):
    def call(project: str, method: str, params: dict | None = None) -> dict:
        r = hub.post(f"/p/{project}/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
                     headers={"Accept": "application/json, text/event-stream"})
        assert r.status_code == 200, r.text
        data = next(line for line in r.text.splitlines() if line.startswith("data:"))
        return json.loads(data[len("data:"):])

    names = {t["name"] for t in call("etl", "tools/list")["result"]["tools"]}
    assert "read_node" in names and "run_node" in names
    assert "write_node" not in names and "edit_node" not in names and "define_param" not in names
    assert "write_node" in {t["name"] for t in call("free", "tools/list")["result"]["tools"]}
    out = call("etl", "tools/call", {"name": "edit_node", "arguments": {"name": "prices", "old_string": "a", "new_string": "b"}})
    assert out["result"]["isError"] is True
    assert SOURCE in out["result"]["content"][0]["text"]


def test_allowed_paths():
    for method, rest in [("GET", "/nodes/x"), ("POST", "/nodes/x/run"), ("POST", "/run"), ("POST", "/runs/r1/cancel"),
                         ("POST", "/backfill"), ("DELETE", "/backfill"), ("POST", "/query"), ("POST", "/views/v/refresh"),
                         ("POST", "/agent"), ("DELETE", "/agent/s1"), ("POST", "/tools/write_node"), ("POST", "/schedule/tick"),
                         ("POST", "/folders/f/files"), ("POST", "/folders/f/change"), ("POST", "/folders/f/erase"),
                         ("POST", "/tables/t/rows"), ("POST", "/tables/t/check"), ("POST", "/tables/t/revert"), ("POST", "/tables/t/publish"),
                         *(("POST", f"/views/v/tables/t/{x}") for x in ("rows", "revert", "publish"))]:
        assert locks.allows(method, rest), (method, rest)
    for method, rest in [("PUT", "/nodes/x"), ("POST", "/nodes"), ("DELETE", "/nodes/x"), ("PATCH", "/project"),
                         ("POST", "/nodes/x/schedule"), ("POST", "/code/tags"), ("POST", "/nodes/x/restore"),
                         ("PUT", "/views/v/files/a.tsx"), ("POST", "/npm"), ("PUT", "/packages/manifest"),
                         ("POST", "/folders"), ("DELETE", "/folders/f"), ("POST", "/folders/f/table"), ("POST", "/folders/f/text")]:
        assert not locks.allows(method, rest), (method, rest)


def test_locked_project_allows_oauth_integration_connect(hub, monkeypatch):
    import httpx
    from exuvia import integrations as integ_mod

    created = hub.post(
        "/api/admin/integrations",
        json={
            "id": "broker",
            "name": "Broker",
            "mode": "oauth",
            "env_var": "BROKER_TOKEN",
            "config": {
                "authorize_url": "https://broker.example.test/authorize",
                "token_url": "https://broker.example.test/token",
                "client_id": "cid-1",
                "scopes": "read",
                "pkce": False,
                "token_auth_method": "basic",
            },
            "client_secret": "csec-1",
        },
    )
    assert created.status_code == 200, created.text

    # Locked project can start an OAuth flow, finish the callback, and disconnect.
    started = hub.post("/api/projects/etl/integrations/broker/start", json={})
    assert started.status_code == 200, started.text
    state = started.json()["state"]

    real = httpx.AsyncClient
    monkeypatch.setattr(
        integ_mod.httpx,
        "AsyncClient",
        lambda **kw: real(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(200, json={"access_token": "tok-abc", "refresh_token": "rt-1", "expires_in": 1800})
            )
        ),
    )
    cb = hub.get(f"/api/integrations/broker/callback?code=code-1&state={state}")
    assert cb.status_code == 200, cb.text
    assert "Connected Broker" in cb.text

    listed = hub.get("/api/projects/etl/integrations").json()
    assert listed[0]["id"] == "broker" and listed[0]["connected"] is True

    disconnected = hub.delete("/api/projects/etl/integrations/broker")
    assert disconnected.status_code == 200, disconnected.text
    assert disconnected.json()[0]["connected"] is False

