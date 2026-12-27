"""A random sample of the public repositories created since 2025 with at least 10 stars.

GitHub's search has no random order, so the sample comes from random windows
of time. For each stratum (creation year and star band) it takes every
repository created in ten windows, then draws from those. `strata` keeps how
many repositories each stratum has in all, to weigh the sample by.
"""

from __future__ import annotations

import random
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import exuvia
import pandas as pd

BANDS = {"10-49": "10..49", "50-499": "50..499", "500+": ">=500"}
WINDOWS = 10
SEARCH = """query($q: String!, $after: String) {
  rateLimit { cost remaining }
  search(type: REPOSITORY, query: $q, first: 100, after: $after) {
    repositoryCount
    pageInfo { hasNextPage endCursor }
    nodes { ... on Repository { id nameWithOwner stargazerCount createdAt } }
  }
}"""


@exuvia.node(params=["sample_size", "seed"], timeout=900)
def pool():
    from lib.github import GitHub

    github = GitHub()
    now = datetime.now(timezone.utc).replace(microsecond=0)
    # A stratum's own random numbers, so one more star band does not redraw the others.
    seed, size = int(exuvia.param("seed")), int(exuvia.param("sample_size"))

    def search(start, end, stars, after=None):
        q = f"created:{start:%Y-%m-%dT%H:%M:%SZ}..{end:%Y-%m-%dT%H:%M:%SZ} stars:{stars} fork:false sort:stars"
        return github.query(SEARCH, q=q, after=after)["search"]

    def everything(start, end, stars):
        page = search(start, end, stars)
        found = list(page["nodes"])
        while page["pageInfo"]["hasNextPage"]:
            page = search(start, end, stars, page["pageInfo"]["endCursor"])
            found += page["nodes"]
        return [n for n in found if n]

    years = {y: (datetime(y, 1, 1, tzinfo=timezone.utc), min(datetime(y + 1, 1, 1, tzinfo=timezone.utc), now)) for y in range(2025, now.year + 1)}
    keys = [(year, band) for year in years for band in BANDS]
    want = max(1, round(size / len(keys)))

    def stratum(key):
        year, band = key
        start, end = years[year]
        rng = random.Random(f"{seed}/{year}/{band}")
        population = search(start, end - timedelta(seconds=1), BANDS[band])["repositoryCount"]
        # Windows long enough to hold about four times what is wanted between them.
        share = min(1.0, 4 * want / max(population, 1))
        length = (end - start) * share / WINDOWS
        slot = (end - start) / WINDOWS
        found = {}
        for i in range(WINDOWS):  # one window in each tenth of the year, so none overlap
            opens = start + slot * i + (slot - length) * rng.random()
            for n in everything(opens, opens + length - timedelta(seconds=1), BANDS[band]):
                found[n["id"]] = n
        drawn = rng.sample(sorted(found.values(), key=lambda n: n["id"]), min(want, len(found)))
        return {"year": year, "stars_band": band, "population": population, "in_windows": len(found), "sampled": len(drawn)}, drawn

    with ThreadPoolExecutor(3) as pool:
        done = list(pool.map(stratum, keys))
    repos = pd.DataFrame(
        {"repo_id": n["id"], "repo": n["nameWithOwner"], "year": s["year"], "stars_band": s["stars_band"], "stars": n["stargazerCount"], "created_at": pd.Timestamp(n["createdAt"])}
        for s, drawn in done
        for n in drawn
    )
    return {"repos": repos, "strata": pd.DataFrame(s for s, _ in done), "usage": pd.DataFrame([github.usage])}
