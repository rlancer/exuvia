import { useMemo, useState } from "react";
import { rows, useQuery, useTable } from "exuvia";
import { Choropleth, type CorridorRow, type MetricKey, type ZoneRow } from "./Choropleth";
import "./styles.css";

interface HourlyRow {
  borough: string;
  pickup_hour: number;
  pickups: number;
  avg_fare: number;
  avg_tip_pct: number;
}

const METRICS: { key: MetricKey; label: string }[] = [
  { key: "pickups", label: "Pickups" },
  { key: "revenue", label: "Revenue" },
  { key: "avg_fare", label: "Avg fare" },
  { key: "avg_tip_pct", label: "Avg tip %" },
];

const BOROUGHS = ["All", "Manhattan", "Queens", "Brooklyn", "Bronx", "Staten Island", "EWR"];

function formatMetric(metric: MetricKey, value: number): string {
  if (metric === "pickups") return Math.round(value).toLocaleString();
  if (metric === "revenue") {
    if (value >= 1_000_000) return `$${(value / 1_000_000).toFixed(2)}M`;
    if (value >= 1_000) return `$${(value / 1_000).toFixed(1)}k`;
    return `$${Math.round(value).toLocaleString()}`;
  }
  if (metric === "avg_fare") return `$${value.toFixed(2)}`;
  return `${value.toFixed(1)}%`;
}

