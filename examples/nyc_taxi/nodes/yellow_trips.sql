-- Live view over NYC TLC Yellow Taxi trips (~2.96M rows/month on public CloudFront).
-- Uses -- store: view so Exuvia stores only a 200-row preview sample; downstream
-- SQL nodes push filters and column projections directly to the remote Parquet file.
-- attach: open = public_s3
-- retries: 3
-- retry_delay: 60
-- store: view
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
