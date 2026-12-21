-- Natural Earth 110m world country polygons (WGS84 EPSG:4326) with centroids.
-- Fixes Natural Earth's ISO_A3 = '-99' entries (France, Norway, etc.) via ADM0_A3,
-- excludes Antarctica for balanced world map framing, and simplifies rings for fast rendering.
-- attach: open = public_s3
-- key: iso_a3
with raw as (
    select
        case
            when ISO_A3 is null or ISO_A3 = '-99' then ADM0_A3
            else ISO_A3
        end as iso_a3,
        ADMIN as country,
        CONTINENT as continent,
        SUBREGION as subregion,
        geom
    from open.geo.world_countries
    where ADM0_A3 <> 'ATA'
      and geom is not null
),
merged as (
    select
        iso_a3,
        any_value(country) as country,
        any_value(continent) as continent,
        any_value(subregion) as subregion,
        ST_SimplifyPreserveTopology(ST_Union_Agg(geom), 0.12) as geom
    from raw
    group by 1
)
select
    iso_a3,
    country,
    continent,
    subregion,
    round(ST_X(ST_Centroid(geom)), 4) as lon,
    round(ST_Y(ST_Centroid(geom)), 4) as lat,
    geom
from merged
order by iso_a3
