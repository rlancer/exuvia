-- That Friday by ten minutes: rides begun, money on the meters, how fast the cabs moved and how many were bound for an airport.
-- Every ride counts here, with or without a GPS fix.
-- params: friday
-- key: minute
-- chart: {"title": "Rides begun every ten minutes", "mark": "bar", "encoding": {"x": {"field": "began", "type": "temporal", "title": null}, "y": {"field": "rides", "type": "quantitative", "title": "Rides"}, "color": {"value": "#f7b500"}}}
select
    time_bucket(interval 10 minute, picked_up) as began,
    date_diff('minute', cast($friday as timestamp) + interval 5 hour, time_bucket(interval 10 minute, picked_up)) as minute,
    cast(count(*) as integer) as rides,
    round(sum(miles), 1) as miles,
    round(sum(fare), 2) as fares,
    round(sum(tip), 2) as tips,
    round(sum(total), 2) as total,
    cast(sum(passengers) as integer) as passengers,
    round(median(miles / nullif(date_diff('second', picked_up, dropped_off) / 3600.0, 0)), 1) as mph,
    cast(count(*) filter (
        (dropoff_lon between -73.890 and -73.854 and dropoff_lat between 40.764 and 40.780)
        or (dropoff_lon between -73.806 and -73.765 and dropoff_lat between 40.634 and 40.658)
    ) as integer) as to_airports
from gps_rides
where picked_up >= cast($friday as timestamp) + interval 5 hour
  and picked_up < cast($friday as timestamp) + interval 29 hour
  -- A meter left running says nothing about a ride.
  and miles between 0 and 100 and fare between 0 and 500
group by all
order by minute
