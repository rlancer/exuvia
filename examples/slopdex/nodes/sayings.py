"""How many public commits say a few things that people and agents say, by year.

Each year's first two weeks of December, so that the years compare. GitHub
matches words and not meaning: a commit about pig feed says "slop" too.
"""

from __future__ import annotations

from datetime import datetime, timezone

import exuvia
import pandas as pd

SAYINGS = ["you're absolutely right", "slop", "vibe coded", "rewrite in rust", "fix the fix", "actually works"]


@exuvia.node(timeout=900)
def sayings():
    from lib.github import GitHub

    github = GitHub()
    now = datetime.now(timezone.utc)
    last = now.year if (now.month, now.day) > (12, 14) else now.year - 1
    rows = []
    for saying in SAYINGS:
        for year in (last - 2, last - 1, last):
            answer = github.search("commits", f'"{saying}" committer-date:{year}-12-01..{year}-12-14')
            rows.append({"saying": saying, "year": year, "commits": answer["total_count"], "incomplete": answer["incomplete_results"]})
    return pd.DataFrame(rows)
