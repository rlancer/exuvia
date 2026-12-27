-- Revenue by month and region.
-- key: month, region
select
  date_trunc('month', date)::date as month,
  region,
  sum(units * unit_price) as revenue
from orders
group by all
order by month, region
