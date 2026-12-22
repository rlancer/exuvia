-- One Friday, from 5 a.m. to 5 a.m.: every ride that has both of its spots, in meters east and north of Midtown.
-- params: friday
select
    cast(row_number() over (order by picked_up, pickup_lon, pickup_lat, dropoff_lon, dropoff_lat, dropped_off) as integer) as ride_id,
    picked_up,
    date_diff('minute', cast($friday as timestamp) + interval 5 hour, picked_up) as minute,
    greatest(1, date_diff('second', picked_up, dropped_off) / 60.0) as minutes,
    miles,
    fare,
    -- 40.75 N, 73.98 W is the middle of the map, near Bryant Park.
    (pickup_lon + 73.98) * 84333 as from_x,
    (pickup_lat - 40.75) * 111050 as from_y,
    (dropoff_lon + 73.98) * 84333 as to_x,
    (dropoff_lat - 40.75) * 111050 as to_y
from gps_rides
where picked_up >= cast($friday as timestamp) + interval 5 hour
  and picked_up < cast($friday as timestamp) + interval 29 hour
  and dropped_off > picked_up
  and pickup_lon is not null
  and dropoff_lon is not null
order by ride_id
