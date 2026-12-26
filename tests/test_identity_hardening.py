"""Comprehensive tests for run-identity hardening (#584, #585, #586, #587, #588)."""

from __future__ import annotations

import json
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

from exuvia import delegation, integrations
from exuvia.db import close_shared
from exuvia.server import create_hub_app

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples" / "run_identity"))
from gateway import create_mock_gateway

AUD_A = "https://gateway-a.example"
ALICE = {"X-Forwarded-User": "alice", "X-Forwarded-Email": "alice@example.com"}
BOB = {"X-Forwarded-User": "bob", "X-Forwarded-Email": "bob@example.com"}
CAROL = {"X-Forwarded-User": "carol", "X-Forwarded-Email": "carol@example.com"}
ADMIN = {"X-Forwarded-User": "hubadmin", "X-Forwarded-Email": "hubadmin@example.com"}


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch):
    for key in (
        "EXUVIA_API_TOKEN",
        "EXUVIA_BROWSER_AUTH",
        "EXUVIA_DB",
        "EXUVIA_DB_SCOPE",
        "EXUVIA_ADMINS",
        "EXUVIA_SHARING",
        "EXUVIA_TOKENS",
        "EXUVIA_HOME_URL",
        "EXUVIA_HOME_LABEL",
        "EXUVIA_ACTIONS",
        "EXUVIA_PROJECT_IDS",
        "EXUVIA_RUN_IDENTITY_AUDIENCES",
        "EXUVIA_RUN_IDENTITY_ISSUER",
        "EXUVIA_RUN_IDENTITY_TTL",
        "EXUVIA_RUN_IDENTITY_KEY",
        "EXUVIA_RUN_IDENTITY_KEY_FILE",
        "EXUVIA_DELEGATED_OUTPUT_POLICY",
        "EXUVIA_PUBLIC_URL",
        "EXUVIA_SCHEDULER",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_SCHEDULER", "external")
    close_shared()
    yield
    close_shared()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _start_uvicorn(app: Any, port: int) -> uvicorn.Server:
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=srv.run, daemon=True).start()
    deadline = time.time() + 10.0
    while not srv.started and time.time() < deadline:
        time.sleep(0.05)
    assert srv.started
    return srv


def _wait_file(path: Path, timeout: float = 20.0) -> str:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if path.is_file():
            text = path.read_text(encoding="utf-8").strip()
            if text:
                return text
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {path}")


def _wait_run_done(client: TestClient, project: str, node: str, headers: dict[str, str], min_count: int = 1) -> list[dict[str, Any]]:
    deadline = time.time() + 60.0
    while time.time() < deadline:
        runs = client.get(f"/p/{project}/api/nodes/{node}/runs", headers=headers).json()
        if len(runs) >= min_count and runs[0]["status"] in ("success", "failed", "cached", "skipped", "cancelled"):
            return runs
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {project}/{node}")


