"""Unit, integration, object-store range-read, retention, and app-policy security tests for declarative node search."""

from __future__ import annotations

import asyncio
import http.server
import json
import re
import socketserver
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from exuvia import auth, retention
from exuvia.artifacts import ProxySigning, S3Store, artifact_key
from exuvia.project import Project
from exuvia.search_index import (
    ArtifactStoreRangeSource,
    SearchConfigError,
    choose_backend,
    evict_search_cache,
    execute_search,
    normalize_search_config,
)
from exuvia.server import create_app
from exuvia.workspace import Workspace


def _make_search_project(tmp_path: Path, *, mode: str = "parquet", phrases: bool = True) -> Path:
    root = tmp_path / f"proj_{mode}_{int(phrases)}"
    (root / "nodes").mkdir(parents=True)
    (root / "exuvia.json").write_text(json.dumps({"name": "Search Test"}), encoding="utf-8")
    (root / "nodes" / "docs.py").write_text(
        f'''"""Searchable test documents."""
import exuvia
import pandas as pd


@exuvia.node(
    key="doc_id",
    search={{
        "text": {{"title": 2.5, "body": 1.0}},
        "filters": ["tenant", "year"],
        "phrases": {phrases!r},
        "mode": {mode!r},
        "rg_rows": 512,
    }},
)
def docs():
    return pd.DataFrame([
        {{
            "doc_id": 1,
            "tenant": "alice",
            "year": 2025,
            "secret_note": "classified zebra payload",
            "title": "Supply chain overview",
            "body": "Global supply chain disruption hit wafer capacity err-4012.",
        }},
        {{
            "doc_id": 2,
            "tenant": "alice",
            "year": 2023,
            "secret_note": "ordinary note",
            "title": "Quarterly supply update",
            "body": "Our supply report covers chain logistics and unrelated disruption notes.",
        }},
        {{
            "doc_id": 3,
            "tenant": "bob",
            "year": 2025,
            "secret_note": "bob confidential alpha",
            "title": "Wafer foundry capacity",
            "body": "Severe supply chain disruption across offshore lithography fabs.",
        }},
        {{
            "doc_id": 4,
            "tenant": "bob",
            "year": 2024,
            "secret_note": "normal memo",
            "title": "Credit liquidity review",
            "body": "Interest rate swap hedging and covenant breach waiver details.",
        }},
    ])
''',
        encoding="utf-8",
    )
    return root


def test_normalize_search_config_and_auto_tiering() -> None:
    assert normalize_search_config(None) is None
    assert normalize_search_config("body") == {
        "text": {"body": 1.0},
        "filters": [],
        "phrases": False,
        "mode": "auto",
        "rg_rows": 20_000,
    }
    cfg = normalize_search_config({"text": {"title": 3, "body": 1}, "filters": ["year"], "phrases": True})
    assert cfg is not None
    assert cfg["text"] == {"title": 3.0, "body": 1.0}
    assert choose_backend(cfg, 100) == "scan"
    assert choose_backend(cfg, 10_000) == "parquet"
    assert choose_backend(cfg, 25_000, remote_store=True) == "split"
    assert choose_backend(cfg, 120_000, remote_store=False) == "split"
    assert choose_backend({**cfg, "mode": "split"}, 10) == "split"

    with pytest.raises(SearchConfigError):
        normalize_search_config({"text": []})
    with pytest.raises(SearchConfigError):
        normalize_search_config({"text": "body", "mode": "bogus"})
    with pytest.raises(SearchConfigError):
        normalize_search_config({"text": {"body": -1}})
    with pytest.raises(SearchConfigError):
        normalize_search_config({"text": "body", "unknown_knob": 1})


def test_sql_node_search_header_and_store_view_rejection(tmp_path: Path) -> None:
    root = tmp_path / "sql_proj"
    (root / "nodes").mkdir(parents=True)
    (root / "exuvia.json").write_text(json.dumps({"name": "SQL Search"}), encoding="utf-8")
    (root / "nodes" / "notes.sql").write_text(
        '-- Searchable SQL notes\n'
        '-- search: {"text": ["title", "body"], "filters": ["tag"], "mode": "parquet", "phrases": true}\n'
        "select 1 as id, 'ops' as tag, 'Outage postmortem' as title, 'Zero day vulnerability patched quickly' as body\n"
        "union all\n"
        "select 2 as id, 'fin' as tag, 'Zero budget day' as title, 'Vulnerability audit completed' as body\n",
        encoding="utf-8",
    )
    (root / "nodes" / "bad_view.sql").write_text(
        "-- store: view\n-- search: body\nselect 'hello' as body\n",
        encoding="utf-8",
    )

    g = Project(root).load()
    assert g.nodes["notes"].search is not None
    assert g.nodes["notes"].search["mode"] == "parquet"
    assert g.nodes["bad_view"].parse_error is not None

    async def run_and_search() -> dict:
        ws = Workspace(root)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            out = await ws.run(["notes"], cascade=False)
            assert out["notes"]["status"] == "success", out["notes"]
            assert out["notes"]["search_index"]["backend"] == "parquet"
            return ws.search("notes", '"zero day vulnerability"')
        finally:
            ws.store.close()

    res = asyncio.run(run_and_search())
    assert res["backend"] == "parquet"
    assert [h["row"]["id"] for h in res["hits"]] == [1]


@pytest.mark.parametrize("mode", ["scan", "parquet", "split"])
def test_search_backends_bm25_phrase_filters_and_snippets(tmp_path: Path, mode: str) -> None:
    root = _make_search_project(tmp_path, mode=mode, phrases=True)

    async def run_all() -> tuple[dict, dict, dict, dict, dict]:
        ws = Workspace(root)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            out = await ws.run(["docs"], cascade=False)
            assert out["docs"]["status"] == "success", out["docs"]
            assert out["docs"]["search_index"]["backend"] == mode

            # 1. Multi-term BM25F: title boost puts doc 3 ("Wafer foundry capacity") ahead of body-only doc 1.
            r_wafer = ws.search("docs", "wafer")
            # 2. Exact identifier lookup (hyphenated code).
            r_code = ws.search("docs", "err-4012")
            # 3. Exact quoted phrase distinguishes adjacent phrase (docs 1 & 3) from scattered decoy (doc 2).
            r_phrase = ws.search("docs", '"supply chain disruption"')
            # 4. Pre-ranking structured filters (eq + gte).
            r_filt = ws.search("docs", "supply chain", filters={"tenant": "alice", "year": {"gte": 2024}})
            # 5. Undeclared filter column rejected.
            with pytest.raises(SearchConfigError):
                ws.search("docs", "wafer", filters={"secret_note": "x"})
            # 6. Snippet present.
            r_snip = ws.search("docs", "covenant breach", snippets=True)
            return r_wafer, r_code, r_phrase, r_filt, r_snip
        finally:
            ws.store.close()

    r_wafer, r_code, r_phrase, r_filt, r_snip = asyncio.run(run_all())
    assert r_wafer["backend"] == mode
    assert r_wafer["hits"][0]["row"]["doc_id"] == 3
    assert [h["row"]["doc_id"] for h in r_code["hits"]] == [1]
    assert {h["row"]["doc_id"] for h in r_phrase["hits"]} == {1, 3}
    assert [h["row"]["doc_id"] for h in r_filt["hits"]] == [1]
    assert r_snip["hits"][0]["row"]["doc_id"] == 4
    assert "covenant" in (r_snip["hits"][0].get("snippet") or "").lower()


