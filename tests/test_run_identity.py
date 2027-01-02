"""Tests for external service run-identity verification (#577)."""

from __future__ import annotations

import base64
import json
import os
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
    # A key of the developer's own is not the hub's: the node below looks for any.
    for name in [k for k, v in os.environ.items() if "PRIVATE KEY" in v]:
        monkeypatch.delenv(name)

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
        res = client.post("/p/p/api/nodes/flaky/run", json={"wait": 60}, headers=alice_h).json()
        if not (res["ok"] and not res.get("running")):
            run_id = res.get("run_id")
            full_log = client.get(f"/p/p/api/runs/{run_id}", headers=alice_h).json().get("log") if run_id else None
            proofs_n = len(proofs_file.read_text().splitlines()) if proofs_file.exists() else 0
            pytest.fail(
                f"flaky failed: error={res.get('error')!r}, proofs_lines={proofs_n}\n"
                f"tail:\n{res.get('tail')}\nfull_log:\n{full_log}\nres={res}"
            )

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


def _pem_body_lines(pem: str) -> list[str]:
    return [line.strip() for line in pem.splitlines() if line.strip() and not line.startswith("-----")]


def test_admin_settings_reports_run_identity_disabled(monkeypatch, tmp_path):
    """#579: /api/admin/settings reports run identity as off when disabled."""
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_ADMINS", "alice")
    for var in (
        "EXUVIA_RUN_IDENTITY_AUDIENCES",
        "EXUVIA_RUN_IDENTITY_ISSUER",
        "EXUVIA_RUN_IDENTITY_TTL",
        "EXUVIA_RUN_IDENTITY_KEY",
        "EXUVIA_RUN_IDENTITY_KEY_FILE",
        "EXUVIA_PUBLIC_URL",
    ):
        monkeypatch.delenv(var, raising=False)

    app = create_hub_app(tmp_path / "hub")
    alice_h = _user_headers("alice")
    with TestClient(app) as client:
        r = client.get("/api/admin/settings", headers=alice_h)
        assert r.status_code == 200
        group = next(g for g in r.json()["groups"] if g["title"] == "Run identity")
        # Every row must have a unique id (env ?? label) for AdminPage.tsx.
        row_ids = [item["env"] or item["label"] for item in group["items"]]
        assert len(row_ids) == len(set(row_ids))
        by_label = {item["label"]: item for item in group["items"]}
        by_env = {item["env"]: item for item in group["items"] if item["env"]}

        assert by_label["Run-identity assertions"]["value"] == "off"
        assert by_label["Run-identity assertions"]["set"] is False
        assert by_env["EXUVIA_RUN_IDENTITY_AUDIENCES"]["value"].startswith("off")
        assert by_env["EXUVIA_RUN_IDENTITY_AUDIENCES"]["set"] is False
        assert by_env["EXUVIA_RUN_IDENTITY_ISSUER"]["value"] == "exuvia"
        assert by_env["EXUVIA_RUN_IDENTITY_ISSUER"]["set"] is False
        assert by_env["EXUVIA_RUN_IDENTITY_TTL"]["value"] == "300 s"
        assert by_env["EXUVIA_RUN_IDENTITY_TTL"]["set"] is False
        assert "generated on disk" in by_env["EXUVIA_RUN_IDENTITY_KEY"]["value"]
        assert by_env["EXUVIA_RUN_IDENTITY_KEY"]["set"] is False
        assert by_label["JWKS endpoint"]["value"] == "off"
        assert "Active signing key IDs" not in by_label


