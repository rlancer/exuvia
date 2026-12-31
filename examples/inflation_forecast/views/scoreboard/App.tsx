import { useState } from "react";
import { rows, useTable } from "exuvia";
import { Reports, type Miss } from "./Reports";
import "./styles.css";

type Measure = "core" | "headline";
interface Rank { measure: Measure; who: string; kind: string; reports: number; miss: number; against_kalshi: number; closer: number; further: number }
interface Draw { measure: Measure; bank: string; first: number }

const NAMES: Record<Measure, string> = { core: "Core", headline: "Headline" };
const signed = (v: number) => (Math.abs(v) < 0.0005 ? "tie" : `${v < 0 ? "−" : "+"}${Math.abs(v).toFixed(3)}`);

export default function App() {
  const ranking = useTable("ranking"), misses = useTable("misses"), draws = useTable("draws");
  const [measure, setMeasure] = useState<Measure>("core");
  const [picked, setPicked] = useState<string | null>(null);

  const error = ranking.error || misses.error || draws.error;
  if (error) return <p role="alert">{error}</p>;
  if (!ranking.data || !misses.data || !draws.data) return <p>Run the project to score the forecasts.</p>;

  // The banks whose lead was tested are the ones shown: the rest are missing too often, or give a single decimal.
  const luck = rows<Draw>(draws.data).filter(d => d.measure === measure);
  const first = new Map(luck.map(d => [d.bank, d.first]));
  const all = rows<Rank>(ranking.data).filter(r => r.measure === measure);
  const banks = all.filter(r => first.has(r.who)).sort((a, b) => a.against_kalshi - b.against_kalshi);
  const kalshi = all.find(r => r.who === "Kalshi");
  if (!banks.length || !kalshi) return <p>No forecasts to score yet.</p>;
  const best = banks[0], who = picked && first.has(picked) ? picked : best.who;
  const widest = Math.max(...banks.map(b => Math.abs(b.against_kalshi)));

  return (
    <main>
      <header>
        <h1>{best.against_kalshi < 0 ? `${best.who} comes first. Is it skill?` : "No bank was closer than Kalshi"}</h1>
        <p>
          {NAMES[measure]} inflation over {Number(kalshi.reports)} reports. Draw them again at random, and {best.who} comes
          first {Math.round((first.get(best.who) ?? 0) * 100)}% of the time.
        </p>
      </header>

      <div className="switch" role="group" aria-label="Which inflation">
        {(["core", "headline"] as const).map(m => (
          <button key={m} aria-pressed={m === measure} onClick={() => setMeasure(m)}>{NAMES[m]}</button>
        ))}
      </div>

      <div className="boards">
        <section className="ranking" aria-label="Average miss against Kalshi's">
          <p className="sides"><span>closer than Kalshi</span><span>further off</span></p>
          {banks.map(b => (
            <button key={b.who} className="row" aria-pressed={b.who === who} onClick={() => setPicked(b.who)}
              title={`${b.who}: closer ${b.closer} times, further off ${b.further}, on ${b.reports} reports`}>
              <span className="name">{b.who}</span>
              <span className="track">
                <i className={b.against_kalshi < 0 ? "good" : "bad"}
                  style={{ [b.against_kalshi < 0 ? "right" : "left"]: "50%", width: `${(Math.abs(b.against_kalshi) / widest) * 50}%` }} />
              </span>
              <span className="value">{signed(b.against_kalshi)}</span>
              <span className="luck">{Math.round((first.get(b.who) ?? 0) * 100)}%</span>
            </button>
          ))}
          <p className="note">
            Difference in average miss, in percentage points, on the same reports. The last column is how often the bank
            comes first when the reports are drawn again.
          </p>
        </section>

        <section>
          <h2>Every report: {who}, Kalshi and what happened</h2>
          <Reports misses={rows<Miss>(misses.data).filter(m => m.measure === measure)} who={who} />
        </section>
      </div>
    </main>
  );
}
