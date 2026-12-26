"""Tests for admin-configured OAuth 2.0 external integrations."""

from __future__ import annotations

import base64
import hashlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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

        assert client.get("/api/projects/p1/integrations/available", headers=BOB).status_code == 403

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


def test_token_request_parts_rfc6749_auth_methods() -> None:
    # Basic auth with client_secret: credentials ONLY in Basic header (no duplicate client_id in body)
    headers, data = integrations._token_request_parts(
        {"client_id": "my-client", "token_auth_method": "basic"},
        "my-secret",
        {"grant_type": "authorization_code", "code": "abc"},
    )
    assert headers["Authorization"] == "Basic " + base64.b64encode(b"my-client:my-secret").decode("ascii")
    assert "client_id" not in data
    assert "client_secret" not in data
    assert data["grant_type"] == "authorization_code"

    # POST body auth with client_secret: both client_id and client_secret in body, no Basic header
    headers_post, data_post = integrations._token_request_parts(
        {"client_id": "my-client", "token_auth_method": "post"},
        "my-secret",
        {"grant_type": "refresh_token", "refresh_token": "rt1"},
    )
    assert "Authorization" not in headers_post
    assert data_post["client_id"] == "my-client"
    assert data_post["client_secret"] == "my-secret"

    # Public client (no client_secret): client_id in body, no Basic header
    headers_pub, data_pub = integrations._token_request_parts(
        {"client_id": "pub-client", "token_auth_method": "basic"},
        None,
        {"grant_type": "authorization_code", "code": "abc"},
    )
    assert "Authorization" not in headers_pub
    assert data_pub["client_id"] == "pub-client"
    assert "client_secret" not in data_pub


def test_env_integrations_validation() -> None:
    base = {
        "id": "host-svc",
        "name": "Host Service",
        "env_var": "HOST_SVC_TOKEN",
        "config": {
            "authorize_url": "https://host.example.test/oauth/authorize",
            "token_url": "https://host.example.test/oauth/token",
            "client_id": "host-client",
            "refresh_skew": 300,
        },
        "client_secret": "${EXUVIA_HOST_SVC_SECRET}",
    }
    parsed = integrations.env_integrations(
        {
            "EXUVIA_INTEGRATIONS": json.dumps([base]),
            "EXUVIA_HOST_SVC_SECRET": "expanded-secret-val",
        }
    )
    assert "host-svc" in parsed
    assert parsed["host-svc"]["managed"] is True
    assert parsed["host-svc"]["secret"] == "expanded-secret-val"
    assert parsed["host-svc"]["config"]["refresh_skew"] == 300.0

    # Non-EXUVIA_* variable reference rejected
    with pytest.raises(SystemExit, match="EXUVIA_\\*"):
        integrations.env_integrations(
            {"EXUVIA_INTEGRATIONS": json.dumps([{**base, "client_secret": "${HOME}"}]), "HOME": "/tmp"}
        )

    # Unset EXUVIA_* variable rejected
    with pytest.raises(SystemExit, match="is not set"):
        integrations.env_integrations({"EXUVIA_INTEGRATIONS": json.dumps([base])})

    # Duplicate ID rejected
    with pytest.raises(SystemExit, match="duplicate"):
        integrations.env_integrations(
            {
                "EXUVIA_INTEGRATIONS": json.dumps([base, base]),
                "EXUVIA_HOST_SVC_SECRET": "s",
            }
        )

    # Invalid refresh_skew rejected
    bad_skew = {**base, "config": {**base["config"], "refresh_skew": 99999}}
    with pytest.raises(SystemExit, match="refresh_skew"):
        integrations.env_integrations(
            {"EXUVIA_INTEGRATIONS": json.dumps([bad_skew]), "EXUVIA_HOST_SVC_SECRET": "s"}
        )


