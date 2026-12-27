"""Collect the full catalogue into catalogue/, one Parquet file per month of creation.

    GITHUB_TOKEN=... uvx --from exuvia python tools/collect.py

A month that has its file is not read again, so a run that stops carries on
where it was; delete catalogue/ to read everything afresh. A full run can span multiple hourly API limits.
`--sample 40` reads 40 projects, from a day of two months, to try it.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

from lib.catalogue import find_all, measure, months, opted_out, wants_out  # noqa: E402
from lib.github import GitHub  # noqa: E402

AI = ("AI-built", "AI-heavy")


def save(rows: pd.DataFrame, path: Path) -> None:
    part = path.with_suffix(".part")  # a file that is there is a whole one
    rows.to_parquet(part, compression="zstd", index=False)
    part.replace(path)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=PROJECT / "catalogue")
    ap.add_argument("--until", type=float, default=float("inf"), help="start no month after this time, in seconds since 1970")
    ap.add_argument("--sample", type=int, default=0, help="only this many projects, of one day in each of two months")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    began = time.monotonic()
    # 700 of the hour's 5,000 points are left for the repository's other workflows.
    github = GitHub(reserve=700)
    out = opted_out(PROJECT / "data" / "opt_out.txt")
    # Resuming a run must use the original search boundary, including its partial month.
    manifest = args.out / "snapshot.json"
    if manifest.exists():
        snapshot = json.loads(manifest.read_text())
        if snapshot["sample"] != args.sample:
            raise RuntimeError("Use a separate output directory for a sample")
    else:
        if list(args.out.glob("projects-*.parquet")):
            raise RuntimeError("Unversioned catalogue. Start a fresh collection in an empty directory.")
        snapshot = {"schema": 2, "cutoff": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
                    "sample": args.sample, "months": {}}
        manifest.write_text(json.dumps(snapshot))
    wanted = months(datetime.fromisoformat(snapshot["cutoff"]))
    if args.sample:
        wanted = [(start, start + timedelta(days=1)) for start in (wanted[5][0], wanted[-1][1] - timedelta(days=2))]
    for start, end in reversed(wanted):
        path = args.out / f"projects-{start:%Y-%m}.parquet"
        if path.exists() and start.strftime("%Y-%m") in snapshot["months"]:
            continue
        if time.time() > args.until:
            print("Out of time: run it again to carry on.", flush=True)
            return 3
        found = [n for n in find_all(github, start, end) if not wants_out(n["nameWithOwner"], out)]
        print(f"{start:%Y-%m}: {len(found)} projects to read, {github.usage}, {(time.monotonic() - began) / 60:.1f} min", flush=True)
        if args.sample:
            found = found[: args.sample // 2]
        rows = pd.DataFrame(measure(github, found))
        rows["read_at"] = pd.Timestamp.now(tz="UTC").floor("s")
        if len(rows) < 0.9 * len(found):
            raise RuntimeError(f"{start:%Y-%m}: GitHub answered for only {len(rows)} of {len(found)} projects")
        save(rows, path)
        snapshot["months"][start.strftime("%Y-%m")] = {"found": len(found), "read": len(rows), "skipped": len(found)-len(rows)}
        part = manifest.with_suffix(".part")
        part.write_text(json.dumps(snapshot, indent=2))
        part.replace(manifest)
        print(f"{start:%Y-%m}: {len(rows)} of {len(found)} projects, {int(rows['label'].isin(AI).sum())} AI-built or AI-heavy, {github.usage}, {(time.monotonic() - began) / 60:.0f} min", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
