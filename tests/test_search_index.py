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