def test_host_provided_integration_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EXUVIA_HOST_SVC_SECRET", "host-oauth-secret-xyz")
    monkeypatch.setenv(
        "EXUVIA_INTEGRATIONS",
        json.dumps(
            [
                {
                    "id": "broker",
                    "name": "Host Brokerage",
                    "description": "Read-only brokerage data via host OAuth.",
                    "env_var": "BROKER_READ_TOKEN",
                    "config": {
                        "authorize_url": "https://broker.example.test/oauth/authorize",
                        "token_url": "https://broker.example.test/oauth/token",
                        "client_id": "broker-client",
                        "scopes": "read",
                        "pkce": True,
                        "token_auth_method": "basic",
                        "account_url": "https://broker.example.test/oauth/account",
                        "account_field": "label",
                        "refresh_skew": 300,
                    },
                    "client_secret": "${EXUVIA_HOST_SVC_SECRET}",
                }
            ]
        ),
    )

    seen_calls: list[dict[str, Any]] = []
    refresh_state = {"fail_wrapped": False}

    def fake_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/oauth/token":
            body = parse_qs(request.content.decode("utf-8"))
            seen_calls.append({"headers": dict(request.headers), "body": body})
            grant = body.get("grant_type", [""])[0]
            if grant == "authorization_code":
                return httpx.Response(
                    200,
                    json={
                        "access_token": "broker_tok_v1_secret",
                        "refresh_token": "broker_rt_v1",
                        "expires_in": 1800,
                    },
                )
            if grant == "refresh_token":
                if refresh_state["fail_wrapped"]:
                    return httpx.Response(
                        400,
                        json={
                            "error": "unsupported_token_type",
                            "error_description": '400 Bad Request: {"error":"invalid_grant","error_description":"expired"}',
                        },
                    )
                return httpx.Response(
                    200,
                    json={
                        "access_token": "broker_tok_v2_refreshed",
                        "refresh_token": "broker_rt_v2",
                        "expires_in": 1800,
                    },
                )
        if request.url.path == "/oauth/account":
            assert request.headers.get("authorization") == "Bearer broker_tok_v1_secret"
            return httpx.Response(200, json={"label": "alice@broker.test"})
        return httpx.Response(404)

    mock_transport = httpx.MockTransport(fake_handler)
    real_async_client = httpx.AsyncClient
    real_sync_client = httpx.Client
    monkeypatch.setattr(integrations.httpx, "AsyncClient", lambda *a, **kw: real_async_client(transport=mock_transport))
    monkeypatch.setattr(integrations.httpx, "Client", lambda *a, **kw: real_sync_client(transport=mock_transport))

    hub, client = _make_hub(tmp_path, monkeypatch)
    with client:
        assert client.get("/api/me", headers=ALICE).status_code == 200
        assert client.get("/api/me", headers=BOB).status_code == 200

        # Admin sees the host-managed integration without secret leakage, and cannot edit/delete/overwrite it
        admin_items = client.get("/api/admin/integrations", headers=ALICE).json()
        assert len(admin_items) == 1
        assert admin_items[0]["id"] == "broker"
        assert admin_items[0]["managed"] is True
        assert admin_items[0]["has_client_secret"] is True
        assert "host-oauth-secret-xyz" not in json.dumps(admin_items)

        assert client.post("/api/admin/integrations", headers=ALICE, json=_oauth_payload("broker", env_var="X")).status_code == 409
        assert client.put("/api/admin/integrations/broker", headers=ALICE, json=_oauth_payload("broker", env_var="X")).status_code == 409
        assert client.delete("/api/admin/integrations/broker", headers=ALICE).status_code == 409

        # Every project sees it; editor connects their own account
        assert client.post("/api/projects", headers=ALICE, json={"id": "p1", "name": "P1"}).status_code == 200
        src = (
            "import os, exuvia\n"
            "@exuvia.node\n"
            "def check_broker():\n"
            "    tok = os.environ.get('BROKER_READ_TOKEN', '')\n"
            "    return {'prefix': tok[:14], 'has_token': bool(tok)}\n"
        )
        assert client.post("/p/p1/api/nodes", headers=ALICE, json={"name": "check_broker", "kind": "python", "source": src}).status_code == 200

        started = client.post("/api/projects/p1/integrations/broker/start", headers=ALICE).json()
        cb = client.get(f"/api/integrations/broker/callback?code=host-code-1&state={started['state']}", headers=ALICE)
        assert cb.status_code == 200 and "Connected Host Brokerage as alice@broker.test" in cb.text

        # Basic auth sent without duplicate client_id in body
        assert len(seen_calls) == 1
        assert seen_calls[0]["headers"]["authorization"] == "Basic " + base64.b64encode(b"broker-client:host-oauth-secret-xyz").decode("ascii")
        assert "client_id" not in seen_calls[0]["body"]

        # Node run receives token
        assert client.post("/p/p1/api/nodes/check_broker/run", headers=ALICE, json={}).status_code == 200
        r1 = _wait_run(client, "p1", "check_broker", ALICE)
        assert r1["status"] == "success", r1
        val1 = client.get("/p/p1/api/nodes/check_broker/data", headers=ALICE, params={"run_id": r1["id"]}).json()["value"]
        assert val1 == {"prefix": "broker_tok_v1_", "has_token": True}

        # Custom refresh_skew=300 triggers proactive refresh when 200s remain (> default 60s!)
        hub.integrations._q(
            "update project_integrations set expires_at=? where scope=? and integration='broker' and project='p1'",
            (time.time() + 200, hub.integrations.scope),
        )
        assert client.post("/p/p1/api/nodes/check_broker/run", headers=ALICE, json={"force": True}).status_code == 200
        r2 = _wait_run(client, "p1", "check_broker", ALICE, prev=r1["id"])
        assert r2["status"] == "success", r2
        val2 = client.get("/p/p1/api/nodes/check_broker/data", headers=ALICE, params={"run_id": r2["id"]}).json()["value"]
        assert val2 == {"prefix": "broker_tok_v2_", "has_token": True}
        assert len(seen_calls) == 2

        # Hub export + restore preserves per-project connection for host-managed integration
        exported = client.get("/api/hub/export", headers=ALICE).content
        assert client.delete("/api/projects/p1/integrations/broker", headers=ALICE).status_code == 200
        assert client.get("/api/projects/p1/integrations", headers=ALICE).json()[0]["connected"] is False
        assert client.post("/api/hub/import", content=exported, headers=ALICE).status_code == 200
        assert client.get("/api/projects/p1/integrations", headers=ALICE).json()[0]["connected"] is True

        # Wrapped invalid_grant refresh failure surfaces invalid_grant cleanly
        refresh_state["fail_wrapped"] = True
        hub.integrations._q(
            "update project_integrations set expires_at=? where scope=? and integration='broker' and project='p1'",
            (time.time() - 5, hub.integrations.scope),
        )
        # Before refresh failure, expired access token with decryptable refresh token stays readable=True,
        # while a wrong keyring reports readable=False.
        has_cat, by_proj = hub.integrations.connected_by_project()
        assert has_cat is True and by_proj == {"p1": ["broker"]}
        idle_rows = hub.integrations.secrets("p1", hub.keyring)
        assert len(idle_rows) == 1
        assert idle_rows[0]["readable"] is True and idle_rows[0]["value"] is None and idle_rows[0]["auto_refresh"] is True
        wrong_key = envvars.Keyring(tmp_path / "wrong_key", environ={"EXUVIA_SECRETS_KEY": envvars.new_key()})
        unreadable_rows = hub.integrations.secrets("p1", wrong_key)
        assert len(unreadable_rows) == 1 and unreadable_rows[0]["readable"] is False

        hub.integrations.refresh_expiring("p1", hub.keyring)
        plist = client.get("/api/projects/p1/integrations", headers=ALICE).json()
        assert plist[0]["needs_reconnect"] is True
        assert "invalid_grant" in (plist[0]["refresh_error"] or "")
        failed_rows = hub.integrations.secrets("p1", hub.keyring)
        assert len(failed_rows) == 1 and failed_rows[0]["readable"] is False and failed_rows[0]["expired"] is True


