-- The Brier score of the price at each hour: 0 is perfect, lower is better.
-- `same_guess` is the score of giving every market the overall rate, with no price at all.
select
    hours_left,
    count(*) as markets,
    count(distinct event) as events,
    avg((price - happened) ** 2) as brier,
    var_pop(happened) as same_guess
from quotes
group by hours_left
order by hours_left