# ============================================================================
# #584: Live attempt verification on POST /api/identity/verify
# ============================================================================
def test_live_attempt_verification_hold_revoke_reauth_helper_editor_and_retry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_AUDIENCES", AUD_A)
    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_ISSUER", "https://hub.test")
    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_TTL", "300")
    monkeypatch.setenv("EXUVIA_ADMINS", "hubadmin")

    app = create_hub_app(tmp_path / "hub")
    with TestClient(app) as client:
        alice_uid = client.get("/api/me", headers=ALICE).json()["user"]["uid"]
        bob_uid = client.get("/api/me", headers=BOB).json()["user"]["uid"]
        assert client.post("/api/projects", json={"id": "live", "name": "Live", "access": "private"}, headers=ALICE).status_code == 200
        assert client.put("/api/projects/live/sharing/people", json={"user": bob_uid, "role": "editor"}, headers=ALICE).status_code == 200

        # Gateway wired to hub's live check_active=True verification.
        def verify_live(tok: str, aud: str) -> dict[str, Any]:
            r = client.post("/api/identity/verify", json={"token": tok, "audience": aud, "check_active": True})
            return r.json()

        gw = create_mock_gateway(
            audience=AUD_A,
            issuer="https://hub.test",
            get_jwks=lambda: client.get("/.well-known/jwks.json").json(),
            user_records={alice_uid: [{"symbol": "AAPL"}], bob_uid: [{"symbol": "MSFT"}]},
            verify_live=verify_live,
        )
        gw_client = TestClient(gw)

        # Write covered helper + delegated scheduled node that holds open on a release file.
        assert client.put(
            "/p/live/api/files/lib/fmt.py",
            json={"source": "def tag():\n    return 'v1'\n"},
            headers=ALICE,
        ).status_code == 200

        tok_file = tmp_path / "tok_sched.txt"
        rel_file = tmp_path / "rel_sched.txt"
        sched_src = f"""
import time
from pathlib import Path
import exuvia
from lib.fmt import tag

@exuvia.node(schedule="* * * * *")
def sync():
    tok = exuvia.identity_token({AUD_A!r})
    Path({str(tok_file)!r}).write_text(tok, encoding="utf-8")
    deadline = time.time() + 15.0
    while not Path({str(rel_file)!r}).exists() and time.time() < deadline:
        time.sleep(0.05)
    return {{"tag": tag()}}
"""
        assert client.put("/p/live/api/nodes/sync", json={"source": sched_src}, headers=ALICE).status_code == 200
        assert client.post("/p/live/api/nodes/sync/schedule/authorization", json={}, headers=ALICE).status_code == 200

        # Start scheduled run in background via tick (after priming last_fired back in time).
        ws = app.state.hub._ctxs["live"].ws
        ws.store.set_schedule_state("sync", "* * * * *", time.time() - 120)
        tick_thread = threading.Thread(target=lambda: client.post("/api/schedule/tick", headers=ADMIN), daemon=True)
        tick_thread.start()

        tok1 = _wait_file(tok_file)
        # 1. While held open: active and gateway accepts!
        v_ok = client.post("/api/identity/verify", json={"token": tok1, "audience": AUD_A, "check_active": True}).json()
        assert v_ok["valid"] is True and v_ok["active"] is True and v_ok["reason"] == "active"
        assert gw_client.get("/api/portfolio", headers={"Authorization": f"Bearer {tok1}"}).status_code == 200

        # 2. Revoke approval mid-run -> immediately inactive before token expires!
        assert client.delete("/p/live/api/nodes/sync/schedule/authorization", headers=ALICE).status_code == 200
        v_rev = client.post("/api/identity/verify", json={"token": tok1, "audience": AUD_A, "check_active": True}).json()
        assert v_rev == {"valid": False, "active": False, "reason": "delegation_revoked"}
        assert tok1 not in json.dumps(v_rev)
        gw_rev = gw_client.get("/api/portfolio", headers={"Authorization": f"Bearer {tok1}"})
        assert gw_rev.status_code == 403 and "delegation_revoked" in gw_rev.json()["detail"]

        # 3. Re-grant approval -> MUST NOT revive the earlier attempt!
        assert client.post("/p/live/api/nodes/sync/schedule/authorization", json={}, headers=ALICE).status_code == 200
        v_reauth = client.post("/api/identity/verify", json={"token": tok1, "audience": AUD_A, "check_active": True}).json()
        assert v_reauth == {"valid": False, "active": False, "reason": "delegation_reauthorized"}
        assert gw_client.get("/api/portfolio", headers={"Authorization": f"Bearer {tok1}"}).status_code == 403

        # Release run 1 and verify completed attempt is rejected.
        rel_file.write_text("go", encoding="utf-8")
        tick_thread.join(timeout=15)
        _wait_run_done(client, "live", "sync", ALICE, min_count=1)
        v_done = client.post("/api/identity/verify", json={"token": tok1, "audience": AUD_A, "check_active": True}).json()
        assert v_done == {"valid": False, "active": False, "reason": "run_completed"}

        # 4. A helper edit during a run leaves the original approval active.
        tok_file.unlink()
        rel_file.unlink()
        ws.store.set_schedule_state("sync", "* * * * *", time.time() - 120)
        tick_thread2 = threading.Thread(target=lambda: client.post("/api/schedule/tick", headers=ADMIN), daemon=True)
        tick_thread2.start()
        tok2 = _wait_file(tok_file)
        assert client.post("/api/identity/verify", json={"token": tok2, "audience": AUD_A, "check_active": True}).json()["active"] is True
        assert client.put("/p/live/api/files/lib/fmt.py", json={"source": "def tag():\n    return 'v2'\n"}, headers=ALICE).status_code == 200
        v_chg = client.post("/api/identity/verify", json={"token": tok2, "audience": AUD_A, "check_active": True}).json()
        assert v_chg["valid"] is True and v_chg["active"] is True and v_chg["reason"] == "active"
        rel_file.write_text("go", encoding="utf-8")
        tick_thread2.join(timeout=15)
        _wait_run_done(client, "live", "sync", ALICE, min_count=2)

        # 5. Manual run by Bob held open -> remove Bob as editor -> immediately access_lost.
        bob_tok_file = tmp_path / "tok_bob.txt"
        bob_rel_file = tmp_path / "rel_bob.txt"
        manual_src = f"""
import time
from pathlib import Path
import exuvia

@exuvia.node()
def manual_hold():
    tok = exuvia.identity_token({AUD_A!r})
    Path({str(bob_tok_file)!r}).write_text(tok, encoding="utf-8")
    deadline = time.time() + 15.0
    while not Path({str(bob_rel_file)!r}).exists() and time.time() < deadline:
        time.sleep(0.05)
    return {{"ok": True}}
"""
        assert client.put("/p/live/api/nodes/manual_hold", json={"source": manual_src}, headers=ALICE).status_code == 200
        assert client.post("/p/live/api/nodes/manual_hold/run", json={}, headers=BOB).status_code == 200
        tok_bob = _wait_file(bob_tok_file)
        assert client.post("/api/identity/verify", json={"token": tok_bob, "audience": AUD_A, "check_active": True}).json()["active"] is True
        # Remove Bob from the project -> immediately rejected!
        assert client.delete(f"/api/projects/live/sharing/people/user:{bob_uid}", headers=ALICE).status_code == 200
        v_lost = client.post("/api/identity/verify", json={"token": tok_bob, "audience": AUD_A, "check_active": True}).json()
        assert v_lost == {"valid": False, "active": False, "reason": "access_lost"}
        bob_rel_file.write_text("go", encoding="utf-8")
        _wait_run_done(client, "live", "manual_hold", ALICE, min_count=1)

        # 6. Retry: attempt 1 fails after recording its token, attempt 2 holds open ->
        #    attempt 1 is superseded and ONLY attempt 2 is active!
        att1_file = tmp_path / "att1.txt"
        att2_file = tmp_path / "att2.txt"
        att2_rel = tmp_path / "att2_rel.txt"
        retry_src = f"""
import time
from pathlib import Path
import exuvia

@exuvia.node(retries=1, retry_delay=0.1)
def flaky():
    tok = exuvia.identity_token({AUD_A!r})
    a1 = Path({str(att1_file)!r})
    if not a1.exists():
        a1.write_text(tok, encoding="utf-8")
        raise RuntimeError("boom on attempt 1")
    Path({str(att2_file)!r}).write_text(tok, encoding="utf-8")
    deadline = time.time() + 15.0
    while not Path({str(att2_rel)!r}).exists() and time.time() < deadline:
        time.sleep(0.05)
    return {{"ok": True}}
"""
        assert client.put("/p/live/api/nodes/flaky", json={"source": retry_src}, headers=ALICE).status_code == 200
        assert client.post("/p/live/api/nodes/flaky/run", json={}, headers=ALICE).status_code == 200
        tok_a1 = _wait_file(att1_file)
        tok_a2 = _wait_file(att2_file)
        assert tok_a1 != tok_a2

        v_sup = client.post("/api/identity/verify", json={"token": tok_a1, "audience": AUD_A, "check_active": True}).json()
        assert v_sup == {"valid": False, "active": False, "reason": "attempt_superseded"}
        v_a2 = client.post("/api/identity/verify", json={"token": tok_a2, "audience": AUD_A, "check_active": True}).json()
        assert v_a2["valid"] is True and v_a2["active"] is True and v_a2["claims"]["attempt"] == 2
        assert gw_client.get("/api/portfolio", headers={"Authorization": f"Bearer {tok_a1}"}).status_code == 403
        assert gw_client.get("/api/portfolio", headers={"Authorization": f"Bearer {tok_a2}"}).status_code == 200

        att2_rel.write_text("go", encoding="utf-8")
        _wait_run_done(client, "live", "flaky", ALICE, min_count=1)
        v_a2_done = client.post("/api/identity/verify", json={"token": tok_a2, "audience": AUD_A, "check_active": True}).json()
        assert v_a2_done == {"valid": False, "active": False, "reason": "run_completed"}


def test_live_attempt_verification_multi_replica_shared_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Acceptance test (#584): issue on Replica A, verify live on Replica B (where the project
    is not loaded in memory), then revoke and reapprove — original attempt must stay invalid."""
    shared_db = f"sqlite:///{tmp_path / 'shared.db'}"
    hub_dir = tmp_path / "hub"
    monkeypatch.setenv("EXUVIA_DB", shared_db)
    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_AUDIENCES", AUD_A)
    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_ISSUER", "https://hub.test")
    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_TTL", "300")
    monkeypatch.setenv("EXUVIA_ADMINS", "hubadmin")

    app_a = create_hub_app(hub_dir)
    app_b = create_hub_app(hub_dir)
    with TestClient(app_a) as client_a, TestClient(app_b) as client_b:
        assert client_a.get("/api/me", headers=ALICE).status_code == 200
        assert client_a.post("/api/projects", json={"id": "rep", "name": "Rep", "access": "private"}, headers=ALICE).status_code == 200

        tok_file = tmp_path / "tok_rep.txt"
        rel_file = tmp_path / "rel_rep.txt"
        src = f"""
