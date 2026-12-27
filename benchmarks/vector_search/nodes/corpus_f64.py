"""Corpus embeddings stored as DOUBLE[] (float64 baseline) via Exuvia's Parquet writer."""

from __future__ import annotations

import exuvia
import numpy as np
import pyarrow as pa


@exuvia.node(params=["n_vectors", "dim", "n_topics"], key="passage_id")
def corpus_f64() -> pa.Table:
    from lib.bench import make_vectors

    n = int(exuvia.param("n_vectors"))
    dim = int(exuvia.param("dim"))
    n_topics = int(exuvia.param("n_topics"))
    vecs, _ = make_vectors(n, dim, n_topics=n_topics)
    offsets = pa.array(np.arange(0, (n + 1) * dim, dim, dtype=np.int32))
    emb = pa.ListArray.from_arrays(offsets, pa.array(vecs.astype(np.float64).ravel(), type=pa.float64()))
    return pa.table({"passage_id": pa.array(np.arange(n, dtype=np.int32)), "embedding": emb})
