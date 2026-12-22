-- How many tracked objects were in orbit at the start of each month since Sputnik, by kind.
-- key: month, kind
-- chart: {"title": "Objects in orbit", "mark": "area", "encoding": {"x": {"field": "month", "type": "temporal", "title": null}, "y": {"field": "in_orbit", "type": "quantitative", "title": "Objects"}, "color": {"field": "kind", "type": "nominal", "title": null, "scale": {"domain": ["satellite", "rocket", "part", "debris"], "range": ["#7cc4ff", "#8f97a8", "#c3c8d2", "#ff6a3d"]}}}}
with months as (
    select cast(unnest(generate_series(date '1957-10-01', (select max(start_date) from objects), interval 1 month)) as date) as month
)
select m.month, o.kind, cast(count(*) as integer) as in_orbit
from months m
join objects o on o.start_date <= m.month and (o.end_date is null or o.end_date > m.month)
where o.fate in ('up', 'down')
group by all
order by all
