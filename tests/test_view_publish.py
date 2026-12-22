"""Tests for static/edge view publishing (#638) and dynamic useQuery(sql) (#639)."""

from __future__ import annotations

import asyncio
import gzip
import json
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from exuvia.project import Project
from exuvia.server import create_app
from exuvia.view_publish import PublishViewError, analyze_view_sources, publish_view
from exuvia.workspace import Workspace


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _make_sample_project(root: Path, *, dynamic_sql: bool = False, publish_cfg: dict | None = None) -> Path:
    p = Project(root)
    p.update_config(lambda cfg: cfg.update({
        "name": "Edge Demo",
        "params": {"region": {"type": "string", "default": "us", "description": "Region filter"}},
    }))
    p.write_node(
        "items",
        '''"""Sample items table."""
import exuvia

@exuvia.node(params=["region"])
def items():
    import pandas as pd
    region = exuvia.param("region")
    scale = 1 if region == "us" else 10
    return pd.DataFrame({
        "name": [f"item_{i}" for i in range(60)],
        "val": [i * scale for i in range(60)],
        "region": [region] * 60,
    })
''',
    )
    p.write_node(
        "meta",
        '''"""Sample JSON summary."""
import exuvia

@exuvia.node(params=["region"])
def meta():
    region = exuvia.param("region")
    return {"region": region, "label": f"Region {region.upper()}"}
''',
    )
    p.write_doc("notes.md", "# Methodology\nPublished edge view notes.\n")

    manifest: dict = {
        "title": "Edge Demo View",
        "description": "Test static/edge view",
        "runtime": "react",
        "entry": "App.tsx",
        "reads": ["items", "meta"],
        "docs": ["notes"],
        "actions": ["copyLink"],
    }
    if publish_cfg is not None:
        manifest["publish"] = publish_cfg
    p.write_view_manifest("demo", manifest)

    if dynamic_sql:
        app_tsx = '''
import { useState } from "react";
import { rows, useJson, useQuery } from "exuvia";
import "./styles.css";

export default function App() {
  const [minVal, setMinVal] = useState(5);
  const metaQ = useJson<{ region: string; label: string }>("meta");
  const staticQ = useQuery("select count(*) as total from items");
  const dynQ = useQuery(`select name, val from items where val >= ${minVal} order by val desc limit 5`);
  const total = rows<{ total: number }>(staticQ.data)[0]?.total ?? 0;
  const filtered = rows<{ name: string; val: number }>(dynQ.data);
  return (
    <main className="demo">
      <h1>{metaQ.data?.label ?? "Loading"}</h1>
      <p data-total={total}>Total: {total}</p>
      <button onClick={() => setMinVal(20)}>Filter</button>
      <ul data-count={filtered.length}>
        {filtered.map((r) => <li key={r.name}>{r.name}:{r.val}</li>)}
      </ul>
    </main>
  );
}
'''
    else:
        app_tsx = '''
import { rows, useDark, useDoc, useJson, useParams, useQuery, useTable } from "exuvia";
import "./styles.css";

const TOP_SQL = `
  select name, val
  from items
  order by val desc
  limit 3
`;

export default function App() {
  const [params] = useParams();
  const dark = useDark();
  const tbl = useTable("items");
  const metaQ = useJson<{ region: string; label: string }>("meta");
  const docQ = useDoc("notes");
  const topQ = useQuery(TOP_SQL);
  const sumQ = useQuery("select sum(val) as s from items");
  const allRows = rows<{ name: string; val: number }>(tbl.data);
  const topRows = rows<{ name: string; val: number }>(topQ.data);
  const totalSum = rows<{ s: number }>(sumQ.data)[0]?.s ?? 0;
  return (
    <main className="demo" data-dark={String(dark)} data-region={String(params.region ?? "")}>
      <h1>{metaQ.data?.label ?? "Loading"}</h1>
      <p id="summary">rows={allRows.length} sum={totalSum} top={topRows[0]?.name ?? ""} doc={docQ.data?.title ?? ""}</p>
    </main>
  );
}
'''
    p.write_view_file("demo", "App.tsx", app_tsx)
    p.write_view_file("demo", "styles.css", ".demo { padding: 16px; color: var(--text); }\n")
    return root


