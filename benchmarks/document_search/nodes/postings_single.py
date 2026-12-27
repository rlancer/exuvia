"""Monolithic Parquet inverted index matching examples/sec_research (sorted by term, 20k-row groups)."""

from __future__ import annotations

import exuvia
import numpy as np
import pandas as pd
import pyarrow as pa


@exuvia.node()
def postings_single(corpus: pd.DataFrame):
    from lib.docbench import add_bm25_weights, build_postings_data, row_groups

    df, avg_dl = build_postings_data(corpus, include_positions=False, title_boost=1.0)
    df = add_bm25_weights(df, n_docs=len(corpus), avg_dl=avg_dl)
    df = df.sort_values(["term", "doc_id"], ignore_index=True)
    df = df[["term", "doc_id", "weight", "ticker", "sector", "year"]]
    table = pa.Table.from_pandas(df, preserve_index=False).replace_schema_metadata(None)
    return row_groups(table, np.arange(0, len(table), 20_000))
