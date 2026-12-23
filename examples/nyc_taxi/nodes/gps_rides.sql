-- Every yellow cab ride of one month, with the exact spots where it began and ended.
-- The city's files have those for 2009 and 2010 only: the later ones give a neighborhood, and no more.
-- A spot is null where the meter had no GPS fix or the ride left the area drawn.
-- attach: open = public_s3
-- retries: 3
-- retry_delay: 60
-- params: friday
with raw as (
    select
        cast(pickup_datetime as timestamp) as picked_up,
        cast(dropoff_datetime as timestamp) as dropped_off,
        pickup_longitude, pickup_latitude, dropoff_longitude, dropoff_latitude,
        trip_distance, fare_amount, tip_amount, total_amount, passenger_count
    from open.nyc_taxi.yellow(left($friday, 7))
)
select
    picked_up,
    dropped_off,
    case when pickup_longitude between -74.06 and -73.70 and pickup_latitude between 40.57 and 40.915 then cast(pickup_longitude as real) end as pickup_lon,
    case when pickup_longitude between -74.06 and -73.70 and pickup_latitude between 40.57 and 40.915 then cast(pickup_latitude as real) end as pickup_lat,
    case when dropoff_longitude between -74.06 and -73.70 and dropoff_latitude between 40.57 and 40.915 then cast(dropoff_longitude as real) end as dropoff_lon,
    case when dropoff_longitude between -74.06 and -73.70 and dropoff_latitude between 40.57 and 40.915 then cast(dropoff_latitude as real) end as dropoff_lat,
    cast(trip_distance as real) as miles,
    cast(fare_amount as real) as fare,
    cast(tip_amount as real) as tip,
    cast(total_amount as real) as total,
    cast(passenger_count as smallint) as passengers
from raw
