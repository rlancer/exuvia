import { useMemo, useState } from "react";

export type MetricKey =
  | "warming_c_decade"
  | "recent_anomaly_c"
  | "winter_warming_c_decade"
  | "summer_warming_c_decade"
  | "avg_hot_days_35c";

export interface GeoJsonGeom {
  type: "Polygon" | "MultiPolygon" | string;
  coordinates: unknown;
}

export interface CountryRow {
  iso_a3: string;
  country: string;
  continent: string;
  subregion: string;
  station_count: number;
  warming_c_decade: number | null;
  median_warming_c_decade: number | null;
  winter_warming_c_decade: number | null;
  summer_warming_c_decade: number | null;
  acceleration_c_decade: number | null;
  recent_anomaly_c: number | null;
  sig_warming_pct: number | null;
  daily_heat_stations: number;
  avg_hot_days_35c: number | null;
  peak_tmax_c: number | null;
  focus_year: string;
  lon: number;
  lat: number;
  geom: GeoJsonGeom | string | null;
}

export interface StationRow {
  station_id: string;
  station_name: string;
  iso_a3?: string | null;
  lat: number;
  lon: number;
  elevation_m: number | null;
  years_covered: number;
  slope_c_decade: number;
  ci_95: number;
  r_squared: number;
  p_value: number;
  winter_slope_c_decade: number | null;
  summer_slope_c_decade: number | null;
  acceleration_c_decade: number | null;
  recent_anomaly_c: number;
  hottest_year: number;
  peak_anomaly_c: number;
}

interface Props {
  countries: CountryRow[];
  stations: StationRow[];
  metric: MetricKey;
  continent: string;
  showStations: boolean;
  selectedIso: string | null;
  minYears: number;
  dark: boolean;
  onSelectCountry: (iso: string | null) => void;
  formatMetric: (metric: MetricKey, value: number | null) => string;
}

const WIDTH = 760;
const HEIGHT = 410;
const PAD = 12;

/** Intentional regional bounding boxes [minLon, maxLon, minLat, maxLat] so overseas
 *  territories (e.g. French Guiana) or polar extremes never distort continent framing. */
const CONTINENT_BOUNDS: Record<string, [number, number, number, number]> = {
  World: [-172, 180, -56, 82],
  "North America": [-168, -52, 10, 74],
  Europe: [-25, 48, 34, 72],
  Asia: [26, 155, -10, 76],
  "South America": [-84, -33, -56, 14],
  Africa: [-20, 54, -36, 38],
  Oceania: [110, 180, -48, 2],
};

function parseGeom(raw: CountryRow["geom"]): GeoJsonGeom | null {
  if (!raw) return null;
  if (typeof raw === "string") {
    try {
      return JSON.parse(raw) as GeoJsonGeom;
    } catch {
      return null;
    }
  }
  return raw;
}

function ringsOf(geom: GeoJsonGeom | null): number[][][] {
  if (!geom || !Array.isArray(geom.coordinates)) return [];
  if (geom.type === "Polygon") {
    return geom.coordinates as number[][][];
  }
  if (geom.type === "MultiPolygon") {
    const out: number[][][] = [];
    for (const poly of geom.coordinates as number[][][][]) {
      for (const ring of poly) out.push(ring);
    }
    return out;
  }
  return [];
}

function lerpColor(
  t: number,
  stops: [number, [number, number, number]][],
): string {
  const clamped = Math.max(0, Math.min(1, t));
  for (let i = 1; i < stops.length; i++) {
    const [t1, c1] = stops[i];
    const [t0, c0] = stops[i - 1];
    if (clamped <= t1) {
      const f = t1 === t0 ? 0 : (clamped - t0) / (t1 - t0);
      const r = Math.round(c0[0] + (c1[0] - c0[0]) * f);
      const g = Math.round(c0[1] + (c1[1] - c0[1]) * f);
      const b = Math.round(c0[2] + (c1[2] - c0[2]) * f);
      return `rgb(${r},${g},${b})`;
    }
  }
  const last = stops[stops.length - 1][1];
  return `rgb(${last[0]},${last[1]},${last[2]})`;
}

