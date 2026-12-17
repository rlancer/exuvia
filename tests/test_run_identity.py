"""Tests for external service run-identity verification (#577)."""

from __future__ import annotations

import base64
import json
import socket
import sys
import tarfile
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

from exuvia import run_identity, transfer
from exuvia.executor_service import create_executor_app
from exuvia.server import create_hub_app

# Allow importing the mock external gateway from examples/run_identity/.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples" / "run_identity"))
from gateway import create_mock_gateway


AUD_A = "https://service-a.local"
AUD_B = "https://service-b.local"


def _user_headers(name: str) -> dict[str, str]:
    return {"X-Forwarded-User": name, "X-Forwarded-Email": f"{name}@example.com"}


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _start_uvicorn(app, port: int) -> uvicorn.Server:
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=srv.run, daemon=True).start()
    deadline = time.time() + 10.0
    while not srv.started and time.time() < deadline:
        time.sleep(0.05)
    assert srv.started
    return srv


def _wait_runs(client: TestClient, project: str, node: str, headers: dict[str, str], want_count: int) -> list[dict]:
    deadline = time.time() + 20.0
    while time.time() < deadline:
        runs = client.get(f"/p/{project}/api/nodes/{node}/runs", headers=headers).json()
        if len(runs) >= want_count and runs[0]["status"] in ("success", "failed", "cached", "skipped"):
            return runs
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {want_count} completed runs of {node}")


def _tamper_claim(token: str, **updates) -> str:
    h, p, s = token.split(".")
    pad = "=" * (-len(p) % 4)
    payload = json.loads(base64.urlsafe_b64decode(p + pad))
    payload.update(updates)
    new_p = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).rstrip(b"=").decode()
    return f"{h}.{new_p}.{s}"


def test_run_identity_disabled_by_default(monkeypatch, tmp_path):
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.delenv("EXUVIA_RUN_IDENTITY_AUDIENCES", raising=False)
    app = create_hub_app(tmp_path / "hub")
    alice_h = _user_headers("alice")
    with TestClient(app) as client:
        me = client.get("/api/me", headers=alice_h).json()
        assert me["run_identity"] == {"enabled": False}
        assert client.get("/.well-known/jwks.json").status_code == 404
        assert client.get("/api/identity/jwks").status_code == 404
        assert client.post("/api/identity/verify", json={"token": "a.b.c", "audience": AUD_A}).status_code == 404

        assert client.post("/api/projects", json={"id": "p", "name": "P"}, headers=alice_h).status_code == 200
        assert client.put(
            "/p/p/api/nodes/n",
            json={"source": f"import exuvia\n\n@exuvia.node()\ndef n():\n    return exuvia.identity_token({AUD_A!r})\n"},
            headers=alice_h,
        ).status_code == 200
        res = client.post("/p/p/api/nodes/n/run", json={"wait": 15}, headers=alice_h).json()
        assert not res["ok"]
        run = client.get("/p/p/api/nodes/n/runs", headers=alice_h).json()[0]
        assert "RunIdentityError" in (run["error"] or "")


