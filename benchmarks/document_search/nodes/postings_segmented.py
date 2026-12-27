"""Incremental LSM-style segmented postings: local (tf, doc_len) per segment so new batches never rewrite old segments."""

from __future__ import annotations

import exuvia
import numpy as np
import pandas as pd
import pyarrow as pa


@exuvia.node(params=["n_segments", "rg_rows"])
def postings_segmented(corpus: pd.DataFrame):
    from lib.docbench import build_postings_data, row_groups

    n_seg = max(1, int(exuvia.param("n_segments")))
    rg_rows = max(512, int(exuvia.param("rg_rows")))
    df, _ = build_postings_data(corpus, include_positions=False, title_boost=1.0)
    # Assign each document to an immutable batch segment (mimicking daily/batch partitioned runs).
    seg_size = max(1, (len(corpus) + n_seg - 1) // n_seg)
    df["segment"] = (df["doc_id"] // seg_size).astype(np.int32)
    df = df.sort_values(["segment", "term", "doc_id"], ignore_index=True)
    df = df[["segment", "term", "doc_id", "tf", "doc_len", "ticker", "sector", "year"]]
    table = pa.Table.from_pandas(df, preserve_index=False).replace_schema_metadata(None)
    return row_groups(table, np.arange(0, len(table), rg_rows))
