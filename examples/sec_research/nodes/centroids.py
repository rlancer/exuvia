"""The centre of each cluster of passages: what a search looks at first."""

from __future__ import annotations

import exuvia
import numpy as np
import pandas as pd


@exuvia.node(key="cluster")
def centroids(passage_vectors: pd.DataFrame) -> pd.DataFrame:
    from lib.index import cluster

    vectors = np.stack(passage_vectors.sort_values("passage_id")["vector"])
    # About as many clusters as passages in each: both reads of a search stay small.
    centres = cluster(vectors, max(1, round(len(vectors) ** 0.5)))
    return pd.DataFrame({"cluster": range(len(centres)), "centre": list(centres)})
