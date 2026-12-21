-- Top 100 pickup-to-dropoff Yellow Taxi corridors with straight-line WGS84 GEOMETRY.
-- Streams straight to MapLibre GL or QGIS with Accept: application/geo+json.
with pairs as (
    select
        PULocationID as pu_id,
        DOLocationID as do_id,
        count(*)::bigint as trips,
        round(avg(fare_amount), 2) as avg_fare,
        round(avg(trip_distance), 2) as avg_miles
    from yellow_trips
    where fare_amount > 0
      and fare_amount < 500
      and PULocationID <> DOLocationID
    group by 1, 2
    order by trips desc
    limit 100
)
select
    p.pu_id,
    pu.zone as pickup_zone,
    pu.borough as pickup_borough,
    p.do_id,
    doz.zone as dropoff_zone,
    doz.borough as dropoff_borough,
    p.trips,
    p.avg_fare,
    p.avg_miles,
    pu.lon as pu_lon,
    pu.lat as pu_lat,
    doz.lon as do_lon,
    doz.lat as do_lat,
    ST_MakeLine(ST_Point(pu.lon, pu.lat), ST_Point(doz.lon, doz.lat)) as geom
from pairs p
join taxi_zones pu on p.pu_id = pu.location_id
join taxi_zones doz on p.do_id = doz.location_id
order by p.trips desc