def test_integration_spec_validation() -> None:
    base = {
        "authorize_url": "https://auth.example.com/authorize",
        "token_url": "https://auth.example.com/token",
        "client_id": "cid",
    }
    openapi = {"openapi": "3.1.0", "info": {"title": "Acme", "version": "1.0"}, "paths": {"/items": {"get": {}}}}
    cfg_dict = integrations.validate_config("oauth", {**base, "spec": openapi})
    assert cfg_dict["spec"] == openapi

    cfg_md = integrations.validate_config("oauth", {**base, "spec": "# Acme API\nGET /items"})
    assert cfg_md["spec"] == "# Acme API\nGET /items"

    cfg_url = integrations.validate_config("oauth", {**base, "spec_url": "https://api.example.com/openapi.json"})
    assert cfg_url["spec_url"] == "https://api.example.com/openapi.json"

    with pytest.raises(ValueError, match="Spec must be a JSON object"):
        integrations.validate_config("oauth", {**base, "spec": ["not", "an", "object"]})

    with pytest.raises(ValueError, match="at most"):
        integrations.validate_config("oauth", {**base, "spec": "x" * (integrations.MAX_SPEC_BYTES + 1)})

    with pytest.raises(ValueError, match="Spec URL"):
        integrations.validate_config("oauth", {**base, "spec_url": "ftp://api.example.com/openapi.json"})


