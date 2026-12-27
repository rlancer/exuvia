"""Find the projects that look like bait for malware, into catalogue/suspects.parquet.

    GITHUB_TOKEN=... uvx --from exuvia python tools/suspects.py

Run it after tools/collect.py. It reads the README, the file names and the
install page of every project with two forks or fewer, as text: it opens no
page, and downloads and runs nothing. lib/suspects.py says what counts.
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from lib.github import GitHub  # noqa: E402
from lib.suspects import FIELDS, look, reasons  # noqa: E402

PER_CALL = 10


def looks(github, repos: list[str], threads: int = 6) -> dict[str, dict]:
    def ask(some: list[str]) -> dict[str, dict]:
        parts = [f"r{i}: repository(owner: {json.dumps(r.partition('/')[0])}, name: {json.dumps(r.partition('/')[2])}) {FIELDS}" for i, r in enumerate(some)]
        try:
            data = github.query("query { rateLimit { cost remaining resetAt } " + "\n".join(parts) + " }")
        except RuntimeError as e:
            if len(some) == 1:  # gone, or too much
                print(f"{some[0]} skipped: {str(e)[:120]}", flush=True)
                return {}
            return ask(some[: len(some) // 2]) | ask(some[len(some) // 2 :])
        return {r: look(n) for i, r in enumerate(some) if (n := data.get(f"r{i}"))}

    found: dict[str, dict] = {}
    with ThreadPoolExecutor(threads) as pool:
        for some in pool.map(ask, [repos[i : i + PER_CALL] for i in range(0, len(repos), PER_CALL)]):
            found |= some
    return found


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sample", type=int, default=0, help="only this many projects, the ones with no fork and the most stars first; 0 for all")
    args = ap.parse_args()
    files = sorted((ROOT / "catalogue").glob("projects-*.parquet"))
    rows = pd.concat([pd.read_parquet(f, columns=["repo", "stars", "forks"]) for f in files]).drop_duplicates("repo")
    rows = rows[rows["forks"] <= 2].sort_values(["forks", "stars"], ascending=[True, False])
    repos = list(rows["repo"])[: args.sample or None]
    github = GitHub(reserve=700)
    seen = looks(github, repos)
    why = reasons(seen)
    pd.DataFrame({"repo": list(why), "suspected": list(why.values())}, dtype="str").to_parquet(ROOT / "catalogue" / "suspects.parquet", index=False)
    print(f"{len(seen)} of {len(repos)} projects looked at, {len(why)} suspected, {github.usage}")
    print(pd.Series(list(why.values()), dtype="str").str.replace(r"\d+ accounts", "many accounts", regex=True).value_counts().to_string())


if __name__ == "__main__":
    main()