def test_jwt_verification_rejects_expired_altered_wrong_audience_and_key_rotation(tmp_path):
    from exuvia.users import User

    pem_old = run_identity.generate_signing_key_pem()
    pem_new = run_identity.generate_signing_key_pem()
    alice = User(id="u-alice", name="alice", email="alice@example.com", role="member", disabled=False, created_at=0, last_seen=0)

    issuer_old = run_identity.from_env(
        tmp_path,
        environ={
            "EXUVIA_RUN_IDENTITY_AUDIENCES": f"{AUD_A},{AUD_B}",
            "EXUVIA_RUN_IDENTITY_ISSUER": "https://hub.example.com",
            "EXUVIA_RUN_IDENTITY_TTL": "10",
            "EXUVIA_RUN_IDENTITY_KEY": pem_old,
        },
    )
    assert issuer_old is not None
    jwks_old = issuer_old.jwks()
    # Public JWKS must never contain private key component 'd'.
    assert all("d" not in k for k in jwks_old["keys"])

    t0 = 1_700_000_000.0
    tok = issuer_old.mint(
        user=alice, project="proj", node="sync", run_id="run1", attempt=1,
        trigger="manual", delegated=False, audience=AUD_A, now=t0,
    )
    claims = run_identity.verify_token(tok, jwks_old, audience=AUD_A, issuer="https://hub.example.com", now=t0 + 5)
    assert claims["sub"] == "u-alice"
    assert claims["project"] == "proj"
    assert claims["node"] == "sync"
    assert claims["run_id"] == "run1"
    assert claims["attempt"] == 1
    assert claims["trigger"] == "manual"
    assert claims["delegated"] is False

    # Expired token rejected.
    with pytest.raises(run_identity.TokenVerificationError, match="expired"):
        run_identity.verify_token(tok, jwks_old, audience=AUD_A, issuer="https://hub.example.com", now=t0 + 10)

    # Wrong audience rejected.
    with pytest.raises(run_identity.TokenVerificationError, match="audience"):
        run_identity.verify_token(tok, jwks_old, audience=AUD_B, issuer="https://hub.example.com", now=t0 + 5)

    # Wrong issuer rejected.
    with pytest.raises(run_identity.TokenVerificationError, match="issuer"):
        run_identity.verify_token(tok, jwks_old, audience=AUD_A, issuer="https://other.example.com", now=t0 + 5)

    # Altered payload rejected.
    tampered = _tamper_claim(tok, sub="u-bob")
    with pytest.raises(run_identity.TokenVerificationError, match="signature"):
        run_identity.verify_token(tampered, jwks_old, audience=AUD_A, issuer="https://hub.example.com", now=t0 + 5)

    # Algorithm downgrade ("none") rejected.
    none_hdr = base64.urlsafe_b64encode(b'{"alg":"none","typ":"JWT"}').rstrip(b"=").decode()
    _, p_seg, s_seg = tok.split(".")
    with pytest.raises(run_identity.TokenVerificationError, match="algorithm"):
        run_identity.verify_token(f"{none_hdr}.{p_seg}.{s_seg}", jwks_old, audience=AUD_A, now=t0 + 5)

    # Key rotation: issuer with [new, old] signs with new key and verifies both old and new tokens.
    issuer_rot = run_identity.from_env(
        tmp_path,
        environ={
            "EXUVIA_RUN_IDENTITY_AUDIENCES": AUD_A,
            "EXUVIA_RUN_IDENTITY_ISSUER": "https://hub.example.com",
            "EXUVIA_RUN_IDENTITY_TTL": "60",
            "EXUVIA_RUN_IDENTITY_KEY": pem_new + "\n" + pem_old,
        },
    )
    assert issuer_rot is not None
    assert len(issuer_rot.jwks()["keys"]) == 2
    assert run_identity.verify_token(tok, issuer_rot.jwks(), audience=AUD_A, issuer="https://hub.example.com", now=t0 + 5)["sub"] == "u-alice"
    tok_new = issuer_rot.mint(
        user=alice, project="proj", node="sync", run_id="run2", attempt=1,
        trigger="manual", delegated=False, audience=AUD_A, now=t0,
    )
    assert run_identity.verify_token(tok_new, issuer_rot.jwks(), audience=AUD_A, issuer="https://hub.example.com", now=t0 + 5)["sub"] == "u-alice"


