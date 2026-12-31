-- key: measure, who
-- Everyone against Kalshi, only on the reports they forecast. Below zero is closer than Kalshi.
select
    measure, who, kind,
    count(*) as reports,
    avg(miss) as miss,
    avg(miss - kalshi_miss) as against_kalshi,
    count(*) filter (miss < kalshi_miss - 0.005) as closer,
    count(*) filter (miss > kalshi_miss + 0.005) as further
from misses
group by measure, who, kind
order by measure, against_kalshi
