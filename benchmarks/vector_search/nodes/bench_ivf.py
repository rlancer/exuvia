"""Benchmarks Exuvia's clustered IVF-Parquet vector, hybrid, and filtered search locally."""

from __future__ import annotations

import time
from pathlib import Path

import duckdb
import exuvia
import pandas as pd
import pyarrow.dataset as ds
import pyarrow.parquet as pq


@exuvia.node(params=["dim", "probes"])
def bench_ivf(
    centroids: ds.Dataset,
    vector_index: ds.Dataset,
    cluster_contents: ds.Dataset,
    keyword_index: ds.Dataset,
    queries: pd.DataFrame,
) -> pd.DataFrame:
    from lib.bench import pct, recall_at_k, sec_index

    dim = int(exuvia.param("dim"))
    default_probes = int(exuvia.param("probes"))
    p_c = Path(centroids.files[0])
    p_vi = Path(vector_index.files[0])
    p_cc = Path(cluster_contents.files[0])
    p_kw = Path(keyword_index.files[0])
    vi_meta = pq.ParquetFile(p_vi).metadata
    disk_mb = round((p_c.stat().st_size + p_vi.stat().st_size) / (1024 * 1024), 2)

    q_i8 = [row.tolist() for row in queries["vector_i8"]]
    q_words = [list(row) for row in queries["words"]]
    gt = [row.tolist() for row in queries["gt_top10"]]

    con = duckdb.connect()
    rows = []
    try:
        con.execute(f"create view centroids as select * from read_parquet('{p_c}')")
        con.execute(f"create view vector_index as select * from read_parquet('{p_vi}')")
        con.execute(f"create view cluster_contents as select * from read_parquet('{p_cc}')")
        con.execute(f"create view keyword_index as select * from read_parquet('{p_kw}')")

        probe_set = sorted({default_probes, min(default_probes * 2, vi_meta.num_row_groups)})
        for probes in probe_set:
            # Subquery IVF (sec_research style)
            times, preds = [], []
            for vec in q_i8:
                pt = f"[{','.join(map(str, vec))}]::FLOAT[{dim}]"
                sql = (
                    f"with probe as ("
                    f" select cluster from centroids"
                    f" order by array_cosine_similarity(centre::FLOAT[{dim}], {pt}) desc limit {probes}"
                    f") select passage_id from vector_index"
                    f" where cluster in (select cluster from probe)"
                    f" order by array_cosine_similarity(vector::FLOAT[{dim}], {pt}) desc limit 10"
                )
                t0 = time.perf_counter()
                res = con.execute(sql).fetchall()
                times.append((time.perf_counter() - t0) * 1000.0)
                preds.append([r[0] for r in res])
            warm = times[1:] if len(times) > 1 else times
            rows.append({
                "suite": "ivf_local",
                "engine": f"ivf_subquery_p{probes}",
                "row_groups": int(vi_meta.num_row_groups),
                "disk_mb": disk_mb,
                "cold_ms": round(times[0], 2),
                "p50_ms": round(pct(warm, 50), 2),
                "p95_ms": round(pct(warm, 95), 2),
                "recall10_pct": round(recall_at_k(gt, preds), 2),
                "http_mb": None,
                "http_gets": None,
            })

            # Two-step literal IN
            times_lit, preds_lit = [], []
            for vec in q_i8:
                pt = f"[{','.join(map(str, vec))}]::FLOAT[{dim}]"
                t0 = time.perf_counter()
                cids = [
                    r[0]
                    for r in con.execute(
                        f"select cluster from centroids order by array_cosine_similarity(centre::FLOAT[{dim}], {pt}) desc limit {probes}"
                    ).fetchall()
                ]
                res = con.execute(
                    f"select passage_id from vector_index where cluster in ({','.join(map(str, cids))}) "
                    f"order by array_cosine_similarity(vector::FLOAT[{dim}], {pt}) desc limit 10"
                ).fetchall()
                times_lit.append((time.perf_counter() - t0) * 1000.0)
                preds_lit.append([r[0] for r in res])
            warm_lit = times_lit[1:] if len(times_lit) > 1 else times_lit
            rows.append({
                "suite": "ivf_local",
                "engine": f"ivf_literal_in_p{probes}",
                "row_groups": int(vi_meta.num_row_groups),
                "disk_mb": disk_mb,
                "cold_ms": round(times_lit[0], 2),
                "p50_ms": round(pct(warm_lit, 50), 2),
                "p95_ms": round(pct(warm_lit, 95), 2),
                "recall10_pct": round(recall_at_k(gt, preds_lit), 2),
                "http_mb": None,
                "http_gets": None,
            })

        # Full hybrid search_sql (unfiltered + selective ticker filter)
        for label, flt in [("hybrid_search_sql", ""), ("hybrid_filtered_ticker", "and ticker = 'T00'")]:
            t_hyb = []
            for i, vec in enumerate(q_i8[: min(15, len(q_i8))]):
                sql = sec_index.search_sql(vec, q_words[i], limit=40).replace("/* filter */", flt)
                t0 = time.perf_counter()
                con.execute(sql).fetchall()
                t_hyb.append((time.perf_counter() - t0) * 1000.0)
            warm_h = t_hyb[1:] if len(t_hyb) > 1 else t_hyb
            rows.append({
                "suite": "ivf_local",
                "engine": label,
                "row_groups": int(vi_meta.num_row_groups),
                "disk_mb": round(disk_mb + p_kw.stat().st_size / (1024 * 1024), 2),
                "cold_ms": round(t_hyb[0], 2),
                "p50_ms": round(pct(warm_h, 50), 2),
                "p95_ms": round(pct(warm_h, 95), 2),
                "recall10_pct": None,
                "http_mb": None,
                "http_gets": None,
            })
    finally:
        con.close()
    return pd.DataFrame(rows)
