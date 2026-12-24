"""End-to-end tests for screenshot_view and hub render passes on policy-protected apps (#785)."""

from __future__ import annotations

import asyncio
import base64
import socket
import struct
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

from exuvia import auth, mail, render
from exuvia.server import create_hub_app
from tests.test_app_policy import _h, _make_hub, _seed_spending_project
from tests.test_node_email import _png
from tests.test_render import UI, browser, chrome  # noqa: F401 - browser/chrome fixtures


def _png_size(png: bytes) -> tuple[int, int]:
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", png[16:24])


def _add_plain_view(client: TestClient, pid: str) -> None:
    r = client.put(
        f"/p/{pid}/api/views/plain",
        json={"title": "Plain", "reads": ["employee_spend"]},
        headers=_h("owner"),
    )
    assert r.status_code == 200, r.text
    r = client.put(
        f"/p/{pid}/api/views/plain/files/App.tsx",
        json={
            "source": (
                'import { useQuery, rows } from "exuvia";\n'
                "export default function App() {\n"
                '  const q = useQuery("select count(*) as n from employee_spend");\n'
                "  if (q.error) return <p>{String(q.error)}</p>;\n"
                "  if (!q.data) return null;\n"
                "  const n = Number(rows(q.data)[0].n);\n"
                "  return <div style={{ height: n * 40, background: '#222' }} />;\n"
                "}\n"
            )
        },
        headers=_h("owner"),
    )
    assert r.status_code == 200, r.text


def _identity_for(hub: Any, username: str, *, method: str = "headers", acting: tuple[str, ...] = ()) -> auth.Identity:
    user = hub.users.by_email(f"{username}@example.com")
    assert user is not None, f"user {username} not seeded"
    return auth.Identity(
        user=user.name,
        email=user.email,
        method=method,
        uid=user.id,
        role=user.role,
        link=None,
        acting=acting,
    )


