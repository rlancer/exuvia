-- The satellites and rockets that left the most debris: when they broke up, how many pieces were tracked, and how many are still up.
-- key: parent_id
-- chart: {"title": "The 15 breakups that left the most debris", "transform": [{"filter": "datum.rank <= 15"}], "layer": [{"mark": {"type": "bar", "color": "#ffc9b8"}, "encoding": {"x": {"field": "pieces", "type": "quantitative", "title": "Pieces tracked, and still up"}}}, {"mark": {"type": "bar", "color": "#ff6a3d"}, "encoding": {"x": {"field": "still_up", "type": "quantitative"}}}], "encoding": {"y": {"field": "name", "type": "nominal", "sort": {"field": "rank"}, "title": null}}}
with pieces as (
    select
        parent_id,
        cast(count(*) as integer) as pieces,
        cast(count(*) filter (fate = 'up') as integer) as still_up,
        -- The day most of the pieces date from.
        mode(start_date) as broke_up,
        cast(round(median(first_km)) as integer) as median_km
    from objects
    where kind = 'debris' and parent_id is not null
    group by parent_id
    having count(*) >= 100
)
select
    cast(row_number() over (order by p.pieces desc, p.parent_id) as integer) as rank,
    p.parent_id,
    replace(o.name, ' main debris', '') as name,
    o.state,
    p.broke_up, p.pieces, p.still_up, p.median_km,
    o.first_km as parent_km
from pieces p
join objects o on o.object_id = p.parent_id
order by rank
