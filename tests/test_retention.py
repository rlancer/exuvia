"""Tests for superseded output retention and expiration (#742)."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from exuvia.pushing import encode
from exuvia.server import create_app, create_hub_app


def _write_node(root: Path, name: str, code: str) -> None:
    (root / "nodes").mkdir(parents=True, exist_ok=True)
    (root / "nodes" / f"{name}.py").write_text(code, encoding="utf-8")


def _wait_idle(client: TestClient, prefix: str = "/api", headers: dict[str, str] | None = None) -> None:
    deadline = time.time() + 10.0
    while time.time() < deadline:
        r = client.get(f"{prefix}/project", headers=headers or {})
        if r.status_code == 200:
            nodes = r.json().get("nodes", [])
            if all(n.get("state") not in ("queued", "running") for n in nodes):
                return
        time.sleep(0.05)


def test_retention_preview_apply_and_410_expired(tmp_path: Path) -> None:
    _write_node(
        tmp_path,
        "feed",
        '''import exuvia

@exuvia.node(push=True)
def feed():
    ...
''',
    )

    app = create_app(tmp_path)
    with TestClient(app) as client:
        # 1. Push v1 (contains sensitive value), then v2 (corrected value)
        v1, _ = encode(pd.DataFrame([{"id": 1, "secret_val": "SENSITIVE_OLD_VALUE"}]))
        v2, _ = encode(pd.DataFrame([{"id": 1, "secret_val": "CORRECTED_NEW_VALUE"}]))
        r1 = client.post("/api/nodes/feed/push", content=v1, headers={"Content-Type": "application/vnd.apache.parquet"})
        assert r1.status_code == 200
        run1 = r1.json()["run"]
        aid1 = run1["artifact_id"]
        r2 = client.post("/api/nodes/feed/push", content=v2, headers={"Content-Type": "application/vnd.apache.parquet"})
        assert r2.status_code == 200
        run2 = r2.json()["run"]
        aid2 = run2["artifact_id"]
        assert aid1 != aid2

        # Default policy keeps everything (existing behavior preserved)
        p_def = client.post("/api/storage/retention/preview", json={})
        assert p_def.status_code == 200
        assert p_def.json()["summary"]["expiring_runs"] == 0

        # Historical v1 is readable before expiration
        assert client.get(f"/api/nodes/feed/data?run_id={run1['id']}").status_code == 200
        assert client.get(f"/api/artifacts/feed/{aid1}.parquet").status_code == 200
        art1_path = tmp_path / ".exuvia" / "artifacts" / "feed" / f"{aid1}.parquet"
        art2_path = tmp_path / ".exuvia" / "artifacts" / "feed" / f"{aid2}.parquet"
        assert art1_path.is_file()
        assert art2_path.is_file()

        # Preview keep_versions=1 on feed
        prev = client.post(
            "/api/storage/retention/preview",
            json={"node": "feed", "policy": {"keep_versions": 1}},
        )
        assert prev.status_code == 200, prev.text
        pb = prev.json()
        assert pb["summary"]["expiring_runs"] == 1
        assert pb["expiring_runs"][0]["run_id"] == run1["id"]
        assert pb["summary"]["reclaimable_local_files"] == 1
        assert pb["summary"]["protected_current"] == 1
        assert pb["retained_references"]["current_outputs"][0]["run_id"] == run2["id"]
        assert "backups" in pb["limits"].lower() or "exports" in pb["limits"].lower()

        # Save policy & apply retention
        put = client.put("/api/storage/retention", json={"default": None, "nodes": {"feed": {"keep_versions": 1}}})
        assert put.status_code == 200
        ap = client.post("/api/storage/retention/apply", json={"node": "feed"})
        assert ap.status_code == 200, ap.text
        ab = ap.json()
        assert ab["expired_runs"] == 1
        assert ab["reclaimed_local"] == 1
        assert ab["reclaimed_bytes"] > 0

        # Reclaimed local artifact is gone; current artifact stays intact and readable
        assert not art1_path.exists()
        assert art2_path.is_file()
        cur = client.get("/api/nodes/feed/data")
        assert cur.status_code == 200
        assert cur.json()["rows"] == [[1, "CORRECTED_NEW_VALUE"]]

        # Historical reads & downloads report 410 Gone (expired)
        for url in (
            f"/api/nodes/feed/data?run_id={run1['id']}",
            f"/api/nodes/feed/export?run_id={run1['id']}&format=csv",
            f"/api/nodes/feed/stats?run_id={run1['id']}",
            f"/api/artifacts/feed/{aid1}.parquet",
        ):
            rr = client.get(url)
            assert rr.status_code == 410, (url, rr.status_code, rr.text)
            assert "expired" in rr.json()["detail"].lower()

        # Audit record exists and does NOT retain expired payload values
        ret_info = client.get("/api/storage/retention").json()
        assert len(ret_info["audits"]) == 1
        audit = ret_info["audits"][0]
        assert audit["expired_runs"] == 1
        assert audit["reclaimed_local"] == 1
        assert "SENSITIVE_OLD_VALUE" not in json.dumps(audit)


def test_retention_protects_shared_partitions_shared_artifacts_and_pinned_posts(tmp_path: Path) -> None:
    _write_node(
        tmp_path,
        "daily",
        '''import exuvia

@exuvia.node(push=True, partition_by="day", key="id", merge=True)
def daily():
    ...
''',
    )
    _write_node(
        tmp_path,
        "dedup",
        '''import exuvia

@exuvia.node(push=True)
def dedup():
    ...
''',
    )
    _write_node(
        tmp_path,
        "poster",
        '''import exuvia

@exuvia.node()
def poster(dedup):
    exuvia.post("Pinned snapshot of dedup")
    return {"n": len(dedup)}
''',
    )

    app = create_app(tmp_path)
    with TestClient(app) as client:
        # 1. Partitioned node: v1 writes day1 + day2; v2 updates ONLY day2 (day1 chunk is shared!)
        p1, _ = encode(pd.DataFrame([
            {"day": "2026-01-01", "id": 1, "v": 10},
            {"day": "2026-01-02", "id": 2, "v": 20},
        ]))
        p2, _ = encode(pd.DataFrame([
            {"day": "2026-01-02", "id": 2, "v": 21},
        ]))
        rp1 = client.post("/api/nodes/daily/push", content=p1, headers={"Content-Type": "application/vnd.apache.parquet"})
        assert rp1.status_code == 200
        run_p1 = rp1.json()["run"]["id"]
        rp2 = client.post("/api/nodes/daily/push", content=p2, headers={"Content-Type": "application/vnd.apache.parquet"})
        assert rp2.status_code == 200

        # Preview retention on daily: day1 chunk MUST be flagged as shared_partitions and NOT deleted!
        prev_daily = client.post(
            "/api/storage/retention/preview",
            json={"node": "daily", "policy": {"keep_versions": 1}},
        ).json()
        assert prev_daily["summary"]["expiring_runs"] == 1
        assert prev_daily["summary"]["protected_shared_partitions"] >= 1
        assert prev_daily["summary"]["reclaimable_local_files"] == 1  # only the superseded day2 chunk

        ap_daily = client.post(
            "/api/storage/retention/apply",
            json={"node": "daily", "policy": {"keep_versions": 1}},
        )
        assert ap_daily.status_code == 200
        assert ap_daily.json()["reclaimed_local"] == 1

        # Current daily output STILL has both day1 (shared chunk!) and updated day2
        cur_daily = client.get("/api/nodes/daily/data")
        assert cur_daily.status_code == 200
        assert sorted(cur_daily.json()["rows"]) == [["2026-01-01", 1, 10], ["2026-01-02", 2, 21]]
        # Expired historical run reports 410 Gone
        assert client.get(f"/api/nodes/daily/data?run_id={run_p1}").status_code == 410

        # 2. Content-addressed shared artifact: push A -> push B -> push A again!
        # Run 1 (A) is superseded by Run 3 (A), which shares the exact same file.
        dA, _ = encode(pd.DataFrame([{"k": "A"}]))
        dB, _ = encode(pd.DataFrame([{"k": "B"}]))
        ra1 = client.post("/api/nodes/dedup/push", content=dA, headers={"Content-Type": "application/vnd.apache.parquet"}).json()["run"]
        _wait_idle(client)
        rb = client.post("/api/nodes/dedup/push", content=dB, headers={"Content-Type": "application/vnd.apache.parquet"}).json()["run"]
        _wait_idle(client)
        ra3 = client.post("/api/nodes/dedup/push", content=dA, headers={"Content-Type": "application/vnd.apache.parquet"}).json()["run"]
        _wait_idle(client)
        assert ra1["artifact_id"] == ra3["artifact_id"]
        assert rb["artifact_id"] != ra3["artifact_id"]

        # Preview dedup keep_versions=1: A's file is shared_artifacts, only B's file is reclaimed
        prev_dedup = client.post(
            "/api/storage/retention/preview",
            json={"node": "dedup", "policy": {"keep_versions": 1}},
        ).json()
        assert prev_dedup["summary"]["expiring_runs"] == 2
        assert prev_dedup["summary"]["protected_shared_artifacts"] == 1
        assert prev_dedup["summary"]["reclaimable_local_files"] == 1

        ap_dedup = client.post(
            "/api/storage/retention/apply",
            json={"node": "dedup", "policy": {"keep_versions": 1}},
        )
        assert ap_dedup.status_code == 200
        assert ap_dedup.json()["reclaimed_local"] == 1

        # Current run ra3 (sharing artifact A) STILL works AND artifact download for A still works!
        assert client.get("/api/nodes/dedup/data").json()["rows"] == [["A"]]
        assert client.get(f"/api/artifacts/dedup/{ra3['artifact_id']}.parquet").status_code == 200
        # Superseded artifact B returns 410 Gone
        assert client.get(f"/api/artifacts/dedup/{rb['artifact_id']}.parquet").status_code == 410

        # 3. Timeline-pinned runs on `poster` are protected from expiration
        prev_poster = client.post(
            "/api/storage/retention/preview",
            json={"node": "poster", "policy": {"keep_versions": 1}},
        ).json()
        assert prev_poster["summary"]["protected_pinned_posts"] >= 1
        assert prev_poster["summary"]["expiring_runs"] == 0


def test_retention_owner_admin_rbac(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.delenv("EXUVIA_API_TOKEN", raising=False)
    app = create_hub_app(tmp_path)
    owner = {"X-Forwarded-User": "alice", "X-Forwarded-Email": "alice@example.com"}
    editor = {"X-Forwarded-User": "bob", "X-Forwarded-Email": "bob@example.com"}

    with TestClient(app) as client:
        assert client.get("/api/me", headers=owner).status_code == 200
        bob_uid = client.get("/api/me", headers=editor).json()["user"]["uid"]
        pid = client.post("/api/projects", json={"name": "ret"}, headers=owner).json()["id"]
        assert client.put(
            f"/api/projects/{pid}/sharing/people",
            json={"user": bob_uid, "role": "editor"},
            headers=owner,
        ).status_code == 200

        # Editor can view storage, sees can_manage_retention=False, and cannot modify/preview/apply retention
        st_ed = client.get(f"/p/{pid}/api/storage", headers=editor).json()
        assert st_ed["retention"]["can_manage"] is False
        assert client.put(
            f"/p/{pid}/api/storage/retention",
            json={"default": {"keep_versions": 1}, "nodes": {}},
            headers=editor,
        ).status_code == 403
        assert client.post(
            f"/p/{pid}/api/storage/retention/preview",
            json={"policy": {"keep_versions": 1}},
            headers=editor,
        ).status_code == 403
        assert client.post(
            f"/p/{pid}/api/storage/retention/apply",
            json={"policy": {"keep_versions": 1}},
            headers=editor,
        ).status_code == 403

        # Owner can manage, preview, and apply retention
        st_ow = client.get(f"/p/{pid}/api/storage", headers=owner).json()
        assert st_ow["retention"]["can_manage"] is True
        assert client.put(
            f"/p/{pid}/api/storage/retention",
            json={"default": {"keep_versions": 1}, "nodes": {}},
            headers=owner,
        ).status_code == 200
        assert client.post(f"/p/{pid}/api/storage/retention/preview", json={}, headers=owner).status_code == 200
        assert client.post(f"/p/{pid}/api/storage/retention/apply", json={}, headers=owner).status_code == 200
