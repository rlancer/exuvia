-- Country-level warming rates (°C/decade), seasonal splits, recent anomalies, and live
-- NOAA GHCN-Daily extreme-heat days (>= 35 °C) joined spatially to Natural Earth WGS84 polygons.
-- key: iso_a3
-- params: focus_year
-- chart: {"title": "Fastest-Warming Countries (°C / decade, >= 3 stations)", "transform": [{"filter": "datum.station_count >= 3 && datum.warming_c_decade != null"}, {"window": [{"op": "rank", "as": "rk"}], "sort": [{"field": "warming_c_decade", "order": "descending"}]}, {"filter": "datum.rk <= 12"}], "mark": {"type": "bar", "cornerRadiusEnd": 3}, "encoding": {"y": {"field": "country", "type": "nominal", "sort": "-x", "title": null}, "x": {"field": "warming_c_decade", "type": "quantitative", "title": "Warming Trend (°C / decade)"}, "color": {"field": "warming_c_decade", "type": "quantitative", "scale": {"scheme": "reds"}, "legend": null}, "tooltip": [{"field": "country"}, {"field": "continent"}, {"field": "warming_c_decade", "format": "+.3f", "title": "°C / decade"}, {"field": "station_count", "title": "Stations"}, {"field": "recent_anomaly_c", "format": "+.2f", "title": "Recent 5y anom (°C)"}]}}
with station_country as (
    select
        s.*,
        c.iso_a3,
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
matched_stations as (
    select * from station_country where rn = 1
),
-- Match all active daily TMAX stations using local GHCN-Monthly station coordinates
-- so countries with shorter monthly series (e.g. Algeria, Iran, Portugal, Hungary)
-- still receive accurate live S3 extreme-heat coverage.
all_station_coords as (
    select
        station_id,
        any_value(lat) as lat,
        any_value(lon) as lon
    from ghcn_monthly
    group by 1
),
daily_heat as (
    select
        station_id,
        count(distinct case when tmax_c >= 35.0 then obs_date end) as hot_days_35c,
        max(tmax_c) as peak_tmax_c
    from daily_tmax
    group by 1
    having count(distinct obs_date) >= 200
),
daily_heat_country as (
    select
        h.station_id,
        h.hot_days_35c,
        h.peak_tmax_c,
        c.iso_a3,
        row_number() over (
            partition by h.station_id
            order by
                case when ST_Within(ST_Point(s.lon, s.lat), c.geom) then 0 else 1 end,
                ST_Distance(c.geom, ST_Point(s.lon, s.lat))
        ) as rn
    from daily_heat h
    join all_station_coords s using (station_id)
    join world_countries c
      on ST_DWithin(c.geom, ST_Point(s.lon, s.lat), 0.45)
),
heat_agg as (
    select
        iso_a3,
        count(*)::bigint as daily_heat_stations,
        round(avg(hot_days_35c), 1) as avg_hot_days_35c,
        round(max(peak_tmax_c), 1) as peak_tmax_c
    from daily_heat_country
    where rn = 1
    group by 1
),
country_agg as (
    select
        m.iso_a3,
        count(*)::bigint as station_count,
        round(avg(m.slope_c_decade), 3) as warming_c_decade,
        round(median(m.slope_c_decade), 3) as median_warming_c_decade,
        round(avg(m.winter_slope_c_decade), 3) as winter_warming_c_decade,
        round(avg(m.summer_slope_c_decade), 3) as summer_warming_c_decade,
        round(avg(m.acceleration_c_decade), 3) as acceleration_c_decade,
        round(avg(m.recent_anomaly_c), 2) as recent_anomaly_c,
        round(100.0 * avg(case when m.p_value < 0.01 and m.slope_c_decade > 0 then 1.0 else 0.0 end), 1) as sig_warming_pct
    from matched_stations m
    group by 1
)
select
    c.iso_a3,
    c.country,
    c.continent,
    c.subregion,
    coalesce(a.station_count, 0)::bigint as station_count,
    a.warming_c_decade,
    a.median_warming_c_decade,
    a.winter_warming_c_decade,
    a.summer_warming_c_decade,
    a.acceleration_c_decade,
    a.recent_anomaly_c,
    a.sig_warming_pct,
    coalesce(h.daily_heat_stations, 0)::bigint as daily_heat_stations,
    h.avg_hot_days_35c,
    h.peak_tmax_c,
    $focus_year as focus_year,
    c.lon,
    c.lat,
    c.geom
from world_countries c
left join country_agg a using (iso_a3)
left join heat_agg h using (iso_a3)
order by a.warming_c_decade desc nulls last, c.iso_a3
