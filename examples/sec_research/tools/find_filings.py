"""Bring data/filings.csv up to date: every 10-K the companies in data/companies.csv filed.

    uv run python examples/sec_research/tools/find_filings.py 2021-01-01

The filings are in a public dataset with one Parquet file per day of EDGAR's
feed. Which day a company filed on is only in those files, so this reads the
few small columns of each day once (about a second a day, 24 at a time) and
keeps what it finds in a list the project can fetch from. With no date it
starts from the newest filing already in the list.
"""

from __future__ import annotations

import csv
import json
import sys
import threading
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import duckdb

DATA = Path(__file__).resolve().parent.parent / "data"
DATASET = "lfqian/sec-edgar-feed"
FIELDS = ["ticker", "filed_date", "period", "accession", "path"]
local = threading.local()


def days(since: date) -> list[str]:
    """The dataset's day files from ``since`` on, as paths inside it."""
    paths = []
    for year in range(since.year, date.today().year + 1):
        for quarter in range(1, 5):
            url = f"https://huggingface.co/api/datasets/{DATASET}/tree/main/data/year={year}/quarter={quarter}"
            try:
                with urllib.request.urlopen(url, timeout=30) as r:
                    paths += [f["path"] for f in json.load(r)]
            except urllib.error.HTTPError as e:
                if e.code != 404:  # a quarter that has not started
                    raise
    return [p for p in paths if p[-12:-8].isdigit() and p[-16:-8] >= f"{since:%Y%m%d}"]


def ten_ks(path: str, tickers: dict[str, str]) -> list[dict[str, str]]:
    if not hasattr(local, "con"):
        local.con = duckdb.connect(config={"threads": 2})
        local.con.execute("install httpfs; load httpfs; set http_retries = 6")
    found = local.con.execute(
        "select cik, filed_date, period, accession from read_parquet(?) where form_type = '10-K'",
        [f"https://huggingface.co/datasets/{DATASET}/resolve/main/{path}"],
    ).fetchall()
    return [
        dict(zip(FIELDS, (tickers[cik], str(filed), period, accession, path), strict=True))
        for cik, filed, period, accession in found
        if cik in tickers
    ]


def main() -> None:
    with open(DATA / "companies.csv", newline="") as f:
        tickers = {f"{int(r['cik']):010d}": r["ticker"] for r in csv.DictReader(f)}
    listed = DATA / "filings.csv"
    known = list(csv.DictReader(open(listed, newline=""))) if listed.exists() else []
    since = date.fromisoformat(sys.argv[1] if len(sys.argv) > 1 else max(r["filed_date"] for r in known))
    paths = days(since)
    print(f"reading {len(paths)} days since {since}", flush=True)
    rows = {r["accession"]: r for r in known}
    with ThreadPoolExecutor(24) as pool:
        for n, found in enumerate(pool.map(lambda p: ten_ks(p, tickers), paths), 1):
            rows.update({r["accession"]: r for r in found})
            if n % 100 == 0:
                print(f"{n}/{len(paths)} days, {len(rows)} filings", flush=True)
    with open(listed, "w", newline="") as f:
        out = csv.DictWriter(f, FIELDS, lineterminator="\n")
        out.writeheader()
        out.writerows(sorted(rows.values(), key=lambda r: (r["filed_date"], r["ticker"])))
    print(f"{len(rows)} filings in {listed}")


if __name__ == "__main__":
    main()
