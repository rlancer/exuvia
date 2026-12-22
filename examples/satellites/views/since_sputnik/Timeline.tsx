import { useEffect, useMemo, useRef, type MutableRefObject } from "react";
import type { Sky } from "./data";
import { count, dateOf, dayOf, yearOf } from "./data";

export interface Stop {
  chapter: string;
  day: number;
  title: string;
}
/** How many were in orbit, all along the foot of the page: the part behind the playhead is lit. */
export function Timeline({ s, move, stops, on, onStop, onDay, playing, onPlay }: {
  s: Sky;
  /** Set to what moves the playhead, for the engine to call on every frame. */
  move: MutableRefObject<((day: number) => void) | null>;
  stops: Stop[];
  on: string;
  onStop: (chapter: string) => void;
  /** Given while exploring: the day can be dragged. */
  onDay?: (day: number) => void;
  playing?: boolean;
  onPlay?: () => void;
}) {
  const from = s.start[0];
  const place = (day: number) => ((day - from) / (s.today - from)) * 100;
  const areas = useMemo(() => {
    const most = s.inOrbit[s.today] * 1.04;
    const days: number[] = [];
    for (let d = from; d < s.today; d += 30) days.push(d);
    days.push(s.today);
    const below = new Float64Array(days.length);
    // Rockets and parts are one color.
    return [["satellites", [0]], ["rockets", [1, 2]], ["debris", [3]]].map(([name, kinds]) => {
      const foot = days.map((d, n) => `${place(d).toFixed(2)},${(100 - (below[n] / most) * 100).toFixed(2)}`).reverse();
      for (const kind of kinds as number[]) days.forEach((d, n) => (below[n] += s.byKind[kind][d]));
      const top = days.map((d, n) => `${place(d).toFixed(2)},${(100 - (below[n] / most) * 100).toFixed(2)}`);
      return { name: name as string, d: `M${top.join("L")}L${foot.join("L")}Z` };
    });
  }, [s]);
  const root = useRef<HTMLDivElement>(null);
  const year = useRef<HTMLElement>(null);
  const up = useRef<HTMLElement>(null);
  const head = useRef<HTMLDivElement>(null);
  const lit = useRef<SVGRectElement>(null);
  const range = useRef<HTMLInputElement>(null);
  useEffect(() => {
    let shown = NaN;
    move.current = (now) => {
      // A birthday can be long before the first of them.
      const day = Math.min(s.today, Math.round(now));
      if (day === shown) return;
      shown = day;
      const x = Math.max(0, place(day));
      const n = s.inOrbit[day] ?? 0;
      year.current!.textContent = String(yearOf(day));
      up.current!.textContent = count(n);
      head.current!.style.left = `${x}%`;
      lit.current!.setAttribute("width", String(x));
      if (range.current) {
        range.current.value = String(day);
        range.current.setAttribute("aria-valuetext", `${dateOf(day)}: ${count(n)} objects in orbit`);
      }
    };
    return () => {
      move.current = null;
    };
  }, [s, !!onDay]);
  return (
    <div ref={root} className={`timeline${onDay ? " live" : ""}`}>
      {onPlay && (
        <button className="play" onClick={onPlay} aria-label={playing ? "Pause" : "Play from here"}>
          <svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true">
            <path d={playing ? "M4 3h4v14H4zM12 3h4v14h-4z" : "M5 2l13 8-13 8z"} fill="currentColor" />
          </svg>
        </button>
      )}
      <p className="readout">
        <strong ref={year}>1957</strong>
        <span>
          <b ref={up}>0</b> in orbit
        </span>
      </p>
      <div className="history">
        <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
          <clipPath id="lit">
            <rect ref={lit} x="0" y="0" width="0" height="100" />
          </clipPath>
          <g className="dim">
            {areas.map((a) => (
              <path key={a.name} className={a.name} d={a.d} />
            ))}
          </g>
          <g clipPath="url(#lit)">
            {areas.map((a) => (
              <path key={a.name} className={a.name} d={a.d} />
            ))}
          </g>
        </svg>
        <div ref={head} className="head" />
        {[1960, 1970, 1980, 1990, 2000, 2010, 2020].map((y) => (
          <span key={y} className="decade" style={{ left: `${place(dayOf(`${y}-01-01`))}%` }} aria-hidden="true">
            {y}
          </span>
        ))}
        {onDay ? (
          <input ref={range} type="range" min={from} max={s.today} step={1} defaultValue={s.today} aria-label="Day" onChange={(e) => onDay(Number(e.target.value))} />
        ) : (
          stops.map((stop) => (
            <button key={stop.chapter} className="stop" style={{ left: `${place(stop.day)}%` }} aria-current={on === stop.chapter} aria-label={`${yearOf(stop.day)}: ${stop.title}`} onClick={() => onStop(stop.chapter)}>
              <span>{stop.title}</span>
            </button>
          ))
        )}
      </div>
    </div>
  );
}
