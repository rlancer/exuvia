"""Spherical k-means centroids built with examples/sec_research/lib/index.py."""

from __future__ import annotations

import exuvia
import numpy as np
import pyarrow as pa


@exuvia.node(key="cluster")
def centroids(corpus_i8: pa.Table) -> pa.Table:
    from lib.bench import sec_index

    dim = corpus_i8.schema.field("vector").type.list_size
    vectors = corpus_i8["vector"].combine_chunks().values.to_numpy().reshape(len(corpus_i8), dim)
    n_clusters = max(1, round(len(vectors) ** 0.5))
    centres = sec_index.cluster(vectors, n_clusters).astype(np.float32)
    return pa.table({
        "cluster": pa.array(np.arange(len(centres), dtype=np.int32)),
        "centre": pa.FixedSizeListArray.from_arrays(pa.array(centres.ravel(), type=pa.float32()), dim),
    })
