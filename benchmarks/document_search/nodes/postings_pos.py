"""General document Parquet index: impact-sorted (term, weight DESC), columnar uint32[] positions, tuned row groups."""

from __future__ import annotations

import exuvia
import numpy as np
import pandas as pd
import pyarrow as pa


@exuvia.node(params=["rg_rows"])
def postings_pos(corpus: pd.DataFrame):
    from lib.docbench import add_bm25_weights, build_postings_data, row_groups

    rg_rows = max(512, int(exuvia.param("rg_rows")))
    df, avg_dl = build_postings_data(corpus, include_positions=True, title_boost=1.0)
    df = add_bm25_weights(df, n_docs=len(corpus), avg_dl=avg_dl)
    df = df.sort_values(["term", "weight", "doc_id"], ascending=[True, False, True], ignore_index=True)
    df = df[["term", "doc_id", "weight", "ticker", "sector", "year", "positions"]]
    schema = pa.schema([
        ("term", pa.string()),
        ("doc_id", pa.int32()),
        ("weight", pa.float32()),
        ("ticker", pa.string()),
        ("sector", pa.string()),
        ("year", pa.int32()),
        ("positions", pa.list_(pa.uint32())),
    ])
    table = pa.Table.from_pandas(df, schema=schema, preserve_index=False).replace_schema_metadata(None)
    return row_groups(table, np.arange(0, len(table), rg_rows))
