-- Hourly Yellow Taxi pickup rhythm and tip rate by NYC borough.
-- chart: {"mark": "line", "x": "pickup_hour", "y": "pickups", "series": "borough"}
select
    z.borough,
    extract(hour from t.tpep_pickup_datetime)::integer as pickup_hour,
    count(*)::bigint as pickups,
    round(avg(t.fare_amount), 2) as avg_fare,
    round(
        100.0 * avg(case when t.payment_type = 1 and t.fare_amount > 0 then t.tip_amount / t.fare_amount end),
        1
    ) as avg_tip_pct
from yellow_trips t
join taxi_zones z on t.PULocationID = z.location_id
where t.fare_amount > 0 and t.fare_amount < 500
group by 1, 2
order by 1, 2
