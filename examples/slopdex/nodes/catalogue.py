"""Every public project created since 2025 with 50 stars or more, with its label: the Slopdex itself.

Reads the files `tools/collect.py` leaves in `catalogue/`, or without them
the newest published ones, from the `slopdex-data` release on GitHub.
"""

from __future__ import annotations

import io
from pathlib import Path

import exuvia
import httpx
import pandas as pd

PUBLISHED = "https://github.com/rlancer/exuvia/releases/download/slopdex-data/slopdex.parquet"


@exuvia.node(key=["repo"], timeout=900)
def catalogue():
    from lib.catalogue import opted_out, wants_out
    from lib.suspects import LABEL

    files = sorted(Path("catalogue").glob("projects-*.parquet"))
    if files:
        rows = pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)
        suspects = Path("catalogue/suspects.parquet")  # from tools/suspects.py
        if suspects.exists():
            rows = rows.merge(pd.read_parquet(suspects), on="repo", how="left")
    else:
        r = httpx.get(PUBLISHED, follow_redirects=True, timeout=120)
        r.raise_for_status()
        rows = pd.read_parquet(io.BytesIO(r.content))
    if "suspected" not in rows:
        rows["suspected"] = None
    rows["suspected"] = rows["suspected"].astype("str").where(rows["suspected"].notna(), None)
    # Named, and not linked to: nobody should land there from here.
    bait = rows["suspected"].notna()
    rows.loc[bait, "label"] = LABEL
    rows.loc[bait, ["url", "homepage"]] = None
    # A project that moved is found under both names, and one can ask to be left out later.
    out = opted_out(Path("data/opt_out.txt"))
    rows = rows[~rows["repo"].map(lambda repo: wants_out(repo, out))]
    return rows.sort_values(["stars", "repo"], ascending=[False, True]).drop_duplicates("repo", ignore_index=True)
