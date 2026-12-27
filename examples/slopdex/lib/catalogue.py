"""The catalogue: public non-fork repositories created since 2025 with 50 stars or more, one row each.

It keeps what a project's commits add up to, and not the commits.
"""

from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from lib.evidence import PR_FIELDS, workflow
from lib.marks import classify, models
from lib.repos import AGENT_FILES

STARS = ">=50"
MOST = 1000  # what GitHub's search gives of one query
PER_CALL = 10
FIND = """query($q: String!, $after: String) {
  rateLimit { cost remaining resetAt }
  search(type: REPOSITORY, query: $q, first: 100, after: $after) {
    repositoryCount
    pageInfo { hasNextPage endCursor }
    nodes { ... on Repository { id nameWithOwner stargazerCount createdAt } }
  }
}"""
FIELDS = (
    """... on Repository {
    id nameWithOwner stargazerCount createdAt
    description homepageUrl isArchived pushedAt forkCount
    primaryLanguage { name }
    licenseInfo { spdxId }
    repositoryTopics(first: 10) { nodes { topic { name } } }
    releases(first: 1, orderBy: {field: CREATED_AT, direction: ASC}) { totalCount nodes { publishedAt } }
    """
    + PR_FIELDS
    + " ".join(f'{key}: object(expression: "HEAD:{path}") {{ oid }}' for key, path in AGENT_FILES.items())
    + """
    started: defaultBranchRef { target { ... on Commit { history(first: 1, until: "2025-01-01T00:00:00Z") { totalCount } } } }
    month1: defaultBranchRef { target { ... on Commit { history(first: 100, since: "%s", until: "%s") { totalCount nodes { parents { totalCount } message author { name email user { login } } } } } } }
    defaultBranchRef { target { ... on Commit { history(first: 100) {
      totalCount
      nodes { parents { totalCount } committedDate message author { name email user { login } } }
    } } } }
  }"""
)


def opted_out(path: Path) -> set[str]:
    lines = (line.partition("#")[0].strip().lower() for line in path.read_text(encoding="utf-8").splitlines())
    return {line for line in lines if line}


def wants_out(repo: str, out: set[str]) -> bool:
    return repo.lower() in out or repo.lower().partition("/")[0] in out


def find(github, start: datetime, end: datetime) -> list[dict]:
    """Every repository created from ``start`` up to ``end``, by halving the time until a search can list it all."""
    q = f"created:{start:%Y-%m-%dT%H:%M:%SZ}..{end - timedelta(seconds=1):%Y-%m-%dT%H:%M:%SZ} stars:{STARS} fork:false is:public"
    page = github.query(FIND, q=q, after=None)["search"]
    if page["repositoryCount"] > MOST:
        if end - start <= timedelta(seconds=1):
            raise RuntimeError("GitHub search limit exceeded even for a single second")
        middle = (start + (end - start) / 2).replace(microsecond=0)
        return find(github, start, middle) + find(github, middle, end)
    found = list(page["nodes"])
    while page["pageInfo"]["hasNextPage"]:
        page = github.query(FIND, q=q, after=page["pageInfo"]["endCursor"])["search"]
        found += page["nodes"]
    return list({n["id"]: n for n in found if n}.values())


def find_all(github, start: datetime, end: datetime, threads: int = 4) -> list[dict]:
    """``find`` over several days at once."""
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    spans = [(d, min(d + timedelta(days=1), end)) for d in days if d < end]
    with ThreadPoolExecutor(threads) as pool:
        found = [n for some in pool.map(lambda span: find(github, *span), spans) for n in some]
    return list({n["id"]: n for n in found}.values())


def label(read: int, marked: int, older: bool) -> str:
    """The same rule as nodes/projects.sql."""
    if older:
        return "Older project"
    if read < 10:
        return "Too few commits"
    share = marked / read
    return "AI-built" if share >= 0.8 else "AI-heavy" if share >= 0.5 else "Some AI" if marked else "No marks"


def _log(ref: dict | None) -> dict:
    return ((ref or {}).get("target") or {}).get("history") or {"totalCount": 0, "nodes": []}