def test_render_pass_scoping_and_owner_viewer_admin_screenshots(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("EXUVIA_RENDER_URL", "ws://browser.internal:3000")
    monkeypatch.setenv("EXUVIA_RENDER_SOURCE_URL", "http://hub.internal:7420")

    with _make_hub(tmp_path, monkeypatch) as client:
        pid, uids = _seed_spending_project(client)
        _add_plain_view(client, pid)
        other_pid = client.post("/api/projects", json={"name": "other-proj"}, headers=_h("owner")).json()["id"]
        assert client.patch(f"/api/projects/{other_pid}/sharing", json={"general": "private"}, headers=_h("owner")).status_code == 200

        # Also create an extra admin who is NOT a member of pid or other_pid.
        monkeypatch.setenv("EXUVIA_ADMINS", "owner,hub_admin")
        assert client.get("/api/me", headers=_h("hub_admin")).status_code == 200
        # Give proj_viewer normal project viewer access on pid.
        assert client.put(
            f"/api/projects/{pid}/sharing/people",
            json={"user": uids["proj_viewer"], "role": "viewer"},
            headers=_h("owner"),
        ).status_code == 200

        captured: list[dict[str, Any]] = []
        in_flight_checks: list[dict[str, Any]] = []

        def fake_render_view(url, headers, width, max_height=render.MAX_HEIGHT, *, height=None, dark=False, scale=2):
            captured.append({"url": url, "headers": dict(headers), "width": width})
            # Exercise the live render pass against the real hub HTTP routes!
            if "X-Exuvia-Render" in headers:
                h = dict(headers)
                acc = client.get(f"/p/{pid}/api/access", headers=h)
                proj = client.get(f"/p/{pid}/api/project", headers=h)
                q = client.post(
                    f"/p/{pid}/api/views/spending/query",
                    json={"sql": "select employee_id, salary_band from employee_spend order by employee_id"},
                    headers=h,
                )
                doc = client.get(f"/p/{pid}/api/views/spending/docs/docs/spend_guide.md", headers=h)
                blocked = {
                    "other_project": client.get(f"/p/{other_pid}/api/project", headers=h).status_code,
                    "other_project_admin_hdr": client.get(
                        f"/p/{other_pid}/api/project", headers={**h, "X-Exuvia-Admin": "*"}
                    ).status_code,
                    "other_view_bundle": client.get(f"/p/{pid}/api/views/plain/bundle", headers=h).status_code,
                    "other_view_query": client.post(
                        f"/p/{pid}/api/views/plain/query", json={"sql": "select 1"}, headers=h
                    ).status_code,
                    "other_app_param": client.get(f"/p/{pid}/api/project?app=plain", headers=h).status_code,
                    "raw_node_data": client.get(f"/p/{pid}/api/nodes/employee_spend/data", headers=h).status_code,
                    "private_entitlement": client.get(f"/p/{pid}/api/nodes/employee_entitlements/data", headers=h).status_code,
                    "project_sql": client.post(f"/p/{pid}/api/query", json={"sql": "select 1"}, headers=h).status_code,
                    "raw_doc": client.get(f"/p/{pid}/api/docs/docs/spend_guide.md", headers=h).status_code,
                    "view_data_export": client.get(
                        f"/p/{pid}/api/views/spending/data/employee_spend/export?format=csv", headers=h
                    ).status_code,
                    "view_query_export": client.post(
                        f"/p/{pid}/api/views/spending/query/export",
                        json={"sql": "select 1", "format": "csv"},
                        headers=h,
                    ).status_code,
                    "view_source": client.get(f"/p/{pid}/api/views/spending", headers=h).status_code,
                    "view_file": client.get(f"/p/{pid}/api/views/spending/files/App.tsx", headers=h).status_code,
                    "tools": client.post(f"/p/{pid}/api/tools/list_nodes", json={}, headers=h).status_code,
                    "project_mcp": client.post(
                        f"/p/{pid}/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=h
                    ).status_code,
                    "hub_mcp": client.post(
                        "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=h
                    ).status_code,
                    "hub_projects": client.get("/api/projects", headers=h).status_code,
                    "me": client.get("/api/me", headers=h).status_code,
                    "tokens": client.get("/api/me/tokens", headers=h).status_code,
                    "run_node": client.post(f"/p/{pid}/api/nodes/employee_spend/run", json={}, headers=h).status_code,
                }
                in_flight_checks.append({
                    "access": (acc.status_code, acc.json() if acc.status_code == 200 else acc.text),
                    "project_status": proj.status_code,
                    "query": (q.status_code, q.json() if q.status_code == 200 else q.text),
                    "doc_status": doc.status_code,
                    "blocked": blocked,
                })
            return _png(width, height or 400)

        monkeypatch.setattr(render, "render_view", fake_render_view)

        # 1. Project owner via HTTP /api/tools/screenshot_view
        r = client.post(
            f"/p/{pid}/api/tools/screenshot_view",
            json={"name": "spending", "width": 1280},
            headers=_h("owner"),
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"], body
        assert base64.b64decode(body["images"][0]["data"])[:4] == b"\x89PNG"
        assert "X-Exuvia-Render" in captured[-1]["headers"]
        assert "X-Exuvia-Link" not in captured[-1]["headers"]

        chk = in_flight_checks[-1]
        assert chk["access"][0] == 200 and chk["access"][1]["role"] == "owner"
        assert chk["project_status"] == 200
        assert chk["query"][0] == 200 and len(chk["query"][1]["rows"]) == 7
        assert chk["doc_status"] == 200
        assert all(code == 403 for code in chk["blocked"].values()), chk["blocked"]

        # Pass is revoked immediately after screenshot_view returns.
        revoked_headers = captured[-1]["headers"]
        assert client.get(f"/p/{pid}/api/project", headers=revoked_headers).status_code == 401

        # 2. Project owner via MCP (/p/{pid}/mcp) using an agent token (exv_...).
        tok_resp = client.post("/api/me/tokens", json={"name": "mcp-shot"}, headers=_h("owner"))
        assert tok_resp.status_code in (200, 201), tok_resp.text
        agent_tok = tok_resp.json()["token"]
        mcp_headers = {
            "Authorization": f"Bearer {agent_tok}",
            "Accept": "application/json, text/event-stream",
        }
        mcp_resp = client.post(
            f"/p/{pid}/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "screenshot_view", "arguments": {"name": "spending", "width": 1280}},
            },
            headers=mcp_headers,
        )
        assert mcp_resp.status_code == 200, mcp_resp.text
        assert "image/png" in mcp_resp.text
        assert '"isError":true' not in mcp_resp.text.replace(" ", "")
        assert "X-Exuvia-Render" in captured[-1]["headers"]
        assert client.get(f"/p/{pid}/api/project", headers=captured[-1]["headers"]).status_code == 401

        # 3. Normal project viewer succeeds with their viewer role.
        r_viewer = client.post(
            f"/p/{pid}/api/tools/screenshot_view",
            json={"name": "spending", "width": 1024},
            headers=_h("proj_viewer"),
        )
        assert r_viewer.status_code == 200 and r_viewer.json()["ok"], r_viewer.text
        assert in_flight_checks[-1]["access"][1]["role"] == "viewer"
        assert in_flight_checks[-1]["query"][0] == 200 and len(in_flight_checks[-1]["query"][1]["rows"]) == 7

        # 4. Hub admin not on project: refused without X-Exuvia-Admin, allowed with X-Exuvia-Admin
        #    and scoped strictly to pid (never other_pid even if X-Exuvia-Admin: * is sent).
        assert client.post(
            f"/p/{pid}/api/tools/screenshot_view",
            json={"name": "spending"},
            headers=_h("hub_admin"),
        ).status_code == 403
        r_adm = client.post(
            f"/p/{pid}/api/tools/screenshot_view",
            json={"name": "spending"},
            headers={**_h("hub_admin"), "X-Exuvia-Admin": "*"},
        )
        assert r_adm.status_code == 200 and r_adm.json()["ok"], r_adm.text
        assert in_flight_checks[-1]["access"][1]["role"] == "owner"
        assert in_flight_checks[-1]["blocked"]["other_project"] == 403
        assert in_flight_checks[-1]["blocked"]["other_project_admin_hdr"] == 403


def test_app_readers_enforce_row_column_and_aggregate_policies_without_elevation(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("EXUVIA_RENDER_URL", "ws://browser.internal:3000")
    monkeypatch.setenv("EXUVIA_RENDER_SOURCE_URL", "http://hub.internal:7420")

    with _make_hub(tmp_path, monkeypatch) as client:
        pid, uids = _seed_spending_project(client)
        _add_plain_view(client, pid)
        hub = client.app.state.hub

        # App-scoped readers remain blocked from /api/tools/* and /mcp (never elevated to project viewer).
        for reader in ("emp_a1", "mgr_a", "analyst", "app_admin", "unmapped"):
            assert client.post(
                f"/p/{pid}/api/tools/screenshot_view",
                json={"name": "spending"},
                headers=_h(reader),
            ).status_code == 403
            assert client.post(
                f"/p/{pid}/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "screenshot_view", "arguments": {"name": "spending"}}},
                headers=_h(reader),
            ).status_code == 403

        # When authorized preview runs as each differently scoped app reader, the issued render
        # pass strictly enforces that reader's effective access (row, column, and aggregate rules).
        observed: dict[str, dict[str, Any]] = {}
        active_reader: list[str] = [""]

        def inspect_render_view(url, headers, width, max_height=render.MAX_HEIGHT, *, height=None, dark=False, scale=2):
            who = active_reader[0]
            h = dict(headers)
            assert "X-Exuvia-Render" in h and "X-Exuvia-Link" not in h
            acc = client.get(f"/p/{pid}/api/access", headers=h)
            proj_no_app = client.get(f"/p/{pid}/api/project", headers=h)
            proj_scoped = client.get(f"/p/{pid}/api/project?app=spending", headers=h)
            q_all = client.post(
                f"/p/{pid}/api/views/spending/query",
                json={"sql": "select * from employee_spend"},
                headers=h,
            )
            q_sal = client.post(
                f"/p/{pid}/api/views/spending/query",
                json={"sql": "select salary_band from employee_spend"},
                headers=h,
            )
            d_rest = client.get(f"/p/{pid}/api/views/spending/data/restricted_report", headers=h)
            events = client.get(f"/p/{pid}/api/events", headers=h)
            raw_node = client.get(f"/p/{pid}/api/nodes/employee_spend/data", headers=h)
            observed[who] = {
                "headers": h,
                "access": acc.json(),
                "proj_no_app": proj_no_app.status_code,
                "proj_scoped": proj_scoped.json(),
                "q_all": q_all.json(),
                "q_sal_status": q_sal.status_code,
                "restricted_status": d_rest.status_code,
                "events_status": events.status_code,
                "raw_node_status": raw_node.status_code,
            }
            return _png(width, height or 300)

        monkeypatch.setattr(render, "render_view", inspect_render_view)

        ctx = asyncio.run(hub.get(pid))
        for reader in ("emp_a1", "mgr_a", "analyst", "app_admin"):
            active_reader[0] = reader
            with auth.signed_in(_identity_for(hub, reader)):
                ok, text, extra = asyncio.run(ctx.agent.call_tool("screenshot_view", {"name": "spending", "width": 1024}))
            assert ok, f"{reader} failed: {text}"
            assert extra.get("images")
            # Pass is revoked immediately after screenshot_view returns.
            assert client.get(f"/p/{pid}/api/project?app=spending", headers=observed[reader]["headers"]).status_code == 401

        # 1. emp_a1: row-filtered to self (1 row), column-restricted (no salary_band), no restricted_report.
        emp = observed["emp_a1"]
        assert emp["access"]["role"] == "app_reader"
        assert emp["proj_no_app"] == 403
        assert emp["proj_scoped"]["app_scoped"] is True
        assert emp["events_status"] == 403 and emp["raw_node_status"] == 403
        emp_cols = [c["name"] for c in emp["q_all"]["columns"]]
        assert "salary_band" not in emp_cols
        assert len(emp["q_all"]["rows"]) == 1
        assert emp["q_all"]["rows"][0][emp_cols.index("employee_id")] == "E_A1"
        assert emp["q_sal_status"] == 400
        assert emp["restricted_status"] == 403

        # 2. mgr_a: self + nested reports (4 rows), no salary_band, no restricted_report.
        mgr = observed["mgr_a"]
        assert mgr["access"]["role"] == "app_reader"
        mgr_cols = [c["name"] for c in mgr["q_all"]["columns"]]
        assert "salary_band" not in mgr_cols
        mgr_ids = {r[mgr_cols.index("employee_id")] for r in mgr["q_all"]["rows"]}
        assert mgr_ids == {"E_MGR_A", "E_LEAD_A", "E_A1", "E_A2"}
        assert mgr["q_sal_status"] == 400
        assert mgr["restricted_status"] == 403

        # 3. analyst: aggregate-only by (month, department) with min_group_size=2 (Ops suppressed: 2 rows),
        #    no employee_id, no salary_band, no restricted_report.
        ana = observed["analyst"]
        assert ana["access"]["role"] == "app_reader"
        ana_cols = [c["name"] for c in ana["q_all"]["columns"]]
        assert "employee_id" not in ana_cols and "salary_band" not in ana_cols
        assert set(ana_cols) == {"month", "department", "headcount", "total_spend_usd"}
        dept_totals = {r[ana_cols.index("department")]: r[ana_cols.index("total_spend_usd")] for r in ana["q_all"]["rows"]}
        assert dept_totals == {"Eng": 1000, "Sales": 1100}
        assert ana["q_sal_status"] == 400
        assert ana["restricted_status"] == 403

        # 4. app_admin: all 7 rows + salary_band + restricted_report, STILL app_reader (never project viewer!).
        adm = observed["app_admin"]
        assert adm["access"]["role"] == "app_reader"
        adm_cols = [c["name"] for c in adm["q_all"]["columns"]]
        assert "salary_band" in adm_cols and len(adm["q_all"]["rows"]) == 7
        assert adm["restricted_status"] == 200
        assert adm["events_status"] == 403 and adm["raw_node_status"] == 403

        # 5. unmapped reader: pre-flight policy check fails closed; render_view is NEVER called.
        called_unmapped: list[bool] = []
        monkeypatch.setattr(render, "render_view", lambda *a, **kw: called_unmapped.append(True) or _png(100, 100))
        with auth.signed_in(_identity_for(hub, "unmapped")):
            ok, text, extra = asyncio.run(ctx.agent.call_tool("screenshot_view", {"name": "spending"}))
        assert not ok and "images" not in extra
        assert not called_unmapped

        # 6. Revoking an app grant or disabling a user takes effect immediately even on a live render pass.
        with auth.signed_in(_identity_for(hub, "emp_a2")):
            pass_headers, revoke_pass = hub.render_access(pid, view="spending", ws=ctx.ws)
        try:
            assert client.get(f"/p/{pid}/api/views/spending/data/employee_spend", headers=pass_headers).status_code == 200
            grants = hub.app_access.grants_for(pid, "spending")
            g_a2 = next(g for g in grants if g["principal_id"] == uids["emp_a2"])
            assert hub.app_access.revoke(pid, "spending", g_a2["id"])
            assert client.get(f"/p/{pid}/api/views/spending/data/employee_spend", headers=pass_headers).status_code == 403
        finally:
            revoke_pass()

        with auth.signed_in(_identity_for(hub, "emp_b1")):
            pass_headers2, revoke_pass2 = hub.render_access(pid, view="spending", ws=ctx.ws)
        try:
            assert client.get(f"/p/{pid}/api/views/spending/data/employee_spend", headers=pass_headers2).status_code == 200
            hub.users.update(uids["emp_b1"], disabled=True)
            assert client.get(f"/p/{pid}/api/views/spending/data/employee_spend", headers=pass_headers2).status_code == 403
        finally:
            revoke_pass2()


def test_anonymous_links_api_token_and_unauthorized_callers_refused_while_plain_views_work(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("EXUVIA_RENDER_URL", "ws://browser.internal:3000")
    monkeypatch.setenv("EXUVIA_RENDER_SOURCE_URL", "http://hub.internal:7420")
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_API_TOKEN", "op-secret-token")
    monkeypatch.setenv("EXUVIA_ADMINS", "owner")

    with TestClient(create_hub_app(tmp_path)) as client:
        pid, _uids = _seed_spending_project(client)
        _add_plain_view(client, pid)
        assert client.get("/api/me", headers=_h("outsider")).status_code == 200
        hub = client.app.state.hub

        shots: list[dict[str, Any]] = []
        monkeypatch.setattr(
            render,
            "render_view",
            lambda url, headers, width, max_height=render.MAX_HEIGHT, *, height=None, dark=False, scale=2: (
                shots.append({"url": url, "headers": dict(headers)}) or _png(width, height or 300)
            ),
        )

        # 1. Anonymous share link: refused cleanly on policy-protected view (never returns an error PNG!).
        link = client.post(f"/api/projects/{pid}/sharing/links", json={"name": "ext"}, headers=_h("owner")).json()
        link_headers = {"X-Exuvia-Link": link["token"]}

        r_pol = client.post(
            f"/p/{pid}/api/tools/screenshot_view",
            json={"name": "spending"},
            headers=link_headers,
        )
        assert r_pol.status_code == 200, r_pol.text
        body = r_pol.json()
        assert not body["ok"]
        assert "images" not in body
        assert "data policy" in body["text"].lower() and "signed-in" in body["text"].lower()
        assert shots == []

        # Anonymous-link denial on policy-protected data routes stays intact.
        assert client.get(f"/p/{pid}/api/project?app=spending", headers=link_headers).status_code == 403
        assert client.post(
            f"/p/{pid}/api/views/spending/query",
            json={"sql": "select * from employee_spend"},
            headers=link_headers,
        ).status_code == 403

        # Ordinary view WITHOUT a data policy still works for anonymous links.
        r_plain = client.post(
            f"/p/{pid}/api/tools/screenshot_view",
            json={"name": "plain"},
            headers=link_headers,
        )
        assert r_plain.status_code == 200 and r_plain.json()["ok"], r_plain.text
        assert "X-Exuvia-Link" in shots[-1]["headers"]

        # 2. API-token-only operator (no signed-in user uid): refused on policy-protected view,
        #    works on ordinary non-policy view.
        op_headers = {"Authorization": "Bearer op-secret-token"}
        before = len(shots)
        r_op_pol = client.post(
            f"/p/{pid}/api/tools/screenshot_view",
            json={"name": "spending"},
            headers=op_headers,
        )
        assert r_op_pol.status_code == 200
        assert not r_op_pol.json()["ok"] and "images" not in r_op_pol.json()
        assert "signed-in" in r_op_pol.json()["text"].lower()
        assert len(shots) == before

        r_op_plain = client.post(
            f"/p/{pid}/api/tools/screenshot_view",
            json={"name": "plain"},
            headers=op_headers,
        )
        assert r_op_plain.status_code == 200 and r_op_plain.json()["ok"], r_op_plain.text
        assert len(shots) == before + 1

        # 3. Unauthorized caller (no project role, no app grant): refused at HTTP, MCP, and tool layers.
        assert client.post(
            f"/p/{pid}/api/tools/screenshot_view",
            json={"name": "spending"},
            headers=_h("outsider"),
        ).status_code == 403
        assert client.post(
            f"/p/{pid}/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "screenshot_view", "arguments": {"name": "spending"}}},
            headers=_h("outsider"),
        ).status_code == 403
        ctx = asyncio.run(hub.get(pid))
        with auth.signed_in(_identity_for(hub, "outsider")):
            ok, text, extra = asyncio.run(ctx.agent.call_tool("screenshot_view", {"name": "spending"}))
        assert not ok and "images" not in extra and "do not have access" in text.lower()

        # 4. Background email picture (no signed-in user) on a policy-protected view fails closed cleanly.
        with pytest.raises(PermissionError, match="signed-in"):
            mail.render_access(ctx.ws, view="spending")


@pytest.mark.skipif(not UI.exists(), reason="the UI is not built (python scripts/dev.py ui-build)")
def test_real_browser_screenshot_enforces_owner_and_per_reader_policies(browser, tmp_path: Path, monkeypatch):  # noqa: F811
    """Real headless Chrome over CDP rendering a policy-protected React view:
    - Project owner via MCP screenshot_view renders all 7 rows (height ~ 7 * 80 px).
    - Differently scoped app readers render only their policy-filtered rows/aggregates:
      emp_a1 (1 row ~ 80px), mgr_a (4 rows ~ 320px), analyst (3 aggregate rows ~ 240px),
      app_admin (7 rows ~ 560px).
    - Direct render_view with an anonymous share link fails fast on the 403 instead of
      returning a screenshot of an access-denied message.
    - Ordinary views without policies continue rendering normally."""
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.delenv("EXUVIA_API_TOKEN", raising=False)
    monkeypatch.setenv("EXUVIA_ADMINS", "owner")

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    monkeypatch.setenv("EXUVIA_RENDER_SOURCE_URL", base)

    app = create_hub_app(tmp_path)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 30
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)

        # Seed the spending project through the live HTTP server.
        with httpx.Client(base_url=base, timeout=30.0) as http:
            # Reuse _seed_spending_project via TestClient-compatible httpx calls on the live server.
            pid, _uids = _seed_spending_project(http)  # type: ignore[arg-type]
            _add_plain_view(http, pid)  # type: ignore[arg-type]

            # Replace spending App.tsx with a React view that encodes the queried row count into height (n * 80 px).
            r = http.put(
                f"/p/{pid}/api/views/spending/files/App.tsx",
                json={
                    "source": (
                        'import { useQuery, rows } from "exuvia";\n'
                        "export default function App() {\n"
                        '  const q = useQuery("select count(*) as n from employee_spend");\n'
                        "  if (q.error) return <p style={{ margin: 16 }}>ERROR: {String(q.error)}</p>;\n"
                        "  if (!q.data) return null;\n"
                        "  const n = Number(rows(q.data)[0].n);\n"
                        "  return <div style={{ height: n * 80, background: '#111' }} />;\n"
                        "}\n"
                    )
                },
                headers=_h("owner"),
            )
            assert r.status_code == 200, r.text

            # 1. Project owner calling MCP screenshot_view with an exv_... agent token at 1280px!
            tok = http.post("/api/me/tokens", json={"name": "owner-mcp"}, headers=_h("owner")).json()["token"]
            mcp_r = http.post(
                f"/p/{pid}/mcp",
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "screenshot_view", "arguments": {"name": "spending", "width": 1280}},
                },
                headers={"Authorization": f"Bearer {tok}", "Accept": "application/json, text/event-stream"},
                timeout=60.0,
            )
            assert mcp_r.status_code == 200, mcp_r.text
            # Parse JSON-RPC result (either plain JSON or SSE data line).
            payload_text = mcp_r.text.strip()
            if payload_text.startswith("event:") or payload_text.startswith("data:"):
                data_lines = [ln[5:].strip() for ln in payload_text.splitlines() if ln.startswith("data:")]
                import json
                mcp_body = json.loads(data_lines[-1])
            else:
                mcp_body = mcp_r.json()
            result = mcp_body["result"]
            assert not result.get("isError"), result
            img_item = next(c for c in result["content"] if c["type"] == "image")
            owner_png = base64.b64decode(img_item["data"])
            w, h = _png_size(owner_png)
            assert w == 1280 and 540 <= h <= 600, f"owner expected 7 rows (~560px), got {w}x{h}"

            # 2. Differently scoped app readers via real Chrome render passes:
            #    row count height proves exact per-reader row/aggregate enforcement!
            hub = app.state.hub
            ctx = asyncio.run(hub.get(pid))
            expected_rows = {
                "emp_a1": 1,     # 1 * 80 = 80px
                "mgr_a": 4,      # 4 * 80 = 320px
                "analyst": 2,    # 2 department aggregate rows (Ops suppressed by min_group_size=2) * 80 = 160px
                "app_admin": 7,  # 7 * 80 = 560px
            }
            for reader, nrows in expected_rows.items():
                with auth.signed_in(_identity_for(hub, reader)):
                    ok, text, extra = asyncio.run(
                        ctx.agent.call_tool("screenshot_view", {"name": "spending", "width": 800})
                    )
                assert ok, f"{reader} screenshot failed: {text}"
                png = base64.b64decode(extra["images"][0]["data"])
                rw, rh = _png_size(png)
                lo, hi = nrows * 80 - 20, nrows * 80 + 40
                assert rw == 800 and lo <= rh <= hi, f"{reader} expected {nrows} rows ({lo}..{hi}px), got {rw}x{rh}"

            # 3. Direct render_view with an anonymous share link fails fast on 403 (never returns an error PNG!).
            link = http.post(f"/api/projects/{pid}/sharing/links", json={"name": "anon"}, headers=_h("owner")).json()
            with pytest.raises(RuntimeError, match="403|not authorized"):
                render.render_view(
                    f"{base}/p/{pid}/?app=spending",
                    {"X-Exuvia-Link": link["token"]},
                    800,
                    scale=1,
                )

            # 4. Ordinary view without a policy still renders cleanly for both owner and anonymous link!
            r_plain_owner = http.post(
                f"/p/{pid}/api/tools/screenshot_view",
                json={"name": "plain", "width": 800},
                headers=_h("owner"),
                timeout=60.0,
            )
            assert r_plain_owner.status_code == 200 and r_plain_owner.json()["ok"], r_plain_owner.text
            pw, ph = _png_size(base64.b64decode(r_plain_owner.json()["images"][0]["data"]))
            assert pw == 800 and 260 <= ph <= 320, f"plain owner expected 7*40=280px, got {pw}x{ph}"

            r_plain_link = http.post(
                f"/p/{pid}/api/tools/screenshot_view",
                json={"name": "plain", "width": 800},
                headers={"X-Exuvia-Link": link["token"]},
                timeout=60.0,
            )
            assert r_plain_link.status_code == 200 and r_plain_link.json()["ok"], r_plain_link.text
            lw, lh = _png_size(base64.b64decode(r_plain_link.json()["images"][0]["data"]))
            assert lw == 800 and 260 <= lh <= 320, f"plain link expected 7*40=280px, got {lw}x{lh}"
    finally:
        server.should_exit = True
        thread.join(10)
