import { useMemo, useState } from "react";

export type MetricKey = "pickups" | "revenue" | "avg_fare" | "avg_tip_pct";

export interface GeoJsonGeom {
  type: "Polygon" | "MultiPolygon" | "Point" | "LineString" | string;
  coordinates: unknown;
}

export interface ZoneRow {
  location_id: number;
  borough: string;
  zone: string;
  service_zone: string;
  pickups: number;
  dropoffs: number;
  revenue: number;
  avg_fare: number;
  avg_miles: number;
  avg_tip_pct: number;
  lon: number;
  lat: number;
  geom: GeoJsonGeom | string | null;
}

export interface CorridorRow {
  pu_id: number;
  pickup_zone: string;
  pickup_borough: string;
  do_id: number;
  dropoff_zone: string;
  dropoff_borough: string;
  trips: number;
  avg_fare: number;
  avg_miles: number;
  pu_lon: number;
  pu_lat: number;
  do_lon: number;
  do_lat: number;
}

interface Props {
  zones: ZoneRow[];
  corridors: CorridorRow[];
  metric: MetricKey;
  borough: string;
  selectedId: number | null;
  onSelect: (id: number | null) => void;
  formatMetric: (metric: MetricKey, value: number) => string;
}

const WIDTH = 680;
const HEIGHT = 480;
const PAD = 18;