import time
from pathlib import Path
import exuvia

@exuvia.node(schedule="* * * * *")
def sync():
    tok = exuvia.identity_token({AUD_A!r})
    Path({str(tok_file)!r}).write_text(tok, encoding="utf-8")
    deadline = time.time() + 15.0
    while not Path({str(rel_file)!r}).exists() and time.time() < deadline:
        time.sleep(0.05)
    return {{"ok": True}}
"""
        assert client_a.put("/p/rep/api/nodes/sync", json={"source": src}, headers=ALICE).status_code == 200
        assert client_a.post("/p/rep/api/nodes/sync/schedule/authorization", json={}, headers=ALICE).status_code == 200
        # Confirm Replica B has NOT loaded project "rep" into memory.
        assert "rep" not in app_b.state.hub._ctxs

        ws_a = app_a.state.hub._ctxs["rep"].ws
        ws_a.store.set_schedule_state("sync", "* * * * *", time.time() - 120)
        tick_thread = threading.Thread(target=lambda: client_a.post("/api/schedule/tick", headers=ADMIN), daemon=True)
        tick_thread.start()

        tok = _wait_file(tok_file)
        # 1. Verify on Replica B WITHOUT loading "rep" into Replica B's memory!
        assert "rep" not in app_b.state.hub._ctxs
        v_ok = client_b.post("/api/identity/verify", json={"token": tok, "audience": AUD_A, "check_active": True}).json()
        assert v_ok["valid"] is True and v_ok["active"] is True and v_ok["reason"] == "active"
        assert "rep" not in app_b.state.hub._ctxs

        # 2. Revoke on Replica B -> immediately rejected on Replica B.
        assert client_b.delete("/p/rep/api/nodes/sync/schedule/authorization", headers=ALICE).status_code == 200
        v_rev = client_b.post("/api/identity/verify", json={"token": tok, "audience": AUD_A, "check_active": True}).json()
        assert v_rev == {"valid": False, "active": False, "reason": "delegation_revoked"}

        # 3. Reapprove on Replica B -> original attempt MUST remain invalid!
        assert client_b.post("/p/rep/api/nodes/sync/schedule/authorization", json={}, headers=ALICE).status_code == 200
        v_reauth = client_b.post("/api/identity/verify", json={"token": tok, "audience": AUD_A, "check_active": True}).json()
        assert v_reauth == {"valid": False, "active": False, "reason": "delegation_reauthorized"}

        # Release run on Replica A -> completed attempt stays rejected on Replica B.
        rel_file.write_text("go", encoding="utf-8")
        tick_thread.join(timeout=15)
        _wait_run_done(client_a, "rep", "sync", ALICE, min_count=1)
        v_done = client_b.post("/api/identity/verify", json={"token": tok, "audience": AUD_A, "check_active": True}).json()
        assert v_done == {"valid": False, "active": False, "reason": "run_completed"}


# ============================================================================
# #585: Stable project instance ID across reloads, fresh on recreate/fork/restore
# ============================================================================
def test_project_instance_id_stability_metadata_and_mock_gateway_recreate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_AUDIENCES", AUD_A)
    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_ISSUER", "https://hub.test")
    monkeypatch.setenv("EXUVIA_ADMINS", "alice")

    hub_dir = tmp_path / "hub"
    app = create_hub_app(hub_dir)

    gw_port = _free_port()
    jwks_box: dict[str, Any] = {}
    gw = create_mock_gateway(
        audience=AUD_A,
        issuer="https://hub.test",
        get_jwks=lambda: jwks_box["jwks"],
        scope_by_project_instance=True,
    )
    gw_srv = _start_uvicorn(gw, gw_port)
    gw_url = f"http://127.0.0.1:{gw_port}"

    node_src = f"""
import httpx
import exuvia

@exuvia.node()
def fetch():
    tok = exuvia.identity_token({AUD_A!r})
    r = httpx.get("{gw_url}/api/portfolio", headers={{"Authorization": f"Bearer {{tok}}"}}, timeout=10)
    if r.status_code != 200:
        raise RuntimeError(f"gateway {{r.status_code}}: {{r.text}}")
    return r.json()
