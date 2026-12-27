"""Benchmarks DuckDB httpfs byte-range transfers and HTTP GET counts over Exuvia's Parquet indexes."""

from __future__ import annotations

import time
from pathlib import Path

import duckdb
import exuvia
import pandas as pd
import pyarrow.dataset as ds
import pyarrow.parquet as pq


@exuvia.node(params=["dim", "probes"])
def bench_httpfs(
    centroids: ds.Dataset,
    vector_index: ds.Dataset,
    cluster_contents: ds.Dataset,
    keyword_index: ds.Dataset,
    queries: pd.DataFrame,
) -> pd.DataFrame:
    from lib.bench import MeteredRangeServer, pct, sec_index

    dim = int(exuvia.param("dim"))
    probes = int(exuvia.param("probes"))
    files = {
        "centroids.parquet": Path(centroids.files[0]),
        "vector_index.parquet": Path(vector_index.files[0]),
        "cluster_contents.parquet": Path(cluster_contents.files[0]),
        "keyword_index.parquet": Path(keyword_index.files[0]),
    }
    vi_mb = round(files["vector_index.parquet"].stat().st_size / (1024 * 1024), 2)
    vi_rgs = pq.ParquetFile(files["vector_index.parquet"]).metadata.num_row_groups

    q_i8 = [row.tolist() for row in queries["vector_i8"]]
    q_words = [list(row) for row in queries["words"]]
    n_runs = min(6, len(q_i8))

    # Skip cleanly if httpfs extension is unavailable in an offline test environment.
    probe_con = duckdb.connect()
    try:
        probe_con.execute("LOAD httpfs;")
    except duckdb.Error:
        probe_con.close()
        return pd.DataFrame(
            columns=["suite", "engine", "row_groups", "disk_mb", "cold_ms", "p50_ms", "p95_ms", "recall10_pct", "http_mb", "http_gets"]
        )
    probe_con.close()

    srv = MeteredRangeServer(files)
    rows = []
    try:
        def make_con() -> duckdb.DuckDBPyConnection:
            con = duckdb.connect()
            con.execute("LOAD httpfs;")
            con.execute("SET enable_http_metadata_cache = true;")
            for name in files:
                view = name.removesuffix(".parquet")
                con.execute(f"create view {view} as select * from read_parquet('{srv.base_url}/{name}')")
            return con

        def measure(label: str, run_one) -> None:
            con = make_con()
            times, bts, gets = [], [], []
            try:
                for i in range(n_runs):
                    srv.reset()
                    t0 = time.perf_counter()
                    run_one(con, i)
                    times.append((time.perf_counter() - t0) * 1000.0)
                    snap = srv.snapshot()
                    bts.append(snap["bytes_sent"])
                    gets.append(snap["get_reqs"])
            finally:
                con.close()
            warm_t = times[1:] if len(times) > 1 else times
            warm_b = bts[1:] if len(bts) > 1 else bts
            warm_g = gets[1:] if len(gets) > 1 else gets
            rows.append({
                "suite": "httpfs",
                "engine": label,
                "row_groups": int(vi_rgs),
                "disk_mb": vi_mb,
                "cold_ms": round(times[0], 2),
                "p50_ms": round(pct(warm_t, 50), 2),
                "p95_ms": round(pct(warm_t, 95), 2),
                "recall10_pct": None,
                "http_mb": round(pct(warm_b, 50) / (1024 * 1024), 2),
                "http_gets": int(pct(warm_g, 50)),
            })

        def run_subquery(con, i):
            pt = f"[{','.join(map(str, q_i8[i]))}]::FLOAT[{dim}]"
            con.execute(
                f"with probe as (select cluster from centroids order by array_cosine_similarity(centre::FLOAT[{dim}], {pt}) desc limit {probes}) "
                f"select passage_id from vector_index where cluster in (select cluster from probe) "
                f"order by array_cosine_similarity(vector::FLOAT[{dim}], {pt}) desc limit 10"
            ).fetchall()

        def run_literal_in(con, i):
            pt = f"[{','.join(map(str, q_i8[i]))}]::FLOAT[{dim}]"
            cids = [r[0] for r in con.execute(f"select cluster from centroids order by array_cosine_similarity(centre::FLOAT[{dim}], {pt}) desc limit {probes}").fetchall()]
            con.execute(
                f"select passage_id from vector_index where cluster in ({','.join(map(str, cids))}) "
                f"order by array_cosine_similarity(vector::FLOAT[{dim}], {pt}) desc limit 10"
            ).fetchall()

        def run_hybrid(con, i):
            con.execute(sec_index.search_sql(q_i8[i], q_words[i], limit=40)).fetchall()

        measure(f"httpfs_ivf_subquery_p{probes}", run_subquery)
        measure(f"httpfs_ivf_literal_in_p{probes}", run_literal_in)
        measure("httpfs_hybrid_search_sql", run_hybrid)
    finally:
        srv.close()

    return pd.DataFrame(rows)
