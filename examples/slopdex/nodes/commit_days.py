"""Public commits on the second Tuesday of every month, and how many of them Claude or Cursor signed.

One ordinary working day a month, since a search can only count. `incomplete`
means GitHub ran out of time counting the signed ones, so the number is
rough. Agents that don't sign are not in it.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import exuvia
import pandas as pd

SIGNED = {"claude": '"Co-Authored-By: Claude"', "cursor": '"Co-authored-by: Cursor"'}


@exuvia.node(timeout=1500)
def commit_days():
    from lib.github import GitHub

    github = GitHub()
    today = datetime.now(timezone.utc).date()
    rows = []
    # Every month since agents began to sign, and two older ones to compare with.
    for first in [date(2023, 12, 1), date(2024, 12, 1)] + [date(y, m, 1) for y in range(2025, today.year + 1) for m in range(1, 13)]:
        day = first + timedelta(days=(1 - first.weekday()) % 7 + 7)
        if day >= today:
            break
        row = {"day": day, "commits": github.search("commits", f"committer-date:{day}")["total_count"], "incomplete": False}
        for agent, signature in SIGNED.items():
            answer = github.search("commits", f"{signature} committer-date:{day}") if day.year >= 2025 else {"total_count": 0, "incomplete_results": False}
            row[agent] = answer["total_count"]
            row["incomplete"] |= answer["incomplete_results"]
        rows.append(row | {"signed_pct": round(100 * (row["claude"] + row["cursor"]) / row["commits"], 2)})
    return pd.DataFrame(rows)
