import { useEffect, useMemo, useRef, useState } from "react";
import type { Rides, Zones } from "./data";
import { clock, count, dateOf } from "./data";
import type { Engine, Size } from "./engine";
import { framed, isWide } from "./engine";

/** Enough rides to say something about a corner, and how far to look for them, in meters. */
const ENOUGH = 60;
const REACHES = [80, 160, 240, 400, 640, 960, 1600];
const MOST_LINES = 1400;
const HEAD = 29;

interface Found {
  which: number[];
  reach: number;
  /** Rides in each hour from 5 a.m. */
  hours: number[];
  minutes: number;
  places: { name: string; rides: number }[];
}
/** The rides that began near a corner, or ended there. */
function around(r: Rides, zones: Zones, [x, y]: [number, number], out: boolean): Found {
  const [px, py, qx, qy] = out ? [r.ax, r.ay, r.bx, r.by] : [r.bx, r.by, r.ax, r.ay];
  let [which, reach]: [number[], number] = [[], 0];
  for (reach of REACHES) {
    which = [];
    for (let i = 0; i < r.count; i++) if ((px[i] - x) ** 2 + (py[i] - y) ** 2 < reach * reach) which.push(i);
    if (which.length >= ENOUGH) break;
  }
  const hours = new Array<number>(24).fill(0);
  const places = new Map<number, number>();
  for (const i of which) {
    hours[Math.min(23, Math.floor(r.start[i] / 60))]++;
    const zone = zones.at(qx[i], qy[i]);
    if (zone >= 0) places.set(zone, (places.get(zone) ?? 0) + 1);
  }
  return {
    which,
    reach,
    hours,
    minutes: which.map((i) => r.mins[i]).sort((a, b) => a - b)[which.length >> 1] ?? 0,
    places: [...places].sort((a, b) => b[1] - a[1]).slice(0, 6).map(([zone, rides]) => ({ name: zones.names[zone], rides })),
  };
}

