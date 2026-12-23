-- One row per object ever numbered in the satellite catalog: what it is, whose, when it went up and came down, and how high.
-- key: object_id
-- chart: {"title": "Objects added to the catalog each year", "mark": "bar", "encoding": {"x": {"field": "start_year", "type": "ordinal", "axis": {"values": [1960, 1970, 1980, 1990, 2000, 2010, 2020]}, "title": null}, "y": {"aggregate": "count", "type": "quantitative", "title": "Objects"}, "color": {"field": "kind", "type": "nominal", "title": null, "scale": {"domain": ["satellite", "rocket", "part", "debris"], "range": ["#7cc4ff", "#8f97a8", "#c3c8d2", "#ff6a3d"]}}}}
with dated as (
    select
        *,
        -- The catalog writes a date as exactly as it is known: "2007 Jan 11 2228", "1964 Apr  3?", "1966 Jan", "1962?".
        list_transform([launched, separated, ended], lambda s: try(make_date(
            try_cast(s[1:4] as integer),
            coalesce(nullif(list_position(['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'], s[6:8]), 0), 7),
            coalesce(try_cast(trim(replace(s[10:11], '?', '')) as integer), case when length(s) >= 8 then 15 else 1 end)
        ))) as days
    from latest
    -- S has a number in the U.S. satellite catalog and T is waiting for one. The other ids are parts that never flew on their own.
    where object_id[1:1] in ('S', 'T')
)
select
    d.object_id,
    d.name,
    f.given_name,
    case d.type[1:1] when 'P' then 'satellite' when 'R' then 'rocket' when 'C' then 'part' else 'debris' end as kind,
    d.state,
    coalesce(d.days[1], d.days[2]) as launch_date,
    -- Debris starts when it broke off, not when its rocket was launched.
    greatest(coalesce(d.days[2], d.days[1]), coalesce(d.days[1], d.days[2])) as start_date,
    cast(year(greatest(coalesce(d.days[2], d.days[1]), coalesce(d.days[1], d.days[2]))) as integer) as start_year,
    case
        when d.status similar to '(In Earth orbit|Attached to|Docked with).*' and d.status not similar to '.*/D[0-9]+.*' then 'up'
        when d.status like 'Lost%' then 'lost'
        when d.status similar to '(Reentered|Deorbited|Targeted|Exploded|Crashed|Landed (on Earth|attached|inside)).*' then 'down'
        -- What remains went to the Sun, the Moon or a planet, or is fixed to something that did (those have a deep space number, D).
        else 'left'
    end as fate,
    d.active = 'A' as working,
    d.status,
    -- A few dates in the catalog contradict each other: nothing comes down before it went up.
    case when d.days[3] is not null and d.status not like 'In Earth orbit%' then greatest(d.days[3], d.days[2], d.days[1]) end as end_date,
    f.parent_id,
    -- The average of the lowest and highest point, first and last seen.
    case when f.apogee_km > 0 then round((f.perigee_km + f.apogee_km) / 2, 1) end as first_km,
    case when d.apogee_km > 0 then round((d.perigee_km + d.apogee_km) / 2, 1) end as latest_km,
    f.inclination,
    -- How stretched the orbit is: 0 is a circle, and at 0.7 the top is ten times as high as the bottom. The latest one, if it is still up.
    round(case
        when d.apogee_km > 0 then (d.apogee_km - d.perigee_km) / (d.apogee_km + d.perigee_km + 2 * 6371)
        when f.apogee_km > 0 then (f.apogee_km - f.perigee_km) / (f.apogee_km + f.perigee_km + 2 * 6371)
    end, 4) as eccentricity
from dated d
left join first_seen f using (object_id)
where d.days[1] is not null or d.days[2] is not null
order by object_id
