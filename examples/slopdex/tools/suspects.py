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
  page: object(expression: "HEAD:index.html") { ... on Blob { text } }
  page_docs: object(expression: "HEAD:docs/index.html") { ... on Blob { text } }
  page_branch: object(expression: "gh-pages:index.html") { ... on Blob { text } }
  tree: object(expression: "HEAD:") { ... on Tree { entries { name type } } }
  releases(first: 3, orderBy: {field: CREATED_AT, direction: DESC}) { nodes { releaseAssets(first: 10) { nodes { name downloadCount } } } }
}"""
BINARY = re.compile(r"\.(exe|msi|zip|rar|7z|dmg|pkg|iso|bat|cmd|ps1|scr)$", re.I)
SHELL = re.compile(r"powershell|\biex\b|\birm\b|invoke-expression|mshta|curl[^\n]*\|\s*(ba)?sh", re.I)
FAMILIAR = ("github.com", "githubusercontent.com", "shields.io", "badge", "star-history.com", "npmjs.com", "pypi.org", "crates.io", "docs.rs")


COMMAND = re.compile(r"powershell|\bpwsh\b|\biex\b|\birm\b|\biwr\b|mshta|msiexec|cmd(\.exe)? /c|curl(\.exe)? -", re.I)
RUN = re.compile(r"win(dows)?( key)?\s*(\+|&\w+;)\s*r\b|ctrl\s*\+\s*v|paste (it|the command)|run dialog", re.I)


def page_of(n: dict) -> dict:
    """What the project's web page does with its visitor, from its source."""
    html = next((t for k in ("page", "page_docs", "page_branch") if (t := (n[k] or {}).get("text"))), "")
    links = re.findall(r"""(?:href|src|action)=["'](https?://[^"']+)|["'`](https?://[^"'`\s]+)["'`]""", html)
    hosts = sorted({h for a, b in links if (h := (urlparse(a or b).hostname or "").lower())})
    at = COMMAND.search(html)
    return {
        "page_chars": len(html),
        "page_hosts": hosts[:15],
        "page_links": sorted({re.sub(r"https?://", "hxxp//", a or b)[:160] for a, b in re.findall(r"""(https?://[^"'\s<>]*github[^"'\s<>]*)|(https?://[^"'\s<>]*file-hosting[^"'\s<>]*)""", html)})[:6],
        "page_head": re.sub(r"https?://", "hxxp//", html)[:2900] if len(html) < 4000 else "",
        "page_copies": "clipboard" in html.lower() or "execCommand" in html,
        "page_command": bool(at),
        "page_says_run": bool(RUN.search(html)),
        "page_binary": any(BINARY.search(urlparse(a or b).path) for a, b in links),
        "page_hidden": bool(re.search(r"atob\(|fromCharCode|eval\(|new Function\(", html)),
        "page_password": bool(re.search(r"(archive|zip|rar)?\s*password\s*[:=]", html, re.I)),
        "page_near": re.sub(r"https?://", "hxxp//", html[max(0, at.start() - 150) : at.end() + 200]).replace(".", "[.]") if at else "",
        "page_text": re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", re.sub(r"(?s)<(script|style).*?</\1>", " ", html)))[:600],
        "page_script": re.sub(r"https?://", "hxxp//", " ".join(re.findall(r"(?s)<script[^>]*>(.*?)</script>", html)))[:3000],
    }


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
        **page_of(n),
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
