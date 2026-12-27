"""What repositories are, and who made their newest 100 commits. No name or address of a person is kept."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from lib.evidence import PR_FIELDS, workflow
from lib.marks import classify, models, signatures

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
    "cline_rules": ".clinerules",
    "roo_rules": ".roorules",
    "roo_dir": ".roo",
    "openhands_dir": ".openhands",
    "windsurf_dir": ".windsurf",
    "windsurf_rules": ".windsurfrules",
    "kiro_dir": ".kiro",
    "codex_dir": ".codex",
    "opencode_config": "opencode.json",
    "aider_config": ".aider.conf.yml",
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
    + PR_FIELDS
    + "\n    ".join(f'{key}: object(expression: "HEAD:{path}") {{ oid }}' for key, path in AGENT_FILES.items())
    + """
    started: defaultBranchRef { target { ... on Commit { history(first: 1, until: "2025-01-01T00:00:00Z") { totalCount } } } }
    defaultBranchRef { target { ... on Commit { history(first: 100) {
      totalCount
      nodes { parents { totalCount } oid committedDate message author { name email user { login } } }
    } } } }
  } }
}"""
)


def read(github, ids: list[str]) -> tuple[list[dict], list[dict]]:
    """A row per repository, and a row per commit. One that GitHub no longer has is left out."""

    def fetch(some):
        try:
            return [n for n in github.query(QUERY, ids=some)["nodes"] if n]
        except RuntimeError as e:
            if len(some) == 1:
                print(f"{some[0]} skipped: {e}")
                return []
            half = len(some) // 2  # too much for one answer
            return fetch(some[:half]) + fetch(some[half:])

    batches = [ids[i : i + PER_CALL] for i in range(0, len(ids), PER_CALL)]
    with ThreadPoolExecutor(4) as threads:
        found = [n for batch in threads.map(fetch, batches) for n in batch]

    repos, commits = [], []
    for n in found:
        log = ((n["defaultBranchRef"] or {}).get("target") or {}).get("history") or {"totalCount": 0, "nodes": []}
        people = set()
        for i, c in enumerate(log["nodes"]):
            who, what, agents = classify(c)
            if what in ("agent", "unmarked") and "author" not in agents.values() and (who[3] or who[2]):
                people.add(who[3] or who[2])
            commits.append(
                {
                    "repo_id": n["id"],
                    "newest": i,
                    "sha": c["oid"],
                    "committed_at": pd.Timestamp(c["committedDate"]),
                    "kind": what,
                    "agents": sorted(agents),
                    "agent_sources": [agents[a] for a in sorted(agents)],
                    "model_credits": models(c["message"]),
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
                **workflow(n),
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
                "agent_files": [path for key, path in AGENT_FILES.items() if n.get(key)],
                "commits_total": log["totalCount"],
                "commits_before_2025": older["totalCount"],
                "people": len(people),
            }
        )
    return repos, commits
