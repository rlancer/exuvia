-- Each long-running station's mean anomaly per decade, against its own 1961-1990 normal:
-- how the whole population of thermometers moves, not only its average.
-- key: station_id, decade
-- params: baseline_start, baseline_end
-- chart: {"title": "Stations by decade: distance from their own 1961–1990 normal", "mark": {"type": "area", "opacity": 0.35, "interpolate": "monotone"}, "encoding": {"x": {"field": "anomaly_c", "type": "quantitative", "bin": {"step": 0.25}, "title": "°C from normal"}, "y": {"aggregate": "count", "type": "quantitative", "stack": null, "title": "Stations"}, "color": {"field": "decade", "type": "ordinal", "scale": {"scheme": "plasma"}}}}
with monthly as (
    unpivot (
        select g.* exclude (station_name, lat, lon, elevation_m)
        from ghcn_monthly g
        semi join station_trends s using (station_id)
    )
    on m01, m02, m03, m04, m05, m06, m07, m08, m09, m10, m11, m12
    into name month_col value temp_c
),
baselines as (
    select station_id, month_col, avg(temp_c) as base_c
    from monthly
    where year between least(cast($baseline_start as integer), cast($baseline_end as integer))
                   and greatest(cast($baseline_start as integer), cast($baseline_end as integer))
    group by 1, 2
    having count(*) >= 8
)
select
    m.station_id,
    m.decade::integer as decade,
    round(avg(m.temp_c - b.base_c), 2) as anomaly_c,
    count(*)::integer as months
from monthly m
join baselines b using (station_id, month_col)
group by 1, 2
having count(*) >= 24
order by 1, 2
