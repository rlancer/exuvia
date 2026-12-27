"""Metered HTTP/1.1 byte-range benchmarks over DuckDB httpfs Parquet indexes and a Quickwit-style binary split."""

from __future__ import annotations

import tempfile
import time
from pathlib import Path

import duckdb
import exuvia
import pandas as pd
import pyarrow as pa
import pyarrow.dataset as ds
import pyarrow.parquet as pq


@exuvia.node(params=["n_docs", "n_segments", "rg_rows"])
def bench_httpfs(
    corpus: ds.Dataset,
    postings_single: ds.Dataset,
    postings_pos: ds.Dataset,
    postings_segmented: ds.Dataset,
    term_stats: ds.Dataset,
    queries: pd.DataFrame,
) -> pd.DataFrame:
    from lib.docbench import (
        HttpRangeSplitReader,
        MeteredRangeServer,
        build_binary_split,
        pct,
        sql_bm25_segmented,
        sql_bm25_single,
        sql_phrase_parquet,
        topk_match_pct,
        write_parquet_exuvia_style,
    )

    n_docs = int(exuvia.param("n_docs"))
    n_seg = max(1, int(exuvia.param("n_segments")))
    rg_rows = max(512, int(exuvia.param("rg_rows")))

    cols = [
        "suite", "engine", "workload", "n_docs", "row_groups", "build_s",
        "disk_mb", "cold_ms", "p50_ms", "p95_ms", "recall10_pct", "http_mb", "http_gets",
    ]
    probe = duckdb.connect()
    try:
        probe.execute("LOAD httpfs;")
    except duckdb.Error:
        probe.close()
        return pd.DataFrame(columns=cols)
    probe.close()

    p_corpus = Path(corpus.files[0])
    p_single = Path(postings_single.files[0])
    p_pos = Path(postings_pos.files[0])
    p_seg_all = Path(postings_segmented.files[0])
    p_stats = Path(term_stats.files[0])

    corpus_mb = round(p_corpus.stat().st_size / (1024 * 1024), 2)
    corpus_rgs = int(pq.ParquetFile(p_corpus).metadata.num_row_groups)
    single_mb = round(p_single.stat().st_size / (1024 * 1024), 2)
    single_rgs = int(pq.ParquetFile(p_single).metadata.num_row_groups)
    pos_mb = round(p_pos.stat().st_size / (1024 * 1024), 2)
    pos_rgs = int(pq.ParquetFile(p_pos).metadata.num_row_groups)

    rows = []
    with tempfile.TemporaryDirectory(prefix="exuvia_doc_httpfs_") as tmp:
        tmp_dir = Path(tmp)

        # Materialize n_seg separate immutable Parquet segment files.
        seg_table = pq.read_table(p_seg_all)
        seg_names: list[str] = []
        seg_files: dict[str, Path] = {}
        seg_total_bytes = p_stats.stat().st_size
        seg_total_rgs = 0
        seg_col = seg_table["segment"].to_numpy()
        for sid in range(n_seg):
            sub_tbl = seg_table.filter(pa.array(seg_col == sid)).drop_columns(["segment"])
            if len(sub_tbl) == 0:
                continue
            sname = f"seg_{sid:02d}.parquet"
            sp = tmp_dir / sname
            seg_total_rgs += write_parquet_exuvia_style(sub_tbl, sp, rg_rows)
            seg_total_bytes += sp.stat().st_size
            seg_names.append(sname)
            seg_files[sname] = sp
        seg_mb = round(seg_total_bytes / (1024 * 1024), 2)

        # Compute avg_doc_len once locally for segmented BM25 SQL.
        avg_dl = float(
            duckdb.execute(
                f"select avg(dl) from (select doc_id, any_value(doc_len) as dl from read_parquet('{p_seg_all}') group by doc_id)"
            ).fetchone()[0]
        )

        # Build the Quickwit/Tantivy-style compact immutable binary split file.
        split_path = tmp_dir / "index.xvs"
        pos_df = pq.read_table(p_pos).to_pandas()
        split_build_s = round(build_binary_split(pos_df, split_path), 3)
        split_mb = round(split_path.stat().st_size / (1024 * 1024), 2)
        del pos_df

        served: dict[str, Path] = {
            "corpus.parquet": p_corpus,
            "postings_single.parquet": p_single,
            "postings_pos.parquet": p_pos,
            "term_stats.parquet": p_stats,
            "index.xvs": split_path,
            **seg_files,
        }
        srv = MeteredRangeServer(served)
        try:
            def make_con() -> duckdb.DuckDBPyConnection:
                con = duckdb.connect()
                con.execute("LOAD httpfs;")
                con.execute("SET enable_http_metadata_cache = true;")
                con.execute(f"create view corpus as select * from read_parquet('{srv.base_url}/corpus.parquet')")
                con.execute(f"create view postings_single as select * from read_parquet('{srv.base_url}/postings_single.parquet')")
                con.execute(f"create view postings_pos as select * from read_parquet('{srv.base_url}/postings_pos.parquet')")
                con.execute(f"create view term_stats as select * from read_parquet('{srv.base_url}/term_stats.parquet')")
                seg_urls = "[" + ", ".join(f"'{srv.base_url}/{name}'" for name in seg_names) + "]"
                con.execute(f"create view postings_seg as select * from read_parquet({seg_urls})")
                return con

            def measure_duckdb(
                engine: str,
                workloads: tuple[str, ...],
                sql_fn,
                *,
                rgs: int,
                disk_mb: float,
                max_q: int = 6,
            ) -> None:
                for workload in workloads:
                    sub = queries[queries["workload"] == workload].head(max_q)
                    if sub.empty:
                        continue
                    con = make_con()
                    times, bts, gets, preds, gts = [], [], [], [], []
                    try:
                        for row in sub.itertuples(index=False):
                            sql = sql_fn(list(row.terms), str(row.filter_ticker), int(row.filter_min_year), workload)
                            srv.reset()
                            t0 = time.perf_counter()
                            res = con.execute(sql).fetchall()
                            times.append((time.perf_counter() - t0) * 1000.0)
                            snap = srv.snapshot()
                            bts.append(snap["bytes_sent"])
                            gets.append(snap["get_reqs"])
                            preds.append([int(r[0]) for r in res])
                            gts.append([int(x) for x in row.gt_top10])
                    finally:
                        con.close()
                    warm_t = times[1:] if len(times) > 1 else times
                    warm_b = bts[1:] if len(bts) > 1 else bts
                    warm_g = gets[1:] if len(gets) > 1 else gets
                    rows.append({
                        "suite": "httpfs",
                        "engine": engine,
                        "workload": workload,
                        "n_docs": n_docs,
                        "row_groups": rgs,
                        "build_s": None,
                        "disk_mb": disk_mb,
                        "cold_ms": round(times[0], 2),
                        "p50_ms": round(pct(warm_t, 50), 2),
                        "p95_ms": round(pct(warm_t, 95), 2),
                        "recall10_pct": round(topk_match_pct(gts, preds), 2),
                        "http_mb": round(pct(warm_b, 50) / (1024 * 1024), 4),
                        "http_gets": int(pct(warm_g, 50)),
                    })

            # 1. Brute-force raw corpus scan over HTTP (shows full-file download penalty).
            def _scan_sql(terms: list[str], _tk: str, _yr: int, wl: str) -> str:
                if wl == "phrase":
                    p = " ".join(terms).replace("'", "''")
                    return f"select doc_id from corpus where contains(lower(body), '{p}') order by doc_id asc limit 10"
                any_c = " or ".join(f"contains(lower(title || ' ' || body), '{t.replace(chr(39), chr(39)*2)}')" for t in terms)
                return f"select doc_id from corpus where {any_c} order by doc_id asc limit 10"

            measure_duckdb(
                "httpfs_parquet_contains_scan",
                ("bm25_multi",),
                _scan_sql,
                rgs=corpus_rgs,
                disk_mb=corpus_mb,
                max_q=3,
            )

            # 2. Monolithic sec_research Parquet postings (20k RG) over httpfs.
            measure_duckdb(
                "httpfs_parquet_bm25_single_rg20k",
                ("bm25_multi", "bm25_filtered", "rare_exact", "common_term"),
                lambda terms, tk, yr, _wl: sql_bm25_single(terms, table="postings_single", ticker=tk, min_year=yr),
                rgs=single_rgs,
                disk_mb=single_mb,
            )

            # 3. Tuned impact-sorted Parquet postings + lazy columnar positions over httpfs.
            measure_duckdb(
                f"httpfs_parquet_bm25_pos_rg{rg_rows}",
                ("bm25_multi", "bm25_filtered", "rare_exact", "common_term", "phrase"),
                lambda terms, tk, yr, wl: (
                    sql_phrase_parquet(terms, table="postings_pos")
                    if wl == "phrase"
                    else sql_bm25_single(terms, table="postings_pos", ticker=tk, min_year=yr)
                ),
                rgs=pos_rgs,
                disk_mb=pos_mb,
            )

            # 4. Incremental LSM-segmented Parquet postings (n_seg files) over httpfs.
            measure_duckdb(
                f"httpfs_parquet_bm25_seg{len(seg_names)}",
                ("bm25_multi", "rare_exact", "common_term"),
                lambda terms, tk, yr, _wl: sql_bm25_segmented(
                    terms,
                    table="postings_seg",
                    stats_table="term_stats",
                    n_docs=n_docs,
                    avg_dl=avg_dl,
                    ticker=tk,
                    min_year=yr,
                ),
                rgs=seg_total_rgs,
                disk_mb=seg_mb,
            )

            # 5. Quickwit/Tantivy-style compact immutable binary split read strictly via HTTP Range GETs.
            for workload in ("bm25_multi", "bm25_filtered", "rare_exact", "common_term", "phrase"):
                sub = queries[queries["workload"] == workload].head(6)
                if sub.empty:
                    continue
                reader = HttpRangeSplitReader(f"{srv.base_url}/index.xvs")
                times, bts, gets, preds, gts = [], [], [], [], []
                try:
                    for row in sub.itertuples(index=False):
                        srv.reset()
                        t0 = time.perf_counter()
                        res = reader.search(
                            list(row.terms),
                            ticker=str(row.filter_ticker),
                            min_year=int(row.filter_min_year),
                            phrase=bool(row.is_phrase),
                            k=10,
                        )
                        times.append((time.perf_counter() - t0) * 1000.0)
                        snap = srv.snapshot()
                        bts.append(snap["bytes_sent"])
                        gets.append(snap["get_reqs"])
                        preds.append(res)
                        gts.append([int(x) for x in row.gt_top10])
                finally:
                    reader.close()
                warm_t = times[1:] if len(times) > 1 else times
                warm_b = bts[1:] if len(bts) > 1 else bts
                warm_g = gets[1:] if len(gets) > 1 else gets
                rows.append({
                    "suite": "httpfs",
                    "engine": "httpfs_binary_split",
                    "workload": workload,
                    "n_docs": n_docs,
                    "row_groups": None,
                    "build_s": split_build_s,
                    "disk_mb": split_mb,
                    "cold_ms": round(times[0], 2),
                    "p50_ms": round(pct(warm_t, 50), 2),
                    "p95_ms": round(pct(warm_t, 95), 2),
                    "recall10_pct": round(topk_match_pct(gts, preds), 2),
                    "http_mb": round(pct(warm_b, 50) / (1024 * 1024), 4),
                    "http_gets": int(pct(warm_g, 50)),
                })
        finally:
            srv.close()

    return pd.DataFrame(rows, columns=cols)
