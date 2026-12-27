"""New public repositories and new accounts on GitHub, by month since 2023.

`per_day` numbers are what to compare: the current month is not over. Search
has only what is public today, so what was deleted since is not in the older
months.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import exuvia
import pandas as pd


@exuvia.node(timeout=900)
def by_month():
    from lib.github import GitHub

    github = GitHub()
    yesterday = datetime.now(timezone.utc).date() - timedelta(days=1)
    months = [date(y, m, 1) for y in range(2023, yesterday.year + 1) for m in range(1, 13) if date(y, m, 1) <= yesterday]
    ends = {m: min((m + timedelta(days=32)).replace(day=1) - timedelta(days=1), yesterday) for m in months}
    searches = {}
    for m in months:
        when = f"created:{m}..{ends[m]}"
        searches[f"repos/{m}"] = ("REPOSITORY", when)
        searches[f"noticed/{m}"] = ("REPOSITORY", f"{when} stars:>=10")
        searches[f"accounts/{m}"] = ("USER", f"type:user {when}")
    found = github.counts(searches)
    rows = []
    for m in months:
        days = (ends[m] - m).days + 1
        row = {"month": m, "days": days} | {f"new_{k}": found[f"{k}/{m}"] for k in ("repos", "noticed", "accounts")}
        rows.append(row | {"repos_per_day": round(row["new_repos"] / days), "accounts_per_day": round(row["new_accounts"] / days)})
    return pd.DataFrame(rows)