def test_admin_settings_reports_run_identity_enabled_and_never_leaks_private_keys(monkeypatch, tmp_path):
    """#579: /api/admin/settings surfaces EXUVIA_RUN_IDENTITY_*, JWKS path, and
    active public kids across env PEM, key file, and generated keys without
    leaking any private key material."""
    from exuvia import admin

    pem_new = run_identity.generate_signing_key_pem()
    pem_old = run_identity.generate_signing_key_pem()
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_ADMINS", "alice")
    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_AUDIENCES", f"{AUD_A}, {AUD_B}")
    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_ISSUER", "https://hub.example.com")
    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_TTL", "180")
    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_KEY", pem_new + "\n" + pem_old)
    monkeypatch.delenv("EXUVIA_RUN_IDENTITY_KEY_FILE", raising=False)

    alice_h = _user_headers("alice")
    with TestClient(create_hub_app(tmp_path / "hub_env")) as client:
        jwks = client.get("/.well-known/jwks.json").json()
        kids = [k["kid"] for k in jwks["keys"]]
        assert len(kids) == 2

        r = client.get("/api/admin/settings", headers=alice_h)
        assert r.status_code == 200
        assert "PRIVATE KEY" not in r.text
        for secret_line in _pem_body_lines(pem_new) + _pem_body_lines(pem_old):
            assert secret_line not in r.text

        group = next(g for g in r.json()["groups"] if g["title"] == "Run identity")
        by_label = {item["label"]: item for item in group["items"]}
        by_env = {item["env"]: item for item in group["items"] if item["env"]}

        assert by_label["Run-identity assertions"] == {
            "label": "Run-identity assertions",
            "env": None,
            "value": "enabled",
            "set": True,
            "note": by_label["Run-identity assertions"]["note"],
        }
        assert by_env["EXUVIA_RUN_IDENTITY_AUDIENCES"]["value"] == f"{AUD_A}, {AUD_B}"
        assert by_env["EXUVIA_RUN_IDENTITY_AUDIENCES"]["set"] is True
        assert by_env["EXUVIA_RUN_IDENTITY_ISSUER"]["value"] == "https://hub.example.com"
        assert by_env["EXUVIA_RUN_IDENTITY_ISSUER"]["set"] is True
        assert by_env["EXUVIA_RUN_IDENTITY_TTL"]["value"] == "180 s"
        assert by_env["EXUVIA_RUN_IDENTITY_TTL"]["set"] is True
        assert by_env["EXUVIA_RUN_IDENTITY_KEY"]["value"] == "from EXUVIA_RUN_IDENTITY_KEY"
        assert by_env["EXUVIA_RUN_IDENTITY_KEY"]["set"] is True
        assert by_label["JWKS endpoint"]["value"] == "/.well-known/jwks.json"
        assert by_label["Active signing key IDs"]["value"] == f"{kids[0]} (signing), {kids[1]}"

    # Key from EXUVIA_RUN_IDENTITY_KEY_FILE: reports source and kid, never PEM content.
    key_file = tmp_path / "signing.pem"
    key_file.write_text(pem_old, encoding="utf-8")
    monkeypatch.delenv("EXUVIA_RUN_IDENTITY_KEY", raising=False)
    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_KEY_FILE", str(key_file))
    with TestClient(create_hub_app(tmp_path / "hub_file")) as client:
        jwks_file = client.get("/.well-known/jwks.json").json()
        file_kid = jwks_file["keys"][0]["kid"]
        r = client.get("/api/admin/settings", headers=alice_h)
        assert r.status_code == 200 and "PRIVATE KEY" not in r.text
        for secret_line in _pem_body_lines(pem_old):
            assert secret_line not in r.text
        group = next(g for g in r.json()["groups"] if g["title"] == "Run identity")
        by_label = {item["label"]: item for item in group["items"]}
        by_env = {item["env"]: item for item in group["items"] if item["env"]}
        assert by_env["EXUVIA_RUN_IDENTITY_KEY"]["value"] == "from EXUVIA_RUN_IDENTITY_KEY_FILE"
        assert by_env["EXUVIA_RUN_IDENTITY_KEY"]["set"] is True
        assert by_label["Active signing key IDs"]["value"] == f"{file_kid} (signing)"

    # Generated on-disk key: reports generated source and matches live JWKS kid.
    monkeypatch.delenv("EXUVIA_RUN_IDENTITY_KEY_FILE", raising=False)
    with TestClient(create_hub_app(tmp_path / "hub_gen")) as client:
        jwks_gen = client.get("/.well-known/jwks.json").json()
        gen_kid = jwks_gen["keys"][0]["kid"]
        r = client.get("/api/admin/settings", headers=alice_h)
        assert r.status_code == 200 and "PRIVATE KEY" not in r.text
        group = next(g for g in r.json()["groups"] if g["title"] == "Run identity")
        by_label = {item["label"]: item for item in group["items"]}
        by_env = {item["env"]: item for item in group["items"] if item["env"]}
        assert "generated on disk" in by_env["EXUVIA_RUN_IDENTITY_KEY"]["value"]
        assert by_env["EXUVIA_RUN_IDENTITY_KEY"]["set"] is False
        assert by_label["Active signing key IDs"]["value"] == f"{gen_kid} (signing)"

    # Direct admin.settings() strips credentials from issuer URLs and handles invalid TTL gracefully.
    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_ISSUER", "https://u:pw-secret@hub.example.com?token=tok-secret")
    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_TTL", "not-a-number")
    direct = admin.settings("headers")
    assert "pw-secret" not in json.dumps(direct) and "tok-secret" not in json.dumps(direct)
    direct_group = next(g for g in direct if g["title"] == "Run identity")
    by_env = {item["env"]: item for item in direct_group["items"] if item["env"]}
    assert by_env["EXUVIA_RUN_IDENTITY_ISSUER"]["value"] == "https://hub.example.com"
    assert by_env["EXUVIA_RUN_IDENTITY_TTL"]["value"].startswith("misconfigured:")


