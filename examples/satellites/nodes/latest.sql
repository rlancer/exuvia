-- What became of every object, and where it was last seen if it is still up.
-- attach: gcat = gcat
-- key: object_id
-- schedule: 0 6 * * 1
with lines as (
    select string_split(column0, chr(9)) as f
    from gcat.lines.currentcat
    where column0 not like '#%'
)
select
    trim(f[1]) as object_id,
    trim(f[5]) as active,
    trim(f[6]) as type,
    trim(f[7]) as name,
    trim(f[8]) as launched,
    trim(f[11]) as state,
    trim(f[12]) as separated,
    trim(f[13]) as status,
    trim(f[14]) as ended,
    try_cast(trim(f[17]) as double) as perigee_km,
    try_cast(trim(f[19]) as double) as apogee_km
from lines
order by object_id
