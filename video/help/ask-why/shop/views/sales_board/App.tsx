import { useState, type CSSProperties } from "react";
import { rows, useAgentContext, useTable } from "exuvia";
import "./styles.css";

type Sale = { month: string; region: string; revenue: number };

const REGIONS = ["Everywhere", "North", "East", "South", "West"];
const dollars = (n: number) => "$" + Math.round(n).toLocaleString("en-US");
const month = (m: string) => new Date(m + "T00:00").toLocaleString("en-US", { month: "short" });

export default function App() {
  const [region, setRegion] = useState("Everywhere");
  useAgentContext({ region });

  const sales = useTable("monthly_sales");
  const shown = rows<Sale>(sales.data).filter((s) => region === "Everywhere" || s.region === region);
  const months = [...new Set(shown.map((s) => s.month))].map((m) => ({
    month: m,
    revenue: shown.filter((s) => s.month === m).reduce((sum, s) => sum + s.revenue, 0),
  }));
  const top = Math.max(1, ...months.map((m) => m.revenue));
  const first = months[0];
  const last = months.at(-1);

  if (sales.error) return <p>{sales.error}</p>;
  return (
    <main>
      <nav>
        {REGIONS.map((r) => (
          <button key={r} aria-pressed={r === region} onClick={() => setRegion(r)}>
            {r}
          </button>
        ))}
      </nav>
      {first && last && (
        <header>
          <h1>{dollars(last.revenue)}</h1>
          <p>
            in {month(last.month)}, from {dollars(first.revenue)} in {month(first.month)}
          </p>
        </header>
      )}
      <section>
        {months.map((m) => (
          <div key={m.month} className="month">
            <span className="track">
              <span className="amount">{(m.revenue / 1000).toFixed(1)}k</span>
              <span className="bar" style={{ "--share": m.revenue / top } as CSSProperties} />
            </span>
            <span className="name">{month(m.month)}</span>
          </div>
        ))}
      </section>
    </main>
  );
}