def _run_project(root: Path, params: dict | None = None) -> Workspace:
    ws = Workspace(root)

    async def go():
        ws.executor.start()
        try:
            res = await ws.run(list(ws.graph.nodes), params=params, trigger="cli", cascade=False)
            for name, r in res.items():
                assert (r or {}).get("status") == "success", f"{name} failed: {r}"
        finally:
            ws.executor.close()

    asyncio.run(go())
    return ws


# -- Analyzer unit tests ------------------------------------------------------


def test_analyze_view_sources_static_and_dynamic():
    sources = {
        "App.tsx": """
            import { useQuery, query as runSql } from "exuvia";
            import * as ex from "exuvia";
            const STATIC_CONST = `select 1 as a`;
            const CONCAT_CONST = "select " + "2 as b";
            export default function App() {
              // useQuery("ignored in comment")
              const a = useQuery("select * from t1");
              const b = useQuery(`select * from t2`);
              const c = useQuery(STATIC_CONST);
              const d = useQuery(CONCAT_CONST);
              const e = useQuery("select " + "3 as c");
              const dyn1 = useQuery(`select * from t1 where x = ${val}`);
              const dyn2 = runSql(buildSql());
              const dyn3 = ex.query(cond ? "select 1" : "select 2");
              const notOurs = otherObj.query(dynamicThing);
              return null;
            }
        """,
    }
    res = analyze_view_sources(sources)
    assert res.static_queries == [
        "select * from t1",
        "select * from t2",
        "select 1 as a",
        "select 2 as b",
        "select 3 as c",
    ]
    assert len(res.dynamic_queries) == 3
    assert [d.call for d in res.dynamic_queries] == ["useQuery", "runSql", "query"]
    assert not res.uses_arrow
    assert not res.uses_vega


def test_analyze_view_sources_detects_arrow_and_vega():
    res = analyze_view_sources({
        "Chart.tsx": 'import embed from "vega-embed";\nimport { Table } from "apache-arrow";\nexport default () => null;',
    })
    assert res.uses_arrow is True
    assert res.uses_vega is True


# -- End-to-end publishing, tree-shaking, inlining, multi-params, data-only ---


def test_publish_view_static_columnar_treeshakes_and_inlines(tmp_path):
    proj = _make_sample_project(tmp_path / "proj")
    _run_project(proj, {"region": "us"})
    _run_project(proj, {"region": "eu"})

    out = tmp_path / "out"
    res = publish_view(
        proj,
        "demo",
        out,
        inline_limit=512,  # small enough that `items` spills to data/<hash>.col.json while `meta` & `sumQ` inline
        param_sets=[{"region": "eu"}],
    )

    assert res["ok"] is True
    assert res["query_mode"] == "static"
    assert res["format"] == "columnar"
    assert res["static_queries"] == 2
    assert res["dynamic_queries"] == []
    assert res["param_sets"] == 2
    # Unused builtins (vega-embed, apache-arrow, sucrase) are completely excluded.
    assert "apache-arrow" not in res["bundled_packages"]
    assert "vega-embed" not in res["bundled_packages"]
    assert "sucrase" not in res["bundled_packages"]
    assert "react" in res["bundled_packages"]

    index_html = (out / "index.html").read_text(encoding="utf-8")
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["version"] == 1
    assert manifest["queryMode"] == "static"
    assert len(manifest["paramSets"]) == 2
    assert "notes" in manifest["docs"]
    assert manifest["docs"]["notes"]["text"].startswith("# Methodology")
    # CSS, favicon, and manifest are inlined directly in index.html.
    assert ".demo { padding: 16px;" in index_html or ".demo{" in index_html
    assert 'rel="icon" href="data:image/svg+xml,' in index_html
    assert 'id="__exuvia_manifest__"' in index_html
    assert '<link rel="preload" as="fetch" crossorigin href="./data/' in index_html

    # `items` table spilled to content-addressed .col.json while small `sum` query inlined.
    default_ps = manifest["paramSets"][manifest["defaultKey"]]
    assert default_ps["tables"]["items"]["format"] == "columnar"
    assert default_ps["tables"]["items"]["path"].startswith("data/")
    assert (out / default_ps["tables"]["items"]["path"]).is_file()
    sum_ref = default_ps["queries"]["select sum(val) as s from items"]
    assert "inline" in sum_ref
    assert sum_ref["inline"]["c"] == [[sum(range(60))]]

    # EU parameter set has 10x values.
    eu_ps = next(ps for ps in manifest["paramSets"].values() if ps["params"]["region"] == "eu")
    eu_sum_ref = eu_ps["queries"]["select sum(val) as s from items"]
    assert eu_sum_ref["inline"]["c"] == [[sum(i * 10 for i in range(60))]]


