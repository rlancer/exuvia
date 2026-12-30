-- What each series has made you so far, after fees. Kalshi reports profit before them.
select
    series,
    count(*) as markets,
    sum(profit) as profit_before_fees,
    sum(fees) as fees,
    sum(profit) - sum(fees) as profit
from positions
group by series
order by profit desc
