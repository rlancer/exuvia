"""Benchmarks local DuckDB queries over monolithic, positional/impact-sorted, and LSM-segmented Parquet indexes."""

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
def bench_parquet_local(
    corpus: pd.DataFrame,
    postings_single: ds.Dataset,
    postings_pos: ds.Dataset,
    postings_segmented: ds.Dataset,
    term_stats: ds.Dataset,
    queries: pd.DataFrame,
) -> pd.DataFrame:
    from lib.docbench import (
        build_postings_data,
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

    p_single = Path(postings_single.files[0])
    p_pos = Path(postings_pos.files[0])
    p_seg_all = Path(postings_segmented.files[0])
    p_stats = Path(term_stats.files[0])

    single_mb = round(p_single.stat().st_size / (1024 * 1024), 2)
    single_rgs = int(pq.ParquetFile(p_single).metadata.num_row_groups)
    pos_mb = round(p_pos.stat().st_size / (1024 * 1024), 2)
    pos_rgs = int(pq.ParquetFile(p_pos).metadata.num_row_groups)

    # Measure realistic incremental +1% batch append time (1 new segment file, without rewriting old segments).
    batch_n = max(1, n_docs // 100)
    batch_corpus = corpus.iloc[:batch_n].copy()

    rows = []
    with tempfile.TemporaryDirectory(prefix="exuvia_doc_segs_") as tmp:
        tmp_dir = Path(tmp)

        # Materialize n_seg separate immutable segment Parquet files (matching N daily/batch partitioned runs).
        seg_table = pq.read_table(p_seg_all)
        seg_files: list[Path] = []
        seg_total_bytes = p_stats.stat().st_size
        seg_total_rgs = 0
        seg_col = seg_table["segment"].to_numpy()
        for sid in range(n_seg):
            mask = pa.array(seg_col == sid)
            sub_tbl = seg_table.filter(mask).drop_columns(["segment"])
            if len(sub_tbl) == 0:
                continue
            sp = tmp_dir / f"seg_{sid:02d}.parquet"
            seg_total_rgs += write_parquet_exuvia_style(sub_tbl, sp, rg_rows)
            seg_total_bytes += sp.stat().st_size
            seg_files.append(sp)
        seg_mb = round(seg_total_bytes / (1024 * 1024), 2)

        # Time appending 1% new docs as a single new immutable segment Parquet file.
        t_inc0 = time.perf_counter()
        inc_df, _ = build_postings_data(batch_corpus, include_positions=False, title_boost=1.0)
        inc_df = inc_df.sort_values(["term", "doc_id"], ignore_index=True)
        inc_df = inc_df[["term", "doc_id", "tf", "doc_len", "ticker", "sector", "year"]]
        inc_tbl = pa.Table.from_pandas(inc_df, preserve_index=False).replace_schema_metadata(None)
        write_parquet_exuvia_style(inc_tbl, tmp_dir / "seg_incremental.parquet", rg_rows)
        inc_build_s = round(time.perf_counter() - t_inc0, 3)

        # Compute exact corpus avg_doc_len from segmented postings (1 scan of doc_id, doc_len).
        con = duckdb.connect()
        try:
            seg_list_sql = "[" + ", ".join(f"'{p}'" for p in seg_files) + "]"
            con.execute(f"create view postings_single as select * from read_parquet('{p_single}')")
            con.execute(f"create view postings_pos as select * from read_parquet('{p_pos}')")
            con.execute(f"create view postings_seg as select * from read_parquet({seg_list_sql})")
            con.execute(f"create view term_stats as select * from read_parquet('{p_stats}')")
            avg_dl = float(
                con.execute("select avg(dl) from (select doc_id, any_value(doc_len) as dl from postings_seg group by doc_id)").fetchone()[0]
            )

            def run_suite(
                engine: str,
                workloads: tuple[str, ...],
                sql_fn,
                *,
                rgs: int,
                disk_mb: float,
                build_s: float | None,
            ) -> None:
                for workload in workloads:
                    sub = queries[queries["workload"] == workload]
                    if sub.empty:
                        continue
                    times, preds, gts = [], [], []
                    for row in sub.itertuples(index=False):
                        sql = sql_fn(list(row.terms), str(row.filter_ticker), int(row.filter_min_year), workload)
                        t0 = time.perf_counter()
                        res = con.execute(sql).fetchall()
                        times.append((time.perf_counter() - t0) * 1000.0)
                        preds.append([int(r[0]) for r in res])
                        gts.append([int(x) for x in row.gt_top10])
                    warm = times[1:] if len(times) > 1 else times
                    rows.append({
                        "suite": "parquet_local",
                        "engine": engine,
                        "workload": workload,
                        "n_docs": n_docs,
                        "row_groups": rgs,
                        "build_s": build_s,
                        "disk_mb": disk_mb,
                        "cold_ms": round(times[0], 2),
                        "p50_ms": round(pct(warm, 50), 2),
                        "p95_ms": round(pct(warm, 95), 2),
                        "recall10_pct": round(topk_match_pct(gts, preds), 2),
                        "http_mb": None,
                        "http_gets": None,
                    })

            # 1. Monolithic sec_research-style Parquet postings (20k RG)
            run_suite(
                "parquet_bm25_single_rg20k",
                ("bm25_multi", "bm25_filtered", "rare_exact", "common_term"),
                lambda terms, tk, yr, _wl: sql_bm25_single(terms, table="postings_single", ticker=tk, min_year=yr),
                rgs=single_rgs,
                disk_mb=single_mb,
                build_s=None,
            )

            # 2. Impact-sorted Parquet postings + lazy columnar positions (tuned RG)
            run_suite(
                f"parquet_bm25_pos_rg{rg_rows}",
                ("bm25_multi", "bm25_filtered", "rare_exact", "common_term", "phrase"),
                lambda terms, tk, yr, wl: (
                    sql_phrase_parquet(terms, table="postings_pos")
                    if wl == "phrase"
                    else sql_bm25_single(terms, table="postings_pos", ticker=tk, min_year=yr)
                ),
                rgs=pos_rgs,
                disk_mb=pos_mb,
                build_s=None,
            )

            # 3. Incremental LSM-style segmented Parquet postings (n_seg files + term_stats)
            run_suite(
                f"parquet_bm25_seg{len(seg_files)}",
                ("bm25_multi", "bm25_filtered", "rare_exact", "common_term"),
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
                build_s=inc_build_s,
            )
        finally:
            con.close()

    return pd.DataFrame(rows)
