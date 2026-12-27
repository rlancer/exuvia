"""Of the people whose commits Claude co-signed this month, how many are new to it, and how many are new to GitHub.

People are drawn from random moments of one working day in December, this year
and last. Somebody who commits a lot is likelier to be drawn. Only the counts
are kept, never who.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

import exuvia
import pandas as pd

MOMENTS = 6
ASKED = 50  # each costs one of 30 searches a minute
CLAUDE = '"Co-Authored-By: Claude"'
PER_CALL = 25


@exuvia.node(params=["seed"], timeout=1500)
def new_builders():
    from lib.github import GitHub

    github = GitHub()
    seed = int(exuvia.param("seed"))

    def people(signature, day, seconds, rng):
        found = set()
        for _ in range(MOMENTS):
            at = day + timedelta(seconds=rng.randrange(86400 - seconds))
            when = f"committer-date:{at:%Y-%m-%dT%H:%M:%SZ}..{at + timedelta(seconds=seconds):%Y-%m-%dT%H:%M:%SZ}"
            for c in github.search("commits", f"{signature} {when}".strip(), 100)["items"]:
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

    now = datetime.now(timezone.utc)
    last = now.year if (now.month, now.day) > (12, 16) else now.year - 1
    rows = []
    for year in (last - 1, last):
        first = datetime(year, 12, 1, tzinfo=timezone.utc)
        day = first + timedelta(days=(1 - first.weekday()) % 7 + 14)  # the third Tuesday
        for who, signature, seconds in (("signed by Claude", CLAUDE, 60), ("everybody", "", 10)):
            rng = random.Random(f"builders/{seed}/{year}/{who}")
            logins = people(signature, day, seconds, rng)
            years = joined(logins)
            row = {"year": year, "commits": who, "people": len(years), "account_from_this_year": sum(y == year for y in years), "asked": 0, "first_signed_this_year": 0}
            if signature and year == last:
                some = rng.sample(logins, min(ASKED, len(logins)))
                before = [github.search("commits", f"{CLAUDE} author:{login} committer-date:<{year}-01-01")["total_count"] for login in some]
                row |= {"asked": len(some), "first_signed_this_year": sum(n == 0 for n in before)}
            rows.append(row)
    return pd.DataFrame(rows)
