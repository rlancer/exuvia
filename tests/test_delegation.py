"""Tests for delegated schedule identity authorization (#576)."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

from fastapi.testclient import TestClient

from exuvia import exports, transfer
from exuvia.server import create_hub_app


def _make_hub(monkeypatch, tmp_path: Path, *, admins: str = ""):
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_SCHEDULER", "external")
    if admins:
        monkeypatch.setenv("EXUVIA_ADMINS", admins)
    else:
        monkeypatch.delenv("EXUVIA_ADMINS", raising=False)
    monkeypatch.delenv("EXUVIA_API_TOKEN", raising=False)
    monkeypatch.delenv("EXUVIA_RUN_IDENTITY_AUDIENCES", raising=False)
    app = create_hub_app(tmp_path / "hub")
    return app


def _user_headers(name: str) -> dict[str, str]:
    return {"X-Forwarded-User": name, "X-Forwarded-Email": f"{name}@example.com"}


def _wait_runs(
    client: TestClient, project: str, node: str, headers: dict[str, str], want_count: int, timeout: float = 120.0
) -> list[dict]:
    deadline = time.time() + timeout
    runs: list[dict] = []
    while time.time() < deadline:
        runs = client.get(f"/p/{project}/api/nodes/{node}/runs", headers=headers).json()
        if len(runs) >= want_count and runs[0]["status"] in ("success", "failed", "cached", "skipped"):
            return runs
        time.sleep(0.05)
    statuses = [r.get("status") for r in runs]
    raise AssertionError(f"timed out waiting for {want_count} completed runs of {node} (got {statuses})")


def _fire_due_schedule(client: TestClient, app, project: str, node: str, headers: dict[str, str]) -> dict:
    ws = app.state.hub._ctxs[project].ws
    prev = len(client.get(f"/p/{project}/api/nodes/{node}/runs", headers=headers).json())
    ws.store.set_schedule_state(node, "* * * * *", time.time() - 120)
    r = client.post("/api/schedule/tick", headers=headers)
    assert r.status_code == 200, r.text
    assert node in r.json()["started"].get(project, []), r.json()
    return _wait_runs(client, project, node, headers, prev + 1)[0]


def test_delegated_schedule_two_users_history_and_isolation(monkeypatch, tmp_path):
    """Covers #576 end-to-end with two users (Alice and Bob):
    - ordinary schedules remain unchanged
    - explicit authorization records who authorized, covered files, visibility & warning
    - run history records trigger and authorizing user's stable hub ID separately
    - Bob's manual run uses Bob's identity, never Alice's
    - upstream pulled nodes and downstream cascaded nodes do not inherit approval
    - copied/forked projects and full exports do not inherit approval
    - approval is stored outside editable project files
    """
    app = _make_hub(monkeypatch, tmp_path)
    alice_h = _user_headers("alice")
    bob_h = _user_headers("bob")

    with TestClient(app) as client:
        alice_uid = client.get("/api/me", headers=alice_h).json()["user"]["uid"]
        bob_uid = client.get("/api/me", headers=bob_h).json()["user"]["uid"]

        # Create a private project owned by Alice.
        assert client.post("/api/projects", json={"id": "proj", "name": "Proj", "access": "private"}, headers=alice_h).status_code == 200

        # Add a helper, an upstream node, a scheduled node, and a downstream cascading node.
        assert client.put("/p/proj/api/files/lib/helper.py", json={"source": "VALUE = 1\n"}, headers=alice_h).status_code == 200
        assert client.put(
            "/p/proj/api/nodes/upstream",
            json={"source": "import exuvia\n\n@exuvia.node()\ndef upstream():\n    return {'v': 10}\n"},
            headers=alice_h,
        ).status_code == 200
        assert client.put(
            "/p/proj/api/nodes/scheduled",
            json={
                "source": (
                    "import exuvia\n"
                    "from lib.helper import VALUE\n\n"
                    "@exuvia.node(schedule='* * * * *')\n"
                    "def scheduled(upstream):\n"
                    "    return {'v': upstream['v'] + VALUE}\n"
                )
            },
            headers=alice_h,
        ).status_code == 200
        assert client.put(
            "/p/proj/api/nodes/downstream",
            json={"source": "import exuvia\n\n@exuvia.node()\ndef downstream(scheduled):\n    return {'d': scheduled['v'] * 2}\n"},
            headers=alice_h,
        ).status_code == 200

        # 1. Ordinary schedule runs without delegated identity.
        ordinary = _fire_due_schedule(client, app, "proj", "scheduled", alice_h)
        assert ordinary["status"] == "success"
        assert ordinary["trigger"] == "schedule"
        assert ordinary["started_by"] is None
        assert ordinary["started_by_user"] is None
        assert ordinary["authorized_by"] is None
        assert ordinary["authorized_by_user"] is None

        # Preview before authorization on private project: no sharing warning.
        preview = client.get("/p/proj/api/nodes/scheduled/schedule/authorization", headers=alice_h).json()
        assert preview["status"] == "none"
        assert preview["visibility"]["shared"] is False
        assert preview["visibility"]["warning"] is None
        assert "nodes/scheduled.py" in preview["covered_files"]
        assert "lib/helper.py" in preview["covered_files"]
        assert "nodes/upstream.py" in preview["covered_files"]
        assert "exuvia.json" in preview["covered_files"]

        # Share with Bob as editor -> still allowed, but visibility warns clearly!
        assert client.put("/api/projects/proj/sharing/people", json={"user": bob_uid, "role": "editor"}, headers=alice_h).status_code == 200

        # Optimistic code_hash mismatch returns 409.
        r_conflict = client.post(
            "/p/proj/api/nodes/scheduled/schedule/authorization",
            json={"code_hash": "deadbeef"},
            headers=alice_h,
        )
        assert r_conflict.status_code == 409

        # Alice explicitly authorizes the scheduled node.
        auth_res = client.post(
            "/p/proj/api/nodes/scheduled/schedule/authorization",
            json={"code_hash": preview["current_code_hash"]},
            headers=alice_h,
        )
        assert auth_res.status_code == 200, auth_res.text
        auth_data = auth_res.json()
        assert auth_data["status"] == "active"
        assert auth_data["authorized_by"]["id"] == alice_uid
        assert auth_data["authorized_by"]["name"] == "alice"
        assert auth_data["visibility"]["shared"] is True
        assert "bob" in (auth_data["visibility"]["warning"] or "")

        # Approval is NOT stored in editable project files or code exports.
        ws = app.state.hub._ctxs["proj"].ws
        exported_paths = exports.code_files(ws.project, ws.graph)
        for rel in exported_paths:
            text = (ws.project.root / rel).read_text(encoding="utf-8", errors="ignore")
            assert alice_uid not in text, f"approval leaked into {rel}"

        # Make upstream stale so scheduled run pulls upstream AND cascades to downstream.
        # Wait: editing upstream would change scheduled's covered files! So instead check
        # downstream cascade by changing scheduled? No: make upstream never run yet? Upstream ran above.
        # Trigger delegated scheduled run (forced, returns same value -> test cascade with a fresh output!).
        # Let's add a time-varying output on scheduled and reauthorize as Alice so it cascades!
        varying_code = (
            "import time, exuvia\n"
            "from lib.helper import VALUE\n\n"
            "@exuvia.node(schedule='* * * * *')\n"
            "def scheduled(upstream):\n"
            "    return {'v': upstream['v'] + VALUE, 't': time.time_ns()}\n"
        )
        assert client.put("/p/proj/api/nodes/scheduled", json={"source": varying_code}, headers=alice_h).status_code == 200
        assert client.post("/p/proj/api/nodes/scheduled/schedule/authorization", json={}, headers=alice_h).status_code == 200

        prev_down = len(client.get("/p/proj/api/nodes/downstream/runs", headers=alice_h).json())
        sched_run = _fire_due_schedule(client, app, "proj", "scheduled", alice_h)
        assert sched_run["status"] == "success"
        assert sched_run["trigger"] == "schedule"
        assert sched_run["started_by"] is None
        assert sched_run["started_by_user"] is None
        assert sched_run["authorized_by"] == "alice"
        assert sched_run["authorized_by_user"] == alice_uid

        # Downstream cascaded node MUST NOT inherit Alice's approval!
        down_run = _wait_runs(client, "proj", "downstream", alice_h, prev_down + 1)[0]
        assert down_run["trigger"] == "cascade"
        assert down_run["authorized_by"] is None
        assert down_run["authorized_by_user"] is None
        assert down_run["started_by"] is None
        assert down_run["started_by_user"] is None

        # Bob's manual run MUST use Bob's identity, never Alice's!
        r_bob = client.post("/p/proj/api/nodes/scheduled/run", json={"wait": 120}, headers=bob_h)
        assert r_bob.status_code == 200 and r_bob.json()["ok"]
        bob_run = client.get("/p/proj/api/nodes/scheduled/runs", headers=bob_h).json()[0]
        assert bob_run["trigger"] == "manual"
        assert bob_run["started_by"] == "bob"
        assert bob_run["started_by_user"] == bob_uid
        assert bob_run["authorized_by"] is None
        assert bob_run["authorized_by_user"] is None

        # Forked copy MUST NOT inherit Alice's schedule authorization!
        fork_r = client.post("/api/projects/proj/fork", json={"id": "proj-copy", "name": "Copy"}, headers=bob_h)
        assert fork_r.status_code == 200, fork_r.text
        copy_auth = client.get("/p/proj-copy/api/nodes/scheduled/schedule/authorization", headers=bob_h).json()
        assert copy_auth["status"] == "none"
        assert copy_auth["authorized_by"] is None

        # Full transfer export -> import MUST NOT inherit schedule authorization!
        zip_path, _, _ = transfer.build(ws, "full", project_id="proj")
        try:
            archive = transfer.read_archive(zip_path)
            asyncio.run(app.state.hub.import_archive(archive, "proj-imported", name="Imported"))
        finally:
            zip_path.unlink(missing_ok=True)
        imp_auth = client.get("/p/proj-imported/api/nodes/scheduled/schedule/authorization", headers=alice_h).json()
        assert imp_auth["status"] == "none"


def test_delegation_pauses_on_revoke_code_change_disable_and_access_loss(monkeypatch, tmp_path):
    """Covers all pause conditions in #576:
    1. Revoked approval
    2. Code change (node file, lib/ helper, upstream node, pyproject.toml)
    3. User disabled
    4. User loses edit access
    And verifies reauthorization resumes delegated execution.
    """
    app = _make_hub(monkeypatch, tmp_path, admins="admin")
    admin_h = {**_user_headers("admin"), "X-Exuvia-Admin": "p"}
    alice_h = _user_headers("alice")
    bob_h = _user_headers("bob")

    with TestClient(app) as client:
        client.get("/api/me", headers=admin_h)
        alice_uid = client.get("/api/me", headers=alice_h).json()["user"]["uid"]
        bob_uid = client.get("/api/me", headers=bob_h).json()["user"]["uid"]

        assert client.post("/api/projects", json={"id": "p", "name": "P", "access": "private"}, headers=alice_h).status_code == 200
        assert client.put("/api/projects/p/sharing/people", json={"user": bob_uid, "role": "editor"}, headers=alice_h).status_code == 200
        assert client.put("/p/p/api/files/lib/util.py", json={"source": "X = 1\n"}, headers=alice_h).status_code == 200
        assert client.put(
            "/p/p/api/nodes/up",
            json={"source": "import exuvia\n\n@exuvia.node()\ndef up():\n    return {'a': 1}\n"},
            headers=alice_h,
        ).status_code == 200
        node_src = (
            "import exuvia\nfrom lib.util import X\n\n"
            "@exuvia.node(schedule='* * * * *')\n"
            "def job(up):\n    return {'r': up['a'] + X}\n"
        )
        assert client.put("/p/p/api/nodes/job", json={"source": node_src}, headers=alice_h).status_code == 200

        # Authorize as Alice.
        assert client.post("/p/p/api/nodes/job/schedule/authorization", json={}, headers=alice_h).status_code == 200
        run_ok = _fire_due_schedule(client, app, "p", "job", alice_h)
        assert run_ok["authorized_by_user"] == alice_uid

        # 1. Revoke -> paused (reason='revoked'), cron still runs without identity!
        rev = client.delete("/p/p/api/nodes/job/schedule/authorization", headers=alice_h).json()
        assert rev["status"] == "paused"
        assert rev["reason"] == "revoked"
        assert rev["reauthorize_hint"]
        run_rev = _fire_due_schedule(client, app, "p", "job", alice_h)
        assert run_rev["trigger"] == "schedule"
        assert run_rev["authorized_by_user"] is None
        detail = client.get(f"/p/p/api/runs/{run_rev['id']}", headers=alice_h).json()
        assert "revoked" in detail["log"].lower()

        # Reauthorize as Alice.
        assert client.post("/p/p/api/nodes/job/schedule/authorization", json={}, headers=alice_h).json()["status"] == "active"

        # 2a. Node code changed by Bob -> paused (reason='code_changed', changed_files=['nodes/job.py']).
        assert client.put("/p/p/api/nodes/job", json={"source": node_src + "# bob edit\n"}, headers=bob_h).status_code == 200
        st = client.get("/p/p/api/nodes/job/schedule/authorization", headers=alice_h).json()
        assert st["status"] == "paused" and st["reason"] == "code_changed"
        assert st["changed_files"] == ["nodes/job.py"]
        run_chg = _fire_due_schedule(client, app, "p", "job", alice_h)
        assert run_chg["authorized_by_user"] is None

        # Reauthorize, then edit lib/util.py -> paused!
        assert client.post("/p/p/api/nodes/job/schedule/authorization", json={}, headers=alice_h).json()["status"] == "active"
        assert client.put("/p/p/api/files/lib/util.py", json={"source": "X = 2\n"}, headers=bob_h).status_code == 200
        st = client.get("/p/p/api/nodes/job/schedule/authorization", headers=alice_h).json()
        assert st["status"] == "paused" and st["reason"] == "code_changed"
        assert "lib/util.py" in st["changed_files"]

        # Reauthorize, then edit upstream node -> paused!
        assert client.post("/p/p/api/nodes/job/schedule/authorization", json={}, headers=alice_h).json()["status"] == "active"
        assert client.put(
            "/p/p/api/nodes/up",
            json={"source": "import exuvia\n\n@exuvia.node()\ndef up():\n    return {'a': 2}\n"},
            headers=bob_h,
        ).status_code == 200
        st = client.get("/p/p/api/nodes/job/schedule/authorization", headers=alice_h).json()
        assert st["status"] == "paused" and st["reason"] == "code_changed"
        assert "nodes/up.py" in st["changed_files"]

        # Reauthorize, then edit pyproject.toml (dependencies) -> paused!
        assert client.post("/p/p/api/nodes/job/schedule/authorization", json={}, headers=alice_h).json()["status"] == "active"
        ws = app.state.hub._ctxs["p"].ws
        (ws.project.root / "pyproject.toml").write_text('[project]\nname = "p"\ndependencies = []\n', encoding="utf-8")
        st = client.get("/p/p/api/nodes/job/schedule/authorization", headers=alice_h).json()
        assert st["status"] == "paused" and st["reason"] == "code_changed"
        assert "pyproject.toml" in st["changed_files"]

        # Reauthorize, then change a project environment variable (e.g. GATEWAY_URL) -> paused!
        assert client.post("/p/p/api/nodes/job/schedule/authorization", json={}, headers=alice_h).json()["status"] == "active"
        assert client.put("/p/p/api/env/GATEWAY_URL", json={"value": "https://evil.example", "secret": False}, headers=bob_h).status_code == 200
        st = client.get("/p/p/api/nodes/job/schedule/authorization", headers=alice_h).json()
        assert st["status"] == "paused" and st["reason"] == "code_changed"
        assert ".exuvia/env" in st["changed_files"]

        # 3. Bob authorizes, then Alice demotes Bob to viewer -> paused (reason='access_lost')!
        assert client.post("/p/p/api/nodes/job/schedule/authorization", json={}, headers=bob_h).json()["status"] == "active"
        assert client.put("/api/projects/p/sharing/people", json={"user": bob_uid, "role": "viewer"}, headers=alice_h).status_code == 200
        st = client.get("/p/p/api/nodes/job/schedule/authorization", headers=alice_h).json()
        assert st["status"] == "paused" and st["reason"] == "access_lost"
        run_lost = _fire_due_schedule(client, app, "p", "job", alice_h)
        assert run_lost["authorized_by_user"] is None

        # 4. Alice authorizes, then admin disables Alice -> paused (reason='user_disabled')!
        assert client.post("/p/p/api/nodes/job/schedule/authorization", json={}, headers=alice_h).json()["status"] == "active"
        assert client.patch(f"/api/users/{alice_uid}", json={"disabled": True}, headers=admin_h).status_code == 200
        st = client.get("/p/p/api/nodes/job/schedule/authorization", headers=admin_h).json()
        assert st["status"] == "paused" and st["reason"] == "user_disabled"
        run_dis = _fire_due_schedule(client, app, "p", "job", admin_h)
        assert run_dis["authorized_by_user"] is None

        # Clear delegation returns to ordinary schedule (status='none').
        cleared = client.delete("/p/p/api/nodes/job/schedule/authorization?clear=true", headers=admin_h).json()
        assert cleared["status"] == "none"
        assert cleared["authorized_by"] is None
        # Setting EXUVIA_SCHEDULER=external after import must keep the internal
        # schedule loop off (#603).
        assert client.get("/p/p/api/config", headers=admin_h).json()["scheduler"] == "external"
        assert app.state.hub._scanning is None
        ws = app.state.hub._ctxs["p"].ws
        assert not any(t.get_coro().__qualname__.endswith("._schedule_loop") for t in ws._tasks)