def test_publish_view_arrow_format(tmp_path):
    proj = _make_sample_project(tmp_path / "proj")
    _run_project(proj)
    out = tmp_path / "out-arrow"
    res = publish_view(proj, "demo", out, table_format="arrow", inline_limit=0)
    assert res["format"] == "arrow"
    assert "apache-arrow" in res["bundled_packages"]
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    default_ps = manifest["paramSets"][manifest["defaultKey"]]
    assert default_ps["tables"]["items"]["format"] == "arrow"
    assert default_ps["tables"]["items"]["path"].endswith(".arrow")
    assert (out / default_ps["tables"]["items"]["path"]).is_file()


def test_publish_view_data_only_and_post_run_hook(tmp_path):
    out = tmp_path / "published"
    proj = _make_sample_project(tmp_path / "proj", publish_cfg={"out": str(out), "inline_limit": 512})
    _run_project(proj)

    res1 = publish_view(proj, "demo", out, inline_limit=512)
    js_path = out / res1["js_file"]
    js_bytes_before = js_path.read_bytes()
    js_mtime_before = js_path.stat().st_mtime_ns
    manifest1 = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    sum1 = manifest1["paramSets"][manifest1["defaultKey"]]["queries"]["select sum(val) as s from items"]["inline"]["c"][0][0]
    assert sum1 == sum(range(60))

    # Modify `items` node to double every value and run it -> post-run hook should refresh data-only!
    p = Project(proj)
    p.write_node(
        "items",
        '''"""Sample items table (doubled)."""
import exuvia

@exuvia.node(params=["region"])
def items():
    import pandas as pd
    region = exuvia.param("region")
    return pd.DataFrame({
        "name": [f"item_{i}" for i in range(60)],
        "val": [i * 2 for i in range(60)],
        "region": [region] * 60,
    })
''',
    )
    time.sleep(0.02)
    _run_project(proj)

    # JS bundle was NOT rebuilt or modified by the post-run data-only refresh.
    assert js_path.read_bytes() == js_bytes_before
    assert js_path.stat().st_mtime_ns == js_mtime_before

    # Manifest and inlined HTML manifest reflect the updated doubled sum!
    manifest2 = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    sum2 = manifest2["paramSets"][manifest2["defaultKey"]]["queries"]["select sum(val) as s from items"]["inline"]["c"][0][0]
    assert sum2 == sum(i * 2 for i in range(60))
    html = (out / "index.html").read_text(encoding="utf-8")
    assert str(sum2) in html

    # Explicit --data-only CLI refresh also succeeds without touching JS.
    res2 = publish_view(proj, "demo", out, data_only=True, inline_limit=512)
    assert res2["data_only"] is True
    assert js_path.stat().st_mtime_ns == js_mtime_before


# -- Dynamic useQuery(sql) modes (#639) ---------------------------------------


def test_dynamic_query_auto_duckdb_wasm_and_origin_modes(tmp_path):
    proj = _make_sample_project(tmp_path / "proj", dynamic_sql=True)
    _run_project(proj)

    # 1. Auto mode without origin -> selects duckdb-wasm and exports Parquet artifacts.
    out_wasm = tmp_path / "out-wasm"
    res_wasm = publish_view(proj, "demo", out_wasm)
    assert res_wasm["query_mode"] == "duckdb-wasm"
    assert res_wasm["static_queries"] == 1
    assert len(res_wasm["dynamic_queries"]) == 1
    m_wasm = json.loads((out_wasm / "manifest.json").read_text(encoding="utf-8"))
    ps_wasm = m_wasm["paramSets"][m_wasm["defaultKey"]]
    assert "items" in ps_wasm["parquet"]
    assert ps_wasm["parquet"]["items"].endswith(".parquet")
    assert (out_wasm / ps_wasm["parquet"]["items"]).is_file()

    # 2. Auto mode WITH origin_url -> selects origin and skips Parquet export.
    out_origin = tmp_path / "out-origin"
    res_origin = publish_view(proj, "demo", out_origin, origin_url="https://origin.example.com/p/demo/")
    assert res_origin["query_mode"] == "origin"
    m_origin = json.loads((out_origin / "manifest.json").read_text(encoding="utf-8"))
    assert m_origin["origin"] == {"url": "https://origin.example.com/p/demo", "view": "demo"}
    assert "parquet" not in m_origin["paramSets"][m_origin["defaultKey"]]
    assert m_origin["paramSets"][m_origin["defaultKey"]]["fingerprint"]

    # 3. Hybrid mode requires origin_url and exports Parquet + origin.
    with pytest.raises(PublishViewError, match="requires --origin-url"):
        publish_view(proj, "demo", tmp_path / "bad", query_mode="hybrid")
    out_hybrid = tmp_path / "out-hybrid"
    res_hybrid = publish_view(proj, "demo", out_hybrid, query_mode="hybrid", origin_url="https://origin.example.com")
    assert res_hybrid["query_mode"] == "hybrid"
    m_hybrid = json.loads((out_hybrid / "manifest.json").read_text(encoding="utf-8"))
    assert "parquet" in m_hybrid["paramSets"][m_hybrid["defaultKey"]]
    assert m_hybrid["origin"]["url"] == "https://origin.example.com"


