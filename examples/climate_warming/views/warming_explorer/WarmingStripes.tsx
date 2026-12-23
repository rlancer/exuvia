import { useMemo, useState } from "react";

export interface StripeRow {
  scope: string;
  scope_type: string;
  label: string;
  year: number;
  anomaly_c: number;
  station_count: number;
}

interface Props {
  series: StripeRow[];
  title: string;
  baselineLabel: string;
}

const STRIPE_STOPS: [number, [number, number, number]][] = [
  [0.0, [8, 48, 107]],
  [0.18, [33, 113, 181]],
  [0.34, [158, 202, 225]],
  [0.45, [242, 244, 247]],
  [0.62, [252, 146, 114]],
  [0.8, [222, 45, 38]],
  [1.0, [103, 0, 13]],
];

function stripeColor(anom: number): string {
  // Ed Hawkins-inspired climate anomaly scale: -1.4 C (deep blue) -> +2.2 C (deep crimson).
  const t = anom <= 0 ? 0.45 * (1 + anom / 1.4) : 0.45 + 0.55 * (anom / 2.2);
  const clamped = Math.max(0, Math.min(1, t));
  for (let i = 1; i < STRIPE_STOPS.length; i++) {
    const [t1, c1] = STRIPE_STOPS[i];
    const [t0, c0] = STRIPE_STOPS[i - 1];
    if (clamped <= t1) {
      const f = t1 === t0 ? 0 : (clamped - t0) / (t1 - t0);
      const r = Math.round(c0[0] + (c1[0] - c0[0]) * f);
      const g = Math.round(c0[1] + (c1[1] - c0[1]) * f);
      const b = Math.round(c0[2] + (c1[2] - c0[2]) * f);
      return `rgb(${r},${g},${b})`;
    }
  }
  return "rgb(103,0,13)";
}

export function WarmingStripes({ series, title, baselineLabel }: Props) {
  const [hovered, setHovered] = useState<StripeRow | null>(null);

  const sorted = useMemo(
    () => [...series].sort((a, b) => a.year - b.year),
    [series],
  );

  const summary = useMemo(() => {
    if (!sorted.length) return null;
    let peak = sorted[0];
    let minVal = sorted[0].anomaly_c;
    let maxVal = sorted[0].anomaly_c;
    for (const r of sorted) {
      if (r.anomaly_c > peak.anomaly_c) peak = r;
      if (r.anomaly_c < minVal) minVal = r.anomaly_c;
      if (r.anomaly_c > maxVal) maxVal = r.anomaly_c;
    }
    const latest = sorted[sorted.length - 1];
    return {
      firstYear: sorted[0].year,
      lastYear: latest.year,
      latest,
      peak,
      minVal: Math.min(minVal, -0.5),
      maxVal: Math.max(maxVal, 1.5),
    };
  }, [sorted]);

  if (!sorted.length || !summary) {
    return (
      <div className="stripes-wrap">
        <div className="card-head">
          <h2>Warming stripes — {title}</h2>
        </div>
        <p className="hint">No multi-decade station series available for this selection.</p>
      </div>
    );
  }

  const svgW = 720;
  const svgH = 92;
  const padL = 32;
  const padR = 8;
  const padT = 8;
  const padB = 18;
  const innerW = svgW - padL - padR;
  const innerH = svgH - padT - padB;
  const spanY = Math.max(summary.maxVal - summary.minVal, 0.5);
  const yOf = (v: number) => padT + innerH * (1 - (v - summary.minVal) / spanY);
  const zeroY = yOf(0);
  const barW = Math.max(2, innerW / sorted.length - 1.2);

  const active = hovered ?? summary.latest;

  return (
    <div className="stripes-wrap">
      <div className="card-head">
        <h2>
          Warming stripes ({summary.firstYear}–{summary.lastYear}) — {title}
        </h2>
        <span className="hint mono">
          Hottest: {summary.peak.year} ({summary.peak.anomaly_c >= 0 ? "+" : ""}
          {summary.peak.anomaly_c.toFixed(2)}°C)
        </span>
      </div>

      <div className="stripes-bar" role="img" aria-label={`Warming stripes for ${title}`}>
        {sorted.map((r) => (
          <div
            key={r.year}
            className={hovered?.year === r.year ? "stripe active" : "stripe"}
            style={{ backgroundColor: stripeColor(r.anomaly_c) }}
            title={`${r.year}: ${r.anomaly_c >= 0 ? "+" : ""}${r.anomaly_c.toFixed(2)}°C (${r.station_count} stations)`}
            onMouseEnter={() => setHovered(r)}
            onMouseLeave={() => setHovered((cur) => (cur?.year === r.year ? null : cur))}
          />
        ))}
      </div>

      <div className="stripes-meta">
        <span>
          {hovered ? "Hovered" : "Latest"}: <strong>{active.year}</strong> ·{" "}
          <strong className={active.anomaly_c >= 0 ? "hot-txt" : "cool-txt"}>
            {active.anomaly_c >= 0 ? "+" : ""}
            {active.anomaly_c.toFixed(2)}°C
          </strong>{" "}
          vs. baseline ({active.station_count.toLocaleString()} stations)
        </span>
        <span>0.0°C = {baselineLabel} normal</span>
      </div>

      <svg viewBox={`0 0 ${svgW} ${svgH}`} className="anom-svg" role="img" aria-label={`Annual temperature anomaly chart for ${title}`}>
        <line x1={padL} x2={svgW - padR} y1={zeroY} y2={zeroY} stroke="var(--line)" strokeWidth={1} />
        <text x={padL - 4} y={zeroY + 3} fontSize="9" textAnchor="end" fill="var(--muted)" fontFamily="var(--mono)">
          0°
        </text>
        <text x={padL - 4} y={padT + 6} fontSize="9" textAnchor="end" fill="var(--muted)" fontFamily="var(--mono)">
          +{summary.maxVal.toFixed(1)}°
        </text>
        <text x={padL - 4} y={svgH - padB} fontSize="9" textAnchor="end" fill="var(--muted)" fontFamily="var(--mono)">
          {summary.minVal.toFixed(1)}°
        </text>

        {sorted.map((r, i) => {
          const x = padL + (i / sorted.length) * innerW;
          const y = yOf(r.anomaly_c);
          const top = Math.min(y, zeroY);
          const h = Math.max(1, Math.abs(zeroY - y));
          return (
            <rect
              key={r.year}
              x={x}
              y={top}
              width={barW}
              height={h}
              fill={stripeColor(r.anomaly_c)}
              opacity={hovered && hovered.year !== r.year ? 0.55 : 0.92}
              onMouseEnter={() => setHovered(r)}
              onMouseLeave={() => setHovered((cur) => (cur?.year === r.year ? null : cur))}
            />
          );
        })}

        {sorted
          .filter((r) => r.year % 10 === 0 || r.year === summary.lastYear)
          .map((r) => {
            const idx = sorted.findIndex((s) => s.year === r.year);
            const x = padL + (idx / sorted.length) * innerW + barW / 2;
            return (
              <text
                key={r.year}
                x={x}
                y={svgH - 4}
                fontSize="9"
                textAnchor="middle"
                fill="var(--muted)"
                fontFamily="var(--mono)"
              >
                {r.year}
              </text>
            );
          })}
      </svg>
    </div>
  );
}
