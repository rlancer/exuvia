"""A random sample of the public repositories created since 2025 with at least 10 stars.

GitHub's search has no random order, so the sample comes from random windows
of time. For each stratum (creation year and star band) it takes every
repository created in ten windows, then draws from those. `strata` keeps how
many repositories each stratum has in all, to weigh the sample by.
"""

from __future__ import annotations

import random
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import exuvia
import pandas as pd

BANDS = {"10-49": "10..49", "50-499": "50..499", "500+": ">=500"}


@exuvia.node(params=["sample_size", "seed"], timeout=900)
def pool():
    from lib.github import GitHub
    from lib.sample import draw

    github = GitHub()
    now = datetime.now(timezone.utc).replace(microsecond=0)
    # A stratum's own random numbers, so one more star band does not redraw the others.
    seed, size = int(exuvia.param("seed")), int(exuvia.param("sample_size"))

    years = {y: (datetime(y, 1, 1, tzinfo=timezone.utc), min(datetime(y + 1, 1, 1, tzinfo=timezone.utc), now)) for y in range(2025, now.year + 1)}
    keys = [(year, band) for year in years for band in BANDS]
    want = max(1, round(size / len(keys)))

    def stratum(key):
        year, band = key
        population, seen, drawn = draw(github, *years[year], BANDS[band], want, random.Random(f"{seed}/{year}/{band}"))
        return {"year": year, "stars_band": band, "population": population, "in_windows": seen, "sampled": len(drawn)}, drawn

    with ThreadPoolExecutor(3) as pool:
        done = list(pool.map(stratum, keys))
    repos = pd.DataFrame(
        {"window_id": n["window_id"], "repo_id": n["id"], "repo": n["nameWithOwner"], "year": s["year"], "stars_band": s["stars_band"], "stars": n["stargazerCount"], "created_at": pd.Timestamp(n["createdAt"])}
        for s, drawn in done
        for n in drawn
    )
    return {"repos": repos, "strata": pd.DataFrame(s for s, _ in done), "usage": pd.DataFrame([github.usage])}
