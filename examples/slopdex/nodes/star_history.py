"""Stars a day of the AI-built and AI-heavy projects with 1,000 stars or more, for the curves and the fastest.

Of the stars each still has. Reads what `tools/stars.py` leaves in
`catalogue/`, or without it the newest published one.
"""

from __future__ import annotations

import io
from pathlib import Path

import exuvia
import httpx
import pandas as pd

PUBLISHED = "https://github.com/rlancer/exuvia/releases/download/slopdex-data/star_history.parquet"


@exuvia.node(key=["repo", "day"], timeout=600)
def star_history(catalogue):
    path = Path("catalogue/stars.parquet")
    if path.exists():
        rows = pd.read_parquet(path)
    else:
        r = httpx.get(PUBLISHED, follow_redirects=True, timeout=120)
        r.raise_for_status()
        rows = pd.read_parquet(io.BytesIO(r.content))
    allowed = catalogue.loc[catalogue["label"].isin(["AI-built", "AI-heavy"]) & (catalogue["stars"] >= 1000), "repo"]
    rows = rows[rows["repo"].isin(allowed)]
    rows = rows.sort_values(["repo", "day"], ignore_index=True)
    rows["total"] = rows.groupby("repo")["stars"].cumsum()
    return rows
