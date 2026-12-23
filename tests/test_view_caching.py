"""HTTP caching, ETag / 304 revalidation, GET view queries, and in-memory
coalesced response caching for view endpoints."""

from __future__ import annotations

import concurrent.futures
import json
import threading
import time
from pathlib import Path

from fastapi.testclient import TestClient

from exuvia.arrowstream import MEDIA_TYPE as ARROW_STREAM
from exuvia.http_util import PRIVATE_IMMUTABLE, ResponseCache, read_stream_bounded
from exuvia.server import create_app


def _make_project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "nodes").mkdir(parents=True)
    (root / "views" / "board").mkdir(parents=True)
    (root / "exuvia.json").write_text(json.dumps({"name": "Cache Test"}), encoding="utf-8")
    (root / "nodes" / "nums.py").write_text(
        "import exuvia, pandas as pd\n"
        "@exuvia.node()\n"
        "def nums():\n"
        "    return pd.DataFrame({'x': [1, 2, 3], 'y': [10, 20, 30]})\n",
        encoding="utf-8",
    )
    (root / "nodes" / "meta.py").write_text(
        "import exuvia\n"
        "@exuvia.node()\n"
        "def meta():\n"
        "    return {'version': 1, 'label': 'ok'}\n",
        encoding="utf-8",
    )
    (root / "nodes" / "secret.py").write_text(
        "import exuvia, pandas as pd\n"
        "@exuvia.node()\n"
        "def secret():\n"
        "    return pd.DataFrame({'s': [99]})\n",
        encoding="utf-8",
    )
    (root / "views" / "board" / "view.json").write_text(
        json.dumps({"title": "Board", "entry": "App.tsx", "reads": ["nums", "meta"]}),
        encoding="utf-8",
    )
    (root / "views" / "board" / "App.tsx").write_text(
        "export default function App() { return <div>ok</div>; }\n",
        encoding="utf-8",
    )
    return root


def _run_all(client: TestClient) -> None:
    r = client.post("/api/run", json={"nodes": ["nums", "meta", "secret"]})
    assert r.status_code == 200
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        proj = client.get("/api/project").json()
        states = {n["name"]: n["state"] for n in proj["nodes"]}
        if all(states.get(n) == "fresh" for n in ("nums", "meta", "secret")):
            return
        time.sleep(0.05)
    raise AssertionError("nodes did not finish in time")


def test_view_runtime_etag_304_and_immutable_build(tmp_path, monkeypatch):
    import exuvia.server as server

    static = tmp_path / "static"
    (static / "view-runtime").mkdir(parents=True)
    big = "/* runtime */\n" * 4000
    (static / "view-runtime" / "runtime.js").write_text(big, encoding="utf-8", newline="")
    monkeypatch.setattr(server, "STATIC", static)

    with TestClient(create_app(_make_project(tmp_path))) as client:
        # Unversioned request: no-cache + ETag + gzip, and 304 on If-None-Match.
        r1 = client.get("/api/view-runtime/runtime.js", headers={"accept-encoding": "gzip"})
        assert r1.status_code == 200 and r1.text == big
        assert r1.headers["cache-control"] == "no-cache"
        assert r1.headers["content-encoding"] == "gzip"
        assert r1.headers["vary"] == "Accept-Encoding"
        etag = r1.headers["etag"]
        assert etag

        r304 = client.get(
            "/api/view-runtime/runtime.js",
            headers={"accept-encoding": "gzip", "if-none-match": etag},
        )
        assert r304.status_code == 304 and r304.content == b""
        assert r304.headers["etag"] == etag

        # Versioned production build stamp (?b=...) gets immutable browser caching.
        rv = client.get("/api/view-runtime/runtime.js?b=m1build42", headers={"accept-encoding": "gzip"})
        assert rv.status_code == 200 and rv.headers["cache-control"] == PRIVATE_IMMUTABLE
        assert rv.headers["etag"] == etag

        rv304 = client.get(
            "/api/view-runtime/runtime.js?b=m1build42",
            headers={"accept-encoding": "gzip", "if-none-match": etag},
        )
        assert rv304.status_code == 304 and rv304.headers["cache-control"] == PRIVATE_IMMUTABLE

        # ?b=dev stays no-cache so local UI rebuilds are picked up immediately.
        rdev = client.get("/api/view-runtime/runtime.js?b=dev", headers={"accept-encoding": "gzip"})
        assert rdev.status_code == 200 and rdev.headers["cache-control"] == "no-cache"


