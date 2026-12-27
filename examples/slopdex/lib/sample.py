"""Repositories drawn at random, which GitHub's search has no order for: all of some random windows of time, then a draw from those."""

from __future__ import annotations

import random
from datetime import timedelta

WINDOWS = 10
SEARCH = """query($q: String!, $after: String) {
  rateLimit { cost remaining }
  search(type: REPOSITORY, query: $q, first: 100, after: $after) {
    repositoryCount
    pageInfo { hasNextPage endCursor }
    nodes { ... on Repository { id nameWithOwner stargazerCount createdAt } }
  }
}"""


def draw(github, start, end, stars: str, want: int, rng: random.Random) -> tuple[int, int, list[dict]]:
    """How many repositories there are, how many were in the windows, and ``want`` of them."""

    def search(opens, closes, after=None):
        q = f"created:{opens:%Y-%m-%dT%H:%M:%SZ}..{closes:%Y-%m-%dT%H:%M:%SZ} stars:{stars} fork:false is:public sort:stars"
        return github.query(SEARCH, q=q, after=after)["search"]

    def everything(opens, closes):
        page = search(opens, closes)
        found = list(page["nodes"])
        while page["pageInfo"]["hasNextPage"]:
            page = search(opens, closes, page["pageInfo"]["endCursor"])
            found += page["nodes"]
        return [n for n in found if n]

    second = timedelta(seconds=1)
    population = search(start, end - second)["repositoryCount"]
    # Windows long enough to hold about four times what is wanted between them.
    length = (end - start) * min(1.0, 4 * want / max(population, 1)) / WINDOWS
    slot = (end - start) / WINDOWS
    found = {}
    for i in range(WINDOWS):  # one window in each tenth of the time, so none overlap
        opens = start + slot * i + (slot - length) * rng.random()
        for n in everything(opens, opens + length - second):
            found[n["id"]] = n | {"window_id": i}
    drawn = rng.sample(sorted(found.values(), key=lambda n: n["id"]), min(want, len(found)))
    return population, len(found), drawn
