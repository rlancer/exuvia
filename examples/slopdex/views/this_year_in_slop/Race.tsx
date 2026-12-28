import { useEffect, useMemo, useRef, useState } from "react";
import type { Racer } from "./data";
import { count, monthOf } from "./data";

const LANES = 8;
const WEEK = 7 * 86_400_000;

/** Stars week by week: the eight in front, changing places. It starts when it is first seen. */
export function Race({ racers }: { racers: Racer[] }) {
  const runs = useMemo(() => racers.map((r) => ({ ...r, at: r.totals.split(" ").map(Number) })), [racers]);
  const last = runs[0].at.length - 1;
  const [week, setWeek] = useState(last);
  const [running, setRunning] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!box.current || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const seen = new IntersectionObserver(
      ([e]) => {
        if (!e.isIntersecting) return;
        seen.disconnect();
        setWeek(0);
        setRunning(true);
      },
      { threshold: 0.45 },
    );
    seen.observe(box.current);
    return () => seen.disconnect();
  }, []);
  useEffect(() => {
    if (!running) return;
    if (week >= last) return setRunning(false);
    const next = setTimeout(() => setWeek(week + 1), 190);
    return () => clearTimeout(next);
  }, [running, week, last]);

  const order = runs.map((r, i) => ({ i, n: r.at[week] })).sort((a, b) => b.n - a.n || a.i - b.i);
  const lane = new Map(order.map((o, n) => [o.i, n]));
  const most = Math.max(1, order[0].n);
  const day = new Date(Date.parse(runs[0].first_day) + week * WEEK).toISOString().slice(0, 10);
  return (
    <div className="race" ref={box}>
      <div className="controls">
        <button
          className="button dark"
          onClick={() => {
            if (!running && week >= last) setWeek(0);
            setRunning(!running);
          }}
        >
          {running ? "Pause" : week >= last ? "Run it again" : "Go on"}
        </button>
        <input
          type="range"
          min={0}
          max={last}
          value={week}
          aria-label="Week"
          aria-valuetext={monthOf(day)}
          onChange={(e) => {
            setRunning(false);
            setWeek(Number(e.target.value));
          }}
        />
        <b>{monthOf(day)}</b>
      </div>
      <ol style={{ height: `calc(${LANES} * var(--lane))` }}>
        {runs.map((r, i) => {
          const place = lane.get(i)!;
          const n = r.at[week];
          const on = place < LANES && n > 0;
          return (
            <li key={r.repo} aria-hidden={!on} style={{ transform: `translateY(calc(${Math.min(place, LANES)} * var(--lane)))`, opacity: on ? 1 : 0 }}>
              <span>
                <em>{r.repo}</em> <b>{count(n)}</b>
              </span>
              <i className={r.built ? "built" : "heavy"} style={{ transform: `scaleX(${n / most})` }} />
            </li>
          );
        })}
      </ol>
      <p className="key">
        <span className="built">AI-built</span>
        <span className="heavy">AI-heavy</span>
      </p>
    </div>
  );
}