def summary(n: dict) -> dict:
    """One repository's row, from GitHub's answer. People are counted, never named."""
    log = _log(n["defaultBranchRef"])
    kinds, days, people, agents = [], set(), set(), Counter()
    model_credits = set()
    for c in log["nodes"]:
        who, what, found = classify(c)
        if what in ("agent", "unmarked"):
            if "author" not in found.values() and (who[3] or who[2]):
                people.add(who[3] or who[2])
            model_credits.update(models(c["message"]))
            kinds.append(what)
            days.add(c["committedDate"][:10])
            agents.update(list(found))
    read, marked = len(kinds), kinds.count("agent")
    month = _log(n["month1"])
    early = Counter(classify(c)[1] for c in month["nodes"])
    older = _log(n["started"])["totalCount"] > 0
    created = pd.Timestamp(n["createdAt"])
    first = n["releases"]["nodes"]
    released = pd.Timestamp(first[0]["publishedAt"]) if first and first[0]["publishedAt"] else pd.NaT
    return {
        "repo": n["nameWithOwner"],
        "repo_id": n["id"],
        **workflow(n),
        "model_credits": sorted(model_credits),
        "url": f"https://github.com/{n['nameWithOwner']}",
        "description": n["description"],
        "label": label(read, marked, older),
        "stars": n["stargazerCount"],
        "forks": n["forkCount"],
        "language": (n["primaryLanguage"] or {}).get("name"),
        "topics": [t["topic"]["name"] for t in n["repositoryTopics"]["nodes"]],
        "license": (n["licenseInfo"] or {}).get("spdxId"),
        "homepage": n["homepageUrl"] or None,
        "created_at": created,
        "pushed_at": pd.Timestamp(n["pushedAt"]) if n["pushedAt"] else pd.NaT,
        "archived": n["isArchived"],
        "agents": sorted(agents, key=lambda a: (-agents[a], a)),
        "agent_counts": sorted(agents.values(), reverse=True),
        "agent_files": [path for key, path in AGENT_FILES.items() if n.get(key)],
        "commits": log["totalCount"],
        "commits_first_30_days": month["totalCount"],
        "early_read": early["agent"] + early["unmarked"],
        "early_marked": early["agent"],
        "commits_read": read,
        "commits_marked": marked,
        "marked_share": round(marked / read, 3) if read else None,
        "handoffs": sum(a != b for a, b in zip(kinds, kinds[1:], strict=False)),
        "active_days": len(days),
        "commits_per_active_day": round(read / len(days), 1) if days else None,
        "people": len(people),
        "releases": n["releases"]["totalCount"],
        "first_release_at": released,
        "days_to_release": (released - created).total_seconds() / 86400 if released is not pd.NaT and released >= created else None,
    }


def measure(github, found: list[dict], threads: int = 4) -> list[dict]:
    """A row for each of the repositories GitHub still has."""

    def ask(some):
        parts = []
        for i, n in enumerate(some):
            created = datetime.fromisoformat(n["createdAt"].replace("Z", "+00:00"))
            window = (f"{created:%Y-%m-%dT%H:%M:%SZ}", f"{created + timedelta(days=30):%Y-%m-%dT%H:%M:%SZ}")
            parts.append(f'r{i}: node(id: "{n["id"]}") {{ {FIELDS % window} }}')
        try:
            data = github.query("query { rateLimit { cost remaining resetAt } " + "\n".join(parts) + " }")
        except RuntimeError as e:
            if len(some) == 1:
                print(f"{some[0]['nameWithOwner']} skipped: {e}", flush=True)
                return []
            half = len(some) // 2
            return ask(some[:half]) + ask(some[half:])
        return [summary(n) for n in data.values() if n]

    with ThreadPoolExecutor(threads) as pool:
        batches = pool.map(ask, [found[i : i + PER_CALL] for i in range(0, len(found), PER_CALL)])
        return [row for rows in batches for row in rows]


def months(now: datetime) -> list[tuple[datetime, datetime]]:
    starts = [datetime(y, m, 1, tzinfo=timezone.utc) for y in range(2025, now.year + 1) for m in range(1, 13)]
    return [(s, min((s + timedelta(days=32)).replace(day=1), now)) for s in starts if s < now]