/** Any corner of the city on that Friday: when people hailed a cab there, and where they went. */
export function Explore({ engine, r, zones, corner, onCorner, size, sun, day, onStop }: {
  engine: Engine;
  r: Rides;
  zones: Zones;
  corner: [number, number];
  onCorner: (to: [number, number]) => void;
  size: Size;
  sun: { rise: number; set: number };
  day: string;
  onStop: () => void;
}) {
  const [out, setOut] = useState(true);
  const [flat, setFlat] = useState(false);
  const found = useMemo(() => around(r, zones, corner, out), [r, zones, corner, out]);
  const zone = zones.at(...corner);
  const wide = isWide(size);
  const panel = size.h > 540 ? 380 : 300;
  const room = useMemo(() => (wide ? { x: 0, y: 0.06, w: 1 - panel / size.w, h: 0.76 } : { x: 0, y: 0.08, w: 1, h: 0.38 }), [wide, size.w, panel]);
  const at = useRef({ x: corner[0], y: corner[1], reach: 9000 });
  const surface = useRef<HTMLDivElement>(null);
  const pin = useRef<HTMLDivElement>(null);
  const options = useMemo(() => {
    const of = new Map<string, { zone: number; name: string }[]>();
    const seen = new Set<string>();
    zones.names.forEach((name, z) => {
      const borough = zones.boroughs[z];
      if (borough === "EWR" || seen.has(name)) return;
      seen.add(name);
      if (!of.has(borough)) of.set(borough, []);
      of.get(borough)!.push({ zone: z, name });
    });
    return ["Manhattan", "Brooklyn", "Queens", "Bronx", "Staten Island"].map((borough) => ({ borough, list: (of.get(borough) ?? []).sort((a, b) => a.name.localeCompare(b.name)) }));
  }, [zones]);

  const place = () => {
    const a = at.current;
    a.x = Math.max(-8000, Math.min(24000, a.x));
    a.y = Math.max(-20000, Math.min(18500, a.y));
    a.reach = Math.max(500, Math.min(40000, a.reach));
    Object.assign(engine.target, framed(a.x, a.y, a.reach, a.reach, size, room), { head: HEAD, pitch: flat ? 0 : 38, print: 0.42, cabs: 1, share: 1, rest: 0.1, nowCabs: 0, apps: 0, rise: 0, lines: 1 });
  };
  const placer = useRef(place);
  placer.current = place;
  useEffect(() => {
    engine.held = true;
    engine.target.t = 870;
    engine.dark = 870 < sun.rise || 870 > sun.set;
    engine.scene.head += Math.round((HEAD - engine.scene.head) / 360) * 360;
    return () => {
      engine.held = false;
      engine.setPicks(null);
      engine.setLines([]);
      engine.target.lines = 0;
    };
  }, [engine, sun]);
  useEffect(() => placer.current(), [engine, room, flat]);
  useEffect(() => {
    // A corner picked by name or by a link can be out of sight.
    const p = engine.project(...corner);
    const inside = p.visible && p.x > size.w * 0.04 && p.x < size.w * (room.w - 0.04) && p.y > size.h * 0.08 && p.y < size.h * (room.y + room.h);
    if (inside && Math.abs(engine.scene.span - engine.target.span) < 400) return;
    [at.current.x, at.current.y] = corner;
    placer.current();
  }, [engine, corner]);
  useEffect(() => {
    const picks = new Uint8Array(r.count);
    for (const i of found.which) picks[i] = 1;
    engine.setPicks(picks);
    const every = Math.max(1, found.which.length / MOST_LINES);
    engine.setLines(Array.from({ length: Math.floor(found.which.length / every) }, (_, k) => found.which[Math.floor(k * every)]));
  }, [engine, r, found]);
  useEffect(() => {
    let raf = 0;
    const step = () => {
      raf = requestAnimationFrame(step);
      const p = engine.project(...corner);
      if (!pin.current) return;
      pin.current.style.opacity = p.visible ? "1" : "0";
      pin.current.style.transform = `translate(${p.x}px, ${p.y}px)`;
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [engine, corner]);

  /** Closer or farther, holding on to the spot under the pointer. */
  const zoom = (by: number, px?: number, py?: number) => {
    const a = at.current;
    const was = a.reach;
    a.reach = Math.max(500, Math.min(40000, a.reach * Math.exp(-by)));
    const spot = px === undefined ? null : engine.ground(px, py!);
    if (spot && Math.hypot(spot[0] - a.x, spot[1] - a.y) < was * 2) {
      a.x = spot[0] + (a.x - spot[0]) * (a.reach / was);
      a.y = spot[1] + (a.y - spot[1]) * (a.reach / was);
    }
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
      zoomer.current(-e.deltaY * 0.0016, e.clientX, e.clientY);
    };
    el.addEventListener("wheel", wheel, { passive: false });
    return () => el.removeEventListener("wheel", wheel);
  }, []);
  const pan = (dx: number, dy: number) => {
    const { scene } = engine;
    const meters = scene.span / size.h;
    const a = (scene.head * Math.PI) / 180;
    const [right, up] = [-dx * meters, (dy * meters) / Math.cos((scene.pitch * Math.PI) / 180)];
    at.current.x += right * Math.cos(a) + up * Math.sin(a);
    at.current.y += up * Math.cos(a) - right * Math.sin(a);
    place();
  };
  const touches = useRef(new Map<number, { x: number; y: number }>());
  const dragged = useRef(0);
  const most = Math.max(...found.hours);
  const busiest = found.hours.indexOf(most);
  const walk = Math.max(1, Math.round(found.reach / 80));

  return (
    <div className="explore">
      <div
        ref={surface}
        className="surface"
        role="application"
        aria-label="The city. Arrow keys move it, plus and minus zoom, Enter picks the spot in the middle."
        tabIndex={0}
        onPointerDown={(e) => {
          e.currentTarget.setPointerCapture(e.pointerId);
          if (!touches.current.size) dragged.current = 0;
          touches.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
        }}
        onPointerMove={(e) => {
          const was = touches.current.get(e.pointerId);
          if (!was) return;
          const other = [...touches.current].find(([id]) => id !== e.pointerId)?.[1];
          dragged.current += Math.hypot(e.clientX - was.x, e.clientY - was.y);
          if (other) {
            const [d0, d1] = [Math.hypot(was.x - other.x, was.y - other.y), Math.hypot(e.clientX - other.x, e.clientY - other.y)];
            if (d0 > 12 && d1 > 12) zoom(Math.log(d1 / d0) * 1.2, (e.clientX + other.x) / 2, (e.clientY + other.y) / 2);
          } else pan(e.clientX - was.x, e.clientY - was.y);
          touches.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
        }}
        onPointerUp={(e) => {
          touches.current.delete(e.pointerId);
          if (touches.current.size || dragged.current >= 8) return;
          const spot = engine.ground(e.clientX, e.clientY);
          if (spot) onCorner(spot);
        }}
        onPointerCancel={(e) => touches.current.delete(e.pointerId)}
        onKeyDown={(e) => {
          if (e.key === "+" || e.key === "=") zoom(0.3);
          else if (e.key === "-") zoom(-0.3);
          else if (e.key.startsWith("Arrow")) pan(e.key === "ArrowLeft" ? 60 : e.key === "ArrowRight" ? -60 : 0, e.key === "ArrowUp" ? 60 : e.key === "ArrowDown" ? -60 : 0);
          else if (e.key === "Enter") onCorner([at.current.x, at.current.y]);
          else return;
          e.preventDefault();
        }}
      />
      <div ref={pin} className="pin" aria-hidden="true" />

      <aside>
        <label>
          <span>Neighborhood</span>
          <select
            value={zone < 0 ? "" : zones.names.indexOf(zones.names[zone])}
            onChange={(e) => {
              onStop();
              onCorner(zones.middle(Number(e.target.value)));
            }}
          >
            {zone < 0 && <option value="">Off the map</option>}
            {options.map(({ borough, list }) => (
              <optgroup key={borough} label={borough}>
                {list.map((o) => (
                  <option key={o.zone} value={o.zone}>
                    {o.name}
                  </option>
                ))}
              </optgroup>
            ))}
          </select>
        </label>
        <div className="ways" role="group" aria-label="Which rides">
          <button aria-pressed={out} onClick={() => setOut(true)}>
            From here
          </button>
          <button aria-pressed={!out} onClick={() => setOut(false)}>
            To here
          </button>
        </div>
        <div aria-live="polite">
          {found.which.length ? (
            <>
              <p className="many">
                <strong>{count(found.which.length)}</strong> rides {out ? "began" : "ended"} within a {walk}-minute walk of the pin on {dateOf(day).replace(/, \d+$/, "")}.
              </p>
              <figure>
                <div className="by-hour" aria-hidden="true">
                  {found.hours.map((n, h) => (
                    <i key={h} className={h === busiest ? "most" : undefined} style={{ height: `${Math.max(2, (n / most) * 100)}%` }} />
                  ))}
                </div>
                <figcaption>
                  Busiest from {clock(busiest * 60).replace(":00", "")} to {clock(busiest * 60 + 60).replace(":00", "")}
                </figcaption>
              </figure>
              <h3>{out ? "Where they went" : "Where they came from"}</h3>
              <ol className="places">
                {found.places.map((p) => (
                  <li key={p.name} style={{ "--part": `${(p.rides / found.places[0].rides) * 100}%` } as React.CSSProperties}>
                    <span>{p.name}</span> <b>{count(p.rides)}</b>
                  </li>
                ))}
              </ol>
              <p className="typical">
                Half of the rides took {found.minutes < 90 ? `${Math.round(found.minutes)} minutes` : "over an hour and a half"} or less.
              </p>
            </>
          ) : (
            <p className="many">No cab stopped within a mile of here all day.</p>
          )}
        </div>
        <p className="hint">{wide ? "Click anywhere to move the pin. Drag to move, scroll to zoom." : "Tap anywhere to move the pin."}</p>
        <div className="zoom">
          <button onClick={() => zoom(0.5)} aria-label="Zoom in">+</button>
          <button onClick={() => zoom(-0.5)} aria-label="Zoom out">−</button>
          <button onClick={() => setFlat(!flat)} aria-label={flat ? "Tilt the city" : "Look straight down"}>{flat ? "3D" : "2D"}</button>
        </div>
      </aside>
    </div>
  );
}
