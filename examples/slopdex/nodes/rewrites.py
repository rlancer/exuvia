"""Projects that say they are a rewrite of something in another language, and whether agents did the rewriting.

By what the description says: "rewrite" and "in Rust". `by_year` counts them,
and `projects` has this year's with the most stars, labelled like the rest.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

import exuvia
import pandas as pd

LANGUAGES = ["Rust", "Go", "Zig", "TypeScript", "Python", "C++", "Swift"]
TOP = """query($q: String!) {
  rateLimit { cost remaining }
  search(type: REPOSITORY, query: $q, first: 50) { nodes { ... on Repository { id nameWithOwner stargazerCount description } } }
}"""


@exuvia.node(timeout=900)
def rewrites():
    from lib.github import GitHub
    from lib.repos import read
    from lib.year import report_year

    github = GitHub()
    this = report_year(datetime.now(timezone.utc).date())
    years = range(2022, this + 1)

    def query(language, year):
        return f'rewrite "in {language}" in:description created:{year}-01-01..{year}-12-31'

    found = github.counts({f"{language}/{year}": ("REPOSITORY", query(language, year)) for language in LANGUAGES for year in years})
    by_year = pd.DataFrame({"language": language, "year": year, "rewrites": found[f"{language}/{year}"]} for language in LANGUAGES for year in years)

    top = {}
    for language in LANGUAGES:
        says = re.compile(rf"\brewr(?:ite|itten|iting)\b(?! your| any| it in).*\bin {re.escape(language)}(?!\w)", re.I)
        for n in github.query(TOP, q=f"{query(language, this)} sort:stars")["search"]["nodes"]:
            if n and says.search(n["description"] or ""):
                top.setdefault(n["id"], n | {"language": language})
    repos, commits = read(github, list(top))
    work = pd.DataFrame(commits)
    work = work[work["kind"].isin(["agent", "unmarked"])]
    read_, marked = work.groupby("repo_id").size(), work[work["kind"] == "agent"].groupby("repo_id").size()
    rows = [
        {
            "repo": top[r["repo_id"]]["nameWithOwner"],
            "language": top[r["repo_id"]]["language"],
            "stars": top[r["repo_id"]]["stargazerCount"],
            "description": r["description"],
            "older": r["commits_before_2025"] > 0,
            "commits_read": int(read_.get(r["repo_id"], 0)),
            "commits_marked": int(marked.get(r["repo_id"], 0)),
        }
        for r in repos
    ]
    return {"by_year": by_year, "projects": pd.DataFrame(rows).sort_values("stars", ascending=False, ignore_index=True)}
