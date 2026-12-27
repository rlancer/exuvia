import { useEffect, useRef, useState } from "react";
import { rows, useDark, useTable } from "exuvia";
import embed from "vega-embed";
import "./styles.css";

interface Summary {
  strategy: string;
  total_return: number;
  max_drawdown: number;
  sharpe: number | null;
  fills: number;
}

interface Point {
  symbol: string;
  timestamp: string;
  cost_bps: number;
  equity: number;
  drawdown: number;
  strategy: string;
}

const percent = (value: number) => (100 * value).toFixed(1) + "%";

export default function App() {
  const series = useTable("backtest");
  const summary = useTable("performance_summary");
  const [metric, setMetric] = useState("equity");
  const chart = useRef<HTMLDivElement>(null);
  const dark = useDark();
  const colors = dark ? ["#41d6bd", "#ffa771"] : ["#007568", "#bd5117"];
  const points = rows<Point>(series.data);
  const first = points[0];
  const error = series.error || summary.error;

  useEffect(() => {
    if (!chart.current || !series.data || error) return;
    const ink = dark ? "#bfc6cc" : "#525b67";
    const format = metric === "equity" ? ".2f" : ".1%";
    const result = embed(chart.current, {
      $schema: "https://vega.github.io/schema/vega-lite/v6.json",
      width: "container", height: 300,
      data: { values: points },
      mark: { type: "line", strokeWidth: 1.8 },
      encoding: {
        x: {
          field: "timestamp", type: "temporal", scale: { type: "utc" }, title: null,
          axis: { format: "%b %d, %Y", tickCount: 8, labelOverlap: "greedy" },
        },
        y: { field: metric, type: "quantitative", title: null, axis: { format } },
        color: { field: "strategy", type: "nominal", legend: null,
          scale: { domain: ["Trend", "Buy and hold"], range: colors } },
        tooltip: [
          { field: "timestamp", type: "temporal", timeUnit: "utcyearmonthdate", title: "Session" },
          { field: "strategy", type: "nominal", title: "Strategy" },
          { field: metric, type: "quantitative", title: metric === "equity" ? "Growth of $1" : "Drawdown", format },
        ],
      },
      config: {
        background: "transparent", view: { stroke: null },
        axis: { labelColor: ink, domain: false, ticks: false, gridColor: ink, gridOpacity: 0.15 },
      },
    }, { actions: false, renderer: "svg" });
    return () => { result.then(r => r.finalize()); };
  }, [series.data, summary.data, metric, dark, error]); // the chart has a box to be drawn in once both are here

  if (error) return <p role="alert">{error}</p>;
  if (!first || !summary.data) return <p>Run the backtest to compare strategies.</p>;
  return (
    <main>
      <header>
        <div>
          <small>ALPACA · DAILY BARS</small>
          <h1>{first.symbol} / 50-day trend</h1>
          <p>{first.timestamp.slice(0, 10)} – {points[points.length - 1].timestamp.slice(0, 10)} · {first.cost_bps} bps per fill</p>
        </div>
        <div className="switch">
          <button aria-pressed={metric === "equity"} onClick={() => setMetric("equity")}>Growth of $1</button>
          <button aria-pressed={metric === "drawdown"} onClick={() => setMetric("drawdown")}>Drawdown</button>
        </div>
      </header>
      <div className="table">
        <table>
          <thead><tr><th>Strategy</th><th>Net return</th><th>Max drawdown</th><th>Sharpe</th><th>Fills</th></tr></thead>
          <tbody>{rows<Summary>(summary.data).map(s => (
            <tr key={s.strategy}>
              <th><i style={{ background: colors[s.strategy === "Trend" ? 0 : 1] }} />{s.strategy}</th>
              <td>{percent(s.total_return)}</td><td>{percent(s.max_drawdown)}</td>
              <td>{s.sharpe?.toFixed(2) ?? "—"}</td><td>{s.fills}</td>
            </tr>
          ))}</tbody>
        </table>
      </div>
      <div className="chart" ref={chart} />
      <p>Trend holds the asset when the prior close exceeds its 50-day average. Trades fill at the next open. Cash earns zero.</p>
    </main>
  );
}