def test_retries_redaction_isolation_and_no_key_leakage(monkeypatch, tmp_path):
    """Verifies:
    - each retry receives its own proof (distinct attempt & jti)
    - tokens are kept out of os.environ and redacted from run logs & errors
    - signing keys are kept out of node env, project files, Hub.export(), and transfer exports
    - live refreshes and cascades never get identity proofs
    - /api/identity/verify rejects disabled users
    """
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_ADMINS", "admin")
    monkeypatch.setenv("EXUVIA_SCHEDULER", "external")
    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_AUDIENCES", f"{AUD_A},{AUD_B}")
    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_ISSUER", "https://hub.test")
    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_TTL", "60")
    monkeypatch.delenv("EXUVIA_RUN_IDENTITY_KEY", raising=False)
    monkeypatch.delenv("EXUVIA_RUN_IDENTITY_KEY_FILE", raising=False)

    app = create_hub_app(tmp_path / "hub")
    admin_h = _user_headers("admin")
    alice_h = _user_headers("alice")
    proofs_file = tmp_path / "proofs.jsonl"

    with TestClient(app) as client:
        client.get("/api/me", headers=admin_h)
        alice_uid = client.get("/api/me", headers=alice_h).json()["user"]["uid"]
        jwks = client.get("/.well-known/jwks.json").json()
        assert jwks["issuer"] == "https://hub.test"
        assert len(jwks["keys"]) == 1

        assert client.post("/api/projects", json={"id": "p", "name": "P", "access": "private"}, headers=alice_h).status_code == 200

        # 1. Node with retries=1 records its proof on attempt 1 (fails) and attempt 2 (succeeds),
        #    prints the token to stdout (must be redacted!), and checks os.environ has no token or signing key.
        retry_code = f'''import json, os, pathlib, exuvia

@exuvia.node(retries=1, retry_delay=0.1)
def flaky():
    tok_a = exuvia.identity_token({AUD_A!r})
    tok_b = exuvia.identity_token({AUD_B!r})
    # Neither the token nor signing key may appear in os.environ.
    env_dump = "\\n".join(f"{{k}}={{v}}" for k, v in os.environ.items())
    assert tok_a not in env_dump, "token leaked into os.environ"
    assert "PRIVATE KEY" not in env_dump, "signing key leaked into os.environ"
    assert not any(k.startswith("EXUVIA_RUN_IDENTITY") for k in os.environ)
    print("LEAK_CHECK:" + tok_a)
    p = pathlib.Path({str(proofs_file)!r})
    lines = p.read_text().splitlines() if p.exists() else []
    lines.append(json.dumps({{"a": tok_a, "b": tok_b}}))
    p.write_text("\\n".join(lines) + "\\n")
    if len(lines) == 1:
        raise RuntimeError("fail first attempt with " + tok_a)
    return {{"attempts": len(lines)}}
'''
        assert client.put("/p/p/api/nodes/flaky", json={"source": retry_code}, headers=alice_h).status_code == 200
        res = client.post("/p/p/api/nodes/flaky/run", json={"wait": 20}, headers=alice_h).json()
        assert res["ok"], res

        recorded = [json.loads(line) for line in proofs_file.read_text().splitlines()]
        assert len(recorded) == 2
        c1 = run_identity.verify_token(recorded[0]["a"], jwks, audience=AUD_A, issuer="https://hub.test")
        c2 = run_identity.verify_token(recorded[1]["a"], jwks, audience=AUD_A, issuer="https://hub.test")
        c2_b = run_identity.verify_token(recorded[1]["b"], jwks, audience=AUD_B, issuer="https://hub.test")
        assert c1["attempt"] == 1 and c2["attempt"] == 2
        assert c1["jti"] != c2["jti"]
        assert c1["run_id"] == c2["run_id"]
        assert c1["sub"] == alice_uid
        assert c2_b["aud"] == AUD_B
        # Token for AUD_A is rejected for AUD_B.
        with pytest.raises(run_identity.TokenVerificationError, match="audience"):
            run_identity.verify_token(recorded[1]["a"], jwks, audience=AUD_B, issuer="https://hub.test")

        # Run log must redact the printed token!
        run_row = client.get("/p/p/api/nodes/flaky/runs", headers=alice_h).json()[0]
        detail = client.get(f"/p/p/api/runs/{run_row['id']}", headers=alice_h).json()
        assert recorded[0]["a"] not in detail["log"]
        assert recorded[1]["a"] not in detail["log"]
        assert "LEAK_CHECK:***" in detail["log"]

        # /api/identity/verify succeeds while Alice is active, then rejects when disabled.
        v_ok = client.post("/api/identity/verify", json={"token": recorded[1]["a"], "audience": AUD_A})
        assert v_ok.status_code == 200 and v_ok.json()["claims"]["sub"] == alice_uid
        assert client.patch(f"/api/users/{alice_uid}", json={"disabled": True}, headers=admin_h).status_code == 200
        v_dis = client.post("/api/identity/verify", json={"token": recorded[1]["a"], "audience": AUD_A})
        assert v_dis.status_code == 401
        assert client.patch(f"/api/users/{alice_uid}", json={"disabled": False}, headers=admin_h).status_code == 200

        # 2. Live refresh must NEVER mint an identity proof!
        assert client.put(
            "/p/p/api/nodes/live_node",
            json={"source": f"import exuvia\n\n@exuvia.node(live=True)\ndef live_node():\n    return {{'tok': exuvia.identity_token({AUD_A!r})}}\n"},
            headers=alice_h,
        ).status_code == 200
        assert client.put(
            "/p/p/api/views/v/files/view.json",
            json={"source": json.dumps({"title": "V", "runtime": "react", "entry": "App.tsx", "reads": ["live_node"]})},
            headers=alice_h,
        ).status_code == 200
        assert client.put("/p/p/api/views/v/files/App.tsx", json={"source": "export default function App(){return null}\n"}, headers=alice_h).status_code == 200
        assert client.post("/p/p/api/views/v/refresh", json={}, headers=alice_h).status_code == 200
        live_run = _wait_runs(client, "p", "live_node", alice_h, 1)[0]
        assert live_run["trigger"] == "live"
        assert live_run["status"] == "failed"
        assert "RunIdentityError" in (live_run["error"] or "")

        # 3. Signing key never enters Hub.export() or transfer exports.
        hub_tar = app.state.hub.export()
        try:
            with tarfile.open(hub_tar, "r:gz") as tf:
                names = tf.getnames()
            assert not any("run-identity.pem" in n for n in names)
        finally:
            hub_tar.unlink(missing_ok=True)
        ws = app.state.hub._ctxs["p"].ws
        for tier in ("code", "full"):
            zp, _, _ = transfer.build(ws, tier, project_id="p")
            try:
                arch = transfer.read_archive(zp)
                assert not any("run-identity.pem" in f for f in arch.files)
            finally:
                zp.unlink(missing_ok=True)


