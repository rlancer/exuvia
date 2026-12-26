"""One filing's main document, out of a day's Parquet file of the EDGAR feed."""

from __future__ import annotations

import threading

import duckdb

DATASET = "https://huggingface.co/datasets/lfqian/sec-edgar-feed/resolve/main/"
local = threading.local()


def ten_k(path: str, accession: str) -> str:
    """The HTML of a 10-K. DuckDB reads the row group that holds it (about 15 MB), not the day."""
    if not hasattr(local, "con"):
        local.con = duckdb.connect(config={"threads": 2})
        local.con.execute("install httpfs; load httpfs; set http_retries = 6; set http_timeout = 60")
    row = local.con.execute(
        "select list_filter(documents, lambda d: d.type = '10-K')[1].text from read_parquet(?) where accession = ?",
        [DATASET + path, accession],
    ).fetchone()
    if not row or not row[0]:
        raise LookupError(f"{accession} has no 10-K document in {path}")
    return row[0]
