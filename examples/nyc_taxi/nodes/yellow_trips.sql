-- One month of NYC TLC Yellow Taxi trips (~2.96M rows on public CloudFront).
-- Materialized once so downstream zone analytics (zone_stats, hourly_borough,
-- top_corridors) read local Parquet instead of hitting CloudFront in parallel.
-- attach: open = public_s3
-- retries: 3
-- retry_delay: 15
-- params: month
select
    tpep_pickup_datetime,
    tpep_dropoff_datetime,
    PULocationID,
    DOLocationID,
    passenger_count,
    trip_distance,
    fare_amount,
    tip_amount,
    total_amount,
    payment_type
from open.nyc_taxi.yellow($month)
