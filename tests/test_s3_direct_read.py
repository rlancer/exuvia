"""Direct S3 Parquet reads, bounded DuckDB pool reuse, small JSON single-GET
memory cache, and independent multi-output part fetching (#565)."""

from __future__ import annotations

import hashlib
import http.server
import json
import textwrap
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
from fastapi.testclient import TestClient

from exuvia import artifacts, dataapi, outputs
from exuvia.artifacts import S3Store, memory_cache, set_artifact_store
from exuvia.db import close_shared
from exuvia.server import create_app, create_hub_app


def write(root: Path, rel: str, body: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")


class LocalS3Server:
    """Real loopback HTTP server implementing the path-style S3 subset used by
    both Exuvia's httpx client and DuckDB's native httpfs extension."""

    def __init__(self, bucket: str = "outputs"):
        self.bucket = bucket
        self.objects: dict[str, bytes] = {}
        self.calls: list[tuple[str, str, str | None]] = []
        self.fail_status: int | None = None
        self.fail_puts = False
        self.corrupt_get = False
        self.lock = threading.Lock()
        server_ref = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _split(self) -> tuple[str, str, dict[str, list[str]]]:
                u = urlsplit(self.path)
                b, _, k = u.path.lstrip("/").partition("/")
                return b, unquote(k), parse_qs(u.query)

            def _send(self, code: int, body: bytes = b"", headers: dict[str, str] | None = None) -> None:
                self.send_response(code)
                hdrs = dict(headers or {})
                if not any(k.lower() == "content-length" for k in hdrs):
                    self.send_header("Content-Length", str(len(body)))
                for k, v in hdrs.items():
                    self.send_header(k, v)
                self.end_headers()
                if body and self.command != "HEAD":
                    self.wfile.write(body)

            def do_PUT(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                b, key, _ = self._split()
                assert b == server_ref.bucket
                with server_ref.lock:
                    server_ref.calls.append(("PUT", key, None))
                    if server_ref.fail_puts:
                        self._send(503, b"slow down")
                        return
                    server_ref.objects[key] = body
                self._send(200)

            def do_DELETE(self):
                b, key, _ = self._split()
                assert b == server_ref.bucket
                with server_ref.lock:
                    server_ref.calls.append(("DELETE", key, None))
                    server_ref.objects.pop(key, None)
                self._send(204)

            def _get_or_head(self, head: bool):
                b, key, query = self._split()
                assert b == server_ref.bucket
                rng = self.headers.get("Range")
                with server_ref.lock:
                    server_ref.calls.append(("HEAD" if head else "GET", key, rng))
                    if server_ref.fail_status is not None:
                        err_body = b"" if head else b"<Error><Code>ServiceUnavailable</Code></Error>"
                        self._send(server_ref.fail_status, err_body)
                        return
                    if not head and not key:
                        prefix = query.get("prefix", [""])[0]
                        items = "".join(
                            f"<Contents><Key>{k}</Key></Contents>"
                            for k in sorted(server_ref.objects)
                            if k.startswith(prefix)
                        )
                        xml = (
                            '<?xml version="1.0" encoding="UTF-8"?>'
                            '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                            f"{items}<IsTruncated>false</IsTruncated></ListBucketResult>"
                        ).encode()
                        self._send(200, xml, {"Content-Type": "application/xml"})
                        return
                    data = server_ref.objects.get(key)
                    corrupt = server_ref.corrupt_get
                if data is None:
                    self._send(404)
                    return
                if corrupt and not head and data:
                    data = bytes([data[0] ^ 1]) + data[1:]
                etag = f'"{hashlib.md5(data).hexdigest()}"'
                if head:
                    self._send(200, b"", {"Content-Length": str(len(data)), "ETag": etag})
                    return
                if rng and rng.startswith("bytes="):
                    s_s, e_s = rng.removeprefix("bytes=").split("-", 1)
                    start = int(s_s)
                    end = int(e_s) if e_s else len(data) - 1
                    end = min(end, len(data) - 1)
                    chunk = data[start : end + 1]
                    self._send(
                        206,
                        chunk,
                        {
                            "Content-Range": f"bytes {start}-{end}/{len(data)}",
                            "ETag": etag,
                        },
                    )
                    return
                self._send(200, data, {"ETag": etag})

            def do_HEAD(self):
                self._get_or_head(head=True)

            def do_GET(self):
                self._get_or_head(head=False)

        self._httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.endpoint = f"http://127.0.0.1:{self._httpd.server_address[1]}"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    def clear_calls(self) -> None:
        with self.lock:
            self.calls.clear()

    def snapshot_calls(self) -> list[tuple[str, str, str | None]]:
        with self.lock:
            return list(self.calls)

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


@pytest.fixture
def live_s3(monkeypatch):
    srv = LocalS3Server()
    monkeypatch.setenv("EXUVIA_ARTIFACT_STORE", "s3://outputs/direct-tests")
    monkeypatch.setenv("EXUVIA_S3_ENDPOINT", srv.endpoint)
    monkeypatch.setenv("EXUVIA_S3_REGION", "us-east-1")
    monkeypatch.setenv("EXUVIA_S3_ADDRESSING", "path")
    set_artifact_store(
        S3Store("outputs", "direct-tests", endpoint=srv.endpoint, region="us-east-1", access_key="k", secret_key="s")
    )
    outputs.outputs_pool().clear()
    outputs.reset_readers()
    memory_cache().clear()
    yield srv
    outputs.outputs_pool().clear()
    outputs.reset_readers()
    memory_cache().clear()
    set_artifact_store(None)
    artifacts._configured = None
    srv.close()


def test_direct_s3_parquet_read_reuses_duckdb_cache_and_reports_memory_separately(tmp_path, live_s3):
    proj = tmp_path / "weather"
    proj.mkdir()
    write(proj, "nodes/temps.py", '''
        import duckdb
        import exuvia

        @exuvia.node()
        def temps():
            return duckdb.sql(
                "select station, day, tmax::double as tmax from (values "
                "('A', '2026-01-01', 10.0), ('A', '2026-01-02', 12.5), "
                "('B', '2026-01-01', 20.0), ('B', '2026-01-02', 22.0)) t(station, day, tmax)"
            )
    ''')
    with TestClient(create_app(proj)) as client:
        assert client.post("/api/nodes/temps/run", json={"wait": 60}).json()["ok"]
        local_files = list((proj / ".exuvia" / "artifacts" / "temps").glob("*.parquet"))
        assert len(local_files) == 1
        local_parquet = local_files[0]

        # Evict the local copy completely so queries must read from S3 directly.
        local_parquet.unlink()
        assert not local_parquet.exists()
        live_s3.clear_calls()

        # First query: registers view and reads Parquet directly from S3, without staging locally.
        r1 = client.post("/api/query", json={"sql": "select sum(tmax) from temps where station = 'A'"}).json()
        assert r1["rows"] == [[22.5]]
        assert not local_parquet.exists()
        calls_after_first = live_s3.snapshot_calls()
        assert any(m == "GET" for m, _, _ in calls_after_first)

        # Second query with different SQL: reuses the bounded DuckDB DB & its file cache (0 new S3 calls!).
        live_s3.clear_calls()
        r2 = client.post("/api/query", json={"sql": "select station, avg(tmax) from temps group by 1 order by 1"}).json()
        assert r2["rows"] == [["A", 11.25], ["B", 21.0]]
        assert live_s3.snapshot_calls() == []
        assert not local_parquet.exists()

        # Concurrent readers share the pooled DB via fresh read-only cursors.
        def ask(st: str):
            return client.post("/api/query", json={"sql": f"select count(*) from temps where station = '{st}'"}).json()["rows"]

        with ThreadPoolExecutor(6) as pool:
            got = list(pool.map(ask, ["A", "B", "A", "B", "A", "B"]))
        assert got == [[[2]], [[2]], [[2]], [[2]], [[2]], [[2]]]
        assert live_s3.snapshot_calls() == []

        # Preview also reads directly from S3 without downloading a full local copy.
        prev = client.get("/api/nodes/temps/data").json()
        assert prev["kind"] == "table" and prev["total"] == 4
        assert not local_parquet.exists()

        # Storage page keeps in-memory DuckDB cache separate from local disk cache (0 B on disk).
        st = client.get("/api/storage").json()
        assert st["local_cache"]["bytes"] == 0
        assert st["remote"]["durable"]["bytes"] > 0
        assert st["memory_cache"]["direct_s3"] is True
        assert st["memory_cache"]["duckdb"]["remote_bytes"] > 0


def test_direct_s3_blocks_other_projects_unauthorized_views_and_secrets(tmp_path, live_s3, monkeypatch):
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_ADMINS", "root")
    monkeypatch.setattr(dataapi, "ACCESS_TTL", 0.0)
    close_shared()

    hub_root = tmp_path / "hub"
    alice = {"X-Forwarded-User": "alice", "X-Forwarded-Email": "alice@example.com"}
    bob = {"X-Forwarded-User": "bob", "X-Forwarded-Email": "bob@example.com"}
    try:
        with TestClient(create_hub_app(hub_root)) as client:
            for u in (alice, bob):
                client.get("/api/me", headers=u)
            assert client.post("/api/projects", json={"id": "alpha", "access": "view"}, headers=alice).status_code == 200
            assert client.post("/api/projects", json={"id": "beta", "access": "private"}, headers=bob).status_code == 200

            src_a = 'import duckdb, exuvia\n@exuvia.node()\ndef a():\n    return duckdb.sql("select * from (values (1), (2)) t(x)")\n'
            src_h = 'import duckdb, exuvia\n@exuvia.node()\ndef hidden():\n    return duckdb.sql("select 99 as secret")\n'
            client.put("/p/alpha/api/nodes/a", json={"source": src_a}, headers=alice)
            client.put("/p/alpha/api/nodes/hidden", json={"source": src_h}, headers=alice)
            client.put("/p/alpha/api/views/v1", json={"title": "V1", "reads": ["a"]}, headers=alice)
            client.put("/p/beta/api/nodes/b", json={"source": src_h.replace("def hidden", "def b")}, headers=bob)

            assert client.post("/p/alpha/api/nodes/a/run", json={"wait": 60}, headers=alice).json()["ok"]
            assert client.post("/p/alpha/api/nodes/hidden/run", json={"wait": 60}, headers=alice).json()["ok"]
            assert client.post("/p/beta/api/nodes/b/run", json={"wait": 60}, headers=bob).json()["ok"]

            # Evict all local files.
            for p in hub_root.rglob("*.parquet"):
                p.unlink()

            beta_key = next(k for k in live_s3.objects if "/beta/b/" in k)
            hidden_key = next(k for k in live_s3.objects if "/alpha/hidden/" in k)
            beta_uri = f"s3://outputs/{beta_key}"
            hidden_uri = f"s3://outputs/{hidden_key}"

            # View v1 can read `a` directly from S3, but NOT `hidden` (even by direct S3 URI) or `beta`!
            ok = client.post("/p/alpha/api/views/v1/query", json={"sql": "select sum(x) from a"}, headers=alice)
            assert ok.status_code == 200 and ok.json()["rows"] == [[3]]

            for forbidden in (
                f"select * from read_parquet('{beta_uri}')",
                f"select * from read_parquet('{hidden_uri}')",
                "select * from duckdb_secrets()",
                "select * from pg_catalog.duckdb_secrets()",
                'select * from "duckdb_secrets"()',
                "select * from which_secret('s3://outputs/x', 's3')",
                "select * from duckdb_external_file_cache()",
                "install httpfs",
                "drop view a",
                "select 1; select 2",
            ):
                bad = client.post("/p/alpha/api/views/v1/query", json={"sql": forbidden}, headers=alice)
                assert bad.status_code == 400, f"{forbidden} unexpectedly succeeded: {bad.text}"

            # Project query also blocks cross-project S3 URI and credential inspection.
            assert client.post(
                "/p/alpha/api/query", json={"sql": f"select * from read_parquet('{beta_uri}')"}, headers=alice
            ).status_code == 400
            assert client.post(
                "/p/alpha/api/query", json={"sql": "select * from duckdb_secrets()"}, headers=alice
            ).status_code == 400

            # Data API direct S3 query rechecks permissions when sharing changes.
            key = client.post("/api/data-keys", json={"name": "k", "projects": ["alpha"]}, headers=bob).json()
            hdr = {"Authorization": f"Bearer {key['key']}"}
            assert client.post("/api/data/query", json={"sql": 'select sum(x) from "alpha".a'}, headers=hdr).json()["rows"] == [[3]]
            # Revoke bob's access to alpha -> query immediately denied on next request.
            client.patch("/api/projects/alpha/sharing", json={"general": "private"}, headers=alice)
            denied = client.post("/api/data/query", json={"sql": 'select sum(x) from "alpha".a', "projects": ["alpha"]}, headers=hdr)
            assert denied.status_code == 404
    finally:
        close_shared()


def test_new_output_version_invalidates_reused_duckdb_pool_and_handles_s3_failure(tmp_path, live_s3):
    proj = tmp_path / "ver"
    proj.mkdir()
    write(proj, "nodes/n.py", '''
        import duckdb
        import exuvia

        @exuvia.node()
        def n():
            v = int(open("v.txt").read()) if __import__("os").path.exists("v.txt") else 1
            return duckdb.sql(f"select {v} as v")
    ''')
    with TestClient(create_app(proj)) as client:
        assert client.post("/api/nodes/n/run", json={"wait": 60}).json()["ok"]
        for p in (proj / ".exuvia" / "artifacts").rglob("*.parquet"):
            p.unlink()
        assert client.post("/api/query", json={"sql": "select v from n"}).json()["rows"] == [[1]]

        # New run produces a new output version -> pool invalidates and serves new value.
        (proj / "v.txt").write_text("42", encoding="utf-8")
        assert client.post("/api/nodes/n/run", json={"wait": 60, "force": True}).json()["ok"]
        for p in (proj / ".exuvia" / "artifacts").rglob("*.parquet"):
            p.unlink()
        assert client.post("/api/query", json={"sql": "select v from n"}).json()["rows"] == [[42]]

        # S3 outage during a fresh uncached query fails cleanly and recovers once S3 is back.
        outputs.outputs_pool().clear()
        live_s3.fail_status = 500
        assert client.post("/api/query", json={"sql": "select v from n"}).status_code == 400
        live_s3.fail_status = None
        assert client.post("/api/query", json={"sql": "select v from n"}).json()["rows"] == [[42]]


def test_bounded_pool_evicts_oldest_connections_under_pressure(tmp_path, live_s3, monkeypatch):
    monkeypatch.setattr(outputs.outputs_pool(), "max_size", 2)
    proj = tmp_path / "bound"
    proj.mkdir()
    (proj / "exuvia.json").write_text(
        json.dumps({"params": {"k": {"type": "string", "default": "a"}}}), encoding="utf-8"
    )
    write(proj, "nodes/n.py", '''
        import duckdb
        import exuvia

        @exuvia.node(params=["k"])
        def n():
            k = exuvia.param("k")
            return duckdb.sql(f"select '{k}' as k")
    ''')
    with TestClient(create_app(proj)) as client:
        for val in ("a", "b", "c"):
            assert client.post("/api/nodes/n/run", json={"wait": 60, "params": {"k": val}}).json()["ok"]
        for p in (proj / ".exuvia" / "artifacts").rglob("*.parquet"):
            p.unlink()
        for val in ("a", "b", "c"):
            r = client.post("/api/query", json={"sql": "select k from n", "params": {"k": val}}).json()
            assert r["rows"] == [[val]]
        assert len(outputs.outputs_pool()._cons) <= 2


def test_small_json_single_get_memory_cache_and_multi_output_independent_parts(tmp_path, live_s3):
    proj = tmp_path / "parts"
    proj.mkdir()
    write(proj, "nodes/cfg.py", '''
        import exuvia

        @exuvia.node()
        def cfg():
            return {"threshold": 0.75, "tags": ["a", "b"]}
    ''')
    write(proj, "nodes/fit.py", '''
        import duckdb
        import exuvia

        @exuvia.node()
        def fit():
            preds = duckdb.sql("select i as x, (i * 1.5)::double as yhat from range(100) t(i)")
            return {"preds": preds, "metrics": {"r2": 0.91}}
    ''')
    with TestClient(create_app(proj)) as client:
        assert client.post("/api/nodes/cfg/run", json={"wait": 60}).json()["ok"]
        assert client.post("/api/nodes/fit/run", json={"wait": 60}).json()["ok"]

        # Verify multi-output uploaded independent parts + manifest (not a monolithic zip).
        keys = set(live_s3.objects)
        assert any(k.endswith(".manifest.json") for k in keys)
        assert any("/fit/parts/" in k and k.endswith(".parquet") for k in keys)
        assert any("/fit/parts/" in k and k.endswith(".json") for k in keys)
        assert not any(k.endswith(".zip") for k in keys)

        # Evict every local artifact and extracted part.
        for folder in (proj / ".exuvia" / "artifacts", proj / ".exuvia" / "parts"):
            if folder.exists():
                for p in folder.rglob("*"):
                    if p.is_file():
                        p.unlink()
        memory_cache().clear()
        live_s3.clear_calls()

        # 1) Standalone JSON: 1 GET (no HEAD!), 0 local disk writes, 2nd read hits memory (0 S3 calls!).
        j1 = client.get("/api/nodes/cfg/data").json()
        assert j1["value"] == {"threshold": 0.75, "tags": ["a", "b"]}
        calls = live_s3.snapshot_calls()
        assert len(calls) == 1 and calls[0][0] == "GET"
        assert list((proj / ".exuvia" / "artifacts" / "cfg").glob("*.json")) == []

        live_s3.clear_calls()
        j2 = client.get("/api/nodes/cfg/data").json()
        assert j2["value"] == j1["value"]
        assert live_s3.snapshot_calls() == []

        # 2) Multi-output JSON part: fetches ONLY the small JSON part, NEVER the Parquet part!
        live_s3.clear_calls()
        m1 = client.get("/api/nodes/fit/data", params={"part": "metrics"}).json()
        assert m1["value"] == {"r2": 0.91}
        part_calls = live_s3.snapshot_calls()
        assert len(part_calls) == 1 and part_calls[0][0] == "GET" and part_calls[0][1].endswith(".json")

        live_s3.clear_calls()
        assert client.get("/api/nodes/fit/data", params={"part": "metrics"}).json()["value"] == {"r2": 0.91}
        assert live_s3.snapshot_calls() == []

        # 3) Multi-output Parquet part queried directly from S3 without downloading a zip or local parquet!
        q = client.post("/api/query", json={"sql": "select count(*) as n, max(x) from fit.preds"}).json()
        assert q["rows"] == [[100, 99]]
        assert not list((proj / ".exuvia" / "artifacts" / "fit").glob("*.zip"))

        # 4) Downloading the whole .zip builds the deterministic zip on demand without storing .zip in artifacts/.
        import io

        aid = next(n["artifact_id"] for n in client.get("/api/project").json()["nodes"] if n["name"] == "fit")
        zres = client.get(f"/api/artifacts/fit/{aid}.zip")
        assert zres.status_code == 200
        assert not list((proj / ".exuvia" / "artifacts" / "fit").glob("*.zip"))
        with zipfile.ZipFile(io.BytesIO(zres.content)) as zf:
            assert zf.namelist() == ["preds.parquet", "metrics.json"]


def test_legacy_zip_multi_output_remains_readable_from_s3(tmp_path, live_s3):
    from exuvia.runner import pack_manifest_zip

    proj = tmp_path / "legacy"
    proj.mkdir()
    write(proj, "nodes/fit.py", '''
        import duckdb
        import exuvia

        @exuvia.node()
        def fit():
            return {"preds": duckdb.sql("select * from (values (7), (8)) t(x)"), "meta": {"ok": True}}
    ''')
    with TestClient(create_app(proj)) as client:
        assert client.post("/api/nodes/fit/run", json={"wait": 60}).json()["ok"]
        mfile = next((proj / ".exuvia" / "artifacts" / "fit").glob("*.manifest.json"))
        zip_tmp = tmp_path / "legacy.zip"
        pack_manifest_zip(mfile, zip_tmp)
        zip_bytes = zip_tmp.read_bytes()
        legacy_aid = hashlib.sha256(zip_bytes).hexdigest()[:16]
        legacy_rel = f".exuvia/artifacts/fit/{legacy_aid}.zip"

        # Rewrite S3 and run record to simulate a pre-manifest legacy monolithic .zip run.
        live_s3.objects.clear()
        live_s3.objects[f"direct-tests/legacy/fit/{legacy_aid}.zip"] = zip_bytes
        ws = client.app.state.ws
        ws.store._q("update runs set artifact_id = ?, artifact_path = ? where node = 'fit'", (legacy_aid, legacy_rel))
        ws.store._q("delete from stored_artifacts")
        ws.store.mark_stored(legacy_rel, size=len(zip_bytes))
        memory_cache().clear()
        for folder in (proj / ".exuvia" / "artifacts", proj / ".exuvia" / "parts"):
            if folder.exists():
                for p in folder.rglob("*"):
                    if p.is_file():
                        p.unlink()
        outputs.outputs_pool().clear()

        assert client.get("/api/nodes/fit/data", params={"part": "meta"}).json()["value"] == {"ok": True}
        assert client.post("/api/query", json={"sql": "select sum(x) from fit.preds"}).json()["rows"] == [[15]]


def test_partitioned_direct_s3_reads_prune_unrelated_chunks(tmp_path, live_s3):
    proj = tmp_path / "parted"
    proj.mkdir()
    (proj / "exuvia.json").write_text(
        json.dumps({"params": {"as_of": {"type": "date", "default": "2026-01-01"}}}), encoding="utf-8"
    )
    write(proj, "nodes/daily.py", '''
        import duckdb
        import exuvia

        @exuvia.node(params=["as_of"], partition_by="date")
        def daily():
            d = exuvia.param("as_of")
            return duckdb.sql(f"select '{d}' as date, {int(d[-2:])} as v")
    ''')
    with TestClient(create_app(proj)) as client:
        for d in ("2026-01-01", "2026-02-02", "2026-03-03"):
            assert client.post(
                "/api/nodes/daily/run", json={"wait": 60, "params": {"as_of": d}, "force": True}
            ).json()["ok"]
        for p in (proj / ".exuvia" / "artifacts").rglob("*.parquet"):
            p.unlink()
        live_s3.clear_calls()

        # Partition range preview touches ONLY the matching partition's chunk file!
        res = client.get("/api/nodes/daily/data", params={"partitions": "2026-02-02..2026-02-02"}).json()
        assert res["rows"] == [["2026-02-02", 2]]
        touched_keys = {k for m, k, _ in live_s3.snapshot_calls() if m == "GET"}
        assert len(touched_keys) == 1
        assert list((proj / ".exuvia" / "artifacts" / "daily").glob("*.parquet")) == []


def test_proxy_signing_reads_directly_via_httpfs_and_reuses_cache(tmp_path, monkeypatch):
    from exuvia.artifacts import ProxySigning

    proj = tmp_path / "prox"
    proj.mkdir()
    srv = LocalS3Server()
    try:
        monkeypatch.setenv("EXUVIA_ARTIFACT_STORE", "s3://outputs/prox")
        monkeypatch.setenv("EXUVIA_S3_ENDPOINT", srv.endpoint)
        monkeypatch.setenv("EXUVIA_S3_SIGNING", "proxy")
        set_artifact_store(S3Store("outputs", "prox", endpoint=srv.endpoint, credentials=ProxySigning()))
        # Direct reads are always active under EXUVIA_S3_SIGNING=proxy.
        assert artifacts.direct_read_enabled() is True

        write(proj, "nodes/n.py", '''
            import duckdb
            import exuvia

            @exuvia.node()
            def n():
                return duckdb.sql("select * from (values (10), (20)) t(x)")
        ''')
        with TestClient(create_app(proj)) as client:
            assert client.post("/api/nodes/n/run", json={"wait": 60}).json()["ok"]
            f = next((proj / ".exuvia" / "artifacts" / "n").glob("*.parquet"))
            f.unlink()
            srv.clear_calls()

            # First query reads directly from the signing proxy via httpfs with 0 local disk download!
            assert client.post("/api/query", json={"sql": "select sum(x) from n"}).json()["rows"] == [[30]]
            assert not f.exists()
            assert len(srv.snapshot_calls()) > 0

            # Second query hits the warm DuckDB external file cache: 0 HTTP calls to the proxy!
            srv.clear_calls()
            assert client.post("/api/query", json={"sql": "select count(*) from n"}).json()["rows"] == [[2]]
            assert srv.snapshot_calls() == []

            # Storage attributes the proxy HTTP cached bytes to DuckDB's in-memory remote cache.
            st = client.get("/api/storage").json()
            assert st["memory_cache"]["duckdb"]["remote_bytes"] > 0

            # Other URLs on the same proxy remain blocked by allowed_paths + enable_external_access=false.
            other_url = f"{srv.endpoint}/outputs/prox/other/secret.parquet"
            assert client.post("/api/query", json={"sql": f"select * from read_parquet('{other_url}')"}).status_code == 400
    finally:
        outputs.outputs_pool().clear()
        outputs.reset_readers()
        set_artifact_store(None)
        artifacts._configured = None
        srv.close()


def test_s3_store_operations_and_proxy_refresh_safety(tmp_path, live_s3):
    assert artifacts.direct_read_enabled() is True
    remote = artifacts.artifact_store()
    assert remote is not None and remote.is_remote is True

    payload = b'{"hello":"world"}'
    sha = hashlib.sha256(payload).hexdigest()[:16]
    key = f"demo/n/{sha}.json"
    remote.put_bytes(key, payload)
    assert remote.head(key)["bytes"] == len(payload)
    assert remote.get_bytes(key, verify_hash=True) == payload
    fetched = tmp_path / "fetched.json"
    assert remote.fetch(key, fetched) is True
    assert fetched.read_bytes() == payload
    remote.delete(key)
    assert remote.head(key) is None

    # Proxy-mode S3 config has no key_id/secret; refresh_s3_credentials must return False cleanly (never KeyError).
    assert outputs.refresh_s3_credentials(RuntimeError("HTTP 403 Forbidden"), {"mode": "http", "endpoint": "http://127.0.0.1"}) is False


def test_evictable_stored_paths_protects_shared_unstored_manifest_part_and_invalidates_extra_pools(tmp_path, live_s3):
    proj = tmp_path / "sharedparts"
    proj.mkdir()
    write(proj, "nodes/m.py", '''
        import duckdb, exuvia

        @exuvia.node()
        def m():
            return {"a": duckdb.sql("select * from (values (1), (2)) t(x)"), "b": {"ok": True}}
    ''')
    extra_pool = outputs.OutputsPool()
    outputs.register_pool(extra_pool)
    try:
        with TestClient(create_app(proj)) as client:
            assert client.post("/api/nodes/m/run", json={"wait": 60}).json()["ok"]
            ws = client.app.state.ws
            art_dir = proj / ".exuvia" / "artifacts" / "m"
            manifest_path = next(art_dir.glob("*.manifest.json"))
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            part_file = manifest["parts"][0]["file"]
            part_rel = f".exuvia/artifacts/m/parts/{part_file}"
            assert part_rel in ws._evictable_stored_paths()

            # Register a second local-only (unstored) manifest that shares the exact same part file.
            fake_manifest_rel = ".exuvia/artifacts/m/0123456789abcdef.manifest.json"
            (proj / fake_manifest_rel).write_text(json.dumps(manifest), encoding="utf-8")
            rid = ws.store.create_run("m", "", "manual", {})
            ws.store.update_run(
                rid,
                status="success",
                artifact_id="0123456789abcdef",
                artifact_path=fake_manifest_rel,
                kind="multi",
            )
            # The shared part is still needed by the unstored manifest -> must NOT be evictable!
            assert part_rel not in ws._evictable_stored_paths()

            # Extra pool (e.g. Data API) is invalidated when trim_cache deletes an old uploaded file.
            con = outputs.outputs_connection()
            cur, _ = extra_pool.open(
                ("extra", "sharedparts"),
                stamp=1,
                creds_fp=None,
                fingerprint_fn=lambda: "fp",
                build_fn=lambda: (con, ""),
                projects=frozenset({"sharedparts"}),
            )
            cur.close()
            assert extra_pool.cursors_for("sharedparts")
            import os
            import time

            old = time.time() - artifacts.CACHE_GRACE_S - 60
            os.utime(manifest_path, (old, old))
            deleted, _ = ws.trim_cache()
            assert deleted >= 1
            assert extra_pool.cursors_for("sharedparts") == []
    finally:
        extra_pool.clear()


def test_corrupted_json_get_fails_digest_check_and_never_caches_bad_bytes(tmp_path, live_s3):
    proj = tmp_path / "corrupt"
    proj.mkdir()
    write(proj, "nodes/cfg.py", '''
        import exuvia

        @exuvia.node()
        def cfg():
            return {"ok": True}
    ''')
    with TestClient(create_app(proj), raise_server_exceptions=False) as client:
        assert client.post("/api/nodes/cfg/run", json={"wait": 60}).json()["ok"]
        f = next((proj / ".exuvia" / "artifacts" / "cfg").glob("*.json"))
        f.unlink()
        memory_cache().clear()
        live_s3.corrupt_get = True
        r = client.get("/api/nodes/cfg/data")
        assert r.status_code == 500 or not f.exists()
        assert memory_cache().get("corrupt", f".exuvia/artifacts/cfg/{f.name}") is None
        live_s3.corrupt_get = False
        assert client.get("/api/nodes/cfg/data").json()["value"] == {"ok": True}


def test_direct_s3_uses_writable_extension_dir_under_readonly_home(tmp_path, live_s3, monkeypatch):
    """When DuckDB cannot keep extensions in HOME, it falls back to a writable
    extension directory instead of disabling direct S3 reads (#619)."""
    import os
    import tempfile

    # `.duckdb` is a plain file, so nobody can make the directory in its place:
    # a read-only HOME would not stop root (#658).
    ro_home = tmp_path / "ro_home"
    ro_home.mkdir()
    (ro_home / ".duckdb").write_text("not a directory", encoding="utf-8")
    fallback_tmp = tmp_path / "tmp"
    fallback_tmp.mkdir()
    monkeypatch.setenv("HOME", str(ro_home))
    monkeypatch.setenv("TMPDIR", str(fallback_tmp))
    monkeypatch.setattr(tempfile, "tempdir", None)
    monkeypatch.delenv("EXUVIA_DUCKDB_EXTENSION_DIR", raising=False)
    monkeypatch.setattr(outputs, "_httpfs_ready", None)
    monkeypatch.setattr(outputs, "_httpfs_ext_dir", None)
    monkeypatch.setattr(outputs, "_httpfs_warned", False)
    try:
        proj = tmp_path / "ro_proj"
        proj.mkdir()
        write(proj, "nodes/nums.py", '''
            import duckdb
            import exuvia

            @exuvia.node()
            def nums():
                return duckdb.sql("select * from (values (1), (2), (3)) t(x)")
        ''')
        with TestClient(create_app(proj)) as client:
            assert client.post("/api/nodes/nums/run", json={"wait": 60}).json()["ok"]
            local_parquet = next((proj / ".exuvia" / "artifacts" / "nums").glob("*.parquet"))
            local_parquet.unlink()
            live_s3.clear_calls()

            r = client.post("/api/query", json={"sql": "select sum(x) from nums"}).json()
            assert r["rows"] == [[6]]
            assert not local_parquet.exists()
            assert any(m == "GET" for m, _, _ in live_s3.snapshot_calls())
            if os.name != "nt":  # DuckDB does not read HOME on Windows
                assert outputs._httpfs_ext_dir is not None
                assert str(fallback_tmp) in outputs._httpfs_ext_dir
    finally:
        outputs.outputs_pool().clear()
        outputs.reset_readers()
        outputs._httpfs_ready = None
        outputs._httpfs_ext_dir = None
        outputs._httpfs_warned = False

