"""Declared project actions (`@exuvia.action` under `actions/<name>.py`):
static parsing, isolated execution, human_only enforcement, locked projects,
audit logging, and view manifest declarations."""

from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from exuvia.db import close_shared
from exuvia.project import Project
from exuvia.server import create_app, create_hub_app

ALICE = {"X-Forwarded-User": "alice", "X-Forwarded-Email": "alice@example.com"}
BOB = {"X-Forwarded-User": "bob", "X-Forwarded-Email": "bob@example.com"}


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in (
        "EXUVIA_API_TOKEN",
        "EXUVIA_AUTH",
        "EXUVIA_BROWSER_AUTH",
        "EXUVIA_LOCKED_PROJECTS",
        "EXUVIA_ADMINS",
        "EXUVIA_DB",
        "EXUVIA_DB_SCOPE",
    ):
        monkeypatch.delenv(name, raising=False)
    close_shared()
    yield
    close_shared()


def _write_action_project(root):
    (root / "nodes").mkdir(parents=True, exist_ok=True)
    (root / "actions").mkdir(parents=True, exist_ok=True)
    (root / "views" / "panel").mkdir(parents=True, exist_ok=True)
    (root / "nodes" / "status.py").write_text(
        'import exuvia\nfrom pathlib import Path\n\n'
        '@exuvia.node()\n'
        'def status():\n'
        '    p = Path("state.txt")\n'
        '    return {"state": p.read_text().strip() if p.exists() else "init"}\n',
        encoding="utf-8",
    )
    (root / "actions" / "set_mode.py").write_text(
        'import exuvia\nimport os\nfrom pathlib import Path\n\n'
        '@exuvia.action(\n'
        '    confirm="Switch mode to {mode} (limit={limit})?",\n'
        '    human_only=True,\n'
        '    refreshes=["status"],\n'
        '    timeout=15,\n'
        ')\n'
        'def set_mode(mode: str, limit: int = 10, dry: bool = False):\n'
        '    """Set operating mode."""\n'
        '    Path("state.txt").write_text(f"{mode}:{limit}:{dry}", encoding="utf-8")\n'
        '    return {"mode": mode, "limit": limit, "dry": dry, "has_secret": bool(os.environ.get("MY_SECRET"))}\n',
        encoding="utf-8",
    )
    (root / "actions" / "emergency_stop.py").write_text(
        'import exuvia\nfrom pathlib import Path\n\n'
        '@exuvia.action(confirm="Stop immediately?", human_only=False)\n'
        'def emergency_stop(reason: str = "manual"):\n'
        '    """Allowed for editors via token too."""\n'
        '    Path("state.txt").write_text(f"stopped:{reason}", encoding="utf-8")\n'
        '    return {"stopped": True, "reason": reason}\n',
        encoding="utf-8",
    )
    (root / "actions" / "slow_op.py").write_text(
        'import exuvia, time\n\n'
        '@exuvia.action(human_only=False, timeout=1)\n'
        'def slow_op():\n'
        '    time.sleep(5)\n'
        '    return {"ok": True}\n',
        encoding="utf-8",
    )
    (root / "actions" / "leak_error.py").write_text(
        'import exuvia, os\n\n'
        '@exuvia.action(human_only=False)\n'
        'def leak_error():\n'
        '    raise ValueError(f"boom {os.environ.get(\'MY_SECRET\', \'\')}")\n',
        encoding="utf-8",
    )
    (root / "views" / "panel" / "view.json").write_text(
        json.dumps(
            {
                "title": "Control Panel",
                "reads": ["status"],
                "actions": ["action:set_mode", "action:emergency_stop"],
            }
        ),
        encoding="utf-8",
    )
    (root / "views" / "panel" / "App.tsx").write_text(
        "export default function App() { return null; }\n",
        encoding="utf-8",
    )


def test_parse_actions_and_view_manifest_validation(tmp_path):
    _write_action_project(tmp_path)
    proj = Project(tmp_path)
    g = proj.load()
    assert "set_mode" in g.actions
    act = g.actions["set_mode"]
    assert act.parse_error is None
    assert act.description == "Set operating mode."
    assert act.confirm == "Switch mode to {mode} (limit={limit})?"
    assert act.human_only is True
    assert act.refreshes == ["status"]
    assert act.timeout == 15.0
    assert [(p.name, p.type, p.required, p.default) for p in act.params] == [
        ("mode", "string", True, None),
        ("limit", "integer", False, 10),
        ("dry", "boolean", False, False),
    ]
    assert g.views["panel"].parse_error is None

    # Unknown action in view.json is reported as a parse error on the view.
    (tmp_path / "views" / "panel" / "view.json").write_text(
        json.dumps({"title": "Control Panel", "reads": ["status"], "actions": ["action:does_not_exist"]}),
        encoding="utf-8",
    )
    g2 = Project(tmp_path).load()
    assert "Declares unknown action(s): does_not_exist" in (g2.views["panel"].parse_error or "")

    # Unknown node in refreshes is reported on the action.
    (tmp_path / "actions" / "bad_refresh.py").write_text(
        'import exuvia\n@exuvia.action(refreshes=["missing_node"])\ndef bad_refresh():\n    return {}\n',
        encoding="utf-8",
    )
    g3 = Project(tmp_path).load()
    assert "Refreshes unknown node(s): missing_node" in (g3.actions["bad_refresh"].parse_error or "")


