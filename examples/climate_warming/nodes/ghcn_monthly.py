"""NOAA GHCN-Monthly v4 homogenized (QCF) land temperatures, partitioned by decade.

Downloads NOAA NCEI's quality-controlled, homogenized monthly mean temperature
archive (~44 MB, CC0 public domain, ~27k global stations, updated daily/monthly),
parses fixed-width station metadata (.inv) and monthly observations (.dat) in
DuckDB C++, and writes one Parquet partition per decade (1950s..2020s).

On incremental or scheduled runs, ``exuvia.partitions()`` skips already-stored
historical decades and refreshes only the newest decade partition.
"""

from __future__ import annotations

import io
import tarfile
import tempfile
import urllib.request
from pathlib import Path

import duckdb
import exuvia

GHCNM_URL = "https://www.ncei.noaa.gov/pub/data/ghcn/v4/ghcnm.tavg.latest.qcf.tar.gz"
START_YEAR = 1950


@exuvia.node(
    partition_by="decade",
    key=["station_id", "year"],
    schedule="0 6 * * 1",
    retries=2,
)
def ghcn_monthly():
    existing = exuvia.partitions()
    min_year = max((int(p) for p in existing), default=START_YEAR)

    req = urllib.request.Request(
        GHCNM_URL,
        headers={"User-Agent": "exuvia-climate-warming-example/1.0"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        archive_bytes = resp.read()

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        inv_path = tmp / "ghcnm.inv"
        dat_path = tmp / "ghcnm.dat"
        with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:gz") as tf:
            inv_member = next(m for m in tf.getmembers() if m.name.endswith(".inv"))
            dat_member = next(m for m in tf.getmembers() if m.name.endswith(".dat"))
            inv_f = tf.extractfile(inv_member)
            dat_f = tf.extractfile(dat_member)
            assert inv_f is not None and dat_f is not None
            inv_path.write_bytes(inv_f.read())
            dat_path.write_bytes(dat_f.read())

        month_exprs = ",\n                ".join(
            f"case when trim(substr(line, {20 + m * 8}, 5)) = '-9999' "
            f"or nullif(substr(line, {26 + m * 8}, 1), ' ') is not null "
            f"then null "
            f"else cast(trim(substr(line, {20 + m * 8}, 5)) as double) / 100.0 "
            f"end as m{m + 1:02d}"
            for m in range(12)
        )

        # Parse fixed-width NOAA files directly in DuckDB C++ and materialize
        # to Arrow before the temporary directory is cleaned up.
        rel = duckdb.sql(
            f"""
            with inv as (
                select
                    substr(line, 1, 11) as station_id,
                    cast(trim(substr(line, 13, 8)) as double) as lat,
                    cast(trim(substr(line, 22, 9)) as double) as lon,
                    nullif(cast(trim(substr(line, 32, 6)) as double), -999.0) as elevation_m,
                    trim(substr(line, 39, 30)) as station_name
                from read_csv(
                    '{inv_path.as_posix()}',
                    header = false,
                    sep = chr(1),
                    quote = '',
                    escape = '',
                    auto_detect = false,
                    columns = {{'line': 'VARCHAR'}}
                )
            ),
            dat as (
                select
                    substr(line, 1, 11) as station_id,
                    cast(substr(line, 12, 4) as integer) as year,
                    (cast(substr(line, 12, 4) as integer) // 10) * 10 as decade,
                    {month_exprs}
                from read_csv(
                    '{dat_path.as_posix()}',
                    header = false,
                    sep = chr(1),
                    quote = '',
                    escape = '',
                    auto_detect = false,
                    columns = {{'line': 'VARCHAR'}}
                )
                where cast(substr(line, 12, 4) as integer) >= {int(min_year)}
            )
            select
                d.station_id,
                i.station_name,
                i.lat,
                i.lon,
                i.elevation_m,
                d.year,
                d.decade,
                d.m01, d.m02, d.m03, d.m04, d.m05, d.m06,
                d.m07, d.m08, d.m09, d.m10, d.m11, d.m12
            from dat d
            join inv i using (station_id)
            where coalesce(d.m01, d.m02, d.m03, d.m04, d.m05, d.m06,
                           d.m07, d.m08, d.m09, d.m10, d.m11, d.m12) is not null
            order by d.decade, d.station_id, d.year
            """
        )
        return rel.arrow()
