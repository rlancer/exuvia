-- Every object in the satellite catalog as it was first recorded: what it is called, what it came off, and its first orbit.
-- attach: gcat = gcat
-- key: object_id
-- schedule: 0 6 * * 1
with lines as (
    select string_split(column0, chr(9)) as f
    from (
        select column0 from gcat.lines.satcat
        union all by name select column0 from gcat.lines.satcat100k
        union all by name select column0 from gcat.lines.satcat270k
    )
    where column0 not like '#%'
)
select
    trim(f[1]) as object_id,
    trim(f[6]) as name,
    nullif(trim(f[7]), '-') as given_name,
    nullif(split_part(trim(f[9]), ' ', 1), '-') as parent_id,
    -- Kilometers above the ground at the lowest and highest point.
    try_cast(trim(f[34]) as double) as perigee_km,
    try_cast(trim(f[36]) as double) as apogee_km,
    -- How far the orbit leans from the equator, in degrees: 0 stays over it, 90 passes over both poles.
    try_cast(trim(f[38]) as double) as inclination
from lines
qualify row_number() over (partition by object_id) = 1
order by object_id
