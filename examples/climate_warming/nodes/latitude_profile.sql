-- Warming rates across 15-degree latitude bands, quantifying Arctic amplification
-- (high northern latitudes warming 2-4x faster than the tropics).
-- key: lat_band
-- chart: {"title": "Arctic Amplification: Warming Rate by Latitude Band", "mark": {"type": "bar", "cornerRadiusEnd": 3}, "encoding": {"y": {"field": "lat_band", "type": "nominal", "sort": {"field": "band_order", "order": "descending"}, "title": "Latitude Band"}, "x": {"field": "warming_c_decade", "type": "quantitative", "title": "Mean Warming (°C / decade)"}, "color": {"field": "warming_c_decade", "type": "quantitative", "scale": {"scheme": "orangered"}, "legend": null}, "tooltip": [{"field": "lat_band", "title": "Band"}, {"field": "zone_label", "title": "Zone"}, {"field": "warming_c_decade", "format": "+.3f", "title": "°C / decade"}, {"field": "winter_warming_c_decade", "format": "+.3f", "title": "Winter °C / dec"}, {"field": "summer_warming_c_decade", "format": "+.3f", "title": "Summer °C / dec"}, {"field": "station_count", "title": "Stations"}]}}
with banded as (
    select
        cast(floor(lat / 15.0) * 15 as integer) as lo,
        slope_c_decade,
        winter_slope_c_decade,
        summer_slope_c_decade,
        acceleration_c_decade,
        recent_anomaly_c
    from station_trends
    where lat between -60.0 and 89.999
)
select
    lo as band_order,
    case
        when lo > 0 then cast(lo as varchar) || '°N–' || cast(lo + 15 as varchar) || '°N'
        when lo = 0 then '0°–15°N'
        when lo = -15 then '0°–15°S'
        else cast(abs(lo + 15) as varchar) || '°S–' || cast(abs(lo) as varchar) || '°S'
    end as lat_band,
    lo + 7.5 as lat_mid,
    case
        when lo >= 60 then 'Arctic & Sub-Arctic'
        when lo >= 30 then 'Northern Mid-Latitudes'
        when lo >= -30 then 'Tropics & Sub-Tropics'
        else 'Southern Mid-Latitudes'
    end as zone_label,
    count(*)::bigint as station_count,
    round(avg(slope_c_decade), 3) as warming_c_decade,
    round(avg(winter_slope_c_decade), 3) as winter_warming_c_decade,
    round(avg(summer_slope_c_decade), 3) as summer_warming_c_decade,
    round(avg(acceleration_c_decade), 3) as acceleration_c_decade,
    round(avg(recent_anomaly_c), 2) as recent_anomaly_c
from banded
group by 1, 2, 3, 4
having count(*) >= 5
order by band_order desc
