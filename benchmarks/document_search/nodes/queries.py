"""Deterministic multi-workload queries (BM25, filtered, rare exact code, common Zipfian, exact phrase) with ground truth."""

from __future__ import annotations

import exuvia
import pandas as pd


@exuvia.node(params=["n_queries"], key="query_id")
def queries(corpus: pd.DataFrame) -> pd.DataFrame:
    from lib.docbench import make_queries

    return make_queries(corpus, int(exuvia.param("n_queries")))