def test_describe_integration_inline_and_url_over_http_agent_and_mcp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_ADMINS", "alice@example.com")
    monkeypatch.setenv("EXUVIA_PUBLIC_URL", "https://hub.example.com")
    monkeypatch.setenv("EXUVIA_SECRETS_KEY", envvars.new_key())

    spec_state = {"calls": 0, "status": 200, "auth_headers": [], "oversize": False}
    live_openapi = {
        "openapi": "3.1.0",
        "info": {"title": "Broker API", "version": "1.0.0"},
        "paths": {
            "/api/positions": {
                "get": {
                    "summary": "List open positions",
                    "parameters": [{"name": "account", "in": "query", "schema": {"type": "string"}}],
                }
            }
        },
    }

    class SpecHandler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:
            pass

        def do_GET(self) -> None:
            spec_state["calls"] += 1
            spec_state["auth_headers"].append(self.headers.get("Authorization"))
            if spec_state["oversize"]:
                body = b"x" * (integrations.MAX_SPEC_BYTES + 64)
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path == "/openapi.json":
                body = json.dumps(live_openapi).encode()
                self.send_response(spec_state["status"])
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), SpecHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    base_url = f"http://127.0.0.1:{srv.server_port}"

    inline_spec = {"openapi": "3.1.0", "info": {"title": "CRM", "version": "1.0"}, "paths": {"/contacts": {"get": {}}}}
    monkeypatch.setenv(
        "EXUVIA_INTEGRATIONS",
        json.dumps(
            [
                {
                    "id": "broker",
                    "name": "Broker API",
                    "description": "Read-only broker data.",
                    "env_var": "BROKER_TOKEN",
                    "config": {
                        "authorize_url": f"{base_url}/authorize",
                        "token_url": f"{base_url}/token",
                        "client_id": "cid",
                        "spec_url": f"{base_url}/openapi.json",
                    },
                },
                {
                    "id": "crm",
                    "name": "CRM",
                    "description": "Contacts API.",
                    "env_var": "CRM_TOKEN",
                    "config": {
                        "authorize_url": f"{base_url}/authorize",
                        "token_url": f"{base_url}/token",
                        "client_id": "cid2",
                        "spec": inline_spec,
                    },
                },
                {
                    "id": "plain",
                    "name": "Plain",
                    "env_var": "PLAIN_TOKEN",
                    "config": {
                        "authorize_url": f"{base_url}/authorize",
                        "token_url": f"{base_url}/token",
                        "client_id": "cid3",
                    },
                },
            ]
        ),
    )

    try:
        hub, client = _make_hub(tmp_path, monkeypatch)
        with client:
            assert client.post("/api/projects", json={"id": "p1", "name": "P1"}, headers=ALICE).status_code == 200
            hub.integrations.save_connection(
                "broker", "p1", hub.keyring, access_token="secret-tok-123", account="alice@example.com", by="Alice"
            )

            # Guide mentions describe_integration(id=...) only for integrations with a spec
            guide = client.get("/p/p1/api/guide", headers=ALICE).json()["instructions"]
            assert "describe_integration(id='broker')" in guide
            assert "describe_integration(id='crm')" in guide
            assert "describe_integration(id='plain')" not in guide

            # list_env marks has_spec=True for broker and crm, omitted for plain
            env_res = client.post("/p/p1/api/tools/list_env", json={}, headers=ALICE)
            assert env_res.status_code == 200
            env_data = json.loads(env_res.json()["text"])
            by_id = {it["id"]: it for it in env_data["integrations"]}
            assert by_id["broker"].get("has_spec") is True
            assert by_id["crm"].get("has_spec") is True
            assert "has_spec" not in by_id["plain"]

            # HTTP spec endpoint (spec_url fetched live, cached on repeat, no credentials sent, no token leaked)
            r1 = client.get("/api/projects/p1/integrations/broker/spec", headers=ALICE)
            assert r1.status_code == 200
            d1 = r1.json()
            assert d1["id"] == "broker"
            assert d1["connected"] is True
            assert d1["account"] == "alice@example.com"
            assert d1["has_spec"] is True
            assert d1["spec_source"] == "url"
            assert d1["spec"] == live_openapi
            assert "secret-tok-123" not in json.dumps(d1)
            assert spec_state["calls"] == 1
            assert spec_state["auth_headers"] == [None]

            # Cached on second call
            r2 = client.get("/api/projects/p1/integrations/broker/spec", headers=ALICE)
            assert r2.status_code == 200
            assert r2.json()["spec"] == live_openapi
            assert spec_state["calls"] == 1

            # Inline spec works with zero HTTP calls
            r_crm = client.get("/api/projects/p1/integrations/crm/spec", headers=ALICE)
            assert r_crm.status_code == 200
            assert r_crm.json()["spec_source"] == "inline"
            assert r_crm.json()["spec"] == inline_spec

            # Integration without spec returns has_spec=False, spec=None
            r_plain = client.get("/api/projects/p1/integrations/plain/spec", headers=ALICE)
            assert r_plain.status_code == 200
            assert r_plain.json()["has_spec"] is False
            assert r_plain.json()["spec"] is None

            # Unknown id -> 404
            assert client.get("/api/projects/p1/integrations/missing/spec", headers=ALICE).status_code == 404

            # MCP /mcp exposes describe_integration as a read-only tool and returns the spec
            def _mcp_json(resp: httpx.Response) -> dict[str, Any]:
                if "text/event-stream" in (resp.headers.get("content-type") or ""):
                    for line in resp.text.splitlines():
                        if line.startswith("data: "):
                            return json.loads(line[6:])
                return resp.json()

            mcp_headers = {**ALICE, "Accept": "application/json, text/event-stream"}
            tools_res = client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                headers=mcp_headers,
            )
            assert tools_res.status_code == 200
            mcp_tools = _mcp_json(tools_res)["result"]["tools"]
            tool_by_name = {t["name"]: t for t in mcp_tools}
            assert "describe_integration" in tool_by_name
            # On a hub, describe_integration takes `project` optionally so agents can inspect specs hub-wide.
            desc_schema = tool_by_name["describe_integration"]["inputSchema"]
            assert "project" in desc_schema["properties"]
            assert "project" not in desc_schema["required"]
            assert "id" in desc_schema["required"]

            # Hub initialize instructions and list_projects surface the configured integration catalog
            init_res = client.post(
                "/mcp",
                json={
                    "jsonrpc": "2.0",
                    "id": 10,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {},
                        "clientInfo": {"name": "test", "version": "1.0"},
                    },
                },
                headers=mcp_headers,
            )
            assert init_res.status_code == 200
            init_instructions = _mcp_json(init_res)["result"]["instructions"]
            assert "Hub integrations" in init_instructions
            assert "`broker`" in init_instructions and "`crm`" in init_instructions

            lp_res = client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 11, "method": "tools/call", "params": {"name": "list_projects", "arguments": {}}},
                headers=mcp_headers,
            )
            assert lp_res.status_code == 200
            lp_payload = json.loads(_mcp_json(lp_res)["result"]["content"][0]["text"])
            assert [it["id"] for it in lp_payload["integrations"]] == ["broker", "crm", "plain"]
            assert lp_payload["integrations"][0]["has_spec"] is True
            assert "has_spec" not in lp_payload["integrations"][2]

            # HTTP GET /api/projects also includes the hub integration catalog
            proj_http = client.get("/api/projects", headers=ALICE).json()
            assert [it["id"] for it in proj_http["integrations"]] == ["broker", "crm", "plain"]

            # Hub-level HTTP spec endpoint works without a project
            hub_spec_res = client.get("/api/integrations/broker/spec", headers=ALICE)
            assert hub_spec_res.status_code == 200
            hub_spec = hub_spec_res.json()
            assert hub_spec["id"] == "broker"
            assert hub_spec["spec"] == live_openapi
            assert "connected" not in hub_spec
            assert "secret-tok-123" not in json.dumps(hub_spec)

            # MCP describe_integration without `project` returns the hub-level spec (no project selection needed)
            hub_call_res = client.post(
                "/mcp",
                json={
                    "jsonrpc": "2.0",
                    "id": 12,
                    "method": "tools/call",
                    "params": {"name": "describe_integration", "arguments": {"id": "broker"}},
                },
                headers=mcp_headers,
            )
            assert hub_call_res.status_code == 200
            hub_call_payload = _mcp_json(hub_call_res)["result"]
            assert hub_call_payload.get("isError") is not True
            hub_spec_from_mcp = json.loads(hub_call_payload["content"][0]["text"])
            assert hub_spec_from_mcp["spec"] == live_openapi
            assert "connected" not in hub_spec_from_mcp

            # Unknown MCP tool name returns unknown tool (never CONFIRM_PROJECT)
            unknown_res = client.post(
                "/mcp",
                json={
                    "jsonrpc": "2.0",
                    "id": 13,
                    "method": "tools/call",
                    "params": {"name": "nonexistent_tool", "arguments": {"project": "p1"}},
                },
                headers=mcp_headers,
            )
            assert unknown_res.status_code == 200
            unknown_payload = _mcp_json(unknown_res)["result"]
            assert unknown_payload["isError"] is True
            unknown_text = unknown_payload["content"][0]["text"]
            assert "unknown tool: nonexistent_tool" in unknown_text
            assert "CONFIRM_PROJECT" not in unknown_text

            call_res = client.post(
                "/mcp",
                json={
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "describe_integration", "arguments": {"project": "p1", "id": "broker"}},
                },
                headers=mcp_headers,
            )
            assert call_res.status_code == 200
            call_payload = _mcp_json(call_res)["result"]
            assert call_payload.get("isError") is not True
            spec_from_mcp = json.loads(call_payload["content"][0]["text"])
            assert spec_from_mcp["spec"] == live_openapi
            assert spec_from_mcp["connected"] is True

            # Error handling: non-200 and oversized spec_url surface spec_error cleanly without crashing
            hub.integrations._clear_spec_cache()
            spec_state["status"] = 502
            err_res = client.get("/api/projects/p1/integrations/broker/spec", headers=ALICE)
            assert err_res.status_code == 200
            assert err_res.json()["spec"] is None
            assert "502" in err_res.json()["spec_error"]

            spec_state["status"] = 200
            spec_state["oversize"] = True
            big_res = client.get("/api/projects/p1/integrations/broker/spec", headers=ALICE)
            assert big_res.status_code == 200
            assert big_res.json()["spec"] is None
            assert "bytes" in big_res.json()["spec_error"]
    finally:
        srv.shutdown()


