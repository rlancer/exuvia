"""What a search of all public commits says: how many Claude signs, what they say, and who is new.

One node, because GitHub allows 30 of these searches a minute between them
all. Incomplete counts are flagged and withheld from the highlights.

- `days`: the second Tuesday of every month, one ordinary working day.
- `sayings`: a few things people and agents say, in the first two weeks of
  December. It matches words and not meaning: a commit about pig feed says
  "slop" too.
- `builders`: people drawn from random moments of a Tuesday in December.
  Somebody who commits a lot is likelier to be drawn. Only counts are kept,
  never who.
"""

from __future__ import annotations

import random
from datetime import date, datetime, timedelta, timezone

import exuvia
import pandas as pd

CLAUDE = '"Co-Authored-By: Claude"'
SAYINGS = ["you're absolutely right", "slop", "vibe coded", "rewrite in rust", "actually works"]
MOMENTS = 5
ASKED = 40
PER_CALL = 25


def tuesday(year: int, month: int, nth: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(1 - first.weekday()) % 7 + 7 * (nth - 1))


def day_count(github, day, phrase=""):
    """Retry an incomplete day in four disjoint UTC windows. Never add partial counts."""
    def search(when):
        return github.search("commits", f"{phrase} committer-date:{when}".strip())

    result = search(day)
    if not result["incomplete_results"]:
        return result["total_count"]
    total = 0
    for hour in range(0, 24, 6):
        part = search(f"{day}T{hour:02}:00:00Z..{day}T{hour+5:02}:59:59Z")
        if part["incomplete_results"]:
            return None
        total += part["total_count"]
    return total


def days(github, today: date) -> pd.DataFrame:
    # Every month since agents began to sign, and two older ones to compare with.
    months = [(2023, 12), (2024, 12)] + [(y, m) for y in range(2025, today.year + 1) for m in range(1, 13)]
    rows = []
    for day in (tuesday(y, m, 2) for y, m in months):
        if day >= today:
            break
        commits = day_count(github, day)
        signed = day_count(github, day, CLAUDE)
        valid = commits and signed is not None and signed <= commits
        rows.append({
            "day": day, "commits": commits, "signed_by_claude": signed,
            "signed_pct": round(100 * signed / commits, 2) if valid else None,
            "total_incomplete": commits is None, "signed_incomplete": signed is None,
            "incomplete": not valid,
        })
    return pd.DataFrame(rows)


def sayings(github, last: int) -> pd.DataFrame:
    rows = []
    for saying in SAYINGS:
        for year in (last - 2, last - 1, last):
            answer = github.search("commits", f'"{saying}" committer-date:{year}-12-01..{year}-12-14')
            rows.append({"saying": saying, "year": year, "commits": answer["total_count"], "incomplete": answer["incomplete_results"]})
    return pd.DataFrame(rows)


def builders(github, last: int, seed: int) -> pd.DataFrame:
    def people(signature, day, seconds, rng):
        found = set()
        for _ in range(MOMENTS):
            at = datetime(day.year, day.month, day.day) + timedelta(seconds=rng.randrange(86400 - seconds))
            when = f"committer-date:{at:%Y-%m-%dT%H:%M:%SZ}..{at + timedelta(seconds=seconds):%Y-%m-%dT%H:%M:%SZ}"
            result = github.search("commits", f"{signature} {when}".strip(), 100)
            if result["incomplete_results"]:
                continue
            for c in result["items"]:
                author = c.get("author") or {}
                if author.get("type") == "User":
                    found.add(author["login"])
        return sorted(found)

    def joined(logins):
        years = []
        for i in range(0, len(logins), PER_CALL):
            parts = [f'u{j}: user(login: "{login}") {{ createdAt }}' for j, login in enumerate(logins[i : i + PER_CALL])]
            data = github.query("query { rateLimit { cost remaining } " + " ".join(parts) + " }")
            years += [int(u["createdAt"][:4]) for u in data.values() if u]
        return years

    rows = []
    for year in (last - 1, last):
        for who, signature, seconds in (("signed by Claude", CLAUDE, 60), ("everybody", "", 10)):
            rng = random.Random(f"builders/{seed}/{year}/{who}")
            logins = people(signature, tuesday(year, 12, 2), seconds, rng)
            years = joined(logins)
            row = {"year": year, "commits": who, "people": len(years), "account_from_this_year": sum(y == year for y in years), "asked": 0, "first_signed_this_year": 0}
            if signature and year == last:
                some = rng.sample(logins, min(ASKED, len(logins)))
                before = [github.search("commits", f"{CLAUDE} author:{login} committer-date:<{year}-01-01") for login in some]
                complete = [answer["total_count"] for answer in before if not answer["incomplete_results"]]
                row |= {"asked": len(complete), "first_signed_this_year": sum(n == 0 for n in complete)}
            rows.append(row)
    return pd.DataFrame(rows)


@exuvia.node(params=["seed"], timeout=1800)
def commit_search():
    from lib.github import GitHub
    from lib.year import report_year

    github = GitHub()
    today = datetime.now(timezone.utc).date()
    last = report_year(today)
    return {
        "days": days(github, today),
        "sayings": sayings(github, last),
        "builders": builders(github, last, int(exuvia.param("seed"))),
        "usage": pd.DataFrame([github.usage]),
    }