def test_two_user_mock_gateway_prevents_param_and_env_spoofing(monkeypatch, tmp_path):
    """End-to-end test with the mock external service (examples/run_identity/gateway.py)
    and two users (Alice and Bob):
    - editing parameters or env vars cannot select another user's identity
    - manual runs use caller's identity
    - delegated schedules use authorizing user's identity
    - missing/revoked authorization fails without falling back to a shared account
    """
    hub_port = _free_port()
    gw_port = _free_port()
    hub_url = f"http://127.0.0.1:{hub_port}"
    gw_url = f"http://127.0.0.1:{gw_port}"

    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_SCHEDULER", "external")
    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_AUDIENCES", AUD_A)
    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_ISSUER", hub_url)
    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_TTL", "120")

    hub_app = create_hub_app(tmp_path / "hub")
    hub_srv = _start_uvicorn(hub_app, hub_port)
    gw_app = create_mock_gateway(
        audience=AUD_A,
        get_jwks=lambda: httpx.get(f"{hub_url}/.well-known/jwks.json", timeout=5.0).json(),
        issuer=hub_url,
    )
    gw_srv = _start_uvicorn(gw_app, gw_port)

    alice_h = _user_headers("alice")
    bob_h = _user_headers("bob")

    try:
        with httpx.Client(base_url=hub_url, timeout=20.0) as client:
            alice_uid = client.get("/api/me", headers=alice_h).json()["user"]["uid"]
            bob_uid = client.get("/api/me", headers=bob_h).json()["user"]["uid"]
            httpx.post(f"{gw_url}/connect/{alice_uid}", json=[{"owner": "alice"}]).raise_for_status()
            httpx.post(f"{gw_url}/connect/{bob_uid}", json=[{"owner": "bob"}]).raise_for_status()

            client.post("/api/projects", json={"id": "svc", "name": "Svc", "access": "private"}, headers=alice_h).raise_for_status()
            client.put("/api/projects/svc/sharing/people", json={"user": bob_uid, "role": "editor"}, headers=alice_h).raise_for_status()

            # Attempt to set reserved EXUVIA_* env vars is refused.
            assert client.put("/p/svc/api/env/EXUVIA_RUN_IDENTITY_KEY", json={"value": "fake", "secret": False}, headers=alice_h).status_code == 400
            client.put("/p/svc/api/env/GATEWAY_URL", json={"value": gw_url, "secret": False}, headers=alice_h).raise_for_status()
            client.put("/p/svc/api/env/SPOOF_USER", json={"value": bob_uid, "secret": False}, headers=alice_h).raise_for_status()

            cfg_path = tmp_path / "hub" / "svc" / "exuvia.json"
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            cfg["params"] = {"as_user": {"type": "string", "default": bob_uid}}
            cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

            node_code = f'''import os, httpx, exuvia

@exuvia.node(schedule="* * * * *", params=["as_user"])
def fetch():
    want = exuvia.param("as_user")
    tok = exuvia.identity_token({AUD_A!r})
    r = httpx.get(
        os.environ["GATEWAY_URL"] + "/api/portfolio",
        params={{"as_user": want or os.environ.get("SPOOF_USER", "")}},
        headers={{"Authorization": f"Bearer {{tok}}"}},
        timeout=10.0,
    )
    r.raise_for_status()
    return r.json()
'''
            client.put("/p/svc/api/nodes/fetch", json={"source": node_code}, headers=alice_h).raise_for_status()

            # Alice runs manually passing as_user=bob and SPOOF_USER=bob -> gateway still sees Alice.
            r1 = client.post("/p/svc/api/nodes/fetch/run", json={"wait": 15, "params": {"as_user": bob_uid}}, headers=alice_h).json()
            assert r1["ok"], r1
            v1 = client.get("/p/svc/api/nodes/fetch/data", params={"params": json.dumps({"as_user": bob_uid})}, headers=alice_h).json()["value"]
            assert v1["owner_user_id"] == alice_uid
            assert v1["items"] == [{"owner": "alice"}]
            assert v1["verified"]["trigger"] == "manual"
            assert v1["verified"]["delegated"] is False

            # Bob runs manually passing as_user=alice -> gateway sees Bob.
            r2 = client.post("/p/svc/api/nodes/fetch/run", json={"wait": 15, "params": {"as_user": alice_uid}}, headers=bob_h).json()
            assert r2["ok"], r2
            v2 = client.get("/p/svc/api/nodes/fetch/data", params={"params": json.dumps({"as_user": alice_uid})}, headers=bob_h).json()["value"]
            assert v2["owner_user_id"] == bob_uid
            assert v2["items"] == [{"owner": "bob"}]

            # Un-authorized schedule fails cleanly without falling back to any account.
            ws = hub_app.state.hub._ctxs["svc"].ws
            prev = len(client.get("/p/svc/api/nodes/fetch/runs", headers=alice_h).json())
            ws.store.set_schedule_state("fetch", "* * * * *", time.time() - 120)
            client.post("/api/schedule/tick", headers=alice_h).raise_for_status()
            deadline = time.time() + 15.0
            while time.time() < deadline:
                runs = client.get("/p/svc/api/nodes/fetch/runs", headers=alice_h).json()
                if len(runs) > prev and runs[0]["status"] in ("success", "failed"):
                    break
                time.sleep(0.05)
            assert runs[0]["status"] == "failed"
            assert "RunIdentityError" in (runs[0]["error"] or "")

            # Alice authorizes schedule -> scheduled tick succeeds as Alice!
            client.post("/p/svc/api/nodes/fetch/schedule/authorization", json={}, headers=alice_h).raise_for_status()
            prev = len(client.get("/p/svc/api/nodes/fetch/runs", headers=alice_h).json())
            ws.store.set_schedule_state("fetch", "* * * * *", time.time() - 120)
            client.post("/api/schedule/tick", headers=alice_h).raise_for_status()
            deadline = time.time() + 15.0
            while time.time() < deadline:
                runs = client.get("/p/svc/api/nodes/fetch/runs", headers=alice_h).json()
                if len(runs) > prev and runs[0]["status"] in ("success", "failed"):
                    break
                time.sleep(0.05)
            assert runs[0]["status"] == "success", runs[0]
            assert runs[0]["trigger"] == "schedule"
            assert runs[0]["authorized_by_user"] == alice_uid
            v3 = client.get("/p/svc/api/nodes/fetch/data", headers=alice_h).json()["value"]
            assert v3["owner_user_id"] == alice_uid
            assert v3["verified"]["delegated"] is True
            assert v3["verified"]["trigger"] == "schedule"

            # Direct gateway call with missing token fails 401 (no shared fallback).
            assert httpx.get(f"{gw_url}/api/portfolio", params={"as_user": alice_uid}).status_code == 401
    finally:
        gw_srv.should_exit = True
        hub_srv.should_exit = True