def test_integration_plugins_dcr_install_manifest_export_and_companion_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dcr_calls: list[dict[str, Any]] = []
    manifest_payload: dict[str, Any] = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            if self.path == "/manifest.json":
                raw = json.dumps(manifest_payload).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self) -> None:
            if self.path == "/oauth2/register":
                length = int(self.headers.get("Content-Length") or "0")
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                dcr_calls.append(body)
                resp = json.dumps(
                    {
                        "client_id": "dcr-registered-client-123",
                        "token_endpoint_auth_method": body.get("token_endpoint_auth_method", "none"),
                        "redirect_uris": body.get("redirect_uris", []),
                        "scope": body.get("scope", ""),
                    }
                ).encode()
                self.send_response(201)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return
            self.send_response(404)
            self.end_headers()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    manifest_payload.update(
        {
            "schema_version": 1,
            "id": "demo-broker",
            "name": "Demo Broker",
            "description": "Demo OAuth 2.1 broker plugin",
            "mode": "oauth",
            "env_var": "DEMO_BROKER_TOKEN",
            "config": {
                "authorize_url": f"{base}/oauth2/authorize",
                "token_url": f"{base}/oauth2/token",
                "registration_url": f"{base}/oauth2/register",
                "scopes": "quote:read trade:read",
                "pkce": True,
                "token_auth_method": "post",
                "env": {"DEMO_BROKER_API": base},
                "setup_notes": "Auto-registers via RFC 7591.",
                "packages": ["httpx"],
            },
        }
    )
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        hub, client = _make_hub(tmp_path, monkeypatch)
        with client:
            assert client.get("/api/me", headers=ALICE).status_code == 200
            assert client.get("/api/me", headers=BOB).status_code == 200

            # Non-admin denied on plugin catalog & install
            assert client.get("/api/admin/integrations/plugins", headers=BOB).status_code == 403
            assert client.post("/api/admin/integrations/install", headers=BOB, json={"plugin": "moomoo"}).status_code == 403

            # Bundled Moomoo plugin is discovered out of the box
            plugins_res = client.get("/api/admin/integrations/plugins", headers=ALICE)
            assert plugins_res.status_code == 200, plugins_res.text
            plugins = plugins_res.json()
            moomoo = next((p for p in plugins if p["id"] == "moomoo"), None)
            assert moomoo is not None
            assert moomoo["env_var"] == "MOOMOO_ACCESS_TOKEN"
            assert moomoo["supports_dcr"] is True
            assert moomoo["needs_client_id"] is False
            assert moomoo["installed"] is False
            assert moomoo["config"]["registration_url"] == "https://webapi.moomoo.com/oauth2/register"
            assert moomoo["config"]["scopes"] == "quote:read trade:read"
            assert moomoo["config"]["env"] == {"MOOMOO_API": "https://webapi.moomoo.com"}
            assert moomoo["config"]["spec_url"] == "https://open.moomoo.com/llms.txt"
            assert moomoo["callback_url"] == "https://hub.example.test/api/integrations/moomoo/callback"

            # Preview a remote manifest URL
            prev_res = client.post(
                "/api/admin/integrations/preview",
                headers=ALICE,
                json={"url": f"{base}/manifest.json"},
            )
            assert prev_res.status_code == 200, prev_res.text
            prev = prev_res.json()
            assert prev["id"] == "demo-broker"
            assert prev["supports_dcr"] is True
            assert prev["callback_url"] == "https://hub.example.test/api/integrations/demo-broker/callback"

            # Install from remote URL triggers RFC 7591 Dynamic Client Registration automatically
            inst_res = client.post(
                "/api/admin/integrations/install",
                headers=ALICE,
                json={"url": f"{base}/manifest.json"},
            )
            assert inst_res.status_code == 200, inst_res.text
            inst_body = inst_res.json()
            assert inst_body["installed"]["id"] == "demo-broker"
            assert inst_body["installed"]["registered"] is True
            assert len(dcr_calls) == 1
            assert dcr_calls[0]["redirect_uris"] == ["https://hub.example.test/api/integrations/demo-broker/callback"]
            assert dcr_calls[0]["token_endpoint_auth_method"] == "none"
            assert dcr_calls[0]["scope"] == "quote:read trade:read"

            saved = next(i for i in inst_body["integrations"] if i["id"] == "demo-broker")
            assert saved["config"]["client_id"] == "dcr-registered-client-123"
            assert saved["config"]["env"] == {"DEMO_BROKER_API": base}
            assert saved["has_client_secret"] is False

            # Export manifest strips client_id and secrets, and round-trips through validate_manifest
            exp_res = client.get("/api/admin/integrations/demo-broker/manifest", headers=ALICE)
            assert exp_res.status_code == 200, exp_res.text
            exported = exp_res.json()
            assert "client_id" not in exported["config"]
            assert "client_secret" not in exported
            assert exported["config"]["env"] == {"DEMO_BROKER_API": base}
            revalidated = integrations.validate_manifest(exported)
            assert revalidated["id"] == "demo-broker"
            assert revalidated["supports_dcr"] is True

            # Non-DCR inline manifest requires client_id, then installs cleanly with one
            manual_manifest = {
                "schema_version": 1,
                "id": "manual-app",
                "name": "Manual App",
                "env_var": "MANUAL_APP_TOKEN",
                "config": {
                    "authorize_url": "https://manual.example.test/oauth/authorize",
                    "token_url": "https://manual.example.test/oauth/token",
                    "scopes": "read",
                    "env": {"MANUAL_APP_URL": "https://manual.example.test"},
                },
            }
            missing_cid = client.post(
                "/api/admin/integrations/install",
                headers=ALICE,
                json={"manifest": manual_manifest},
            )
            assert missing_cid.status_code == 400
            with_cid = client.post(
                "/api/admin/integrations/install",
                headers=ALICE,
                json={"manifest": manual_manifest, "client_id": "manual-cid", "client_secret": "manual-secret"},
            )
            assert with_cid.status_code == 200, with_cid.text
            assert with_cid.json()["installed"]["registered"] is False
            # Export never leaks client_secret or client_id
            exp_manual = client.get("/api/admin/integrations/manual-app/manifest", headers=ALICE).json()
            assert "manual-secret" not in json.dumps(exp_manual)
            assert "manual-cid" not in json.dumps(exp_manual)

            # Companion env validation rejects EXUVIA_* and primary env_var collisions
            bad_env = client.post(
                "/api/admin/integrations/install",
                headers=ALICE,
                json={
                    "manifest": {
                        **manual_manifest,
                        "id": "bad-env",
                        "config": {**manual_manifest["config"], "env": {"EXUVIA_FOO": "1"}},
                    },
                    "client_id": "cid",
                },
            )
            assert bad_env.status_code == 400
            collide_env = client.post(
                "/api/admin/integrations/install",
                headers=ALICE,
                json={
                    "manifest": {
                        **manual_manifest,
                        "id": "collide-env",
                        "config": {**manual_manifest["config"], "env": {"MANUAL_APP_TOKEN": "oops"}},
                    },
                    "client_id": "cid",
                },
            )
            assert collide_env.status_code == 400

            # Connecting a project exposes both the redacted secret token AND non-secret companion env to node runs
            assert client.post("/api/projects", headers=ALICE, json={"id": "p1"}).status_code == 200
            hub.integrations.save_connection(
                "demo-broker",
                "p1",
                hub.keyring,
                access_token="super-secret-broker-access-token",
                refresh_token="super-secret-broker-refresh",
                expires_at=time.time() + 3600,
                account="alice-broker",
                by="alice",
            )
            hub.env_changed(["p1"])

            # describe_integration surfaces companion env, setup_notes, and packages without secrets
            desc_res = client.get("/api/projects/p1/integrations/demo-broker/spec", headers=ALICE)
            assert desc_res.status_code == 200
            desc = desc_res.json()
            assert desc["env"] == {"DEMO_BROKER_API": base}
            assert desc["setup_notes"] == "Auto-registers via RFC 7591."
            assert desc["packages"] == ["httpx"]
            assert "super-secret-broker-access-token" not in json.dumps(desc)

            # Node run receives both DEMO_BROKER_TOKEN (redacted in logs) and DEMO_BROKER_API (plain)
            code = (
                "import os\n"
                "import exuvia\n\n"
                "@exuvia.node()\n"
                "def check_env():\n"
                '    print("token:", os.environ["DEMO_BROKER_TOKEN"])\n'
                '    print("api:", os.environ["DEMO_BROKER_API"])\n'
                '    return {"api": os.environ["DEMO_BROKER_API"], "tok_len": len(os.environ["DEMO_BROKER_TOKEN"])}\n'
            )
            assert (
                client.post(
                    "/p/p1/api/nodes",
                    headers=ALICE,
                    json={"name": "check_env", "kind": "python", "source": code},
                ).status_code
                == 200
            )
            assert client.post("/p/p1/api/nodes/check_env/run", headers=ALICE, json={}).status_code == 200
            run = _wait_run(client, "p1", "check_env", ALICE)
            assert run["status"] == "success", run
            run_log = client.get(f"/p/p1/api/runs/{run['id']}", headers=ALICE).json()["log"]
            assert "super-secret-broker-access-token" not in run_log
            assert base in run_log
            out = client.get("/p/p1/api/nodes/check_env/data", headers=ALICE, params={"run_id": run["id"]}).json()
            assert out["value"] == {"api": base, "tok_len": len("super-secret-broker-access-token")}
    finally:
        srv.shutdown()


