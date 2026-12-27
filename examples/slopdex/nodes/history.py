"""What each sampled project is, and who made its newest 100 commits: an agent, or no agent that said so.

Ten repositories fit in one GraphQL call. No name or address of a person is
kept, only how many different ones there were.
"""

from __future__ import annotations

import exuvia
import pandas as pd


@exuvia.node(timeout=1800)
def history(pool):
    from lib.github import GitHub
    from lib.repos import read

    github = GitHub()
    repos, commits = read(github, list(pool["repos"]["repo_id"]))
    if not repos:
        raise RuntimeError("GitHub returned none of the sampled repositories")
    return {"repos": pd.DataFrame(repos), "commits": pd.DataFrame(commits), "usage": pd.DataFrame([github.usage])}
