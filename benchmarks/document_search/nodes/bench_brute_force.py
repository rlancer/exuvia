"""Benchmarks zero-index brute-force DuckDB ILIKE/contains scans over raw corpus Parquet."""

from __future__ import annotations

import time
from pathlib import Path

import duckdb
import exuvia
import pandas as pd
import pyarrow.dataset as ds
import pyarrow.parquet as pq


@exuvia.node(params=["n_docs"])
def bench_brute_force(corpus: ds.Dataset, queries: pd.DataFrame) -> pd.DataFrame:
    from lib.docbench import pct, topk_match_pct

    n_docs = int(exuvia.param("n_docs"))
    corpus_path = Path(corpus.files[0])
    disk_mb = round(corpus_path.stat().st_size / (1024 * 1024), 2)
    rgs = int(pq.ParquetFile(corpus_path).metadata.num_row_groups)

    con = duckdb.connect()
    rows = []
    try:
        con.execute(f"create view docs as select * from read_parquet('{corpus_path}')")
        for workload in ("bm25_multi", "bm25_filtered", "rare_exact", "phrase"):
            sub = queries[queries["workload"] == workload]
            if sub.empty:
                continue
            times, preds, gts = [], [], []
            for row in sub.itertuples(index=False):
                terms = list(row.terms)
                tk = str(row.filter_ticker)
                yr = int(row.filter_min_year)
                filt = ""
                if tk:
                    filt += f" and ticker = '{tk.replace(chr(39), chr(39)*2)}'"
                if yr:
                    filt += f" and year >= {yr}"

                if workload == "phrase":
                    phrase_lit = " ".join(terms).replace("'", "''")
                    sql = (
                        f"select doc_id from docs "
                        f"where (contains(lower(body), '{phrase_lit}') or contains(lower(title), '{phrase_lit}')){filt} "
                        f"order by doc_id asc limit 10"
                    )
                else:
                    # Rank by number of matching query terms (simple zero-index overlap score).
                    checks = " + ".join(
                        f"cast(contains(lower(title || ' ' || body), '{t.replace(chr(39), chr(39)*2)}') as integer)"
                        for t in terms
                    )
                    any_check = " or ".join(
                        f"contains(lower(title || ' ' || body), '{t.replace(chr(39), chr(39)*2)}')"
                        for t in terms
                    )
                    sql = (
                        f"select doc_id from docs where ({any_check}){filt} "
                        f"order by ({checks}) desc, doc_id asc limit 10"
                    )
                t0 = time.perf_counter()
                res = con.execute(sql).fetchall()
                times.append((time.perf_counter() - t0) * 1000.0)
                preds.append([int(r[0]) for r in res])
                gts.append([int(x) for x in row.gt_top10])

            warm = times[1:] if len(times) > 1 else times
            rows.append({
                "suite": "brute_force",
                "engine": "parquet_contains_scan",
                "workload": workload,
                "n_docs": n_docs,
                "row_groups": rgs,
                "build_s": 0.0,
                "disk_mb": disk_mb,
                "cold_ms": round(times[0], 2),
                "p50_ms": round(pct(warm, 50), 2),
                "p95_ms": round(pct(warm, 95), 2),
                "recall10_pct": round(topk_match_pct(gts, preds), 2),
                "http_mb": None,
                "http_gets": None,
            })
    finally:
        con.close()

    return pd.DataFrame(rows)
