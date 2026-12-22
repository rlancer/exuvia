-- Where that Friday's rides began, by day and by night, on a grid turned 29 degrees to match Manhattan's.
-- key: part, rank
-- chart: {"title": "Busiest 100 m squares", "mark": "bar", "encoding": {"y": {"field": "zone", "type": "nominal", "sort": "-x", "title": null}, "x": {"field": "rides", "type": "quantitative", "aggregate": "sum", "title": "Rides begun"}, "color": {"field": "part", "type": "nominal", "title": null, "scale": {"range": ["#f7b500", "#1c1a17"]}}}}
with squares as (
    select
        case when minute < 300 then 'morning' when minute >= 1020 then 'night' else 'day' end as part,
        cast(floor((from_x * cos(radians(29)) - from_y * sin(radians(29))) / 100) as integer) as across,
        cast(floor((from_x * sin(radians(29)) + from_y * cos(radians(29))) / 100) as integer) as along,
        cast(count(*) as integer) as rides,
        avg(from_x) / 84333 - 73.98 as lon,
        avg(from_y) / 111050 + 40.75 as lat
    from friday_rides
    group by all
),
ranked as (
    select *, cast(row_number() over (partition by part order by rides desc, across, along) as integer) as rank
    from squares
    qualify rank <= 20
)
select r.part, r.rank, r.rides, z.zone, z.borough, round(r.lon, 5) as lon, round(r.lat, 5) as lat, r.across, r.along
from ranked r
left join taxi_zones z on ST_Contains(z.geom, ST_Point(r.lon, r.lat))
-- The simplified borders overlap by a hair.
qualify row_number() over (partition by r.part, r.rank order by z.location_id) = 1
order by r.part, r.rank
