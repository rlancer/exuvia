"""Peer embedded full-text engine benchmarks: SQLite FTS5, DuckDB FTS, and optional Tantivy & bm25s."""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
import time
from pathlib import Path

import duckdb
import exuvia
import pandas as pd


def _dir_mb(p: Path) -> float:
    if p.is_file():
        return p.stat().st_size / (1024 * 1024)
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) / (1024 * 1024)


@exuvia.node(params=["n_docs"])
def bench_peers(corpus: pd.DataFrame, queries: pd.DataFrame) -> pd.DataFrame:
    from lib.docbench import pct, tokenize, topk_match_pct

    n_docs = int(exuvia.param("n_docs"))
    cols = [
        "suite", "engine", "workload", "n_docs", "row_groups", "build_s",
        "disk_mb", "cold_ms", "p50_ms", "p95_ms", "recall10_pct", "http_mb", "http_gets",
    ]
    rows = []

    with tempfile.TemporaryDirectory(prefix="exuvia_doc_peers_") as tmp:
        tmp_dir = Path(tmp)

        # ------------------------------------------------------------------
        # 1. SQLite FTS5 (Python stdlib: single immutable .sqlite artifact)
        # ------------------------------------------------------------------
        sq_path = tmp_dir / "fts5.sqlite"
        scon = sqlite3.connect(str(sq_path))
        try:
            t0 = time.perf_counter()
            scon.execute("PRAGMA journal_mode = OFF;")
            scon.execute("PRAGMA synchronous = OFF;")
            scon.execute(
                "CREATE TABLE meta (doc_id INTEGER PRIMARY KEY, ticker TEXT, year INTEGER)"
            )
            scon.execute(
                """CREATE VIRTUAL TABLE docs_fts USING fts5(content, content='', tokenize="unicode61 tokenchars '-'")"""
            )
            scon.executemany(
                "INSERT INTO meta(doc_id, ticker, year) VALUES (?, ?, ?)",
                zip(corpus["doc_id"].tolist(), corpus["ticker"].tolist(), corpus["year"].tolist(), strict=True),
            )
            combined_text = [f"{t} {b}" for t, b in zip(corpus["title"].tolist(), corpus["body"].tolist(), strict=True)]
            scon.executemany(
                "INSERT INTO docs_fts(rowid, content) VALUES (?, ?)",
                zip(corpus["doc_id"].tolist(), combined_text, strict=True),
            )
            scon.commit()
            sq_build_s = round(time.perf_counter() - t0, 3)
            sq_mb = round(_dir_mb(sq_path), 2)

            for workload in ("bm25_multi", "bm25_filtered", "rare_exact", "common_term", "phrase"):
                sub = queries[queries["workload"] == workload]
                if sub.empty:
                    continue
                times, preds, gts = [], [], []
                for row in sub.itertuples(index=False):
                    terms = list(row.terms)
                    tk = str(row.filter_ticker)
                    yr = int(row.filter_min_year)
                    if workload == "phrase":
                        match_q = '"' + " ".join(terms) + '"'
                    else:
                        match_q = " OR ".join(f'"{t}"' for t in terms)
                    if tk or yr:
                        sql = (
                            "SELECT f.rowid FROM docs_fts f JOIN meta m ON m.doc_id = f.rowid "
                            "WHERE docs_fts MATCH ? AND m.ticker = ? AND m.year >= ? "
                            "ORDER BY bm25(docs_fts) ASC, f.rowid ASC LIMIT 10"
                        )
                        params = (match_q, tk, yr)
                    else:
                        sql = (
                            "SELECT rowid FROM docs_fts WHERE docs_fts MATCH ? "
                            "ORDER BY bm25(docs_fts) ASC, rowid ASC LIMIT 10"
                        )
                        params = (match_q,)
                    t1 = time.perf_counter()
                    res = scon.execute(sql, params).fetchall()
                    times.append((time.perf_counter() - t1) * 1000.0)
                    preds.append([int(r[0]) for r in res])
                    gts.append([int(x) for x in row.gt_top10])
                warm = times[1:] if len(times) > 1 else times
                # For exact phrase queries across ~100+ matching docs, measure exact-phrase precision
                # (100% means every returned doc contains the exact adjacent phrase, zero decoy hits).
                if workload == "phrase":
                    p_hits = sum(
                        1
                        for row, pred in zip(sub.itertuples(index=False), preds, strict=True)
                        for did in pred
                        if (" ".join(row.terms) in combined_text[did])
                    )
                    p_tot = sum(len(pred) for pred in preds)
                    acc = 100.0 * p_hits / max(1, p_tot)
                else:
                    acc = topk_match_pct(gts, preds)
                rows.append({
                    "suite": "peers",
                    "engine": "sqlite_fts5",
                    "workload": workload,
                    "n_docs": n_docs,
                    "row_groups": None,
                    "build_s": sq_build_s,
                    "disk_mb": sq_mb,
                    "cold_ms": round(times[0], 2),
                    "p50_ms": round(pct(warm, 50), 2),
                    "p95_ms": round(pct(warm, 95), 2),
                    "recall10_pct": round(acc, 2),
                    "http_mb": None,
                    "http_gets": None,
                })
        finally:
            scon.close()

        # ------------------------------------------------------------------
        # 2. DuckDB built-in FTS extension (mutable .duckdb file)
        # ------------------------------------------------------------------
        ddb_path = tmp_dir / "fts.duckdb"
        dcon = duckdb.connect(str(ddb_path))
        try:
            dcon.execute("LOAD fts;")
            t0 = time.perf_counter()
            dcon.register("src_docs", corpus)
            dcon.execute(
                "create table docs as select doc_id, ticker, year, title || ' ' || body as content from src_docs"
            )
            dcon.execute(
                "PRAGMA create_fts_index('docs', 'doc_id', 'content', stemmer='none', stopwords='none', lower=1, strip_accents=0, overwrite=1)"
            )
            dcon.execute("checkpoint;")
            ddb_build_s = round(time.perf_counter() - t0, 3)
            ddb_mb = round(_dir_mb(ddb_path), 2)

            for workload in ("bm25_multi", "bm25_filtered", "rare_exact", "common_term"):
                sub = queries[queries["workload"] == workload]
                if sub.empty:
                    continue
                times, preds, gts = [], [], []
                for row in sub.itertuples(index=False):
                    q_text = " ".join(row.terms).replace("'", "''")
                    tk = str(row.filter_ticker)
                    yr = int(row.filter_min_year)
                    filt_parts = []
                    if tk:
                        filt_parts.append(f"ticker = '{tk.replace(chr(39), chr(39)*2)}'")
                    if yr:
                        filt_parts.append(f"year >= {yr}")
                    where_inner = (" where " + " and ".join(filt_parts)) if filt_parts else ""
                    sql = (
                        f"select doc_id, score from ("
                        f"select doc_id, fts_main_docs.match_bm25(doc_id, '{q_text}') as score "
                        f"from docs{where_inner}"
                        f") where score is not null "
                        f"order by score desc, doc_id asc limit 10"
                    )
                    t1 = time.perf_counter()
                    res = dcon.execute(sql).fetchall()
                    times.append((time.perf_counter() - t1) * 1000.0)
                    preds.append([int(r[0]) for r in res])
                    gts.append([int(x) for x in row.gt_top10])
                warm = times[1:] if len(times) > 1 else times
                rows.append({
                    "suite": "peers",
                    "engine": "duckdb_fts",
                    "workload": workload,
                    "n_docs": n_docs,
                    "row_groups": None,
                    "build_s": ddb_build_s,
                    "disk_mb": ddb_mb,
                    "cold_ms": round(times[0], 2),
                    "p50_ms": round(pct(warm, 50), 2),
                    "p95_ms": round(pct(warm, 95), 2),
                    "recall10_pct": round(topk_match_pct(gts, preds), 2),
                    "http_mb": None,
                    "http_gets": None,
                })
        except duckdb.Error:
            pass
        finally:
            dcon.close()

        # ------------------------------------------------------------------
        # 3. Tantivy (Rust Lucene-class full-text engine, when installed)
        # ------------------------------------------------------------------
        try:
            import tantivy

            t_dir = tmp_dir / "tantivy_idx"
            t_dir.mkdir()
            t0 = time.perf_counter()
            sb = tantivy.SchemaBuilder()
            sb.add_integer_field("doc_id", stored=True, fast=True)
            sb.add_text_field("ticker", stored=False, fast=True, tokenizer_name="raw")
            sb.add_integer_field("year", stored=False, indexed=True, fast=True)
            sb.add_text_field("content", stored=False, tokenizer_name="whitespace")
            schema = sb.build()
            idx = tantivy.Index(schema, path=str(t_dir))
            writer = idx.writer(heap_size=64_000_000)
            for row, txt in zip(corpus.itertuples(index=False), combined_text, strict=True):
                writer.add_document(
                    tantivy.Document(
                        doc_id=int(row.doc_id),
                        ticker=str(row.ticker),
                        year=int(row.year),
                        content=txt.lower(),
                    )
                )
            writer.commit()
            writer.wait_merging_threads()
            idx.reload()
            t_build_s = round(time.perf_counter() - t0, 3)
            t_mb = round(_dir_mb(t_dir), 2)
            searcher = idx.searcher()

            for workload in ("bm25_multi", "bm25_filtered", "rare_exact", "common_term", "phrase"):
                sub = queries[queries["workload"] == workload]
                if sub.empty:
                    continue
                times, preds, gts = [], [], []
                for row in sub.itertuples(index=False):
                    terms = list(row.terms)
                    tk = str(row.filter_ticker)
                    yr = int(row.filter_min_year)
                    if workload == "phrase":
                        q = idx.parse_query('"' + " ".join(terms) + '"', ["content"])
                    elif tk or yr:
                        text_q = idx.parse_query(" ".join(f'"{t}"' for t in terms), ["content"])
                        tk_q = tantivy.Query.term_query(schema, "ticker", tk)
                        yr_q = tantivy.Query.range_query(schema, "year", tantivy.FieldType.Integer, yr, 9999)
                        q = tantivy.Query.boolean_query([
                            (tantivy.Occur.Must, text_q),
                            (tantivy.Occur.Must, tk_q),
                            (tantivy.Occur.Must, yr_q),
                        ])
                    else:
                        q = idx.parse_query(" ".join(f'"{t}"' for t in terms), ["content"])
                    t1 = time.perf_counter()
                    hits = searcher.search(q, 10).hits
                    found = [int(searcher.doc(addr).get_first("doc_id")) for _, addr in hits]
                    times.append((time.perf_counter() - t1) * 1000.0)
                    preds.append(found)
                    gts.append([int(x) for x in row.gt_top10])
                warm = times[1:] if len(times) > 1 else times
                if workload == "phrase":
                    p_hits = sum(
                        1
                        for row, pred in zip(sub.itertuples(index=False), preds, strict=True)
                        for did in pred
                        if (" ".join(row.terms) in combined_text[did])
                    )
                    p_tot = sum(len(pred) for pred in preds)
                    acc = 100.0 * p_hits / max(1, p_tot)
                else:
                    acc = topk_match_pct(gts, preds)
                rows.append({
                    "suite": "peers",
                    "engine": "tantivy_bm25",
                    "workload": workload,
                    "n_docs": n_docs,
                    "row_groups": None,
                    "build_s": t_build_s,
                    "disk_mb": t_mb,
                    "cold_ms": round(times[0], 2),
                    "p50_ms": round(pct(warm, 50), 2),
                    "p95_ms": round(pct(warm, 95), 2),
                    "recall10_pct": round(acc, 2),
                    "http_mb": None,
                    "http_gets": None,
                })
            shutil.rmtree(t_dir, ignore_errors=True)
        except ImportError:
            pass

        # ------------------------------------------------------------------
        # 4. bm25s (memory-mapped SciPy sparse BM25 matrix, when installed)
        # ------------------------------------------------------------------
        try:
            import bm25s

            b_dir = tmp_dir / "bm25s_idx"
            t0 = time.perf_counter()
            docs_toks = [tokenize(f"{t} {b}") for t, b in zip(corpus["title"], corpus["body"], strict=True)]
            retriever = bm25s.BM25(method="lucene", k1=1.2, b=0.75)
            retriever.index(docs_toks, show_progress=False)
            retriever.save(str(b_dir))
            b_build_s = round(time.perf_counter() - t0, 3)
            b_mb = round(_dir_mb(b_dir), 2)
            loaded = bm25s.BM25.load(str(b_dir), mmap=True)
            doc_ids = corpus["doc_id"].to_numpy()

            for workload in ("bm25_multi", "rare_exact", "common_term"):
                sub = queries[queries["workload"] == workload]
                if sub.empty:
                    continue
                times, preds, gts = [], [], []
                for row in sub.itertuples(index=False):
                    q_toks = [list(row.terms)]
                    t1 = time.perf_counter()
                    res_ids, _ = loaded.retrieve(q_toks, k=min(10, n_docs), show_progress=False)
                    found = [int(doc_ids[i]) for i in res_ids[0].tolist()]
                    times.append((time.perf_counter() - t1) * 1000.0)
                    preds.append(found)
                    gts.append([int(x) for x in row.gt_top10])
                warm = times[1:] if len(times) > 1 else times
                rows.append({
                    "suite": "peers",
                    "engine": "bm25s_mmap",
                    "workload": workload,
                    "n_docs": n_docs,
                    "row_groups": None,
                    "build_s": b_build_s,
                    "disk_mb": b_mb,
                    "cold_ms": round(times[0], 2),
                    "p50_ms": round(pct(warm, 50), 2),
                    "p95_ms": round(pct(warm, 95), 2),
                    "recall10_pct": round(topk_match_pct(gts, preds), 2),
                    "http_mb": None,
                    "http_gets": None,
                })
            shutil.rmtree(b_dir, ignore_errors=True)
        except ImportError:
            pass

    return pd.DataFrame(rows, columns=cols)
