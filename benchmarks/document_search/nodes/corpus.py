"""Deterministic Zipfian document corpus with titles, bodies, metadata, planted phrases, and exact codes."""

from __future__ import annotations

import exuvia
import pandas as pd


@exuvia.node(params=["n_docs", "words_per_doc"], key="doc_id")
def corpus() -> pd.DataFrame:
    from lib.docbench import make_corpus

    return make_corpus(int(exuvia.param("n_docs")), int(exuvia.param("words_per_doc")))
