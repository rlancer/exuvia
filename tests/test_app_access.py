"""Tests for app-scoped reader access to published apps (#739)."""

from __future__ import annotations

import json
import textwrap
from pathlib import Path

from fastapi.testclient import TestClient

from exuvia.server import create_hub_app


def _make_hub(tmp_path: Path, monkeypatch) -> TestClient:
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.delenv("EXUVIA_API_TOKEN", raising=False)
    monkeypatch.setenv("EXUVIA_ADMINS", "alice")
    app = create_hub_app(tmp_path)
    return TestClient(app)


def _h(user: str) -> dict[str, str]:
    return {"X-Forwarded-User": user, "X-Forwarded-Email": f"{user}@example.com"}


def _setup_project(client: TestClient) -> str:
    # Seed users: alice (owner), bob (app reader), carol (group member), dave (project viewer), eve (editor)
    for u in ("alice", "bob", "carol", "dave", "eve"):
        r = client.get("/api/me", headers=_h(u))
        assert r.status_code == 200

    p = client.post("/api/projects", json={"name": "appproj"}, headers=_h("alice"))
    assert p.status_code == 200, p.text
    pid = p.json()["id"]
    # Make project private so only explicitly granted users can access it.
    assert client.patch(f"/api/projects/{pid}/sharing", json={"general": "private"}, headers=_h("alice")).status_code == 200

    # Declare a project parameter so public_metrics has a __runs history view across param sets.
    assert client.put(
        f"/p/{pid}/api/params/quarter",
        json={"type": "string", "default": "Q2"},
        headers=_h("alice"),
    ).status_code == 200

    # Add two nodes: public_metrics (for app) and secret_raw (internal).
    for name, src in [
        (
            "public_metrics",
            textwrap.dedent("""
            import pandas as pd
            import exuvia

            @exuvia.node(params=["quarter"])
            def public_metrics():
                quarter = exuvia.param("quarter")
                return pd.DataFrame([
                    {"region": "north", "total": 100 if quarter == "Q2" else 80},
                    {"region": "south", "total": 250 if quarter == "Q2" else 200},
                ])
            """),
        ),
        (
            "secret_raw",
            textwrap.dedent("""
            import pandas as pd
            import exuvia

            @exuvia.node
            def secret_raw():
                return pd.DataFrame([{"ssn": "999-00-1234", "salary": 500000}])
            """),
        ),
    ]:
        r = client.put(f"/p/{pid}/api/nodes/{name}", json={"source": src}, headers=_h("alice"))
        assert r.status_code == 200, r.text
        r = client.post(f"/p/{pid}/api/nodes/{name}/run", json={}, headers=_h("alice"))
        assert r.status_code == 200, r.text

    # Also run public_metrics for Q1 so public_metrics__runs has 4 rows across Q1 and Q2.
    r = client.post(
        f"/p/{pid}/api/nodes/public_metrics/run",
        json={"params": {"quarter": "Q1"}},
        headers=_h("alice"),
    )
    assert r.status_code == 200

    # Wait for runs to finish.
    import time
    deadline = time.time() + 10.0
    while time.time() < deadline:
        nodes = client.get(f"/p/{pid}/api/project", headers=_h("alice")).json().get("nodes", [])
        runs = client.get(f"/p/{pid}/api/runs", headers=_h("alice")).json()
        if all(n.get("state") == "fresh" for n in nodes) and all(r.get("status") not in ("queued", "running") for r in runs):
            break
        time.sleep(0.05)

    # Add a project doc.
    r = client.put(f"/p/{pid}/api/docs/notes.md", json={"source": "# Public Notes\nHello readers."}, headers=_h("alice"))
    assert r.status_code == 200, r.text
    r = client.put(f"/p/{pid}/api/docs/internal.md", json={"source": "# Internal\nDo not share."}, headers=_h("alice"))
    assert r.status_code == 200, r.text

    # Create view 'dashboard' reading only public_metrics and docs/notes.md.
    r = client.put(
        f"/p/{pid}/api/views/dashboard",
        json={"title": "Dashboard", "reads": ["public_metrics"], "docs": ["docs/notes.md"]},
        headers=_h("alice"),
    )
    assert r.status_code == 200, r.text
    r = client.put(
        f"/p/{pid}/api/views/dashboard/files/App.tsx",
        json={"source": "export default function App() { return <div>Dashboard</div>; }\n"},
        headers=_h("alice"),
    )
    assert r.status_code == 200, r.text

    # Also create a second view 'admin_view' that bob must NOT access.
    r = client.put(
        f"/p/{pid}/api/views/admin_view",
        json={"title": "Admin View", "reads": ["secret_raw"]},
        headers=_h("alice"),
    )
    assert r.status_code == 200, r.text
    r = client.put(
        f"/p/{pid}/api/views/admin_view/files/App.tsx",
        json={"source": "export default function App() { return <div>Admin</div>; }\n"},
        headers=_h("alice"),
    )
    assert r.status_code == 200, r.text

    # Share project with dave (viewer) and eve (editor).
    dave_uid = client.get("/api/me", headers=_h("dave")).json()["user"]["uid"]
    eve_uid = client.get("/api/me", headers=_h("eve")).json()["user"]["uid"]
    assert client.put(
        f"/api/projects/{pid}/sharing/people",
        json={"user": dave_uid, "role": "viewer"},
        headers=_h("alice"),
    ).status_code == 200
    assert client.put(
        f"/api/projects/{pid}/sharing/people",
        json={"user": eve_uid, "role": "editor"},
        headers=_h("alice"),
    ).status_code == 200
    return pid


