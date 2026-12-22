"""Who was the best team in the world, and for how long: one row per spell at the top of the ratings."""

from __future__ import annotations

import exuvia
import pandas as pd


@exuvia.node(key=["since"], params=["settled_after", "idle_years"])
def number_one(ratings: pd.DataFrame) -> pd.DataFrame:
    """A team counts once it has played `settled_after` matches, and while it has played in the last `idle_years`."""
    settled_after = int(exuvia.param("settled_after", 10))
    idle_years = float(exuvia.param("idle_years", 8))
    now: dict[str, float] = {}
    seen: dict[str, pd.Timestamp] = {}
    reigns: list[dict] = []
    ratings = ratings.sort_values("match_id")
    # A day's matches are all in before anyone is crowned.
    for day, played in ratings.groupby("match_date", sort=True):
        day = pd.Timestamp(day)
        for m in played.itertuples(index=False):
            for team, rating, nth in ((m.home_team, m.home_after, m.home_played), (m.away_team, m.away_after, m.away_played)):
                seen[team] = day
                if nth >= settled_after:
                    now[team] = rating
        awake = {t: r for t, r in now.items() if (day - seen[t]).days <= idle_years * 365.25}
        if not awake:
            continue
        best = max(awake, key=awake.__getitem__)
        # A tie leaves the holder in place.
        if reigns and awake.get(reigns[-1]["team"]) == awake[best]:
            best = reigns[-1]["team"]
        if not reigns or reigns[-1]["team"] != best:
            if reigns:
                reigns[-1]["until"] = day
            reigns.append({"team": best, "since": day, "until": day, "rating": awake[best]})
        reigns[-1]["until"] = day
        reigns[-1]["rating"] = max(reigns[-1]["rating"], awake[best])
    out = pd.DataFrame(reigns).rename(columns={"rating": "best_rating"})
    out["days"] = (out["until"] - out["since"]).dt.days
    out["since"], out["until"] = out["since"].dt.date, out["until"].dt.date
    return out
