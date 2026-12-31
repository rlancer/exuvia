"""Skill or luck? Draw 20 reports again at random, 6,000 times, and see which bank comes first."""

import exuvia

BANKS = ["Goldman Sachs", "JPMorgan", "Bank of America", "Morgan Stanley", "Citi", "Wells Fargo", "Barclays", "UBS", "Deutsche Bank", "Nomura", "TD Securities"]
DRAWS = 6000


def first_places(misses, rng):
    """Which bank came first, draw by draw, as its place in BANKS."""
    import numpy as np

    table = misses.pivot(index="month", columns="who", values="miss")
    # Against the middle bank, so a bank is not rewarded for sitting out a hard month.
    gap = table[BANKS].sub(table["Middle bank"], axis=0).to_numpy()
    picks = rng.integers(0, len(gap), (DRAWS, len(gap)))
    return np.nanargmin(np.nanmean(gap[picks], axis=1), axis=1)


@exuvia.node(key=["measure", "bank"])
def draws(misses):
    import numpy as np
    import pandas as pd

    rows = []
    for measure, g in misses.groupby("measure"):
        first = first_places(g, np.random.default_rng(7))
        rows += [(measure, bank, float((first == i).mean())) for i, bank in enumerate(BANKS)]
    return pd.DataFrame(rows, columns=["measure", "bank", "first"])