"""

    try:
        with TestClient(app) as client:
            jwks_box["jwks"] = client.get("/.well-known/jwks.json").json()
            alice_uid = client.get("/api/me", headers=ALICE).json()["user"]["uid"]
            assert client.post("/api/projects", json={"id": "reports", "name": "Reports"}, headers=ALICE).status_code == 200

            # Authenticated metadata endpoints all report the same opaque project_instance.
            proj_meta = client.get("/p/reports/api/project", headers=ALICE).json()
            access_meta = client.get("/p/reports/api/access", headers=ALICE).json()
            list_meta = {p["id"]: p for p in client.get("/api/projects", headers=ALICE).json()["projects"]}
            pi_1 = proj_meta["project_instance"]
            assert isinstance(pi_1, str) and len(pi_1) >= 16
            assert access_meta["project_instance"] == pi_1
            assert list_meta["reports"]["project_instance"] == pi_1

            # Share-link-only callers must NOT see project_instance.
            r_lk = client.post("/api/projects/reports/sharing/links", json={"name": "pub"}, headers=ALICE)
            assert r_lk.status_code == 201
            lk = r_lk.json()["token"]
            assert "project_instance" not in client.get("/p/reports/api/project", headers={"X-Exuvia-Link": lk}).json()
            assert "project_instance" not in client.get("/p/reports/api/access", headers={"X-Exuvia-Link": lk}).json()

            # Connect Alice on mock gateway scoped by (iss, sub, project_instance).
            r_conn = httpx.post(
                f"{gw_url}/connect/{alice_uid}/project/{pi_1}",
                json=[{"desk": "equities"}],
                timeout=10,
            )
            assert r_conn.status_code == 200

            assert client.put("/p/reports/api/nodes/fetch", json={"source": node_src}, headers=ALICE).status_code == 200
            res1 = client.post("/p/reports/api/nodes/fetch/run", json={"wait": 15}, headers=ALICE).json()
            assert res1["ok"], res1
            data1 = client.get("/p/reports/api/nodes/fetch/data", headers=ALICE).json()["value"]
            assert data1["verified"]["project"] == "reports"
            assert data1["verified"]["project_instance"] == pi_1
            assert data1["items"] == [{"desk": "equities"}]

            # Rename display name -> project_instance stays stable.
            assert client.patch("/p/reports/api/project", json={"name": "Quarterly Reports"}, headers=ALICE).json()["project_instance"] == pi_1

            # Fork gets a fresh project_instance.
            assert client.post("/api/projects/reports/fork", json={"id": "reports_fork"}, headers=ALICE).status_code == 200
            pi_fork = client.get("/p/reports_fork/api/project", headers=ALICE).json()["project_instance"]
            assert pi_fork != pi_1

            # Export hub before restart so we can test restore later.
            exported = client.get("/api/hub/export", headers=ALICE).content

        # Full hub restart / workspace eviction -> project_instance stays stable and gateway STILL accepts!
        close_shared()
        app2 = create_hub_app(hub_dir)
        with TestClient(app2) as client2:
            jwks_box["jwks"] = client2.get("/.well-known/jwks.json").json()
            assert client2.get("/p/reports/api/project", headers=ALICE).json()["project_instance"] == pi_1
            res2 = client2.post("/p/reports/api/nodes/fetch/run", json={"force": True, "wait": 15}, headers=ALICE).json()
            assert res2["ok"], res2
            data2 = client2.get("/p/reports/api/nodes/fetch/data", headers=ALICE).json()["value"]
            assert data2["verified"]["project_instance"] == pi_1

            # Delete and recreate with the SAME route ID "reports" -> gets a FRESH project_instance and LOSES access!
            assert client2.delete("/api/projects/reports", headers=ALICE).status_code == 200
            assert client2.post("/api/projects", json={"id": "reports", "name": "New Reports"}, headers=ALICE).status_code == 200
            pi_recreated = client2.get("/p/reports/api/project", headers=ALICE).json()["project_instance"]
            assert pi_recreated != pi_1

            assert client2.put("/p/reports/api/nodes/fetch", json={"source": node_src}, headers=ALICE).status_code == 200
            res3 = client2.post("/p/reports/api/nodes/fetch/run", json={"wait": 15}, headers=ALICE).json()
            assert not res3["ok"]
            runs3 = client2.get("/p/reports/api/nodes/fetch/runs", headers=ALICE).json()
            assert "403" in (runs3[0]["error"] or "")

            # Restoring a hub backup also assigns a fresh project_instance (archives cannot select the ID).
            assert client2.post("/api/hub/import", content=exported, headers=ALICE).status_code == 200
            pi_restored = client2.get("/p/reports/api/project", headers=ALICE).json()["project_instance"]
            assert pi_restored not in (pi_1, pi_recreated)
    finally:
        gw_srv.should_exit = True


# ============================================================================
# #586: Honor integration credential expiry (clock-controlled, no secret leaks)
# ============================================================================
def test_integration_credential_expiry_clock_controlled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("EXUVIA_ADMINS", "alice")
    now_box = {"t": 1_800_000_000.0}
    monkeypatch.setattr(integrations.time, "time", lambda: now_box["t"])

    app = create_hub_app(tmp_path / "hub")
    with TestClient(app) as client:
        assert client.get("/api/me", headers=ALICE).status_code == 200
        assert client.post("/api/projects", json={"id": "exp", "name": "Exp"}, headers=ALICE).status_code == 200

        # Lower-priority hub variables with the SAME names as the integrations.
        assert client.put("/api/hub/env/EXT_ACCESS", json={"value": "hub-fallback-access", "secret": True}, headers=ALICE).status_code == 200
        assert client.put("/api/hub/env/OAUTH_TOKEN", json={"value": "hub-fallback-oauth", "secret": True}, headers=ALICE).status_code == 200

        # Create: (1) expiring OAuth without refresh, (2) non-expiring OAuth, (3) expiring OAuth with refresh.
        for iid, env_var, name in (
            ("oauth-exp", "EXT_ACCESS", "OAuth Exp"),
            ("oauth-perm", "PERM_ACCESS", "OAuth Perm"),
            ("oauth-svc", "OAUTH_TOKEN", "OAuth Svc"),
        ):
            assert client.post(
                "/api/admin/integrations",
                headers=ALICE,
                json={
                    "id": iid,
                    "name": name,
                    "mode": "oauth",
                    "env_var": env_var,
                    "config": {
                        "authorize_url": f"https://{iid}.test/auth",
                        "token_url": f"https://{iid}.test/token",
                        "client_id": "cid",
                    },
                },
            ).status_code == 200

        hub = app.state.hub
        hub.integrations.save_connection(
            "oauth-exp", "exp", hub.keyring,
            access_token="exp-access-v1",
            expires_at=now_box["t"] + 100.0,
            account="alice@ext",
            now=now_box["t"],
        )
        hub.integrations.save_connection(
            "oauth-perm", "exp", hub.keyring,
            access_token="perm-access-v1",
            expires_at=None,
            account="perm@ext",
            now=now_box["t"],
        )
        hub.integrations.save_connection(
            "oauth-svc", "exp", hub.keyring,
            access_token="oauth-access-v1",
            refresh_token="oauth-refresh-v1",
            expires_at=now_box["t"] + 100.0,
            account="alice@oauth",
            now=now_box["t"],
        )

        # Nodes: one inspects env presence/hashes without printing raw values; one unrelated node.
        inspect_src = """
import hashlib, os, exuvia

@exuvia.node(schedule="* * * * *")
def check_env():
    def digest(name):
        v = os.environ.get(name)
        return None if v is None else hashlib.sha256(v.encode()).hexdigest()[:12]
    return {
        "has_access": "EXT_ACCESS" in os.environ,
        "has_perm": "PERM_ACCESS" in os.environ,
        "has_oauth": "OAUTH_TOKEN" in os.environ,
        "access_h": digest("EXT_ACCESS"),
        "oauth_h": digest("OAUTH_TOKEN"),
    }
"""
        unrelated_src = """
import exuvia

@exuvia.node()
def unrelated():
    return {"ok": True}
