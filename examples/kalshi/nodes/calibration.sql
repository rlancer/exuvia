-- How often markets at each price came true. `low` to `high` is the 90% Wilson range around that rate.
-- It counts events, not markets: one day has one high temperature, so that day's markets are one trial.
with edges(from_price, to_price) as (
    values (0, 0.05), (0.05, 0.1), (0.1, 0.2), (0.2, 0.3), (0.3, 0.4), (0.4, 0.5),
           (0.5, 0.6), (0.6, 0.7), (0.7, 0.8), (0.8, 0.9), (0.9, 1.01)
),
grouped as (
    select
        hours_left,
        from_price::double as from_price,
        least(to_price, 1)::double as to_price,
        count(*) as markets,
        count(distinct event) as events,
        avg(price) as avg_price,
        avg(happened) as happened
    from quotes
    join edges on price >= from_price and price < to_price
    where hours_left in (36, 24, 12, 6, 1)
    group by all
)
select
    * exclude (z2, spread),
    greatest(0, (happened + z2 / (2 * events) - spread) / (1 + z2 / events)) as low,
    least(1, (happened + z2 / (2 * events) + spread) / (1 + z2 / events)) as high
from (
    select *, 1.645 ** 2 as z2,
        1.645 * sqrt(happened * (1 - happened) / events + 1.645 ** 2 / (4 * events ** 2)) as spread
    from grouped
)
order by hours_left, from_price
