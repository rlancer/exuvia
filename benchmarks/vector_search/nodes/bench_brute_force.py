"""Benchmarks exact brute-force DuckDB scans over Exuvia's own Parquet outputs."""

from __future__ import annotations

import time
from pathlib import Path

import duckdb
import exuvia
import pandas as pd
import pyarrow.dataset as ds
import pyarrow.parquet as pq


@exuvia.node(params=["dim"])
def bench_brute_force(
    corpus_f64: ds.Dataset,
    corpus_f32: ds.Dataset,
    corpus_i8: ds.Dataset,
    queries: pd.DataFrame,
) -> pd.DataFrame:
    from lib.bench import pct, recall_at_k

    dim = int(exuvia.param("dim"))
    p_f64 = Path(corpus_f64.files[0])
    p_f32 = Path(corpus_f32.files[0])
    p_i8 = Path(corpus_i8.files[0])

    q_f32 = [row.tolist() for row in queries["vector_f32"]]
    q_i8 = [row.tolist() for row in queries["vector_i8"]]
    gt = [row.tolist() for row in queries["gt_top10"]]
    n_eval = min(len(q_f32), 10)

    cases = [
        (
            "brute_force_f64_cosine",
            p_f64,
            lambda i: (
                f"select passage_id from read_parquet('{p_f64}') "
                f"order by list_cosine_similarity(embedding, [{','.join(f'{x:.6f}' for x in q_f32[i])}]::DOUBLE[]) desc limit 10"
            ),
        ),
        (
            "brute_force_f32_cosine",
            p_f32,
            lambda i: (
                f"select passage_id from read_parquet('{p_f32}') "
                f"order by list_cosine_similarity(embedding, [{','.join(f'{x:.6f}' for x in q_f32[i])}]::FLOAT[]) desc limit 10"
            ),
        ),
        (
            "brute_force_f32_inner_product",
            p_f32,
            lambda i: (
                f"select passage_id from read_parquet('{p_f32}') "
                f"order by list_inner_product(embedding, [{','.join(f'{x:.6f}' for x in q_f32[i])}]::FLOAT[]) desc limit 10"
            ),
        ),
        (
            "brute_force_i8_cosine",
            p_i8,
            lambda i: (
                f"select passage_id from read_parquet('{p_i8}') "
                f"order by array_cosine_similarity(vector::FLOAT[{dim}], [{','.join(map(str, q_i8[i]))}]::FLOAT[{dim}]) desc limit 10"
            ),
        ),
    ]

    con = duckdb.connect()
    rows = []
    try:
        for name, path, sql_fn in cases:
            meta = pq.ParquetFile(path).metadata
            times, preds = [], []
            for i in range(n_eval):
                t0 = time.perf_counter()
                res = con.execute(sql_fn(i)).fetchall()
                times.append((time.perf_counter() - t0) * 1000.0)
                preds.append([r[0] for r in res])
            warm = times[1:] if len(times) > 1 else times
            rows.append({
                "suite": "brute_force",
                "engine": name,
                "row_groups": int(meta.num_row_groups),
                "disk_mb": round(path.stat().st_size / (1024 * 1024), 2),
                "cold_ms": round(times[0], 2),
                "p50_ms": round(pct(warm, 50), 2),
                "p95_ms": round(pct(warm, 95), 2),
                "recall10_pct": round(recall_at_k(gt[:n_eval], preds), 2),
                "http_mb": None,
                "http_gets": None,
            })
    finally:
        con.close()
    return pd.DataFrame(rows)