const DIVERGING_STOPS: [number, [number, number, number]][] = [
  [0.0, [33, 102, 172]],
  [0.16, [103, 169, 207]],
  [0.26, [232, 237, 242]],
  [0.44, [253, 219, 152]],
  [0.64, [244, 140, 82]],
  [0.84, [215, 48, 39]],
  [1.0, [127, 0, 15]],
];

const HEAT_STOPS: [number, [number, number, number]][] = [
  [0.0, [29, 43, 68]],
  [0.25, [42, 123, 136]],
  [0.55, [232, 185, 72]],
  [0.8, [230, 97, 62]],
  [1.0, [153, 0, 13]],
];

export function climateColor(metric: MetricKey, val: number | null): string {
  if (val == null || !Number.isFinite(val)) return "rgba(125, 136, 154, 0.22)";
  if (metric === "avg_hot_days_35c") {
    const t = Math.log1p(Math.max(0, val)) / Math.log1p(120);
    return lerpColor(t, HEAT_STOPS);
  }
  if (metric === "recent_anomaly_c") {
    // Domain: -0.6 C to +2.6 C (0 C at 0.26)
    const t = val <= 0 ? 0.26 * (1 + val / 0.6) : 0.26 + 0.74 * (val / 2.6);
    return lerpColor(t, DIVERGING_STOPS);
  }
  // Warming slopes (C/decade): domain -0.15 to +0.50 (0 at 0.26) so 0.15 vs 0.45 pops clearly.
  const t = val <= 0 ? 0.26 * (1 + val / 0.15) : 0.26 + 0.74 * (val / 0.5);
  return lerpColor(t, DIVERGING_STOPS);
}

export function legendBounds(metric: MetricKey): [string, string] {
  if (metric === "avg_hot_days_35c") return ["0 days", "120+ days"];
  if (metric === "recent_anomaly_c") return ["-0.6°C", "+2.6°C"];
  return ["-0.15°/dec", "+0.50°/dec"];
}

