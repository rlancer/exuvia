"""Corpus embeddings quantized to per-vector int8 (sec_research representation) with metadata."""

from __future__ import annotations

import exuvia
import numpy as np
import pyarrow as pa


@exuvia.node(params=["n_vectors", "dim", "n_topics"], key="passage_id")
def corpus_i8() -> pa.Table:
    from lib.bench import make_metadata, make_vectors, quantize_int8

    n = int(exuvia.param("n_vectors"))
    dim = int(exuvia.param("dim"))
    n_topics = int(exuvia.param("n_topics"))
    vecs, _ = make_vectors(n, dim, n_topics=n_topics)
    vecs_i8 = quantize_int8(vecs)
    meta = make_metadata(n)
    vec_arr = pa.FixedSizeListArray.from_arrays(pa.array(vecs_i8.ravel(), type=pa.int8()), dim)
    return pa.table({
        "passage_id": pa.array(np.arange(n, dtype=np.int32)),
        "ticker": pa.array(meta["ticker"]),
        "company": pa.array(meta["company"]),
        "sector": pa.array(meta["sector"]),
        "filed_date": pa.array(np.repeat("2025-02-15", n)),
        "year": pa.array(meta["year"]),
        "part": pa.array(np.repeat("Risk factors", n)),
        "accession": pa.array(np.repeat("0001-25-0001", n)),
        "url": pa.array(np.repeat("https://example.com/10k", n)),
        "text": pa.array(meta["text"]),
        "vector": vec_arr,
    })
