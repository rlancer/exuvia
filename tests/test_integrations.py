"""Tests for admin-configured external integrations (OAuth 2.0 + custom JS)."""

from __future__ import annotations

import base64
import hashlib
import json
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from exuvia import envvars, integrations
from exuvia.hub import Hub
from exuvia.server import create_hub_app


def _make_hub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Hub, TestClient]:
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_ADMINS", "alice")
    monkeypatch.setenv("EXUVIA_PUBLIC_URL", "https://hub.example.test")
    monkeypatch.delenv("EXUVIA_API_TOKEN", raising=False)
    monkeypatch.delenv("EXUVIA_DB", raising=False)
    app = create_hub_app(tmp_path / "hub")
    return app.state.hub, TestClient(app)


ALICE = {"X-Forwarded-User": "alice", "X-Forwarded-Email": "alice@example.test"}
BOB = {"X-Forwarded-User": "bob", "X-Forwarded-Email": "bob@example.test"}
CAROL = {"X-Forwarded-User": "carol", "X-Forwarded-Email": "carol@example.test"}


def _wait_run(client: TestClient, project: str, node: str, headers: dict[str, str], prev: str | None = None) -> dict[str, Any]:
    deadline = time.time() + 30
    while time.time() < deadline:
        runs = client.get(f"/p/{project}/api/nodes/{node}/runs", headers=headers).json()
        if runs and runs[0]["id"] != prev and runs[0]["status"] in ("success", "failed", "cancelled"):
            return runs[0]
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {project}/{node}")


def test_admin_crud_permissions_and_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _hub, client = _make_hub(tmp_path, monkeypatch)
    with client:
        # Register users
        assert client.get("/api/me", headers=ALICE).status_code == 200
        assert client.get("/api/me", headers=BOB).status_code == 200

        # Non-admin denied on admin endpoints
        assert client.get("/api/admin/integrations", headers=BOB).status_code == 403
        assert client.post(
            "/api/admin/integrations",
            headers=BOB,
            json={"id": "x", "name": "X", "mode": "custom", "env_var": "X_TOKEN", "config": {"script": "return;"}},
        ).status_code == 403

        # Reserved EXUVIA_* env var rejected
        bad = client.post(
            "/api/admin/integrations",
            headers=ALICE,
            json={"id": "bad", "name": "Bad", "mode": "custom", "env_var": "EXUVIA_SECRET", "config": {"script": "return;"}},
        )
        assert bad.status_code == 400

        # Create OAuth integration with client secret
        r = client.post(
            "/api/admin/integrations",
            headers=ALICE,
            json={
                "id": "acme-oauth",
                "name": "Acme OAuth",
                "description": "Connect Acme via OAuth 2.0",
                "mode": "oauth",
                "env_var": "ACME_OAUTH_TOKEN",
                "client_secret": "super-secret-client-value",
                "config": {
                    "authorize_url": "https://acme.example.test/oauth/authorize",
                    "token_url": "https://acme.example.test/oauth/token",
                    "client_id": "exuvia-client",
                    "scopes": "read:data offline_access",
                    "pkce": True,
                },
            },
        )
        assert r.status_code == 200, r.text
        items = r.json()
        assert len(items) == 1
        it = items[0]
        assert it["id"] == "acme-oauth"
        assert it["has_client_secret"] is True
        assert "super-secret-client-value" not in json.dumps(items)
        assert it["callback_url"] == "https://hub.example.test/api/integrations/acme-oauth/callback"

        # Update without sending client_secret preserves existing secret
        r2 = client.put(
            "/api/admin/integrations/acme-oauth",
            headers=ALICE,
            json={
                "name": "Acme OAuth Updated",
                "description": "Updated",
                "mode": "oauth",
                "env_var": "ACME_OAUTH_TOKEN",
                "config": it["config"],
            },
        )
        assert r2.status_code == 200
        assert r2.json()[0]["name"] == "Acme OAuth Updated"
        assert r2.json()[0]["has_client_secret"] is True

        # clear_client_secret removes it
        r3 = client.put(
            "/api/admin/integrations/acme-oauth",
            headers=ALICE,
            json={
                "name": "Acme OAuth Public",
                "description": "Public PKCE",
                "mode": "oauth",
                "env_var": "ACME_OAUTH_TOKEN",
                "clear_client_secret": True,
                "config": it["config"],
            },
        )
        assert r3.status_code == 200
        assert r3.json()[0]["has_client_secret"] is False

        # Delete
        r4 = client.delete("/api/admin/integrations/acme-oauth", headers=ALICE)
        assert r4.status_code == 200
        assert r4.json() == []


