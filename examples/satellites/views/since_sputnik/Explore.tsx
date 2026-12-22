import { useEffect, useMemo, useRef, useState } from "react";
import type { Show, Sky } from "./data";
import { DEBRIS, KIND, LEFT, LOST, SATELLITE, UP, count, dateOf, isUp, known, nameOf, picks } from "./data";
import type { Engine, Size } from "./engine";
import { KIND_COLORS, framed } from "./engine";

export const FIRST_SHOWN = "all";
const MOST_FOUND = 40;
const SUN = 55;

/** Everything the sky can be narrowed down to. */
function shows(s: Sky): { group: string; list: Show[] }[] {
  return [
    {
      group: "Kinds",
      list: [
        { key: "all", label: "Everything", test: () => true },
        { key: "satellites", label: "Satellites", test: (i) => s.kind[i] === SATELLITE },
        { key: "working", label: "Satellites that work today", test: (i) => s.working[i] === 1 },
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

/** The whole sky, to turn, zoom and take back in time. */
export function Explore({ engine, s, names, show, onShow, size }: { engine: Engine; s: Sky; names: string[] | null; show: string; onShow: (key: string) => void; size: Size }) {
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
  const [near, setNear] = useState(-1);
  const [find, setFind] = useState("");
  const wide = size.w > 820;
  const middle = useMemo<[number, number]>(() => (wide ? [Math.min(0.42, (size.w - 340) / 2 / size.w), 0.47] : [0.5, 0.27]), [wide, size.w]);
  const whole = useMemo(() => framed(0.62, size, middle, wide ? Math.min(size.w - 340, size.h * 0.86) : undefined), [size, middle, wide]);
  const at = useRef({ lon: 20, lat: 22, zoom: 0 });

  const place = () => {
    const a = at.current;
    a.lat = Math.max(-88, Math.min(88, a.lat));
    a.zoom = Math.max(-2.4, Math.min(2.2, a.zoom));
    // Fewer dots on screen are drawn larger.
    const few = Math.max(1, Math.min(2.2, (9000 / Math.max(40, tally.up || tally.all)) ** 0.22));
    Object.assign(engine.target, { ...whole, lon: a.lon, lat: a.lat, high: whole.high - a.zoom, tilt: 0, head: 0, sun: SUN, dot: (wide ? 3.6 : 3) * few * Math.exp(Math.max(-0.35, a.zoom * 0.16)), gain: 1, rest: shown.key === "all" ? 0.2 : 0.05, earth: 0.9, tracks: 1 });
  };
  const placer = useRef(place);
  placer.current = place;
  useEffect(() => {
    // From wherever the story was, by the short way round.
    for (const key of ["lon", "sun"] as const) engine.scene[key] += Math.round(((key === "lon" ? at.current.lon : SUN) - engine.scene[key]) / 360) * 360;
    engine.target.now = s.today;
    return () => {
      engine.still = false;
    };
  }, [engine, s]);
  useEffect(() => {
    engine.setPicks(on);
    setNear((i) => (i >= 0 && on[i] ? i : -1));
  }, [engine, on]);
  useEffect(() => {
    engine.setTracks(near < 0 ? [] : [{ object: near, color: KIND_COLORS[s.kind[near]], size: 2.2, alpha: 0.9 }]);
  }, [engine, s, near]);
  useEffect(() => placer.current(), [engine, whole, tally, shown]);

  useEffect(() => {
    let raf = 0;
    const step = () => {
      raf = requestAnimationFrame(step);
      if (!ring.current || near < 0) return;
      const p = engine.find(near);
      ring.current.style.opacity = p?.visible ? "1" : "0";
      if (p) ring.current.style.transform = `translate(${p.x}px, ${p.y}px) translate(-50%, -50%)`;
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [engine, near]);

  const pick = (x: number, y: number) => setNear(engine.nearest(x, y, (i) => on[i] > 0, wide ? 16 : 26));
  const zoom = (by: number) => {
    at.current.zoom += by;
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
      zoomer.current(-e.deltaY * 0.0014);
    };
    el.addEventListener("wheel", wheel, { passive: false });
    return () => el.removeEventListener("wheel", wheel);
  }, []);
  const touches = useRef(new Map<number, { x: number; y: number }>());
  const dragged = useRef(0);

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
    // What has come down is shown on a day when it was up.
    if (!isUp(s, i, engine.target.now)) engine.target.now = Math.min(s.today, s.end[i] ? Math.floor((s.start[i] + s.end[i]) / 2) : s.fate[i] === LEFT ? s.start[i] + 1 : s.today);
    // Round to the side it is on.
    const above = engine.above(i, engine.target.now);
    if (above) {
      const turn = above.lon - 24 - at.current.lon;
      at.current.lon += turn - Math.round(turn / 360) * 360;
      at.current.lat = above.lat * 0.5 + 8;
    }
    const km = Math.max(s.firstKm[i], s.latestKm[i]);
    at.current.zoom = Math.max(-2, Math.min(0.4, -Math.log(Math.max(1, km / 4500)) * 0.9));
    place();
    // After the effects of showing everything, which let go of the last one.
    setTimeout(() => setNear(i));
  };

  return (
    <div className="explore">
      <div
        ref={surface}
        className="surface"
        role="application"
        aria-label="The Earth and what goes around it. Arrow keys turn it, plus and minus zoom."
        tabIndex={0}
        onPointerDown={(e) => {
          e.currentTarget.setPointerCapture(e.pointerId);
          if (!touches.current.size) dragged.current = 0;
          touches.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
          // Something on the move is hard to hit.
          engine.still = true;
        }}
        onPointerMove={(e) => {
          const was = touches.current.get(e.pointerId);
          if (!was) return;
          const other = [...touches.current].find(([id]) => id !== e.pointerId)?.[1];
          dragged.current += Math.hypot(e.clientX - was.x, e.clientY - was.y);
          if (other) {
            const [d0, d1] = [Math.hypot(was.x - other.x, was.y - other.y), Math.hypot(e.clientX - other.x, e.clientY - other.y)];
            if (d0 > 12 && d1 > 12) zoom(Math.log(d1 / d0) * 1.4);
          } else {
            const turn = (0.32 * 800) / size.h / Math.exp(Math.max(0, at.current.zoom) * 0.7);
            at.current.lon -= (e.clientX - was.x) * turn;
            at.current.lat += (e.clientY - was.y) * turn;
            place();
          }
          touches.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
        }}
        onPointerUp={(e) => {
          touches.current.delete(e.pointerId);
          if (touches.current.size) return;
          engine.still = false;
          if (dragged.current < 8) pick(e.clientX, e.clientY);
        }}
        onPointerCancel={(e) => {
          touches.current.delete(e.pointerId);
          engine.still = false;
        }}
        onKeyDown={(e) => {
          if (e.key === "+" || e.key === "=") zoom(0.3);
          else if (e.key === "-") zoom(-0.3);
          else if (e.key === "ArrowLeft" || e.key === "ArrowRight") at.current.lon += e.key === "ArrowLeft" ? -12 : 12;
          else if (e.key === "ArrowUp" || e.key === "ArrowDown") at.current.lat += e.key === "ArrowDown" ? -8 : 8;
          else return;
          place();
          e.preventDefault();
        }}
      />
      {near >= 0 && <div ref={ring} className="ring" aria-hidden="true" />}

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
          <b>{count(tally.all)}</b> since 1957, <b>{count(tally.up)}</b> in orbit today
        </p>

        <label>
          Find by name
          <input type="search" value={find} placeholder="Hubble" onChange={(e) => setFind(e.target.value)} />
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
          {near >= 0 ? <Card s={s} i={near} names={names} /> : <p>{wide ? "Click a dot to see what it is. Drag to turn the Earth, scroll to zoom." : "Tap a dot to see what it is. Drag to turn the Earth, pinch to zoom."}</p>}
        </div>
        <div className="zoom">
          <button onClick={() => zoom(0.5)} aria-label="Zoom in">+</button>
          <button onClick={() => zoom(-0.5)} aria-label="Zoom out">−</button>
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