def test_origin_view_query_public_cache_header(tmp_path, monkeypatch):
    proj = _make_sample_project(tmp_path / "proj")
    ws = _run_project(proj)
    from exuvia import outputs

    fp = outputs.outputs_fingerprint(ws, ws.resolve_params(None), only=["items", "meta"])
    monkeypatch.setenv("EXUVIA_PUBLIC_VIEW_CACHE", "1")
    app = create_app(proj)
    with TestClient(app) as client:
        r = client.get("/api/views/demo/query", params={"sql": "select count(*) as n from items", "v": fp})
        assert r.status_code == 200
        assert r.headers["cache-control"] == "public, max-age=31536000, immutable"
        assert r.json()["rows"] == [[60]]


# -- Node 22 static server target + Brotli/Gzip + immutable headers -----------


def test_publish_view_server_target_and_http_serving(tmp_path):
    proj = _make_sample_project(tmp_path / "proj")
    _run_project(proj)
    out = tmp_path / "srv"
    res = publish_view(proj, "demo", out, server=True, inline_limit=512)
    assert res["server"] is True
    assert res["precompressed"] is True
    assert res["cold_load_br_bytes"] is not None
    assert res["cold_load_br_bytes"] < res["cold_load_raw_bytes"]
    assert (out / "server.mjs").is_file()
    assert (out / "package.json").is_file()
    assert (out / "dist" / "index.html.br").is_file()
    assert (out / "dist" / "index.html.gz").is_file()

    port = _free_port()
    env = {**os.environ, "PORT": str(port), "HOST": "127.0.0.1"}
    proc = subprocess.Popen(
        [shutil.which("node") or "node", str(out / "server.mjs")],
        cwd=out,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        base = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            try:
                if httpx.get(f"{base}/healthz", timeout=1.0).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.05)
        else:
            raise AssertionError("Node static server did not become ready in time")

        # Root HTML: Brotli negotiated, must-revalidate, ETag + 304.
        with httpx.Client() as client:
            r_br = client.get(f"{base}/", headers={"Accept-Encoding": "br, gzip"})
            assert r_br.status_code == 200
            assert r_br.headers.get("content-encoding") == "br"
            assert r_br.headers["cache-control"] == "public, max-age=0, must-revalidate"
            etag = r_br.headers["etag"]
            assert etag
            assert r_br.content == (out / "dist" / "index.html.br").read_bytes()

            r_304 = client.get(f"{base}/", headers={"If-None-Match": etag})
            assert r_304.status_code == 304

            r_gz = client.get(f"{base}/", headers={"Accept-Encoding": "gzip"})
            assert r_gz.status_code == 200
            assert r_gz.headers.get("content-encoding") == "gzip"
            assert "<!doctype html>" in r_gz.text.lower()
            # Verify raw gzip stream on disk matches
            assert gzip.decompress((out / "dist" / "index.html.gz").read_bytes()).decode("utf-8").startswith("<!doctype html>")

            # Hashed JS bundle & data artifacts get immutable caching.
            r_js = client.get(f"{base}/{res['js_file']}", headers={"Accept-Encoding": "br"})
            assert r_js.status_code == 200
            assert r_js.headers["cache-control"] == "public, max-age=31536000, immutable"
            assert r_js.headers.get("content-encoding") == "br"

            manifest = json.loads((out / "dist" / "manifest.json").read_text(encoding="utf-8"))
            items_path = manifest["paramSets"][manifest["defaultKey"]]["tables"]["items"]["path"]
            r_data = client.get(f"{base}/{items_path}", headers={"Accept-Encoding": "br"})
            assert r_data.status_code == 200
            assert r_data.headers["cache-control"] == "public, max-age=31536000, immutable"

            # Security: never serve server.mjs, package.json, traversal paths, or raw .br sidecars.
            assert client.get(f"{base}/server.mjs").status_code == 404
            assert client.get(f"{base}/../server.mjs").status_code in (400, 404)
            assert client.get(f"{base}/index.html.br").status_code == 404
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def test_cli_publish_view_json_and_data_only(tmp_path):
    proj = _make_sample_project(tmp_path / "proj")
    _run_project(proj)
    out = tmp_path / "cli-out"
    import sys

    r1 = subprocess.run(
        [sys.executable, "-m", "exuvia", "publish-view", str(proj), "demo", "--out", str(out), "--server", "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    info1 = json.loads(r1.stdout)
    assert info1["ok"] is True
    assert info1["server"] is True
    assert info1["data_only"] is False

    r2 = subprocess.run(
        [sys.executable, "-m", "exuvia", "publish-view", str(proj), "demo", "--out", str(out), "--data-only", "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    info2 = json.loads(r2.stdout)
    assert info2["ok"] is True
    assert info2["data_only"] is True
    assert info2["js_file"] == info1["js_file"]


@pytest.mark.parametrize("misses", [2, 99])
def test_a_published_view_asks_again_for_a_file_that_is_not_there_yet(tmp_path, misses):
    """Right after a deploy the page can be there before its files, and a host may let the browser keep the 404 (#685)."""
    chrome_bin = os.environ.get("EXUVIA_TEST_CHROME")
    if not chrome_bin or not Path(chrome_bin).is_file():
        pytest.skip("EXUVIA_TEST_CHROME is not set")

    import threading
    from collections import Counter
    from functools import partial
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

    proj = _make_sample_project(tmp_path / "proj")
    _run_project(proj, {"region": "us"})
    out = tmp_path / "out"
    publish_view(proj, "demo", out, inline_limit=0, precompress=False)
    asked: Counter[str] = Counter()

    class Late(SimpleHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/data/"):
                asked[self.path] += 1
                if asked[self.path] <= misses:
                    self.send_response(404)
                    self.send_header("Cache-Control", "public, max-age=31536000, immutable")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
            super().do_GET()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Late, directory=str(out)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        # Virtual time: the waits between two tries pass at once.
        page = subprocess.run(
            [chrome_bin, "--headless=new", "--no-sandbox", "--disable-gpu", f"--user-data-dir={tmp_path / 'chrome-profile'}",
             "--virtual-time-budget=90000", "--dump-dom", f"http://127.0.0.1:{server.server_port}/"],
            capture_output=True, text=True, encoding="utf-8", timeout=90,
        ).stdout
    finally:
        server.shutdown()
        server.server_close()
    assert asked
    if misses == 2:
        assert "rows=60 sum=1770 top=item_59" in page
        assert set(asked.values()) == {3}
    else:
        assert "rows=60" not in page
        assert max(asked.values()) == 6


def test_publish_view_renders_in_chrome_and_origin_fallback(tmp_path, monkeypatch):
    chrome_bin = os.environ.get("EXUVIA_TEST_CHROME")
    if not chrome_bin or not Path(chrome_bin).is_file():
        pytest.skip("EXUVIA_TEST_CHROME is not set")

    import threading
    import uvicorn
    import websockets

    proj = _make_sample_project(tmp_path / "proj")
    _run_project(proj, {"region": "us"})
    _run_project(proj, {"region": "eu"})

    out_static = tmp_path / "srv-static"
    publish_view(proj, "demo", out_static, server=True, inline_limit=512, param_sets=[{"region": "eu"}])

    # Also set up a dynamic-SQL view backed by a live Exuvia origin server (#639).
    proj_dyn = _make_sample_project(tmp_path / "proj-dyn", dynamic_sql=True)
    _run_project(proj_dyn)
    origin_port = _free_port()
    monkeypatch.setenv("EXUVIA_CORS_ORIGINS", "*")
    monkeypatch.setenv("EXUVIA_PUBLIC_VIEW_CACHE", "1")
    origin_app = create_app(proj_dyn)
    origin_srv = uvicorn.Server(uvicorn.Config(origin_app, host="127.0.0.1", port=origin_port, log_level="error"))
    origin_thread = threading.Thread(target=origin_srv.run, daemon=True)
    origin_thread.start()

    out_dyn = tmp_path / "srv-dyn"
    publish_view(proj_dyn, "demo", out_dyn, server=True, origin_url=f"http://127.0.0.1:{origin_port}")

    static_port = _free_port()
    dyn_port = _free_port()
    cdp_port = _free_port()
    node = shutil.which("node") or "node"
    p_static = subprocess.Popen([node, str(out_static / "server.mjs")], cwd=out_static, env={**os.environ, "PORT": str(static_port), "HOST": "127.0.0.1"})
    p_dyn = subprocess.Popen([node, str(out_dyn / "server.mjs")], cwd=out_dyn, env={**os.environ, "PORT": str(dyn_port), "HOST": "127.0.0.1"})
    chrome_proc = subprocess.Popen(
        [
            chrome_bin,
            "--headless=new",
            "--no-sandbox",
            "--disable-gpu",
            f"--remote-debugging-port={cdp_port}",
            f"--user-data-dir={tmp_path / 'chrome-profile'}",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    try:
        for url in (
            f"http://127.0.0.1:{static_port}/healthz",
            f"http://127.0.0.1:{dyn_port}/healthz",
            f"http://127.0.0.1:{origin_port}/api/config",
            f"http://127.0.0.1:{cdp_port}/json/version",
        ):
            deadline = time.monotonic() + 15.0
            while time.monotonic() < deadline:
                try:
                    if httpx.get(url, timeout=1.0).status_code == 200:
                        break
                except httpx.HTTPError:
                    time.sleep(0.05)
            else:
                raise AssertionError(f"Service did not start: {url}")

        async def check_pages() -> None:
            targets = httpx.get(f"http://127.0.0.1:{cdp_port}/json/list", timeout=5.0).json()
            ws_url = next(t["webSocketDebuggerUrl"] for t in targets if t.get("type") == "page")
            async with websockets.connect(ws_url, max_size=4 * 1024 * 1024) as ws:
                seq = 0
                errors: list[str] = []

                async def cdp(method: str, params: dict | None = None) -> dict:
                    nonlocal seq
                    seq += 1
                    cid = seq
                    await ws.send(json.dumps({"id": cid, "method": method, "params": params or {}}))
                    while True:
                        msg = json.loads(await ws.recv())
                        if msg.get("method") == "Runtime.exceptionThrown":
                            errors.append(str(msg["params"]))
                        elif msg.get("method") == "Runtime.consoleAPICalled" and msg["params"].get("type") == "error":
                            errors.append(str(msg["params"]))
                        if msg.get("id") == cid:
                            return msg.get("result", {})

                await cdp("Page.enable")
                await cdp("Runtime.enable")

                async def wait_text(js: str, expected: str) -> str:
                    deadline = time.monotonic() + 10.0
                    last = ""
                    while time.monotonic() < deadline:
                        r = await cdp("Runtime.evaluate", {"expression": js, "returnByValue": True})
                        last = str((r.get("result") or {}).get("value") or "")
                        if expected in last:
                            return last
                        await asyncio.sleep(0.05)
                    raise AssertionError(f"Expected {expected!r} in {last!r}; errors={errors}")

                # 1. Static published view (default US params)
                await cdp("Page.navigate", {"url": f"http://127.0.0.1:{static_port}/"})
                txt = await wait_text("document.getElementById('summary')?.textContent || ''", "rows=60 sum=1770 top=item_59 doc=Methodology")
                assert "rows=60" in txt
                assert not errors

                # 2. Switch to exported EU parameter set via URL query param
                await cdp("Page.navigate", {"url": f"http://127.0.0.1:{static_port}/?region=eu"})
                txt_eu = await wait_text("document.getElementById('summary')?.textContent || ''", "sum=17700")
                assert "rows=60" in txt_eu
                assert not errors

                # 3. Dynamic useQuery(sql) view hitting live origin GET /api/views/demo/query
                await cdp("Page.navigate", {"url": f"http://127.0.0.1:{dyn_port}/"})
                await wait_text("document.querySelector('ul')?.textContent || ''", "item_59:59")
                assert not errors

        asyncio.run(check_pages())
    finally:
        origin_srv.should_exit = True
        origin_thread.join(timeout=5)
        for p in (p_static, p_dyn, chrome_proc):
            p.terminate()
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()

