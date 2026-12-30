import { useState, type CSSProperties } from "react";
import { rows, useAgentContext, useTable } from "exuvia";
import { Clay } from "./Clay";
import "./styles.css";

type Sale = { month: string; region: string; revenue: number };

const REGIONS = ["Everywhere", "North", "East", "South", "West"];
const dollars = (n: number) => "$" + Math.round(n).toLocaleString("en-US");
const month = (m: string) => new Date(m + "T00:00").toLocaleString("en-US", { month: "short" });

export default function App() {
  const [region, setRegion] = useState("Everywhere");
  useAgentContext({ region });

  const sales = rows<Sale>(useTable("monthly_sales").data).filter((s) => region === "Everywhere" || s.region === region);
  const months = [...new Set(sales.map((s) => s.month))].map((m) => ({
    month: m,
    revenue: sales.filter((s) => s.month === m).reduce((sum, s) => sum + s.revenue, 0),
  }));
  const top = Math.max(1, ...months.map((m) => m.revenue));
  const first = months[0];
  const last = months.at(-1);

  return (
    <div className="page">
      <main>
        <p className="shop">Homeware</p>
        <nav>
          {REGIONS.map((r) => (
            <button key={r} aria-pressed={r === region} onClick={() => setRegion(r)}>{r}</button>
          ))}
        </nav>
        {first && last && (
          <header>
            <h1>{dollars(last.revenue)}</h1>
            <p>in {month(last.month)}, from {dollars(first.revenue)} in {month(first.month)}</p>
          </header>
        )}
        <section>
          {months.map((m) => (
            <div key={m.month} className="month">
              <span className="bar" style={{ "--share": m.revenue / top } as CSSProperties} />
              <span className="name">{month(m.month)}</span>
            </div>
          ))}
        </section>
      </main>
      <Clay />
    </div>
  );
}