def test_app_scoped_reader_access_isolation_approval_and_revocation(tmp_path: Path, monkeypatch):
    with _make_hub(tmp_path, monkeypatch) as client:
        pid = _setup_project(client)
        bob_uid = client.get("/api/me", headers=_h("bob")).json()["user"]["uid"]

        # Before any grant, bob has no access at all.
        assert client.get(f"/p/{pid}/api/access", headers=_h("bob")).json()["role"] is None
        assert client.get(f"/p/{pid}/api/views/dashboard/data/public_metrics", headers=_h("bob")).status_code == 403

        # Granting without approving outputs fails closed.
        r = client.post(
            f"/api/projects/{pid}/apps/dashboard/access/grants",
            json={"kind": "user", "user": bob_uid},
            headers=_h("alice"),
        )
        assert r.status_code == 400

        # Non-owner (editor eve) cannot approve outputs or grant app-scoped access.
        r = client.put(
            f"/api/projects/{pid}/apps/dashboard/access/outputs",
            json={"reads": ["public_metrics"]},
            headers=_h("eve"),
        )
        assert r.status_code == 403

        # Owner inspects browser payload summary and approves public_metrics + docs/notes.md.
        r = client.get(f"/api/projects/{pid}/apps/dashboard/access", headers=_h("alice"))
        assert r.status_code == 200
        info = r.json()
        assert info["unapproved_reads"] == ["public_metrics"]
        assert info["browser_payload"][0]["node"] == "public_metrics"
        assert info["browser_payload"][0]["rows"] == 2
        assert set(info["browser_payload"][0]["columns"]) == {"region", "total"}

        r = client.put(
            f"/api/projects/{pid}/apps/dashboard/access/outputs",
            json={"reads": ["public_metrics"], "docs": ["docs/notes.md"]},
            headers=_h("alice"),
        )
        assert r.status_code == 200
        assert r.json()["approved_reads"] == ["public_metrics"]
        assert r.json()["approved_docs"] == ["notes"]
        assert r.json()["unapproved_reads"] == []

        # Grant bob app-scoped access to dashboard.
        r = client.post(
            f"/api/projects/{pid}/apps/dashboard/access/grants",
            json={"kind": "user", "user": bob_uid},
            headers=_h("alice"),
        )
        assert r.status_code == 201
        grant_id = r.json()["grant"]["id"]

        # Bob's /api/access reports role="app_reader" and hides project metadata.
        acc = client.get(f"/p/{pid}/api/access", headers=_h("bob")).json()
        assert acc["role"] == "app_reader"
        assert acc["app_access"]["views"] == ["dashboard"]
        assert acc["app_access"]["approved_outputs"] == {"dashboard": ["public_metrics"]}
        assert "owner" not in acc
        assert "project_instance" not in acc

        # Bob does NOT see the project in the workbench project listing.
        projs = [p["id"] for p in client.get("/api/projects", headers=_h("bob")).json()["projects"]]
        assert pid not in projs

        # Bob CAN open /project?app=dashboard and gets ONLY the narrowed dashboard view (no nodes, no other views).
        r = client.get(f"/p/{pid}/api/project?app=dashboard", headers=_h("bob"))
        assert r.status_code == 200, r.text
        snap = r.json()
        assert snap["app_scoped"] is True
        assert snap["nodes"] == []
        assert [v["name"] for v in snap["views"]] == ["dashboard"]
        assert snap["views"][0]["reads"] == ["public_metrics"]

        # Bob CANNOT open /project without ?app=dashboard or for another view.
        assert client.get(f"/p/{pid}/api/project", headers=_h("bob")).status_code == 403
        assert client.get(f"/p/{pid}/api/project?app=admin_view", headers=_h("bob")).status_code == 403

        # Bob CAN load dashboard bundle, read approved output, query it, export it, and read approved doc.
        assert client.get(f"/p/{pid}/api/views/dashboard/bundle", headers=_h("bob")).status_code == 200
        r = client.get(f"/p/{pid}/api/views/dashboard/data/public_metrics", headers=_h("bob"))
        assert r.status_code == 200, r.text
        assert r.json()["rows"] == [["north", 100], ["south", 250]]

        r = client.post(
            f"/p/{pid}/api/views/dashboard/query",
            json={"sql": "select sum(total) as s from public_metrics"},
            headers=_h("bob"),
        )
        assert r.status_code == 200, r.text
        assert r.json()["rows"] == [[350]]

        r = client.get(f"/p/{pid}/api/views/dashboard/data/public_metrics/export?format=csv", headers=_h("bob"))
        assert r.status_code == 200
        assert '"north",100' in r.text

        r = client.get(f"/p/{pid}/api/views/dashboard/docs/docs/notes.md", headers=_h("bob"))
        assert r.status_code == 200
        assert "Public Notes" in r.json()["source"]

        # Bob CANNOT read historical <node>__runs via view SQL!
        r = client.post(
            f"/p/{pid}/api/views/dashboard/query",
            json={"sql": "select count(*) from public_metrics__runs"},
            headers=_h("bob"),
        )
        assert r.status_code == 400
        assert "public_metrics__runs" in r.text

        # Whereas normal project viewer dave CAN still read public_metrics__runs via view SQL.
        r = client.post(
            f"/p/{pid}/api/views/dashboard/query",
            json={"sql": "select count(*) from public_metrics__runs"},
            headers=_h("dave"),
        )
        assert r.status_code == 200, r.text
        assert r.json()["rows"][0][0] >= 4

        # Bob is BLOCKED (403) from every workbench, node, run, history, code, doc, SQL, tool, agent, and other-view route.
        blocked_gets = [
            f"/p/{pid}/api/nodes/public_metrics/data",
            f"/p/{pid}/api/nodes/secret_raw/data",
            f"/p/{pid}/api/nodes/public_metrics",
            f"/p/{pid}/api/nodes/public_metrics/history",
            f"/p/{pid}/api/runs",
            f"/p/{pid}/api/views",
            f"/p/{pid}/api/views/dashboard",
            f"/p/{pid}/api/views/dashboard/files/App.tsx",
            f"/p/{pid}/api/views/admin_view/bundle",
            f"/p/{pid}/api/views/admin_view/data/secret_raw",
            f"/p/{pid}/api/docs",
            f"/p/{pid}/api/docs/notes.md",
            f"/p/{pid}/api/views/dashboard/docs/docs/internal.md",
            f"/p/{pid}/api/events",
            f"/p/{pid}/api/storage",
            f"/p/{pid}/api/timeline",
            f"/p/{pid}/api/agent",
            f"/api/projects/{pid}/sharing",
        ]
        for url in blocked_gets:
            resp = client.get(url, headers=_h("bob"))
            assert resp.status_code == 403, f"expected 403 for GET {url}, got {resp.status_code}: {resp.text}"

        blocked_posts = [
            (f"/p/{pid}/api/query", {"sql": "select * from public_metrics"}),
            (f"/p/{pid}/api/nodes/public_metrics/run", {}),
            (f"/p/{pid}/api/tools/list_nodes", {}),
            (f"/p/{pid}/api/agent", {"message": "hi"}),
            (f"/p/{pid}/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}),
        ]
        for url, payload in blocked_posts:
            resp = client.post(url, json=payload, headers=_h("bob"))
            assert resp.status_code == 403, f"expected 403 for POST {url}, got {resp.status_code}: {resp.text}"

        # Now editor eve adds secret_raw to dashboard's view.json reads!
        # Without owner approval, bob MUST NOT be able to read or query secret_raw!
        r = client.put(
            f"/p/{pid}/api/views/dashboard",
            json={"title": "Dashboard", "reads": ["public_metrics", "secret_raw"], "docs": ["docs/notes.md", "docs/internal.md"]},
            headers=_h("eve"),
        )
        assert r.status_code == 200

        # Bob is STILL blocked from secret_raw (data, export, SQL) and internal.md!
        assert client.get(f"/p/{pid}/api/views/dashboard/data/secret_raw", headers=_h("bob")).status_code == 403
        assert client.get(f"/p/{pid}/api/views/dashboard/data/secret_raw/export", headers=_h("bob")).status_code == 403
        assert client.get(f"/p/{pid}/api/views/dashboard/docs/docs/internal.md", headers=_h("bob")).status_code == 403
        r = client.post(
            f"/p/{pid}/api/views/dashboard/query",
            json={"sql": "select * from secret_raw"},
            headers=_h("bob"),
        )
        assert r.status_code == 400  # table does not exist in bob's DuckDB view

        # Owner sees unapproved_reads=['secret_raw'] clearly flagged.
        acc_info = client.get(f"/api/projects/{pid}/apps/dashboard/access", headers=_h("alice")).json()
        assert acc_info["unapproved_reads"] == ["secret_raw"]
        assert acc_info["unapproved_docs"] == ["internal"]

        # Normal project viewer dave CAN read secret_raw because dave has full project viewer access.
        assert client.get(f"/p/{pid}/api/views/dashboard/data/secret_raw", headers=_h("dave")).status_code == 200

        # Revoke bob's grant: takes effect immediately!
        r = client.delete(
            f"/api/projects/{pid}/apps/dashboard/access/grants/{grant_id}",
            headers=_h("alice"),
        )
        assert r.status_code == 200
        assert client.get(f"/p/{pid}/api/access", headers=_h("bob")).json()["role"] is None
        assert client.get(f"/p/{pid}/api/views/dashboard/data/public_metrics", headers=_h("bob")).status_code == 403
        assert client.get(f"/p/{pid}/api/project?app=dashboard", headers=_h("bob")).status_code == 403


def test_app_scoped_reader_group_grant_and_group_removal(tmp_path: Path, monkeypatch):
    with _make_hub(tmp_path, monkeypatch) as client:
        pid = _setup_project(client)
        carol_uid = client.get("/api/me", headers=_h("carol")).json()["user"]["uid"]

        # Create a group 'execs' with carol as viewer (the project itself is NOT in the group!).
        g = client.post("/api/groups", json={"name": "Execs"}, headers=_h("alice")).json()
        gid = g["id"]
        assert client.put(
            f"/api/groups/{gid}/people",
            json={"user": carol_uid, "role": "viewer"},
            headers=_h("alice"),
        ).status_code == 200

        # Grant the group app-scoped access to dashboard with inline output approval.
        r = client.post(
            f"/api/projects/{pid}/apps/dashboard/access/grants",
            json={"kind": "group", "group": gid, "reads": ["public_metrics"]},
            headers=_h("alice"),
        )
        assert r.status_code == 201, r.text

        # Carol can open dashboard as app_reader, cannot open workbench.
        assert client.get(f"/p/{pid}/api/access", headers=_h("carol")).json()["role"] == "app_reader"
        assert client.get(f"/p/{pid}/api/views/dashboard/data/public_metrics", headers=_h("carol")).status_code == 200
        assert client.get(f"/p/{pid}/api/nodes/public_metrics/data", headers=_h("carol")).status_code == 403

        # Removing carol from the group immediately revokes her app access.
        assert client.delete(f"/api/groups/{gid}/people/user:{carol_uid}", headers=_h("alice")).status_code == 200
        assert client.get(f"/p/{pid}/api/access", headers=_h("carol")).json()["role"] is None
        assert client.get(f"/p/{pid}/api/views/dashboard/data/public_metrics", headers=_h("carol")).status_code == 403
