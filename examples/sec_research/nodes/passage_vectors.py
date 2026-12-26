"""An embedding per passage, made once: only days whose passages changed are sent to the model."""

from __future__ import annotations

import exuvia
import pandas as pd


@exuvia.node(partition_by="filed_date", key="passage_id", retries=1)
def passage_vectors(passages: pd.DataFrame):
    from lib import days
    from lib.models import DIMENSIONS, EMBEDDER, embed

    todo = days.changed(passages, ["passage_id", "text"], recipe=f"{EMBEDDER}/{DIMENSIONS}")
    if todo.empty:
        return None
    # The company is part of the meaning: few passages name it.
    vectors = embed([f"{p.company}, {p.part.lower()}: {p.text}" for p in todo.itertuples()])
    days.done(todo, list(todo.attrs["digests"]))
    return todo[["passage_id", "filed_date"]].assign(vector=list(vectors))
