"""When the AI-built and AI-heavy projects got their 1,000th star, into catalogue/stars.parquet.

    SLOPDEX_TOKEN=... uvx --from exuvia python tools/stars.py

Run it after tools/collect.py. GitHub does not tell a workflow's own token who
starred what, so this needs a person's: a fine-grained one that reads public
repositories and nothing else will do. Without one it does nothing, and the
award for the fastest to 1,000 stars has no candidates. Only the time of that
one star is kept, never whose it is.
"""

from __future__ import annotations

import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pandas as pd

CATALOGUE = Path(__file__).resolve().parent.parent / "catalogue"


def thousandth_star(http: httpx.Client, repo: str) -> str | None:
    """Of the stars it still has: the last of the tenth page of a hundred."""
    problem = ""
    for attempt in range(4):
        try:
            r = http.get(f"/repos/{repo}/stargazers", params={"per_page": 100, "page": 10})
        except httpx.TransportError as e:
            problem = repr(e)
            time.sleep(2**attempt)
            continue
        if r.status_code == 200:
            stars = r.json()
            return stars[99]["starred_at"] if len(stars) == 100 else None
        if r.status_code in (404, 451):  # gone since
            return None
        problem = f"{r.status_code}: {r.text[:200]}"
        if r.status_code == 401 or "not accessible" in r.text:
            break  # the token may not, however often it asks
        used_up = r.headers.get("x-ratelimit-remaining") == "0"
        seconds = int(r.headers.get("x-ratelimit-reset", 0)) - time.time() + 5 if used_up else float(r.headers.get("retry-after", 0)) or 60 * (attempt + 1)
        print(f"Waiting {seconds:.0f} s for GitHub: {problem[:160]}", flush=True)
        time.sleep(max(1, seconds))
    raise RuntimeError(f"GitHub did not say when {repo} was starred: {problem}")


def main() -> None:
    token = os.environ.get("SLOPDEX_TOKEN")
    if not token:
        print("No SLOPDEX_TOKEN: leaving out when projects got their 1,000th star.")
        return
    rows = pd.concat([pd.read_parquet(f, columns=["repo", "label", "stars"]) for f in sorted(CATALOGUE.glob("projects-*.parquet"))])
    path = CATALOGUE / "stars.parquet"
    known = pd.read_parquet(path) if path.exists() else pd.DataFrame({"repo": [], "thousandth_star_at": []})
    ours = rows[rows["label"].isin(["AI-built", "AI-heavy"]) & (rows["stars"] >= 1000)]["repo"].drop_duplicates()
    todo = sorted(set(ours) - set(known["repo"]))
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github.star+json", "User-Agent": "slopdex"}
    with httpx.Client(base_url="https://api.github.com", headers=headers, timeout=60, follow_redirects=True) as http, ThreadPoolExecutor(4) as threads:
        at = list(threads.map(lambda repo: thousandth_star(http, repo), todo))
    new = pd.DataFrame({"repo": todo, "thousandth_star_at": pd.to_datetime(pd.Series(at, dtype="object"), utc=True)})
    pd.concat([known, new] if len(known) else [new], ignore_index=True).to_parquet(path, index=False)
    print(f"{len(todo)} projects asked about, {sum(a is not None for a in at)} with a date")


if __name__ == "__main__":
    main()
