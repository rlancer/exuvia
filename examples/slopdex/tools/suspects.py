"""What GitHub shows of the projects that look like bait: many stars, no forks, hardly a commit.

    GITHUB_TOKEN=... uvx --from exuvia python tools/suspects.py

It reads a project's README, file names, release file names and its owner's
age, next to those of ordinary young projects. It downloads and runs nothing
of theirs.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from lib.github import GitHub  # noqa: E402

PUBLISHED = "https://github.com/rlancer/exuvia/releases/download/slopdex-data/slopdex.parquet"
FIELDS = """{
  createdAt stargazerCount forkCount isArchived
  owner { __typename ... on User { createdAt repositories(privacy: PUBLIC) { totalCount } followers { totalCount } } ... on Organization { createdAt repositories(privacy: PUBLIC) { totalCount } } }
  readme: object(expression: "HEAD:README.md") { ... on Blob { text } }
  tree: object(expression: "HEAD:") { ... on Tree { entries { name type } } }
  releases(first: 3, orderBy: {field: CREATED_AT, direction: DESC}) { nodes { releaseAssets(first: 10) { nodes { name downloadCount } } } }
}"""
BINARY = re.compile(r"\.(exe|msi|zip|rar|7z|dmg|pkg|iso|bat|cmd|ps1|scr)$", re.I)
SHELL = re.compile(r"powershell|\biex\b|\birm\b|invoke-expression|mshta|curl[^\n]*\|\s*(ba)?sh", re.I)
FAMILIAR = ("github.com", "githubusercontent.com", "shields.io", "badge", "star-history.com", "npmjs.com", "pypi.org", "crates.io", "docs.rs")


def look(repo: str, n: dict | None) -> dict:
    if not n:
        return {"repo": repo, "gone": True}
    readme = (n["readme"] or {}).get("text") or ""
    links = re.findall(r"\]\((https?://[^)\s]+)|href=[\"'](https?://[^\"']+)", readme)
    links = [a or b for a, b in links]
    outside = sorted({h for u in links if (h := (urlparse(u).hostname or "").lower()) and not any(f in h for f in FAMILIAR)})
    names = sorted(e["name"] for e in (n["tree"] or {}).get("entries") or [])
    assets = [a for r in n["releases"]["nodes"] for a in r["releaseAssets"]["nodes"]]
    headings = [re.sub(r"[^a-z ]", "", h.lower()).strip() for h in re.findall(r"^#{2,3} (.+)$", readme, re.M)]
    owner = n["owner"]
    return {
        "repo": repo,
        "gone": False,
        "owner_age_days": (pd.Timestamp(n["createdAt"]) - pd.Timestamp(owner["createdAt"])).days if owner.get("createdAt") else None,
        "owner_repos": (owner.get("repositories") or {}).get("totalCount"),
        "owner_followers": (owner.get("followers") or {}).get("totalCount"),
        "stars_now": n["stargazerCount"],
        "forks_now": n["forkCount"],
        "readme_chars": len(readme),
        "headings": hashlib.sha256("|".join(headings).encode()).hexdigest()[:10] if len(headings) >= 3 else None,
        "files": hashlib.sha256("|".join(names).encode()).hexdigest()[:10] if names else None,
        "file_names": names[:15],
        "outside_hosts": outside[:8],
        "links_a_binary": any(BINARY.search(urlparse(u).path) for u in links),
        "release_binaries": sum(bool(BINARY.search(a["name"])) for a in assets),
        "downloads": sum(a["downloadCount"] for a in assets),
        "shell_line": bool(SHELL.search(readme)),
        "github_io": any(h.endswith("github.io") for h in outside),
        "readme": readme,
    }


def main() -> None:
    rows = pd.read_parquet(ROOT / "catalogue" / "slopdex.parquet") if (ROOT / "catalogue" / "slopdex.parquet").exists() else pd.read_parquet(PUBLISHED)
    few = rows[(rows["label"] == "Too few commits") & (rows["stars"] >= 100)]
    suspects = few[few["forks"] == 0]
    ordinary = few[(few["forks"] > 0) & (few["created_at"] >= "2026-09-01")].sample(400, random_state=1)
    github = GitHub(reserve=700)

    def ask(repos: list[str]) -> list[dict]:
        parts = [f"r{i}: repository(owner: {json.dumps(r.partition('/')[0])}, name: {json.dumps(r.partition('/')[2])}, followRenames: false) {FIELDS}" for i, r in enumerate(repos)]
        data = github.query("query { rateLimit { cost remaining resetAt } " + "\n".join(parts) + " }")
        return [look(r, data.get(f"r{i}")) for i, r in enumerate(repos)]

    out = []
    with ThreadPoolExecutor(6) as pool:
        for group, some in (("suspect", suspects), ("ordinary", ordinary)):
            repos = list(some["repo"])
            for got in pool.map(ask, [repos[i : i + 10] for i in range(0, len(repos), 10)]):
                out += [{"group": group, **g} for g in got]
    seen = pd.DataFrame(out).merge(rows[["repo", "stars", "commits", "language", "description", "created_at"]], on="repo")
    print(github.usage)
    (ROOT / "release").mkdir(exist_ok=True)
    seen.to_parquet(ROOT / "release" / "suspects_look.parquet", index=False)
    print(seen.groupby("group")["gone"].agg(["size", "sum", "mean"]))


if __name__ == "__main__":
    main()
