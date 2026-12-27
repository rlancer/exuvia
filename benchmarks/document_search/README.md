# Document search benchmarks

An Exuvia project that benchmarks general document search architectures on top of object storage — using Exuvia's real Parquet writer, DuckDB query engine, metered HTTP/1.1 `Range` server (`httpfs`), a Quickwit/Tantivy-style immutable binary split format, and embedded full-text engines (`sqlite3` FTS5, DuckDB `fts`, optional `tantivy` and `bm25s`) on the exact same Zipfian corpus and query workloads.

## Run it

Default run (20,000 documents × ~100 words, ~16,000-term Zipfian vocabulary):

```bash
uv run exuvia run benchmarks/document_search
uv run exuvia serve benchmarks/document_search
```

Scale up via run parameters (without editing code):

```bash
uv run exuvia run benchmarks/document_search --param n_docs=5000
uv run exuvia run benchmarks/document_search --param n_docs=20000
uv run exuvia run benchmarks/document_search --param n_docs=100000
```

Include optional peer engines (`tantivy`, `bm25s`) alongside Exuvia Parquet, HTTP binary splits, SQLite FTS5, and DuckDB `fts`:

```bash
uv run --with tantivy --with bm25s exuvia run benchmarks/document_search
```

## Workloads

| Workload | What it tests |
|---|---|
| **`bm25_multi`** | 3 medium-frequency domain terms ranked by BM25 |
| **`bm25_filtered`** | 3 medium-frequency terms with selective metadata filter (`ticker = ... AND year >= 2024`) |
| **`rare_exact`** | Rare exact identifier lookup (`err-xxxx`, `cik-xxxx`, `sku-xxxx`) where dense embeddings struggle |
| **`common_term`** | 2 high-DF Zipfian terms + 1 medium term (stress-tests long posting lists) |
| **`phrase`** | Exact 3-word ordered phrase (distinguishes adjacent phrases from scattered bag-of-words decoys) |

## What each stage measures

| Stage | Nodes | What it benchmarks |
|---|---|---|
| **Corpus** | `corpus`, `queries` | Generates a deterministic Zipfian corpus (~16k vocab, planted phrases, exact codes) and computes exact reference BM25 & phrase top-10 ground truth |
| **Parquet indexes** | `postings_single`, `postings_pos`, `postings_segmented`, `term_stats` | Builds three Parquet-native layouts: `sec_research` monolithic 20k-RG postings, impact-sorted postings with lazy columnar `uint32[]` positions (4k RGs), and LSM-style segmented postings with corpus `term_stats` |
| **Benchmarks** | `bench_brute_force`, `bench_parquet_local`, `bench_httpfs`, `bench_peers` | Measures brute-force scan latency, local Parquet latency + incremental `+1%` append speed, metered HTTP byte-range transfer (`http_mb`, `http_gets`) for Parquet `httpfs` vs. an immutable HTTP-range binary split, and embedded peers (`sqlite_fts5`, `duckdb_fts`, optional `tantivy`, `bm25s`) |
| **Summary** | `summary` | Unified SQL table comparing `build_s`, `disk_mb`, `cold_ms`, `p50_ms`, `p95_ms`, `recall10_pct`, `http_mb`, and `http_gets` |

## Measured scale sweep (5k / 20k / 100k docs, ~100 words/doc)

Measured on Linux (DuckDB 2.0.1, local HTTP/1.1 `Range` server with `TCP_NODELAY`):

### Object-store HTTP range transfer & warm latency (`bm25_multi` / `rare_exact` / `phrase`)

