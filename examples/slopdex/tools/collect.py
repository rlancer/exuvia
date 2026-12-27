"""Collect the full catalogue into catalogue/, one Parquet file per month of creation.

    GITHUB_TOKEN=... uvx --from exuvia python tools/collect.py

A month that has its file is not read again, so a run that stops carries on
where it was; delete catalogue/ to read everything afresh. It takes about
four hours for all of it, most of them waiting for GitHub's hourly limit.
`--sample 40` reads 40 projects, from a day of two months, to try it.
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

from lib.catalogue import find_all, measure, months, opted_out, thousandth_stars, wants_out  # noqa: E402
from lib.github import GitHub  # noqa: E402

AI = ("AI-built", "AI-heavy")


def save(rows: pd.DataFrame, path: Path) -> None:
    part = path.with_suffix(".part")  # a file that is there is a whole one
    rows.to_parquet(part, compression="zstd", index=False)
    part.replace(path)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=PROJECT / "catalogue")
    ap.add_argument("--minutes", type=float, default=1e9, help="start no month after this long")
    ap.add_argument("--sample", type=int, default=0, help="only this many projects, of one day in each of two months")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    began = time.monotonic()
    # 700 of the hour's 5,000 points are left for the repository's other workflows.
    github = GitHub(reserve=700)
    out = opted_out(PROJECT / "data" / "opt_out.txt")
    wanted = months(datetime.now(timezone.utc).replace(microsecond=0))
    if args.sample:
        wanted = [(start, start + timedelta(days=1)) for start in (wanted[5][0], wanted[-1][1] - timedelta(days=2))]
    for start, end in reversed(wanted):
        path = args.out / f"projects-{start:%Y-%m}.parquet"
        if path.exists():
            continue
        if (time.monotonic() - began) / 60 > args.minutes:
            print("Out of time: run it again to carry on.", flush=True)
            return 3
        found = [n for n in find_all(github, start, end) if not wants_out(n["nameWithOwner"], out)]
        print(f"{start:%Y-%m}: {len(found)} projects to read, {github.usage}, {(time.monotonic() - began) / 60:.1f} min", flush=True)
        if args.sample:
            found = found[: args.sample // 2]
        rows = pd.DataFrame(measure(github, found))
        print(f"{start:%Y-%m}: {len(rows)} read, {github.usage}, {(time.monotonic() - began) / 60:.1f} min", flush=True)
        fast = list(rows[rows["label"].isin(AI) & (rows["stars"] >= 1000)]["repo_id"])
        at = thousandth_stars(github, fast)
        if len(at) < 0.8 * len(fast):  # some lost stars since; all of them means that GitHub said no
            raise RuntimeError(f"{start:%Y-%m}: the 1,000th star of only {len(at)} of {len(fast)} projects")
        rows["thousandth_star_at"] = pd.to_datetime(rows["repo_id"].map(at), utc=True)
        rows["read_at"] = pd.Timestamp.now(tz="UTC").floor("s")
        if len(rows) < 0.9 * len(found):
            raise RuntimeError(f"{start:%Y-%m}: GitHub answered for only {len(rows)} of {len(found)} projects")
        save(rows, path)
        print(f"{start:%Y-%m}: {len(rows)} of {len(found)} projects, {int(rows['label'].isin(AI).sum())} AI-built or AI-heavy, {github.usage}, {(time.monotonic() - began) / 60:.0f} min", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
