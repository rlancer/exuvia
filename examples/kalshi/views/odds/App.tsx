import { useState } from "react";
import { rows, useQuery, useTable } from "exuvia";
import { Calibration, type Group } from "./Calibration";
import { Sharpening, type Score } from "./Sharpening";
import "./styles.css";

interface Span {
  first: string;
  last: string;
  markets: number;
  events: number;
  example: string;
}

const percent = (v: number) => (v > 0 && v < 0.01 ? "<1%" : v < 1 && v > 0.99 ? ">99%" : Math.round(v * 100) + "%");
// Fewer days than this and the rate says little, so the point is drawn hollow.
const FEW = 20;

export default function App() {
  const calibration = useTable("calibration");
  const scores = useTable("scores");
  const span = useQuery(
    "select min(close_time)::date::varchar as first, max(close_time)::date::varchar as last, count(*)::int as markets, count(distinct event)::int as events, arg_max(title, volume) as example from settled_markets",
  );
  const [hours, setHours] = useState(24);
  const [picked, setPicked] = useState(0.2);

  const error = calibration.error || scores.error || span.error;
  if (error) return <p role="alert">{error}</p>;
  if (!calibration.data || !scores.data || !span.data) return <p>Run the project to grade the odds.</p>;

  const all = rows<Group>(calibration.data);
  const horizons = [...new Set(all.map(g => g.hours_left))].sort((a, b) => b - a);
  const shown = horizons.includes(hours) ? hours : horizons[0];
  const groups = all.filter(g => g.hours_left === shown);
  const group = groups.find(g => g.from_price === picked) ?? groups.reduce((a, b) => (b.events > a.events ? b : a), groups[0]);
  if (!group) return <p>No prices to grade yet.</p>;
  const { first, last, markets, events, example } = rows<Span>(span.data)[0];

  return (
    <main>
      <header>
        <h1>
          When the market said {percent(group.avg_price)}, it happened {percent(group.happened)} of the time
        </h1>
        <p>
          {markets.toLocaleString()} settled Kalshi markets on {events.toLocaleString()} events, {first} to {last}. One of them asked: “{example.replace(/\*\*/g, "")}”
        </p>
      </header>

      <div className="switch" role="group" aria-label="Price taken this long before the close">
        {horizons.map(h => (
          <button key={h} aria-pressed={h === shown} onClick={() => setHours(h)}>
            {h} h before
          </button>
        ))}
      </div>

      <Calibration groups={groups} picked={group.from_price} onPick={setPicked} few={FEW} percent={percent} />
      <p>
        On the dashed line, prices are exactly right. Each bar is the 90% range for that rate. Hollow points rest on
        fewer than {FEW} events.
      </p>

      <h2>The odds sharpen as the close nears</h2>
      <Sharpening scores={rows<Score>(scores.data)} />
      <p>Brier score of the price at each hour. Lower is better, and 0 is perfect.</p>

      <details>
        <summary>Every price group, {shown} h before the close</summary>
        <div className="table">
          <table>
            <thead>
              <tr><th>Price</th><th>Average price</th><th>Happened</th><th>90% range</th><th>Markets</th><th>Events</th></tr>
            </thead>
            <tbody>
              {groups.map(g => (
                <tr key={g.from_price}>
                  <th>{Math.round(g.from_price * 100)}–{Math.round(g.to_price * 100)}¢</th>
                  <td>{percent(g.avg_price)}</td>
                  <td>{percent(g.happened)}</td>
                  <td>{percent(g.low)}–{percent(g.high)}</td>
                  <td>{g.markets.toLocaleString()}</td>
                  <td>{g.events.toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </main>
  );
}