| Scale | Engine | Disk (MB) | `bm25_multi` p50 / HTTP / GETs | `rare_exact` p50 / HTTP / GETs | `phrase` p50 / HTTP / GETs |
|---|---|---:|---|---|---|
| **5,000 docs** | `httpfs_parquet_contains_scan` | 1.27 | 32.3 ms / 1.27 MB / 4 | — | — |
| | `httpfs_parquet_bm25_single_rg20k` | 1.81 | 5.8 ms / 0.21 MB / 5 | 4.3 ms / 0.086 MB / 3 | — |
| | `httpfs_parquet_bm25_pos_rg4096` | 2.45 | 8.7 ms / 0.16 MB / 8 | 6.2 ms / 0.105 MB / 4 | 20.1 ms / 3.18 MB / 18 |
| | `httpfs_parquet_bm25_seg8` | 1.67 | 30.2 ms / 0.41 MB / 42 | 20.0 ms / 0.263 MB / 26 | — |
| | `httpfs_binary_split` | 2.86 | **2.9 ms / 0.004 MB / 4** | **1.0 ms / 0.002 MB / 2** | **5.3 ms / 0.016 MB / 7** |
| **20,000 docs** | `httpfs_parquet_contains_scan` | 5.04 | 37.6 ms / 5.04 MB / 9 | — | — |
| | `httpfs_parquet_bm25_single_rg20k` | 8.47 | 7.8 ms / 0.34 MB / 8 | 6.6 ms / 0.160 MB / 4 | — |
| | `httpfs_parquet_bm25_pos_rg4096` | 10.30 | 13.8 ms / 0.35 MB / 8 | 10.6 ms / 0.325 MB / 4 | 40.6 ms / 5.29 MB / 21 |
| | `httpfs_parquet_bm25_seg8` | 7.65 | 31.3 ms / 0.87 MB / 50 | 24.8 ms / 0.665 MB / 34 | — |
| | `httpfs_binary_split` | 9.41 | **2.9 ms / 0.006 MB / 4** | **1.2 ms / 0.002 MB / 2** | **11.6 ms / 0.037 MB / 7** |
| **100,000 docs** | `httpfs_parquet_contains_scan` | 25.22 | 52.7 ms / 18.66 MB / 27 | — | — |
| (~8M postings) | `httpfs_parquet_bm25_single_rg20k` | 48.30 | 13.7 ms / 0.72 MB / 8 | 9.9 ms / 0.423 MB / 4 | — |
| | `httpfs_parquet_bm25_pos_rg4096` | 53.03 | 43.6 ms / 1.60 MB / 12 | 41.9 ms / 1.535 MB / 4 | 164.5 ms / 14.25 MB / 36 |
| | `httpfs_parquet_bm25_seg8` | 45.11 | 74.0 ms / 2.00 MB / 66 | 48.9 ms / 1.755 MB / 35 | — |
| | `httpfs_binary_split` | 41.51 | **5.1 ms / 0.018 MB / 4** | **0.8 ms / 0.003 MB / 2** | **44.9 ms / 0.151 MB / 7** |

### Local / embedded comparison at 100,000 docs (~8M postings)

| Engine | Build (s) | Disk (MB) | `bm25_multi` p50 | `bm25_filtered` p50 | `rare_exact` p50 | `common_term` p50 | `phrase` p50 |
|---|---:|---:|---:|---:|---:|---:|---:|
| `parquet_contains_scan` | 0.0 | 25.2 | 530.5 ms | 64.4 ms | 137.4 ms | — | 145.9 ms |
| `parquet_bm25_single_rg20k` | 22.3 | 48.3 | 15.3 ms | 11.9 ms | 7.5 ms | 24.3 ms | — |
| `parquet_bm25_pos_rg4096` | 38.6 | 53.0 | 59.8 ms | 42.8 ms | 69.5 ms | 53.6 ms | 193.3 ms |
| `parquet_bm25_seg8` (+1% inc.) | **0.12** | 45.1 | 76.7 ms | 68.1 ms | 34.2 ms | 64.3 ms | — |
| `sqlite_fts5` (stdlib) | 4.9 | 31.5 | 2.33 ms | 1.25 ms | 0.06 ms | 83.5 ms | 1.74 ms |
| `duckdb_fts` | 6.8 | 60.3 | 40.4 ms | 42.1 ms | 33.4 ms | 95.0 ms | — |
| `tantivy_bm25` (Rust) | **2.3** | **20.4** | **0.23 ms** | **0.27 ms** | **0.04 ms** | **0.94 ms** | **0.40 ms** |
| `bm25s_mmap` | 9.2 | 60.7 | 2.15 ms | — | 1.92 ms | 0.47 ms | — |

## Picking an index by project scale

- **Under ~5,000 docs:** Skip building a search index; plain SQL `contains()` / `ILIKE` on the corpus Parquet is fast enough locally with zero build overhead.
- **5,000 – 100,000 docs (SQL-native / DuckDB-Wasm static views / row-level policies):** Use **Parquet BM25 (`postings_single`, 20k–50k row groups)** — 5–15 ms locally, 0.34–0.72 MB in 8 HTTP GETs on object storage, 100% SQL-composable, and works in published browser views. Avoid tiny row groups (4k rows) at 100k+ docs: footer and pruning overhead grows faster than range savings. If using incremental segments, compact regularly to keep HTTP GET fan-out low.
- **100,000+ docs on object storage (or phrase-heavy / S3-egress-sensitive):** Use a **Quickwit/Tantivy-style immutable binary split** on object storage — **40×–156× less HTTP transfer** than Parquet `httpfs` (3–18 KB per BM25 query, 151 KB vs 14.2 MB on phrases) with a constant 2–7 GETs.
- **Hub-cached / local hot search (50k – millions of docs, sub-ms p50, phrases/fuzzy/facets):** Use **Tantivy** (0.04–0.94 ms p50, 20 MB/100k docs, 2.3 s build) or **SQLite FTS5** when zero external dependencies matter (0.06–2.3 ms on selective queries, 31 MB).
- **Avoid DuckDB `fts`:** Slower and larger than plain Parquet BM25, tied to a mutable `.duckdb` file, lacks phrase search, and strips hyphens from identifier codes.