def test_run_action_single_project_validation_secrets_timeout_and_refresh(tmp_path):
    _write_action_project(tmp_path)
    with TestClient(create_app(tmp_path)) as client:
        snap = client.get("/api/project").json()
        assert any(a["name"] == "set_mode" for a in snap["actions"])

        # Store a project secret to verify actions receive it and redact it on error.
        assert client.put("/api/env/MY_SECRET", json={"value": "super-secret-xyz", "secret": True}).status_code == 200

        # Invalid arguments rejected with 400.
        assert client.post("/api/actions/set_mode", json={"args": {}}).status_code == 400
        assert client.post("/api/actions/set_mode", json={"args": {"mode": "live", "limit": "ten"}}).status_code == 400
        assert client.post("/api/actions/set_mode", json={"args": {"mode": "live", "extra": 1}}).status_code == 400
        assert client.post("/api/actions/unknown_action", json={"args": {}}).status_code == 404

        # Valid call runs, gets secret, and refreshes `status`.
        res = client.post("/api/actions/set_mode", json={"args": {"mode": "live", "limit": 25}})
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["ok"] is True
        assert body["action"] == "set_mode"
        assert body["result"] == {"mode": "live", "limit": 25, "dry": False, "has_secret": True}
        assert body["refreshed"] == ["status"]

        # Wait briefly for refreshed node run to finish and check its output.
        for _ in range(40):
            out = client.get("/api/nodes/status/data")
            if out.status_code == 200 and out.json().get("value", {}).get("state") == "live:25:False":
                break
            time.sleep(0.1)
        assert client.get("/api/nodes/status/data").json()["value"] == {"state": "live:25:False"}

        # Secret redaction when an action raises an error.
        err = client.post("/api/actions/leak_error", json={"args": {}})
        assert err.status_code == 500
        assert "super-secret-xyz" not in err.text

        # Timeout enforcement returns 504.
        to = client.post("/api/actions/slow_op", json={"args": {}})
        assert to.status_code == 504


def test_human_only_locked_project_and_audit_on_hub(tmp_path, monkeypatch):
    hub_root = tmp_path / "hub"
    _write_action_project(hub_root / "ops")
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_ADMINS", "alice")
    monkeypatch.setenv("EXUVIA_LOCKED_PROJECTS", json.dumps({"ops": "git: acme/ops"}))

    with TestClient(create_hub_app(hub_root)) as hub:
        # Sign in Alice (admin) and Bob, then give Alice ownership and Bob viewer on `ops`.
        alice_me = hub.get("/api/me", headers=ALICE).json()
        assert hub.get("/api/me", headers=BOB).status_code == 200
        alice_admin = {**ALICE, "X-Exuvia-Admin": "ops"}
        assert hub.patch(
            "/api/projects/ops/sharing",
            json={"general": "private", "owner": alice_me["user"]["uid"]},
            headers=alice_admin,
        ).status_code == 200
        assert hub.put(
            "/api/projects/ops/sharing/people",
            json={"email": "bob@example.com", "role": "viewer"},
            headers=ALICE,
        ).status_code == 200

        # Code edits remain locked on ops.
        locked_edit = hub.put("/p/ops/api/nodes/status", json={"source": "# nope"}, headers=ALICE)
        assert locked_edit.status_code == 403

        # Interactive browser session (headers) CAN run human_only=True action on locked project.
        ok = hub.post("/p/ops/api/actions/set_mode", json={"args": {"mode": "live"}}, headers=ALICE)
        assert ok.status_code == 200, ok.text
        assert ok.json()["result"]["mode"] == "live"

        # Viewer (Bob) is refused both human_only and non-human_only actions.
        assert hub.post("/p/ops/api/actions/set_mode", json={"args": {"mode": "live"}}, headers=BOB).status_code == 403
        assert hub.post("/p/ops/api/actions/emergency_stop", json={"args": {}}, headers=BOB).status_code == 403

        # Mint an agent token for Alice: refused on human_only=True, allowed on human_only=False!
        tok = hub.post("/api/me/tokens", json={"name": "agent"}, headers=ALICE).json()["token"]
        tok_hdr = {"Authorization": f"Bearer {tok}"}
        refused = hub.post("/p/ops/api/actions/set_mode", json={"args": {"mode": "live"}}, headers=tok_hdr)
        assert refused.status_code == 403
        assert "human_only=True" in refused.json()["detail"]

        allowed = hub.post("/p/ops/api/actions/emergency_stop", json={"args": {"reason": "agent"}}, headers=tok_hdr)
        assert allowed.status_code == 200, allowed.text
        assert allowed.json()["result"] == {"stopped": True, "reason": "agent"}

        # Audit log recorded the action invocations (without leaking arg values).
        audit_rows = hub.get("/api/admin/audit?limit=50", headers=ALICE).json()["entries"]
        action_rows = [e for e in audit_rows if e["action"] == "project.action"]
        assert any(e["target"] == "set_mode" and e["outcome"] == "ok" for e in action_rows)
        assert any(e["target"] == "set_mode" and e["outcome"] == "denied" and e["via"] == "token" for e in action_rows)
        assert any(e["target"] == "emergency_stop" and e["outcome"] == "ok" and e["via"] == "token" for e in action_rows)
        for row in action_rows:
            assert "live" not in json.dumps(row["detail"])