function parseGeom(raw: ZoneRow["geom"]): GeoJsonGeom | null {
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

/** Simple equirectangular projection scaled by cos(40.72 deg) for crisp NYC aspect ratio. */
const COS_NYC = Math.cos((40.72 * Math.PI) / 180);

function colorFor(t: number): string {
  // Smooth multi-stop perceptually clear ramp (slate -> teal -> amber -> coral).
  const clamped = Math.max(0, Math.min(1, t));
  const stops: [number, [number, number, number]][] = [
    [0.0, [29, 43, 68]],
    [0.25, [30, 107, 138]],
    [0.55, [45, 175, 152]],
    [0.8, [238, 178, 72]],
    [1.0, [235, 91, 69]],
  ];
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
  return "rgb(235,91,69)";
}

export function Choropleth({
  zones,
  corridors,
  metric,
  borough,
  selectedId,
  onSelect,
  formatMetric,
}: Props) {
  const [hovered, setHovered] = useState<ZoneRow | null>(null);

  const visible = useMemo(
    () => (borough === "All" ? zones : zones.filter((z) => z.borough === borough)),
    [zones, borough],
  );

  const parsed = useMemo(
    () => zones.map((z) => ({ zone: z, rings: ringsOf(parseGeom(z.geom)) })),
    [zones],
  );

  const bounds = useMemo(() => {
    const focus = borough === "All" ? parsed : parsed.filter((p) => p.zone.borough === borough);
    const src = focus.length ? focus : parsed;
    let minX = Infinity,
      maxX = -Infinity,
      minY = Infinity,
      maxY = -Infinity;
    for (const item of src) {
      for (const ring of item.rings) {
        for (const pt of ring) {
          const x = pt[0] * COS_NYC;
          const y = pt[1];
          if (x < minX) minX = x;
          if (x > maxX) maxX = x;
          if (y < minY) minY = y;
          if (y > maxY) maxY = y;
        }
      }
    }
    if (!Number.isFinite(minX)) {
      return { minX: -74.26 * COS_NYC, maxX: -73.7 * COS_NYC, minY: 40.49, maxY: 40.92 };
    }
    return { minX, maxX, minY, maxY };
  }, [parsed, borough]);

  const project = useMemo(() => {
    const dx = Math.max(bounds.maxX - bounds.minX, 1e-6);
    const dy = Math.max(bounds.maxY - bounds.minY, 1e-6);
    const scale = Math.min((WIDTH - PAD * 2) / dx, (HEIGHT - PAD * 2) / dy);
    const ox = (WIDTH - dx * scale) / 2;
    const oy = (HEIGHT - dy * scale) / 2;
    return (lon: number, lat: number): [number, number] => [
      ox + (lon * COS_NYC - bounds.minX) * scale,
      HEIGHT - oy - (lat - bounds.minY) * scale,
    ];
  }, [bounds]);

  const maxVal = useMemo(() => {
    const vals = visible.map((z) => Number(z[metric]) || 0);
    return Math.max(...vals, 1);
  }, [visible, metric]);

  const paths = useMemo(() => {
    return parsed.map(({ zone, rings }) => {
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
      return { zone, d };
    });
  }, [parsed, project]);

  const activeCorridors = useMemo(() => {
    if (selectedId != null) {
      return corridors.filter((c) => c.pu_id === selectedId || c.do_id === selectedId).slice(0, 12);
    }
    return corridors.slice(0, 12);
  }, [corridors, selectedId]);

  const maxTrips = useMemo(
    () => Math.max(...activeCorridors.map((c) => c.trips), 1),
    [activeCorridors],
  );

  const scaleT = (val: number) => {
    if (val <= 0) return 0;
    // Log scale for pickups/revenue so outer-borough zones remain legible alongside Midtown & JFK.
    if (metric === "pickups" || metric === "revenue") {
      return Math.log1p(val) / Math.log1p(maxVal);
    }
    return val / maxVal;
  };

  return (
    <div className="map-shell">
      <svg
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        className="map-svg"
        role="img"
        aria-label="NYC Taxi Zones choropleth map"
        onClick={(e) => {
          if (e.target === e.currentTarget) onSelect(null);
        }}
      >
        <g>
          {paths.map(({ zone, d }) => {
            if (!d) return null;
            const inFilter = borough === "All" || zone.borough === borough;
            const isSelected = zone.location_id === selectedId;
            const isHovered = hovered?.location_id === zone.location_id;
            const val = Number(zone[metric]) || 0;
            const fill = inFilter ? colorFor(scaleT(val)) : "var(--panel-2)";
            return (
              <path
                key={zone.location_id}
                data-location-id={zone.location_id}
                data-zone={zone.zone}
                d={d}
                fill={fill}
                fillOpacity={inFilter ? (isSelected || isHovered ? 0.98 : 0.85) : 0.25}
                stroke={isSelected ? "#ffffff" : isHovered ? "#ffd166" : "var(--bg)"}
                strokeWidth={isSelected ? 1.8 : isHovered ? 1.2 : 0.45}
                className="zone-poly"
                onMouseEnter={() => setHovered(zone)}
                onMouseLeave={() => setHovered((cur) => (cur?.location_id === zone.location_id ? null : cur))}
                onClick={(e) => {
                  e.stopPropagation();
                  onSelect(isSelected ? null : zone.location_id);
                }}
              />
            );
          })}
        </g>

        <g className="corridors" pointerEvents="none">
          {activeCorridors.map((c) => {
            const [x1, y1] = project(c.pu_lon, c.pu_lat);
            const [x2, y2] = project(c.do_lon, c.do_lat);
            const mx = (x1 + x2) / 2 - (y2 - y1) * 0.12;
            const my = (y1 + y2) / 2 + (x2 - x1) * 0.12;
            const w = 0.8 + (c.trips / maxTrips) * 2.4;
            return (
              <path
                key={`${c.pu_id}-${c.do_id}`}
                d={`M${x1.toFixed(1)},${y1.toFixed(1)} Q${mx.toFixed(1)},${my.toFixed(1)} ${x2.toFixed(1)},${y2.toFixed(1)}`}
                fill="none"
                stroke={selectedId != null ? "#ffe082" : "rgba(255,255,255,0.55)"}
                strokeWidth={w}
                strokeLinecap="round"
                opacity={selectedId != null ? 0.9 : 0.65}
              />
            );
          })}
        </g>
      </svg>

      {hovered && (
        <div className="tooltip">
          <div className="tt-title">{hovered.zone}</div>
          <div className="tt-sub">
            {hovered.borough} · Zone #{hovered.location_id}
          </div>
          <div className="tt-grid">
            <span>Pickups</span>
            <strong>{hovered.pickups.toLocaleString()}</strong>
            <span>Revenue</span>
            <strong>${Math.round(hovered.revenue).toLocaleString()}</strong>
            <span>Avg fare</span>
            <strong>${hovered.avg_fare.toFixed(2)}</strong>
            <span>Avg tip</span>
            <strong>{hovered.avg_tip_pct.toFixed(1)}%</strong>
          </div>
        </div>
      )}

      <div className="legend">
        <span>0</span>
        <div className="ramp" />
        <span>{formatMetric(metric, maxVal)}</span>
      </div>
    </div>
  );
}
