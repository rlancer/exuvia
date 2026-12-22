-- The biggest families of satellites by name: Starlink, Kosmos, OneWeb and every other name on 50 satellites or more.
-- key: fleet
-- chart: {"title": "The biggest satellite families", "transform": [{"filter": "datum.launched >= 150"}], "mark": {"type": "bar", "color": "#1f2f9e"}, "encoding": {"y": {"field": "fleet", "type": "nominal", "sort": "-x", "title": null}, "x": {"field": "launched", "type": "quantitative", "scale": {"type": "log"}, "title": "Satellites launched (log scale)"}}}
select
    -- "Starlink 1007" and "Kosmos-1408" without their numbers.
    regexp_extract(name, '^([[:alpha:]][^0-9]*?)[ -]*[0-9]', 1) as fleet,
    cast(count(*) as integer) as launched,
    cast(count(*) filter (fate = 'up') as integer) as still_up,
    cast(count(*) filter (working) as integer) as working,
    min(launch_date) as first_launch,
    max(launch_date) as last_launch
from objects
where kind = 'satellite'
group by fleet
having count(*) >= 50 and fleet <> ''
order by launched desc, fleet
