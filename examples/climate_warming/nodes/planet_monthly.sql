-- The planet's temperature, month by month since 1850: every grid cell weighted by its area
-- (cos of latitude), as degrees above the same calendar month's 1850-1900 mean, the
-- "pre-industrial" period the Paris Agreement's 1.5 °C is measured from.
-- key: year, month
-- chart: {"title": "Global temperature vs 1850–1900 (°C)", "mark": {"type": "rect"}, "encoding": {"x": {"field": "year", "type": "ordinal", "title": null, "axis": {"values": [1850, 1875, 1900, 1925, 1950, 1975, 2000, 2025], "labelAngle": 0}}, "y": {"field": "month", "type": "ordinal", "title": "Month"}, "color": {"field": "anomaly_c", "type": "quantitative", "title": "°C", "scale": {"scheme": "redblue", "reverse": true, "domain": [-1.6, 1.6]}}, "tooltip": [{"field": "year"}, {"field": "month"}, {"field": "anomaly_c", "format": "+.2f"}]}}
with global_mean as (
    select
        year,
        month,
        sum(anomaly_c * cos(radians(lat))) / sum(cos(radians(lat))) as anom
    from planet_grid
    group by 1, 2
),
pre_industrial as (
    select month, avg(anom) as base
    from global_mean
    where year between 1850 and 1900
    group by 1
)
select
    g.year::integer as year,
    g.month::integer as month,
    round(g.anom - p.base, 3) as anomaly_c
from global_mean g
join pre_industrial p using (month)
order by 1, 2
