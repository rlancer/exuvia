"""BM25 keyword postings index sorted by term in 20,000-row Parquet row groups."""

from __future__ import annotations

import exuvia
import numpy as np
import pandas as pd
import pyarrow as pa


@exuvia.node()
def keyword_index(vector_index: pd.DataFrame) -> pa.RecordBatchReader:
    from lib.bench import sec_index

    found = sec_index.postings(vector_index)
    where = vector_index[["passage_id", "cluster", "ticker", "sector", "year"]].iloc[found.pop("row")].reset_index(drop=True)
    table = pa.Table.from_pandas(pd.concat([found, where], axis=1), preserve_index=False).replace_schema_metadata(None)
    return sec_index.row_groups(table, np.arange(0, len(table), 20_000))