def test_plugin_and_connector_entry_point_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from exuvia import attach

    valid_ep = SimpleNamespace(
        name="custom-ep",
        dist=SimpleNamespace(name="exuvia-plugin-custom"),
        load=lambda: {
            "schema_version": 1,
            "id": "custom-ep",
            "name": "Custom EntryPoint",
            "env_var": "CUSTOM_EP_TOKEN",
            "config": {
                "authorize_url": "https://custom.example.test/authorize",
                "token_url": "https://custom.example.test/token",
            },
        },
    )
    broken_ep = SimpleNamespace(
        name="broken-ep",
        dist=SimpleNamespace(name="broken-pkg"),
        load=lambda: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    monkeypatch.setattr(
        integrations.importlib.metadata,
        "entry_points",
        lambda *, group="": [valid_ep, broken_ep] if group == integrations.PLUGIN_ENTRY_POINT_GROUP else [],
    )
    plugins = integrations.discover_plugins()
    by_id = {p["id"]: p for p in plugins}
    assert "moomoo" in by_id
    assert "custom-ep" in by_id
    assert by_id["custom-ep"]["source"] == "package:exuvia-plugin-custom"
    assert "broken-ep" not in by_id

    # External DuckDB connector discovered via exuvia.connectors entry point
    class FakeConnector(attach.Connector):
        def attach(self, con: Any, alias: str) -> None:
            return None

    conn_ep = SimpleNamespace(name="fake_ext", load=lambda: FakeConnector)
    monkeypatch.setattr(
        attach.importlib.metadata,
        "entry_points",
        lambda *, group="": [conn_ep] if group == attach.CONNECTOR_ENTRY_POINT_GROUP else [],
    )
    loaded = attach.load("fake_ext")
    assert isinstance(loaded, FakeConnector)


def test_fetch_manifest_url_errors_are_actionable(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    real = httpx.AsyncClient

    def _mock_client(handler):
        monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler)))

    _mock_client(lambda req: httpx.Response(302, headers={"Location": "https://raw.githubusercontent.com/x/y.json"}))
    with pytest.raises(ValueError, match=r"redirected \(HTTP 302\).*direct raw JSON URL"):
        asyncio.run(integrations.fetch_manifest_url("https://github.com/example/plugin.json"))

    def _connect_error(req):
        raise httpx.ConnectError("blocked", request=req)

    _mock_client(_connect_error)
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example.test:8080")
    with pytest.raises(ValueError, match=r"Could not reach manifest URL: ConnectError\..*proxy\.example\.test"):
        asyncio.run(integrations.fetch_manifest_url("https://raw.githubusercontent.com/example/plugin.json"))


