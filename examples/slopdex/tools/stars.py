"""Stars a day of the AI-built and AI-heavy projects with 1,000 stars or more, into catalogue/stars.parquet.

    GITHUB_TOKEN=... uvx --from exuvia python tools/stars.py

Run it after tools/collect.py. GitHub counts the stars a project still has,
by day, and does not say whose they are. A day of its may start some hours
from UTC's. Projects that are in the file are not asked about again.
"""

from __future__ import annotations

import argparse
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
            try:
                return r.json()
            except ValueError as e:
                problem = f"the answer does not parse: {e}"
                time.sleep(2**attempt)
                continue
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


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--until", type=float, default=float("inf"), help="start nothing new after this time, in seconds since 1970")
    args = ap.parse_args()
    projects = pd.concat([pd.read_parquet(f, columns=["repo", "label", "stars"]) for f in sorted(CATALOGUE.glob("projects-*.parquet"))])
    ours = projects[projects["label"].isin(["AI-built", "AI-heavy"]) & (projects["stars"] >= 1000)]["repo"]
    path = CATALOGUE / "stars.parquet"
    known = pd.read_parquet(path) if path.exists() else pd.DataFrame({"repo": pd.Series(dtype="str"), "day": pd.Series(dtype="object"), "stars": pd.Series(dtype="int64")})
    todo = sorted(set(ours) - set(known["repo"]))
    headers = {"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}", "Accept": "application/vnd.github+json", "User-Agent": "slopdex"}
    with httpx.Client(base_url="https://api.github.com", headers=headers, timeout=60, follow_redirects=True) as http, ThreadPoolExecutor(4) as threads:
        for i in range(0, max(len(todo), 1), 50):  # the file is written at least once, if only with no rows
            if time.time() > args.until:
                print(f"Out of time with {len(todo) - i} projects to go: run it again to carry on.", flush=True)
                return 3
            new = [row for rows in threads.map(lambda repo: history(http, repo), todo[i : i + 50]) for row in rows]
            observed = pd.Timestamp.now(tz="UTC").floor("s")
            for row in new:
                row["stars_read_at"] = observed
            known = pd.concat([known, pd.DataFrame(new)], ignore_index=True) if new else known
            known["day"] = pd.to_datetime(known["day"])
            part = path.with_suffix(".part")
            known.to_parquet(part, compression="zstd", index=False)
            part.replace(path)
            print(f"{min(i + 50, len(todo))} of {len(todo)} projects, {len(known)} days in all", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
