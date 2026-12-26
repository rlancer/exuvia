"""Which passages each word is in and what it adds to their score (BM25), sorted by word."""

from __future__ import annotations

import exuvia
import numpy as np
import pandas as pd


@exuvia.node()
def keyword_index(vector_index: pd.DataFrame):
    import pyarrow as pa
    from lib.index import postings, row_groups

    found = postings(vector_index)
    where = vector_index[["passage_id", "cluster", "ticker", "sector", "year"]].iloc[found.pop("row")].reset_index(drop=True)
    table = pa.Table.from_pandas(pd.concat([found, where], axis=1), preserve_index=False).replace_schema_metadata(None)
    return row_groups(table, np.arange(0, len(table), 20_000))
