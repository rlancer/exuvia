-- Monthly Yellow Taxi demand, revenue, fares, and tip rates per NYC Taxi Zone,
-- carrying native WGS84 GEOMETRY polygons for choropleth views and GeoJSON API queries.
-- key: location_id
with pickups as (
    select
        PULocationID as location_id,
        count(*) as pickups,
        round(sum(total_amount), 2) as revenue,
        round(avg(fare_amount), 2) as avg_fare,
        round(avg(trip_distance), 2) as avg_miles,
        round(
            100.0 * avg(case when payment_type = 1 and fare_amount > 0 then tip_amount / fare_amount end),
            1
        ) as avg_tip_pct
    from yellow_trips
    where fare_amount > 0
      and fare_amount < 500
      and trip_distance >= 0
      and trip_distance < 100
    group by 1
),
dropoffs as (
    select
        DOLocationID as location_id,
        count(*) as dropoffs
    from yellow_trips
    where fare_amount > 0 and fare_amount < 500
    group by 1
)
select
    z.location_id,
    z.borough,
    z.zone,
    z.service_zone,
    coalesce(p.pickups, 0)::bigint as pickups,
    coalesce(d.dropoffs, 0)::bigint as dropoffs,
    coalesce(p.revenue, 0.0)::double as revenue,
    coalesce(p.avg_fare, 0.0)::double as avg_fare,
    coalesce(p.avg_miles, 0.0)::double as avg_miles,
    coalesce(p.avg_tip_pct, 0.0)::double as avg_tip_pct,
    z.lon,
    z.lat,
    z.geom
from taxi_zones z
left join pickups p using (location_id)
left join dropoffs d using (location_id)
order by pickups desc, z.location_id