export default function App() {
  // useQuery streams Arrow IPC from Exuvia's sandboxed DuckDB engine (including spatial ST_* functions).
  const zonesQ = useQuery(`
    select location_id, borough, zone, service_zone, pickups, dropoffs,
           revenue, avg_fare, avg_miles, avg_tip_pct, lon, lat,
           ST_AsGeoJSON(geom) as geom
    from zone_stats
    order by pickups desc
  `);
  const corridorsQ = useTable("top_corridors");
  const hourlyQ = useTable("hourly_borough");

  const [metric, setMetric] = useState<MetricKey>("pickups");
  const [borough, setBorough] = useState<string>("All");
  const [selectedId, setSelectedId] = useState<number | null>(null);

  const zones = rows<ZoneRow>(zonesQ.data);
  const corridors = rows<CorridorRow>(corridorsQ.data);
  const hourly = rows<HourlyRow>(hourlyQ.data);

  const filteredZones = useMemo(
    () => (borough === "All" ? zones : zones.filter((z) => z.borough === borough)),
    [zones, borough],
  );

  const selected = useMemo(
    () => zones.find((z) => z.location_id === selectedId) ?? null,
    [zones, selectedId],
  );

  const totals = useMemo(() => {
    const pickups = filteredZones.reduce((s, z) => s + (z.pickups || 0), 0);
    const revenue = filteredZones.reduce((s, z) => s + (z.revenue || 0), 0);
    const weightedTip = filteredZones.reduce((s, z) => s + (z.avg_tip_pct || 0) * (z.pickups || 0), 0);
    const top = [...filteredZones].sort((a, b) => (b[metric] || 0) - (a[metric] || 0))[0] ?? null;
    return {
      pickups,
      revenue,
      avgTip: pickups ? weightedTip / pickups : 0,
      top,
    };
  }, [filteredZones, metric]);

  const ranked = useMemo(
    () => [...filteredZones].sort((a, b) => (b[metric] || 0) - (a[metric] || 0)).slice(0, 12),
    [filteredZones, metric],
  );

  const zoneCorridors = useMemo(() => {
    if (!selected) return corridors.slice(0, 8);
    return corridors.filter((c) => c.pu_id === selected.location_id || c.do_id === selected.location_id).slice(0, 8);
  }, [corridors, selected]);

  const hourlyBars = useMemo(() => {
    const buckets = new Array<number>(24).fill(0);
    for (const h of hourly) {
      if (borough !== "All" && h.borough !== borough) continue;
      if (h.pickup_hour >= 0 && h.pickup_hour < 24) buckets[h.pickup_hour] += h.pickups;
    }
    const max = Math.max(...buckets, 1);
    return buckets.map((val, hour) => ({ hour, val, pct: (val / max) * 100 }));
  }, [hourly, borough]);

  const error = zonesQ.error ?? corridorsQ.error ?? hourlyQ.error;

  return (
    <main className="taxi-app">
      <header className="topbar">
        <div>
          <h1>NYC Yellow Taxi Geo Explorer</h1>
          <p className="subtitle">
            {zones.length ? `${zones.length} WGS84 taxi zones · live DuckDB spatial pipeline` : "Loading public TLC data…"}
          </p>
        </div>
        <div className="controls">
          <div className="pills" role="group" aria-label="Metric">
            {METRICS.map((m) => (
              <button
                key={m.key}
                className={metric === m.key ? "pill on" : "pill"}
                onClick={() => setMetric(m.key)}
              >
                {m.label}
              </button>
            ))}
          </div>
          <div className="pills" role="group" aria-label="Borough">
            {BOROUGHS.map((b) => (
              <button
                key={b}
                className={borough === b ? "pill sub on" : "pill sub"}
                onClick={() => {
                  setBorough(b);
                  setSelectedId(null);
                }}
              >
                {b}
              </button>
            ))}
          </div>
        </div>
      </header>

      {error && <p className="err">{error}</p>}

      <section className="kpis">
        <div className="kpi">
          <span className="k-label">Pickups ({borough})</span>
          <span className="k-val">{totals.pickups.toLocaleString()}</span>
        </div>
        <div className="kpi">
          <span className="k-label">Total fare + tip revenue</span>
          <span className="k-val">{formatMetric("revenue", totals.revenue)}</span>
        </div>
        <div className="kpi">
          <span className="k-label">Weighted avg tip (card)</span>
          <span className="k-val">{totals.avgTip.toFixed(1)}%</span>
        </div>
        <div className="kpi">
          <span className="k-label">Top zone ({METRICS.find((m) => m.key === metric)?.label})</span>
          <span className="k-val k-sm">{totals.top ? totals.top.zone : "—"}</span>
          {totals.top && <span className="k-sub">{formatMetric(metric, totals.top[metric])}</span>}
        </div>
      </section>

      <section className="grid">
        <div className="card map-card">
          <div className="card-head">
            <h2>Zone choropleth &amp; top corridors</h2>
            {selected ? (
              <button className="clear-btn" onClick={() => setSelectedId(null)}>
                {selected.zone} ×
              </button>
            ) : (
              <span className="hint">Click any zone to inspect its flows</span>
            )}
          </div>
          <Choropleth
            zones={zones}
            corridors={corridors}
            metric={metric}
            borough={borough}
            selectedId={selectedId}
            onSelect={setSelectedId}
            formatMetric={formatMetric}
          />
        </div>

        <div className="side">
          <div className="card">
            <h2>{selected ? `Selected: ${selected.zone}` : `Top zones (${borough})`}</h2>
            {selected ? (
              <div className="detail">
                <div className="detail-meta">
                  {selected.borough} · {selected.service_zone} · Zone #{selected.location_id}
                </div>
                <div className="detail-stats">
                  <div>
                    <span>Pickups</span>
                    <strong>{selected.pickups.toLocaleString()}</strong>
                  </div>
                  <div>
                    <span>Dropoffs</span>
                    <strong>{selected.dropoffs.toLocaleString()}</strong>
                  </div>
                  <div>
                    <span>Revenue</span>
                    <strong>{formatMetric("revenue", selected.revenue)}</strong>
                  </div>
                  <div>
                    <span>Avg fare / mi</span>
                    <strong>
                      ${selected.avg_fare.toFixed(2)} / {selected.avg_miles.toFixed(1)} mi
                    </strong>
                  </div>
                </div>
                <h3>Top corridors touching {selected.zone}</h3>
                <ul className="corridor-list">
                  {zoneCorridors.length ? (
                    zoneCorridors.map((c) => (
                      <li key={`${c.pu_id}-${c.do_id}`}>
                        <span>
                          {c.pickup_zone} → {c.dropoff_zone}
                        </span>
                        <strong>{c.trips.toLocaleString()}</strong>
                      </li>
                    ))
                  ) : (
                    <li className="muted">Not in the top 100 city-wide corridors.</li>
                  )}
                </ul>
              </div>
            ) : (
              <table className="rank">
                <thead>
                  <tr>
                    <th>Zone</th>
                    <th>Borough</th>
                    <th className="num">{METRICS.find((m) => m.key === metric)?.label}</th>
                  </tr>
                </thead>
                <tbody>
                  {ranked.map((z) => (
                    <tr key={z.location_id} onClick={() => setSelectedId(z.location_id)}>
                      <td>{z.zone}</td>
                      <td className="muted">{z.borough}</td>
                      <td className="num mono">{formatMetric(metric, z[metric])}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>

          <div className="card">
            <h2>Hourly pickup rhythm ({borough})</h2>
            <div className="spark" aria-label="Hourly pickup counts">
              {hourlyBars.map((b) => (
                <div key={b.hour} className="spark-col" title={`${b.hour}:00 — ${b.val.toLocaleString()} pickups`}>
                  <div className="spark-bar" style={{ height: `${Math.max(b.pct, 3)}%` }} />
                  {b.hour % 6 === 0 && <span>{b.hour}h</span>}
                </div>
              ))}
            </div>
          </div>
        </div>
      </section>
    </main>
  );
}
