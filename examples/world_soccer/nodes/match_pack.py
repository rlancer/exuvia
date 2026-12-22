"""All the matches in one small row, packed for the view.

Fifty thousand matches as JSON are several megabytes. Here each fact is a
little-endian array, one number per match in the order they were played, base64
in a string column: 13 bytes a match before compression. The view adds the
swings up from 1500 to get every rating back.
"""

from __future__ import annotations

import base64

import exuvia
import numpy as np
import pandas as pd

EPOCH = pd.Timestamp("1872-01-01")


def pack(values, dtype: str) -> str:
    values = np.asarray(values)
    out = values.astype(dtype)
    if not np.array_equal(out, values):
        raise ValueError(f"a value does not fit in {dtype}")
    return base64.b64encode(out.tobytes()).decode("ascii")


@exuvia.node(key=["packed_through"])
def match_pack(matches: pd.DataFrame, ratings: pd.DataFrame, teams: pd.DataFrame) -> pd.DataFrame:
    m = matches.merge(ratings[["match_id", "swing"]], on="match_id", validate="one_to_one").sort_values("match_id")
    # The same order as the view reads `teams` in.
    number = {team: i for i, team in enumerate(sorted(teams["team"]))}
    cups = m["tournament"].value_counts().index.tolist()
    cup = {name: i for i, name in enumerate(cups)}
    # bit 0: neutral ground; bits 1-2: a shootout, won by the home team (1) or the away team (2).
    shootout = np.where(m["shootout_winner"].isna(), 0, np.where(m["shootout_winner"] == m["home_team"], 1, 2))
    return pd.DataFrame(
        [
            {
                "packed_through": pd.Timestamp(m["match_date"].max()).date(),
                "matches": len(m),
                "tournaments": "|".join(cups),
                "day": pack((pd.to_datetime(m["match_date"]) - EPOCH).dt.days, "<u2"),
                "home": pack(m["home_team"].map(number), "<u2"),
                "away": pack(m["away_team"].map(number), "<u2"),
                "home_score": pack(m["home_score"], "u1"),
                "away_score": pack(m["away_score"], "u1"),
                "tournament": pack(m["tournament"].map(cup), "<u2"),
                "flags": pack(m["neutral"].astype(int).to_numpy() + shootout * 2, "u1"),
                "swing": pack(np.rint(m["swing"] * 10).astype(int), "<i2"),
            }
        ]
    )