def test_run_identity_works_with_remote_executor(monkeypatch, tmp_path):
    """Remote executor receives per-attempt assertions via run spec without ever
    holding the hub's signing key."""
    exec_port = _free_port()
    exec_url = f"http://127.0.0.1:{exec_port}"
    monkeypatch.setenv("EXUVIA_EXECUTOR_TOKEN", "exec-secret")
    monkeypatch.setenv("EXUVIA_EXECUTOR_DIR", str(tmp_path / "exec"))
    exec_app = create_executor_app()
    exec_srv = _start_uvicorn(exec_app, exec_port)

    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_EXECUTOR_URL", exec_url)
    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_AUDIENCES", AUD_A)
    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_ISSUER", "https://hub.remote-test")
    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_TTL", "60")

    app = create_hub_app(tmp_path / "hub")
    alice_h = _user_headers("alice")

    try:
        with TestClient(app) as client:
            alice_uid = client.get("/api/me", headers=alice_h).json()["user"]["uid"]
            jwks = client.get("/.well-known/jwks.json").json()
            assert client.post("/api/projects", json={"id": "r", "name": "R"}, headers=alice_h).status_code == 200
            assert client.put(
                "/p/r/api/nodes/check",
                json={"source": f"import exuvia\n\n@exuvia.node()\ndef check():\n    return {{'tok': exuvia.identity_token({AUD_A!r})}}\n"},
                headers=alice_h,
            ).status_code == 200
            res = client.post("/p/r/api/nodes/check/run", json={"wait": 20}, headers=alice_h).json()
            assert res["ok"], res
            tok = client.get("/p/r/api/nodes/check/data", headers=alice_h).json()["value"]["tok"]
            claims = run_identity.verify_token(tok, jwks, audience=AUD_A, issuer="https://hub.remote-test")
            assert claims["sub"] == alice_uid
            assert claims["project"] == "r"
            assert claims["node"] == "check"
            assert claims["attempt"] == 1
            # Executor scratch directory never holds the hub's private signing key.
            assert not list((tmp_path / "exec").rglob("*run-identity*"))
    finally:
        exec_srv.should_exit = True