def test_oauth_flow_refresh_redaction_and_csrf(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hub, client = _make_hub(tmp_path, monkeypatch)

    seen_token_calls: list[dict[str, Any]] = []

    def fake_transport_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/oauth/token":
            body = parse_qs(request.content.decode("utf-8"))
            seen_token_calls.append({"headers": dict(request.headers), "body": body})
            grant = body.get("grant_type", [""])[0]
            if grant == "authorization_code":
                return httpx.Response(
                    200,
                    json={
                        "access_token": "tok_initial_secret_12345",
                        "refresh_token": "rt_secret_99999",
                        "expires_in": 3600,
                        "scope": "read:data",
                    },
                )
            if grant == "refresh_token":
                assert body["refresh_token"][0] == "rt_secret_99999"
                return httpx.Response(
                    200,
                    json={
                        "access_token": "tok_refreshed_secret_67890",
                        "refresh_token": "rt_rotated_88888",
                        "expires_in": 3600,
                    },
                )
            return httpx.Response(400, json={"error": "unsupported_grant_type"})
        if request.url.path == "/oauth/userinfo":
            assert request.headers.get("authorization") == "Bearer tok_initial_secret_12345"
            return httpx.Response(200, json={"email": "alice@acme.test", "name": "Alice"})
        return httpx.Response(404)

    mock_transport = httpx.MockTransport(fake_transport_handler)
    real_async_client = httpx.AsyncClient
    real_sync_client = httpx.Client

    monkeypatch.setattr(
        integrations.httpx,
        "AsyncClient",
        lambda *a, **kw: real_async_client(transport=mock_transport),
    )
    monkeypatch.setattr(
        integrations.httpx,
        "Client",
        lambda *a, **kw: real_sync_client(transport=mock_transport),
    )

    with client:
        assert client.get("/api/me", headers=ALICE).status_code == 200
        assert client.get("/api/me", headers=BOB).status_code == 200

        # Admin creates OAuth integration
        r = client.post(
            "/api/admin/integrations",
            headers=ALICE,
            json={
                "id": "acme",
                "name": "Acme",
                "mode": "oauth",
                "env_var": "ACME_TOKEN",
                "client_secret": "my-oauth-secret",
                "config": {
                    "authorize_url": "https://acme.example.test/oauth/authorize",
                    "token_url": "https://acme.example.test/oauth/token",
                    "client_id": "exuvia-app",
                    "scopes": "read:data",
                    "pkce": True,
                    "account_url": "https://acme.example.test/oauth/userinfo",
                    "account_field": "email",
                },
            },
        )
        assert r.status_code == 200, r.text

        # Create project and node reading ACME_TOKEN
        assert client.post("/api/projects", headers=ALICE, json={"id": "p1", "name": "P1"}).status_code == 200
        src = (
            "import os, exuvia\n"
            "@exuvia.node\n"
            "def read_token():\n"
            "    tok = os.environ.get('ACME_TOKEN', '')\n"
            "    print('LOGGED_TOKEN:', tok)\n"
            "    return {'len': len(tok), 'prefix': tok[:13], 'has_token': bool(tok)}\n"
        )
        assert client.post("/p/p1/api/nodes", headers=ALICE, json={"name": "read_token", "kind": "python", "source": src}).status_code == 200

        # Start OAuth flow as Alice
        started = client.post("/api/projects/p1/integrations/acme/start", headers=ALICE, json={"origin": "https://hub.example.test"}).json()
        assert started["mode"] == "oauth"
        q = parse_qs(urlsplit(started["url"]).query)
        state = q["state"][0]
        assert q["code_challenge_method"] == ["S256"]
        assert q["redirect_uri"] == ["https://hub.example.test/api/integrations/acme/callback"]

        # Login-CSRF protection: Bob cannot finish Alice's OAuth state
        csrf_cb = client.get(f"/api/integrations/acme/callback?code=abc&state={state}", headers=BOB)
        assert csrf_cb.status_code == 200
        assert "different user" in csrf_cb.text
        assert client.get("/api/projects/p1/integrations", headers=ALICE).json()[0]["connected"] is False

        # Start fresh flow and finish as Alice
        started2 = client.post("/api/projects/p1/integrations/acme/start", headers=ALICE, json={"origin": "https://hub.example.test"}).json()
        state2 = parse_qs(urlsplit(started2["url"]).query)["state"][0]
        challenge2 = parse_qs(urlsplit(started2["url"]).query)["code_challenge"][0]
        cb = client.get(f"/api/integrations/acme/callback?code=auth-code-1&state={state2}", headers=ALICE)
        assert cb.status_code == 200
        assert "Connected Acme as alice@acme.test" in cb.text

        # Verify PKCE verifier matched the challenge and Basic auth carried client_secret
        assert len(seen_token_calls) == 1
        verifier_sent = seen_token_calls[0]["body"]["code_verifier"][0]
        expected_challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier_sent.encode()).digest()).rstrip(b"=").decode()
        assert expected_challenge == challenge2
        assert seen_token_calls[0]["headers"]["authorization"].startswith("Basic ")

        # Project list shows connected account (never raw token)
        plist = client.get("/api/projects/p1/integrations", headers=ALICE).json()
        assert plist[0]["connected"] is True
        assert plist[0]["account"] == "alice@acme.test"
        assert "tok_initial_secret_12345" not in json.dumps(plist)

        # Node run receives token and redacts it from logs
        assert client.post("/p/p1/api/nodes/read_token/run", headers=ALICE, json={}).status_code == 200
        r1 = _wait_run(client, "p1", "read_token", ALICE)
        assert r1["status"] == "success", r1
        val1 = client.get("/p/p1/api/nodes/read_token/data", headers=ALICE, params={"run_id": r1["id"]}).json()["value"]
        assert val1 == {"len": len("tok_initial_secret_12345"), "prefix": "tok_initial_s", "has_token": True}
        log1 = client.get(f"/p/p1/api/runs/{r1['id']}", headers=ALICE).json()["log"]
        assert "tok_initial_secret_12345" not in log1
        assert "***" in log1

        # Simulate near-expiry -> next run transparently refreshes via refresh_token!
        hub.integrations._q(
            "update project_integrations set expires_at=? where scope=? and integration='acme' and project='p1'",
            (time.time() + 10, hub.integrations.scope),
        )
        assert client.post("/p/p1/api/nodes/read_token/run", headers=ALICE, json={}).status_code == 200
        r2 = _wait_run(client, "p1", "read_token", ALICE, prev=r1["id"])
        assert r2["status"] == "success", r2
        val2 = client.get("/p/p1/api/nodes/read_token/data", headers=ALICE, params={"run_id": r2["id"]}).json()["value"]
        assert val2["prefix"] == "tok_refreshed"
        assert len(seen_token_calls) == 2


