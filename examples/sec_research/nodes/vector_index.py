"""Every passage with its vector, sorted by cluster, one Parquet row group per cluster.

Only passages that exist now are joined, so one that is gone leaves the
index although its vector is still stored.
"""

from __future__ import annotations

import exuvia
import numpy as np
import pandas as pd


@exuvia.node(key="passage_id")
def vector_index(passages: pd.DataFrame, passage_vectors: pd.DataFrame, centroids: pd.DataFrame):
    import pyarrow as pa
    from lib.index import assign, row_groups

    rows = passages.merge(passage_vectors[["passage_id", "vector"]], on="passage_id")
    rows["cluster"] = assign(np.stack(rows["vector"]), np.stack(centroids["centre"]))
    rows = rows.sort_values(["cluster", "passage_id"], ignore_index=True)
    vectors = np.stack(rows.pop("vector"))
    table = pa.Table.from_pandas(rows, preserve_index=False).replace_schema_metadata(None)
    table = table.append_column("vector", pa.FixedSizeListArray.from_arrays(pa.array(vectors.ravel()), vectors.shape[1]))
    return row_groups(table, np.unique(rows["cluster"], return_index=True)[1])
