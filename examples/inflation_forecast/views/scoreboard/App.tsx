import { useState } from "react";
import { rows, useTable } from "exuvia";
import { Reports, type Miss } from "./Reports";
import { Film, IN_WORKBENCH, Site, SOURCE, WORKBENCH } from "./Exuvia";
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
  const closer = banks.filter(b => b.against_kalshi < 0).length;
  const widest = Math.max(...banks.map(b => Math.abs(b.against_kalshi)));

  return (
    <main>
      <Site />
      <header>
        <h1>{best.against_kalshi < 0 ? `${best.who} comes first. Is it skill?` : "No bank was closer than Kalshi"}</h1>
        <p>
          Before each US inflation report, banks publish a forecast and traders on Kalshi, a prediction market, bet on the
          number. Over {Number(kalshi.reports)} reports, {closer} of {banks.length} banks were closer than Kalshi on{" "}
          {NAMES[measure].toLowerCase()} inflation. Draw the reports again at random, and {best.who} comes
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
          <h2>Average miss, against Kalshi’s</h2>
          <p className="sides"><span>closer</span><span>further off</span><span>first</span></p>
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

      <footer>
        <h2>How it is scored</h2>
        <p>
          Every number is the change in prices over one month, seasonally adjusted, against the figure as first reported.
          Kalshi’s forecast is worked out from its markets’ prices at 8pm New York time the evening before. A bank is
          compared with Kalshi only on the reports it forecast. Core inflation leaves out food and energy.
        </p>
        <p>
          Twenty or so reports are too few to prove that anyone is better: no bank’s lead here is larger than chance could
          explain. The banks’ forecasts are as printed in MNI’s previews, and the ranking leaves out banks that
          gave a single decimal or missed too many reports. This is not investment
          advice, and neither Kalshi nor any bank had a part in it.
        </p>
        <h2 id="made">How it was made</h2>
        <Film id="tdXf_jkmRy0" title="Watch the film" length="2:10" />
        <p>
          It is an exuvia project of ten small Python and SQL files. They read the banks’ forecasts and Kalshi’s public prices, turn the odds into
          one number (<b>kalshi_number.py</b>), score everyone on the same reports (<b>ranking.sql</b>) and draw the reports again 6,000 times
          (<b>draws.py</b>). The page is published as static files, with no server.
        </p>
        <p className="links">
          {!IN_WORKBENCH && <a href={WORKBENCH}>Open the workbench</a>}
          <a href="https://exuvia.run/docs/data-sources/">Connect your own data</a>
          <a href="https://exuvia.run/docs/nodes/">Write a step in Python or SQL</a>
          <a href="https://exuvia.run/docs/deploy-free/">Publish one like it</a>
          <a href={SOURCE}>Read the source</a>
          <a href="https://kalshi.com">Kalshi</a>
          <a href="https://www.bls.gov/cpi/">The inflation report</a>
        </p>
      </footer>
    </main>
  );
}