def test_phrase_search_rejected_when_phrases_disabled(tmp_path: Path) -> None:
    root = _make_search_project(tmp_path, mode="split", phrases=False)

    async def run_check() -> None:
        ws = Workspace(root)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            out = await ws.run(["docs"], cascade=False)
            assert out["docs"]["status"] == "success"
            with pytest.raises(SearchConfigError, match="phrases=True"):
                ws.search("docs", '"supply chain"')
        finally:
            ws.store.close()

    asyncio.run(run_check())


def test_remote_artifact_store_range_gets_for_binary_split(tmp_path: Path) -> None:
    """S3Store.get_range/get_suffix should query a remote .search.xvs split without downloading it whole."""
    root = _make_search_project(tmp_path, mode="split", phrases=True)

    async def build_local() -> tuple[str, Path, Path]:
        ws = Workspace(root)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            out = await ws.run(["docs"], cascade=False)
            run = out["docs"]
            assert run["status"] == "success"
            si = run["search_index"]
            assert si["backend"] == "split" and si["rel_path"]
            return run["id"], root / run["artifact_path"], root / si["rel_path"]
        finally:
            ws.store.close()

    run_id, data_path, split_path = asyncio.run(build_local())
    split_bytes = split_path.read_bytes()
    split_size = len(split_bytes)
    rel_split = split_path.relative_to(root).as_posix()
    obj_key = artifact_key(root.name, rel_split)
    assert obj_key is not None

    # Serve the split over a metered HTTP/1.1 Range server emulating an S3 bucket/proxy.
    stats = {"gets": 0, "bytes": 0}
    lock = threading.Lock()
    expected_path = f"/test-bucket/{obj_key}"

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        disable_nagle_algorithm = True

        def log_message(self, format: str, *args: object) -> None:
            pass

        def do_GET(self) -> None:
            if self.path != expected_path:
                self.send_error(404)
                return
            rng = self.headers.get("Range") or ""
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if not m:
                self.send_error(400)
                return
            s_str, e_str = m.groups()
            if s_str == "" and e_str != "":
                start = max(0, split_size - int(e_str))
                end = split_size - 1
            else:
                start = int(s_str)
                end = int(e_str) if e_str else split_size - 1
            end = min(end, split_size - 1)
            chunk = split_bytes[start : end + 1]
            with lock:
                stats["gets"] += 1
                stats["bytes"] += len(chunk)
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{split_size}")
            self.send_header("Content-Length", str(len(chunk)))
            self.end_headers()
            self.wfile.write(chunk)

    class _Srv(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True
        allow_reuse_address = True

    srv = _Srv(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    store = S3Store(
        bucket="test-bucket",
        prefix="",
        region="us-east-1",
        endpoint=f"http://127.0.0.1:{port}",
        credentials=ProxySigning(),
    )
    evict_search_cache()
    try:
        src = ArtifactStoreRangeSource(store, obj_key)
        meta = {
            "backend": "split",
            "config": normalize_search_config({"text": {"title": 2.5, "body": 1.0}, "filters": ["tenant", "year"], "phrases": True, "mode": "split"}),
        }
        res = execute_search(
            node="docs",
            run_id=run_id,
            search_meta=meta,
            data_sources=[str(data_path)],
            data_remote=False,
            q="err-4012",
            split_source=src,
        )
        assert [h["row"]["doc_id"] for h in res["hits"]] == [1]
        assert stats["gets"] >= 1
        # Warm query reuses cached footer & dict block -> even fewer GETs!
        first_gets = stats["gets"]
        res2 = execute_search(
            node="docs",
            run_id=run_id,
            search_meta=meta,
            data_sources=[str(data_path)],
            data_remote=False,
            q="err-4012",
            split_source=src,
        )
        assert [h["row"]["doc_id"] for h in res2["hits"]] == [1]
        assert stats["gets"] - first_gets == 1  # only the posting range GET!
    finally:
        store.close()
        srv.shutdown()
        srv.server_close()


def test_retention_expires_superseded_search_sidecar(tmp_path: Path) -> None:
    root = _make_search_project(tmp_path, mode="split", phrases=False)

    async def run_twice() -> tuple[dict, dict]:
        ws = Workspace(root)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            r1 = (await ws.run(["docs"], cascade=False))["docs"]
            # Modify doc content so run 2 produces a new content-addressed artifact & search sidecar.
            src = (root / "nodes" / "docs.py").read_text(encoding="utf-8").replace("err-4012", "err-9999")
            (root / "nodes" / "docs.py").write_text(src, encoding="utf-8")
            ws.graph = ws.project.load()
            r2 = (await ws.run(["docs"], cascade=False))["docs"]
            return r1, r2
        finally:
            ws.store.close()

    r1, r2 = asyncio.run(run_twice())
    side1 = root / r1["search_index"]["rel_path"]
    side2 = root / r2["search_index"]["rel_path"]
    assert side1.is_file() and side2.is_file() and side1 != side2

    ws = Workspace(root)
    try:
        retention.apply_retention(ws, policy={"keep_versions": 1})
        assert not side1.exists(), "superseded search sidecar should be reclaimed"
        assert side2.is_file(), "current search sidecar must be protected"
        with pytest.raises(retention.OutputExpiredError):
            ws.search("docs", "err-4012", run_id=r1["id"])
        res_cur = ws.search("docs", "err-9999")
        assert [h["row"]["doc_id"] for h in res_cur["hits"]] == [1]
    finally:
        ws.store.close()


def test_http_search_and_app_policy_enforcement(tmp_path: Path) -> None:
    """Verify /nodes/{name}/search, /views/{name}/search/{node}, and fail-closed app_policy enforcement."""
    root = _make_search_project(tmp_path, mode="split", phrases=True)
    # Add a view reading `docs` plus an unreferenced node `other`.
    (root / "nodes" / "other.py").write_text(
        'import exuvia, pandas as pd\n@exuvia.node(search="body")\ndef other():\n    return pd.DataFrame([{"body": "secret"}])\n',
        encoding="utf-8",
    )
    view_dir = root / "views" / "desk"
    view_dir.mkdir(parents=True)
    (view_dir / "view.json").write_text(
        json.dumps({"title": "Desk", "runtime": "react", "entry": "App.tsx", "reads": ["docs"]}),
        encoding="utf-8",
    )
    (view_dir / "App.tsx").write_text("export default function App() { return null; }\n", encoding="utf-8")

    # Run nodes first.
    async def build() -> None:
        ws = Workspace(root)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            out = await ws.run(["docs", "other"], cascade=False)
            assert out["docs"]["status"] == "success"
            assert out["other"]["status"] == "success"
        finally:
            ws.store.close()

    asyncio.run(build())

    # Test plain project HTTP endpoints + view read boundary + agent tool.
    app = create_app(root)
    with TestClient(app) as client:
        resp = client.post("/api/nodes/docs/search", json={"q": '"supply chain disruption"'})
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["backend"] == "split"
        assert {h["row"]["doc_id"] for h in data["hits"]} == {1, 3}

        # View can search `docs` (in reads), but gets 403 on `other` (not in reads).
        v_ok = client.post("/api/views/desk/search/docs", json={"q": "wafer"})
        assert v_ok.status_code == 200
        v_bad = client.post("/api/views/desk/search/other", json={"q": "secret"})
        assert v_bad.status_code == 403

        # Undeclared filter column returns 400.
        bad_f = client.post("/api/nodes/docs/search", json={"q": "wafer", "filters": {"secret_note": "x"}})
        assert bad_f.status_code == 400

    # Test server-enforced app_policy row_filter + column hiding + aggregate denial directly via policy_search_scope.
    from exuvia.app_policy import PolicyDeniedError, evaluate_policy, normalize_policy, policy_search_scope

    ws = Workspace(root)
    try:
        pid = root.name
        # Policy: authenticated readers get row_filter tenant == identity.uid and CANNOT see secret_note or title.
        raw_policy = {
            "identity": "uid",
            "roles": {
                "reader": {
                    "outputs": {
                        "docs": {
                            "mode": "row_filter",
                            "column": "tenant",
                            "match_identity": True,
                            "allow_columns": ["doc_id", "tenant", "year", "body"],
                        },
                        "other": {
                            "mode": "aggregate",
                            "group_by": [],
                            "metrics": [{"name": "n", "op": "count"}],
                        },
                    },
                }
            },
        }
        norm_policy = normalize_policy(raw_policy, graph=ws.graph, approved_reads=frozenset({"docs", "other"}))
        policy_rec = {"version": 1, "policy": norm_policy}
        alice_ident = auth.Identity(uid="alice", user="Alice", email="alice@example.com", role="viewer", method="session")
        bob_ident = auth.Identity(uid="bob", user="Bob", email="bob@example.com", role="viewer", method="session")

        rp_alice = evaluate_policy(
            ws, pid, "desk", policy_rec, frozenset({"docs", "other"}), frozenset(), alice_ident, frozenset({"reader"}), {}
        )
        rp_bob = evaluate_policy(
            ws, pid, "desk", policy_rec, frozenset({"docs", "other"}), frozenset(), bob_ident, frozenset({"reader"}), {}
        )

        # Alice searching "supply chain disruption" sees ONLY doc 1 (not bob's doc 3), even with limit=1!
        a_docs, a_cols = policy_search_scope(ws, rp_alice, "docs")
        res_a = ws.search("docs", '"supply chain disruption"', limit=1, allowed_doc_ids=a_docs, allowed_columns=a_cols)
        assert res_a["total_hits"] == 1
        assert [h["row"]["doc_id"] for h in res_a["hits"]] == [1]
        assert "secret_note" not in res_a["hits"][0]["row"]
        assert "title" not in res_a["hits"][0]["row"]

        # Bob searching "supply chain disruption" sees ONLY doc 3 (not alice's doc 1).
        b_docs, b_cols = policy_search_scope(ws, rp_bob, "docs")
        res_b = ws.search("docs", '"supply chain disruption"', limit=1, allowed_doc_ids=b_docs, allowed_columns=b_cols)
        assert res_b["total_hits"] == 1
        assert [h["row"]["doc_id"] for h in res_b["hits"]] == [3]

        # Word "overview" exists ONLY in hidden `title` column of doc 1 -> must return 0 hits!
        res_hidden = ws.search("docs", "overview", allowed_doc_ids=a_docs, allowed_columns=a_cols)
        assert res_hidden["total_hits"] == 0
        assert res_hidden["hits"] == []

        # Aggregate-only output refuses row search (fail closed).
        with pytest.raises(PolicyDeniedError):
            policy_search_scope(ws, rp_alice, "other")
    finally:
        ws.store.close()


def test_agent_search_data_tool(tmp_path: Path) -> None:
    from exuvia.agent import Agent

    root = _make_search_project(tmp_path, mode="parquet", phrases=True)

    async def run_tool() -> tuple[bool, str]:
        ws = Workspace(root)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            await ws.run(["docs"], cascade=False)
            agent = Agent(ws)
            ok, text, _ = await agent._tool_search_data(
                "search_data",
                {"node": "docs", "q": "err-4012", "limit": 5},
                "test",
            )
            return ok, text
        finally:
            ws.store.close()

    ok, text = asyncio.run(run_tool())
    assert ok, text
    payload = json.loads(text)
    assert payload["backend"] == "parquet"
    assert [h["row"]["doc_id"] for h in payload["hits"]] == [1]


def test_partitioned_node_search_index(tmp_path: Path) -> None:
    """Partitioned nodes with search=... build and update their search sidecar across multi-partition commits."""
    root = tmp_path / "part_search"
    (root / "nodes").mkdir(parents=True)
    (root / "exuvia.json").write_text(json.dumps({"name": "Part Search"}), encoding="utf-8")
    (root / "nodes" / "logs.py").write_text(
        '''import exuvia, pandas as pd

@exuvia.node(
    partition_by="day",
    key="id",
    search={"text": "msg", "filters": ["day"], "mode": "split", "phrases": True},
)
def logs():
    return pd.DataFrame([
        {"day": "2026-01-01", "id": 1, "msg": "primary database failover completed err-7001"},
        {"day": "2026-01-02", "id": 2, "msg": "secondary replica lag cleared cleanly"},
    ])
''',
        encoding="utf-8",
    )

    async def run_part() -> dict:
        ws = Workspace(root)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            out = await ws.run(["logs"], cascade=False)
            assert out["logs"]["status"] == "success", out["logs"]
            assert out["logs"]["search_index"]["backend"] == "split"
            return ws.search("logs", '"database failover"', filters={"day": "2026-01-01"})
        finally:
            ws.store.close()

    res = asyncio.run(run_part())
    assert [h["row"]["id"] for h in res["hits"]] == [1]


def test_concurrent_searches_isolated_across_parquet_files(tmp_path: Path) -> None:
    """Concurrent searches sharing outputs.reader() must never cross-contaminate results."""
    import concurrent.futures

    from exuvia import outputs

    outputs.reset_readers()
    root_a = tmp_path / "iso_a"
    root_b = tmp_path / "iso_b"
    for root, secret in [(root_a, "ALPHA_ONLY_SECRET"), (root_b, "BETA_ONLY_SECRET")]:
        (root / "nodes").mkdir(parents=True)
        (root / "exuvia.json").write_text(json.dumps({"name": root.name}), encoding="utf-8")
        (root / "nodes" / "docs.py").write_text(
            f'import exuvia, pandas as pd\n'
            f'@exuvia.node(search={{"text": "body", "filters": ["tag"], "mode": "parquet"}})\n'
            f'def docs():\n'
            f'    return pd.DataFrame([{{"id": 1, "tag": "t", "body": "common {secret}"}}])\n',
            encoding="utf-8",
        )

    async def build(root: Path) -> None:
        ws = Workspace(root)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            assert (await ws.run(["docs"], cascade=False))["docs"]["status"] == "success"
        finally:
            ws.store.close()

    asyncio.run(build(root_a))
    asyncio.run(build(root_b))

    ws_a, ws_b = Workspace(root_a), Workspace(root_b)
    try:
        def _worker(i: int) -> None:
            ws, expected = (ws_a, "ALPHA_ONLY_SECRET") if i % 2 == 0 else (ws_b, "BETA_ONLY_SECRET")
            res = ws.search("docs", "common")
            assert len(res["hits"]) == 1
            assert expected in res["hits"][0]["row"]["body"]

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            futs = [ex.submit(_worker, i) for i in range(40)]
            for f in futs:
                f.result()
    finally:
        ws_a.store.close()
        ws_b.store.close()
        outputs.reset_readers()


def test_share_link_blocked_from_tools_search_data_under_app_policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Anonymous viewer share links must get 403 on /api/tools/search_data when an app policy protects the project."""
    from exuvia.app_policy import normalize_policy
    from exuvia.server import create_hub_app

    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_API_TOKEN", "admin-secret-token")

    hub_root = tmp_path / "hub_link"
    proj_root = hub_root / "acme"
    (proj_root / "nodes").mkdir(parents=True)
    (proj_root / "exuvia.json").write_text(json.dumps({"name": "acme"}), encoding="utf-8")
    (proj_root / "nodes" / "docs.py").write_text(
        'import exuvia, pandas as pd\n'
        '@exuvia.node(search={"text": "body", "filters": ["tenant"], "mode": "split"})\n'
        'def docs():\n'
        '    return pd.DataFrame([\n'
        '        {"id": 1, "tenant": "alice", "secret": "ALICE_SSN", "body": "wafer supply"},\n'
        '        {"id": 2, "tenant": "bob", "secret": "BOB_SSN", "body": "wafer supply"},\n'
        '    ])\n',
        encoding="utf-8",
    )
    vdir = proj_root / "views" / "desk"
    vdir.mkdir(parents=True)
    (vdir / "view.json").write_text(
        json.dumps({"title": "Desk", "runtime": "react", "entry": "App.tsx", "reads": ["docs"]}),
        encoding="utf-8",
    )
    (vdir / "App.tsx").write_text("export default function App(){return null;}\n", encoding="utf-8")

    async def build() -> None:
        ws = Workspace(proj_root)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            assert (await ws.run(["docs"], cascade=False))["docs"]["status"] == "success"
        finally:
            ws.store.close()

    asyncio.run(build())

    app = create_hub_app(hub_root)
    with TestClient(app) as client:
        hub = app.state.hub
        ws_ctx = asyncio.run(hub.get("acme"))
        hub.app_access.set_approved_outputs("acme", "desk", ["docs"], [], approved_by="admin", approved_by_user="admin")
        pol = normalize_policy(
            {
                "identity": "uid",
                "roles": {
                    "reader": {
                        "outputs": {
                            "docs": {
                                "mode": "row_filter",
                                "column": "tenant",
                                "match_identity": True,
                                "allow_columns": ["id", "tenant", "body"],
                            }
                        }
                    }
                },
            },
            graph=ws_ctx.ws.graph,
            approved_reads=frozenset({"docs"}),
        )
        hub.app_access.set_policy("acme", "desk", pol, updated_by="admin", updated_by_user="admin")
        _, link_token = hub.sharing.create_link("acme", "public-viewer")
        r_redeem = client.get(f"/s/{link_token}", follow_redirects=False)
        assert r_redeem.status_code in (200, 302, 303, 307)

        assert client.post("/p/acme/api/nodes/docs/search", json={"q": "wafer"}).status_code == 403
        assert client.post("/p/acme/api/views/desk/search/docs", json={"q": "wafer"}).status_code == 403
        assert client.post("/p/acme/api/tools/search_data", json={"node": "docs", "q": "wafer"}).status_code == 403


def test_policy_search_scope_pins_run_id_against_toctou(tmp_path: Path) -> None:
    """policy_search_scope(..., return_run_id=True) must pin the evaluated run so a newer commit cannot shift doc_ids."""
    from exuvia.app_policy import evaluate_policy, normalize_policy, policy_search_scope

    root = tmp_path / "toctou_pin"
    (root / "nodes").mkdir(parents=True)
    (root / "exuvia.json").write_text(json.dumps({"name": "toctou"}), encoding="utf-8")
    (root / "nodes" / "docs.py").write_text(
        'import exuvia, pandas as pd\n'
        '@exuvia.node(search={"text": "body", "filters": ["tenant"], "mode": "split"})\n'
        'def docs():\n'
        '    return pd.DataFrame([\n'
        '        {"id": 1, "tenant": "alice", "body": "phoenix alice"},\n'
        '        {"id": 2, "tenant": "bob", "body": "phoenix bob"},\n'
        '    ])\n',
        encoding="utf-8",
    )

    async def run_check() -> None:
        ws = Workspace(root)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            r1 = (await ws.run(["docs"], cascade=False))["docs"]["id"]
            pol = normalize_policy(
                {"identity": "uid", "roles": {"r": {"outputs": {"docs": {"mode": "row_filter", "column": "tenant", "match_identity": True}}}}},
                graph=ws.graph,
                approved_reads=frozenset({"docs"}),
            )
            alice = auth.Identity(uid="alice", user="Alice", email="a@example.com", role="viewer", method="session")
            rp = evaluate_policy(ws, root.name, "v", {"version": 1, "policy": pol}, frozenset({"docs"}), frozenset(), alice, frozenset({"r"}), {})
            pinned_run_id, allowed_docs, allowed_cols = policy_search_scope(ws, rp, "docs", return_run_id=True)
            assert pinned_run_id == r1
            assert allowed_docs == {0}

            # Commit Run 2 with Bob at doc_id 0.
            (root / "nodes" / "docs.py").write_text(
                'import exuvia, pandas as pd\n'
                '@exuvia.node(search={"text": "body", "filters": ["tenant"], "mode": "split"})\n'
                'def docs():\n'
                '    return pd.DataFrame([\n'
                '        {"id": 2, "tenant": "bob", "body": "phoenix TOP_SECRET_BOB"},\n'
                '        {"id": 1, "tenant": "alice", "body": "phoenix alice"},\n'
                '    ])\n',
                encoding="utf-8",
            )
            ws.graph = ws.project.load()
            await ws.run(["docs"], cascade=False)

            res = ws.search("docs", "phoenix", run_id=pinned_run_id, allowed_doc_ids=allowed_docs, allowed_columns=allowed_cols)
            assert len(res["hits"]) == 1
            assert res["hits"][0]["row"]["tenant"] == "alice"
            assert "TOP_SECRET_BOB" not in res["hits"][0]["row"]["body"]
        finally:
            ws.store.close()

    asyncio.run(run_check())


@pytest.mark.parametrize("mode", ["parquet", "split"])
def test_policy_restricted_search_has_no_global_idf_side_channel(tmp_path: Path, mode: str) -> None:
    """Restricted readers must get identical BM25 scores regardless of terms inside hidden rows."""
    from exuvia.app_policy import evaluate_policy, normalize_policy, policy_search_scope

    def _alice_score(bob_has_secret: bool) -> float:
        sub = tmp_path / f"idf_{mode}_{int(bob_has_secret)}"
        (sub / "nodes").mkdir(parents=True)
        (sub / "exuvia.json").write_text(json.dumps({"name": sub.name}), encoding="utf-8")
        bob_word = "merger_codename_zeus" if bob_has_secret else "unrelated_filler"
        (sub / "nodes" / "docs.py").write_text(
            f'import exuvia, pandas as pd\n'
            f'@exuvia.node(search={{"text": "body", "mode": {mode!r}}})\n'
            f'def docs():\n'
            f'    rows = [{{"id": 0, "tenant": "alice", "body": "merger_codename_zeus baseline"}}]\n'
            f'    for i in range(1, 20):\n'
            f'        rows.append({{"id": i, "tenant": "bob", "body": "{bob_word} baseline"}})\n'
            f'    return pd.DataFrame(rows)\n',
            encoding="utf-8",
        )

        async def go() -> float:
            ws = Workspace(sub)
            try:
                ws.bus.bind(asyncio.get_running_loop())
                assert (await ws.run(["docs"], cascade=False))["docs"]["status"] == "success"
                pol = normalize_policy(
                    {"identity": "uid", "roles": {"r": {"outputs": {"docs": {"mode": "row_filter", "column": "tenant", "match_identity": True}}}}},
                    graph=ws.graph,
                    approved_reads=frozenset({"docs"}),
                )
                alice = auth.Identity(uid="alice", user="Alice", email="a@example.com", role="viewer", method="session")
                rp = evaluate_policy(ws, sub.name, "v", {"version": 1, "policy": pol}, frozenset({"docs"}), frozenset(), alice, frozenset({"r"}), {})
                run_id, a_docs, a_cols = policy_search_scope(ws, rp, "docs", return_run_id=True)
                res = ws.search("docs", "merger_codename_zeus", run_id=run_id, allowed_doc_ids=a_docs, allowed_columns=a_cols)
                assert len(res["hits"]) == 1
                return float(res["hits"][0]["score"])
            finally:
                ws.store.close()

        return asyncio.run(go())

    assert _alice_score(False) == pytest.approx(_alice_score(True), rel=1e-9, abs=1e-9)


def test_clear_restricted_outputs_deletes_private_search_sidecars(tmp_path: Path) -> None:
    """Clearing restricted outputs for a user must delete their private search sidecars from disk."""
    root = tmp_path / "restricted_sidecar"
    (root / "nodes").mkdir(parents=True)
    (root / "exuvia.json").write_text(json.dumps({"name": "restricted"}), encoding="utf-8")
    (root / "nodes" / "docs.py").write_text(
        'import exuvia, pandas as pd\n'
        '@exuvia.node(search={"text": "body", "mode": "split"})\n'
        'def docs():\n'
        '    return pd.DataFrame([{"id": 1, "body": "alice private oauth token payload"}])\n',
        encoding="utf-8",
    )

    async def run_check() -> None:
        ws = Workspace(root)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            out = await ws.run(["docs"], cascade=False)
            assert out["docs"]["status"] == "success"
            rid = out["docs"]["id"]
            rel = out["docs"]["search_index"]["rel_path"]
            assert rel and (root / rel).is_file()
            ws.store.update_run(rid, restricted_to_user="alice")
            ws.search("docs", "private oauth")
            ws.clear_restricted_outputs()
            assert not (root / rel).exists()
        finally:
            ws.store.close()

    asyncio.run(run_check())


@pytest.mark.parametrize("mode", ["parquet", "split"])
def test_doc_id_column_collision_and_reserved_filter_names(tmp_path: Path, mode: str) -> None:
    """User tables with `_doc_id` or filters named `doc_id`/`term`/`weight` must not break policy or Parquet index."""
    from exuvia.app_policy import evaluate_policy, normalize_policy, policy_search_scope

    root = tmp_path / f"col_collide_{mode}"
    (root / "nodes").mkdir(parents=True)
    (root / "exuvia.json").write_text(json.dumps({"name": "collide"}), encoding="utf-8")
    (root / "nodes" / "docs.py").write_text(
        f'import exuvia, pandas as pd\n'
        f'@exuvia.node(search={{"text": "body", "filters": ["doc_id", "term", "weight"], "mode": {mode!r}}})\n'
        f'def docs():\n'
        f'    return pd.DataFrame([\n'
        f'        {{"_doc_id": 999, "doc_id": 100, "term": "t1", "weight": 1, "tenant": "bob", "body": "shared alpha"}},\n'
        f'        {{"_doc_id": 0, "doc_id": 200, "term": "t2", "weight": 2, "tenant": "alice", "body": "shared beta"}},\n'
        f'    ])\n',
        encoding="utf-8",
    )

    async def run_check() -> None:
        ws = Workspace(root)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            assert (await ws.run(["docs"], cascade=False))["docs"]["status"] == "success"

            # Filter on column literally named "doc_id", "term", "weight" must work cleanly.
            res_f = ws.search("docs", "shared", filters={"doc_id": 200, "term": "t2", "weight": 2})
            assert [h["row"]["doc_id"] for h in res_f["hits"]] == [200]
            assert res_f["hits"][0]["row"]["_doc_id"] == 0

            # Policy evaluation must not be fooled by user's `_doc_id` column.
            pol = normalize_policy(
                {"identity": "uid", "roles": {"r": {"outputs": {"docs": {"mode": "row_filter", "column": "tenant", "match_identity": True}}}}},
                graph=ws.graph,
                approved_reads=frozenset({"docs"}),
            )
            alice = auth.Identity(uid="alice", user="Alice", email="a@example.com", role="viewer", method="session")
            rp = evaluate_policy(ws, root.name, "v", {"version": 1, "policy": pol}, frozenset({"docs"}), frozenset(), alice, frozenset({"r"}), {})
            run_id, allowed_docs, allowed_cols = policy_search_scope(ws, rp, "docs", return_run_id=True)
            assert allowed_docs == {1}
            res_p = ws.search("docs", "shared", run_id=run_id, allowed_doc_ids=allowed_docs, allowed_columns=allowed_cols)
            assert [h["row"]["tenant"] for h in res_p["hits"]] == ["alice"]
        finally:
            ws.store.close()

    asyncio.run(run_check())


def test_partitioned_search_build_failure_preserves_manifest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """If search index build fails on a partitioned node, existing manifest files must not be overwritten."""
    root = tmp_path / "part_atomic"
    (root / "nodes").mkdir(parents=True)
    (root / "exuvia.json").write_text(json.dumps({"name": "part_atomic"}), encoding="utf-8")
    (root / "nodes" / "logs.py").write_text(
        'import exuvia, pandas as pd\n'
        '@exuvia.node(partition_by="day", key="id", search={"text": "msg", "mode": "split"})\n'
        'def logs():\n'
        '    return pd.DataFrame([{"day": "2026-01-01", "id": 1, "msg": "v1 original"}])\n',
        encoding="utf-8",
    )

    async def run_check() -> None:
        ws = Workspace(root)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            r1 = (await ws.run(["logs"], cascade=False))["logs"]
            assert r1["status"] == "success"
            files_before = list(ws.store.manifest_files("logs", "", r1["version"]))
            assert len(files_before) == 1

            (root / "nodes" / "logs.py").write_text(
                'import exuvia, pandas as pd\n'
                '@exuvia.node(partition_by="day", key="id", search={"text": "msg", "mode": "split"})\n'
                'def logs():\n'
                '    return pd.DataFrame([\n'
                '        {"day": "2026-01-01", "id": 1, "msg": "v2 updated"},\n'
                '        {"day": "2026-01-02", "id": 2, "msg": "v2 day2"},\n'
                '    ])\n',
                encoding="utf-8",
            )
            ws.graph = ws.project.load()

            def _boom(*args, **kwargs):
                raise RuntimeError("simulated search index failure")

            monkeypatch.setattr(ws, "_build_search_index", _boom)
            out2 = await ws.run(["logs"], cascade=False)
            assert out2["logs"]["status"] == "failed"
            assert ws.store.manifest_files("logs", "", r1["version"]) == files_before
            file_rows = ws.store._q("select * from output_files where project=? and node='logs'", (ws.store.scope,))
            assert all(row["since"] == r1["version"] for row in file_rows)
        finally:
            ws.store.close()

    asyncio.run(run_check())


def test_rel_path_traversal_rejected_in_search_and_transfer(tmp_path: Path) -> None:
    """Tampered search_index.rel_path escaping .exuvia/artifacts/ must fail closed in search and transfer import."""
    from exuvia import transfer
    from exuvia.store import open_store

    root = _make_search_project(tmp_path, mode="split", phrases=False)
    outside = tmp_path / "outside.search.xvs"
    outside.write_bytes(b"not-inside-artifacts")

    async def run_check() -> Path:
        ws = Workspace(root)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            out = await ws.run(["docs"], cascade=False)
            run_id = out["docs"]["id"]
            si = dict(out["docs"]["search_index"])
            si["rel_path"] = "../../outside.search.xvs"
            ws.store.update_run(run_id, search_index=si)
            with pytest.raises(PermissionError, match="invalid search index path"):
                ws.search("docs", "wafer")
            rec_db = tmp_path / "tampered_rec.db"
            transfer.dump_records(ws.store, rec_db)
            return rec_db
        finally:
            ws.store.close()

    rec_db = asyncio.run(run_check())

    # Transfer import must also reject escaped rel_path in runs.search_index.
    dst = tmp_path / "dst_escape"
    dst.mkdir()
    (dst / "exuvia.json").write_text(json.dumps({"name": "dst_escape"}), encoding="utf-8")
    st = open_store(Project(dst))
    try:
        with pytest.raises(transfer.TransferError):
            transfer.load_records(rec_db, st)
    finally:
        st.close()


def test_s3_store_chunked_get_range_and_validated_get_suffix() -> None:
    """S3Store.get_range must chunk > part_bytes up to max_bytes, and get_suffix must validate Content-Range & 416."""
    from exuvia.artifacts import ArtifactStoreError

    payload = bytes(range(64))
    mode = {"behavior": "normal"}
    range_calls: list[str] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        disable_nagle_algorithm = True

        def log_message(self, format: str, *args: object) -> None:
            pass

        def do_GET(self) -> None:
            rng = self.headers.get("Range") or ""
            range_calls.append(rng)
            if mode["behavior"] == "empty_416":
                self.send_response(416)
                self.send_header("Content-Range", "bytes */0")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if mode["behavior"] == "bad_suffix_range":
                chunk = payload[:10]
                self.send_response(206)
                self.send_header("Content-Range", "bytes 0-9/100000")
                self.send_header("Content-Length", str(len(chunk)))
                self.end_headers()
                self.wfile.write(chunk)
                return
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            assert m
            s_str, e_str = m.groups()
            if s_str == "" and e_str != "":
                start = max(0, len(payload) - int(e_str))
                end = len(payload) - 1
            else:
                start = int(s_str)
                end = min(int(e_str), len(payload) - 1)
            chunk = payload[start : end + 1]
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(payload)}")
            self.send_header("Content-Length", str(len(chunk)))
            self.end_headers()
            self.wfile.write(chunk)

    class _Srv(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True
        allow_reuse_address = True

    srv = _Srv(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    store = S3Store(
        bucket="test-bucket",
        prefix="",
        region="us-east-1",
        endpoint=f"http://127.0.0.1:{port}",
        credentials=ProxySigning(),
        part_bytes=16,
    )
    try:
        # Chunked range read: inclusive bytes 4..43 (40 bytes) across part_bytes=16 -> 3 requests, exact bytes.
        got = store.get_range("k", 4, 43, max_bytes=64)
        assert got == payload[4:44]
        assert len(range_calls) == 3

        # Request exceeding max_bytes must be rejected.
        with pytest.raises(ArtifactStoreError, match="max_bytes"):
            store.get_range("k", 0, 100, max_bytes=64)

        # Suffix read on small object (< 65536) succeeds.
        assert store.get_suffix("k", 65536) == payload

        # 416 on empty object returns b"".
        mode["behavior"] = "empty_416"
        assert store.get_suffix("k", 65536) == b""

        # Forged/truncated Content-Range on suffix read raises ArtifactStoreError.
        mode["behavior"] = "bad_suffix_range"
        with pytest.raises(ArtifactStoreError, match="Content-Range"):
            store.get_suffix("k", 65536)
    finally:
        store.close()
        srv.shutdown()
        srv.server_close()


def test_transfer_full_export_and_import_preserves_search_sidecar(tmp_path: Path) -> None:
    """Full project export/import must preserve .search.xvs sidecars so search works after import."""
    from exuvia import transfer
    from exuvia.store import open_store

    src = _make_search_project(tmp_path / "src", mode="split", phrases=True)

    async def build_and_export() -> tuple[Path, str]:
        ws = Workspace(src)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            out = await ws.run(["docs"], cascade=False)
            assert out["docs"]["status"] == "success"
            zpath, _, _ = transfer.build(ws, "full", project_id="src")
            return zpath, str(out["docs"]["search_index"]["rel_path"])
        finally:
            ws.store.close()

    zpath, rel_sidecar = asyncio.run(build_and_export())
    try:
        arc = transfer.read_archive(zpath)
        assert rel_sidecar in arc.files
        dst = tmp_path / "imported"
        dst.mkdir()
        arc.extract_to(dst)
        rec_db = tmp_path / "imp_rec.db"
        assert arc.extract_records(rec_db)
        st = open_store(Project(dst))
        try:
            transfer.load_records(rec_db, st)
        finally:
            st.close()
        ws_imp = Workspace(dst)
        try:
            res = ws_imp.search("docs", '"supply chain disruption"')
            assert res["backend"] == "split"
            assert {h["row"]["doc_id"] for h in res["hits"]} == {1, 3}
        finally:
            ws_imp.store.close()
    finally:
        zpath.unlink(missing_ok=True)


def test_parse_query_limits_single_word_phrases_unicode_and_long_tokens(tmp_path: Path) -> None:
    """Verify single-word quoted queries, phrase/term limits, Unicode tokenization, >65KB tokens, and scan phrase guard."""
    from exuvia.search_index import parse_query, tokenize

    assert parse_query('"wafer"') == (["wafer"], [])
    assert parse_query('"the wafer"') == (["wafer"], [])
    with pytest.raises(SearchConfigError, match="quoted phrases"):
        parse_query(" ".join(f'"a{i} b{i}"' for i in range(9)))
    with pytest.raises(SearchConfigError, match="unique terms"):
        parse_query(" ".join(f"tok{i}" for i in range(33)))

    # Unicode/accented/CJK tokens are preserved.
    toks = tokenize("München café 東京 wafer")
    assert "münchen" in toks and "café" in toks and "東京" in toks and "wafer" in toks

    # >65KB single token must not crash split binary writer (<H uint16 length).
    root = tmp_path / "long_tok"
    (root / "nodes").mkdir(parents=True)
    (root / "exuvia.json").write_text(json.dumps({"name": "long_tok"}), encoding="utf-8")
    (root / "nodes" / "docs.py").write_text(
        'import exuvia, pandas as pd\n'
        '@exuvia.node(search={"text": "body", "mode": "split", "phrases": False})\n'
        'def docs():\n'
        '    return pd.DataFrame([{"id": 1, "body": "café " + ("x" * 70000) + " 東京"}])\n',
        encoding="utf-8",
    )
    (root / "nodes" / "scan_no_phrase.py").write_text(
        'import exuvia, pandas as pd\n'
        '@exuvia.node(search={"text": "body", "mode": "scan", "phrases": False})\n'
        'def scan_no_phrase():\n'
        '    return pd.DataFrame([{"id": 1, "body": "supply chain disruption"}])\n',
        encoding="utf-8",
    )

    async def run_check() -> None:
        ws = Workspace(root)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            out = await ws.run(["docs", "scan_no_phrase"], cascade=False)
            assert out["docs"]["status"] == "success", out["docs"]
            assert out["scan_no_phrase"]["status"] == "success"
            assert [h["row"]["id"] for h in ws.search("docs", "café")["hits"]] == [1]
            assert [h["row"]["id"] for h in ws.search("docs", "東京")["hits"]] == [1]
            with pytest.raises(SearchConfigError, match="phrases=True"):
                ws.search("scan_no_phrase", '"supply chain"')
        finally:
            ws.store.close()

    asyncio.run(run_check())


def test_commit_push_batch_builds_search_index(tmp_path: Path) -> None:
    """Atomic push batch commits must build and attach search_index sidecars for searchable push nodes."""
    root = tmp_path / "batch_search"
    (root / "nodes").mkdir(parents=True)
    (root / "exuvia.json").write_text(json.dumps({"name": "batch_search"}), encoding="utf-8")
    (root / "nodes" / "docs.py").write_text(
        'import exuvia\n'
        '@exuvia.node(push=True, search={"text": "body", "mode": "split", "phrases": True})\n'
        'def docs():\n'
        '    pass\n',
        encoding="utf-8",
    )

    async def run_batch() -> None:
        ws = Workspace(root)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            import pyarrow as pa
            import pyarrow.parquet as pq

            batch = ws.create_push_batch(["docs"])
            payload = tmp_path / "batch_docs.parquet"
            pq.write_table(pa.table({"id": [1], "body": ["batch pushed wafer alert"]}), payload)
            await ws.stage_push_batch_node(batch["batch_id"], "docs", payload, "parquet")
            await ws.commit_push_batch(batch["batch_id"])
            ls = ws.store.last_success("docs", "")
            assert ls is not None
            assert ls.get("search_index") is not None
            assert ls["search_index"]["backend"] == "split"
            res = ws.search("docs", '"batch pushed"')
            assert res["backend"] == "split"
            assert [h["row"]["id"] for h in res["hits"]] == [1]
        finally:
            ws.store.close()

    asyncio.run(run_batch())


def test_app_reader_without_policy_cannot_query_historical_run_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """App-scoped readers (even without an app_policy) must get 403 when requesting a historical run_id."""
    from exuvia.server import create_hub_app

    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_API_TOKEN", "admin-tok")

    hub_root = tmp_path / "hub_hist"
    proj_root = hub_root / "acme"
    (proj_root / "nodes").mkdir(parents=True)
    (proj_root / "exuvia.json").write_text(json.dumps({"name": "acme"}), encoding="utf-8")
    (proj_root / "nodes" / "docs.py").write_text(
        'import exuvia, pandas as pd\n'
        '@exuvia.node(search={"text": "body", "mode": "split"})\n'
        'def docs():\n'
        '    return pd.DataFrame([{"id": 1, "body": "oldretractedv1"}])\n',
        encoding="utf-8",
    )
    vdir = proj_root / "views" / "desk"
    vdir.mkdir(parents=True)
    (vdir / "view.json").write_text(
        json.dumps({"title": "Desk", "runtime": "react", "entry": "App.tsx", "reads": ["docs"]}),
        encoding="utf-8",
    )
    (vdir / "App.tsx").write_text("export default function App(){return null;}\n", encoding="utf-8")

    async def build_two() -> str:
        ws = Workspace(proj_root)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            r1 = (await ws.run(["docs"], cascade=False))["docs"]["id"]
            (proj_root / "nodes" / "docs.py").write_text(
                'import exuvia, pandas as pd\n'
                '@exuvia.node(search={"text": "body", "mode": "split"})\n'
                'def docs():\n'
                '    return pd.DataFrame([{"id": 1, "body": "cleanpublicv2"}])\n',
                encoding="utf-8",
            )
            ws.graph = ws.project.load()
            await ws.run(["docs"], cascade=False)
            return r1
        finally:
            ws.store.close()

    old_run_id = asyncio.run(build_two())
    app = create_hub_app(hub_root)
    with TestClient(app) as client:
        hub = app.state.hub
        admin = hub.users.sign_in(auth.Identity(user="Admin", email="admin@example.com", method="headers"))
        reader = hub.users.sign_in(auth.Identity(user="App Reader", email="reader@example.com", method="headers"))
        # Make `acme` restricted (general="private", owned by Admin) so `reader` enters app_reader_scope.
        hub.sharing.init_project("acme", admin.id, general="private")
        hub.app_access.set_approved_outputs("acme", "desk", ["docs"], [], approved_by=admin.id, approved_by_user="Admin")
        hub.app_access.grant("acme", "desk", "user", reader.id, created_by=admin.id, created_by_user="Admin")

        hdrs = {"X-Forwarded-User": "App Reader", "X-Forwarded-Email": "reader@example.com"}
        r_old = client.post("/p/acme/api/views/desk/search/docs", json={"q": "oldretractedv1", "run_id": old_run_id}, headers=hdrs)
        assert r_old.status_code == 403
        r_cur = client.post("/p/acme/api/views/desk/search/docs", json={"q": "cleanpublicv2"}, headers=hdrs)
        assert r_cur.status_code == 200
        assert [h["row"]["id"] for h in r_cur.json()["hits"]] == [1]


def test_storage_report_and_unstored_outputs_track_search_sidecars(tmp_path: Path) -> None:
    """storage.report() and store.unstored_outputs() must account for search sidecars without inflating parquet rows."""
    from exuvia import storage

    root = _make_search_project(tmp_path, mode="parquet", phrases=True)

    async def build() -> str:
        ws = Workspace(root)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            out = await ws.run(["docs"], cascade=False)
            assert out["docs"]["status"] == "success"
            return str(out["docs"]["search_index"]["rel_path"])
        finally:
            ws.store.close()

    rel_sidecar = asyncio.run(build())
    ws = Workspace(root)
    try:
        assert rel_sidecar in ws.store.unstored_outputs()
        rep = storage.report(ws)
        assert rep["parquet"]["rows"] == 4
        assert rep["uploads"]["untracked_local"] == 0
    finally:
        ws.store.close()


@pytest.mark.parametrize("mode", ["scan", "parquet", "split"])
def test_filter_type_coercion_and_http_400_on_mismatch(tmp_path: Path, mode: str) -> None:
    """ISO date strings work across all backends, and mismatched filter types return HTTP 400 (never 500)."""
    root = tmp_path / f"flt_types_{mode}"
    (root / "nodes").mkdir(parents=True)
    (root / "exuvia.json").write_text(json.dumps({"name": "flt_types"}), encoding="utf-8")
    (root / "nodes" / "docs.py").write_text(
        f'import datetime, exuvia, pandas as pd\n'
        f'@exuvia.node(search={{"text": "body", "filters": ["year", "published", "flag"], "mode": {mode!r}}})\n'
        f'def docs():\n'
        f'    return pd.DataFrame([\n'
        f'        {{"id": 1, "year": 2025, "published": datetime.date(2025, 3, 15), "flag": True, "body": "wafer report"}},\n'
        f'        {{"id": 2, "year": 2023, "published": datetime.date(2023, 1, 10), "flag": False, "body": "wafer report"}},\n'
        f'    ])\n',
        encoding="utf-8",
    )

    async def build() -> None:
        ws = Workspace(root)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            assert (await ws.run(["docs"], cascade=False))["docs"]["status"] == "success"
        finally:
            ws.store.close()

    asyncio.run(build())

    app = create_app(root)
    with TestClient(app) as client:
        r_date = client.post("/api/nodes/docs/search", json={"q": "wafer", "filters": {"published": "2025-03-15"}})
        assert r_date.status_code == 200, r_date.text
        assert [h["row"]["id"] for h in r_date.json()["hits"]] == [1]

        r_gte = client.post("/api/nodes/docs/search", json={"q": "wafer", "filters": {"published": {"gte": "2025-01-01"}}})
        assert r_gte.status_code == 200, r_gte.text
        assert [h["row"]["id"] for h in r_gte.json()["hits"]] == [1]

        r_bool = client.post("/api/nodes/docs/search", json={"q": "wafer", "filters": {"flag": True}})
        assert r_bool.status_code == 200, r_bool.text
        assert [h["row"]["id"] for h in r_bool.json()["hits"]] == [1]

        r_bad_int = client.post("/api/nodes/docs/search", json={"q": "wafer", "filters": {"year": "not_an_int"}})
        assert r_bad_int.status_code == 400, r_bad_int.text

        r_bad_bool = client.post("/api/nodes/docs/search", json={"q": "wafer", "filters": {"year": True}})
        assert r_bad_bool.status_code == 400, r_bad_bool.text


def test_agent_search_data_invalid_limit_and_corrupt_xvs(tmp_path: Path) -> None:
    """Agent search_data tool handles invalid limit cleanly, and corrupt .search.xvs fails with ValueError."""
    from exuvia.agent import Agent

    root = _make_search_project(tmp_path, mode="split", phrases=False)

    async def run_check() -> None:
        ws = Workspace(root)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            out = await ws.run(["docs"], cascade=False)
            assert out["docs"]["status"] == "success"
            agent = Agent(ws)
            for bad_limit in ("not-a-number", True, 0):
                ok, msg, _ = await agent._tool_search_data("search_data", {"node": "docs", "q": "wafer", "limit": bad_limit}, "test")
                assert ok is False
                assert "limit" in msg.lower()

            # Corrupt the .search.xvs file and verify clean ValueError from bounds/magic validation.
            evict_search_cache()
            sidecar = root / out["docs"]["search_index"]["rel_path"]
            sidecar.write_bytes(b"CORRUPT_HEADER_BYTES" + b"\xff" * 40)
            with pytest.raises((SearchConfigError, ValueError)):
                ws.search("docs", "wafer")
        finally:
            ws.store.close()

    asyncio.run(run_check())


