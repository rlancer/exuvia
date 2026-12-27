"""Tests for bounded Parquet row groups (#871), sec_research centroid ordering, and benchmarks/vector_search."""

from __future__ import annotations

import asyncio
import importlib
import json
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from exuvia.runner import _write_parquet, _write_record_batch_reader
from exuvia.workspace import Workspace

REPO = Path(__file__).resolve().parent.parent


def test_write_parquet_splits_wide_tables_into_multiple_row_groups(tmp_path: Path) -> None:
    """Wide / embedding tables should split across row groups for multi-core DuckDB scans (#871)."""
    n, dim = 10_000, 256
    vecs = np.ones((n, dim), dtype=np.float32)
    offsets = pa.array(np.arange(0, (n + 1) * dim, dim, dtype=np.int32))
    tbl = pa.table({
        "id": pa.array(np.arange(n, dtype=np.int32)),
        "embedding": pa.ListArray.from_arrays(offsets, pa.array(vecs.ravel(), type=pa.float32())),
    })
    p_arrow = tmp_path / "wide_arrow.parquet"
    _write_parquet(tbl, p_arrow)
    assert pq.ParquetFile(p_arrow).metadata.num_row_groups >= 2

    df = pd.DataFrame({"id": np.arange(n, dtype=np.int32), "embedding": [vecs[i] for i in range(n)]})
    p_pandas = tmp_path / "wide_pandas.parquet"
    _write_parquet(df, p_pandas)
    meta = pq.ParquetFile(p_pandas).metadata
    assert meta.num_row_groups >= 2
    assert "float" in str(pq.ParquetFile(p_pandas).schema_arrow.field("embedding").type)


def test_write_parquet_keeps_small_and_narrow_tables_in_one_row_group(tmp_path: Path) -> None:
    narrow = pa.table({"id": pa.array(np.arange(10_000, dtype=np.int32)), "v": pa.array(np.arange(10_000, dtype=np.int32))})
    p_narrow = tmp_path / "narrow.parquet"
    _write_parquet(narrow, p_narrow)
    assert pq.ParquetFile(p_narrow).metadata.num_row_groups == 1

    small_wide = pa.table({
        "id": pa.array(np.arange(500, dtype=np.int32)),
        "v": pa.FixedSizeListArray.from_arrays(pa.array(np.ones(500 * 512, dtype=np.float32)), 512),
    })
    p_small = tmp_path / "small.parquet"
    _write_parquet(small_wide, p_small)
    assert pq.ParquetFile(p_small).metadata.num_row_groups == 1


def test_record_batch_reader_preserves_explicit_row_groups(tmp_path: Path) -> None:
    schema = pa.schema([("cluster", pa.int32()), ("val", pa.int32())])
    batches = [pa.record_batch([[c, c], [0, 1]], schema=schema) for c in range(5)]
    reader = pa.RecordBatchReader.from_batches(schema, batches)
    dest = tmp_path / "explicit.parquet"
    rows, _ = _write_record_batch_reader(reader, dest)
    assert rows == 10
    assert pq.ParquetFile(dest).metadata.num_row_groups == 5


def test_sec_research_cluster_deterministic_nonempty_and_spatially_ordered(monkeypatch) -> None:
    monkeypatch.syspath_prepend(str(REPO / "examples" / "sec_research"))
    for m in [k for k in sys.modules if k == "lib" or k.startswith("lib.")]:
        monkeypatch.delitem(sys.modules, m)
    index = importlib.import_module("lib.index")

    rng = np.random.default_rng(7)
    topics = rng.normal(size=(20, 64)).astype(np.float32)
    vecs = topics[rng.integers(20, size=1000)] + 0.3 * rng.normal(size=(1000, 64)).astype(np.float32)
    vecs[0] = 0.0  # verify zero-norm vector guard

    c1 = index.cluster(vecs, 24)
    c2 = index.cluster(vecs, 24)
    assert np.array_equal(c1, c2)
    assert np.isfinite(c1).all()
    assert len(c1) == 24

    # Adjacent centroids along the nearest-neighbour chain should be closer than average pairs.
    adj_sim = float(np.mean(np.sum(c1[:-1] * c1[1:], axis=1)))
    all_sims = c1 @ c1.T
    mean_offdiag = float((all_sims.sum() - np.trace(all_sims)) / (len(c1) * (len(c1) - 1)))
    assert adj_sim > mean_offdiag


def test_vector_search_benchmark_project_smoke(tmp_path: Path, monkeypatch) -> None:
    proj = tmp_path / "vector_search"
    shutil.copytree(REPO / "benchmarks" / "vector_search", proj, ignore=shutil.ignore_patterns(".exuvia"))
    monkeypatch.setenv("EXUVIA_SEC_INDEX_PATH", str(REPO / "examples" / "sec_research" / "lib" / "index.py"))
    cfg = json.loads((proj / "exuvia.json").read_text(encoding="utf-8"))
    cfg["params"]["n_vectors"]["default"] = 200
    cfg["params"]["dim"]["default"] = 64
    cfg["params"]["n_queries"]["default"] = 5
    cfg["params"]["probes"]["default"] = 4
    cfg["params"]["n_topics"]["default"] = 10
    (proj / "exuvia.json").write_text(json.dumps(cfg), encoding="utf-8")

    async def run_proj() -> dict:
        ws = Workspace(proj)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            await ws.run(["summary"], cascade=False)
            failed = {n: r["error"] for n in ws.graph.nodes if (r := ws.store.last_attempt(n)) and r["status"] == "failed"}
            assert not failed, failed
            return ws.query("select suite, engine, p50_ms from summary", limit=100)
        finally:
            ws.store.close()

    res = asyncio.run(run_proj())
    suites = {row[0] for row in res["rows"]}
    assert {"brute_force", "ivf_local"}.issubset(suites)
