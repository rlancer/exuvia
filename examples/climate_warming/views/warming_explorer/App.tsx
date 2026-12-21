import { useMemo, useState } from "react";
import { rows, useQuery, useTable } from "exuvia";
import { WorldMap, climateColor, type CountryRow, type MetricKey, type StationRow } from "./WorldMap";
import { WarmingStripes, type StripeRow } from "./WarmingStripes";
import "./styles.css";

interface LatRow {
  band_order: number;
  lat_band: string;
  lat_mid: number;
  zone_label: string;
  station_count: number;
  warming_c_decade: number;
  winter_warming_c_decade: number | null;
  summer_warming_c_decade: number | null;
  acceleration_c_decade: number | null;
  recent_anomaly_c: number;
}

const METRICS: { key: MetricKey; label: string }[] = [
  { key: "warming_c_decade", label: "Warming (°C/dec)" },
  { key: "recent_anomaly_c", label: "Recent 5y anom" },
  { key: "winter_warming_c_decade", label: "Winter rate" },
  { key: "summer_warming_c_decade", label: "Summer rate" },
  { key: "avg_hot_days_35c", label: "Hot days ≥35°C" },
];

const CONTINENTS = ["World", "North America", "Europe", "Asia", "South America", "Africa", "Oceania"];

function formatMetric(metric: MetricKey, value: number | null): string {
  if (value == null || !Number.isFinite(value)) return "—";
  if (metric === "avg_hot_days_35c") return `${value.toFixed(1)} d`;
  if (metric === "recent_anomaly_c") return `${value >= 0 ? "+" : ""}${value.toFixed(2)}°C`;
  return `${value >= 0 ? "+" : ""}${value.toFixed(2)}°/dec`;
}