def test_bundled_schwab_plugin() -> None:
    plugins = {p["id"]: p for p in integrations.discover_plugins()}
    assert "schwab" in plugins
    schwab = plugins["schwab"]
    assert schwab["name"] == "Charles Schwab"
    assert schwab["mode"] == "oauth"
    assert schwab["env_var"] == "SCHWAB_ACCESS_TOKEN"
    cfg = schwab["config"]
    assert cfg["authorize_url"] == "https://api.schwabapi.com/v1/oauth/authorize"
    assert cfg["token_url"] == "https://api.schwabapi.com/v1/oauth/token"
    assert cfg["scopes"] == "api"
    assert cfg["pkce"] is False
    assert cfg["token_auth_method"] == "basic"
    assert cfg["env"] == {"SCHWAB_API": "https://api.schwabapi.com"}
    assert "httpx" in cfg["packages"]





def test_editors_see_what_the_hub_could_install_and_nothing_of_its_setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(integrations.PLUGINS_ENV, json.dumps([
        {"id": "globex", "name": "Globex", "description": "Orders.", "env_var": "GLOBEX_TOKEN",
         "config": {"authorize_url": "https://gateway.internal.test/a", "token_url": "https://gateway.internal.test/t", "client_id": "c"}},
    ]))
    _hub, client = _make_hub(tmp_path, monkeypatch)
    with client:
        assert client.get("/api/me", headers=ALICE).status_code == 200
        bob_uid = client.get("/api/me", headers=BOB).json()["user"]["uid"]
        assert client.post("/api/projects", headers=ALICE, json={"id": "p1", "name": "P1", "access": "private"}).status_code == 200
        assert client.put("/api/projects/p1/sharing/people", headers=ALICE, json={"user": bob_uid, "role": "editor"}).status_code == 200

        url = "/api/projects/p1/integrations/available"
        assert client.get(url, headers=ALICE).json()["can_install"] is True
        seen = client.get(url, headers=BOB)
        assert seen.json()["can_install"] is False
        assert {"id": "globex", "name": "Globex", "description": "Orders."} in seen.json()["plugins"]
        assert {"alpaca", "bigquery", "moomoo", "schwab"} <= {p["id"] for p in seen.json()["plugins"]}
        assert "gateway.internal" not in seen.text and "client_id" not in seen.text

        # Installed: it is among the project's integrations instead.
        done = client.post("/api/admin/integrations/install", headers=ALICE, json={"plugin": "globex"})
        assert done.status_code == 200, done.text
        assert "globex" not in {p["id"] for p in client.get(url, headers=BOB).json()["plugins"]}
        assert "globex" in {i["id"] for i in client.get("/api/projects/p1/integrations", headers=BOB).json()}


