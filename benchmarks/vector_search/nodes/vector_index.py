"""Clustered IVF-Parquet vector index: one Parquet row group per cluster via RecordBatchReader."""

from __future__ import annotations

import exuvia
import numpy as np
import pyarrow as pa


@exuvia.node(key="passage_id")
def vector_index(corpus_i8: pa.Table, centroids: pa.Table) -> pa.RecordBatchReader:
    from lib.bench import sec_index

    dim = corpus_i8.schema.field("vector").type.list_size
    vectors = corpus_i8["vector"].combine_chunks().values.to_numpy().reshape(len(corpus_i8), dim)
    centres = centroids["centre"].combine_chunks().values.to_numpy().reshape(len(centroids), dim)
    clusters = sec_index.assign(vectors, centres).astype(np.int32)
    order = np.argsort(clusters, kind="stable")
    sorted_clusters = clusters[order]
    table = corpus_i8.take(pa.array(order)).append_column("cluster", pa.array(sorted_clusters))
    _, starts = np.unique(sorted_clusters, return_index=True)
    return sec_index.row_groups(table, starts)
