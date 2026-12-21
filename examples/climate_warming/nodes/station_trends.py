"""Per-station OLS warming trends (°C/decade), seasonal splits, and significance.

Reads decade-partitioned ``ghcn_monthly`` lazily through DuckDB, computes
calendar-month anomalies relative to each station's own climate normal
(``baseline_start``..``baseline_end``) to eliminate station-mix bias, and fits
vectorized OLS linear regressions in NumPy for annual, winter (DJF), summer
(JJA), and acceleration (post-2000 vs. pre-2000) warming rates.
"""

from __future__ import annotations

import math

import duckdb
import exuvia
import numpy as np
import pandas as pd

def _ols_group(years: np.ndarray, values: np.ndarray) -> tuple[float, float, float, float]:
    """Fit y = a + b*x and return (slope_per_decade, ci_95, r_squared, p_value)."""
    n = len(years)
    if n < 10:
        return (float("nan"), float("nan"), float("nan"), float("nan"))
    x = years.astype(np.float64)
    y = values.astype(np.float64)
    xm = x.mean()
    ym = y.mean()
    dx = x - xm
    dy = y - ym
    sxx = float(np.dot(dx, dx))
    if sxx <= 0.0:
        return (float("nan"), float("nan"), float("nan"), float("nan"))
    sxy = float(np.dot(dx, dy))
    syy = float(np.dot(dy, dy))
    slope = sxy / sxx
    resid = dy - slope * dx
    sse = float(np.dot(resid, resid))
    r2 = 1.0 - (sse / syy) if syy > 0.0 else 0.0
    se = math.sqrt(max(sse / (n - 2), 0.0) / sxx)
    t_stat = abs(slope / se) if se > 0.0 else 0.0
    # Two-sided normal tail matches Student-t to <0.002 for df >= 38.
    p_val = math.erfc(t_stat / math.sqrt(2.0)) if se > 0.0 else 1.0
    ci_95 = 1.96 * se * 10.0
    return (slope * 10.0, ci_95, max(0.0, min(1.0, r2)), p_val)


def _slope_only(years: np.ndarray, values: np.ndarray, min_pts: int = 12) -> float:
    mask = np.isfinite(values)
    if int(mask.sum()) < min_pts:
        return float("nan")
    x = years[mask].astype(np.float64)
    y = values[mask].astype(np.float64)
    dx = x - x.mean()
    sxx = float(np.dot(dx, dx))
    if sxx <= 0.0:
        return float("nan")
    return float(np.dot(dx, y - y.mean()) / sxx) * 10.0


