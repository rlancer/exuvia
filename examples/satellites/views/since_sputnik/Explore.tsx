import { useEffect, useMemo, useRef, useState } from "react";
import type { Show, Sky } from "./data";
import { DEBRIS, INK, KIND, LEFT, LOST, SATELLITE, UP, count, dateOf, heightAt, known, nameOf, picks, trail, xOfYear } from "./data";
import type { Engine } from "./engine";
import { frame } from "./engine";

export const FIRST_SHOWN = "all";
const MOST_FOUND = 40;

/** Everything the chart can be narrowed down to. */
function shows(s: Sky): { group: string; list: Show[] }[] {
  return [
    {
      group: "Kinds",
      list: [
        { key: "all", label: "Everything", test: () => true },
        { key: "up", label: "Still in orbit", test: (i) => s.fate[i] === UP },
        { key: "satellites", label: "Satellites", test: (i) => s.kind[i] === SATELLITE },
        { key: "rockets", label: "Rockets and parts", test: (i) => s.kind[i] !== SATELLITE && s.kind[i] !== DEBRIS },
        { key: "debris", label: "Debris", test: (i) => s.kind[i] === DEBRIS },
      ],
    },
    { group: "Families of satellites", list: s.fleets.map((f, n) => ({ key: `fleet:${f.fleet}`, label: f.fleet, test: (i) => s.fleet[i] === n + 1 })) },
    { group: "Breakups", list: s.breakups.map((b) => ({ key: `breakup:${b.parent_id}`, label: `${known(b.name)}, ${b.broke_up.slice(0, 4)}`, test: (i) => s.event[i] === b.rank })) },
    {
      group: "Countries",
      list: s.countries.flatMap((c, n) => (c.launched ? [{ key: `country:${c.country}`, label: c.country, test: (i: number) => s.country[i] === n && s.kind[i] === SATELLITE }] : [])),
    },
  ];
}

