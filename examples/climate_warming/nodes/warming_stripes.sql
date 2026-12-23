-- Annual temperature anomalies (1950-present) for Ed Hawkins-style Warming Stripes
-- across Global (cosine-latitude area-weighted), every continent, and every country.
-- key: scope, year
-- params: baseline_start, baseline_end
-- chart: {"title": "Global Land Warming Stripes (1950–present)", "transform": [{"filter": "datum.scope == 'GLOBAL'"}], "mark": {"type": "bar", "width": {"band": 1}}, "encoding": {"x": {"field": "year", "type": "ordinal", "title": "Year", "axis": {"labelAngle": 0, "values": [1950, 1960, 1970, 1980, 1990, 2000, 2010, 2020]}}, "y": {"field": "anomaly_c", "type": "quantitative", "title": "Temperature Anomaly (°C)"}, "color": {"field": "anomaly_c", "type": "quantitative", "title": "Anomaly (°C)", "scale": {"scheme": "redblue", "reverse": true, "domain": [-1.2, 1.8]}}, "tooltip": [{"field": "year"}, {"field": "anomaly_c", "format": "+.2f", "title": "Anomaly (°C)"}, {"field": "station_count", "title": "Stations"}]}}
with station_country as (
    select
        s.station_id,
        s.lat,
        c.iso_a3,
        c.country,
        c.continent,
        row_number() over (
            partition by s.station_id
            order by
                case when ST_Within(ST_Point(s.lon, s.lat), c.geom) then 0 else 1 end,
                ST_Distance(c.geom, ST_Point(s.lon, s.lat))
        ) as rn
    from station_trends s
    join world_countries c
      on ST_DWithin(c.geom, ST_Point(s.lon, s.lat), 0.45)
),
matched as (
    select station_id, lat, iso_a3, country, continent
    from station_country
    where rn = 1
),
unpivoted as (
    unpivot (
        select
            g.station_id, g.year,
            g.m01, g.m02, g.m03, g.m04, g.m05, g.m06,
            g.m07, g.m08, g.m09, g.m10, g.m11, g.m12
        from ghcn_monthly g
        semi join station_trends s using (station_id)
    )
    on m01, m02, m03, m04, m05, m06, m07, m08, m09, m10, m11, m12
    into name month_col value temp_c
),
monthly as (
    select
        station_id,
        year,
        cast(substr(month_col, 2, 2) as integer) as month,
        temp_c
    from unpivoted
    where temp_c is not null
),
baselines as (
    select
        station_id,
        month,
        avg(temp_c) as base_c
    from monthly
    where year between least(cast($baseline_start as integer), cast($baseline_end as integer))
                   and greatest(cast($baseline_start as integer), cast($baseline_end as integer))
    group by 1, 2
    having count(*) >= greatest(
        8,
        least(
            15,
            (abs(cast($baseline_end as integer) - cast($baseline_start as integer)) + 1) // 2
        )
    )
),
station_year as (
    select
        m.station_id,
        m.year,
        avg(m.temp_c - b.base_c) as anom_c,
        s.lat,
        mc.iso_a3,
        mc.country,
        mc.continent
    from monthly m
    join baselines b using (station_id, month)
    join station_trends s using (station_id)
    left join matched mc using (station_id)
    group by m.station_id, m.year, s.lat, mc.iso_a3, mc.country, mc.continent
    having count(*) >= 9
),
-- Area-weight global anomalies across 5-degree latitude bands by cos(lat) so dense
-- mid-latitude networks do not drown out polar and tropical regions.
lat_bands as (
    select
        year,
        floor(lat / 5.0) * 5.0 + 2.5 as band_mid,
        avg(anom_c) as band_anom,
        count(*) as band_n
    from station_year
    group by 1, 2
),
global_series as (
    select
        'GLOBAL' as scope,
        'global' as scope_type,
        'Global Land (Area-Weighted)' as label,
        year,
        round(sum(band_anom * cos(radians(band_mid))) / sum(cos(radians(band_mid))), 3) as anomaly_c,
        sum(band_n)::bigint as station_count
    from lat_bands
    group by year
),
continent_series as (
    select
        'CONTINENT:' || continent as scope,
        'continent' as scope_type,
        continent as label,
        year,
        round(avg(anom_c), 3) as anomaly_c,
        count(*)::bigint as station_count
    from station_year
    where continent is not null
    group by continent, year
),
country_series as (
    select
        iso_a3 as scope,
        'country' as scope_type,
        any_value(country) as label,
        year,
        round(avg(anom_c), 3) as anomaly_c,
        count(*)::bigint as station_count
    from station_year
    where iso_a3 is not null
    group by iso_a3, year
)
select * from global_series
union all
select * from continent_series
union all
select * from country_series
order by scope_type, scope, year
