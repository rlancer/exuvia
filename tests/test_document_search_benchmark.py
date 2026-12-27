"""Unit and smoke tests for benchmarks/document_search (Parquet BM25/phrase, binary split HTTP Range, and peers)."""

from __future__ import annotations

import asyncio
import importlib
import json
import shutil
import sys
from pathlib import Path

from exuvia.workspace import Workspace

REPO = Path(__file__).resolve().parent.parent


def test_binary_split_http_range_exact_bm25_and_phrase(tmp_path: Path, monkeypatch) -> None:
    """Compact immutable binary split should match exact BM25 and phrase ground truth over HTTP Range GETs."""
    monkeypatch.syspath_prepend(str(REPO / "benchmarks" / "document_search"))
    for m in [k for k in sys.modules if k == "lib" or k.startswith("lib.")]:
        monkeypatch.delitem(sys.modules, m)
    docbench = importlib.import_module("lib.docbench")

    corpus = docbench.make_corpus(n_docs=120, words_per_doc=40, seed=7)
    queries = docbench.make_queries(corpus, n_queries=4, seed=9)
    post_df, avg_dl = docbench.build_postings_data(corpus, include_positions=True, title_boost=1.0)
    post_df = docbench.add_bm25_weights(post_df, n_docs=len(corpus), avg_dl=avg_dl)
    post_df = post_df.sort_values(["term", "weight", "doc_id"], ascending=[True, False, True], ignore_index=True)

    split_path = tmp_path / "index.xvs"
    docbench.build_binary_split(post_df, split_path)
    assert split_path.stat().st_size > 24

    srv = docbench.MeteredRangeServer({"index.xvs": split_path})
    reader = docbench.HttpRangeSplitReader(f"{srv.base_url}/index.xvs")
    try:
        for workload in ("bm25_multi", "bm25_filtered", "rare_exact", "common_term", "phrase"):
            sub = queries[queries["workload"] == workload]
            preds, gts = [], []
            for row in sub.itertuples(index=False):
                srv.reset()
                res = reader.search(
                    list(row.terms),
                    ticker=str(row.filter_ticker),
                    min_year=int(row.filter_min_year),
                    phrase=bool(row.is_phrase),
                    k=10,
                )
                snap = srv.snapshot()
                assert snap["bytes_sent"] < split_path.stat().st_size
                preds.append(res)
                gts.append([int(x) for x in row.gt_top10])
            assert docbench.topk_match_pct(gts, preds) == 100.0
    finally:
        reader.close()
        srv.close()


def test_document_search_benchmark_project_smoke(tmp_path: Path) -> None:
    """End-to-end smoke run of benchmarks/document_search producing unified summary rows."""
    proj = tmp_path / "document_search"
    shutil.copytree(REPO / "benchmarks" / "document_search", proj, ignore=shutil.ignore_patterns(".exuvia"))
    cfg = json.loads((proj / "exuvia.json").read_text(encoding="utf-8"))
    cfg["params"]["n_docs"]["default"] = 120
    cfg["params"]["words_per_doc"]["default"] = 40
    cfg["params"]["n_queries"]["default"] = 3
    cfg["params"]["n_segments"]["default"] = 4
    cfg["params"]["rg_rows"]["default"] = 512
    (proj / "exuvia.json").write_text(json.dumps(cfg), encoding="utf-8")

    async def run_proj() -> dict:
        ws = Workspace(proj)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            out = await ws.run(["summary"], cascade=False)
            failed = {k: v["error"] for k, v in out.items() if v["status"] != "success"}
            assert not failed, failed
            return ws.query("select suite, engine, workload, p50_ms, recall10_pct from summary", limit=200)
        finally:
            ws.store.close()

    res = asyncio.run(run_proj())
    suites = {row[0] for row in res["rows"]}
    engines = {row[1] for row in res["rows"]}
    assert {"brute_force", "parquet_local", "peers"}.issubset(suites)
    assert "parquet_bm25_single_rg20k" in engines
    assert "sqlite_fts5" in engines