def test_agent_guide_and_list_env_surface_run_identity_and_integrations(monkeypatch, tmp_path):
    """#580: Agent instructions (/api/guide), list_env, and request_secret
    surface configured run-identity audiences (plus delegated schedule guidance)
    and hub-configured integrations when enabled, and omit them when disabled."""
    alice_h = _user_headers("alice")

    # 1. Both disabled / unconfigured: neither section nor extra list_env keys appear.
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_ADMINS", "alice")
    monkeypatch.delenv("EXUVIA_RUN_IDENTITY_AUDIENCES", raising=False)
    with TestClient(create_hub_app(tmp_path / "hub_off")) as client:
        assert client.post("/api/projects", json={"id": "p", "name": "P"}, headers=alice_h).status_code == 200
        guide_off = client.get("/p/p/api/guide", headers=alice_h).json()["instructions"]
        assert "## Verified external service identity" not in guide_off
        assert "## Hub integrations" not in guide_off
        env_off = json.loads(client.post("/p/p/api/tools/list_env", json={}, headers=alice_h).json()["text"])
        assert "run_identity_audiences" not in env_off
        assert "integrations" not in env_off
        projects_off = client.get("/api/projects", headers=alice_h).json()["projects"]
        assert all("integrations" not in p for p in projects_off)

    # 2. Both enabled: guide and list_env surface configured audiences and integrations without leaking secrets.
    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_AUDIENCES", f"{AUD_A},{AUD_B}")
    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_ISSUER", "https://hub.agent-test")
    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_TTL", "120")
    with TestClient(create_hub_app(tmp_path / "hub_on")) as client:
        assert client.post("/api/projects", json={"id": "p", "name": "P"}, headers=alice_h).status_code == 200
        assert client.post("/api/projects", json={"id": "p2", "name": "P2"}, headers=alice_h).status_code == 200

        # Seed two OAuth 2.0 integrations (one auto-refreshing, one short-lived) via Admin Integrations API.
        r1 = client.post(
            "/api/admin/integrations",
            json={
                "id": "acme-oauth",
                "name": "Acme OAuth",
                "description": "Connect Acme Vault via OAuth 2.0",
                "mode": "oauth",
                "env_var": "ACME_OAUTH_TOKEN",
                "config": {
                    "authorize_url": "https://idp.example/authorize",
                    "token_url": "https://idp.example/token",
                    "client_id": "exuvia-client",
                    "scopes": "read",
                },
                "client_secret": "super-secret-oauth-client-secret",
            },
            headers=alice_h,
        )
        assert r1.status_code == 200, r1.text
        r2 = client.post(
            "/api/admin/integrations",
            json={
                "id": "acme-short",
                "name": "Acme Short",
                "description": "Short-lived OAuth connection",
                "mode": "oauth",
                "env_var": "ACME_SHORT_TOKEN",
                "config": {
                    "authorize_url": "https://idp2.example/authorize",
                    "token_url": "https://idp2.example/token",
                    "client_id": "exuvia-client-2",
                },
            },
            headers=alice_h,
        )
        assert r2.status_code == 200, r2.text

        # Before connecting integrations: guide lists audiences + unconnected integrations, no secret leakage.
        guide = client.get("/p/p/api/guide", headers=alice_h).json()["instructions"]
        assert "## Verified external service identity" in guide
        assert f"`{AUD_A}`" in guide and f"`{AUD_B}`" in guide
        assert "exuvia.identity_token(audience)" in guide
        assert "Settings → Schedule" in guide
        assert "/.well-known/jwks.json" in guide
        assert "https://hub.agent-test" in guide and "120 s" in guide

        assert "## Hub integrations" in guide
        assert "`acme-oauth`" in guide and "ACME_OAUTH_TOKEN" in guide
        assert "`acme-short`" in guide and "ACME_SHORT_TOKEN" in guide
        assert "not connected" in guide
        assert "Data → Connections & OAuth" in guide
        assert "super-secret-oauth-client-secret" not in guide

        env_before = json.loads(client.post("/p/p/api/tools/list_env", json={}, headers=alice_h).json()["text"])
        assert env_before["run_identity_audiences"] == [AUD_A, AUD_B]
        by_id = {it["id"]: it for it in env_before["integrations"]}
        assert by_id["acme-oauth"]["env_var"] == "ACME_OAUTH_TOKEN" and by_id["acme-oauth"]["connected"] is False
        assert by_id["acme-oauth"]["description"] == "Connect Acme Vault via OAuth 2.0"
        assert by_id["acme-short"]["env_var"] == "ACME_SHORT_TOKEN" and by_id["acme-short"]["connected"] is False
        assert by_id["acme-short"]["description"] == "Short-lived OAuth connection"

        # Before connecting: /api/projects shows empty integrations lists when hub has a catalog.
        projects_before = {p["id"]: p for p in client.get("/api/projects", headers=alice_h).json()["projects"]}
        assert projects_before["p"]["integrations"] == []
        assert projects_before["p2"]["integrations"] == []

        # request_secret for a variable matching an unconnected hub integration points to Data -> Connections & OAuth.
        req_res = json.loads(
            client.post(
                "/p/p/api/tools/request_secret",
                json={"name": "ACME_OAUTH_TOKEN", "reason": "fetch Acme data"},
                headers=alice_h,
            ).json()["text"]
        )
        assert req_res["integration"] == "acme-oauth"
        assert "Data → Connections & OAuth" in req_res["message"]

        # Connect acme-oauth (with refresh token) and acme-short (expired token) directly via hub.integrations.
        hub = client.app.state.hub
        hub.integrations.save_connection(
            "acme-oauth",
            "p",
            hub.keyring,
            access_token="secret-oauth-access-token",
            refresh_token="secret-oauth-refresh-token",
            expires_at=time.time() + 3600,
            account="alice@example.com",
            by="alice",
        )
        hub.integrations.save_connection(
            "acme-short",
            "p",
            hub.keyring,
            access_token="secret-short-expired-token",
            expires_at=time.time() - 60,
            account="alice-short",
            by="alice",
        )

        # /api/projects and hub_instructions surface connected integration ids in one call (no account/token leak).
        projects_after_list = client.get("/api/projects", headers=alice_h).json()["projects"]
        projects_after = {p["id"]: p for p in projects_after_list}
        assert projects_after["p"]["integrations"] == ["acme-oauth", "acme-short"]
        assert projects_after["p2"]["integrations"] == []
        assert "alice-short" not in json.dumps(projects_after_list)
        assert "secret-oauth-access-token" not in json.dumps(projects_after_list)
        from exuvia.mcp_server import hub_instructions
        instr = hub_instructions("https://hub.agent-test", projects_after_list)
        assert "- p: P (0 nodes; integrations: acme-oauth, acme-short)" in instr
        assert "- p2: P2 (0 nodes)" in instr

        # Share-link callers cannot list /api/projects and do not receive project_instance or hub integrations metadata.
        link_res = client.post("/api/projects/p/sharing/links", json={}, headers=alice_h)
        assert link_res.status_code == 201, link_res.text
        link_token = link_res.json()["token"]
        assert client.get("/api/projects", headers={"X-Exuvia-Link": link_token}).status_code in (401, 403)
        from exuvia import auth as _auth
        with _auth.signed_in(_auth.Identity(user=None, email=None, method="link", link="p")):
            link_visible = hub.visible()
        assert len(link_visible) == 1 and link_visible[0]["id"] == "p"
        assert "integrations" not in link_visible[0]
        assert "project_instance" not in link_visible[0]

        guide_after = client.get("/p/p/api/guide", headers=alice_h).json()["instructions"]
        assert "connected as alice@example.com, auto-refreshes" in guide_after
        assert "expired" in guide_after
        assert "secret-oauth-access-token" not in guide_after
        assert "secret-oauth-refresh-token" not in guide_after
        assert "secret-short-expired-token" not in guide_after

        env_after_raw = client.post("/p/p/api/tools/list_env", json={}, headers=alice_h).json()["text"]
        assert "secret-oauth-access-token" not in env_after_raw
        assert "secret-oauth-refresh-token" not in env_after_raw
        assert "secret-short-expired-token" not in env_after_raw
        env_after = json.loads(env_after_raw)
        vars_by_name = {v["name"]: v for v in env_after["variables"]}
        assert vars_by_name["ACME_OAUTH_TOKEN"]["integration"] == "acme-oauth"
        assert vars_by_name["ACME_OAUTH_TOKEN"]["value"] is None
        assert "readable" not in vars_by_name["ACME_OAUTH_TOKEN"]
        assert vars_by_name["ACME_SHORT_TOKEN"]["readable"] is False
        assert vars_by_name["ACME_SHORT_TOKEN"]["expired"] is True
        integs_after = {it["id"]: it for it in env_after["integrations"]}
        assert integs_after["acme-oauth"]["connected"] is True
        assert integs_after["acme-oauth"]["account"] == "alice@example.com"
        assert integs_after["acme-oauth"]["auto_refreshes"] is True
        assert integs_after["acme-oauth"]["description"] == "Connect Acme Vault via OAuth 2.0"
        assert "expired" not in integs_after["acme-oauth"]
        assert "needs_reconnect" not in integs_after["acme-oauth"]
        assert integs_after["acme-short"]["connected"] is True
        assert integs_after["acme-short"]["expired"] is True
        assert integs_after["acme-short"]["needs_reconnect"] is True

        # #598: Expired short-lived access token with a valid refresh_token (no refresh_error) must NOT show
        # readable: false or expired: true in list_env, must be treated as set by request_secret, and must still
        # withhold value=None from envvars.run_env() until refreshed.
        hub.integrations._q(
            "update project_integrations set expires_at=? where scope=? and integration='acme-oauth' and project='p'",
            (time.time() - 60, hub.integrations.scope),
        )
        from exuvia import envvars as _envvars
        assert _envvars.run_env(hub.integrations.secrets("p", hub.keyring)) == {}

        env_idle = json.loads(client.post("/p/p/api/tools/list_env", json={}, headers=alice_h).json()["text"])
        idle_vars = {v["name"]: v for v in env_idle["variables"]}
        assert idle_vars["ACME_OAUTH_TOKEN"]["integration"] == "acme-oauth"
        assert "readable" not in idle_vars["ACME_OAUTH_TOKEN"]
        assert "expired" not in idle_vars["ACME_OAUTH_TOKEN"]
        idle_integs = {it["id"]: it for it in env_idle["integrations"]}
        assert idle_integs["acme-oauth"]["connected"] is True
        assert idle_integs["acme-oauth"]["auto_refreshes"] is True
        assert "expired" not in idle_integs["acme-oauth"]
        assert "needs_reconnect" not in idle_integs["acme-oauth"]

        req_set = json.loads(
            client.post(
                "/p/p/api/tools/request_secret",
                json={"name": "ACME_OAUTH_TOKEN", "reason": "already connected"},
                headers=alice_h,
            ).json()["text"]
        )
        assert req_set["status"] == "set"

        # Once a refresh failure is recorded, both list_env and guide surface refresh_error + needs_reconnect + expired.
        hub.integrations._record_refresh_failure("acme-oauth", "p", "invalid_grant", time.time())
        env_failed = json.loads(client.post("/p/p/api/tools/list_env", json={}, headers=alice_h).json()["text"])
        failed_vars = {v["name"]: v for v in env_failed["variables"]}
        assert failed_vars["ACME_OAUTH_TOKEN"]["readable"] is False
        assert failed_vars["ACME_OAUTH_TOKEN"]["expired"] is True
        failed_integs = {it["id"]: it for it in env_failed["integrations"]}
        assert failed_integs["acme-oauth"]["expired"] is True
        assert failed_integs["acme-oauth"]["needs_reconnect"] is True
        assert failed_integs["acme-oauth"]["refresh_error"] == "invalid_grant"
        guide_failed = client.get("/p/p/api/guide", headers=alice_h).json()["instructions"]
        assert "invalid_grant" in guide_failed

