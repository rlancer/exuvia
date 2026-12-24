"""End-to-end integration tests for per-reader app data policies (#778)."""

from __future__ import annotations

import csv
import io
import json
import textwrap
import time
from pathlib import Path

import pyarrow.ipc as ipc
from fastapi.testclient import TestClient

from exuvia.server import create_hub_app


def _make_hub(tmp_path: Path, monkeypatch) -> TestClient:
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.delenv("EXUVIA_API_TOKEN", raising=False)
    monkeypatch.setenv("EXUVIA_ADMINS", "owner")
    app = create_hub_app(tmp_path)
    return TestClient(app)


def _h(user: str, email: str | None = None) -> dict[str, str]:
    headers = {"X-Forwarded-User": user}
    if email is not None:
        headers["X-Forwarded-Email"] = email
    else:
        headers["X-Forwarded-Email"] = f"{user}@example.com"
    return headers


def _wait_runs(client: TestClient, pid: str, header: dict[str, str], timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        runs = client.get(f"/p/{pid}/api/runs", headers=header).json()
        if runs and all(r.get("status") not in ("queued", "running") for r in runs):
            failed = [r for r in runs if r.get("status") == "failed"]
            assert not failed, f"node run failed: {failed}"
            return
        time.sleep(0.05)
    raise AssertionError("timed out waiting for runs to finish")


def _arrow_table(raw: bytes):
    with ipc.open_stream(io.BytesIO(raw)) as reader:
        return reader.read_all()


def _parse_csv(text: str) -> tuple[list[str], list[dict[str, str]]]:
    reader = csv.DictReader(io.StringIO(text))
    return list(reader.fieldnames or []), list(reader)


def _seed_spending_project(client: TestClient) -> tuple[str, dict[str, str]]:
    """Build a realistic multi-audience spending dashboard project:

    Org hierarchy:
    - mgr_a -> manages lead_a -> manages emp_a1, emp_a2 (nested reports!)
    - mgr_b -> manages emp_b1
    - emp_other -> unrelated individual employee
    - analyst -> organization analyst (aggregate-only, no individual rows)
    - app_admin -> app administrator (all employee rows + salary_band + restricted_report; NOT hub admin)
    - unmapped -> signed-in user granted app access but absent from reader_roles / entitlements
    """
    users = ["owner", "mgr_a", "lead_a", "emp_a1", "emp_a2", "mgr_b", "emp_b1", "emp_other", "analyst", "app_admin", "unmapped", "proj_viewer"]
    uids: dict[str, str] = {}
    for u in users:
        r = client.get("/api/me", headers=_h(u))
        assert r.status_code == 200, r.text
        uids[u] = r.json()["user"]["uid"]

    p = client.post("/api/projects", json={"name": "spend-app"}, headers=_h("owner"))
    assert p.status_code == 200, p.text
    pid = p.json()["id"]
    assert client.patch(f"/api/projects/{pid}/sharing", json={"general": "private"}, headers=_h("owner")).status_code == 200

    # Month parameter so queries/reads exercise parameterized shared data.
    assert client.put(
        f"/p/{pid}/api/params/month",
        json={"type": "string", "default": "2026-03"},
        headers=_h("owner"),
    ).status_code == 200

    # 1. Shared employee_spend table (one dataset for all audiences).
    spend_src = textwrap.dedent("""
        import pandas as pd
        import exuvia

        @exuvia.node(params=["month"])
        def employee_spend():
            month = exuvia.param("month")
            mult = 1 if month == "2026-03" else 2
            return pd.DataFrame([
                {"month": month, "employee_id": "E_MGR_A", "employee_name": "Manager A", "department": "Eng", "spend_usd": 100 * mult, "salary_band": "L8"},
                {"month": month, "employee_id": "E_LEAD_A", "employee_name": "Lead A", "department": "Eng", "spend_usd": 200 * mult, "salary_band": "L7"},
                {"month": month, "employee_id": "E_A1", "employee_name": "Alice Eng", "department": "Eng", "spend_usd": 300 * mult, "salary_band": "L5"},
                {"month": month, "employee_id": "E_A2", "employee_name": "Aaron Eng", "department": "Eng", "spend_usd": 400 * mult, "salary_band": "L5"},
                {"month": month, "employee_id": "E_MGR_B", "employee_name": "Manager B", "department": "Sales", "spend_usd": 500 * mult, "salary_band": "L8"},
                {"month": month, "employee_id": "E_B1", "employee_name": "Beth Sales", "department": "Sales", "spend_usd": 600 * mult, "salary_band": "L5"},
                {"month": month, "employee_id": "E_OTHER", "employee_name": "Owen Ops", "department": "Ops", "spend_usd": 700 * mult, "salary_band": "L6"},
            ])
    """)

    # 2. Private entitlement table mapping stable hub uid -> visible employee_ids
    #    (DAG computes transitive reporting hierarchy without Exuvia understanding org charts).
    ent_rows = [
        # mgr_a sees self + direct (lead_a) + indirect (emp_a1, emp_a2)
        (uids["mgr_a"], "E_MGR_A"),
        (uids["mgr_a"], "E_LEAD_A"),
        (uids["mgr_a"], "E_A1"),
        (uids["mgr_a"], "E_A2"),
        # lead_a sees self + emp_a1, emp_a2
        (uids["lead_a"], "E_LEAD_A"),
        (uids["lead_a"], "E_A1"),
        (uids["lead_a"], "E_A2"),
        # individual employees see only self
        (uids["emp_a1"], "E_A1"),
        (uids["emp_a2"], "E_A2"),
        # mgr_b sees self + emp_b1
        (uids["mgr_b"], "E_MGR_B"),
        (uids["mgr_b"], "E_B1"),
        (uids["emp_b1"], "E_B1"),
        # unrelated employee sees only self
        (uids["emp_other"], "E_OTHER"),
    ]
    ent_src = textwrap.dedent(f"""
        import pandas as pd
        import exuvia

        @exuvia.node
        def employee_entitlements():
            rows = {ent_rows!r}
            return pd.DataFrame(rows, columns=["reader_uid", "employee_id"])
    """)

    # 3. Private role assignment table (demonstrates role_source alongside grant roles).
    role_rows = [
        (uids["mgr_a"], "manager"),
        (uids["lead_a"], "manager"),
        (uids["mgr_b"], "manager"),
        (uids["emp_a1"], "employee"),
        (uids["emp_a2"], "employee"),
        (uids["emp_b1"], "employee"),
        (uids["emp_other"], "employee"),
        (uids["analyst"], "org_analyst"),
    ]
    roles_src = textwrap.dedent(f"""
        import pandas as pd
        import exuvia

        @exuvia.node
        def reader_roles():
            rows = {role_rows!r}
            return pd.DataFrame(rows, columns=["reader_uid", "app_role"])
    """)

    # 4. Restricted report output (accessible ONLY to app_admin).
    restricted_src = textwrap.dedent("""
        import pandas as pd
        import exuvia

        @exuvia.node
        def restricted_report():
            return pd.DataFrame([
                {"employee_id": "E_A1", "audit_flag": "review", "amount": 300},
                {"employee_id": "E_B1", "audit_flag": "ok", "amount": 600},
            ])
    """)

    for name, src in [
        ("employee_spend", spend_src),
        ("employee_entitlements", ent_src),
        ("reader_roles", roles_src),
        ("restricted_report", restricted_src),
    ]:
        assert client.put(f"/p/{pid}/api/nodes/{name}", json={"source": src}, headers=_h("owner")).status_code == 200
        assert client.post(f"/p/{pid}/api/nodes/{name}/run", json={}, headers=_h("owner")).status_code == 200

    # Also run employee_spend for 2026-02 so history (__runs) exists and parameter narrowing works.
    assert client.post(
        f"/p/{pid}/api/nodes/employee_spend/run",
        json={"params": {"month": "2026-02"}},
        headers=_h("owner"),
    ).status_code == 200
    _wait_runs(client, pid, _h("owner"))

    # Add two docs: one general guide, one admin-only runbook.
    assert client.put(
        f"/p/{pid}/api/docs/spend_guide.md",
        json={"source": "# Spend Guide\nHow spending totals are calculated."},
        headers=_h("owner"),
    ).status_code == 200
    assert client.put(
        f"/p/{pid}/api/docs/admin_runbook.md",
        json={"source": "# Admin Runbook\nRestricted escalation workflow."},
        headers=_h("owner"),
    ).status_code == 200

    # Create view reading ONLY the public/app outputs (entitlements & reader_roles stay private!).
    assert client.put(
        f"/p/{pid}/api/views/spending",
        json={
            "title": "Spending Dashboard",
            "reads": ["employee_spend", "restricted_report"],
            "docs": ["docs/spend_guide.md", "docs/admin_runbook.md"],
        },
        headers=_h("owner"),
    ).status_code == 200
    assert client.put(
        f"/p/{pid}/api/views/spending/files/App.tsx",
        json={"source": "export default function App() { return <div>Spending</div>; }\n"},
        headers=_h("owner"),
    ).status_code == 200

    # Approve outputs & docs for app-only readers.
    r = client.put(
        f"/api/projects/{pid}/apps/spending/access/outputs",
        json={"reads": ["employee_spend", "restricted_report"], "docs": ["docs/spend_guide.md", "docs/admin_runbook.md"]},
        headers=_h("owner"),
    )
    assert r.status_code == 200, r.text

    # Attach server-enforced data policy covering all 4 audiences on one shared dataset.
    policy = {
        "identity": "uid",
        "role_source": {
            "node": "reader_roles",
            "reader_column": "reader_uid",
            "role_column": "app_role",
        },
        "roles": {
            "employee": {
                "outputs": {
                    "employee_spend": {
                        "mode": "row_filter",
                        "column": "employee_id",
                        "entitlement": {
                            "node": "employee_entitlements",
                            "reader_column": "reader_uid",
                            "target_column": "employee_id",
                        },
                        "allow_columns": ["month", "employee_id", "employee_name", "department", "spend_usd"],
                    }
                },
                "docs": ["spend_guide"],
            },
            "manager": {
                "outputs": {
                    "employee_spend": {
                        "mode": "row_filter",
                        "column": "employee_id",
                        "entitlement": {
                            "node": "employee_entitlements",
                            "reader_column": "reader_uid",
                            "target_column": "employee_id",
                        },
                        "deny_columns": ["salary_band"],
                    }
                },
                "docs": ["spend_guide"],
            },
            "org_analyst": {
                "outputs": {
                    "employee_spend": {
                        "mode": "aggregate",
                        "group_by": ["month", "department"],
                        "metrics": [
                            {"name": "total_spend_usd", "op": "sum", "column": "spend_usd"},
                            {"name": "headcount", "op": "count_distinct", "column": "employee_id"},
                        ],
                        "min_group_size": 2,
                    }
                },
                "docs": ["spend_guide"],
            },
            "app_admin": {
                "outputs": {
                    "employee_spend": {"mode": "all"},
                    "restricted_report": {"mode": "all"},
                },
                "docs": ["spend_guide", "admin_runbook"],
            },
        },
    }
    r = client.put(
        f"/api/projects/{pid}/apps/spending/access/policy",
        json=policy,
        headers=_h("owner"),
    )
    assert r.status_code == 200, r.text
    assert r.json()["policy_version"] == 1
    assert set(r.json()["policy_private_nodes"]) == {"employee_entitlements", "reader_roles"}

    # Grant app-only access to all readers (app_admin gets explicit grant role; others resolve via reader_roles).
    for u in ("mgr_a", "lead_a", "emp_a1", "emp_a2", "mgr_b", "emp_b1", "emp_other", "analyst", "unmapped"):
        gr = client.post(
            f"/api/projects/{pid}/apps/spending/access/grants",
            json={"kind": "user", "user": uids[u]},
            headers=_h("owner"),
        )
        assert gr.status_code == 201, gr.text

    gr_admin = client.post(
        f"/api/projects/{pid}/apps/spending/access/grants",
        json={"kind": "user", "user": uids["app_admin"], "role": "app_admin"},
        headers=_h("owner"),
    )
    assert gr_admin.status_code == 201, gr_admin.text
    return pid, uids


def test_four_audiences_rows_columns_outputs_and_exports(tmp_path: Path, monkeypatch):
    with _make_hub(tmp_path, monkeypatch) as client:
        pid, _ = _seed_spending_project(client)

        # 1. Employee (emp_a1): sees ONLY self (300), NO salary_band, NO restricted_report, NO admin_runbook.
        r = client.get(f"/p/{pid}/api/views/spending/data/employee_spend", headers=_h("emp_a1"))
        assert r.status_code == 200, r.text
        body = r.json()
        cols = [c["name"] for c in body["columns"]]
        assert cols == ["month", "employee_id", "employee_name", "department", "spend_usd"]
        assert "salary_band" not in cols
        assert body["total"] == 1
        assert body["rows"] == [["2026-03", "E_A1", "Alice Eng", "Eng", 300]]

        # Direct Arrow read respects rows, columns, and filtered total metadata.
        r_arr = client.get(
            f"/p/{pid}/api/views/spending/data/employee_spend",
            headers={**_h("emp_a1"), "Accept": "application/vnd.apache.arrow.stream"},
        )
        assert r_arr.status_code == 200
        tbl = _arrow_table(r_arr.content)
        assert tbl.column_names == ["month", "employee_id", "employee_name", "department", "spend_usd"]
        assert tbl.num_rows == 1
        meta = json.loads(tbl.schema.metadata[b"exuvia"])
        assert meta["total"] == 1

        # CSV export for emp_a1 contains only their row and allowed columns.
        r_csv = client.get(f"/p/{pid}/api/views/spending/data/employee_spend/export?format=csv", headers=_h("emp_a1"))
        assert r_csv.status_code == 200
        hdrs, csv_rows = _parse_csv(r_csv.text)
        assert hdrs == ["month", "employee_id", "employee_name", "department", "spend_usd"]
        assert [row["employee_id"] for row in csv_rows] == ["E_A1"]

        # Employee blocked from restricted_report & admin_runbook, allowed spend_guide.
        assert client.get(f"/p/{pid}/api/views/spending/data/restricted_report", headers=_h("emp_a1")).status_code == 403
        assert client.get(f"/p/{pid}/api/views/spending/data/restricted_report/export", headers=_h("emp_a1")).status_code == 403
        assert client.get(f"/p/{pid}/api/views/spending/docs/docs/admin_runbook.md", headers=_h("emp_a1")).status_code == 403
        assert client.get(f"/p/{pid}/api/views/spending/docs/docs/spend_guide.md", headers=_h("emp_a1")).status_code == 200

        # 2. Unrelated employee (emp_other): sees ONLY Owen Ops (700), never Eng or Sales.
        r = client.get(f"/p/{pid}/api/views/spending/data/employee_spend", headers=_h("emp_other"))
        assert r.status_code == 200
        assert r.json()["total"] == 1
        assert [row[1] for row in r.json()["rows"]] == ["E_OTHER"]
        r_choices = client.post(
            f"/p/{pid}/api/views/spending/query",
            json={"sql": "select distinct department from employee_spend order by 1"},
            headers=_h("emp_other"),
        )
        assert r_choices.status_code == 200
        assert r_choices.json()["rows"] == [["Ops"]]

        # 3. Manager A (nested reports: self + lead_a + emp_a1 + emp_a2 = 1000) vs Manager B (self + emp_b1 = 1100).
        r_a = client.post(
            f"/p/{pid}/api/views/spending/query",
            json={"sql": "select count(*), sum(spend_usd) from employee_spend"},
            headers=_h("mgr_a"),
        )
        assert r_a.status_code == 200
        assert r_a.json()["rows"] == [[4, 1000]]

        r_b = client.post(
            f"/p/{pid}/api/views/spending/query",
            json={"sql": "select count(*), sum(spend_usd) from employee_spend"},
            headers=_h("mgr_b"),
        )
        assert r_b.status_code == 200
        assert r_b.json()["rows"] == [[2, 1100]]

        # Filter choices & CSV export differ for mgr_a vs mgr_b.
        r_csv_a = client.post(
            f"/p/{pid}/api/views/spending/query/export",
            json={"sql": "select employee_id, spend_usd from employee_spend order by employee_id", "format": "csv"},
            headers=_h("mgr_a"),
        )
        r_csv_b = client.post(
            f"/p/{pid}/api/views/spending/query/export",
            json={"sql": "select employee_id, spend_usd from employee_spend order by employee_id", "format": "csv"},
            headers=_h("mgr_b"),
        )
        assert r_csv_a.status_code == 200 and r_csv_b.status_code == 200
        _, rows_a = _parse_csv(r_csv_a.text)
        _, rows_b = _parse_csv(r_csv_b.text)
        assert [row["employee_id"] for row in rows_a] == ["E_A1", "E_A2", "E_LEAD_A", "E_MGR_A"]
        assert [row["employee_id"] for row in rows_b] == ["E_B1", "E_MGR_B"]

        # Manager cannot select hidden column salary_band, private entitlement/role tables, __runs, or raw parquet files.
        assert client.post(
            f"/p/{pid}/api/views/spending/query",
            json={"sql": "select salary_band from employee_spend"},
            headers=_h("mgr_a"),
        ).status_code == 400
        for forbidden_table in ("employee_entitlements", "reader_roles", "restricted_report", "employee_spend__runs"):
            resp = client.post(
                f"/p/{pid}/api/views/spending/query",
                json={"sql": f"select * from {forbidden_table}"},
                headers=_h("mgr_a"),
            )
            assert resp.status_code == 400, f"expected failure querying {forbidden_table}, got {resp.status_code}: {resp.text}"

        # Defense-in-depth: raw Parquet path bypass via read_parquet() and view SQL inspection are blocked!
        spend_parquets = list((tmp_path / pid / ".exuvia" / "artifacts" / "employee_spend").glob("*.parquet"))
        ent_parquets = list((tmp_path / pid / ".exuvia" / "artifacts" / "employee_entitlements").glob("*.parquet"))
        assert spend_parquets and ent_parquets
        for raw_path in (spend_parquets[0], ent_parquets[0]):
            r_bypass = client.post(
                f"/p/{pid}/api/views/spending/query",
                json={"sql": f"select * from read_parquet('{raw_path}')"},
                headers=_h("mgr_a"),
            )
            assert r_bypass.status_code == 400, f"read_parquet bypass should fail: {r_bypass.text}"

        # duckdb_views() leaks NO view definition or parquet path for materialized policy tables.
        r_views = client.post(
            f"/p/{pid}/api/views/spending/query",
            json={"sql": "select view_name, sql from duckdb_views() where not internal"},
            headers=_h("mgr_a"),
        )
        assert r_views.status_code == 200
        assert r_views.json()["rows"] == []

        # 4. Organization analyst (aggregate-only): sees Eng (1000, 4) and Sales (1100, 2); Ops (1 row) suppressed by min_group_size=2!
        r_an = client.get(f"/p/{pid}/api/views/spending/data/employee_spend", headers=_h("analyst"))
        assert r_an.status_code == 200, r_an.text
        an_body = r_an.json()
        assert [c["name"] for c in an_body["columns"]] == ["month", "department", "total_spend_usd", "headcount"]
        assert an_body["total"] == 2
        by_dept = {row[1]: (row[2], row[3]) for row in an_body["rows"]}
        assert by_dept == {"Eng": (1000, 4), "Sales": (1100, 2)}
        assert "Ops" not in by_dept  # Suppressed by min_group_size=2!

        # Analyst cannot read individual columns or restricted_report.
        assert client.post(
            f"/p/{pid}/api/views/spending/query",
            json={"sql": "select employee_id from employee_spend"},
            headers=_h("analyst"),
        ).status_code == 400
        assert client.get(f"/p/{pid}/api/views/spending/data/restricted_report", headers=_h("analyst")).status_code == 403

        # Analyst CSV export only has aggregate columns & safe groups.
        r_an_csv = client.get(f"/p/{pid}/api/views/spending/data/employee_spend/export?format=csv", headers=_h("analyst"))
        assert r_an_csv.status_code == 200
        an_hdrs, an_csv_rows = _parse_csv(r_an_csv.text)
        assert an_hdrs == ["month", "department", "total_spend_usd", "headcount"]
        assert {row["department"] for row in an_csv_rows} == {"Eng", "Sales"}

        # 5. App administrator (NO hub admin privileges, NO workbench access): sees ALL rows, salary_band, restricted_report, admin_runbook!
        r_adm = client.get(f"/p/{pid}/api/views/spending/data/employee_spend", headers=_h("app_admin"))
        assert r_adm.status_code == 200, r_adm.text
        adm_body = r_adm.json()
        assert "salary_band" in [c["name"] for c in adm_body["columns"]]
        assert adm_body["total"] == 7

        r_rep = client.get(f"/p/{pid}/api/views/spending/data/restricted_report", headers=_h("app_admin"))
        assert r_rep.status_code == 200
        assert r_rep.json()["total"] == 2

        r_rep_csv = client.get(f"/p/{pid}/api/views/spending/data/restricted_report/export?format=csv", headers=_h("app_admin"))
        assert r_rep_csv.status_code == 200
        _, rep_rows = _parse_csv(r_rep_csv.text)
        assert len(rep_rows) == 2

        assert client.get(f"/p/{pid}/api/views/spending/docs/docs/admin_runbook.md", headers=_h("app_admin")).status_code == 200

        # App admin STILL has NO hub admin privileges, NO workbench/node/history/agent/MCP access, and NO private entitlement access!
        assert client.get("/api/admin/apps", headers=_h("app_admin")).status_code == 403
        assert client.get(f"/p/{pid}/api/nodes/employee_spend/data", headers=_h("app_admin")).status_code == 403
        assert client.get(f"/p/{pid}/api/runs", headers=_h("app_admin")).status_code == 403
        assert client.post(f"/p/{pid}/api/tools/list_nodes", json={}, headers=_h("app_admin")).status_code == 403
        assert client.post(
            f"/p/{pid}/api/views/spending/query",
            json={"sql": "select * from employee_entitlements"},
            headers=_h("app_admin"),
        ).status_code == 400

        # Client parameter (month=2026-02) narrows/selects parameter slice only, still enforcing policy!
        r_feb = client.get(
            f"/p/{pid}/api/views/spending/data/employee_spend",
            params={"params": json.dumps({"month": "2026-02"}), "employee_id": "E_OTHER", "role": "app_admin"},
            headers=_h("emp_a1"),
        )
        assert r_feb.status_code == 200
        assert r_feb.json()["total"] == 1
        assert r_feb.json()["rows"] == [["2026-02", "E_A1", "Alice Eng", "Eng", 600]]


def test_cache_validators_and_entitlement_update_without_data_change(tmp_path: Path, monkeypatch):
    with _make_hub(tmp_path, monkeypatch) as client:
        pid, uids = _seed_spending_project(client)

        # Identical requests by Manager A and Manager B return different data and different ETags.
        q_params = {"sql": "select count(*) as n, sum(spend_usd) as total from employee_spend"}
        ra1 = client.get(f"/p/{pid}/api/views/spending/data/employee_spend", headers=_h("mgr_a"))
        rb1 = client.get(f"/p/{pid}/api/views/spending/data/employee_spend", headers=_h("mgr_b"))
        assert ra1.status_code == 200 and rb1.status_code == 200
        etag_a = ra1.headers["etag"]
        etag_b = rb1.headers["etag"]
        assert etag_a != etag_b
        assert ra1.headers["cache-control"] == "private, no-cache"
        assert "Cookie" in ra1.headers.get("vary", "")

        # Cross-user ETag never produces a 304; own ETag does.
        assert client.get(
            f"/p/{pid}/api/views/spending/data/employee_spend",
            headers={**_h("mgr_a"), "If-None-Match": etag_b},
        ).status_code == 200
        assert client.get(
            f"/p/{pid}/api/views/spending/data/employee_spend",
            headers={**_h("mgr_a"), "If-None-Match": etag_a},
        ).status_code == 304

        qa1 = client.get(f"/p/{pid}/api/views/spending/query", params=q_params, headers=_h("mgr_a"))
        qb1 = client.get(f"/p/{pid}/api/views/spending/query", params=q_params, headers=_h("mgr_b"))
        assert qa1.json()["rows"] == [[4, 1000]]
        assert qb1.json()["rows"] == [[2, 1100]]
        q_etag_a = qa1.headers["etag"]
        assert q_etag_a != qb1.headers["etag"]
        assert client.get(
            f"/p/{pid}/api/views/spending/query",
            params=q_params,
            headers={**_h("mgr_a"), "If-None-Match": q_etag_a},
        ).status_code == 304

        # Record project snapshot artifact_id token for mgr_a before entitlement move.
        proj_a_before = client.get(f"/p/{pid}/api/project?app=spending", headers=_h("mgr_a")).json()
        tok_before = proj_a_before["views"][0]["outputs"][0]["artifact_id"]

        # Record raw spend artifact_id to verify spend data is completely UNCHANGED!
        def _raw_spend_aid() -> str:
            snap = client.get(f"/p/{pid}/api/project", headers=_h("owner")).json()
            return next(n["artifact_id"] for n in snap["nodes"] if n["name"] == "employee_spend")

        raw_spend_aid_before = _raw_spend_aid()

        # Move emp_a2 (E_A2, spend 400) from Manager A's team to Manager B's team.
        # Re-run ONLY employee_entitlements (employee_spend is untouched!).
        moved_rows = [
            (uids["mgr_a"], "E_MGR_A"),
            (uids["mgr_a"], "E_LEAD_A"),
            (uids["mgr_a"], "E_A1"),
            (uids["lead_a"], "E_LEAD_A"),
            (uids["lead_a"], "E_A1"),
            (uids["emp_a1"], "E_A1"),
            (uids["emp_a2"], "E_A2"),
            (uids["mgr_b"], "E_MGR_B"),
            (uids["mgr_b"], "E_B1"),
            (uids["mgr_b"], "E_A2"),  # moved!
            (uids["emp_b1"], "E_B1"),
            (uids["emp_other"], "E_OTHER"),
        ]
        new_ent_src = textwrap.dedent(f"""
            import pandas as pd
            import exuvia

            @exuvia.node
            def employee_entitlements():
                rows = {moved_rows!r}
                return pd.DataFrame(rows, columns=["reader_uid", "employee_id"])
        """)
        assert client.put(f"/p/{pid}/api/nodes/employee_entitlements", json={"source": new_ent_src}, headers=_h("owner")).status_code == 200
        assert client.post(f"/p/{pid}/api/nodes/employee_entitlements/run", json={}, headers=_h("owner")).status_code == 200
        _wait_runs(client, pid, _h("owner"))

        raw_spend_aid_after = _raw_spend_aid()
        assert raw_spend_aid_after == raw_spend_aid_before

        # Next reads MUST reflect updated entitlements immediately — old ETags MUST NOT return 304!
        ra2 = client.get(
            f"/p/{pid}/api/views/spending/data/employee_spend",
            headers={**_h("mgr_a"), "If-None-Match": etag_a},
        )
        assert ra2.status_code == 200
        assert ra2.headers["etag"] != etag_a
        assert ra2.json()["total"] == 3
        assert sorted(r[1] for r in ra2.json()["rows"]) == ["E_A1", "E_LEAD_A", "E_MGR_A"]

        qa2 = client.get(
            f"/p/{pid}/api/views/spending/query",
            params=q_params,
            headers={**_h("mgr_a"), "If-None-Match": q_etag_a},
        )
        assert qa2.status_code == 200
        assert qa2.json()["rows"] == [[3, 600]]

        qb2 = client.get(f"/p/{pid}/api/views/spending/query", params=q_params, headers=_h("mgr_b"))
        assert qb2.status_code == 200
        assert qb2.json()["rows"] == [[3, 1500]]

        # Manager B's CSV export now includes E_A2; Manager A's no longer does.
        _, rows_a2 = _parse_csv(
            client.get(f"/p/{pid}/api/views/spending/data/employee_spend/export?format=csv", headers=_h("mgr_a")).text
        )
        _, rows_b2 = _parse_csv(
            client.get(f"/p/{pid}/api/views/spending/data/employee_spend/export?format=csv", headers=_h("mgr_b")).text
        )
        assert {r["employee_id"] for r in rows_a2} == {"E_MGR_A", "E_LEAD_A", "E_A1"}
        assert {r["employee_id"] for r in rows_b2} == {"E_MGR_B", "E_B1", "E_A2"}

        # Project snapshot's composite artifact_id token changed so browser ViewBridge invalidates cache!
        proj_a_after = client.get(f"/p/{pid}/api/project?app=spending", headers=_h("mgr_a")).json()
        tok_after = proj_a_after["views"][0]["outputs"][0]["artifact_id"]
        assert tok_after != tok_before


def test_fail_closed_anonymous_links_missing_mappings_and_broken_policy(tmp_path: Path, monkeypatch):
    with _make_hub(tmp_path, monkeypatch) as client:
        pid, uids = _seed_spending_project(client)

        # 1. Unmapped user (absent from reader_roles and no default_role) gets NO protected data (403).
        assert client.get(f"/p/{pid}/api/views/spending/data/employee_spend", headers=_h("unmapped")).status_code == 403
        assert client.post(
            f"/p/{pid}/api/views/spending/query",
            json={"sql": "select * from employee_spend"},
            headers=_h("unmapped"),
        ).status_code == 403
        assert client.get(f"/p/{pid}/api/views/spending/data/employee_spend/export?format=csv", headers=_h("unmapped")).status_code == 403
        assert client.get(f"/p/{pid}/api/views/spending/docs/docs/spend_guide.md", headers=_h("unmapped")).status_code == 403

        # Grant unmapped user role='employee' (still absent from employee_entitlements): 0 rows, zero protected data!
        r_patch = client.post(
            f"/api/projects/{pid}/apps/spending/access/grants",
            json={"kind": "user", "user": uids["unmapped"], "role": "employee"},
            headers=_h("owner"),
        )
        assert r_patch.status_code == 201
        r_empty = client.get(f"/p/{pid}/api/views/spending/data/employee_spend", headers=_h("unmapped"))
        assert r_empty.status_code == 200
        assert r_empty.json()["total"] == 0
        assert r_empty.json()["rows"] == []
        _, empty_csv_rows = _parse_csv(
            client.get(f"/p/{pid}/api/views/spending/data/employee_spend/export?format=csv", headers=_h("unmapped")).text
        )
        assert empty_csv_rows == []

        # 2. Anonymous share link gets 403 on ALL protected view AND project data/query/artifact routes!
        link = client.post(f"/api/projects/{pid}/sharing/links", json={"name": "board"}, headers=_h("owner")).json()
        link_headers = {"Cookie": f"exuvia_link={link['token']}"}
        for url in [
            f"/p/{pid}/api/project?app=spending",
            f"/p/{pid}/api/views/spending/data/employee_spend",
            f"/p/{pid}/api/views/spending/data/employee_spend/export?format=csv",
            f"/p/{pid}/api/views/spending/docs/docs/spend_guide.md",
            f"/p/{pid}/api/nodes/employee_spend/data",
            f"/p/{pid}/api/nodes/employee_entitlements/data",
            f"/p/{pid}/api/nodes/employee_spend/export?format=csv",
            f"/p/{pid}/api/nodes/employee_spend/stats",
            f"/p/{pid}/api/sql/tables",
        ]:
            resp = client.get(url, headers=link_headers)
            assert resp.status_code == 403, f"anonymous link should be 403 on GET {url}, got {resp.status_code}: {resp.text}"
        for url, payload in [
            (f"/p/{pid}/api/views/spending/query", {"sql": "select * from employee_spend"}),
            (f"/p/{pid}/api/views/spending/query/export", {"sql": "select * from employee_spend", "format": "csv"}),
            (f"/p/{pid}/api/query", {"sql": "select * from employee_spend"}),
            (f"/p/{pid}/api/query/export", {"sql": "select * from employee_spend", "format": "csv"}),
        ]:
            resp = client.post(url, json=payload, headers=link_headers)
            assert resp.status_code == 403, f"anonymous link should be 403 on POST {url}, got {resp.status_code}: {resp.text}"

        # 3. Private entitlement / role nodes cannot be approved for readers.
        assert client.put(
            f"/p/{pid}/api/views/spending",
            json={"title": "Spending", "reads": ["employee_spend", "restricted_report", "employee_entitlements"], "docs": ["docs/spend_guide.md", "docs/admin_runbook.md"]},
            headers=_h("owner"),
        ).status_code == 200
        r_bad_approve = client.put(
            f"/api/projects/{pid}/apps/spending/access/outputs",
            json={"reads": ["employee_spend", "restricted_report", "employee_entitlements"]},
            headers=_h("owner"),
        )
        assert r_bad_approve.status_code == 400
        assert "private" in r_bad_approve.text.lower()

        # 4. Failed policy evaluation (entitlement table missing expected column) fails closed with 403!
        broken_ent = textwrap.dedent("""
            import pandas as pd
            import exuvia

            @exuvia.node
            def employee_entitlements():
                return pd.DataFrame([{"wrong_col": "x"}])
        """)
        assert client.put(f"/p/{pid}/api/nodes/employee_entitlements", json={"source": broken_ent}, headers=_h("owner")).status_code == 200
        assert client.post(f"/p/{pid}/api/nodes/employee_entitlements/run", json={}, headers=_h("owner")).status_code == 200
        _wait_runs(client, pid, _h("owner"))

        assert client.get(f"/p/{pid}/api/views/spending/data/employee_spend", headers=_h("mgr_a")).status_code == 403
        assert client.post(
            f"/p/{pid}/api/views/spending/query",
            json={"sql": "select * from employee_spend"},
            headers=_h("mgr_a"),
        ).status_code == 403
        assert client.get(f"/p/{pid}/api/views/spending/data/employee_spend/export?format=csv", headers=_h("mgr_a")).status_code == 403


def test_unsupported_paths_source_files_external_links_and_broader_access(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("EXUVIA_EXTERNAL_LINK_DOMAINS", "receipts.example.org")
    with _make_hub(tmp_path, monkeypatch) as client:
        for u in ("owner", "emp_a", "emp_b", "analyst", "viewer_u"):
            assert client.get("/api/me", headers=_h(u)).status_code == 200
        uids = {u: client.get("/api/me", headers=_h(u)).json()["user"]["uid"] for u in ("owner", "emp_a", "emp_b", "analyst", "viewer_u")}

        pid = client.post("/api/projects", json={"name": "edge-app"}, headers=_h("owner")).json()["id"]
        assert client.patch(f"/api/projects/{pid}/sharing", json={"general": "private"}, headers=_h("owner")).status_code == 200
        assert client.put(
            f"/p/{pid}/api/project/external-links",
            json={"domains": ["receipts.example.org"], "allow_direct_urls": False},
            headers=_h("owner"),
        ).status_code == 200

        # Node with attached source files + citation URLs per employee row, plus a JSON node and a multi-output node.
        receipts_src = textwrap.dedent(f"""
            import pandas as pd
            import exuvia

            @exuvia.node
            def receipts():
                fa = exuvia.attach_file(b"secret receipt for emp_a", filename="receipt_a.txt", media_type="text/plain")
                fb = exuvia.attach_file(b"secret receipt for emp_b", filename="receipt_b.txt", media_type="text/plain")
                return pd.DataFrame([
                    {{"owner_uid": {uids["emp_a"]!r}, "dept": "Eng", "amount": 50, "file_ref": fa.id, "url": "https://receipts.example.org/a"}},
                    {{"owner_uid": {uids["emp_b"]!r}, "dept": "Eng", "amount": 90, "file_ref": fb.id, "url": "https://receipts.example.org/b"}},
                ])
        """)
        raw_json_src = textwrap.dedent("""
            import exuvia

            @exuvia.node
            def raw_json():
                return {"secret": "top-secret"}
        """)
        multi_src = textwrap.dedent(f"""
            import pandas as pd
            import exuvia

            @exuvia.node
            def multi_out():
                return {{
                    "visible": pd.DataFrame([
                        {{"owner_uid": {uids["emp_a"]!r}, "val": 1}},
                        {{"owner_uid": {uids["emp_b"]!r}, "val": 2}},
                    ]),
                    "secret_part": pd.DataFrame([{{"x": 999}}]),
                }}
        """)
        for name, src in [("receipts", receipts_src), ("raw_json", raw_json_src), ("multi_out", multi_src)]:
            assert client.put(f"/p/{pid}/api/nodes/{name}", json={"source": src}, headers=_h("owner")).status_code == 200
            assert client.post(f"/p/{pid}/api/nodes/{name}/run", json={}, headers=_h("owner")).status_code == 200
        _wait_runs(client, pid, _h("owner"))

        assert client.put(
            f"/p/{pid}/api/views/portal",
            json={"title": "Portal", "reads": ["receipts", "raw_json", "multi_out"], "actions": ["openExternal"]},
            headers=_h("owner"),
        ).status_code == 200
        assert client.put(
            f"/p/{pid}/api/views/portal/files/App.tsx",
            json={"source": "export default function App() { return <div>Portal</div>; }\n"},
            headers=_h("owner"),
        ).status_code == 200

        assert client.put(
            f"/api/projects/{pid}/apps/portal/access/outputs",
            json={"reads": ["receipts", "raw_json", "multi_out"]},
            headers=_h("owner"),
        ).status_code == 200

        policy = {
            "identity": "uid",
            "roles": {
                "employee": {
                    "outputs": {
                        "receipts": {"mode": "row_filter", "column": "owner_uid", "match_identity": True},
                        "raw_json": {"mode": "row_filter", "column": "owner_uid", "match_identity": True},
                        "multi_out.visible": {"mode": "row_filter", "column": "owner_uid", "match_identity": True},
                    }
                },
                "analyst": {
                    "outputs": {
                        "receipts": {
                            "mode": "aggregate",
                            "group_by": ["dept"],
                            "metrics": [{"name": "total", "op": "sum", "column": "amount"}],
                        }
                    }
                },
            },
        }
        assert client.put(f"/api/projects/{pid}/apps/portal/access/policy", json=policy, headers=_h("owner")).status_code == 200
        for u, role in [("emp_a", "employee"), ("emp_b", "employee"), ("analyst", "analyst")]:
            assert client.post(
                f"/api/projects/{pid}/apps/portal/access/grants",
                json={"kind": "user", "user": uids[u], "role": role},
                headers=_h("owner"),
            ).status_code == 201

        # Fetch emp_a's and emp_b's file IDs via their own authorized reads.
        row_a = client.get(f"/p/{pid}/api/views/portal/data/receipts", headers=_h("emp_a")).json()["rows"][0]
        row_b = client.get(f"/p/{pid}/api/views/portal/data/receipts", headers=_h("emp_b")).json()["rows"][0]
        fa_id, fb_id = row_a[3], row_b[3]

        # Source file enforcement: emp_a can download fa_id, gets 403 on fb_id; analyst gets 403 on both!
        assert client.get(f"/p/{pid}/api/views/portal/source-files/{fa_id}/download", headers=_h("emp_a")).status_code == 200
        assert client.get(f"/p/{pid}/api/views/portal/source-files/{fb_id}/download", headers=_h("emp_a")).status_code == 403
        assert client.get(f"/p/{pid}/api/views/portal/source-files/{fa_id}/download", headers=_h("analyst")).status_code == 403

        # External citation verification enforces policy rows!
        assert client.post(
            f"/p/{pid}/api/views/portal/external-link",
            json={"url": "https://receipts.example.org/a", "node": "receipts", "column": "url"},
            headers=_h("emp_a"),
        ).status_code == 200
        assert client.post(
            f"/p/{pid}/api/views/portal/external-link",
            json={"url": "https://receipts.example.org/b", "node": "receipts", "column": "url"},
            headers=_h("emp_a"),
        ).status_code == 403

        # Unsupported paths deny access to protected data:
        # 1) Row-filtered JSON output -> 403!
        assert client.get(f"/p/{pid}/api/views/portal/data/raw_json", headers=_h("emp_a")).status_code == 403
        assert client.get(f"/p/{pid}/api/views/portal/data/raw_json/export?format=json", headers=_h("emp_a")).status_code == 403
        # 2) Multi-output: authorized part works, denied part is 403, zip export is 403!
        r_mp = client.get(f"/p/{pid}/api/views/portal/data/multi_out?part=visible", headers=_h("emp_a"))
        assert r_mp.status_code == 200 and r_mp.json()["total"] == 1
        assert client.get(f"/p/{pid}/api/views/portal/data/multi_out?part=secret_part", headers=_h("emp_a")).status_code == 403
        assert client.get(f"/p/{pid}/api/views/portal/data/multi_out/export?format=zip", headers=_h("emp_a")).status_code == 403
        # Listing multi parts strips unfiltered row counts and hides denied parts.
        r_mlist = client.get(f"/p/{pid}/api/views/portal/data/multi_out", headers=_h("emp_a"))
        assert r_mlist.status_code == 200
        assert [p["name"] for p in r_mlist.json()["parts"]] == ["visible"]
        assert r_mlist.json()["parts"][0]["rows"] is None

        # Broader-access warnings clearly notify owner when separate project roles / general access / links exist!
        assert client.put(
            f"/api/projects/{pid}/sharing/people",
            json={"user": uids["viewer_u"], "role": "viewer"},
            headers=_h("owner"),
        ).status_code == 200
        assert client.put(
            f"/api/projects/{pid}/sharing/people",
            json={"user": uids["emp_a"], "role": "viewer"},
            headers=_h("owner"),
        ).status_code == 200
        assert client.patch(f"/api/projects/{pid}/sharing", json={"general": "view"}, headers=_h("owner")).status_code == 200
        assert client.post(f"/api/projects/{pid}/sharing/links", json={"name": "test"}, headers=_h("owner")).status_code == 201

        acc_info = client.get(f"/api/projects/{pid}/apps/portal/access", headers=_h("owner")).json()
        broader = acc_info["broader_access"]
        assert broader["has_broader_access"] is True
        assert broader["general"] == "view"
        assert broader["active_links"] == 1
        joined = " ".join(broader["warnings"]).lower()
        assert "general access" in joined
        assert "share link" in joined
        assert "emp_a" in joined and "broader" in joined

        # Removing policy restores existing policy-free app behavior!
        r_del = client.delete(f"/api/projects/{pid}/apps/portal/access/policy", headers=_h("owner"))
        assert r_del.status_code == 200
        assert r_del.json()["policy"] is None
        assert r_del.json()["policy_version"] == 0
        # emp_b (who has NO separate project role after setting general back to private) now sees all rows of receipts.
        assert client.patch(f"/api/projects/{pid}/sharing", json={"general": "private"}, headers=_h("owner")).status_code == 200
        r_unfiltered = client.get(f"/p/{pid}/api/views/portal/data/receipts", headers=_h("emp_b"))
        assert r_unfiltered.status_code == 200
        assert r_unfiltered.json()["total"] == 2


def test_partitions_role_patch_policy_version_and_email_identity(tmp_path: Path, monkeypatch):
    with _make_hub(tmp_path, monkeypatch) as client:
        for u in ("owner", "emp_a", "emp_b", "analyst"):
            assert client.get("/api/me", headers=_h(u)).status_code == 200
        # User with username only, no email header.
        r_no_email = client.get("/api/me", headers={"X-Forwarded-User": "no_email_u"})
        assert r_no_email.status_code == 200
        no_email_uid = r_no_email.json()["user"]["uid"]
        uids = {u: client.get("/api/me", headers=_h(u)).json()["user"]["uid"] for u in ("owner", "emp_a", "emp_b", "analyst")}

        pid = client.post("/api/projects", json={"name": "part-app"}, headers=_h("owner")).json()["id"]
        assert client.patch(f"/api/projects/{pid}/sharing", json={"general": "private"}, headers=_h("owner")).status_code == 200

        part_src = textwrap.dedent("""
            import pandas as pd
            import exuvia

            @exuvia.node(partition_by="day")
            def daily_spend():
                return pd.DataFrame([
                    {"day": "2026-03-01", "email": "emp_a@example.com", "dept": "Eng", "amount": 10},
                    {"day": "2026-03-02", "email": "emp_a@example.com", "dept": "Eng", "amount": 20},
                    {"day": "2026-03-01", "email": "emp_b@example.com", "dept": "Eng", "amount": 30},
                    {"day": "2026-03-02", "email": "emp_b@example.com", "dept": "Sales", "amount": 40},
                ])
        """)
        ent_src = textwrap.dedent("""
            import pandas as pd
            import exuvia

            @exuvia.node
            def email_ent():
                return pd.DataFrame([
                    {"reader_email": "EMP_A@EXAMPLE.COM", "allowed_email": "emp_a@example.com"},
                ])
        """)
        for name, src in [("daily_spend", part_src), ("email_ent", ent_src)]:
            assert client.put(f"/p/{pid}/api/nodes/{name}", json={"source": src}, headers=_h("owner")).status_code == 200
            assert client.post(f"/p/{pid}/api/nodes/{name}/run", json={}, headers=_h("owner")).status_code == 200
        _wait_runs(client, pid, _h("owner"))

        assert client.put(
            f"/p/{pid}/api/views/daily",
            json={"title": "Daily", "reads": ["daily_spend"]},
            headers=_h("owner"),
        ).status_code == 200
        assert client.put(
            f"/p/{pid}/api/views/daily/files/App.tsx",
            json={"source": "export default function App() { return <div>Daily</div>; }\n"},
            headers=_h("owner"),
        ).status_code == 200
        assert client.put(
            f"/api/projects/{pid}/apps/daily/access/outputs",
            json={"reads": ["daily_spend"]},
            headers=_h("owner"),
        ).status_code == 200

        policy = {
            "identity": "email",
            "roles": {
                "employee": {
                    "outputs": {
                        "daily_spend": {
                            "mode": "row_filter",
                            "column": "email",
                            "entitlement": {
                                "node": "email_ent",
                                "reader_column": "reader_email",
                                "target_column": "allowed_email",
                            },
                            "require_mapping": True,
                        }
                    }
                },
                "analyst": {
                    "outputs": {
                        "daily_spend": {
                            "mode": "aggregate",
                            "group_by": ["dept"],
                            "metrics": [{"name": "total", "op": "sum", "column": "amount"}],
                        }
                    }
                },
                "app_admin": {
                    "outputs": {
                        "daily_spend": {"mode": "all"},
                    }
                },
            },
        }
        r_pol = client.put(f"/api/projects/{pid}/apps/daily/access/policy", json=policy, headers=_h("owner"))
        assert r_pol.status_code == 200 and r_pol.json()["policy_version"] == 1

        g_a = client.post(
            f"/api/projects/{pid}/apps/daily/access/grants",
            json={"kind": "user", "user": uids["emp_a"], "role": "employee"},
            headers=_h("owner"),
        ).json()["grant"]["id"]
        assert client.post(
            f"/api/projects/{pid}/apps/daily/access/grants",
            json={"kind": "user", "user": uids["emp_b"], "role": "employee"},
            headers=_h("owner"),
        ).status_code == 201
        assert client.post(
            f"/api/projects/{pid}/apps/daily/access/grants",
            json={"kind": "user", "user": uids["analyst"], "role": "analyst"},
            headers=_h("owner"),
        ).status_code == 201
        assert client.post(
            f"/api/projects/{pid}/apps/daily/access/grants",
            json={"kind": "user", "user": no_email_uid, "role": "employee"},
            headers=_h("owner"),
        ).status_code == 201

        # Case-insensitive email matching works for emp_a, and ?partitions= narrows only!
        r_all = client.get(f"/p/{pid}/api/views/daily/data/daily_spend", headers=_h("emp_a"))
        assert r_all.status_code == 200 and r_all.json()["total"] == 2
        r_part = client.get(
            f"/p/{pid}/api/views/daily/data/daily_spend",
            params={"partitions": "2026-03-01..2026-03-01"},
            headers=_h("emp_a"),
        )
        assert r_part.status_code == 200 and r_part.json()["total"] == 1
        assert r_part.json()["rows"] == [["2026-03-01", "emp_a@example.com", "Eng", 10]]

        # require_mapping=True denies unmapped emp_b with 403!
        assert client.get(f"/p/{pid}/api/views/daily/data/daily_spend", headers=_h("emp_b")).status_code == 403

        # Missing required email identity fails closed (403)!
        assert client.get(
            f"/p/{pid}/api/views/daily/data/daily_spend",
            headers={"X-Forwarded-User": "no_email_u"},
        ).status_code == 403

        # Partition slicing on aggregate-only output when partition col 'day' is not in group_by -> 403!
        assert client.get(
            f"/p/{pid}/api/views/daily/data/daily_spend",
            params={"partitions": "2026-03-01..2026-03-01"},
            headers=_h("analyst"),
        ).status_code == 403
        # Without partition slicing, analyst sees safe org-wide dept totals.
        r_an = client.get(f"/p/{pid}/api/views/daily/data/daily_spend", headers=_h("analyst"))
        assert r_an.status_code == 200 and r_an.json()["total"] == 2

        # PATCH grant role promotes emp_a -> app_admin (now sees all 4 rows) and immediately changes ETag!
        etag_before = r_all.headers["etag"]
        r_promote = client.patch(
            f"/api/projects/{pid}/apps/daily/access/grants/{g_a}",
            json={"role": "app_admin"},
            headers=_h("owner"),
        )
        assert r_promote.status_code == 200
        r_promoted_read = client.get(
            f"/p/{pid}/api/views/daily/data/daily_spend",
            headers={**_h("emp_a"), "If-None-Match": etag_before},
        )
        assert r_promoted_read.status_code == 200
        assert r_promoted_read.json()["total"] == 4
        assert r_promoted_read.headers["etag"] != etag_before

        # Policy update bumps policy_version to 2 and immediately invalidates ETag!
        etag_v1 = r_promoted_read.headers["etag"]
        policy["roles"]["app_admin"]["outputs"]["daily_spend"] = {"mode": "all", "deny_columns": ["email"]}
        r_pol2 = client.put(f"/api/projects/{pid}/apps/daily/access/policy", json=policy, headers=_h("owner"))
        assert r_pol2.status_code == 200 and r_pol2.json()["policy_version"] == 2
        r_v2 = client.get(
            f"/p/{pid}/api/views/daily/data/daily_spend",
            headers={**_h("emp_a"), "If-None-Match": etag_v1},
        )
        assert r_v2.status_code == 200
        assert "email" not in [c["name"] for c in r_v2.json()["columns"]]
        assert r_v2.headers["etag"] != etag_v1

