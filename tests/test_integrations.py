"""Tests for admin-configured OAuth 2.0 external integrations."""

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


def _oauth_payload(
    iid: str = "acme-oauth",
    *,
    name: str = "Acme OAuth",
    env_var: str = "ACME_OAUTH_TOKEN",
    client_secret: str | None = "super-secret-client-value",
    account_url: str | None = None,
    account_field: str | None = None,
) -> dict[str, Any]:
    cfg: dict[str, Any] = {
        "authorize_url": "https://acme.example.test/oauth/authorize",
        "token_url": "https://acme.example.test/oauth/token",
        "client_id": "exuvia-client",
        "scopes": "read:data offline_access",
        "pkce": True,
    }
    if account_url:
        cfg["account_url"] = account_url
    if account_field:
        cfg["account_field"] = account_field
    body: dict[str, Any] = {
        "id": iid,
        "name": name,
        "description": "Connect Acme via OAuth 2.0",
        "mode": "oauth",
        "env_var": env_var,
        "config": cfg,
    }
    if client_secret is not None:
        body["client_secret"] = client_secret
    return body


def test_admin_crud_permissions_and_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _hub, client = _make_hub(tmp_path, monkeypatch)
    with client:
        # Register users
        assert client.get("/api/me", headers=ALICE).status_code == 200
        assert client.get("/api/me", headers=BOB).status_code == 200

        # Non-admin denied on admin endpoints
        assert client.get("/api/admin/integrations", headers=BOB).status_code == 403
        assert client.post("/api/admin/integrations", headers=BOB, json=_oauth_payload("x", env_var="X_TOKEN")).status_code == 403

        # Custom JS mode is no longer supported and rejected with 400
        custom_bad = client.post(
            "/api/admin/integrations",
            headers=ALICE,
            json={"id": "x", "name": "X", "mode": "custom", "env_var": "X_TOKEN", "config": {"script": "return;"}},
        )
        assert custom_bad.status_code == 400

        # Reserved EXUVIA_* env var rejected
        bad = client.post(
            "/api/admin/integrations",
            headers=ALICE,
            json=_oauth_payload("bad", env_var="EXUVIA_SECRET"),
        )
        assert bad.status_code == 400

        # Create OAuth integration with client secret
        r = client.post("/api/admin/integrations", headers=ALICE, json=_oauth_payload())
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
            json=_oauth_payload(
                "acme",
                name="Acme",
                env_var="ACME_TOKEN",
                client_secret="my-oauth-secret",
                account_url="https://acme.example.test/oauth/userinfo",
                account_field="email",
            ),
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

        # Direct token save endpoint was removed with Custom JS
        assert client.post(
            "/api/projects/p1/integrations/acme/token",
            headers=ALICE,
            json={"access_token": "raw"},
        ).status_code in (404, 405)

        # Start OAuth flow as Alice: EXUVIA_PUBLIC_URL always wins over spoofed forwarded headers
        started = client.post(
            "/api/projects/p1/integrations/acme/start",
            headers={**ALICE, "X-Forwarded-Host": "evil.example.test", "X-Forwarded-Proto": "http"},
        ).json()
        assert started["mode"] == "oauth"
        q = parse_qs(urlsplit(started["url"]).query)
        state = q["state"][0]
        challenge = q["code_challenge"][0]
        assert started["state"] == state
        assert q["code_challenge_method"] == ["S256"]
        assert q["redirect_uri"] == ["https://hub.example.test/api/integrations/acme/callback"]

        # Login-CSRF protection: Bob (or unauthenticated caller) cannot finish Alice's OAuth state,
        # and the rejected attempt does NOT consume Alice's pending state!
        csrf_cb = client.get(f"/api/integrations/acme/callback?code=abc&state={state}", headers=BOB)
        assert csrf_cb.status_code == 200
        assert "different user" in csrf_cb.text
        assert csrf_cb.headers.get("cache-control") == "no-store"
        assert csrf_cb.headers.get("referrer-policy") == "no-referrer"
        assert client.get("/api/projects/p1/integrations", headers=ALICE).json()[0]["connected"] is False

        # Alice can STILL complete her original state
        cb = client.get(f"/api/integrations/acme/callback?code=auth-code-1&state={state}", headers=ALICE)
        assert cb.status_code == 200
        assert "Connected Acme as alice@acme.test" in cb.text
        assert cb.headers.get("cache-control") == "no-store"
        assert cb.headers.get("referrer-policy") == "no-referrer"
        assert state in cb.text

        # Verify PKCE verifier matched the challenge and Basic auth carried client_secret
        assert len(seen_token_calls) == 1
        verifier_sent = seen_token_calls[0]["body"]["code_verifier"][0]
        expected_challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier_sent.encode()).digest()).rstrip(b"=").decode()
        assert expected_challenge == challenge
        assert seen_token_calls[0]["headers"]["authorization"].startswith("Basic ")

        # Project list shows connected account (never raw token)
        plist = client.get("/api/projects/p1/integrations", headers=ALICE).json()
        assert plist[0]["connected"] is True
        assert plist[0]["account"] == "alice@acme.test"
        connected_at_initial = plist[0]["connected_at"]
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

        # Simulate near-expiry -> next run transparently refreshes via refresh_token and preserves connected_at!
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
        plist_after = client.get("/api/projects/p1/integrations", headers=ALICE).json()
        assert plist_after[0]["connected_at"] == connected_at_initial