export default function App() {
  // useQuery streams Arrow IPC from Exuvia's sandboxed DuckDB engine with spatial ST_AsGeoJSON.
  const countriesQ = useQuery(`
    select iso_a3, country, continent, subregion, station_count,
           warming_c_decade, median_warming_c_decade,
           winter_warming_c_decade, summer_warming_c_decade,
           acceleration_c_decade, recent_anomaly_c, sig_warming_pct,
           daily_heat_stations, avg_hot_days_35c, peak_tmax_c, focus_year,
           lon, lat, ST_AsGeoJSON(geom) as geom
    from country_warming
    order by warming_c_decade desc nulls last, iso_a3
  `);
  const stationsQ = useTable("station_trends");
  const stripesQ = useTable("warming_stripes");
  const latQ = useTable("latitude_profile");

  const [metric, setMetric] = useState<MetricKey>("warming_c_decade");
  const [continent, setContinent] = useState<string>("World");
  const [selectedIso, setSelectedIso] = useState<string | null>(null);
  const [showStations, setShowStations] = useState<boolean>(false);

  const countries = rows<CountryRow>(countriesQ.data);
  const stations = rows<StationRow>(stationsQ.data);
  const stripes = rows<StripeRow>(stripesQ.data);
  const latBands = rows<LatRow>(latQ.data);

  const scopedCountries = useMemo(
    () => (continent === "World" ? countries : countries.filter((c) => c.continent === continent)),
    [countries, continent],
  );

  const selected = useMemo(
    () => countries.find((c) => c.iso_a3 === selectedIso) ?? null,
    [countries, selectedIso],
  );

  const kpis = useMemo(() => {
    const withData = scopedCountries.filter((c) => c.station_count > 0 && c.warming_c_decade != null);
    const totalStations = withData.reduce((s, c) => s + c.station_count, 0);
    const wAvg = (pick: (c: CountryRow) => number | null) => {
      let num = 0;
      let den = 0;
      for (const c of withData) {
        const v = pick(c);
        if (v != null && Number.isFinite(v)) {
          num += v * c.station_count;
          den += c.station_count;
        }
      }
      return den ? num / den : null;
    };
    const meanWarming = wAvg((c) => c.warming_c_decade);
    const meanAnom = wAvg((c) => c.recent_anomaly_c);
    const meanWinter = wAvg((c) => c.winter_warming_c_decade);
    const meanSummer = wAvg((c) => c.summer_warming_c_decade);
    const meanSig = wAvg((c) => c.sig_warming_pct);
    const rankedValid = withData
      .filter((c) => c.station_count >= 3 && c[metric] != null)
      .sort((a, b) => (b[metric] ?? -999) - (a[metric] ?? -999));
    return {
      totalStations,
      countryCount: withData.length,
      meanWarming,
      meanAnom,
      meanWinter,
      meanSummer,
      meanSig,
      top: rankedValid[0] ?? null,
    };
  }, [scopedCountries, metric]);

  const ranked = useMemo(() => {
    return scopedCountries
      .filter((c) => c.station_count >= 3 && c[metric] != null)
      .sort((a, b) => (b[metric] ?? -999) - (a[metric] ?? -999))
      .slice(0, 10);
  }, [scopedCountries, metric]);

  const activeScope = useMemo(() => {
    if (selected) return { scope: selected.iso_a3, title: selected.country };
    if (continent !== "World") return { scope: `CONTINENT:${continent}`, title: continent };
    return { scope: "GLOBAL", title: "Global Land (Area-Weighted)" };
  }, [selected, continent]);

  const activeStripes = useMemo(
    () => stripes.filter((r) => r.scope === activeScope.scope),
    [stripes, activeScope.scope],
  );

  // When a country is selected, highlight its nearest qualifying weather stations.
  const localStations = useMemo(() => {
    if (!selected) return [];
    const latRadius = selected.station_count > 100 ? 18 : 10;
    const lonRadius = selected.station_count > 100 ? 28 : 14;
    return stations
      .filter(
        (s) =>
          Math.abs(s.lat - selected.lat) <= latRadius &&
          Math.abs(s.lon - selected.lon) <= lonRadius,
      )
      .sort((a, b) => b.slope_c_decade - a.slope_c_decade)
      .slice(0, 5);
  }, [selected, stations]);

  const maxLatWarming = useMemo(
    () => Math.max(...latBands.map((b) => Math.abs(b.warming_c_decade || 0)), 0.6),
    [latBands],
  );

  const error = countriesQ.error ?? stationsQ.error ?? stripesQ.error ?? latQ.error;
  const focusYear = countries[0]?.focus_year ?? "2025";

  return (
    <main className="climate-app">
      <header className="topbar">
        <div>
          <h1>Global Climate Warming Explorer</h1>
          <p className="subtitle">
            {stations.length
              ? `${stations.length.toLocaleString()} continuous NOAA stations · ${kpis.countryCount} countries · 1950–2026 homogenized trends + live ${focusYear} S3 heat`
              : "Loading NOAA GHCN climate pipeline…"}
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
          <div className="pills" role="group" aria-label="Continent">
            {CONTINENTS.map((c) => (
              <button
                key={c}
                className={continent === c ? "pill sub on" : "pill sub"}
                onClick={() => {
                  setContinent(c);
                  setSelectedIso(null);
                }}
              >
                {c}
              </button>
            ))}
          </div>
        </div>
      </header>

      {error && <p className="err">{error}</p>}

      <section className="kpis">
        <div className="kpi">
          <span className="k-label">Mean warming ({continent})</span>
          <span className="k-val hot">{formatMetric("warming_c_decade", kpis.meanWarming)}</span>
          <span className="k-sub">
            {kpis.meanSig != null ? `${kpis.meanSig.toFixed(1)}% stations warming (p < 0.01)` : "—"}
          </span>
        </div>
        <div className="kpi">
          <span className="k-label">Recent 5-yr anomaly</span>
          <span className="k-val">{formatMetric("recent_anomaly_c", kpis.meanAnom)}</span>
          <span className="k-sub">vs. 1961–1990 station normal</span>
        </div>
        <div className="kpi">
          <span className="k-label">Winter vs. Summer rate</span>
          <span className="k-val">
            {kpis.meanWinter != null ? `+${kpis.meanWinter.toFixed(2)}` : "—"} /{" "}
            {kpis.meanSummer != null ? `+${kpis.meanSummer.toFixed(2)}` : "—"}
          </span>
          <span className="k-sub">°C/decade (local cold vs. warm season)</span>
        </div>
        <div className="kpi">
          <span className="k-label">Top country ({METRICS.find((m) => m.key === metric)?.label})</span>
          <span className="k-val k-sm">{kpis.top ? kpis.top.country : "—"}</span>
          {kpis.top && (
            <span className="k-sub">
              {formatMetric(metric, kpis.top[metric])} ({kpis.top.station_count} stations)
            </span>
          )}
        </div>
      </section>

      <section className="grid">
        <div className="main-col">
          <div className="card">
            <div className="card-head">
              <h2>Global warming map ({continent})</h2>
              <div className="head-actions">
                <button
                  className={showStations ? "toggle-btn on" : "toggle-btn"}
                  onClick={() => setShowStations((s) => !s)}
                >
                  {showStations ? "Stations: ON" : "Show stations"}
                </button>
                {selected ? (
                  <button className="clear-btn" onClick={() => setSelectedIso(null)}>
                    {selected.country} ×
                  </button>
                ) : (
                  <span className="hint">Click any country for its warming stripes</span>
                )}
              </div>
            </div>
            <WorldMap
              countries={countries}
              stations={stations}
              metric={metric}
              continent={continent}
              showStations={showStations}
              selectedIso={selectedIso}
              onSelectCountry={setSelectedIso}
              formatMetric={formatMetric}
            />
          </div>

          <div className="card">
            <WarmingStripes series={activeStripes} title={activeScope.title} />
          </div>
        </div>

        <div className="side-col">
          <div className="card">
            <h2>
              {selected
                ? selected.country
                : `Fastest-warming (${continent}, ≥ 3 stations)`}
            </h2>
            {selected ? (
              <div>
                <div className="detail-meta">
                  {selected.continent} · {selected.subregion} ·{" "}
                  {selected.station_count.toLocaleString()} continuous stations
                </div>
                {selected.station_count > 0 ? (
                  <>
                    <div className="detail-stats">
                      <div>
                        <span>Warming rate</span>
                        <strong className="hot-txt">
                          {formatMetric("warming_c_decade", selected.warming_c_decade)}
                        </strong>
                      </div>
                      <div>
                        <span>Recent 5-yr anomaly</span>
                        <strong>{formatMetric("recent_anomaly_c", selected.recent_anomaly_c)}</strong>
                      </div>
                      <div>
                        <span>Winter / Summer</span>
                        <strong>
                          {formatMetric("winter_warming_c_decade", selected.winter_warming_c_decade)} /{" "}
                          {formatMetric("summer_warming_c_decade", selected.summer_warming_c_decade)}
                        </strong>
                      </div>
                      <div>
                        <span>Acceleration (post-2000)</span>
                        <strong>
                          {selected.acceleration_c_decade != null
                            ? `${selected.acceleration_c_decade >= 0 ? "+" : ""}${selected.acceleration_c_decade.toFixed(2)}°/dec`
                            : "—"}
                        </strong>
                      </div>
                      <div>
                        <span>Hot days ≥35°C ({selected.focus_year})</span>
                        <strong>{formatMetric("avg_hot_days_35c", selected.avg_hot_days_35c)}</strong>
                      </div>
                      <div>
                        <span>Peak {selected.focus_year} TMAX</span>
                        <strong>
                          {selected.peak_tmax_c != null ? `${selected.peak_tmax_c.toFixed(1)}°C` : "—"}
                        </strong>
                      </div>
                    </div>

                    {localStations.length > 0 && (
                      <>
                        <h3>Fastest-warming nearby stations</h3>
                        <ul className="station-list">
                          {localStations.map((st) => (
                            <li key={st.station_id}>
                              <span>
                                {st.station_name} <span className="muted">({st.years_covered}y)</span>
                              </span>
                              <strong className="mono hot-txt">
                                {formatMetric("warming_c_decade", st.slope_c_decade)}
                              </strong>
                            </li>
                          ))}
                        </ul>
                      </>
                    )}
                  </>
                ) : (
                  <p className="hint">
                    No weather stations in {selected.country} meet the 40-year continuous coverage threshold.
                  </p>
                )}
              </div>
            ) : (
              <table className="rank">
                <thead>
                  <tr>
                    <th>Country</th>
                    <th className="num">Stns</th>
                    <th className="num">{METRICS.find((m) => m.key === metric)?.label}</th>
                  </tr>
                </thead>
                <tbody>
                  {ranked.map((c) => (
                    <tr key={c.iso_a3} onClick={() => setSelectedIso(c.iso_a3)}>
                      <td>
                        {c.country} <span className="muted">· {c.continent}</span>
                      </td>
                      <td className="num mono muted">{c.station_count}</td>
                      <td className="num mono">{formatMetric(metric, c[metric])}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>

          <div className="card">
            <div className="card-head">
              <h2>Arctic amplification (by latitude)</h2>
              <span className="hint">°C / decade</span>
            </div>
            <div className="lat-bars">
              {latBands.map((b) => {
                const pct = Math.min(100, (Math.max(0, b.warming_c_decade) / maxLatWarming) * 100);
                return (
                  <div
                    key={b.lat_band}
                    className="lat-row"
                    title={`${b.lat_band} (${b.zone_label}): +${b.warming_c_decade.toFixed(3)}°C/dec · Winter ${formatMetric("winter_warming_c_decade", b.winter_warming_c_decade)} · ${b.station_count} stations`}
                  >
                    <span className="lat-label">{b.lat_band}</span>
                    <div className="lat-track">
                      <div
                        className="lat-fill"
                        style={{
                          width: `${Math.max(pct, 4)}%`,
                          backgroundColor: climateColor("warming_c_decade", b.warming_c_decade),
                        }}
                      />
                    </div>
                    <span className="lat-val">+{b.warming_c_decade.toFixed(2)}°</span>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      </section>
    </main>
  );
}