@pytest.mark.parametrize("plugin", ["bigquery", "google_sheets"])
def test_a_google_permission_left_unticked_is_not_a_connection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, plugin: str) -> None:
    """Google gives a token for what a person ticked: one without the plugin's permission connected all the same (#837)."""
    hub, client = _make_hub(tmp_path, monkeypatch)
    account = "openid https://www.googleapis.com/auth/userinfo.email"
    wanted = next(p for p in integrations.discover_plugins() if p["id"] == plugin)["config"]["scopes"].split()[0]
    granted: list[str | None] = [account, f"{account} {wanted}", None]

    def google(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/token":
            scope = granted.pop(0)
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3599, **({"scope": scope} if scope else {})})
        return httpx.Response(200, json={"email": "alice@example.test"})

    real = httpx.AsyncClient
    monkeypatch.setattr(integrations.httpx, "AsyncClient", lambda *a, **kw: real(transport=httpx.MockTransport(google)))
    with client:
        assert client.get("/api/me", headers=ALICE).status_code == 200
        body = {"plugin": plugin, "client_id": "made-up", "client_secret": "made-up"}
        assert client.post("/api/admin/integrations/install", headers=ALICE, json=body).status_code == 200
        assert client.post("/api/projects", headers=ALICE, json={"id": "p1", "name": "P1"}).status_code == 200

        def connect() -> tuple[str, bool]:
            url = client.post(f"/api/projects/p1/integrations/{plugin}/start", headers=ALICE).json()["url"]
            query = parse_qs(urlsplit(url).query)
            assert query["prompt"] == ["select_account consent"]
            page = client.get(f"/api/integrations/{plugin}/callback?code=c&state={query['state'][0]}", headers=ALICE).text
            return page, client.get("/api/projects/p1/integrations", headers=ALICE).json()[0]["connected"]

        page, connected = connect()
        assert not connected and "leave every box ticked" in page and wanted.rsplit("/", 1)[-1] in page
        assert connect()[1] is True
        assert connect()[1] is True, "an answer that names no scopes gave what was asked"


def test_agent_setup_manifest_and_bundled_plugins() -> None:
    """Every bundled plugin requiring provider app setup ships browser-automation agent instructions,
    and custom manifests preserve config.agent_setup through validation and export."""
    bundled = integrations.discover_plugins()
    client_plugins = [p for p in bundled if p["needs_client_id"]]
    assert {p["id"] for p in client_plugins} >= {"alpaca", "bigquery", "google_sheets", "schwab"}
    for plugin in client_plugins:
        prompt = plugin["config"].get("agent_setup", "")
        assert "browser automation" in prompt.lower(), plugin["id"]
        assert "{callback_url}" in prompt, plugin["id"]
        assert "{hub_url}" in prompt, plugin["id"]

    # Top-level alias and config field both survive validation and export, truncated to MAX_AGENT_SETUP.
    raw = {
        "schema_version": 1,
        "id": "custom",
        "name": "Custom",
        "env_var": "CUSTOM_TOKEN",
        "agent_setup": "  Use browser automation at https://example.com with {callback_url}.  ",
        "config": {
            "authorize_url": "https://example.com/oauth/authorize",
            "token_url": "https://example.com/oauth/token",
        },
    }
    manifest = integrations.validate_manifest(raw)
    assert manifest["config"]["agent_setup"] == "Use browser automation at https://example.com with {callback_url}."
    exported = integrations.export_manifest(manifest)
    assert exported["config"]["agent_setup"] == manifest["config"]["agent_setup"]

    long_raw = {**raw, "agent_setup": "x" * (integrations.MAX_AGENT_SETUP + 200)}
    assert len(integrations.validate_manifest(long_raw)["config"]["agent_setup"]) == integrations.MAX_AGENT_SETUP
