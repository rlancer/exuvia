-- Live zero-copy view over NOAA GHCN-Daily global TMAX observations on public AWS S3.
-- Uses -- store: view so Exuvia saves only a 200-row preview sample; downstream SQL pushes
-- filters and aggregations straight to remote Parquet (~4.3M rows/year, zero credentials).
-- attach: open = public_s3
-- store: view
-- params: focus_year
select
    ID as station_id,
    DATE as obs_date,
    cast(DATA_VALUE as double) / 10.0 as tmax_c,
    YEAR as year
from open.climate.noaa_daily($focus_year, 'TMAX')
where Q_FLAG is null
  and DATA_VALUE between -900 and 600
