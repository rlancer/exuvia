import { useEffect, useMemo, useRef, useState } from "react";
import type { Archive } from "./data";
import { chance, count, dateOf, lastBy, meetings, outcome, ratingAfter, ratingBefore, scoreText, teamFacts, teamLine, yOf } from "./data";
import type { Engine } from "./engine";
import { frame } from "./engine";
import { Facts, Plate } from "./parts";

const MOST = 4;
/** The whole field, with up to four teams on it. */
export function Explore({ engine, r, teams, names, onTeams, size }: { engine: Engine; r: Archive; teams: string[]; names: string[]; onTeams: (t: string[]) => void; size: { w: number; h: number } }) {
  const ids = useMemo(() => teams.map((t) => r.index.get(t)!), [r, teams]);
  const surface = useRef<HTMLDivElement>(null);
  const plates = useRef<HTMLDivElement>(null);
  const ring = useRef<HTMLDivElement>(null);
  const [near, setNear] = useState<{ match: number; team: number } | null>(null);
  const wide = size.w > 820;
  const whole = useMemo(() => frame(r.field, wide ? [0.02, 0.1, 0.72, 0.96] : [0.03, 0.2, 0.97, 0.52], size.w / size.h), [r, size, wide]);
  const at = useRef({ cx: whole.cx, zoom: 1 });

  const place = () => {
    const dist = whole.dist / at.current.zoom;
    const reach = (r.field[2] / 2) / at.current.zoom;
    at.current.cx = Math.max(reach * 0.9, Math.min(r.field[2] - reach * 0.9, at.current.cx));
    // Zoomed in, the shot follows the teams up and down the field.
    let [low, high] = [Infinity, -Infinity];
    for (const id of ids) {
      const list = r.matchesOf[id];
      for (let k = lastBy(r, id, at.current.cx - reach); k <= lastBy(r, id, at.current.cx + reach); k++) {
        const y = yOf(ratingAfter(r, list[k], id));
        low = Math.min(low, y);
        high = Math.max(high, y);
      }
    }
    const follow = Math.min(1, (at.current.zoom - 1) / 1.5);
    const cy = Number.isFinite(low) ? whole.cy + ((low + high) / 2 - whole.cy) * follow : whole.cy;
    Object.assign(engine.target, { ...whole, cx: at.current.cx, cy, dist, tilt: 0, yaw: 0, now: r.end + 0.3, grid: 0, chalk: 0.4, dots: 0.32, drop: 0, lines: 1, arcs: 0 });
  };
  useEffect(() => {
    engine.setLines([...teams].reverse().map((t) => teamLine(r, t, 4)));
    place();
    setNear(null);
  }, [engine, r, ids, whole]);

  // Names at the ends of the lines, and the ring round the match in question.
  useEffect(() => {
    let raf = 0;
    const step = () => {
      raf = requestAnimationFrame(step);
      const edge = Math.min(r.end, engine.timeAt(size.w * (wide ? 0.7 : 0.94)));
      // A line that runs on past the edge has its name inside it.
      const inward = !wide || edge < r.end;
      const taken: number[] = [];
      ids.forEach((id, n) => {
        const el = plates.current?.children[n] as HTMLElement | undefined;
        if (!el) return;
        const i = r.matchesOf[id][lastBy(r, id, edge)];
        const p = engine.project(Math.min(edge, r.x[i]), yOf(ratingAfter(r, i, id)));
        let y = p.y;
        for (let tries = 0; tries < 4 && taken.some((t) => Math.abs(t - y) < 28); tries++) y = Math.max(...taken.filter((t) => Math.abs(t - y) < 28)) + 28;
        taken.push(y);
        el.style.opacity = p.visible ? "1" : "0";
        el.style.transform = `translate(${p.x + (inward ? -4 : 10)}px, ${y}px) translate(${inward ? "-100%" : "0"}, -50%)`;
      });
      if (ring.current && near) {
        const p = engine.project(r.x[near.match], yOf(ratingAfter(r, near.match, near.team)));
        ring.current.style.transform = `translate(${p.x}px, ${p.y}px) translate(-50%, -50%)`;
      }
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [engine, r, ids, near, size, wide]);

  const pick = (clientX: number, clientY: number) => {
    const x = engine.timeAt(clientX);
    let best: typeof near = null;
    let closest = 60;
    for (const id of ids) {
      const list = r.matchesOf[id];
      const k = lastBy(r, id, x);
      for (let j = Math.max(0, k - 40); j <= Math.min(list.length - 1, k + 40); j++) {
        const p = engine.project(r.x[list[j]], yOf(ratingAfter(r, list[j], id)));
        const d = Math.hypot(p.x - clientX, p.y - clientY);
        if (d < closest) {
          closest = d;
          best = { match: list[j], team: id };
        }
      }
    }
    setNear(best);
  };
  const zoom = (by: number, clientX = size.w * (wide ? 0.37 : 0.5)) => {
    const x = engine.timeAt(clientX);
    const before = at.current.zoom;
    at.current.zoom = Math.max(1, Math.min(24, before * by));
    at.current.cx = x + (at.current.cx - x) * (before / at.current.zoom);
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
      if (Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
        at.current.cx += (e.deltaX / size.w) * 8 / at.current.zoom;
        zoomer.current(1);
      } else zoomer.current(Math.exp(-e.deltaY * 0.0016), e.clientX);
    };
    el.addEventListener("wheel", wheel, { passive: false });
    return () => el.removeEventListener("wheel", wheel);
  }, [size]);

  const touches = useRef(new Map<number, { x: number; y: number }>());
  const facts = useMemo(() => teamFacts(r, teams[0]), [r, teams]);
  const pair = useMemo(() => {
    if (ids.length < 2) return null;
    const played = meetings(r, ids[0], ids[1]);
    const tally = [0, 0, 0];
    for (const i of played) tally[1 - outcome(r, i, ids[0])]++;
    const [a, b] = ids.slice(0, 2).map((id) => ratingAfter(r, r.matchesOf[id][r.matchesOf[id].length - 1], id));
    return { played, tally, share: chance(a - b) };
  }, [r, ids]);

  return (
    <div className="explore">
      <div
        ref={surface}
        className="surface"
        role="application"
        aria-label="The ratings through time. Arrow keys move, plus and minus zoom."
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
            const [d0, d1] = [Math.abs(was.x - other.x), Math.abs(e.clientX - other.x)];
            if (d0 > 12 && d1 > 12) zoom(d1 / d0, (e.clientX + other.x) / 2);
          } else {
            at.current.cx -= engine.timeAt(e.clientX) - engine.timeAt(was.x);
            place();
          }
          touches.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
        }}
        onPointerUp={(e) => touches.current.delete(e.pointerId)}
        onPointerCancel={(e) => touches.current.delete(e.pointerId)}
        onKeyDown={(e) => {
          if (e.key === "+" || e.key === "=") zoom(1.4);
          else if (e.key === "-") zoom(1 / 1.4);
          else if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
            at.current.cx += (e.key === "ArrowLeft" ? -1 : 1) / at.current.zoom;
            place();
          } else return;
          e.preventDefault();
        }}
      />
      <div ref={plates} className="ends" aria-hidden="true">
        {teams.map((t) => (
          <Plate key={t} team={t} />
        ))}
      </div>
      {near && <div ref={ring} className="ring" aria-hidden="true" />}

      <aside>
        <div className="chosen">
          {teams.map((t) => (
            <button key={t} className="chip" onClick={() => onTeams(teams.filter((o) => o !== t))} disabled={teams.length === 1} aria-label={`Remove ${t}`}>
              <Plate team={t} />
              {teams.length > 1 && <span aria-hidden="true">×</span>}
            </button>
          ))}
          {teams.length < MOST && (
            <select aria-label="Add a team" value="" onChange={(e) => e.target.value && onTeams([...teams, e.target.value])}>
              <option value="">Add a team</option>
              {names.filter((n) => !teams.includes(n)).map((n) => (
                <option key={n}>{n}</option>
              ))}
            </select>
          )}
        </div>

        <div className="match" aria-live="polite">
          {near ? (
            <>
              <h3>{scoreText(r, near.match)}</h3>
              <p>
                {dateOf(r.day[near.match])}, {r.tournaments[r.tournament[near.match]]}
              </p>
              <p>
                {r.teams[near.team].team} went from {count(Math.round(ratingBefore(r, near.match, near.team)))} to <b>{count(Math.round(ratingAfter(r, near.match, near.team)))}</b>
              </p>
            </>
          ) : (
            <p>{wide ? "Point at a line for the match behind it. Scroll to zoom in, drag to move through time." : "Tap a line for the match behind it. Pinch to zoom, drag to move through time."}</p>
          )}
        </div>

        {pair ? (
          <div className="pair">
            <h3>
              {teams[0]} and {teams[1]}
            </h3>
            {pair.played.length ? (
              <>
                <Tally names={teams} tally={pair.tally} />
                <p>
                  {pair.played.length === 1 ? "Met once" : `Met ${count(pair.played.length)} times`}, last on {dateOf(r.day[pair.played[pair.played.length - 1]])}: {scoreText(r, pair.played[pair.played.length - 1])}.
                </p>
              </>
            ) : (
              <p>They have never met.</p>
            )}
            <p>
              On neutral ground today, the ratings give {teams[pair.share >= 0.5 ? 0 : 1]} <b>{Math.round(Math.max(pair.share, 1 - pair.share) * 100)}%</b> of the points.
            </p>
          </div>
        ) : (
          <Facts r={r} facts={facts} />
        )}
        <div className="zoom">
          <button onClick={() => zoom(1.6)} aria-label="Zoom in">+</button>
          <button onClick={() => zoom(1 / 1.6)} aria-label="Zoom out">−</button>
        </div>
      </aside>
    </div>
  );
}

function Tally({ names, tally }: { names: string[]; tally: number[] }) {
  return (
    <dl className="tally">
      <div>
        <dt>{names[0]}</dt>
        <dd>{tally[0]}</dd>
      </div>
      <div>
        <dt>Drawn</dt>
        <dd>{tally[1]}</dd>
      </div>
      <div>
        <dt>{names[1]}</dt>
        <dd>{tally[2]}</dd>
      </div>
    </dl>
  );
}