/** The whole chart, to move around in. */
export function Explore({ engine, s, names, show, onShow, size }: { engine: Engine; s: Sky; names: string[] | null; show: string; onShow: (key: string) => void; size: { w: number; h: number } }) {
  const groups = useMemo(() => shows(s), [s]);
  const shown = useMemo(() => groups.flatMap((g) => g.list).find((o) => o.key === show) ?? groups[0].list[0], [groups, show]);
  const on = useMemo(() => picks(s, shown.test), [s, shown]);
  const tally = useMemo(() => {
    const t = { all: 0, up: 0 };
    for (let i = 0; i < s.count; i++)
      if (on[i]) {
        t.all++;
        if (s.fate[i] === UP) t.up++;
      }
    return t;
  }, [s, on]);
  const surface = useRef<HTMLDivElement>(null);
  const ring = useRef<HTMLDivElement>(null);
  const [near, setNear] = useState<{ i: number; x: number } | null>(null);
  const [find, setFind] = useState("");
  const wide = size.w > 820;
  const box = useMemo<[number, number, number, number]>(() => [xOfYear(1957), -0.2, s.now + 0.03, 4.7], [s]);
  const part = useMemo<[number, number, number, number]>(() => (wide ? [0.06, 0.09, 0.73, 0.98] : [0.12, 0.1, 0.98, 0.54]), [wide]);
  const whole = useMemo(() => frame(box, part, size.w / size.h), [box, part, size]);
  const at = useRef({ cx: whole.cx, cy: whole.cy, zoom: 1 });

  const place = () => {
    const a = at.current;
    a.cx = Math.max(box[0], Math.min(box[2], a.zoom === 1 ? whole.cx : a.cx));
    a.cy = Math.max(box[1], Math.min(box[3], a.zoom === 1 ? whole.cy : a.cy));
    // Fewer lines on screen are drawn darker, whether by zooming in or by showing less.
    const few = Math.max(1, (40000 / Math.max(40, tally.all)) ** 0.55);
    Object.assign(engine.target, { ...whole, cx: a.cx, cy: a.cy, dist: whole.dist / a.zoom, turn: 0, lift: 0, now: s.now + 0.01, ink: Math.min(0.75, 0.02 * few * a.zoom ** 0.55), rest: shown.key === "all" ? 0 : 0.002, depth: 0, dots: 0, ring: 0, grid: 1, lines: near ? 1 : 0, fadeFrom: wide ? -2 : 3, fadeTo: wide ? -1 : 2 });
  };
  const placer = useRef(place);
  placer.current = place;
  useEffect(() => {
    engine.setPicks(on);
    setNear(null);
  }, [engine, on]);
  useEffect(() => {
    engine.setLines(near ? [trail(s, near.i, INK[s.kind[near.i]], 4)] : []);
  }, [engine, s, near]);
  useEffect(() => placer.current(), [engine, whole, near, tally]);

  useEffect(() => {
    let raf = 0;
    const step = () => {
      raf = requestAnimationFrame(step);
      if (!ring.current || !near) return;
      const p = engine.project(near.x, heightAt(s, near.i, near.x));
      ring.current.style.transform = `translate(${p.x}px, ${p.y}px) translate(-50%, -50%)`;
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [engine, s, near]);

  const pick = (clientX: number, clientY: number) => {
    const { x, y } = engine.under(clientX, clientY);
    const next = engine.under(clientX + 1, clientY + 1);
    const [px, py] = [next.x - x, y - next.y];
    let best = -1;
    let closest = 24;
    let bestX = x;
    for (let i = 0; i < s.count; i++) {
      if (!on[i]) continue;
      // A line shorter than a fingertip is caught beside its ends as well.
      const to = s.x1[i] || s.now;
      const nx = Math.max(s.x0[i], Math.min(to, x));
      const dx = Math.abs(nx - x) / px;
      if (dx > closest) continue;
      const d = Math.hypot(dx, (heightAt(s, i, nx) - y) / py);
      if (d < closest) {
        closest = d;
        best = i;
        bestX = nx;
      }
    }
    setNear(best < 0 ? null : { i: best, x: bestX });
  };
  const middle: [number, number] = [((part[0] + part[2]) / 2) * size.w, ((part[1] + part[3]) / 2) * size.h];
  const zoom = (by: number, clientX = middle[0], clientY = middle[1]) => {
    const { x, y } = engine.under(clientX, clientY);
    const a = at.current;
    const before = a.zoom;
    a.zoom = Math.max(1, Math.min(120, before * by));
    a.cx = x + (a.cx - x) * (before / a.zoom);
    a.cy = y + (a.cy - y) * (before / a.zoom);
    place();
  };
  // React listens for wheels passively, and this one has to keep the page still.
  const zoomer = useRef(zoom);
  zoomer.current = zoom;
  useEffect(() => {
    const el = surface.current;
    if (!el) return;
    const wheel = (e: WheelEvent) => {
      e.preventDefault();
      zoomer.current(Math.exp(-e.deltaY * 0.0016), e.clientX, e.clientY);
    };
    el.addEventListener("wheel", wheel, { passive: false });
    return () => el.removeEventListener("wheel", wheel);
  }, []);
  const touches = useRef(new Map<number, { x: number; y: number }>());

  const found = useMemo(() => {
    const words = find.trim().toLowerCase().split(/[\s-]+/).filter(Boolean);
    if (!names || words.join("").length < 2) return null;
    // The pieces of one breakup share a name, and one line of the list.
    const out = new Map<string, { i: number; of: number }>();
    let more = 0;
    // Satellites first: a search for Kosmos 1408 is not for a piece of it.
    for (const wanted of [true, false])
      for (let i = 0; i < s.count; i++) {
        if ((s.kind[i] === SATELLITE) !== wanted) continue;
        const name = known(nameOf(names, i));
        const plain = name.toLowerCase();
        if (!words.every((w) => plain.includes(w))) continue;
        const same = out.get(name);
        if (same) same.of++;
        else if (out.size < MOST_FOUND) out.set(name, { i, of: 1 });
        else more++;
      }
    return { list: [...out], more };
  }, [names, s, find]);
  const go = (i: number) => {
    if (!on[i]) onShow("all");
    setFind("");
    const [from, to] = [s.x0[i], s.x1[i] || s.now];
    const x = (from + to) / 2;
    at.current = { cx: x, cy: heightAt(s, i, x), zoom: Math.max(1, Math.min(60, 2.6 / Math.max(0.04, to - from))) };
    // After the effects of showing everything, which let go of the last one.
    setTimeout(() => setNear({ i, x }));
  };

  return (
    <div className="explore">
      <div
        ref={surface}
        className="surface"
        role="application"
        aria-label="The chart. Arrow keys move, plus and minus zoom."
        tabIndex={0}
        onPointerDown={(e) => {
          e.currentTarget.setPointerCapture(e.pointerId);
          touches.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
          if (e.pointerType !== "mouse") pick(e.clientX, e.clientY);
        }}
        onPointerMove={(e) => {
          const was = touches.current.get(e.pointerId);
          if (!was) return pick(e.clientX, e.clientY);
          const other = [...touches.current].find(([id]) => id !== e.pointerId)?.[1];
          if (other) {
            const [d0, d1] = [Math.hypot(was.x - other.x, was.y - other.y), Math.hypot(e.clientX - other.x, e.clientY - other.y)];
            if (d0 > 12 && d1 > 12) zoom(d1 / d0, (e.clientX + other.x) / 2, (e.clientY + other.y) / 2);
          } else {
            const [a, b] = [engine.under(was.x, was.y), engine.under(e.clientX, e.clientY)];
            at.current.cx -= b.x - a.x;
            at.current.cy -= b.y - a.y;
            place();
          }
          touches.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
        }}
        onPointerUp={(e) => touches.current.delete(e.pointerId)}
        onPointerCancel={(e) => touches.current.delete(e.pointerId)}
        onKeyDown={(e) => {
          const step = 0.6 / at.current.zoom;
          if (e.key === "+" || e.key === "=") zoom(1.4);
          else if (e.key === "-") zoom(1 / 1.4);
          else if (e.key === "ArrowLeft" || e.key === "ArrowRight") at.current.cx += e.key === "ArrowLeft" ? -step : step;
          else if (e.key === "ArrowUp" || e.key === "ArrowDown") at.current.cy += e.key === "ArrowDown" ? -step : step;
          else return;
          place();
          e.preventDefault();
        }}
      />
      {near && <div ref={ring} className="ring" aria-hidden="true" />}

      <aside>
        <label>
          Show
          <select value={shown.key} onChange={(e) => onShow(e.target.value)}>
            {groups.map((g) => (
              <optgroup key={g.group} label={g.group}>
                {g.list.map((o) => (
                  <option key={o.key} value={o.key}>
                    {o.label}
                  </option>
                ))}
              </optgroup>
            ))}
          </select>
        </label>
        <p className="shown">
          <b>{count(tally.all)}</b> tracked, <b>{count(tally.up)}</b> still in orbit
        </p>

        <label>
          Find by name
          <input type="search" value={find} placeholder="Hubble, Starlink 1007…" onChange={(e) => setFind(e.target.value)} />
        </label>
        {found && (
          <ul className="found">
            {found.list.map(([name, { i, of }]) => (
              <li key={name}>
                <button onClick={() => go(i)}>
                  {name} <span>{of > 1 ? `one of ${count(of)}` : dateOf(s.launch[i]).slice(-4)}</span>
                </button>
              </li>
            ))}
            {!found.list.length && <li>No object has that name.</li>}
            {found.more > 0 && <li>And {count(found.more)} more. Type more of the name.</li>}
          </ul>
        )}

        <div className="card" aria-live="polite">
          {near ? <Card s={s} i={near.i} names={names} /> : <p>{wide ? "Point at a line to see what it is. Scroll to zoom in, drag to move." : "Tap a line to see what it is. Pinch to zoom, drag to move."}</p>}
        </div>
        <div className="zoom">
          <button onClick={() => zoom(1.8)} aria-label="Zoom in">+</button>
          <button onClick={() => zoom(1 / 1.8)} aria-label="Zoom out">−</button>
        </div>
      </aside>
    </div>
  );
}

function Card({ s, i, names }: { s: Sky; i: number; names: string[] | null }) {
  const [first, latest] = [s.firstKm[i], s.latestKm[i]];
  const km = (v: number) => (v === 65535 ? "over 65,000 km" : `${count(v)} km`);
  const days = s.end[i] - s.start[i];
  return (
    <>
      <h3>{known(nameOf(names, i))}</h3>
      <p>
        {KIND[s.kind[i]]}, {s.countries[s.country[i]].country}
      </p>
      <p>
        Launched {dateOf(s.launch[i])}
        {s.kind[i] === DEBRIS && s.start[i] - s.launch[i] > 30 ? `, broke off ${dateOf(s.start[i])}` : ""}
      </p>
      <p>
        {s.fate[i] === UP ? "Still in orbit" : s.fate[i] === LOST ? "No longer tracked" : s.fate[i] === LEFT ? "Left Earth’s orbit" : `Came down ${dateOf(s.end[i])}, after ${days < 60 ? `${count(days)} ${days === 1 ? "day" : "days"}` : days < 730 ? `${Math.round(days / 30.44)} months` : `${Math.round(days / 365.25)} years`}`}
        {s.fate[i] === UP && s.working[i] ? ", and working" : ""}
      </p>
      {first > 0 && s.fate[i] !== LEFT && (
        <p>
          First recorded at {km(first)}
          {latest > 0 && s.fate[i] === UP ? `, now at ${km(latest)}` : ""}
        </p>
      )}
    </>
  );
}
