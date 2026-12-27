"""Public projects created since 2025 with 50 stars or more, with its label: the Slopdex itself.

Reads the files `tools/collect.py` leaves in `catalogue/`, or without them
the newest published ones, from the `slopdex-data` release on GitHub.
"""

from __future__ import annotations

import io
from pathlib import Path

import exuvia
import httpx
import pandas as pd
import pyarrow as pa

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
    # Releases before the workflow audit have no PR or window measurements.
    # Typed nulls keep downstream SQL usable without inventing zeros.
    for key, dtype in {
        "agent_counts": pa.list_(pa.int64()), "pr_agents": pa.list_(pa.string()),
        "branch_agents": pa.list_(pa.string()), "model_credits": pa.list_(pa.string()),
        "prs_read": pa.int64(), "early_read": pa.int64(), "early_marked": pa.int64(),
    }.items():
        if key not in rows:
            rows[key] = pd.Series(index=rows.index, dtype=pd.ArrowDtype(dtype))
        else:
            rows[key] = rows[key].astype(pd.ArrowDtype(dtype))
    if "suspected" not in rows:
        rows["suspected"] = None
    rows["suspected"] = rows["suspected"].astype("str").where(rows["suspected"].notna(), None)
    if "activity_label" not in rows:
        rows["activity_label"] = rows["label"].where(rows["label"] != LABEL)
    # Retain the mark label separately from the screening decision.
    rows["suspected"] = rows["suspected"].str.replace("hides an address", "references an address", regex=False)
    bait = rows["suspected"].notna()
    rows.loc[bait, "label"] = LABEL
    rows.loc[bait, ["url", "homepage"]] = None
    # A project that moved is found under both names, and one can ask to be left out later.
    out = opted_out(Path("data/opt_out.txt"))
    rows = rows[~rows["repo"].map(lambda repo: wants_out(repo, out))].copy()
    if "repo_id" in rows:
        rows = rows.sort_values("read_at")
        rows = rows[rows["repo_id"].isna() | ~rows["repo_id"].duplicated(keep="last")]
    # Do not name projects on a shared-filename or related-domain signal alone.
    weak = rows["suspected"].notna() & ~rows["suspected"].str.contains("file-installer.cc", regex=False, na=False)
    rows.loc[weak, "repo"] = [f"Withheld #{i + 1}" for i in range(int(weak.sum()))]
    for key in ("description", "repo_id", "topics"):
        if key in rows:
            rows.loc[weak, key] = None
    rows = rows.sort_values(["stars", "repo"], ascending=[False, True]).drop_duplicates("repo", ignore_index=True)
    # Avoid pandas-specific nested dtype metadata on the wire.
    return pa.Table.from_pandas(rows, preserve_index=False).replace_schema_metadata()
