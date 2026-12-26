"""What a project keeps in S3 and on disk (storage.py, GET /api/storage,
POST /api/storage/verify) (#566)."""

from __future__ import annotations

import json
import textwrap
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from exuvia import artifacts, partitioned as partitions, storage
from exuvia.artifacts import S3Store, set_artifact_store
from exuvia.db import close_shared
from exuvia.server import create_app, create_hub_app

from links import link_folder
from test_artifacts import FakeS3


def write(root: Path, rel: str, body: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")


def test_outputs_by_node_parquet_and_compaction_local_only(tmp_path, monkeypatch):
    monkeypatch.setattr(partitions, "COMPACT_AFTER", 3)
    (tmp_path / "exuvia.json").write_text(
        json.dumps({"params": {"as_of": {"type": "date", "default": "2026-03-02"}}}), encoding="utf-8"
    )
    write(tmp_path, "nodes/px.py", '''
        import os
        import duckdb
        import exuvia

        @exuvia.node()
        def px():
            n = int(open("n.txt").read()) if os.path.exists("n.txt") else 3
            return duckdb.sql(f"select i as v from range({n}) t(i)")
    ''')
    write(tmp_path, "nodes/meta.py", '''
        import exuvia

        @exuvia.node()
        def meta():
            return {"ok": True}
    ''')
    write(tmp_path, "nodes/daily.py", '''
        import duckdb
        import exuvia

        @exuvia.node(params=["as_of"], partition_by="date")
        def daily():
            day = exuvia.param("as_of")
            return duckdb.sql(f"select '{day}' as date, 1 as x")
    ''')
    with TestClient(create_app(tmp_path)) as client:
        empty = client.get("/api/storage").json()
        assert empty["primary_store"] == "local"
        assert empty["outputs"]["files"] == 0 and empty["code"]["files"] >= 4
        assert {n["name"] for n in empty["nodes"]} == {"px", "meta", "daily"}
        assert empty["remote"]["configured"] is False
        assert empty["remote"]["prefix_uri"] is None and empty["remote"]["can_verify"] is False

        for node in ("px", "meta"):
            assert client.post(f"/api/nodes/{node}/run", json={"wait": 60}).json()["ok"]
        # A second output of px: the first is kept, no longer current.
        (tmp_path / "n.txt").write_text("1000", encoding="utf-8")
        assert client.post("/api/nodes/px/run", json={"wait": 60}).json()["ok"]
        for d in range(2, 8):
            got = client.post(
                "/api/nodes/daily/run", json={"wait": 60, "params": {"as_of": f"2026-03-{d:02d}"}, "force": True}
            ).json()
            assert got["ok"], got

        s = client.get("/api/storage").json()
        assert s["primary_store"] == "local"
        nodes = {n["name"]: n for n in s["nodes"]}
        px = nodes["px"]
        assert px["files"] == 2 and px["current_files"] == 1 and px["runs"] == 2
        assert px["rows"] == 1000 and 0 < px["current_bytes"] < px["bytes"]
        assert px["local_only_files"] == 2 and px["prefix_uri"] is None
        assert nodes["meta"]["kinds"] == {"json": 1} and nodes["meta"]["rows"] == 0

        assert s["parquet"]["files"] == s["outputs"]["by_kind"]["parquet"]["files"] >= 3
        assert s["parquet"]["uncompressed_bytes"] > 0 and 0 < s["parquet"]["compressed_bytes"] < s["parquet"]["bytes"]
        assert px["compressed_bytes"] > 0
        assert [c["codec"] for c in s["parquet"]["codecs"]] == ["ZSTD"]

        [daily] = s["partitioned"]
        assert daily["node"] == "daily" and daily["partitions"] == 6 and daily["periods"] == 1
        assert daily["limit"] == 1 + 3 == s["compact_after"] + 1
        assert daily["files"] <= daily["limit"] and daily["merged_files"] >= 1
        assert daily["superseded_files"] >= 1
        assert len(daily["chunk_files"]) == daily["files"]
        assert nodes["daily"]["partitioned"] and nodes["daily"]["current_files"] == daily["files"]

        keys = {p["key"]: p for p in s["state"]}
        assert keys["artifacts"]["bytes"] == s["outputs"]["bytes"]
        assert s["database"]["kind"] == "sqlite" and s["database"]["in_project"]
        assert s["database"]["bytes"] == keys["exuvia.db"]["bytes"] > 0
        assert s["database"]["rows"]["runs"] == 9
        assert s["uploads"]["local_only"] == s["outputs"]["files"]
        assert s["uploads"]["uploaded"] == 0 and s["uploads"]["failed"] == 0
        assert s["remote"]["configured"] is False
        assert s["local_cache"]["grace_seconds"] is None
        assert s["remote"]["uploaded"] == 0 and s["remote"]["missing"] == 0


def test_s3_storage_cached_evicted_failed_and_verify(tmp_path, monkeypatch):
    fake = FakeS3()
    proj = tmp_path / "demo"
    proj.mkdir()
    monkeypatch.setenv("EXUVIA_ARTIFACT_STORE", "s3://outputs/prod")
    set_artifact_store(
        S3Store("outputs", "prod", endpoint="http://s3.test", access_key="key", secret_key="secret", transport=fake.transport())
    )
    write(proj, "nodes/px.py", '''
        import os
        import duckdb
        import exuvia

        @exuvia.node()
        def px():
            n = int(open("n.txt").read()) if os.path.exists("n.txt") else 5
            return duckdb.sql(f"select i as v from range({n}) t(i)")
    ''')
    write(proj, "nodes/bad.py", '''
        import duckdb
        import exuvia

        @exuvia.node()
        def bad():
            return duckdb.sql("select * from (values (1), (2)) t(x)")
    ''')
    try:
        with TestClient(create_app(proj)) as client:
            # Run px twice (current + earlier run), both uploaded and cached locally.
            assert client.post("/api/nodes/px/run", json={"wait": 60}).json()["ok"]
            (proj / "n.txt").write_text("50", encoding="utf-8")
            assert client.post("/api/nodes/px/run", json={"wait": 60, "force": True}).json()["ok"]

            # 1) All files cached: durable totals separated from local cache; no S3 HEAD scan on page load.
            fake.calls.clear()
            s1 = client.get("/api/storage").json()
            assert not any(c.startswith(("HEAD", "GET")) for c in fake.calls)
            assert s1["primary_store"] == "s3"
            assert s1["remote"]["prefix_uri"] == "s3://outputs/prod/demo/"
            assert s1["remote"]["can_verify"] is True
            assert s1["remote"]["durable"]["files"] == 2
            assert s1["remote"]["durable"]["current_files"] == 1
            assert s1["remote"]["durable"]["earlier_files"] == 1
            assert s1["remote"]["durable"]["bytes_complete"] is True
            durable_before = s1["remote"]["durable"]["bytes"]
            assert durable_before > 0
            assert s1["local_cache"]["bytes"] == durable_before
            assert s1["local_cache"]["evictable_bytes"] == durable_before
            assert s1["local_cache"]["grace_seconds"] == artifacts.CACHE_GRACE_S
            # Other local files excludes artifacts so nothing is double-counted.
            assert all(p["key"] != "artifacts" for p in s1["other_local"])
            px1 = next(n for n in s1["nodes"] if n["name"] == "px")
            assert px1["prefix_uri"] == "s3://outputs/prod/demo/px/"
            assert len(px1["objects"]) == 2
            assert all(o["uri"].startswith("s3://outputs/prod/demo/px/") for o in px1["objects"])
            assert [o["current"] for o in px1["objects"]] == [True, False]
            assert px1["objects"][0]["finished_at"] > px1["objects"][1]["finished_at"] > 0

            # 2) Evict the entire local output cache: local_cache drops to 0, durable totals STAY UNCHANGED!
            for p in (proj / ".exuvia" / "artifacts" / "px").glob("*.parquet"):
                p.unlink()
            s2 = client.get("/api/storage").json()
            assert s2["local_cache"]["bytes"] == 0 and s2["local_cache"]["files"] == 0
            assert s2["remote"]["durable"]["bytes"] == durable_before
            assert s2["remote"]["durable"]["files"] == 2
            px2 = next(n for n in s2["nodes"] if n["name"] == "px")
            assert px2["durable_bytes"] == durable_before and px2["local_bytes"] == 0

            # 3) Legacy uploaded record with unknown remote byte size shows bytes=None / bytes_complete=False.
            ws = client.app.state.ws
            ws.store._q("update stored_artifacts set bytes = null")
            s_unk = client.get("/api/storage").json()
            assert s_unk["remote"]["durable"]["bytes"] is None
            assert s_unk["remote"]["durable"]["bytes_complete"] is False
            assert s_unk["remote"]["durable"]["unknown_files"] == 2

            # 4) Explicit Verify S3: checks HEAD metadata, never claims checksum verified, backfills sizes.
            v_ok = client.post("/api/storage/verify").json()
            assert v_ok["status"] == "ok" and v_ok["scope"] == "metadata"
            assert v_ok["present"] == 2 and v_ok["missing"] == 0 and v_ok["bytes"] == durable_before
            assert "checksum" in v_ok["description"].lower() and "not" in v_ok["description"].lower()
            # Backfilled sizes now show again without local files.
            assert client.get("/api/storage").json()["remote"]["durable"]["bytes"] == durable_before

            # 5) Missing remote object: delete one object in S3 and re-verify.
            victim = sorted(fake.objects)[0]
            del fake.objects[victim]
            v_miss = client.post("/api/storage/verify").json()
            assert v_miss["status"] == "missing" and v_miss["missing"] == 1 and v_miss["present"] == 1
            assert v_miss["items"][0]["status"] == "missing"

            # 6) Failed upload: surfaced in uploads.failed + attention, protected from cache eviction.
            fake.fail_puts = True
            assert client.post("/api/nodes/bad/run", json={"wait": 60}).json()["ok"]
            fake.fail_puts = False
            s_fail = client.get("/api/storage").json()
            assert s_fail["uploads"]["failed"] == 1
            assert s_fail["uploads"]["local_only"] == 1
            assert s_fail["local_cache"]["pinned_files"] == 1
            # What S3 doesn't have is not durable: the node rows add up to the totals above them (#846).
            rows = {n["name"]: n for n in s_fail["nodes"]}
            assert rows["bad"]["durable_files"] == rows["bad"]["durable_current_files"] == 0
            assert rows["bad"]["durable_bytes"] == 0 and rows["bad"]["local_bytes"] > 0
            assert rows["bad"]["rows"] == 2 and rows["bad"]["objects"][0]["status"] == "failed"
            for key in ("files", "bytes", "current_files", "current_bytes", "earlier_files", "earlier_bytes"):
                assert sum(n[f"durable_{key}"] for n in s_fail["nodes"]) == s_fail["remote"]["durable"][key], key
            assert any(a["node"] == "bad" and a["failed"] == 1 for a in s_fail["uploads"]["attention"])
            # Trimming cache to 0 bytes must NEVER evict the only local copy after a failed upload!
            bad_file = next((proj / ".exuvia" / "artifacts" / "bad").glob("*.parquet"))
            artifacts.trim_cache(proj, ws.store.stored_paths(), 0, now=1e12)
            assert bad_file.is_file()
    finally:
        set_artifact_store(None)
        artifacts._configured = None


def test_verify_s3_distinguishes_permission_denied_and_unavailable(tmp_path, monkeypatch):
    proj = tmp_path / "errproj"
    proj.mkdir()
    mode = {"code": 200}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT":
            return httpx.Response(200)
        if request.method == "HEAD":
            if mode["code"] == -1:
                raise httpx.ConnectError("connection refused")
            return httpx.Response(mode["code"])
        return httpx.Response(200)

    monkeypatch.setenv("EXUVIA_ARTIFACT_STORE", "s3://outputs/pre")
    set_artifact_store(
        S3Store("outputs", "pre", endpoint="http://s3.test", access_key="k", secret_key="s", transport=httpx.MockTransport(handler))
    )
    write(proj, "nodes/a.py", "import exuvia\n@exuvia.node()\ndef a():\n    return {'x': 1}\n")
    try:
        with TestClient(create_app(proj)) as client:
            assert client.post("/api/nodes/a/run", json={"wait": 60}).json()["ok"]

            mode["code"] = 403
            v_perm = client.post("/api/storage/verify").json()
            assert v_perm["status"] == "permission_denied" and v_perm["permission_errors"] == 1

            mode["code"] = 503
            v_503 = client.post("/api/storage/verify").json()
            assert v_503["status"] == "unavailable" and v_503["unavailable_errors"] == 1

            mode["code"] = -1
            v_net = client.post("/api/storage/verify").json()
            assert v_net["status"] == "unavailable" and v_net["unavailable_errors"] == 1
    finally:
        set_artifact_store(None)
        artifacts._configured = None


def test_storage_respects_permissions_share_links_and_uri_visibility(tmp_path, monkeypatch):
    fake = FakeS3()
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_ADMINS", "root")
    monkeypatch.setenv("EXUVIA_ARTIFACT_STORE", "s3://outputs/hub")
    set_artifact_store(
        S3Store("outputs", "hub", endpoint="http://s3.test", access_key="key", secret_key="secret", transport=fake.transport())
    )
    close_shared()

    alice = {"X-Forwarded-User": "alice", "X-Forwarded-Email": "alice@example.com"}
    bob = {"X-Forwarded-User": "bob", "X-Forwarded-Email": "bob@example.com"}
    root = {"X-Forwarded-User": "root", "X-Forwarded-Email": "root@example.com"}
    try:
        with TestClient(create_hub_app(tmp_path / "hub")) as client:
            for u in (alice, bob, root):
                client.get("/api/me", headers=u)
            assert client.post("/api/projects", json={"id": "p1", "access": "view"}, headers=alice).status_code == 200
            client.put("/p/p1/api/nodes/n", json={"source": "import exuvia\n@exuvia.node()\ndef n():\n    return {'a': 1}\n"}, headers=alice)
            assert client.post("/p/p1/api/nodes/n/run", json={"wait": 60}, headers=alice).json()["ok"]

            # Default EXUVIA_STORAGE_SHOW_URIS=project:
            # - Owner (alice): sees URIs and can verify.
            s_owner = client.get("/p/p1/api/storage", headers=alice).json()
            assert s_owner["remote"]["prefix_uri"] == "s3://outputs/hub/p1/"
            assert s_owner["remote"]["can_verify"] is True
            assert client.post("/p/p1/api/storage/verify", headers=alice).status_code == 200

            # - Viewer (bob): sees URIs by default, cannot verify (403 on POST).
            s_viewer = client.get("/p/p1/api/storage", headers=bob).json()
            assert s_viewer["remote"]["prefix_uri"] == "s3://outputs/hub/p1/"
            assert s_viewer["remote"]["can_verify"] is False
            assert client.post("/p/p1/api/storage/verify", headers=bob).status_code == 403

            # - Share link visitor: NEVER sees S3 URIs and cannot verify.
            link = client.post("/api/projects/p1/sharing/links", json={"name": "guest"}, headers=alice).json()
            guest = TestClient(client.app)
            assert guest.get(f"/s/{link['token']}", follow_redirects=False).status_code in (302, 303, 307)
            s_link = guest.get("/p/p1/api/storage").json()
            assert s_link["remote"]["prefix_uri"] is None and s_link["remote"]["show_uris"] is False
            assert s_link["remote"]["can_verify"] is False
            assert all(n["prefix_uri"] is None for n in s_link["nodes"])
            assert guest.post("/p/p1/api/storage/verify").status_code == 403

            # - Deployment visibility EXUVIA_STORAGE_SHOW_URIS=admin: hides from alice/bob, shows to root.
            monkeypatch.setenv("EXUVIA_STORAGE_SHOW_URIS", "admin")
            assert client.get("/p/p1/api/storage", headers=alice).json()["remote"]["prefix_uri"] is None
            assert client.get("/p/p1/api/storage", headers=root).json()["remote"]["prefix_uri"] == "s3://outputs/hub/p1/"

            # - EXUVIA_STORAGE_SHOW_URIS=off: hides from everyone including admin.
            monkeypatch.setenv("EXUVIA_STORAGE_SHOW_URIS", "off")
            assert client.get("/p/p1/api/storage", headers=root).json()["remote"]["prefix_uri"] is None
            # Verify S3 response also respects URI visibility and never leaks credentials or signed URLs.
            # (An admin verifies it with their admin access: on their own they may only view it.)
            assert client.post("/p/p1/api/storage/verify", headers=root).status_code == 403
            v_off = client.post("/p/p1/api/storage/verify", headers={**root, "X-Exuvia-Admin": "p1"}).json()
            raw = json.dumps(v_off)
            assert "secret" not in raw and "Signature=" not in raw
            assert all(it["uri"] is None for it in v_off["items"])
    finally:
        set_artifact_store(None)
        artifacts._configured = None
        close_shared()


def test_a_folder_link_is_not_counted(tmp_path):
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / "big.bin").write_bytes(b"x" * 1000)
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "kept.bin").write_bytes(b"x" * 10)
    link_folder(tmp_path / "p" / "leaks", tmp_path / "outside")
    assert storage._walk(tmp_path / "p")[:2] == (10, 1)


