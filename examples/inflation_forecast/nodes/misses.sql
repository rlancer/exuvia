-- key: month, measure, who
-- How far off everyone was, beside Kalshi's own miss on the same report.
select
    e.month, e.measure, e.who, e.kind, e.forecast, r.actual,
    abs(e.forecast - r.actual) as miss,
    abs(k.kalshi - r.actual) as kalshi_miss
from everyone e
join first_reports r using (month, measure)
join kalshi_number k using (month, measure)
