"""What each sampled project is, and who made its newest 100 commits: an agent, or no agent that said so.

Ten repositories fit in one GraphQL call. No name or address of a person is
kept, only how many different ones there were.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import exuvia
import pandas as pd

PER_CALL = 10
# Files that set an agent up: a sign of AI in a project whose commits say nothing.
AGENT_FILES = {
    "claude_md": "CLAUDE.md",
    "agents_md": "AGENTS.md",
    "claude_dir": ".claude",
    "cursor_dir": ".cursor",
    "cursorrules": ".cursorrules",
    "copilot_md": ".github/copilot-instructions.md",
    "gemini_md": "GEMINI.md",
}
QUERY = (
    """query($ids: [ID!]!) {
  rateLimit { cost remaining }
  nodes(ids: $ids) { ... on Repository {
    id description homepageUrl isArchived pushedAt forkCount
    primaryLanguage { name }
    licenseInfo { spdxId }
    repositoryTopics(first: 10) { nodes { topic { name } } }
    releases(first: 1, orderBy: {field: CREATED_AT, direction: ASC}) { totalCount nodes { publishedAt } }
    """
    + "\n    ".join(f'{key}: object(expression: "HEAD:{path}") {{ oid }}' for key, path in AGENT_FILES.items())
    + """
    started: defaultBranchRef { target { ... on Commit { history(first: 1, until: "2025-01-01T00:00:00Z") { totalCount } } } }
    defaultBranchRef { target { ... on Commit { history(first: 100) {
      totalCount
      nodes { oid committedDate message author { name email user { login } } }
    } } } }
  } }
}"""
)


@exuvia.node(timeout=1800)
def history(pool):
    from lib.github import GitHub
    from lib.marks import kind, marks, signatures

    github = GitHub()

    def fetch(ids):
        try:
            return [n for n in github.query(QUERY, ids=ids)["nodes"] if n]
        except RuntimeError as e:
            if len(ids) == 1:
                print(f"{ids[0]} skipped: {e}")
                return []
            half = len(ids) // 2  # too much for one answer
            return fetch(ids[:half]) + fetch(ids[half:])

    wanted = pool["repos"].set_index("repo_id")["repo"]
    batches = [list(wanted.index[i : i + PER_CALL]) for i in range(0, len(wanted), PER_CALL)]
    with ThreadPoolExecutor(4) as threads:
        found = [n for batch in threads.map(fetch, batches) for n in batch]

    repos, commits = [], []
    for n in found:
        log = ((n["defaultBranchRef"] or {}).get("target") or {}).get("history") or {"totalCount": 0, "nodes": []}
        people = set()
        for i, c in enumerate(log["nodes"]):
            author = c["author"] or {}
            who = (c["message"], author.get("name"), author.get("email"), (author.get("user") or {}).get("login"))
            what, agents = kind(*who), marks(*who)
            if what != "bot" and "author" not in agents.values():
                people.add(who[3] or who[2])
            commits.append(
                {
                    "repo_id": n["id"],
                    "newest": i,
                    "sha": c["oid"],
                    "committed_at": pd.Timestamp(c["committedDate"]),
                    "kind": what,
                    "agents": sorted(agents),
                    "marked_in": ", ".join(sorted(set(agents.values()))) or None,
                    "signed_as": signatures(*who),
                    "subject": c["message"].partition("\n")[0][:100],
                }
            )
        release = n["releases"]["nodes"]
        older = ((n["started"] or {}).get("target") or {}).get("history") or {"totalCount": 0}
        repos.append(
            {
                "repo_id": n["id"],
                "description": n["description"],
                "homepage": n["homepageUrl"] or None,
                "language": (n["primaryLanguage"] or {}).get("name"),
                "license": (n["licenseInfo"] or {}).get("spdxId"),
                "topics": [t["topic"]["name"] for t in n["repositoryTopics"]["nodes"]],
                "forks": n["forkCount"],
                "archived": n["isArchived"],
                "pushed_at": pd.Timestamp(n["pushedAt"]) if n["pushedAt"] else pd.NaT,
                "releases": n["releases"]["totalCount"],
                "first_release_at": pd.Timestamp(release[0]["publishedAt"]) if release and release[0]["publishedAt"] else pd.NaT,
                "agent_files": [path for key, path in AGENT_FILES.items() if n[key]],
                "commits_total": log["totalCount"],
                "commits_before_2025": older["totalCount"],
                "people": len(people),
            }
        )
    if not repos:
        raise RuntimeError("GitHub returned none of the sampled repositories")
    return {"repos": pd.DataFrame(repos), "commits": pd.DataFrame(commits), "usage": pd.DataFrame([github.usage])}
