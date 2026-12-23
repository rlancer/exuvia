-- Official NYC TLC Taxi Zone polygons (WGS84 EPSG:4326) with lookup metadata and centroids.
-- Unions multi-part island zones (e.g. Liberty/Ellis/Governors Island) so every location_id is unique.
-- attach: open = public_s3
-- retries: 3
-- retry_delay: 60
-- key: location_id
with merged as (
    select
        cast(locationid as integer) as location_id,
        any_value(borough) as geo_borough,
        any_value(zone) as geo_zone,
        ST_SimplifyPreserveTopology(ST_Union_Agg(geom), 0.0004) as geom
    from open.nyc_taxi.zone_geometries
    group by 1
)
select
    m.location_id,
    coalesce(z.Borough, m.geo_borough) as borough,
    coalesce(z.Zone, m.geo_zone) as zone,
    coalesce(z.service_zone, 'Other') as service_zone,
    round(ST_X(ST_Centroid(m.geom)), 5) as lon,
    round(ST_Y(ST_Centroid(m.geom)), 5) as lat,
    m.geom
from merged m
left join open.nyc_taxi.zones z
  on m.location_id = cast(z.LocationID as integer)
order by m.location_id
