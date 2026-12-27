"""How much projects did in their first 30 days, by the year they were created.

A random sample of the projects with 50 stars or more from each year since
2022. An older project has had longer to earn its stars, so the years are not
quite alike.
"""

from __future__ import annotations

import random
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import exuvia
import pandas as pd

EACH_YEAR = 100
PER_CALL = 20


@exuvia.node(params=["seed"], timeout=900)
def pace():
    from lib.github import GitHub
    from lib.sample import draw

    github = GitHub()
    seed = int(exuvia.param("seed"))
    settled = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=30)

    def sample(year):
        start, end = datetime(year, 1, 1, tzinfo=timezone.utc), min(datetime(year + 1, 1, 1, tzinfo=timezone.utc), settled)
        if end <= start:
            return []
        return [n | {"year": year} for n in draw(github, start, end, ">=50", EACH_YEAR, random.Random(f"pace/{seed}/{year}"))[2]]

    def first_month(some):
        parts = []
        for i, n in enumerate(some):
            created = datetime.fromisoformat(n["createdAt"].replace("Z", "+00:00"))
            window = f'since: "{created:%Y-%m-%dT%H:%M:%SZ}", until: "{created + timedelta(days=30):%Y-%m-%dT%H:%M:%SZ}"'
            parts.append(
                f'r{i}: node(id: "{n["id"]}") {{ ... on Repository {{ '
                f"defaultBranchRef {{ target {{ ... on Commit {{ history(first: 1, {window}) {{ totalCount }} }} }} }} "
                "releases(first: 1, orderBy: {field: CREATED_AT, direction: ASC}) { nodes { publishedAt } } } }"
            )
        data = github.query("query { rateLimit { cost remaining } " + " ".join(parts) + " }")
        rows = []
        for i, n in enumerate(some):
            log = (((data[f"r{i}"] or {}).get("defaultBranchRef") or {}).get("target") or {}).get("history")
            if not log:
                continue
            release = data[f"r{i}"]["releases"]["nodes"]
            created = pd.Timestamp(n["createdAt"])
            out = pd.Timestamp(release[0]["publishedAt"]) if release and release[0]["publishedAt"] else None
            rows.append({"year": n["year"], "commits": log["totalCount"], "released": out is not None and pd.Timedelta(0) <= out - created <= pd.Timedelta(days=30)})
        return rows

    with ThreadPoolExecutor(3) as threads:
        repos = [n for drawn in threads.map(sample, range(2022, settled.year + 1)) for n in drawn]
        found = threads.map(first_month, [repos[i : i + PER_CALL] for i in range(0, len(repos), PER_CALL)])
        first = pd.DataFrame(row for rows in found for row in rows)
    # A project with no commit in its first month was moved in from elsewhere, or filled later.
    first = first[first["commits"] > 0]
    by_year = first.groupby("year")
    return pd.DataFrame(
        {
            "projects": by_year.size(),
            "median_commits": by_year["commits"].median(),
            "busiest_tenth_commits": by_year["commits"].quantile(0.9).round(),
            "over_100_commits_pct": by_year["commits"].agg(lambda c: round(100 * (c >= 100).mean(), 1)),
            "released_pct": by_year["released"].agg(lambda r: round(100 * r.mean(), 1)),
        }
    ).reset_index()
