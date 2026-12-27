"""Stars a day of the AI-built and AI-heavy projects with 1,000 stars or more, into catalogue/stars.parquet.

    GITHUB_TOKEN=... uvx --from exuvia python tools/stars.py

Run it after tools/collect.py. GitHub counts the stars a project still has,
by day, and does not say whose they are. A day of its may start some hours
from UTC's. Projects that are in the file are not asked about again.
"""

from __future__ import annotations

import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pandas as pd

CATALOGUE = Path(__file__).resolve().parent.parent / "catalogue"
WEEKS = 30  # the most a page has
LEFT_FOR_OTHERS = 150  # calls an hour, for the repository's other workflows


def ask(http: httpx.Client, path: str, **params) -> list[dict] | None:
    problem = ""
    for attempt in range(5):
        try:
            r = http.get(path, params=params)
        except httpx.TransportError as e:
            problem = repr(e)
            time.sleep(2**attempt)
            continue
        left, reset = int(r.headers.get("x-ratelimit-remaining", 1000)), int(r.headers.get("x-ratelimit-reset", 0)) - time.time() + 5
        if r.status_code == 200:
            if left < LEFT_FOR_OTHERS and reset > 0:
                print(f"Waiting {reset:.0f} s: {left} calls left this hour", flush=True)
                time.sleep(reset)
            return r.json()
        if r.status_code in (404, 451):  # gone since
            return None
        problem = f"{r.status_code}: {r.text[:200]}"
        if r.status_code == 401 or "not accessible" in r.text:
            break  # the token may not, however often it asks
        seconds = reset if left == 0 else float(r.headers.get("retry-after", 0)) or 60 * (attempt + 1)
        print(f"Waiting {seconds:.0f} s for GitHub: {problem[:160]}", flush=True)
        time.sleep(max(1, seconds))
    raise RuntimeError(f"GitHub did not answer {path}: {problem}")


def history(http: httpx.Client, repo: str) -> list[dict]:
    """A row for each day the project got stars. Pages go back to the week it was created."""
    rows = []
    for page in range(1, 101):
        weeks = ask(http, f"/repos/{repo}/stargazers/history", per_page=WEEKS, page=page)
        for week in weeks or []:
            sunday = datetime.fromtimestamp(week["week"], timezone.utc).date()
            rows += [{"repo": repo, "day": sunday + timedelta(days=i), "stars": n} for i, n in enumerate(week["days"]) if n]
        if not weeks or len(weeks) < WEEKS:
            break
    return sorted(rows, key=lambda row: row["day"])


def main() -> None:
    projects = pd.concat([pd.read_parquet(f, columns=["repo", "label", "stars"]) for f in sorted(CATALOGUE.glob("projects-*.parquet"))])
    ours = projects[projects["label"].isin(["AI-built", "AI-heavy"]) & (projects["stars"] >= 1000)]["repo"]
    path = CATALOGUE / "stars.parquet"
    known = pd.read_parquet(path) if path.exists() else pd.DataFrame({"repo": pd.Series(dtype="str"), "day": pd.Series(dtype="object"), "stars": pd.Series(dtype="int64")})
    todo = sorted(set(ours) - set(known["repo"]))
    headers = {"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}", "Accept": "application/vnd.github+json", "User-Agent": "slopdex"}
    with httpx.Client(base_url="https://api.github.com", headers=headers, timeout=60, follow_redirects=True) as http, ThreadPoolExecutor(4) as threads:
        new = [row for rows in threads.map(lambda repo: history(http, repo), todo) for row in rows]
    rows = pd.concat([known, pd.DataFrame(new)], ignore_index=True) if new else known
    rows["day"] = pd.to_datetime(rows["day"])
    rows.to_parquet(path, compression="zstd", index=False)
    print(f"{len(todo)} projects asked about, {len({row['repo'] for row in new})} with a history, {len(rows)} days in all")


if __name__ == "__main__":
    main()