def test_multi_output_parts_counted_in_local_storage(tmp_path):
    """Multi-output parts under .exuvia/artifacts/<node>/parts/ are included in
    local cache size, durable local size, and Parquet stats."""
    proj = tmp_path / "multi"
    proj.mkdir()
    write(proj, "nodes/bundle.py", '''
        import exuvia

        @exuvia.node()
        def bundle():
            import pandas as pd
            return {
                "summary": {"ok": True, "n": 3},
                "detail": pd.DataFrame({"k": ["a", "b", "c"], "v": [1, 2, 3]}),
            }
    ''')
    with TestClient(create_app(proj)) as client:
        assert client.post("/api/nodes/bundle/run", json={"wait": 60}).json()["ok"]
        art_dir = proj / ".exuvia" / "artifacts" / "bundle"
        manifest = next(art_dir.glob("*.manifest.json"))
        part_files = list((art_dir / "parts").iterdir())
        assert len(part_files) == 2
        expected_bytes = manifest.stat().st_size + sum(p.stat().st_size for p in part_files)

        st = client.get("/api/storage").json()
        assert st["local_cache"]["files"] == 3
        assert st["local_cache"]["bytes"] == expected_bytes
        assert st["local_cache"]["pinned_files"] == 3
        assert st["local_cache"]["pinned_bytes"] == expected_bytes
        assert st["parquet"]["files"] == 1
        assert st["parquet"]["rows"] == 3
        node_row = next(n for n in st["nodes"] if n["name"] == "bundle")
        assert node_row["local_files"] == 3
        assert node_row["local_bytes"] == expected_bytes
        assert node_row["durable_bytes"] == expected_bytes


def test_single_project_app_closes_store_on_lifespan_exit():
    """Single-project app lifespan must close the SQLite store on exit so
    exuvia.db is not held open on Windows (#561)."""
    import sqlite3
    import tempfile

    import pytest

    with tempfile.TemporaryDirectory() as root:
        app = create_app(root)
        with TestClient(app) as client:
            assert client.get("/api/project").status_code == 200
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            app.state.ws.store.db.query("select 1")