export function WorldMap({
  countries,
  stations,
  metric,
  continent,
  showStations,
  selectedIso,
  minYears,
  dark,
  onSelectCountry,
  formatMetric,
}: Props) {
  const [hoveredCountry, setHoveredCountry] = useState<CountryRow | null>(null);
  const [hoveredStation, setHoveredStation] = useState<StationRow | null>(null);

  const parsed = useMemo(
    () => countries.map((c) => ({ country: c, rings: ringsOf(parseGeom(c.geom)) })),
    [countries],
  );

  const bounds = useMemo(() => {
    const [minLon, maxLon, minLat, maxLat] = CONTINENT_BOUNDS[continent] ?? CONTINENT_BOUNDS.World;
    const midLat = (minLat + maxLat) / 2;
    const cosLat = continent === "World" ? 0.86 : Math.max(0.45, Math.cos((midLat * Math.PI) / 180));
    return {
      minX: minLon * cosLat,
      maxX: maxLon * cosLat,
      minY: minLat,
      maxY: maxLat,
      minLon,
      maxLon,
      minLat,
      maxLat,
      cosLat,
    };
  }, [continent]);

  const project = useMemo(() => {
    const dx = Math.max(bounds.maxX - bounds.minX, 1e-6);
    const dy = Math.max(bounds.maxY - bounds.minY, 1e-6);
    const scale = Math.min((WIDTH - PAD * 2) / dx, (HEIGHT - PAD * 2) / dy);
    const ox = (WIDTH - dx * scale) / 2;
    const oy = (HEIGHT - dy * scale) / 2;
    return (lon: number, lat: number): [number, number] => [
      ox + (lon * bounds.cosLat - bounds.minX) * scale,
      HEIGHT - oy - (lat - bounds.minY) * scale,
    ];
  }, [bounds]);

  const paths = useMemo(() => {
    return parsed.map(({ country, rings }) => {
      const d = rings
        .map((ring) =>
          ring
            .map((pt, i) => {
              const [x, y] = project(pt[0], pt[1]);
              return `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
            })
            .join("") + "Z",
        )
        .join(" ");
      return { country, d };
    });
  }, [parsed, project]);

  const visibleStations = useMemo(() => {
    if (!showStations) return [];
    const inBox = stations.filter(
      (s) =>
        s.lon >= bounds.minLon &&
        s.lon <= bounds.maxLon &&
        s.lat >= bounds.minLat &&
        s.lat <= bounds.maxLat,
    );
    // Keep SVG crisp at world scale by showing a deterministic stride when > 1,800 dots.
    const step = inBox.length > 1800 ? Math.ceil(inBox.length / 1800) : 1;
    const out: { s: StationRow; x: number; y: number; fill: string }[] = [];
    for (let i = 0; i < inBox.length; i += step) {
      const s = inBox[i];
      const [x, y] = project(s.lon, s.lat);
      if (metric === "avg_hot_days_35c") {
        // Daily hot-day counts are country-level; use neutral markers so Arctic stations
        // do not appear hot-colored over 0-day polar polygons.
        out.push({ s, x, y, fill: dark ? "rgba(255, 244, 224, 0.82)" : "rgba(30, 41, 59, 0.72)" });
      } else {
        const val =
          metric === "recent_anomaly_c"
            ? s.recent_anomaly_c
            : metric === "winter_warming_c_decade"
              ? s.winter_slope_c_decade
              : metric === "summer_warming_c_decade"
                ? s.summer_slope_c_decade
                : s.slope_c_decade;
        out.push({ s, x, y, fill: climateColor(metric, val) });
      }
    }
    return out;
  }, [showStations, stations, bounds, project, metric, dark]);

  const [legMin, legMax] = legendBounds(metric);

  // Graticule lines for Equator and Arctic Circle (66.5N) to highlight polar amplification.
  const [, eqY] = project(0, 0);
  const [, arcticY] = project(0, 66.5);

  const selectedStroke = dark ? "#ffffff" : "#111827";
  const hoveredStroke = dark ? "#ffd166" : "#b45309";
  const tooltipPos = continent === "South America" || continent === "Oceania" ? "tooltip top-right" : "tooltip";

  return (
    <div className="map-shell">
      <svg
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        className="map-svg"
        role="img"
        aria-label="Global warming choropleth map"
        onClick={(e) => {
          if (e.target === e.currentTarget) onSelectCountry(null);
        }}
      >
        <g pointerEvents="none" opacity={0.35}>
          {eqY > 8 && eqY < HEIGHT - 8 && (
            <line x1={0} x2={WIDTH} y1={eqY} y2={eqY} stroke="var(--line)" strokeDasharray="3 4" />
          )}
          {arcticY > 10 && arcticY < HEIGHT - 8 && (
            <line x1={0} x2={WIDTH} y1={arcticY} y2={arcticY} stroke="#d6604d" strokeDasharray="4 4" opacity={0.65} />
          )}
        </g>

        <g>
          {paths.map(({ country, d }) => {
            if (!d) return null;
            const inFilter = continent === "World" || country.continent === continent;
            const isSelected = country.iso_a3 === selectedIso;
            const isHovered = hoveredCountry?.iso_a3 === country.iso_a3;
            const val = country[metric];
            const fill = inFilter ? climateColor(metric, val) : "rgba(125, 136, 154, 0.14)";
            return (
              <path
                key={country.iso_a3}
                data-iso={country.iso_a3}
                data-country={country.country}
                d={d}
                fill={fill}
                fillOpacity={inFilter ? (isSelected || isHovered ? 0.98 : 0.88) : 0.35}
                stroke={isSelected ? selectedStroke : isHovered ? hoveredStroke : "var(--bg)"}
                strokeWidth={isSelected ? 1.8 : isHovered ? 1.15 : 0.45}
                className="country-poly"
                onMouseEnter={() => {
                  setHoveredStation(null);
                  setHoveredCountry(country);
                }}
                onMouseLeave={() =>
                  setHoveredCountry((cur) => (cur?.iso_a3 === country.iso_a3 ? null : cur))
                }
                onClick={(e) => {
                  e.stopPropagation();
                  onSelectCountry(isSelected ? null : country.iso_a3);
                }}
              />
            );
          })}
        </g>

        {showStations && (
          <g>
            {visibleStations.map(({ s, x, y, fill }) => (
              <circle
                key={s.station_id}
                cx={x}
                cy={y}
                r={continent === "World" ? 1.8 : 2.8}
                fill={fill}
                stroke={dark ? "rgba(0,0,0,0.55)" : "rgba(255,255,255,0.65)"}
                strokeWidth={0.45}
                opacity={0.9}
                className="station-dot"
                onMouseEnter={() => {
                  setHoveredCountry(null);
                  setHoveredStation(s);
                }}
                onMouseLeave={() =>
                  setHoveredStation((cur) => (cur?.station_id === s.station_id ? null : cur))
                }
                onClick={(e) => {
                  e.stopPropagation();
                  if (s.iso_a3) onSelectCountry(s.iso_a3 === selectedIso ? null : s.iso_a3);
                }}
              />
            ))}
          </g>
        )}

        <g pointerEvents="none">
          {eqY > 8 && eqY < HEIGHT - 8 && (
            <text
              x={8}
              y={eqY - 3}
              fontSize="9"
              fill="var(--muted)"
              stroke="var(--panel-2)"
              strokeWidth={3}
              paintOrder="stroke"
              fontFamily="var(--mono)"
              opacity={0.85}
            >
              Equator
            </text>
          )}
          {arcticY > 12 && arcticY < HEIGHT - 8 && (
            <text
              x={8}
              y={arcticY - 4}
              fontSize="9"
              fill={dark ? "#f59e8d" : "#b93822"}
              stroke="var(--panel-2)"
              strokeWidth={3}
              paintOrder="stroke"
              fontFamily="var(--mono)"
              opacity={0.95}
            >
              Arctic Circle 66.5°N
            </text>
          )}
        </g>
      </svg>

      {hoveredStation && (
        <div className={tooltipPos}>
          <div className="tt-title">{hoveredStation.station_name}</div>
          <div className="tt-sub">
            {hoveredStation.station_id} · {hoveredStation.lat.toFixed(2)}°, {hoveredStation.lon.toFixed(2)}° ·{" "}
            {hoveredStation.years_covered} yrs
          </div>
          <div className="tt-grid">
            <span>Warming trend</span>
            <strong>{formatMetric("warming_c_decade", hoveredStation.slope_c_decade)}</strong>
            <span>Recent 5y anom</span>
            <strong>{formatMetric("recent_anomaly_c", hoveredStation.recent_anomaly_c)}</strong>
            <span>Winter / Summer</span>
            <strong>
              {formatMetric("winter_warming_c_decade", hoveredStation.winter_slope_c_decade)} /{" "}
              {formatMetric("summer_warming_c_decade", hoveredStation.summer_slope_c_decade)}
            </strong>
            <span>Hottest year</span>
            <strong>
              {hoveredStation.hottest_year} ({hoveredStation.peak_anomaly_c >= 0 ? "+" : ""}
              {hoveredStation.peak_anomaly_c.toFixed(2)}°C)
            </strong>
          </div>
        </div>
      )}

      {!hoveredStation && hoveredCountry && (
        <div className={tooltipPos}>
          <div className="tt-title">{hoveredCountry.country}</div>
          <div className="tt-sub">
            {hoveredCountry.continent} ·{" "}
            {hoveredCountry.station_count
              ? `${hoveredCountry.station_count} continuous stations`
              : `No ${minYears}-yr station coverage`}
          </div>
          {hoveredCountry.station_count > 0 && (
            <div className="tt-grid">
              <span>Warming rate</span>
              <strong>{formatMetric("warming_c_decade", hoveredCountry.warming_c_decade)}</strong>
              <span>Recent 5y anom</span>
              <strong>{formatMetric("recent_anomaly_c", hoveredCountry.recent_anomaly_c)}</strong>
              <span>Winter / Summer</span>
              <strong>
                {formatMetric("winter_warming_c_decade", hoveredCountry.winter_warming_c_decade)} /{" "}
                {formatMetric("summer_warming_c_decade", hoveredCountry.summer_warming_c_decade)}
              </strong>
              <span>Hot days ≥35°C ({hoveredCountry.focus_year})</span>
              <strong>{formatMetric("avg_hot_days_35c", hoveredCountry.avg_hot_days_35c)}</strong>
            </div>
          )}
        </div>
      )}

      <div className="legend">
        <span>{legMin}</span>
        <div className={metric === "avg_hot_days_35c" ? "ramp heat" : "ramp diverging"} />
        <span>{legMax}</span>
      </div>
    </div>
  );
}