def test_oauth_db_flows_midflow_guards_fork_reseal_and_backup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hub, client = _make_hub(tmp_path, monkeypatch)

    def fake_token(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/oauth/token":
            return httpx.Response(200, json={"access_token": "tok_saved_999", "expires_in": 3600})
        return httpx.Response(404)

    mock_transport = httpx.MockTransport(fake_token)
    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(integrations.httpx, "AsyncClient", lambda *a, **kw: real_async_client(transport=mock_transport))

    with client:
        assert client.get("/api/me", headers=ALICE).status_code == 200
        assert client.get("/api/me", headers=BOB).status_code == 200
        bob_uid = client.get("/api/me", headers=BOB).json()["user"]["uid"]

        assert client.post("/api/admin/integrations", headers=ALICE, json=_oauth_payload("svc", env_var="SVC_TOKEN")).status_code == 200
        assert client.post("/api/projects", headers=ALICE, json={"id": "p1", "name": "P1", "access": "private"}).status_code == 200

        # Viewer cannot view/manage project integrations
        assert client.put("/api/projects/p1/sharing/people", headers=ALICE, json={"user": bob_uid, "role": "viewer"}).status_code == 200
        assert client.get("/api/projects/p1/integrations", headers=BOB).status_code == 403

        # Promote Bob to editor, start flow, then demote Bob before callback -> callback rejected!
        assert client.put("/api/projects/p1/sharing/people", headers=ALICE, json={"user": bob_uid, "role": "editor"}).status_code == 200
        bob_start = client.post("/api/projects/p1/integrations/svc/start", headers=BOB).json()
        assert client.put("/api/projects/p1/sharing/people", headers=ALICE, json={"user": bob_uid, "role": "viewer"}).status_code == 200
        bob_cb = client.get(f"/api/integrations/svc/callback?code=c1&state={bob_start['state']}", headers=BOB)
        assert bob_cb.status_code == 200 and "Could not connect" in bob_cb.text and '"ok": false' in bob_cb.text
        assert client.get("/api/projects/p1/integrations", headers=ALICE).json()[0]["connected"] is False

        # Pending OAuth flows are persisted in the hub database (visible across separate IntegrationStore instances)
        alice_start = client.post("/api/projects/p1/integrations/svc/start", headers=ALICE).json()
        replica_store = integrations.IntegrationStore(hub.integrations.db, scope=hub.integrations.scope)
        peeked = replica_store.peek_flow("svc", alice_start["state"])
        assert peeked is not None and peeked.project == "p1"

        # Delete and recreate p1 with the same ID -> pending flow is purged on delete
        assert client.delete("/api/projects/p1", headers=ALICE).status_code == 200
        assert replica_store.peek_flow("svc", alice_start["state"]) is None
        assert client.post("/api/projects", headers=ALICE, json={"id": "p1", "name": "P1 New"}).status_code == 200
        recreate_cb = client.get(f"/api/integrations/svc/callback?code=c2&state={alice_start['state']}", headers=ALICE)
        assert recreate_cb.status_code == 200 and '"ok": false' in recreate_cb.text
        assert client.get("/api/projects/p1/integrations", headers=ALICE).json()[0]["connected"] is False

        # Even if a pending flow survives with an older project_instance, callback rejects it
        alice_uid = client.get("/api/me", headers=ALICE).json()["user"]["uid"]
        stale = hub.integrations.start_flow("svc", "p1", "http://testserver", alice_uid, project_instance="stale-inst")
        stale_cb = client.get(f"/api/integrations/svc/callback?code=c2b&state={stale['state']}", headers=ALICE)
        assert stale_cb.status_code == 200 and "recreated" in stale_cb.text
        assert client.get("/api/projects/p1/integrations", headers=ALICE).json()[0]["connected"] is False

        # Connect cleanly on recreated p1
        s2 = client.post("/api/projects/p1/integrations/svc/start", headers=ALICE).json()
        cb2 = client.get(f"/api/integrations/svc/callback?code=c3&state={s2['state']}", headers=ALICE)
        assert cb2.status_code == 200 and "Connected Acme OAuth" in cb2.text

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
        assert any(r["name"] == "SVC_TOKEN" and r["value"] == "tok_saved_999" for r in rows)

        # Hub export + restore preserves hub_integrations and project_integrations!
        # (Reseal back to hub.keyring first so exported ciphertext matches hub.keyring.)
        hub.integrations.reseal(envvars.Keyring(tmp_path / "rot3", environ={"EXUVIA_SECRETS_KEY": f"{old_key},{new_key}"}))
        exported = client.get("/api/hub/export", headers=ALICE).content
        assert client.delete("/api/admin/integrations/svc", headers=ALICE).status_code == 200
        assert client.get("/api/admin/integrations", headers=ALICE).json() == []
        assert client.post("/api/hub/import", content=exported, headers=ALICE).status_code == 200
        restored_defs = client.get("/api/admin/integrations", headers=ALICE).json()
        assert len(restored_defs) == 1 and restored_defs[0]["id"] == "svc"
        assert client.get("/api/projects/p1/integrations", headers=ALICE).json()[0]["connected"] is True

        # Disconnect removes token immediately
        disc = client.delete("/api/projects/p1/integrations/svc", headers=ALICE)
        assert disc.status_code == 200
        assert disc.json()[0]["connected"] is False
        assert hub.integrations.secrets("p1", hub.keyring) == []
