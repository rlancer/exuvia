# Vector search benchmarks

An Exuvia project that benchmarks Exuvia's own vector search patterns — using
Exuvia's real Parquet writer, DuckDB query engine, and `httpfs` range reader —
and optionally compares them against peer vector engines on the exact same
corpus and queries.

## Run it

Default run (20,000 × 512-dim passages, ~10–15 seconds):

```bash
uv run exuvia run benchmarks/vector_search
uv run exuvia serve benchmarks/vector_search
```

Scale up via run parameters (without editing code):

```bash
uv run exuvia run benchmarks/vector_search --param n_vectors=100000 --param dim=512
uv run exuvia run benchmarks/vector_search --param n_vectors=100000 --param dim=1536
```

Include peer vector engines (`faiss`, `usearch`, `lancedb`, `chromadb`) alongside
Exuvia and DuckDB `vss`:

```bash
uv run --with faiss-cpu --with usearch --with lancedb --with chromadb \
  exuvia run benchmarks/vector_search
```

## What each stage measures

| Stage | Nodes | What it benchmarks |
|---|---|---|
| **Corpus** | `corpus_f32`, `corpus_f64`, `corpus_i8`, `queries` | Writes realistic 2-topic blended unit embeddings through Exuvia's real Parquet writer (`FLOAT[]`, `DOUBLE[]`, `TINYINT[]`) and computes exact float32 top-10 ground truth |
| **IVF index** | `centroids`, `vector_index`, `cluster_contents`, `keyword_index` | Builds the `examples/sec_research` clustered IVF-Parquet + BM25 index (1 row group per cluster via `pa.RecordBatchReader`) |
| **Benchmarks** | `bench_brute_force`, `bench_ivf`, `bench_httpfs`, `bench_peers` | Measures brute-force scan latency & row groups, IVF local latency & Recall@10 across probe counts, exact HTTP byte-range reads & GET counts over `httpfs`, and optional peer DB comparisons |
| **Summary** | `summary` | Unified SQL table comparing latency (`p50_ms`, `p95_ms`), disk size, HTTP transfer, and `recall10_pct` across every engine and mode |
