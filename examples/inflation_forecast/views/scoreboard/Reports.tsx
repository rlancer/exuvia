import { useEffect, useState } from "react";

export interface Miss { month: string; measure: string; who: string; kind: string; forecast: number; actual: number }

const H = 300, LEFT = 46, TOP = 12, BOTTOM = 30;
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

const PHONE = "(max-width: 560px)";
/** Fewer units across on a phone, so that the words stay as large as on the page. */
function usePhone() {
  const [phone, setPhone] = useState(() => matchMedia(PHONE).matches);
  useEffect(() => {
    const query = matchMedia(PHONE), change = () => setPhone(query.matches);
    query.addEventListener("change", change);
    return () => query.removeEventListener("change", change);
  }, []);
  return phone;
}

export function Reports({ misses, who }: { misses: Miss[]; who: string }) {
  const phone = usePhone(), W = phone ? 360 : 820, half = phone ? 6 : 14, every = phone ? 4 : 2;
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
          <circle key={m.month + m.who} className={m.who === who ? "bank picked" : "bank"} cx={x(m.month)} cy={y(m.forecast)} r={(m.who === who ? 5.5 : 3) * (phone ? 0.8 : 1)}>
            <title>{`${m.who}, ${m.month}: ${m.forecast}%`}</title>
          </circle>
        ))}
        {misses.filter(m => m.who === "Kalshi").map(m => (
          <g key={m.month}>
            <line className="actual" x1={x(m.month) - half} x2={x(m.month) + half} y1={y(m.actual)} y2={y(m.actual)} />
            <rect className="kalshi" x={-4.5} y={-4.5} width={9} height={9} transform={`translate(${x(m.month)} ${y(m.forecast)}) rotate(45) scale(${phone ? 0.8 : 1})`}>
              <title>{`Kalshi, ${m.month}: ${m.forecast.toFixed(2)}%. Reported: ${m.actual.toFixed(2)}%`}</title>
            </rect>
          </g>
        ))}
        {months.map((m, i) => (i % every ? null : (
          <text key={m} x={x(m)} y={H - 8} textAnchor="middle">{MONTHS[+m.slice(5) - 1]} {m.slice(2, 4)}</text>
        )))}
      </svg>
      <figcaption>
        <span><i className="k-bank" />{who}</span>
        <span><i className="k-other" />other banks</span>
        <span><i className="k-kalshi" />Kalshi</span>
        <span><i className="k-actual" />first reported</span>
      </figcaption>
    </figure>
  );
}
