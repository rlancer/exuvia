"""Tests for push-node enhancements:
- #740: Scoped data publisher permissions (users + automation tokens) and declared schema validation
- #741: Incremental key retraction on keyed merge push nodes
- #743: Opt-in atomic multi-node push batches
"""

from __future__ import annotations

import json
import threading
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


def _wait_idle(client: TestClient, prefix: str = "/api", headers: dict[str, str] | None = None, timeout: float = 10.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = client.get(f"{prefix}/project", headers=headers or {})
        if r.status_code == 200:
            raw_nodes = r.json().get("nodes", [])
            nodes = raw_nodes.values() if isinstance(raw_nodes, dict) else raw_nodes
            if all(n.get("state") not in ("queued", "running") for n in nodes):
                return
        time.sleep(0.05)


def _table_dicts(resp_json: dict) -> list[dict]:
    cols = [c["name"] if isinstance(c, dict) else c for c in resp_json.get("columns", [])]
    return [dict(zip(cols, row, strict=False)) for row in resp_json.get("rows", [])]


# ---------------------------------------------------------------------------
# #741: Incremental key retraction on keyed merge push nodes
# ---------------------------------------------------------------------------

def test_keyed_push_retraction_lifecycle(tmp_path: Path) -> None:
    _write_node(
        tmp_path,
        "events",
        '''import exuvia

@exuvia.node(push=True, partition_by="day", key="id", merge=True)
def events():
    ...
''',
    )
    _write_node(
        tmp_path,
        "summary",
        '''import exuvia

@exuvia.node()
def summary(events):
    return {"count": len(events), "ids": sorted(events["id"].tolist())}
''',
    )

    app = create_app(tmp_path)
    with TestClient(app) as client:
        # 1. Seed day1 (A, B) and day2 (C)
        df1 = pd.DataFrame([
            {"day": "2026-01-01", "id": 1, "val": "A"},
            {"day": "2026-01-01", "id": 2, "val": "B"},
            {"day": "2026-01-02", "id": 3, "val": "C"},
        ])
        raw, _ = encode(df1)
        r = client.post("/api/nodes/events/push", content=raw, headers={"Content-Type": "application/vnd.apache.parquet"})
        assert r.status_code == 200, r.text
        _wait_idle(client)
        assert client.get("/api/nodes/summary/data").json()["value"] == {"count": 3, "ids": [1, 2, 3]}

        # 2. Update A only; ordinary omission keeps B and C
        df_upd = pd.DataFrame([{"day": "2026-01-01", "id": 1, "val": "A2"}])
        raw_upd, _ = encode(df_upd)
        r = client.post("/api/nodes/events/push", content=raw_upd, headers={"Content-Type": "application/vnd.apache.parquet"})
        assert r.status_code == 200
        _wait_idle(client)
        rows = _table_dicts(client.get("/api/nodes/events/data").json())
        assert sorted((row["day"], row["id"], row["val"]) for row in rows) == [
            ("2026-01-01", 1, "A2"),
            ("2026-01-01", 2, "B"),
            ("2026-01-02", 3, "C"),
        ]

        # 3. Retract B explicitly -> B removed, A2 & C untouched, downstream cascades once, receipt recorded
        runs_before = len(client.get("/api/nodes/summary/runs").json())
        r = client.post(
            "/api/nodes/events/retract",
            json={"keys": [{"day": "2026-01-01", "id": 2}], "note": "withdraw B"},
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["cascade"] == ["summary"]
        receipt = body["receipt"]
        assert receipt["node"] == "events"
        assert receipt["run_id"] == body["run"]["id"]
        assert receipt["retracted_keys_requested"] == 1
        assert receipt["retracted_rows"] == 1
        assert receipt["total_rows"] == 2
        assert receipt["changed"] is True
        assert receipt["submitted_at"] > 0
        _wait_idle(client)
        assert len(client.get("/api/nodes/summary/runs").json()) == runs_before + 1
        assert client.get("/api/nodes/summary/data").json()["value"] == {"count": 2, "ids": [1, 3]}

        # 4. Replay the same withdrawal -> safe no-op, no downstream cascade
        runs_after_retract = len(client.get("/api/nodes/summary/runs").json())
        r = client.post("/api/nodes/events/retract", json={"keys": [{"day": "2026-01-01", "id": 2}]})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["cascade"] == []
        assert body["receipt"]["retracted_rows"] == 0
        assert body["receipt"]["changed"] is False
        assert len(client.get("/api/nodes/summary/runs").json()) == runs_after_retract

        # 5. Invalid keys rejected BEFORE applying any changes (missing col, null, wrong type, unknown col)
        for bad in (
            [{"id": 1}],  # missing partition_by
            [{"day": "2026-01-01"}],  # missing key
            [{"day": "2026-01-01", "id": None}],  # null
            [{"day": "2026-01-01", "id": "not-an-int"}],  # bad type
            [{"day": "2026-01-01", "id": 1, "extra": "x"}],  # unexpected column
        ):
            rb = client.post("/api/nodes/events/retract", json={"keys": bad})
            assert rb.status_code == 422, (bad, rb.status_code, rb.text)
        # Verify dataset untouched
        assert client.get("/api/nodes/summary/data").json()["value"] == {"count": 2, "ids": [1, 3]}

        # 6. Combined update + withdrawal in one push (update C -> C2, retract last row A2 from 2026-01-01)
        df_comb = pd.DataFrame([{"day": "2026-01-02", "id": 3, "val": "C2"}])
        raw_comb, _ = encode(df_comb)
        runs_pre_comb = len(client.get("/api/nodes/summary/runs").json())
        r = client.post(
            "/api/nodes/events/push",
            params={"retract": json.dumps([{"day": "2026-01-01", "id": 1}])},
            content=raw_comb,
            headers={"Content-Type": "application/vnd.apache.parquet"},
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["cascade"] == ["summary"]
        assert body["receipt"]["retracted_rows"] == 1
        assert body["receipt"]["removed_partitions"] == ["2026-01-01"]
        assert body["receipt"]["total_rows"] == 1
        _wait_idle(client)
        assert len(client.get("/api/nodes/summary/runs").json()) == runs_pre_comb + 1
        rows = _table_dicts(client.get("/api/nodes/events/data").json())
        assert [(row["day"], row["id"], row["val"]) for row in rows] == [("2026-01-02", 3, "C2")]
        parts = client.get("/api/nodes/events/partitions").json()["partitions"]
        assert [p["value"] for p in parts] == ["2026-01-02"]

        # 7. Conflict: updating and retracting the same key in one push fails cleanly
        r_conf = client.post(
            "/api/nodes/events/push",
            params={"retract": json.dumps([{"day": "2026-01-02", "id": 3}])},
            content=raw_comb,
            headers={"Content-Type": "application/vnd.apache.parquet"},
        )
        assert r_conf.status_code == 422

        # 8. Retract the final remaining row in the entire table
        r_last = client.post("/api/nodes/events/retract", json={"keys": [{"day": "2026-01-02", "id": 3}]})
        assert r_last.status_code == 200, r_last.text
        assert r_last.json()["receipt"]["removed_partitions"] == ["2026-01-02"]
        assert r_last.json()["receipt"]["total_rows"] == 0
        _wait_idle(client)
        assert client.get("/api/nodes/events/data").json()["rows"] == []

        # 9. Correcting a mistaken withdrawal: push the record back
        r_fix = client.post("/api/nodes/events/push", content=raw_comb, headers={"Content-Type": "application/vnd.apache.parquet"})
        assert r_fix.status_code == 200
        _wait_idle(client)
        assert len(client.get("/api/nodes/events/data").json()["rows"]) == 1


# ---------------------------------------------------------------------------
# #743: Opt-in atomic multi-node push batches
# ---------------------------------------------------------------------------

def test_atomic_multi_node_push_batch(tmp_path: Path) -> None:
    _write_node(
        tmp_path,
        "categories",
        '''import exuvia

@exuvia.node(push=True, schema={"cat_id": "int", "batch_id": "int"})
def categories():
    ...
''',
    )
    _write_node(
        tmp_path,
        "events",
        '''import exuvia

@exuvia.node(push=True, schema={"event_id": "int", "cat_id": "int", "batch_id": "int"})
def events():
    ...
''',
    )
    _write_node(
        tmp_path,
        "joined",
        '''import exuvia

@exuvia.node()
def joined(categories, events):
    m = events.merge(categories, on="cat_id", suffixes=("_e", "_c"))
    return m[["event_id", "batch_id_e", "batch_id_c"]]
''',
    )

    app = create_app(tmp_path)
    with TestClient(app) as client:
        # 1. Seed batch_id=1 atomically
        cats_v1, _ = encode(pd.DataFrame([{"cat_id": 1, "batch_id": 1}]))
        evts_v1, _ = encode(pd.DataFrame([{"event_id": 10, "cat_id": 1, "batch_id": 1}]))
        b = client.post("/api/push-batches", json={"nodes": ["categories", "events"], "idempotency_key": "seed-1"}).json()
        bid = b["batch_id"]
        assert client.post(f"/api/push-batches/{bid}/nodes/categories", content=cats_v1,
                           headers={"Content-Type": "application/vnd.apache.parquet"}).status_code == 200
        assert client.post(f"/api/push-batches/{bid}/nodes/events", content=evts_v1,
                           headers={"Content-Type": "application/vnd.apache.parquet"}).status_code == 200
        c1 = client.post(f"/api/push-batches/{bid}/commit", json={"cascade": True})
        assert c1.status_code == 200, c1.text
        assert c1.json()["cascade"] == ["joined"]
        _wait_idle(client)

        def direct_join_batches() -> list[tuple[int, int]]:
            q = client.post("/api/query", json={
                "sql": "select e.batch_id as eb, c.batch_id as cb from events e join categories c on e.cat_id = c.cat_id"
            })
            assert q.status_code == 200, q.text
            return [(row["eb"], row["cb"]) for row in _table_dicts(q.json())]

        assert direct_join_batches() == [(1, 1)]

        # 2. Start batch_id=2, stage categories_v2, then check direct join DURING upload -> still (1, 1)!
        cats_v2, _ = encode(pd.DataFrame([{"cat_id": 1, "batch_id": 2}]))
        evts_v2, _ = encode(pd.DataFrame([{"event_id": 10, "cat_id": 1, "batch_id": 2}]))
        b2 = client.post("/api/push-batches", json={"nodes": ["categories", "events"], "idempotency_key": "snap-2"}).json()
        bid2 = b2["batch_id"]
        assert client.post(f"/api/push-batches/{bid2}/nodes/categories", content=cats_v2,
                           headers={"Content-Type": "application/vnd.apache.parquet"}).status_code == 200
        # Direct reader STILL sees consistent (1, 1)!
        assert direct_join_batches() == [(1, 1)]

        # 3. Simulate failed second upload (schema mismatch) -> abort leaves BOTH unchanged at (1, 1)
        bad_evts, _ = encode(pd.DataFrame([{"event_id": 10, "cat_id": 1, "batch_id": "bad-type"}]))
        bad_r = client.post(f"/api/push-batches/{bid2}/nodes/events", content=bad_evts,
                            headers={"Content-Type": "application/vnd.apache.parquet"})
        assert bad_r.status_code == 422
        assert direct_join_batches() == [(1, 1)]
        assert client.delete(f"/api/push-batches/{bid2}").status_code == 200
        assert direct_join_batches() == [(1, 1)]

        # 4. Retry cleanly with same idempotency_key -> commits both atomically and triggers ONE cascade
        runs_before = len(client.get("/api/nodes/joined/runs").json())
        b3 = client.post("/api/push-batches", json={"nodes": ["categories", "events"], "idempotency_key": "snap-2"}).json()
        bid3 = b3["batch_id"]
        assert client.post(f"/api/push-batches/{bid3}/nodes/categories", content=cats_v2,
                           headers={"Content-Type": "application/vnd.apache.parquet"}).status_code == 200
        assert client.post(f"/api/push-batches/{bid3}/nodes/events", content=evts_v2,
                           headers={"Content-Type": "application/vnd.apache.parquet"}).status_code == 200
        c3 = client.post(f"/api/push-batches/{bid3}/commit", json={"cascade": True})
        assert c3.status_code == 200, c3.text
        assert c3.json()["cascade"] == ["joined"]
        _wait_idle(client)
        assert direct_join_batches() == [(2, 2)]
        assert len(client.get("/api/nodes/joined/runs").json()) == runs_before + 1

        # 5. Retry after lost response (same idempotency_key OR repeating commit) -> safe idempotent replay, no extra cascade
        b_replay = client.post("/api/push-batches", json={"nodes": ["categories", "events"], "idempotency_key": "snap-2"}).json()
        assert b_replay["status"] == "committed"
        assert b_replay["already_committed"] is True
        assert b_replay["result"]["runs"]["categories"]["id"] == c3.json()["runs"]["categories"]["id"]
        c_replay = client.post(f"/api/push-batches/{bid3}/commit", json={"cascade": True}).json()
        assert c_replay["already_committed"] is True
        assert len(client.get("/api/nodes/joined/runs").json()) == runs_before + 1

        # 6. Concurrent publishers committing overlapping batches serialize cleanly without torn pairs
        def run_batch(batch_num: int) -> None:
            c_bytes, _ = encode(pd.DataFrame([{"cat_id": 1, "batch_id": batch_num}]))
            e_bytes, _ = encode(pd.DataFrame([{"event_id": 10, "cat_id": 1, "batch_id": batch_num}]))
            br = client.post("/api/push-batches", json={"nodes": ["categories", "events"]}).json()
            b_id = br["batch_id"]
            assert client.post(f"/api/push-batches/{b_id}/nodes/categories", content=c_bytes,
                               headers={"Content-Type": "application/vnd.apache.parquet"}).status_code == 200
            assert client.post(f"/api/push-batches/{b_id}/nodes/events", content=e_bytes,
                               headers={"Content-Type": "application/vnd.apache.parquet"}).status_code == 200
            cr = client.post(f"/api/push-batches/{b_id}/commit", json={"cascade": False})
            assert cr.status_code == 200, cr.text

        t1 = threading.Thread(target=run_batch, args=(10,))
        t2 = threading.Thread(target=run_batch, args=(20,))
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        final_pair = direct_join_batches()
        assert final_pair in ([(10, 10)], [(20, 20)]), f"torn snapshot observed: {final_pair}"


# ---------------------------------------------------------------------------
# #740: Scoped data publisher permissions (user + automation token) & schema validation
# ---------------------------------------------------------------------------

def test_scoped_data_publisher_permissions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.delenv("EXUVIA_API_TOKEN", raising=False)

    app = create_hub_app(tmp_path)
    owner = {"X-Forwarded-User": "alice", "X-Forwarded-Email": "alice@example.com"}
    pub_user = {"X-Forwarded-User": "bob", "X-Forwarded-Email": "bob@example.com"}
    outsider = {"X-Forwarded-User": "carol", "X-Forwarded-Email": "carol@example.com"}

    with TestClient(app) as client:
        # Sign everyone in once so users table knows them
        assert client.get("/api/me", headers=owner).status_code == 200
        bob_me = client.get("/api/me", headers=pub_user).json()["user"]
        assert client.get("/api/me", headers=outsider).status_code == 200

        # Owner creates private project with two push nodes (events with schema, categories) and downstream node
        p = client.post("/api/projects", json={"name": "feeds"}, headers=owner).json()
        pid = p["id"]
        assert client.patch(f"/api/projects/{pid}/sharing", json={"general": "private"}, headers=owner).status_code == 200
        assert client.put(
            f"/p/{pid}/api/nodes/events",
            json={
                "source": (
                    'import exuvia\n\n'
                    '@exuvia.node(push=True, schema={"id": "int", "amount": "float"})\n'
                    'def events():\n    ...\n'
                )
            },
            headers=owner,
        ).status_code == 200
        assert client.put(
            f"/p/{pid}/api/nodes/categories",
            json={"source": "import exuvia\n\n@exuvia.node(push=True)\ndef categories():\n    ...\n"},
            headers=owner,
        ).status_code == 200
        assert client.put(
            f"/p/{pid}/api/nodes/totals",
            json={"source": "import exuvia\n\n@exuvia.node()\ndef totals(events):\n    return {'sum': float(events['amount'].sum())}\n"},
            headers=owner,
        ).status_code == 200

        valid_pq, _ = encode(pd.DataFrame([{"id": 1, "amount": 12.5}]))
        bad_schema_pq, _ = encode(pd.DataFrame([{"id": "not-int", "amount": 12.5}]))
        cat_pq, _ = encode(pd.DataFrame([{"cat": "books"}]))

        # Non-owner cannot create publisher grants
        assert client.post(
            f"/api/projects/{pid}/publishers",
            json={"kind": "token", "name": "etl", "nodes": ["events"]},
            headers=pub_user,
        ).status_code == 403

        # 1. Automation identity (exp_... token) scoped ONLY to `events`
        tok_resp = client.post(
            f"/api/projects/{pid}/publishers",
            json={"kind": "token", "name": "nightly-etl", "nodes": ["events"]},
            headers=owner,
        )
        assert tok_resp.status_code == 201, tok_resp.text
        tok_data = tok_resp.json()
        token = tok_data["token"]
        assert token.startswith("exp_")
        tok_hdrs = {"Authorization": f"Bearer {token}"}

        # Permitted upload succeeds, triggers downstream cascade, returns receipt
        r_ok = client.post(
            f"/p/{pid}/api/nodes/events/push",
            content=valid_pq,
            headers={**tok_hdrs, "Content-Type": "application/vnd.apache.parquet"},
        )
        assert r_ok.status_code == 200, r_ok.text
        body = r_ok.json()
        assert body["cascade"] == ["totals"]
        assert body["receipt"]["submitted_by"] == "publisher:nightly-etl"
        assert body["receipt"]["target"] == "events"
        assert body["receipt"]["run_id"] == body["run"]["id"]
        assert body["receipt"]["submitted_at"] > 0
        _wait_idle(client, prefix=f"/p/{pid}/api", headers=owner)
        assert client.get(f"/p/{pid}/api/nodes/totals/data", headers=owner).json()["value"] == {"sum": 12.5}

        # Invalid schema rejected (422) and previous output unchanged
        r_bad = client.post(
            f"/p/{pid}/api/nodes/events/push",
            content=bad_schema_pq,
            headers={**tok_hdrs, "Content-Type": "application/vnd.apache.parquet"},
        )
        assert r_bad.status_code == 422
        assert "schema" in r_bad.json()["detail"].lower()

        # Pushing to another unapproved node is denied (403)
        r_other = client.post(
            f"/p/{pid}/api/nodes/categories/push",
            content=cat_pq,
            headers={**tok_hdrs, "Content-Type": "application/vnd.apache.parquet"},
        )
        assert r_other.status_code == 403

        # Atomic batch containing an unauthorized target fails (403) before staging
        r_batch = client.post(
            f"/p/{pid}/api/push-batches",
            json={"nodes": ["events", "categories"]},
            headers=tok_hdrs,
        )
        assert r_batch.status_code == 403

        # Publishing token grants NO project reads, NO arbitrary runs, NO code edits
        assert client.get(f"/p/{pid}/api/project", headers=tok_hdrs).status_code == 403
        assert client.get(f"/p/{pid}/api/nodes/events/data", headers=tok_hdrs).status_code == 403
        assert client.post(f"/p/{pid}/api/nodes/totals/run", json={}, headers=tok_hdrs).status_code == 403
        assert client.post(f"/p/{pid}/api/run", json={}, headers=tok_hdrs).status_code == 403
        assert client.put(f"/p/{pid}/api/nodes/events", json={"source": "# hack"}, headers=tok_hdrs).status_code == 403
        assert client.get("/api/projects", headers=tok_hdrs).status_code == 403

        # Revoking token takes effect immediately (401)
        assert client.delete(f"/api/projects/{pid}/publishers/{tok_data['id']}", headers=owner).status_code == 200
        r_revoked = client.post(
            f"/p/{pid}/api/nodes/events/push",
            content=valid_pq,
            headers={**tok_hdrs, "Content-Type": "application/vnd.apache.parquet"},
        )
        assert r_revoked.status_code == 401

        # 2. User publisher grant (bob is NOT a project viewer/editor)
        user_grant = client.post(
            f"/api/projects/{pid}/publishers",
            json={"kind": "user", "user": bob_me["uid"], "nodes": ["events"]},
            headers=owner,
        )
        assert user_grant.status_code == 201, user_grant.text
        ug_id = user_grant.json()["id"]

        valid_pq2, _ = encode(pd.DataFrame([{"id": 2, "amount": 30.0}]))
        r_bob_ok = client.post(
            f"/p/{pid}/api/nodes/events/push",
            content=valid_pq2,
            headers={**pub_user, "Content-Type": "application/vnd.apache.parquet"},
        )
        assert r_bob_ok.status_code == 200, r_bob_ok.text
        assert r_bob_ok.json()["receipt"]["submitted_by"] == "bob"
        assert r_bob_ok.json()["receipt"]["submitted_by_user"] == bob_me["uid"]
        # Bob still cannot push categories, read project, run totals, or edit code
        assert client.post(
            f"/p/{pid}/api/nodes/categories/push",
            content=cat_pq,
            headers={**pub_user, "Content-Type": "application/vnd.apache.parquet"},
        ).status_code == 403
        assert client.get(f"/p/{pid}/api/nodes/events/data", headers=pub_user).status_code == 403
        assert client.post(f"/p/{pid}/api/nodes/totals/run", json={}, headers=pub_user).status_code == 403
        assert client.put(f"/p/{pid}/api/nodes/events", json={"source": "# nope"}, headers=pub_user).status_code == 403
        assert client.post(
            f"/p/{pid}/api/push-batches",
            json={"nodes": ["events", "categories"]},
            headers=pub_user,
        ).status_code == 403

        # Revoke bob's grant -> immediate 403
        assert client.delete(f"/api/projects/{pid}/publishers/{ug_id}", headers=owner).status_code == 200
        assert client.post(
            f"/p/{pid}/api/nodes/events/push",
            content=valid_pq2,
            headers={**pub_user, "Content-Type": "application/vnd.apache.parquet"},
        ).status_code == 403

        # Carol has no access at all
        assert client.post(
            f"/p/{pid}/api/nodes/events/push",
            content=valid_pq2,
            headers={**outsider, "Content-Type": "application/vnd.apache.parquet"},
        ).status_code == 403


# ---------------------------------------------------------------------------
# #851: Dropping partitions on partitioned push nodes (HTTP, SDK, atomic batch)
# ---------------------------------------------------------------------------


def test_push_drop_partitions_http_and_sdk_and_batch(tmp_path: Path) -> None:
    import socket
    import uvicorn

    import exuvia

    _write_node(
        tmp_path,
        "chunks",
        '''import exuvia

@exuvia.node(push=True, partition_by="doc")
def chunks():
    ...
''',
    )
    _write_node(
        tmp_path,
        "plain_push",
        '''import exuvia

@exuvia.node(push=True)
def plain_push():
    ...
''',
    )
    _write_node(
        tmp_path,
        "index",
        '''import exuvia

@exuvia.node()
def index(chunks):
    if len(chunks) == 0:
        return {"docs": [], "count": 0}
    return {"docs": sorted(chunks["doc"].unique().tolist()), "count": len(chunks)}
''',
    )

    app = create_app(tmp_path)
    with TestClient(app) as client:
        # 1. Seed "a" and "b"
        raw, _ = encode(pd.DataFrame([
            {"doc": "a", "text": "a1"},
            {"doc": "a", "text": "a2"},
            {"doc": "b", "text": "b1"},
        ]))
        r = client.post("/api/nodes/chunks/push", content=raw, headers={"Content-Type": "application/vnd.apache.parquet"})
        assert r.status_code == 200, r.text
        _wait_idle(client)
        assert client.get("/api/nodes/index/data").json()["value"] == {"docs": ["a", "b"], "count": 3}

        # 2. HTTP POST /push?drop_partitions=["a"] with empty body removes "a" and cascades downstream
        runs_before = len(client.get("/api/nodes/index/runs").json())
        r_drop = client.post(
            "/api/nodes/chunks/push",
            params={"drop_partitions": json.dumps(["a"]), "note": "deleted a"},
            content=b"",
            headers={"Content-Type": "application/json"},
        )
        assert r_drop.status_code == 200, r_drop.text
        body = r_drop.json()
        assert body["cascade"] == ["index"]
        assert body["receipt"]["removed_partitions"] == ["a"]
        assert body["receipt"]["changed"] is True
        assert body["receipt"]["total_rows"] == 1
        _wait_idle(client)
        assert len(client.get("/api/nodes/index/runs").json()) == runs_before + 1
        assert client.get("/api/nodes/index/data").json()["value"] == {"docs": ["b"], "count": 1}

        # 3. Idempotent replay of already-absent partition -> no-op, no cascade
        runs_after = len(client.get("/api/nodes/index/runs").json())
        r_replay = client.post(
            "/api/nodes/chunks/push",
            params={"drop_partitions": json.dumps(["a"])},
            content=b"",
            headers={"Content-Type": "application/json"},
        )
        assert r_replay.status_code == 200, r_replay.text
        assert r_replay.json()["cascade"] == []
        assert r_replay.json()["receipt"]["changed"] is False
        assert r_replay.json()["receipt"]["removed_partitions"] == []
        assert len(client.get("/api/nodes/index/runs").json()) == runs_after

        # 4. Combined push data ("c") + drop_partitions (["b"]) in one push
        raw_c, _ = encode(pd.DataFrame([{"doc": "c", "text": "c1"}]))
        r_comb = client.post(
            "/api/nodes/chunks/push",
            params={"drop_partitions": json.dumps(["b"])},
            content=raw_c,
            headers={"Content-Type": "application/vnd.apache.parquet"},
        )
        assert r_comb.status_code == 200, r_comb.text
        assert r_comb.json()["receipt"]["changed_partitions"] == ["c"]
        assert r_comb.json()["receipt"]["removed_partitions"] == ["b"]
        _wait_idle(client)
        assert client.get("/api/nodes/index/data").json()["value"] == {"docs": ["c"], "count": 1}

        # 5. Conflict: both pushing rows for "c" and dropping "c" -> 422, data untouched
        r_conf = client.post(
            "/api/nodes/chunks/push",
            params={"drop_partitions": json.dumps(["c"])},
            content=raw_c,
            headers={"Content-Type": "application/vnd.apache.parquet"},
        )
        assert r_conf.status_code == 422, r_conf.text
        assert client.get("/api/nodes/index/data").json()["value"] == {"docs": ["c"], "count": 1}

        # 6. Reject drop_partitions on a non-partitioned push node (400)
        r_nonpart = client.post(
            "/api/nodes/plain_push/push",
            params={"drop_partitions": json.dumps(["a"])},
            content=b"",
            headers={"Content-Type": "application/json"},
        )
        assert r_nonpart.status_code == 400 and "not partitioned" in r_nonpart.text

        # 7. Atomic push batch supports staging drop_partitions with empty body
        b = client.post("/api/push-batches", json={"nodes": ["chunks"]}).json()
        bid = b["batch_id"]
        st = client.post(
            f"/api/push-batches/{bid}/nodes/chunks",
            params={"drop_partitions": json.dumps(["c"])},
            content=b"",
            headers={"Content-Type": "application/json"},
        )
        assert st.status_code == 200, st.text
        cm = client.post(f"/api/push-batches/{bid}/commit", json={"cascade": True})
        assert cm.status_code == 200, cm.text
        assert cm.json()["receipts"]["chunks"]["removed_partitions"] == ["c"]
        assert cm.json()["receipts"]["chunks"]["total_rows"] == 0
        _wait_idle(client)
        assert client.get("/api/nodes/index/data").json()["value"] == {"docs": [], "count": 0}

    # 8. SDK exuvia.push(url, "chunks", drop_partitions=...) against a live local server
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    srv_app = create_app(tmp_path)
    server = uvicorn.Server(uvicorn.Config(srv_app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        import httpx

        url = f"http://127.0.0.1:{port}"
        deadline = time.time() + 10.0
        while time.time() < deadline:
            try:
                if httpx.get(f"{url}/api/config", timeout=1.0).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.05)

        res1 = exuvia.push(
            url,
            "chunks",
            pd.DataFrame([{"doc": "x", "text": "x1"}, {"doc": "y", "text": "y1"}]),
            allow_http=True,
        )
        assert res1["receipt"]["changed"] is True

        res2 = exuvia.push(url, "chunks", drop_partitions=["x"], allow_http=True)
        assert res2["receipt"]["removed_partitions"] == ["x"]
        assert res2["receipt"]["total_rows"] == 1
        assert res2["receipt"]["changed"] is True

        parts = httpx.get(f"{url}/api/nodes/chunks/partitions", timeout=5.0).json()["partitions"]
        assert [p["value"] for p in parts] == ["y"]
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)

