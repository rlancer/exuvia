-- Total days each team has spent at number one, longest first.
-- chart: {"mark": "bar", "encoding": {"x": {"field": "team", "type": "nominal", "sort": "-y", "title": null}, "y": {"field": "days", "type": "quantitative", "title": "Days at number one"}}}

select
    team,
    sum(days) as days,
    count(*) as spells,
    min(since) as first_reign,
    max(until) as last_reign
from number_one
group by team
order by days desc