"""
        assert client.put("/p/exp/api/nodes/check_env", json={"source": inspect_src}, headers=ALICE).status_code == 200
        assert client.put("/p/exp/api/nodes/unrelated", json={"source": unrelated_src}, headers=ALICE).status_code == 200

        # 1. Current (t < expires_at): status not expired, values selected.
        listed_cur = {i["id"]: i for i in client.get("/api/projects/exp/integrations", headers=ALICE).json()}
        assert listed_cur["oauth-exp"]["expired"] is False
        assert listed_cur["oauth-exp"]["needs_reconnect"] is False

        assert client.post("/p/exp/api/nodes/check_env/run", json={"wait": 15}, headers=ALICE).json()["ok"]
        cur_val = client.get("/p/exp/api/nodes/check_env/data", headers=ALICE).json()["value"]
        assert cur_val["has_access"] is True
        assert cur_val["has_perm"] is True
        assert cur_val["has_oauth"] is True

        # 2. Advance clock to exact expiry boundary (t == expires_at) with FAILED OAuth refresh.
        now_box["t"] += 100.0
        refresh_mode = {"fail": True}

        def fake_refresh(cfg, secret, rtok, *, now=None):
            if refresh_mode["fail"]:
                return None, "token endpoint returned HTTP 400 (invalid_grant)"
            ts = now_box["t"] if now is None else now
            return ("oauth-access-v2", "oauth-refresh-v2", ts + 600.0), None

        monkeypatch.setattr(integrations, "_exchange_refresh_token_with_reason", fake_refresh)

        # Manual run at expiry boundary: expired without refresh + failed OAuth withheld, hub fallbacks blocked, perm intact!
        assert client.post("/p/exp/api/nodes/check_env/run", json={"force": True, "wait": 15}, headers=ALICE).json()["ok"]
        exp_val = client.get("/p/exp/api/nodes/check_env/data", headers=ALICE).json()["value"]
        assert exp_val["has_access"] is False
        assert exp_val["has_oauth"] is False
        assert exp_val["has_perm"] is True

        # Verify connection status distinguishes refresh failure & needs_reconnect.
        listed_exp = {i["id"]: i for i in client.get("/api/projects/exp/integrations", headers=ALICE).json()}
        assert listed_exp["oauth-exp"]["expired"] is True
        assert listed_exp["oauth-exp"]["needs_reconnect"] is True
        assert listed_exp["oauth-svc"]["expired"] is True
        assert listed_exp["oauth-svc"]["needs_reconnect"] is True
        assert listed_exp["oauth-svc"]["refresh_error"] and "invalid_grant" in listed_exp["oauth-svc"]["refresh_error"]
        assert listed_exp["oauth-svc"]["refresh_failed_at"] == now_box["t"]

        # Scheduled run applies the exact same expiry decision!
        ws = hub._ctxs["exp"].ws
        ws.store.set_schedule_state("check_env", "* * * * *", time.time() - 120)
        assert client.post("/api/schedule/tick", headers=ALICE).status_code == 200
        _wait_run_done(client, "exp", "check_env", ALICE, min_count=3)
        sched_val = client.get("/p/exp/api/nodes/check_env/data", headers=ALICE).json()["value"]
        assert sched_val["has_access"] is False
        assert sched_val["has_oauth"] is False
        assert sched_val["has_perm"] is True

        # Unrelated node is NOT blocked by expired integrations!
        assert client.post("/p/exp/api/nodes/unrelated/run", json={"wait": 15}, headers=ALICE).json()["ok"]

        # 3. Successful OAuth refresh clears refresh_error and rotates token; reconnecting oauth-exp restores access.
        refresh_mode["fail"] = False
        hub.integrations.save_connection(
            "oauth-exp", "exp", hub.keyring,
            access_token="exp-access-v2",
            expires_at=now_box["t"] + 600.0,
            account="alice@ext",
            now=now_box["t"],
        )
        assert client.post("/p/exp/api/nodes/check_env/run", json={"force": True, "wait": 15}, headers=ALICE).json()["ok"]
        rec_val = client.get("/p/exp/api/nodes/check_env/data", headers=ALICE).json()["value"]
        assert rec_val["has_access"] is True
        assert rec_val["has_oauth"] is True
        assert rec_val["access_h"] != cur_val["access_h"]
        assert rec_val["oauth_h"] != cur_val["oauth_h"]

        listed_rec = {i["id"]: i for i in client.get("/api/projects/exp/integrations", headers=ALICE).json()}
        assert listed_rec["oauth-exp"]["expired"] is False
        assert listed_rec["oauth-exp"]["needs_reconnect"] is False
        assert listed_rec["oauth-svc"]["expired"] is False
        assert listed_rec["oauth-svc"]["refresh_error"] is None
        assert listed_rec["oauth-svc"]["refresh_failed_at"] is None


# ============================================================================
# #587: User-confirmed project identity handoff to a second origin (hub mode only)
# ============================================================================
def test_confirmed_project_identity_handoff_two_editors_and_second_origin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from exuvia.server import create_app

    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_AUDIENCES", AUD_A)
    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_ISSUER", "https://hub.test")
    monkeypatch.setenv("EXUVIA_ADMINS", "hubadmin")
    actions_cfg = [
        {"label": "Docs", "url": "https://docs.example/p/{project}", "description": "Plain link"},
        {
            "label": "Connect Gateway",
            "url": "https://gateway.example/connect",
            "description": "Connect your account on gateway.example",
            "handoff": {
                "callback": "https://gateway.example/handoff/callback",
                "audience": AUD_A,
                "action": "connect",
                "ttl": 60,
            },
        },
    ]
    monkeypatch.setenv("EXUVIA_ACTIONS", json.dumps(actions_cfg))

    # Standalone `exuvia serve` never advertises handoff on host actions (hub-mode only).
    solo_dir = tmp_path / "solo"
    solo_dir.mkdir()
    with TestClient(create_app(solo_dir)) as solo_client:
        solo_actions = solo_client.get("/api/me", headers=ALICE).json()["host"]["actions"]
        assert all("handoff" not in a for a in solo_actions)

    app = create_hub_app(tmp_path / "hub")
    with TestClient(app) as client:
        alice_uid = client.get("/api/me", headers=ALICE).json()["user"]["uid"]
        bob_uid = client.get("/api/me", headers=BOB).json()["user"]["uid"]
        carol_uid = client.get("/api/me", headers=CAROL).json()["user"]["uid"]

        # Ordinary link action preserved without handoff key; handoff action advertises fixed origin/callback/audience.
        host_actions = client.get("/api/me", headers=ALICE).json()["host"]["actions"]
        assert host_actions[0] == {"label": "Docs", "url": "https://docs.example/p/{project}", "description": "Plain link"}
        assert host_actions[1]["handoff"] == {
            "origin": "https://gateway.example",
            "callback": "https://gateway.example/handoff/callback",
            "audience": AUD_A,
            "action": "connect",
        }

        assert client.post("/api/projects", json={"id": "handoff", "name": "Handoff", "access": "private"}, headers=ALICE).status_code == 200
        assert client.put("/api/projects/handoff/sharing/people", json={"user": bob_uid, "role": "editor"}, headers=ALICE).status_code == 200
        assert client.put("/api/projects/handoff/sharing/people", json={"user": carol_uid, "role": "viewer"}, headers=ALICE).status_code == 200
        pi = client.get("/p/handoff/api/project", headers=ALICE).json()["project_instance"]

        # Second origin gateway app (separate cookie jar, calls hub server-to-server to redeem).
        def redeem_on_hub(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            r = client.post("/api/identity/handoff/redeem", json=payload)
            return r.status_code, r.json()

        gw = create_mock_gateway(
            audience=AUD_A,
            issuer="https://hub.test",
            get_jwks=lambda: client.get("/.well-known/jwks.json").json(),
            redeem_handoff=redeem_on_hub,
            scope_by_project_instance=True,
            origin="https://gateway.example",
            callback_path="/handoff/callback",
        )
        gw_alice = TestClient(gw)
        gw_bob = TestClient(gw)

        # Unconfirmed POST (cancellation / link alone) refused; viewer refused; cross-site CSRF rejected.
        assert client.post(
            "/api/projects/handoff/actions/handoff",
            json={"label": "Connect Gateway", "confirmed": False},
            headers=ALICE,
        ).status_code == 400
        assert client.post(
            "/api/projects/handoff/actions/handoff",
            json={"label": "Connect Gateway", "confirmed": True},
            headers=CAROL,
        ).status_code == 403
        assert client.post(
            "/api/projects/handoff/actions/handoff",
            json={"label": "Connect Gateway", "confirmed": True},
            headers={**ALICE, "Sec-Fetch-Site": "cross-site"},
        ).status_code == 403
        assert client.post(
            "/api/projects/handoff/actions/handoff",
            json={"label": "Connect Gateway", "confirmed": True},
            headers={**ALICE, "Origin": "https://evil.example"},
        ).status_code == 403
        assert len(gw.state.project_grants) == 0

        # Alice explicitly confirms -> single-use code bound to tx, audience, origin, sub, project_instance.
        r_a = client.post(
            "/api/projects/handoff/actions/handoff",
            json={"label": "Connect Gateway", "tx": "tx-alice-browser-0001", "confirmed": True},
            headers=ALICE,
        )
        assert r_a.status_code == 200, r_a.text
        redir = r_a.json()["redirect_url"]
        qs = parse_qs(urlsplit(redir).query)
        code_a = qs["code"][0]
        assert qs["tx"][0] == "tx-alice-browser-0001"
        assert qs["project_instance"][0] == pi

        # Mismatched destination, audience, tx, or project_instance are rejected without echoing code.
        for bad_overrides, expected_reason in [
            ({"destination_origin": "https://evil.example"}, "destination_mismatch"),
            ({"audience": "https://other.example"}, "audience_mismatch"),
            ({"tx": "wrong-tx-nonce-0000"}, "transaction_mismatch"),
            ({"project_instance": "0" * 32}, "project_mismatch"),
        ]:
            bad_req = {
                "code": code_a,
                "audience": AUD_A,
                "destination_origin": "https://gateway.example",
                "callback_url": "https://gateway.example/handoff/callback",
                "tx": "tx-alice-browser-0001",
                "project": "handoff",
                "project_instance": pi,
                **bad_overrides,
            }
            bad_res = client.post("/api/identity/handoff/redeem", json=bad_req)
            assert bad_res.status_code == 401
            assert bad_res.json() == {"valid": False, "reason": expected_reason}
            assert code_a not in bad_res.text

        # Opening the callback GET on the second origin redeems server-to-server (no hub cookie!)
        # and establishes a session WITHOUT creating or revoking a grant yet.
        cb_a = gw_alice.get(urlsplit(redir).path + "?" + urlsplit(redir).query)
        assert cb_a.status_code == 200, cb_a.text
        assert cb_a.json()["grant_changed"] is False
        assert cb_a.json()["sub"] == alice_uid
        assert cb_a.json()["project_instance"] == pi
        assert len(gw.state.project_grants) == 0

        # Replay of the same code is rejected.
        replay = client.post(
            "/api/identity/handoff/redeem",
            json={
                "code": code_a,
                "audience": AUD_A,
                "destination_origin": "https://gateway.example",
                "callback_url": "https://gateway.example/handoff/callback",
                "tx": "tx-alice-browser-0001",
                "project": "handoff",
                "project_instance": pi,
            },
        )
        assert replay.status_code == 401 and replay.json() == {"valid": False, "reason": "handoff_replayed"}
        assert code_a not in replay.text

        # Cross-origin POST on gateway grant endpoint rejected.
        assert gw_alice.post(
            "/handoff/grant",
            json={"action": "connect", "items": [{"acct": "evil"}]},
            headers={"Origin": "https://evil.example"},
        ).status_code == 403

        # Explicit POST on gateway creates Alice's grant; provider token stays strictly on gateway.
        g_a = gw_alice.post("/handoff/grant", json={"action": "connect", "items": [{"acct": "alice-1"}]})
        assert g_a.status_code == 200 and g_a.json()["connected"] is True
        assert "provider_oauth_token" not in g_a.text

        # Expired handoff rejected.
        hub = app.state.hub
        exp_code, exp_tx, _ = hub.handoffs.create(
            audience=AUD_A,
            destination_origin="https://gateway.example",
            callback_url="https://gateway.example/handoff/callback",
            action="connect",
            sub=alice_uid,
            user_name="alice",
            user_email="alice@example.com",
            project="handoff",
            project_instance=pi,
            ttl=5.0,
            now=time.time() - 30.0,
        )
        r_exp = client.post(
            "/api/identity/handoff/redeem",
            json={"code": exp_code, "audience": AUD_A, "tx": exp_tx, "destination_origin": "https://gateway.example"},
        )
        assert r_exp.status_code == 401 and r_exp.json() == {"valid": False, "reason": "handoff_expired"}

        # Access removed between confirmation and redemption -> rejected with 403 access_lost!
        r_bob1 = client.post(
            "/api/projects/handoff/actions/handoff",
            json={"label": "Connect Gateway", "tx": "tx-bob-browser-00001", "confirmed": True},
            headers=BOB,
        )
        assert r_bob1.status_code == 200
        redir_b1 = r_bob1.json()["redirect_url"]
        assert client.delete(f"/api/projects/handoff/sharing/people/user:{bob_uid}", headers=ALICE).status_code == 200
        cb_b1 = gw_bob.get(urlsplit(redir_b1).path + "?" + urlsplit(redir_b1).query)
        assert cb_b1.status_code == 403 and cb_b1.json()["reason"] == "access_lost"

        # Restore Bob as editor -> Bob connects and then disconnects his own grant; Alice's grant stays untouched!
        assert client.put("/api/projects/handoff/sharing/people", json={"user": bob_uid, "role": "editor"}, headers=ALICE).status_code == 200
        r_bob2 = client.post(
            "/api/projects/handoff/actions/handoff",
            json={"label": "Connect Gateway", "tx": "tx-bob-browser-00002", "confirmed": True},
            headers=BOB,
        )
        assert r_bob2.status_code == 200
        redir_b2 = r_bob2.json()["redirect_url"]
        assert gw_bob.get(urlsplit(redir_b2).path + "?" + urlsplit(redir_b2).query).status_code == 200
        assert gw_bob.post("/handoff/grant", json={"action": "connect", "items": [{"acct": "bob-1"}]}).status_code == 200
        assert ("https://hub.test", alice_uid, pi) in gw.state.project_grants
        assert ("https://hub.test", bob_uid, pi) in gw.state.project_grants

        # Bob disconnects -> only Bob's grant removed, Alice's grant untouched!
        assert gw_bob.post("/handoff/grant", json={"action": "disconnect"}).status_code == 200
        assert ("https://hub.test", bob_uid, pi) not in gw.state.project_grants
        assert ("https://hub.test", alice_uid, pi) in gw.state.project_grants

        # Correlate Alice's handoff grant with a #577/#585 run-identity JWT!
        alice_tok = hub.run_identity.mint(
            user=hub.users.get(alice_uid),
            project="handoff",
            project_instance=pi,
            node="sync",
            run_id="r1",
            attempt=1,
            trigger="manual",
            delegated=False,
            audience=AUD_A,
        )
        port_res = gw_alice.get("/api/portfolio", headers={"Authorization": f"Bearer {alice_tok}"})
        assert port_res.status_code == 200 and port_res.json()["items"] == [{"acct": "alice-1"}]


@pytest.mark.parametrize(
    "bad_actions",
    [
        '[{"label": "Bad", "url": "https://a.example/", "handoff": {"callback": "https://b.example/cb", "audience": "aud"}}]',
        '[{"label": "Bad", "url": "https://a.example/", "handoff": {"callback": "https://a.example/{project}", "audience": "aud"}}]',
        '[{"label": "Bad", "url": "https://a.example/", "handoff": {"callback": "https://a.example/cb", "audience": ""}}]',
        '[{"label": "Bad", "url": "https://a.example/", "handoff": {"callback": "https://a.example/cb", "audience": "aud", "ttl": 999}}]',
    ],
)
def test_bad_handoff_action_config_stops_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad_actions: str):
    monkeypatch.setenv("EXUVIA_ACTIONS", bad_actions)
    with pytest.raises(SystemExit):
        create_hub_app(tmp_path / "hub")


# ============================================================================
# #588: Project-sharing boundary for EXUVIA_DELEGATED_OUTPUT_POLICY=private
# ============================================================================
def test_delegated_output_visibility_policy_private_enforcement(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Under EXUVIA_DELEGATED_OUTPUT_POLICY=private, wider project sharing is blocked
    during an active delegated run AND after the schedule is revoked, until restricted
    results and derived state/posts are cleared."""
    monkeypatch.setenv("EXUVIA_DELEGATED_OUTPUT_POLICY", "private")
    monkeypatch.setenv("EXUVIA_ADMINS", "hubadmin")
    monkeypatch.setenv("EXUVIA_RUN_IDENTITY_AUDIENCES", AUD_A)

    # Bad policy value fails startup.
    monkeypatch.setenv("EXUVIA_DELEGATED_OUTPUT_POLICY", "bogus")
    with pytest.raises(SystemExit):
        delegation.check()
    monkeypatch.setenv("EXUVIA_DELEGATED_OUTPUT_POLICY", "private")

    # Hub with EXUVIA_SHARING=off cannot enforce private policy -> refuses authorization.
    monkeypatch.setenv("EXUVIA_SHARING", "off")
    app_noshare = create_hub_app(tmp_path / "hub_noshare")
    with TestClient(app_noshare) as c_ns:
        assert c_ns.post("/api/projects", json={"id": "p", "name": "P"}, headers=ALICE).status_code == 200
        assert c_ns.put(
            "/p/p/api/nodes/n",
            json={"source": "import exuvia\n@exuvia.node(schedule='* * * * *')\ndef n():\n    return [{'v': 1}]\n"},
            headers=ALICE,
        ).status_code == 200
        r_ns = c_ns.post("/p/p/api/nodes/n/schedule/authorization", json={}, headers=ALICE)
        assert r_ns.status_code == 403 and "EXUVIA_SHARING=off" in r_ns.json()["detail"]
    monkeypatch.delenv("EXUVIA_SHARING")
    close_shared()

    app = create_hub_app(tmp_path / "hub")
    with TestClient(app) as client:
        assert client.get("/api/me", headers=ADMIN).status_code == 200
        alice_uid = client.get("/api/me", headers=ALICE).json()["user"]["uid"]
        bob_uid = client.get("/api/me", headers=BOB).json()["user"]["uid"]

        assert client.post("/api/projects", json={"id": "priv", "name": "Priv", "access": "private"}, headers=ALICE).status_code == 200

        hold_file = tmp_path / "midrun_started.txt"
        rel_file = tmp_path / "midrun_release.txt"
        secret_src = f"""
import time
from pathlib import Path
import pandas as pd
import exuvia

@exuvia.node(schedule="* * * * *")
def secret_feed():
    exuvia.identity_token({AUD_A!r})
    st = exuvia.state()
    st["seen"] = st.get("seen", 0) + 1
    exuvia.post("private delegated summary")
    marker = Path({str(hold_file)!r})
    rel = Path({str(rel_file)!r})
    if rel.exists() and rel.read_text(encoding="utf-8").strip() == "hold":
        marker.write_text("running", encoding="utf-8")
        deadline = time.time() + 15.0
        while rel.read_text(encoding="utf-8").strip() == "hold" and time.time() < deadline:
            time.sleep(0.05)
    return pd.DataFrame([{{"secret_val": "alice-confidential-123"}}])
"""
        downstream_src = """
import pandas as pd
import exuvia

@exuvia.node(cascade=True)
def derived(secret_feed):
    return pd.DataFrame([{"derived": str(secret_feed["secret_val"].iloc[0]) + "-derived"}])
"""
        ordinary_src = """
import pandas as pd
import exuvia

@exuvia.node(schedule="* * * * *")
def ordinary_feed():
    return pd.DataFrame([{"public_val": "ok-ordinary"}])
"""
        assert client.put("/p/priv/api/nodes/secret_feed", json={"source": secret_src}, headers=ALICE).status_code == 200
        assert client.put("/p/priv/api/nodes/derived", json={"source": downstream_src}, headers=ALICE).status_code == 200
        assert client.put("/p/priv/api/nodes/ordinary_feed", json={"source": ordinary_src}, headers=ALICE).status_code == 200

        # Pre-approval visibility clearly shows effective audience, policy, and admin access.
        auth_view = client.get("/p/priv/api/nodes/secret_feed/schedule/authorization", headers=ALICE).json()
        assert auth_view["visibility"]["policy"] == "private"
        assert auth_view["visibility"]["shared"] is False
        assert "admin" in auth_view["visibility"]["admin_access"].lower()

        # Prepare a shared group and a private group (owned by Alice) for group tests.
        r_shared_grp = client.post("/api/groups", json={"name": "SharedTeam"}, headers=ALICE)
        assert r_shared_grp.status_code == 201
        shared_gid = r_shared_grp.json()["id"]
        assert client.put(f"/api/groups/{shared_gid}/people", json={"user": bob_uid, "role": "viewer"}, headers=ALICE).status_code == 200

        r_priv_grp = client.post("/api/groups", json={"name": "SoloTeam"}, headers=ALICE)
        assert r_priv_grp.status_code == 201
        priv_gid = r_priv_grp.json()["id"]

        # Bob submits an access request so we can test approval blocking too.
        r_req = client.post("/api/projects/priv/sharing/requests", json={"role": "viewer", "message": "please"}, headers=BOB)
        assert r_req.status_code in (200, 201), r_req.text

        def assert_wider_sharing_blocked():
            # 1. Direct member grant
            r1 = client.put("/api/projects/priv/sharing/people", json={"user": bob_uid, "role": "viewer"}, headers=ALICE)
            assert r1.status_code == 409, r1.text
            # 2. General access broadening
            r2 = client.patch("/api/projects/priv/sharing", json={"general": "view"}, headers=ALICE)
            assert r2.status_code == 409, r2.text
            # 3. Ownership transfer
            r3 = client.patch("/api/projects/priv/sharing", json={"owner": bob_uid}, headers=ALICE)
            assert r3.status_code == 409, r3.text
            # 4. Share link creation
            r4 = client.post("/api/projects/priv/sharing/links", json={"name": "ext-link"}, headers=ALICE)
            assert r4.status_code == 409, r4.text
            # 5. Access request approval
            r5 = client.post(f"/api/projects/priv/sharing/requests/{bob_uid}/approve", json={"role": "viewer"}, headers=ALICE)
            assert r5.status_code == 409, r5.text
            # 6. Moving to a shared group
            r6 = client.put("/api/projects/priv/group", json={"group": shared_gid}, headers=ALICE)
            assert r6.status_code == 409, r6.text

        # Authorize secret_feed while private.
        assert client.post("/p/priv/api/nodes/secret_feed/schedule/authorization", json={}, headers=ALICE).status_code == 200
        ws = app.state.hub._ctxs["priv"].ws

        # --- Test A: Sharing change DURING an active delegated run is blocked (409) ---
        rel_file.write_text("hold", encoding="utf-8")
        hold_file.unlink(missing_ok=True)
        ws.store.set_schedule_state("secret_feed", "* * * * *", time.time() - 120)
        ws.store.set_schedule_state("ordinary_feed", "* * * * *", time.time() - 120)
        tick_t = threading.Thread(target=lambda: client.post("/api/schedule/tick", headers=ADMIN), daemon=True)
        tick_t.start()
        _wait_file(hold_file)

        assert_wider_sharing_blocked()

        rel_file.write_text("go", encoding="utf-8")
        tick_t.join(timeout=15)
        runs_s = _wait_run_done(client, "priv", "secret_feed", ALICE, min_count=1)
        _wait_run_done(client, "priv", "derived", ALICE, min_count=1)
        _wait_run_done(client, "priv", "ordinary_feed", ALICE, min_count=1)
        assert runs_s[0]["status"] == "success"

        # --- Test B: Revoke schedule authorization — sharing STILL blocked until outputs/state/posts are cleared ---
        assert client.delete("/p/priv/api/nodes/secret_feed/schedule/authorization?clear=true", headers=ALICE).status_code == 200
        sched_info = client.get("/p/priv/api/schedule", headers=ALICE).json()
        assert sched_info["restricted_outputs"]["has_data"] is True
        assert sched_info["restricted_outputs"]["runs"] >= 2  # secret_feed + derived
        assert len(sched_info["restricted_outputs"]["state_nodes"]) >= 1
        assert sched_info["restricted_outputs"]["posts"] >= 1

        assert_wider_sharing_blocked()

        # Moving into a private group (only Alice) IS allowed, but broadening that group is blocked (409)!
        assert client.put("/api/projects/priv/group", json={"group": priv_gid}, headers=ALICE).status_code == 200
        assert client.put(f"/api/groups/{priv_gid}/people", json={"user": bob_uid, "role": "viewer"}, headers=ALICE).status_code == 409
        assert client.patch(f"/api/groups/{priv_gid}", json={"owner": bob_uid}, headers=ALICE).status_code == 409
        assert client.put("/api/projects/priv/group", json={"group": None}, headers=ALICE).status_code == 200

        # --- Test C: Clearing restricted results and derived state unlocks sharing ---
        cleared = client.post("/p/priv/api/delegation/clear-outputs", headers=ALICE)
        assert cleared.status_code == 200, cleared.text
        c_body = cleared.json()
        assert c_body["ok"] is True and c_body["runs"] >= 2 and c_body["state_nodes"] >= 1 and c_body["posts"] >= 1
        assert client.get("/p/priv/api/schedule", headers=ALICE).json()["restricted_outputs"]["has_data"] is False

        # Restricted data & posts are gone, while ordinary_feed's non-restricted output remains intact!
        assert client.get("/p/priv/api/nodes/secret_feed/data", headers=ALICE).json()["kind"] is None
        assert client.get("/p/priv/api/nodes/derived/data", headers=ALICE).json()["kind"] is None
        assert client.get("/p/priv/api/nodes/ordinary_feed/data", headers=ALICE).json()["rows"] == [["ok-ordinary"]]

        # Wider sharing now succeeds cleanly!
        assert client.put("/api/projects/priv/sharing/people", json={"user": bob_uid, "role": "viewer"}, headers=ALICE).status_code == 200
        assert client.get("/p/priv/api/nodes/ordinary_feed/data", headers=BOB).json()["rows"] == [["ok-ordinary"]]
        # And while shared, authorizing a delegated schedule is still refused (403).
        assert client.post("/p/priv/api/nodes/secret_feed/schedule/authorization", json={}, headers=ALICE).status_code == 403
        # Ordinary schedules continue running normally while shared.
        ord_prev = len(client.get("/p/priv/api/nodes/ordinary_feed/runs", headers=ALICE).json())
        ws.store.set_schedule_state("ordinary_feed", "* * * * *", time.time() - 120)
        assert client.post("/api/schedule/tick", headers=ADMIN).status_code == 200
        ord_runs = _wait_run_done(client, "priv", "ordinary_feed", ALICE, min_count=ord_prev + 1)
        assert ord_runs[0]["status"] == "success"

        # Verify Alice's uid wasn't unused (for lint)
        assert alice_uid