def test_view_metadata_and_packages_etag_and_cache(tmp_path):
    app = create_app(_make_project(tmp_path))
    with TestClient(app) as client:
        v1 = client.get("/api/views/board")
        assert v1.status_code == 200 and v1.headers["cache-control"] == "private, no-cache"
        vtag = v1.headers["etag"]
        assert client.get("/api/views/board", headers={"if-none-match": vtag}).status_code == 304

        vhash = v1.json()["hash"]
        p1 = client.get(f"/api/views/board/packages?v={vhash}")
        assert p1.status_code == 200 and p1.headers["cache-control"] == PRIVATE_IMMUTABLE
        ptag = p1.headers["etag"]
        assert client.get(f"/api/views/board/packages?v={vhash}", headers={"if-none-match": ptag}).status_code == 304
        # Wrong version param falls back to no-cache.
        p_stale = client.get("/api/views/board/packages?v=wronghash")
        assert p_stale.status_code == 200 and p_stale.headers["cache-control"] == "private, no-cache"
        assert app.state.view_cache.stats()["hits"] >= 1

        b1 = client.get(f"/api/views/board/bundle?v={vhash}")
        assert b1.status_code == 200 and b1.headers["cache-control"] == PRIVATE_IMMUTABLE
        assert b1.json()["ok"] is True and "App" in b1.json()["code"]
        btag = b1.headers["etag"]
        assert client.get(f"/api/views/board/bundle?v={vhash}", headers={"if-none-match": btag}).status_code == 304
        b_stale = client.get("/api/views/board/bundle?v=wronghash")
        assert b_stale.status_code == 200 and b_stale.headers["cache-control"] == "private, no-cache"

        # Editing the view busts all ETags.
        edit = client.put(
            "/api/views/board/files/App.tsx",
            json={"source": "export default function App() { return <div>v2</div>; }\n"},
        )
        assert edit.status_code == 200
        v2 = client.get("/api/views/board", headers={"if-none-match": vtag})
        assert v2.status_code == 200 and v2.headers["etag"] != vtag
        b2 = client.get("/api/views/board/bundle", headers={"if-none-match": btag})
        assert b2.status_code == 200 and b2.headers["etag"] != btag and "v2" in b2.json()["code"]


def test_view_data_etag_immutable_and_cache(tmp_path):
    app = create_app(_make_project(tmp_path))
    with TestClient(app) as client:
        _run_all(client)
        view = client.get("/api/views/board").json()
        outputs = {o["node"]: o["artifact_id"] for o in view["outputs"]}
        nums_aid = outputs["nums"]
        meta_aid = outputs["meta"]

        # Arrow table read with matching ?v=<artifact_id> is immutable and cached.
        arrow_hdr = {"Accept": f"{ARROW_STREAM}, application/json"}
        r1 = client.get(f"/api/views/board/data/nums?v={nums_aid}", headers=arrow_hdr)
        assert r1.status_code == 200
        assert r1.headers["content-type"].startswith(ARROW_STREAM)
        assert r1.headers["cache-control"] == PRIVATE_IMMUTABLE
        assert r1.headers["vary"] == "Accept"
        tag = r1.headers["etag"]
        assert tag

        # Second request hits in-memory view_cache.
        before_hits = app.state.view_cache.stats()["hits"]
        r2 = client.get(f"/api/views/board/data/nums?v={nums_aid}", headers=arrow_hdr)
        assert r2.status_code == 200 and r2.content == r1.content
        assert app.state.view_cache.stats()["hits"] == before_hits + 1

        # Conditional GET returns 304 without body.
        r304 = client.get(
            f"/api/views/board/data/nums?v={nums_aid}",
            headers={**arrow_hdr, "if-none-match": tag},
        )
        assert r304.status_code == 304 and r304.content == b""

        # Stale ?v falls back to private, no-cache.
        r_stale = client.get("/api/views/board/data/nums?v=deadbeef", headers=arrow_hdr)
        assert r_stale.status_code == 200 and r_stale.headers["cache-control"] == "private, no-cache"

        # JSON output fetched with the browser's combined Arrow+JSON Accept header still works & caches.
        jm = client.get(f"/api/views/board/data/meta?v={meta_aid}", headers=arrow_hdr)
        assert jm.status_code == 200 and jm.json()["value"] == {"version": 1, "label": "ok"}
        assert jm.headers["cache-control"] == PRIVATE_IMMUTABLE
        assert client.get(
            f"/api/views/board/data/meta?v={meta_aid}",
            headers={**arrow_hdr, "if-none-match": jm.headers["etag"]},
        ).status_code == 304

        # Access control still blocks nodes outside reads.
        assert client.get("/api/views/board/data/secret", headers=arrow_hdr).status_code == 403