@exuvia.node(
    key=["station_id"],
    params=["baseline_start", "baseline_end", "min_years"],
    chart={
        "title": "Warming Rate by Latitude (Arctic Amplification)",
        "mark": {"type": "circle", "opacity": 0.45, "size": 24},
        "encoding": {
            "x": {"field": "lat", "type": "quantitative", "title": "Station Latitude (°)"},
            "y": {
                "field": "slope_c_decade",
                "type": "quantitative",
                "title": "Warming Trend (°C / decade)",
                "scale": {"domain": [-0.5, 1.2]},
            },
            "color": {
                "field": "slope_c_decade",
                "type": "quantitative",
                "title": "°C / decade",
                "scale": {"scheme": "redblue", "reverse": True, "domain": [-0.3, 0.8]},
            },
            "tooltip": [
                {"field": "station_name", "title": "Station"},
                {"field": "lat", "format": ".2f", "title": "Lat"},
                {"field": "slope_c_decade", "format": "+.3f", "title": "°C / decade"},
                {"field": "recent_anomaly_c", "format": "+.2f", "title": "Recent 5y anom (°C)"},
                {"field": "r_squared", "format": ".2f", "title": "R²"},
            ],
        },
    },
)
def station_trends(ghcn_monthly: duckdb.DuckDBPyRelation) -> pd.DataFrame:
    raw_start = int(exuvia.param("baseline_start", 1961))
    raw_end = int(exuvia.param("baseline_end", 1990))
    baseline_start, baseline_end = (raw_start, raw_end) if raw_start <= raw_end else (raw_end, raw_start)
    min_years = max(10, int(exuvia.param("min_years", 40)))
    min_base_years = max(8, min(15, (baseline_end - baseline_start + 1) // 2))

    # Compute per-station calendar-month anomalies and annual/seasonal means in DuckDB.
    annual = duckdb.sql(
        f"""
        with dedup as (
            select *
            from ghcn_monthly
            qualify row_number() over (partition by station_id, year order by decade desc) = 1
        ),
        unpivoted as (
            unpivot dedup
            on m01, m02, m03, m04, m05, m06, m07, m08, m09, m10, m11, m12
            into name month_col value temp_c
        ),
        monthly as (
            select
                station_id,
                station_name,
                lat,
                lon,
                elevation_m,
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
                avg(temp_c) as base_c,
                count(*) as base_n
            from monthly
            where year between {baseline_start} and {baseline_end}
            group by 1, 2
            having count(*) >= {min_base_years}
        ),
        anoms as (
            select
                m.station_id,
                m.station_name,
                m.lat,
                m.lon,
                m.elevation_m,
                m.year,
                m.month,
                m.temp_c,
                m.temp_c - b.base_c as anom_c
            from monthly m
            join baselines b using (station_id, month)
        ),
        -- Group meteorological DJF across contiguous Dec(Y-1)-Jan(Y)-Feb(Y) seasons.
        djf_seasons as (
            select
                station_id,
                case when month = 12 then year + 1 else year end as year,
                avg(anom_c) as djf_anom,
                count(*) as djf_n
            from anoms
            where month in (12, 1, 2)
            group by 1, 2
            having count(*) >= 2
        ),
        yearly as (
            select
                station_id,
                any_value(station_name) as station_name,
                any_value(lat) as lat,
                any_value(lon) as lon,
                any_value(elevation_m) as elevation_m,
                year,
                avg(anom_c) as annual_anom,
                avg(temp_c) as annual_temp_c,
                count(*) as valid_months,
                avg(case when month in (6, 7, 8) then anom_c end) as jja_anom,
                count(case when month in (6, 7, 8) then 1 end) as jja_n
            from anoms
            group by 1, 6
            having count(*) >= 9
        ),
        qualified as (
            select station_id
            from yearly
            group by 1
            having count(*) >= {min_years}
               and max(year) >= 2020
               and min(year) <= {baseline_end}
        )
        select
            y.station_id,
            y.station_name,
            y.lat,
            y.lon,
            y.elevation_m,
            y.year,
            y.annual_anom,
            y.annual_temp_c,
            d.djf_anom,
            case when y.jja_n >= 2 then y.jja_anom end as jja_anom
        from yearly y
        join qualified q using (station_id)
        left join djf_seasons d on d.station_id = y.station_id and d.year = y.year
        order by y.station_id, y.year
        """
    ).df()

    if annual.empty:
        return pd.DataFrame(
            columns=[
                "station_id",
                "station_name",
                "lat",
                "lon",
                "elevation_m",
                "years_covered",
                "first_year",
                "last_year",
                "baseline_mean_c",
                "slope_c_decade",
                "ci_95",
                "r_squared",
                "p_value",
                "winter_slope_c_decade",
                "summer_slope_c_decade",
                "acceleration_c_decade",
                "recent_anomaly_c",
                "hottest_year",
                "peak_anomaly_c",
            ]
        )

    sids = annual["station_id"].to_numpy()
    years_all = annual["year"].to_numpy(dtype=np.int32)
    anom_all = annual["annual_anom"].to_numpy(dtype=np.float64)
    temp_all = annual["annual_temp_c"].to_numpy(dtype=np.float64)
    djf_all = annual["djf_anom"].to_numpy(dtype=np.float64)
    jja_all = annual["jja_anom"].to_numpy(dtype=np.float64)
    names_all = annual["station_name"].to_numpy()
    lats_all = annual["lat"].to_numpy(dtype=np.float64)
    lons_all = annual["lon"].to_numpy(dtype=np.float64)
    elevs_all = annual["elevation_m"].to_numpy(dtype=np.float64)

    # Split sorted station blocks in one O(N) pass.
    boundaries = np.flatnonzero(sids[1:] != sids[:-1]) + 1
    starts = np.concatenate(([0], boundaries))
    ends = np.concatenate((boundaries, [len(sids)]))

    rows = []
    for s, e in zip(starts, ends, strict=True):
        yrs = years_all[s:e]
        an = anom_all[s:e]
        tp = temp_all[s:e]
        djf = djf_all[s:e]
        jja = jja_all[s:e]
        lat = float(lats_all[s])

        slope, ci_95, r2, p_val = _ols_group(yrs, an)
        if not math.isfinite(slope):
            continue

        # Flip winter/summer labels in the Southern Hemisphere so "winter" always
        # means the station's local cold season and "summer" its local warm season.
        local_winter = djf if lat >= 0 else jja
        local_summer = jja if lat >= 0 else djf
        w_slope = _slope_only(yrs, local_winter, min_pts=20)
        s_slope = _slope_only(yrs, local_summer, min_pts=20)

        early_mask = (yrs >= 1960) & (yrs <= 1999)
        late_mask = yrs >= 2000
        early_slope = _slope_only(yrs[early_mask], an[early_mask], min_pts=15)
        late_slope = _slope_only(yrs[late_mask], an[late_mask], min_pts=15)
        accel = late_slope - early_slope if (math.isfinite(early_slope) and math.isfinite(late_slope)) else float("nan")

        base_mask = (yrs >= baseline_start) & (yrs <= baseline_end)
        base_mean = float(np.nanmean(tp[base_mask])) if base_mask.any() else float(np.nanmean(tp))
        recent_anom = float(np.nanmean(an[-5:]))
        peak_idx = int(np.argmax(an))
        elev = float(elevs_all[s])

        rows.append(
            {
                "station_id": str(sids[s]),
                "station_name": str(names_all[s]),
                "lat": round(lat, 4),
                "lon": round(float(lons_all[s]), 4),
                "elevation_m": None if not math.isfinite(elev) else round(elev, 1),
                "years_covered": int(e - s),
                "first_year": int(yrs[0]),
                "last_year": int(yrs[-1]),
                "baseline_mean_c": round(base_mean, 2),
                "slope_c_decade": round(slope, 4),
                "ci_95": round(ci_95, 4),
                "r_squared": round(r2, 4),
                "p_value": round(p_val, 6),
                "winter_slope_c_decade": None if not math.isfinite(w_slope) else round(w_slope, 4),
                "summer_slope_c_decade": None if not math.isfinite(s_slope) else round(s_slope, 4),
                "acceleration_c_decade": None if not math.isfinite(accel) else round(accel, 4),
                "recent_anomaly_c": round(recent_anom, 3),
                "hottest_year": int(yrs[peak_idx]),
                "peak_anomaly_c": round(float(an[peak_idx]), 3),
            }
        )

    return pd.DataFrame(rows).sort_values("slope_c_decade", ascending=False).reset_index(drop=True)