def test_custom_js_flow_extra_env_fork_isolation_and_disconnect(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hub, client = _make_hub(tmp_path, monkeypatch)
    with client:
        assert client.get("/api/me", headers=ALICE).status_code == 200
        assert client.get("/api/me", headers=BOB).status_code == 200
        bob_uid = client.get("/api/me", headers=BOB).json()["user"]["uid"]

        script = "exuvia.openPopup('https://custom.example.test/login?cb=' + encodeURIComponent(exuvia.callbackUrl));"
        r = client.post(
            "/api/admin/integrations",
            headers=ALICE,
            json={
                "id": "custom-svc",
                "name": "Custom Service",
                "mode": "custom",
                "env_var": "CUSTOM_SVC_TOKEN",
                "config": {"script": script},
            },
        )
        assert r.status_code == 200, r.text

        assert client.post("/api/projects", headers=ALICE, json={"id": "p1", "name": "P1"}).status_code == 200
        # Viewer cannot view/manage project integrations
        assert client.put("/api/projects/p1/sharing/people", headers=ALICE, json={"user": bob_uid, "role": "viewer"}).status_code == 200
        assert client.get("/api/projects/p1/integrations", headers=BOB).status_code == 403

        # Start custom flow as editor (Alice)
        started = client.post("/api/projects/p1/integrations/custom-svc/start", headers=ALICE).json()
        assert started["mode"] == "custom"
        assert started["script"] == script
        assert started["callback_url"] == "https://hub.example.test/api/integrations/custom-svc/callback"

        # Callback relays query params & hash to window.opener on same origin
        cb = client.get(f"/api/integrations/custom-svc/callback?token=avt_custom_123456&state={started['state']}", headers=ALICE)
        assert cb.status_code == 200
        assert "exuvia-integration-callback" in cb.text
        assert "avt_custom_123456" in cb.text
        assert "location.hash" in cb.text

        # Custom JS saves token + extra_env via POST /token
        saved = client.post(
            "/api/projects/p1/integrations/custom-svc/token",
            headers=ALICE,
            json={
                "access_token": "avt_custom_123456",
                "account": "alice@custom.test",
                "extra_env": {"CUSTOM_ACCOUNT": "acct-42"},
            },
        )
        assert saved.status_code == 200
        assert saved.json()[0]["connected"] is True
        assert saved.json()[0]["account"] == "alice@custom.test"

        # Node sees both primary and extra_env secrets
        src = (
            "import os, exuvia\n"
            "@exuvia.node\n"
            "def check_custom():\n"
            "    return {'tok': bool(os.environ.get('CUSTOM_SVC_TOKEN')), 'acct': os.environ.get('CUSTOM_ACCOUNT')}\n"
        )
        assert client.post("/p/p1/api/nodes", headers=ALICE, json={"name": "check_custom", "kind": "python", "source": src}).status_code == 200
        assert client.post("/p/p1/api/nodes/check_custom/run", headers=ALICE, json={}).status_code == 200
        r1 = _wait_run(client, "p1", "check_custom", ALICE)
        assert r1["status"] == "success"
        val1 = client.get("/p/p1/api/nodes/check_custom/data", headers=ALICE, params={"run_id": r1["id"]}).json()["value"]
        assert val1 == {"tok": True, "acct": "acct-42"}

        # Forking p1 does NOT copy the connected integration token
        fk = client.post("/api/projects/p1/fork", headers=ALICE, json={"id": "p2", "name": "P2"})
        assert fk.status_code == 200, fk.text
        assert client.get("/api/projects/p2/integrations", headers=ALICE).json()[0]["connected"] is False

        # Reseal under a rotated keyring keeps decryption working
        old_key = hub.keyring.path.read_text(encoding="utf-8").strip()
        new_key = envvars.new_key()
        rotated = envvars.Keyring(tmp_path / "rot", environ={"EXUVIA_SECRETS_KEY": f"{new_key},{old_key}"})
        assert hub.integrations.reseal(rotated) == []
        new_only = envvars.Keyring(tmp_path / "rot2", environ={"EXUVIA_SECRETS_KEY": new_key})
        rows = hub.integrations.secrets("p1", new_only)
        assert any(r["name"] == "CUSTOM_SVC_TOKEN" and r["value"] == "avt_custom_123456" for r in rows)

        # Disconnect removes token immediately
        disc = client.delete("/api/projects/p1/integrations/custom-svc", headers=ALICE)
        assert disc.status_code == 200
        assert disc.json()[0]["connected"] is False
        assert hub.integrations.secrets("p1", new_only) == []
