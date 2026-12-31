export interface Miss { month: string; measure: string; who: string; kind: string; forecast: number; actual: number }

const W = 820, H = 300, LEFT = 46, TOP = 12, BOTTOM = 30;
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

export function Reports({ misses, who }: { misses: Miss[]; who: string }) {
  const months = [...new Set(misses.map(m => m.month))].sort();
  const values = misses.flatMap(m => [m.forecast, m.actual]);
  const low = Math.floor(Math.min(0, ...values) * 10) / 10, high = Math.ceil(Math.max(...values) * 10) / 10;
  const x = (month: string) => LEFT + ((months.indexOf(month) + 0.5) / months.length) * (W - LEFT);
  const y = (v: number) => TOP + ((high - v) / (high - low)) * (H - TOP - BOTTOM);
  const ticks = Array.from({ length: Math.round((high - low) * 10) + 1 }, (_, i) => low + i / 10);

  return (
    <figure>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`${who}'s forecasts, Kalshi's and the first-reported change for ${months.length} reports`}>
        {ticks.map(t => (
          <g key={t}>
            <line className="grid" x1={LEFT} x2={W} y1={y(t)} y2={y(t)} />
            <text x={LEFT - 8} y={y(t) + 4} textAnchor="end">{t.toFixed(1)}%</text>
          </g>
        ))}
        {misses.filter(m => m.kind === "bank").map(m => (
          <circle key={m.month + m.who} className={m.who === who ? "bank picked" : "bank"} cx={x(m.month)} cy={y(m.forecast)} r={m.who === who ? 5.5 : 3}>
            <title>{`${m.who}, ${m.month}: ${m.forecast}%`}</title>
          </circle>
        ))}
        {misses.filter(m => m.who === "Kalshi").map(m => (
          <g key={m.month}>
            <line className="actual" x1={x(m.month) - 14} x2={x(m.month) + 14} y1={y(m.actual)} y2={y(m.actual)} />
            <rect className="kalshi" x={-4.5} y={-4.5} width={9} height={9} transform={`translate(${x(m.month)} ${y(m.forecast)}) rotate(45)`}>
              <title>{`Kalshi, ${m.month}: ${m.forecast.toFixed(2)}%. Reported: ${m.actual.toFixed(2)}%`}</title>
            </rect>
          </g>
        ))}
        {months.map((m, i) => (i % 2 ? null : (
          <text key={m} x={x(m)} y={H - 8} textAnchor="middle">{MONTHS[+m.slice(5) - 1]} {m.slice(2, 4)}</text>
        )))}
      </svg>
      <figcaption><i className="k-bank" /> {who} <i className="k-other" /> other banks <i className="k-kalshi" /> Kalshi <i className="k-actual" /> first reported</figcaption>
    </figure>
  );
}
