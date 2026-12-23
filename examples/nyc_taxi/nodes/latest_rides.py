"""The latest Friday the city has published, 5 a.m. to 5 a.m.: yellow cabs, and Uber and Lyft.

Files come out about two months late, so the node looks for the newest month
that has both. They say which of 263 zones a ride began and ended in, not where.
"""

from __future__ import annotations

import time

import duckdb
import exuvia
import pandas as pd

FILES = "https://d37ci6vzurychx.cloudfront.net/trip-data/{kind}_tripdata_{month}.parquet"


def _published(con: duckdb.DuckDBPyConnection, kind: str, month: str) -> bool:
    try:
        con.execute("select num_rows from parquet_file_metadata(?)", [FILES.format(kind=kind, month=month)])
        return True
    except duckdb.Error as error:
        if "404" in str(error) or "403" in str(error):
            return False
        raise
    finally:
        time.sleep(0.2)


@exuvia.node(schedule="0 7 * * 1", retries=3, retry_delay=15)
def latest_rides() -> pd.DataFrame:
    con = duckdb.connect()
    con.execute("install httpfs; load httpfs; set http_retry_backoff = 2.0")
    now = pd.Timestamp.now("UTC").tz_localize(None)
    months = [(now - pd.DateOffset(months=back)).strftime("%Y-%m") for back in range(9)]
    month = next((m for m in months if _published(con, "fhvhv", m) and _published(con, "yellow", m)), None)
    if month is None:
        raise RuntimeError(f"No month from {months[-1]} to {months[0]} has both files")
    # The last Friday whose night is over before the file ends.
    friday = pd.Timestamp(f"{month}-01") + pd.offsets.MonthEnd(0) - pd.Timedelta(days=1)
    friday -= pd.Timedelta(days=(friday.dayofweek - 4) % 7)
    parts = []
    for kind, fields in {
        "yellow": "tpep_pickup_datetime as picked_up, tpep_dropoff_datetime as dropped_off",
        "fhvhv": "pickup_datetime as picked_up, dropoff_datetime as dropped_off",
    }.items():
        parts.append(
            f"""
            select '{"cab" if kind == "yellow" else "app"}' as kind, {fields},
                   cast(PULocationID as smallint) as from_zone, cast(DOLocationID as smallint) as to_zone
            from read_parquet('{FILES.format(kind=kind, month=month)}')
            """
        )
    return con.execute(
        f"""
        select kind, picked_up, dropped_off, from_zone, to_zone,
               cast(date_diff('minute', timestamp '{friday}' + interval 5 hour, picked_up) as smallint) as minute
        from ({" union all ".join(parts)})
        where picked_up >= timestamp '{friday}' + interval 5 hour
          and picked_up < timestamp '{friday}' + interval 29 hour
          and dropped_off > picked_up
        order by all
        """
    ).df()
