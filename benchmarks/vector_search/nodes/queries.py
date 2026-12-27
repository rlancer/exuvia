"""Benchmark queries with both float32/int8 vectors and exact float32 top-10 ground truth."""

from __future__ import annotations

import exuvia
import numpy as np
import pandas as pd


@exuvia.node(params=["n_vectors", "dim", "n_topics", "n_queries"], key="query_id")
def queries() -> pd.DataFrame:
    from lib.bench import SAMPLE_WORD_QUERIES, make_vectors, quantize_int8

    n = int(exuvia.param("n_vectors"))
    dim = int(exuvia.param("dim"))
    n_topics = int(exuvia.param("n_topics"))
    n_queries = int(exuvia.param("n_queries"))

    corpus, q_f32 = make_vectors(n, dim, n_topics=n_topics, n_queries=n_queries)
    q_i8 = quantize_int8(q_f32)
    k = min(10, n)
    # Chunked exact inner product (unit vectors -> cosine) to keep RAM bounded.
    top_scores = np.full((len(q_f32), k), -2.0, dtype=np.float32)
    top_ids = np.zeros((len(q_f32), k), dtype=np.int32)
    chunk = 50_000
    for start in range(0, n, chunk):
        end = min(start + chunk, n)
        sims = q_f32 @ corpus[start:end].T
        cand_scores = np.concatenate([top_scores, sims], axis=1)
        cand_ids = np.concatenate(
            [top_ids, np.broadcast_to(np.arange(start, end, dtype=np.int32), (len(q_f32), end - start))],
            axis=1,
        )
        part = np.argpartition(-cand_scores, k - 1, axis=1)[:, :k]
        rows = np.arange(len(q_f32))[:, None]
        sel_scores = cand_scores[rows, part]
        sel_ids = cand_ids[rows, part]
        order = np.argsort(-sel_scores, axis=1)
        top_scores = sel_scores[rows, order]
        top_ids = sel_ids[rows, order]

    return pd.DataFrame({
        "query_id": np.arange(len(q_f32), dtype=np.int32),
        "vector_f32": [row for row in q_f32],
        "vector_i8": [row for row in q_i8],
        "words": [SAMPLE_WORD_QUERIES[i % len(SAMPLE_WORD_QUERIES)] for i in range(len(q_f32))],
        "gt_top10": [row.tolist() for row in top_ids],
    })
