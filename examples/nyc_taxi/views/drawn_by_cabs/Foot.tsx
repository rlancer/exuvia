import { useEffect, useMemo, useRef, type MutableRefObject } from "react";
import type { HourRow, Years } from "./data";
import { DAY, clock, count, monthOf } from "./data";

/** What the foot of the page shows: the rides of the day, or the years since. */
export type Mode = "day" | "years";
/** Moves the playhead: the minute of the day, and the month. */
export type Move = (minute: number, month: number) => void;

const HOURS = [60, 240, 420, 600, 780, 960, 1140, 1320];

/** The day as a bar for every ten minutes, with the meter running; later, the months since 2009. */
export function Foot({ mode, hours, years, sun, move, hidden, onMinute, playing, onPlay }: {
  mode: Mode;
  hours: HourRow[];
  years: Years;
  sun: { rise: number; set: number };
  move: MutableRefObject<Move | null>;
  hidden: boolean;
  /** Given while exploring: the time can be dragged. */
  onMinute?: (minute: number) => void;
  playing?: boolean;
  onPlay?: () => void;
}) {
  const most = useMemo(() => Math.max(...hours.map((h) => h.rides)), [hours]);
  const sums = useMemo(() => {
    let [rides, money] = [0, 0];
    return [{ rides, money }, ...hours.map((h) => ({ rides: (rides += h.rides), money: (money += h.fares) }))];
  }, [hours]);
  const top = useMemo(() => Math.max(...years.apps, ...years.cabs) * 1.05, [years]);
  const x = (month: number) => (month / years.last) * 100;
  const line = (list: number[]) => list.map((v, m) => (v ? `${x(m).toFixed(2)},${(100 - (v / top) * 100).toFixed(2)}` : "")).filter(Boolean);
  const big = useRef<HTMLElement>(null);
  const one = useRef<HTMLSpanElement>(null);
  const two = useRef<HTMLSpanElement>(null);
  const head = useRef<HTMLDivElement>(null);
  const lit = useRef<SVGRectElement>(null);
  const range = useRef<HTMLInputElement>(null);
  useEffect(() => {
    let shown = "";
    move.current = (minute, month) => {
      const m = Math.max(0, Math.min(years.last, Math.round(month)));
      const key = mode === "day" ? minute.toFixed(1) : String(m);
      if (key === shown) return;
      shown = key;
      if (mode === "day") {
        const k = Math.min(hours.length - 1, Math.floor(minute / 10));
        const part = minute / 10 - k;
        const at = (field: "rides" | "money") => sums[k][field] + (sums[k + 1][field] - sums[k][field]) * Math.min(1, part);
        big.current!.textContent = clock(Math.min(minute, DAY - 0.001));
        one.current!.textContent = `${count(at("rides"))} rides`;
        two.current!.textContent = `$${count(at("money"))}`;
        if (range.current) {
          range.current.value = String(Math.round(minute));
          range.current.setAttribute("aria-valuetext", clock(minute));
        }
      } else {
        big.current!.textContent = monthOf(years.months[m]).replace(/^(\w{3})\w*/, "$1");
        one.current!.textContent = `${count(years.cabs[m])} by cab`;
        two.current!.textContent = years.apps[m] ? `${count(years.apps[m])} by app` : "No apps yet";
      }
      const left = mode === "day" ? (minute / DAY) * 100 : x(m);
      head.current!.style.left = `${left}%`;
      lit.current!.setAttribute("width", String(left));
    };
    return () => {
      move.current = null;
    };
  }, [mode, hours, sums, years]);
  return (
    <div className={`foot${hidden ? " hidden-foot" : ""}${onMinute ? " live" : ""}`}>
      {onPlay && (
        <button className="play" onClick={onPlay} aria-label={playing ? "Pause" : "Play the day"}>
          <svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true">
            <path d={playing ? "M4 3h4v14H4zM12 3h4v14h-4z" : "M5 2l13 8-13 8z"} fill="currentColor" />
          </svg>
        </button>
      )}
      <p className={`meter ${mode}`}>
        <strong ref={big} />
        <span ref={one} />
        <span ref={two} className="second" />
      </p>
      <div className="strip">
        <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
          <clipPath id="so-far">
            <rect ref={lit} x="0" y="0" width="0" height="100" />
          </clipPath>
          {["dim", "lit"].map((part) => (
            <g key={part} className={part} clipPath={part === "lit" ? "url(#so-far)" : undefined}>
              {mode === "day" ? (
                <path className="bars" d={hours.map((h) => `M${((h.minute / DAY) * 100).toFixed(3)},100v${((-h.rides / most) * 100).toFixed(2)}h0.52V100z`).join("")} />
              ) : (
                <>
                  <path className="apps" d={`M${line(years.apps).join("L")}`} vectorEffect="non-scaling-stroke" />
                  <path className="cabs" d={`M0,100L${line(years.cabs).join("L")}L100,100Z`} />
                </>
              )}
            </g>
          ))}
        </svg>
        <div ref={head} className="head" />
        {mode === "day"
          ? HOURS.map((m, n) => (
              <span key={m} className={`tick${n % 2 ? " odd" : ""}`} style={{ left: `${(m / DAY) * 100}%` }} aria-hidden="true">
                {clock(m).replace(":00", "")}
              </span>
            ))
          : [2010, 2012, 2014, 2016, 2018, 2020, 2022, 2024, 2026].map((y, n) => (
              <span key={y} className={`tick${n % 2 ? " odd" : ""}`} style={{ left: `${x(years.months.indexOf(`${y}-01`))}%` }} aria-hidden="true">
                {y}
              </span>
            ))}
        {mode === "day" && [sun.rise, sun.set].map((m) => <i key={m} className="sun" style={{ left: `${(m / DAY) * 100}%` }} aria-hidden="true" />)}
        {onMinute && <input ref={range} type="range" min={0} max={DAY} step={1} defaultValue={0} aria-label="Time of day" onChange={(e) => onMinute(Number(e.target.value))} />}
      </div>
    </div>
  );
}
