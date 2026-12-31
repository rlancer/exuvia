-- key: month, measure, who
-- Banks, their median, the consensus and Kalshi in one list: a number each, for every report.
select month, measure, bank as who, 'bank' as kind, forecast from forecasts
union all
select month, measure, 'Kalshi', 'market', kalshi from kalshi_number
union all
select month, measure, 'Consensus', 'benchmark', consensus from consensus
union all
-- Only forecasts given to the hundredth: a 0.3 may be anything from 0.25 to 0.35.
select month, measure, 'Middle bank', 'benchmark', median(forecast::double)
from read_csv('data/forecasts.csv', all_varchar = true)
where length(split_part(forecast, '.', 2)) >= 2
group by month, measure
