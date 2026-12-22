-- Up to 160 spots on the streets of every taxi zone, picked from where cabs really stopped in 2010.
-- Today's files say only which zone a ride began in: the view needs somewhere in it to put the car.
-- key: zone_id, pick
with stops as (
    select pickup_lon as lon, pickup_lat as lat from gps_rides where pickup_lon is not null
    union all
    select dropoff_lon, dropoff_lat from gps_rides where dropoff_lon is not null
),
-- Squares of about 10 m that more than one ride used: a street, and not a stray fix.
squares as (
    select round(lon, 4) as lon, round(lat, 4) as lat, count(*) as stops
    from stops group by all having count(*) > 1
),
placed as (
    select z.location_id as zone_id, s.lon, s.lat, s.stops
    from squares s
    join taxi_zones z on ST_Contains(z.geom, ST_Point(s.lon, s.lat))
),
-- Busier spots come up more often, by the logarithm. The hash makes every run pick the same ones.
picked as (
    select *, row_number() over (
        partition by zone_id
        order by -ln((hash(lon, lat) % 1000003 + 1) / 1000005.0) / ln(1 + stops), lon, lat
    ) as pick
    from placed
),
-- The Newark zone and the far islands are off the map the cabs drew: their middle has to do.
all_zones as (
    select zone_id, cast(pick as integer) as pick, lon, lat from picked where pick <= 160
    union all
    select location_id, 1, lon, lat from taxi_zones where location_id not in (select zone_id from placed)
)
select
    zone_id,
    pick,
    cast(round((lon + 73.98) * 84333) as integer) as x,
    cast(round((lat - 40.75) * 111050) as integer) as y
from all_zones
order by zone_id, pick
