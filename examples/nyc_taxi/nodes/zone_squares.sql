-- The city in squares of 120 m, and the taxi zone the middle of each is in: how the view knows what a spot is called.
-- key: across, up
with squares as (
    select across, up, -23700 + across * 120 + 60 as x, -28800 + up * 120 + 60 as y
    from range(396) a(across), range(400) u(up)
)
select cast(s.across as smallint) as across, cast(s.up as smallint) as up, z.location_id as zone_id
from squares s
join taxi_zones z on ST_Contains(z.geom, ST_Point(s.x / 84333 - 73.98, s.y / 111050 + 40.75))
qualify row_number() over (partition by s.across, s.up order by z.location_id) = 1
order by all
