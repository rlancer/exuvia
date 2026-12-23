"""Every ride for hire in New York since 2009, counted without reading one.

The city publishes a Parquet file for each month and kind of car. A Parquet file
ends with a footer that says how many rows it has, so DuckDB reads a few
kilobytes of a file and the rides stay where they are. Months already counted are
in `lib/counted.py`: only the newer ones are asked for, one at a time.
"""

from __future__ import annotations

import time

import duckdb
import exuvia
import pandas as pd
from lib.counted import COUNTED

FILES = "https://d37ci6vzurychx.cloudfront.net/trip-data/{kind}_tripdata_{month}.parquet"


def _count(con: duckdb.DuckDBPyConnection, kind: str, month: str) -> int | None:
    """The rows in a month's file, or None while the city has not published it."""
    try:
        return con.execute("select num_rows from parquet_file_metadata(?)", [FILES.format(kind=kind, month=month)]).fetchone()[0]
    except duckdb.Error as error:
        if "404" in str(error) or "403" in str(error):
            return None
        raise


@exuvia.node(key=["month", "kind"], schedule="0 7 * * 1", retries=3, retry_delay=15)
def ride_counts() -> pd.DataFrame:
    con = duckdb.connect()
    con.execute("install httpfs; load httpfs; set http_retry_backoff = 2.0")
    this_month = pd.Timestamp.now("UTC").strftime("%Y-%m")
    rows = []
    for kind, (first, counts) in COUNTED.items():
        months = [m.strftime("%Y-%m") for m in pd.date_range(first, this_month, freq="MS")]
        rows += [(month, kind, rides) for month, rides in zip(months, counts, strict=False)]
        for month in months[len(counts) :]:
            rides = _count(con, kind, month)
            if rides is None:
                break
            rows.append((month, kind, rides))
            time.sleep(0.2)
    return pd.DataFrame(rows, columns=["month", "kind", "rides"]).sort_values(["month", "kind"], ignore_index=True)