def test_view_query_get_etag_cache_and_volatile(tmp_path):
    app = create_app(_make_project(tmp_path))
    with TestClient(app) as client:
        _run_all(client)
        sql = "select sum(x) as sx, sum(y) as sy from nums"

        # GET and POST share the same ETag and in-memory cache.
        g1 = client.get("/api/views/board/query", params={"sql": sql})
        assert g1.status_code == 200 and g1.json()["rows"] == [[6, 60]]
        assert g1.headers["cache-control"] == "private, no-cache"
        tag = g1.headers["etag"]
        assert tag

        before_hits = app.state.view_cache.stats()["hits"]
        p1 = client.post("/api/views/board/query", json={"sql": sql})
        assert p1.status_code == 200 and p1.json()["rows"] == [[6, 60]]
        assert p1.headers["etag"] == tag
        assert app.state.view_cache.stats()["hits"] == before_hits + 1

        # Conditional GET returns 304 without running DuckDB.
        g304 = client.get("/api/views/board/query", params={"sql": sql}, headers={"if-none-match": tag})
        assert g304.status_code == 304 and g304.content == b""

        # Arrow format caches separately (Vary: Accept).
        ga = client.get("/api/views/board/query", params={"sql": sql}, headers={"Accept": ARROW_STREAM})
        assert ga.status_code == 200 and ga.headers["content-type"].startswith(ARROW_STREAM)
        assert ga.headers["etag"] != tag
        assert client.get(
            "/api/views/board/query",
            params={"sql": sql},
            headers={"Accept": ARROW_STREAM, "if-none-match": ga.headers["etag"]},
        ).status_code == 304

        # Volatile SQL (random()) is never cached and gets no-store + no ETag.
        vol = client.get("/api/views/board/query", params={"sql": "select random() as r from nums limit 1"})
        assert vol.status_code == 200
        assert vol.headers["cache-control"] == "no-store"
        assert "etag" not in vol.headers

        # Security: GET query still cannot see nodes outside view.reads.
        bad = client.get("/api/views/board/query", params={"sql": "select * from secret"})
        assert bad.status_code == 400


def test_response_cache_coalescing_and_bounded_stream():
    cache = ResponseCache(budget=1024, max_entry=128)
    started = threading.Event()
    release = threading.Event()
    calls = 0

    def worker() -> tuple[bytes, str, str | None] | None:
        nonlocal calls
        flight, leads = cache.flight(("k",))
        if not leads:
            flight.done.wait(5.0)
            return flight.answer
        calls += 1
        started.set()
        release.wait(5.0)
        ans = (b"hello", "application/json", 'W/"1"')
        cache.put(("k",), *ans)
        cache.land(("k",), flight, ans)
        return ans

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        f1 = ex.submit(worker)
        assert started.wait(5.0)
        followers = [ex.submit(worker) for _ in range(3)]
        time.sleep(0.05)
        release.set()
        results = [f1.result(), *(f.result() for f in followers)]

    assert calls == 1
    assert all(r == (b"hello", "application/json", 'W/"1"') for r in results)
    assert cache.stats()["coalesced"] == 3

    # Bounded stream reader buffers small streams and spills large ones intact.
    body, rest = read_stream_bounded(iter([b"abc", b"def"]), 10)
    assert body == b"abcdef" and rest is None

    body2, rest2 = read_stream_bounded(iter([b"1234", b"5678", b"90"]), 5)
    assert body2 is None and rest2 is not None
    assert b"".join(rest2) == b"1234567890"


def test_project_get_etag_and_304(tmp_path):
    app = create_app(_make_project(tmp_path))
    with TestClient(app) as client:
        r1 = client.get("/api/project")
        assert r1.status_code == 200
        assert r1.headers["cache-control"] == "private, no-cache"
        tag1 = r1.headers["etag"]
        assert tag1

        # Conditional GET returns 304 with empty body when nothing changed.
        r304 = client.get("/api/project", headers={"if-none-match": tag1})
        assert r304.status_code == 304
        assert r304.content == b""
        assert r304.headers["etag"] == tag1

        # Running nodes changes the project snapshot and invalidates the ETag.
        _run_all(client)
        r2 = client.get("/api/project", headers={"if-none-match": tag1})
        assert r2.status_code == 200
        tag2 = r2.headers["etag"]
        assert tag2 and tag2 != tag1
        assert client.get("/api/project", headers={"if-none-match": tag2}).status_code == 304

