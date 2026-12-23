import { useTable, useDark, rows } from "exuvia";
import embed from "vega-embed";
import { useRef, useEffect, useMemo } from "react";

export default function App() {
  const dark = useDark();
  const countries = useTable("world_countries");
  const quakes = useTable("strong_quakes");

  const countryFeatures = useMemo(() => {
    if (!countries.data) return null;
    try {
      return rows(countries.data).map((row) => ({
        type: "Feature",
        properties: { name: row.name, continent: row.continent },
        geometry: JSON.parse(row.geometry_json),
      }));
    } catch {
      return null;
    }
  }, [countries.data]);

  const quakeData = useMemo(() => {
    if (!quakes.data) return [];
    return rows(quakes.data);
  }, [quakes.data]);

  const count =
    quakes.loading ? "…" : quakes.error ? "?" : quakeData.length;

  return (
    <div style={{ padding: 24, maxWidth: 1200, margin: "0 auto" }}>
      <h1 style={{ margin: "0 0 8px 0", fontSize: 24, fontWeight: 600 }}>
        Strong Earthquakes — Past 7 Days
      </h1>
      <p style={{ color: "var(--muted)", fontSize: 18, margin: "0 0 24px 0" }}>
        {count} strong earthquakes detected worldwide this week
      </p>

      {countries.loading || quakes.loading ? (
        <p style={{ color: "var(--muted)" }}>Loading…</p>
      ) : countries.error ? (
        <p style={{ color: "#e6503a" }}>
          Failed to load country outlines
        </p>
      ) : quakes.error ? (
        <p style={{ color: "#e6503a" }}>
          Failed to load earthquake data
        </p>
      ) : (
        <>
          <MapChart
            countryFeatures={countryFeatures!}
            quakeData={quakeData}
            dark={dark}
          />
          <h2 style={{ margin: "32px 0 12px 0", fontSize: 20, fontWeight: 600 }}>
            Largest earthquakes
          </h2>
          <QuakeTable quakeData={quakeData} />
        </>
      )}
    </div>
  );
}

function MapChart({
  countryFeatures,
  quakeData,
  dark,
}: {
  countryFeatures: any[];
  quakeData: any[];
  dark: boolean;
}) {
  const el = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!el.current || !quakeData.length) return;
    const ink = dark ? "#9b998f" : "#6c6a63";
    const grid = dark ? "#2a2c31" : "#e2dfd6";
    const fill = dark ? "#3a3d42" : "#e8e4d9";
    const stroke = dark ? "#555" : "#bbb";

    const spec = {
      width: "container",
      height: 500,
      projection: { type: "equalEarth" },
      layer: [
        {
          data: { values: countryFeatures },
          mark: { type: "geoshape", fill, stroke },
          encoding: {
            tooltip: { field: "properties.name", type: "nominal" },
          },
        },
        {
          data: { values: quakeData },
          mark: { type: "circle", tooltip: true },
          encoding: {
            longitude: { field: "longitude", type: "quantitative" },
            latitude: { field: "latitude", type: "quantitative" },
            size: {
              field: "mag",
              type: "quantitative",
              scale: { rangeMax: 400 },
              legend: { title: "Magnitude" },
            },
            color: {
              field: "depth_km",
              type: "quantitative",
              scale: { scheme: "viridis", reverse: true },
              legend: { title: "Depth (km)" },
            },
          },
        },
      ],
      config: {
        background: "transparent",
        view: { stroke: null },
        legend: { labelColor: ink, titleColor: ink },
        axis: {
          labelColor: ink,
          titleColor: ink,
          domainColor: ink,
          tickColor: ink,
          gridColor: grid,
        },
      },
    };

    const shown = embed(el.current, spec as any, {
      actions: false,
      renderer: "svg",
    });
    return () => {
      shown.then((r: any) => r.finalize());
    };
  }, [countryFeatures, quakeData, dark]);

  return <div ref={el} style={{ width: "100%" }} />;
}

function QuakeTable({ quakeData }: { quakeData: any[] }) {
  const top = quakeData.slice(0, 15);
  return (
    <table style={{ width: "100%", borderCollapse: "collapse" }}>
      <thead>
        <tr style={{ borderBottom: `1px solid var(--line)` }}>
          <th
            style={{
              textAlign: "left",
              padding: "8px 12px",
              fontWeight: 600,
            }}
          >
            Magnitude
          </th>
          <th
            style={{
              textAlign: "left",
              padding: "8px 12px",
              fontWeight: 600,
            }}
          >
            Place
          </th>
          <th
            style={{
              textAlign: "right",
              padding: "8px 12px",
              fontWeight: 600,
            }}
          >
            Depth
          </th>
          <th
            style={{
              textAlign: "left",
              padding: "8px 12px",
              fontWeight: 600,
            }}
          >
            Time (UTC)
          </th>
        </tr>
      </thead>
      <tbody>
        {top.map((q, i) => (
          <tr key={i} style={{ borderBottom: `1px solid var(--line)` }}>
            <td
              style={{
                padding: "8px 12px",
                fontVariantNumeric: "tabular-nums",
                fontWeight: 600,
              }}
            >
              {q.mag.toFixed(1)}
            </td>
            <td style={{ padding: "8px 12px" }}>
              <a
                href={q.url}
                target="_blank"
                rel="noreferrer"
                style={{ color: "var(--accent)", textDecoration: "none" }}
              >
                {q.place}
              </a>
            </td>
            <td
              style={{
                padding: "8px 12px",
                textAlign: "right",
                fontVariantNumeric: "tabular-nums",
              }}
            >
              {q.depth_km} km
            </td>
            <td
              style={{
                padding: "8px 12px",
                fontVariantNumeric: "tabular-nums",
              }}
            >
              {new Date(q.time).toLocaleString()}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
