import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { rows, useTable } from "exuvia";
import type { CornerRow, CountRow, FridayRow, HourRow, LatestRow, PrintRow, Rides, Years } from "./data";
import { DAY, clock, count, dateOf, monthOf, percent, placeOf, skyline, sunOf, unpackFriday, unpackLatest, unpackZones, yearsOf } from "./data";
import type { Scene, Size } from "./engine";
import { Engine, framed, isWide } from "./engine";
import { Explore } from "./Explore";
import type { Mode, Move } from "./Foot";
import { Foot } from "./Foot";
import { MARK } from "./mark";
import "./styles.css";

type Chapter = "hero" | "streets" | "five" | "rush" | "towers" | "shift" | "night" | "late" | "receipt" | "years" | "now" | "corner" | "made";
const BASE: Scene = { x: 0, y: 0, span: 20000, pitch: 0, head: 0, sx: 0, sy: 0, t: 0, print: 1, cabs: 0, share: 1, rest: 1, nowCabs: 0, apps: 0, rise: 0, window: 60, lines: 0 };
const IN_WORKBENCH = typeof location !== "undefined" && location.protocol === "about:";
const WORKBENCH =
  typeof location !== "undefined" && /^\/demos\/nyc-taxi(\/|$)/.test(location.pathname)
    ? "./workbench/"
    : "https://exuvia.run/demos/nyc-taxi/workbench/";
/** The chapters that have the day along the foot, and those that have the years. */
const DAYTIME: Chapter[] = ["five", "rush", "towers", "shift", "night", "late", "receipt"];
const LATER: Chapter[] = ["years", "now"];

const PENN = placeOf(40.7501, -73.9915);
const MET = placeOf(40.7791, -73.9622);
const GRAND_CENTRAL = placeOf(40.7524, -73.9777);
const BUSES = placeOf(40.7561, -73.9908);
const MEATPACKING = placeOf(40.7399, -74.0059);
const EAST_VILLAGE = placeOf(40.7257, -73.992);
const LAGUARDIA = placeOf(40.7725, -73.873);
const JFK = placeOf(40.6446, -73.7853);
const near = (r: Rides, i: number, [x, y]: [number, number], reach: number) => Math.hypot(r.bx[i] - x, r.by[i] - y) < reach;

const part = (p: number, from: number, to: number) => Math.max(0, Math.min(1, (p - from) / (to - from)));

interface World {
  years: Years;
  oneIn: number;
  sun: { rise: number; set: number };
}
/** What each chapter shows, `p` of the way through it. */
function shot(chapter: Chapter, p: number, size: Size, w: World): Partial<Scene> & { dark: boolean; month?: number } {
  const wide = isWide(size);
  const time = (from: number, to: number, a = 0.06, b = 0.86) => from + (to - from) * part(p, a, b);
  const isDark = (t: number) => t < w.sun.rise || t > w.sun.set;
  const day = (t: number) => ({ t, dark: isDark(t) });
  switch (chapter) {
    case "hero":
      return { ...(wide ? framed(4600, -2100, 21500, 22600, size, size.w < 1200 ? { x: 0.38, y: 0, w: 0.62, h: 1 } : { x: 0.27, y: 0, w: 0.73, h: 1 }) : framed(1000, 600, 9500, 13500, size, { x: 0, y: 0.47, w: 1, h: 0.52 })), head: wide ? 0 : 12, dark: false };
    case "streets":
      return { ...framed(700, 1900, 5600, 5600, size), head: 0, print: 1, dark: false };
    case "five":
      return { ...framed(6200, -3700, 25000, 21000, size), ...day(time(0, 75)), print: 0.62, cabs: 1, rest: 0.16 };
    case "rush":
      return { ...framed(100, 200, 7000, 9600, size), head: 29, pitch: 30, ...day(time(95, 290)), print: 0.34, cabs: 1 };
    case "towers":
      return { ...framed(300, 900, 6600, 5400, size, wide ? { x: 0.4, y: 0.3, w: 0.56, h: 0.5 } : { x: 0, y: 0.16, w: 1, h: 0.34 }), head: 66 - 60 * p, pitch: 64, ...day(time(300, 545)), print: 0.42, rise: 13, window: 60 };
    case "shift":
      return { ...framed(100, 100, 8000, 12600, size), head: 29, pitch: 0, ...day(time(560, 705, 0.05, 0.75)), print: 0.3, cabs: 1 };
    case "night":
      return { ...framed(100, 200, 8200, 9400, size), head: 14, pitch: 44, ...day(time(745, 1010, 0.04, 0.8)), print: 0.5, cabs: 1 };
    case "late":
      return { ...framed(-900, -1500, 5800, 5400, size, wide ? { x: 0.38, y: 0.2, w: 0.6, h: 0.6 } : { x: 0, y: 0.14, w: 1, h: 0.36 }), head: 330 + 60 * p, pitch: 60, ...day(time(1080, 1290)), print: 0.5, rise: 8, window: 60 };
    case "receipt":
      return { ...framed(-300, 0, 13000, 15000, size, wide ? { x: 0.5, y: 0.04, w: 0.48, h: 0.8 } : undefined), head: 29, ...day(time(1330, DAY, 0, 0.5)), print: 0.5, cabs: 1 };
    case "years": {
      const month = w.years.then + (w.years.last - w.years.then) * part(p, 0.08, 0.86);
      const m = Math.round(month);
      return { ...framed(3800, -1500, 21000, 19000, size), head: 10, t: 870, dark: true, print: 0.42, cabs: 1, share: Math.min(1, w.years.cabs[m] / w.years.cabs[w.years.then]) / w.oneIn, apps: w.years.apps[m] / w.years.apps[w.years.last], month };
    }
    case "now":
      return { ...framed(3800, -900, 27000, 25000, size), head: 0, t: 870, dark: true, print: 0.3, nowCabs: 1, apps: 1, month: w.years.last };
    case "corner":
      return { ...framed(400, 700, 9000, 11000, size), head: 29, t: 870, dark: false, print: 0.9 };
    case "made":
      return { ...framed(4600, -900, 21500, 21500, size, { x: 0.3, y: 0, w: 0.7, h: 1 }), dark: false, print: wide ? 0.16 : 0.1 };
  }
}

function Copy({ at, tall = 2.4, children }: { at: Chapter; tall?: number; children: ReactNode }) {
  return (
    <section data-chapter={at} style={{ height: `${tall * 100}vh` }}>
      <div className="copy">{children}</div>
    </section>
  );
}

/** Street signs: names that stay over their spot, or on top of the tower there. */
const SIGNS: { chapters: Chapter[]; text: string; at: [number, number]; top?: boolean }[] = [
  { chapters: ["streets"], text: "Central Park", at: placeOf(40.7815, -73.9665) },
  { chapters: ["streets"], text: "Times Square", at: placeOf(40.758, -73.9855) },
  { chapters: ["streets"], text: "Grand Central", at: placeOf(40.7527, -73.9772) },
  { chapters: ["five"], text: "LaGuardia", at: LAGUARDIA },
  { chapters: ["five"], text: "JFK", at: JFK },
  { chapters: ["towers"], text: "Penn Station", at: PENN, top: true },
  { chapters: ["towers"], text: "The Met", at: MET, top: true },
  { chapters: ["towers"], text: "Bus terminal", at: BUSES, top: true },
  { chapters: ["towers"], text: "LaGuardia", at: placeOf(40.769, -73.8628), top: true },
  { chapters: ["towers"], text: "Grand Central", at: GRAND_CENTRAL, top: true },
  { chapters: ["late"], text: "Meatpacking District", at: MEATPACKING, top: true },
  { chapters: ["late"], text: "East Village", at: EAST_VILLAGE, top: true },
  { chapters: ["now"], text: "Bronx", at: placeOf(40.852, -73.888) },
  { chapters: ["now"], text: "Queens", at: placeOf(40.728, -73.82) },
  { chapters: ["now"], text: "Brooklyn", at: placeOf(40.645, -73.945) },
];

export default function App() {
  const printQ = useTable("city_print");
  const hoursQ = useTable("friday_hours");
  const countsQ = useTable("ride_counts");
  const cornersQ = useTable("busiest_corners");
  const fridayQ = useTable("friday_pack");
  const latestQ = useTable("latest_pack");
  const prints = useMemo(() => (printQ.data ? rows<PrintRow>(printQ.data) : null), [printQ.data]);
  const hours = useMemo(() => (hoursQ.data ? rows<HourRow>(hoursQ.data).map((h) => Object.fromEntries(Object.entries(h).map(([k, v]) => [k, Number(v)])) as unknown as HourRow).sort((a, b) => a.minute - b.minute) : null), [hoursQ.data]);
  const corners = useMemo(() => (cornersQ.data ? rows<CornerRow>(cornersQ.data) : null), [cornersQ.data]);
  const pack = useMemo(() => (fridayQ.data ? rows<FridayRow>(fridayQ.data)[0] : null), [fridayQ.data]);
  const friday = useMemo(() => (pack ? unpackFriday(pack) : null), [pack]);
  const city = useMemo(() => (friday ? skyline(friday) : null), [friday]);
  const latestRow = useMemo(() => (latestQ.data ? rows<LatestRow>(latestQ.data)[0] : null), [latestQ.data]);
  const latest = useMemo(() => (latestRow ? unpackLatest(latestRow) : null), [latestRow]);
  const zones = useMemo(() => (latestRow ? unpackZones(latestRow) : null), [latestRow]);
  const day = pack ? String(pack.friday).slice(0, 10) : "2010-10-15";
  const years = useMemo(() => (countsQ.data ? yearsOf(rows<CountRow>(countsQ.data), day) : null), [countsQ.data, day]);
  const sun = useMemo(() => sunOf(day), [day]);
  const world = useMemo<World | null>(() => (years ? { years, oneIn: latest?.oneIn ?? 4, sun } : null), [years, latest, sun]);
  const facts = useMemo(() => (hours && corners ? factsOf(hours, corners) : null), [hours, corners]);
  const error = printQ.error ?? hoursQ.error ?? countsQ.error ?? cornersQ.error ?? fridayQ.error ?? latestQ.error;

  const canvas = useRef<HTMLCanvasElement>(null);
  const root = useRef<HTMLElement>(null);
  const signsAt = useRef<HTMLDivElement>(null);
  const move = useRef<Move | null>(null);
  const [engine, setEngine] = useState<Engine | null>(null);
  const [noGl, setNoGl] = useState<string | null>(null);
  const [size, setSize] = useState<Size>({ w: innerWidth, h: innerHeight });
  const [chapter, setChapter] = useState<Chapter>("hero");
  const [corner, setCorner] = useState<[number, number] | null>(null);
  const [exploring, setExploring] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [away, setAway] = useState(false);
  const live = useRef({ chapter: "hero" as Chapter, exploring: false, playing: false, month: 0 });
  live.current.exploring = exploring;
  live.current.playing = playing;

  useEffect(() => {
    if (!prints || !world || !canvas.current) return;
    let made: Engine | null = null;
    try {
      const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
      const by = (name: string) => {
        const p = prints.find((row) => row.print === name)!;
        return { url: `data:image/webp;base64,${p.webp}`, west: Number(p.west), north: Number(p.north), wide: Number(p.wide_m), tall: Number(p.tall_m) };
      };
      const { dark, month, ...first } = shot("hero", 0, { w: document.documentElement.clientWidth, h: innerHeight }, world);
      made = new Engine(canvas.current, [by("city"), by("core")], { ...BASE, ...first }, dark, calm);
      setEngine(made);
      const link = /^#at=(-?[\d.]+),(-?[\d.]+)$/.exec(location.hash);
      if (link) {
        setCorner(placeOf(Number(link[1]), Number(link[2])));
        setExploring(true);
      }
    } catch (e) {
      setNoGl(e instanceof Error ? e.message : String(e));
    }
    return () => {
      made?.dispose();
      setEngine(null);
    };
    // The world only changes with the data.
  }, [prints, !!world]);
  useEffect(() => {
    if (engine && friday && city) engine.setFriday(friday, city);
  }, [engine, friday, city]);
  useEffect(() => {
    if (engine && latest) engine.setLatest(latest.rides);
  }, [engine, latest]);

  useEffect(() => {
    const read = () => setSize({ w: document.documentElement.clientWidth, h: innerHeight });
    read();
    addEventListener("resize", read);
    return () => removeEventListener("resize", read);
  }, []);

  // Scrolling picks the shot and the time; the engine does the moving between shots.
  useEffect(() => {
    if (!engine || !world) return;
    const sections = [...document.querySelectorAll<HTMLElement>("[data-chapter]")];
    const copies = sections.flatMap((section) => {
      const el = section.querySelector<HTMLElement>(".copy");
      return el ? [{ el, rest: parseFloat(getComputedStyle(el).top) }] : [];
    });
    let was = scrollY;
    const read = () => {
      if (live.current.exploring) return;
      if (Math.abs(scrollY - was) > 6 || scrollY < 40) {
        setAway(scrollY > was && scrollY >= 40);
        was = scrollY;
      }
      const middle = innerHeight / 2;
      for (const { el, rest } of copies) {
        const { top } = el.getBoundingClientRect();
        const gone = top > rest ? (top - rest) / (innerHeight * 0.3) : (rest - top) / (innerHeight * 0.22);
        el.style.opacity = String(Math.max(0, 1 - gone));
      }
      const on = sections.find((section) => section.getBoundingClientRect().bottom > middle) ?? sections[sections.length - 1];
      const box = on.getBoundingClientRect();
      const name = on.dataset.chapter as Chapter;
      const { dark, month, ...next } = shot(name, part(middle, box.top, box.bottom), size, world);
      engine.held = false;
      engine.dark = dark;
      live.current.month = month ?? world.years.then;
      const { t } = engine.target;
      Object.assign(engine.target, { ...BASE, t }, next);
      if (name !== live.current.chapter) {
        // The short way round.
        engine.scene.head += Math.round((engine.target.head - engine.scene.head) / 360) * 360;
        live.current.chapter = name;
        setChapter(name);
      }
    };
    read();
    addEventListener("scroll", read, { passive: true });
    return () => removeEventListener("scroll", read);
  }, [engine, world, size, exploring]);

  // Whom the chapter on screen is about.
  useEffect(() => {
    if (!engine || !friday || exploring) return;
    if (chapter !== "five") return engine.setPicks(null);
    const picks = new Uint8Array(friday.count);
    for (let i = 0; i < friday.count && friday.start[i] < 150; i++) picks[i] = near(friday, i, LAGUARDIA, 1500) || near(friday, i, JFK, 2000) ? 1 : 0;
    engine.setPicks(picks);
  }, [engine, friday, chapter, exploring]);

  // What changes on every frame is written straight to the page.
  useEffect(() => {
    if (!engine) return;
    let [night, month] = [false, live.current.month];
    root.current?.classList.toggle("night", false);
    engine.onFrame = (_scene, dt) => {
      const now = live.current;
      if (now.exploring && now.playing) {
        engine.target.t = Math.min(DAY, engine.target.t + dt * 12);
        engine.scene.t = engine.target.t;
        engine.dark = engine.scene.t < sun.rise || engine.scene.t > sun.set;
        if (engine.target.t >= DAY) setPlaying(false);
      }
      // The words change color as the night passes over them.
      const over = engine.darkAt(engine.w * 0.2, engine.h * 0.4) > 0.5;
      if (over !== night) root.current?.classList.toggle("night", (night = over));
      month += (now.month - month) * (engine.calm ? 1 : 1 - Math.exp(-dt * 5));
      move.current?.(engine.time, month);
      const els = signsAt.current?.children;
      const taken: { x: number; y: number }[] = [];
      if (els)
        SIGNS.forEach((sign, n) => {
          const el = els[n] as HTMLElement;
          const p = !now.exploring && sign.chapters.includes(now.chapter) ? engine.project(...sign.at, sign.top ? engine.topAt(...sign.at) : 0) : null;
          // The first of two that would cover each other stays.
          const inside = !!p?.visible && p.x > 14 && p.x < engine.w - 10 - sign.text.length * 9 && p.y > 74 && (p.y > 130 || p.x < engine.w - 330);
          const free = inside && !taken.some((q) => Math.abs(q.x - p.x) < 150 && Math.abs(q.y - p.y) < 34);
          if (p && free) taken.push(p);
          el.style.opacity = free ? "1" : "0";
          if (p?.visible) el.style.transform = `translate(${p.x}px, ${p.y}px)`;
        });
    };
    return () => {
      engine.onFrame = null;
    };
  }, [engine, sun]);

  useEffect(() => {
    document.documentElement.style.overflow = exploring ? "hidden" : "";
    return () => {
      document.documentElement.style.overflow = "";
    };
  }, [exploring]);

  const go = useCallback((to: [number, number] | null) => {
    setCorner(to);
    try {
      history.replaceState(null, "", to ? `#at=${(to[1] / 111050 + 40.75).toFixed(4)},${(to[0] / 84333 - 73.98).toFixed(4)}` : location.pathname + location.search);
    } catch {
      /* no address in the workbench's sandbox */
    }
  }, []);
  const open = (to: [number, number] | null) => {
    setPlaying(false);
    setExploring(to !== null);
    go(to);
  };

  if (error) return <p className="failed">{error}</p>;
  const mode: Mode = !exploring && LATER.includes(chapter) ? "years" : "day";
  const f = facts;
  const y = years;
  const then = y ? y.cabs[y.then] : 0;
  const april = y ? y.months.indexOf("2020-04") : 0;
  const passed = y ? y.apps.findIndex((n, m) => n > y.cabs[m]) : 0;
  return (
    <main ref={root} className={`cabs${exploring ? " exploring" : ""}${engine ? " ready" : ""}`} data-at={chapter}>
      <canvas ref={canvas} role="img" aria-label="New York seen from above, drawn by the spots where taxi rides began and ended, with the rides of one day moving through it" />
      <div ref={signsAt} className="signs" aria-hidden="true">
        {SIGNS.map((sign) => (
          <span key={sign.chapters + sign.text}>
            <i>{sign.text}</i>
          </span>
        ))}
      </div>

      <header className={away && !exploring && chapter !== "made" ? "away" : undefined}>
        {IN_WORKBENCH ? <span /> : (
          <div className="site">
            <a className="brand" href="https://exuvia.run/">
              <svg viewBox="0 0 32 32" width="26" height="26" strokeWidth="0.6" strokeLinejoin="round" aria-hidden="true">
                {MARK.map(([d, tone]) => (
                  <path key={d} d={d} fill={tone} stroke={tone} />
                ))}
              </svg>
              <span>exuvia</span>
            </a>
            <div className="leads">
              <a className="project" href={WORKBENCH} title="Inspect the Python, SQL and data behind this view">
                <svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true">
                  <circle cx="3.5" cy="4.5" r="2" />
                  <circle cx="3.5" cy="11.5" r="2" />
                  <circle cx="12.5" cy="8" r="2" />
                  <path d="M5.4 5.2L10.6 7.3M5.4 10.8L10.6 8.7" />
                </svg>
                Workbench
              </a>
              {f && !exploring && (
                <a
                  href="#made"
                  onClick={(e) => {
                    e.preventDefault();
                    document.getElementById("made")?.scrollIntoView();
                  }}
                >
                  How it was made
                </a>
              )}
              <a href="https://exuvia.run/examples/nyc-taxi/">Build your own</a>
            </div>
          </div>
        )}
        {engine && friday && zones && (
          <button className="solid" onClick={() => open(exploring ? null : PENN)}>
            {exploring ? "Back to the story" : "Pick a corner"}
          </button>
        )}
      </header>

      {prints && f && y ? (
        <article aria-hidden={exploring} inert={exploring}>
          <Copy at="hero" tall={1.7}>
            <h1>New York, drawn by its cabs</h1>
            <p>There is no map on this page. Each speck of ink is a spot where somebody got in or out of a yellow cab in {monthOf(day)}. There are {(Number(prints.find((p) => p.print === "city")!.spots) / 1e6).toFixed(1)} million of them.</p>
            <p className="cue">Scroll to start the meter</p>
          </Copy>
          <Copy at="streets" tall={2.2}>
            <h2>Nobody drew these streets</h2>
            <p>The avenues are dark because that is where people hail a cab. Central Park is blank, but for the roads that cut across it.</p>
            <p>The smudge over Midtown is not traffic. Between towers, GPS signals bounce off the glass, and the meters lost track of which street they were on.</p>
          </Copy>
          <Copy at="five" tall={2.6}>
            <h2>Friday, 5 a.m.</h2>
            <p>Now one day of it, {dateOf(day)}. Every light is a real ride, leaving and arriving when it really did.</p>
            <p>
              One in {Math.round(1 / f.airports)} is on its way to an airport. The roads are empty, and the typical ride does {Math.round(f.fastest)} miles an hour.
            </p>
          </Copy>
          <Copy at="rush" tall={3}>
            <h2>Everybody wants one at once</h2>
            <p>By {clock(f.rush.minute)}, {count(f.rush.rides / 10)} rides begin every minute.</p>
            <p>
              The more cabs, the slower they go. By {clock(f.slowest.minute)} the typical ride moves at {f.slowest.mph.toFixed(1)} miles an hour. On a bike you would pass it.
            </p>
          </Copy>
          <Copy at="towers" tall={2.8}>
            <h2>The tallest building is a train station</h2>
            <p>Here every square of 100 meters is as tall as the number of rides that begin in it.</p>
            <p>The Empire State Building is a bump. The skyline belongs to the doors that people come out of with somewhere else to be: Penn Station above all, then the bus terminal, Grand Central and the Met.</p>
          </Copy>
          <Copy at="shift" tall={2.8}>
            <h2>Then, when you need one, they vanish</h2>
            <p>
              Between {clock(f.before.minute)} and {clock(f.dip.minute)}, rides fall by {percent(1 - f.dip.rides / f.before.rides)}, just as offices let out. Look for the notch in the bars below.
            </p>
            <p>Many cabs had two drivers, twelve hours each, and late afternoon was when they traded. All over town the lights on the roof said off duty.</p>
          </Copy>
          <Copy at="night" tall={3.2}>
            <h2>The night shift</h2>
            <p>The sun sets at {clock(sun.set)}, and an hour later the city is out. {clock(f.peak.minute)} is the busiest ten minutes of the day, with {count(f.peak.rides)} rides begun.</p>
            <p>That is more than in the morning rush, and at midnight it is still going: {count(f.midnight)} more.</p>
          </Copy>
          <Copy at="late" tall={2.6}>
            <h2>After dark, the towers move downtown</h2>
            <p>Penn Station shrinks. The new skyline is the {f.nightTop}, the East Village and the Lower East Side: wherever the bars are.</p>
          </Copy>
          <Copy at="receipt" tall={2.4}>
            <Receipt day={day} hours={hours!} />
          </Copy>
          <Copy at="years" tall={5}>
            <h2>Then came the apps</h2>
            <p>
              It is always {clock(870)} here, and only the years go by. Yellow is cabs, as many as there were each month. <b className="app">Blue</b> is cars called with a phone. One light is {latest?.oneIn ?? 4} rides.
            </p>
            <p>
              The apps passed the cabs in {monthOf(y.months[passed])}. In April 2020, with the city shut, cabs gave {count(y.cabs[april])} rides all month. In {monthOf(day)} that took {hoursFor(y.cabs[april], hours!)}.
            </p>
          </Copy>
          <Copy at="now" tall={2.6}>
            <h2>The same night, now</h2>
            {latest ? (
              <>
                <p>
                  {dateOf(latest.friday)}: {count(latest.cabRides)} rides by cab, and {count(latest.appRides)} with Uber or Lyft.
                </p>
                <p>
                  The apps went where cabs never did. {percent(latest.appsOutside)} of their rides begin outside Manhattan. For yellow cabs it is {percent(latest.cabsOutside)}.
                </p>
              </>
            ) : (
              <p>Loading the latest Friday…</p>
            )}
            <p>Yellow cabs still give {percent(y.cabs[y.last] / then)} of the rides they did in {monthOf(day)}.</p>
          </Copy>
          <Copy at="corner" tall={1.9}>
            <h2>Find your corner</h2>
            <p>All {count(friday?.count ?? 0)} rides of that Friday that have their spots are in this page. Pick a place to see when people hailed a cab there, and where they went.</p>
            <p className="buttons">
              {PLACES.map(({ name, at }, n) => (
                <button key={name} className={n ? "big" : "big solid"} disabled={!friday || !zones} onClick={() => open(at)}>
                  {name}
                </button>
              ))}
            </p>
          </Copy>
          <section id="made" data-chapter="made" className="made">
            <Film />
            <h2>This page has no server</h2>
            <p>
              It is an exuvia project: SQL and Python files that read the city’s open data straight from its public files, and a React view that draws them. Every Monday a free GitHub Action runs the files and publishes the result as static pages. The city and the cabs are WebGL written for this page, with no map and no graphics library.
            </p>
            <ol className="graph">
              <li><b>gps_rides.sql</b> a month of rides with their exact spots</li>
              <li><b>city_print.py</b> {(Number(prints[0].spots) / 1e6).toFixed(1)} million spots as ink on paper</li>
              <li><b>friday_rides.sql</b> one day, ride by ride</li>
              <li><b>friday_hours.sql</b> that day in steps of ten minutes</li>
              <li><b>busiest_corners.sql</b> where rides began, by day and by night</li>
              <li><b>crossings.py</b> the way over the river, learned from other cabs</li>
              <li><b>latest_rides.py</b> the newest Friday, cabs and apps</li>
              <li><b>ride_counts.py</b> {(y.all / 1e9).toFixed(1)} billion rides counted without reading one</li>
              <li><b>friday_pack.py, latest_pack.py</b> all of it packed small for the view</li>
            </ol>
            <p className="links">
              {!IN_WORKBENCH && (
                <a className="open-project" href={WORKBENCH}>
                  <svg viewBox="0 0 16 16" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
                    <circle cx="3.5" cy="4.5" r="2" />
                    <circle cx="3.5" cy="11.5" r="2" />
                    <circle cx="12.5" cy="8" r="2" />
                    <path d="M5.4 5.2L10.6 7.3M5.4 10.8L10.6 8.7" />
                  </svg>
                  Open the workbench
                </a>
              )}
              <a href="https://github.com/rlancer/exuvia/tree/main/examples/nyc_taxi">Read the source</a>
              <a href="https://exuvia.run/docs/data-sources/">Connect your own data</a>
              <a href="https://exuvia.run/docs/deploy-free/">Publish one like it</a>
              <a href="https://exuvia.run/examples/nyc-taxi/">Build your own</a>
            </p>
            <h3>What is measured, and what is drawn in</h3>
            <p className="quiet">
              When and where each ride of {dateOf(day)} began and ended is in the data, as the meter’s GPS had it. The way between is not: in Manhattan it is drawn along an avenue and then a street, and across the water along the roads with the most GPS spots. {count(f.rides - (friday?.count ?? f.rides))} rides had no usable GPS fix or left the map; they count in the totals and are not drawn.
            </p>
            <p className="quiet">
              The city’s files have exact spots for 2009 and 2010 only. For {latest ? dateOf(latest.friday) : "the latest Friday"} the data has the neighborhood of each ride, and its light is put on a street in it where cabs stopped in 2010. Until 2019, Uber and Lyft were counted with other for-hire cars, so the blue line includes those. Some of October 2010 is missing from the city’s files: in its first three days only one of two meter companies is there.
            </p>
            <p className="quiet">
              Data from the <a href="https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page">trip records of the NYC Taxi &amp; Limousine Commission</a> and <a href="https://data.cityofnewyork.us/Transportation/NYC-Taxi-Zones/8meu-9t5y">NYC Open Data</a>, reworked for this page. The typeface is Overpass, after the lettering on American road signs.
            </p>
          </section>
        </article>
      ) : (
        <div className="loading">
          <h1>New York, drawn by its cabs</h1>
          <p>Loading the city…</p>
        </div>
      )}

      {exploring && engine && friday && zones && corner && <Explore engine={engine} r={friday} zones={zones} corner={corner} onCorner={go} size={size} sun={sun} day={day} onStop={() => setPlaying(false)} />}
      {hours && years && (
        <Foot
          mode={mode}
          hours={hours}
          years={years}
          sun={sun}
          move={move}
          hidden={!engine || (!exploring && !DAYTIME.includes(chapter) && !LATER.includes(chapter))}
          playing={playing}
          {...(exploring && engine
            ? {
                onMinute: (t: number) => {
                  setPlaying(false);
                  engine.target.t = t;
                  engine.dark = t < sun.rise || t > sun.set;
                },
                onPlay: () => {
                  if (!playing && engine.target.t >= DAY) engine.jump({ t: 0 });
                  setPlaying(!playing);
                },
              }
            : {})}
        />
      )}
      {noGl && <p className="failed">The picture needs WebGL2, which this browser would not start. The story still works. ({noGl})</p>}
    </main>
  );
}

const PLACES: { name: string; at: [number, number] }[] = [
  { name: "Penn Station", at: PENN },
  { name: "Times Square", at: placeOf(40.758, -73.9855) },
  { name: "Wall Street", at: placeOf(40.7064, -74.0094) },
  { name: "Harlem", at: placeOf(40.8096, -73.948) },
  { name: "Williamsburg", at: placeOf(40.7171, -73.9566) },
  { name: "JFK", at: placeOf(40.6446, -73.7822) },
];

/** What the story says about the day, from the data. */
function factsOf(hours: HourRow[], corners: CornerRow[]) {
  const best = (from: number, to: number, better: (a: HourRow, b: HourRow) => boolean) => hours.filter((h) => h.minute >= from && h.minute < to).reduce((a, b) => (better(b, a) ? b : a));
  const more = (a: HourRow, b: HourRow) => a.rides > b.rides;
  const early = hours.filter((h) => h.minute < 60);
  const sum = (list: HourRow[], key: "rides" | "to_airports") => list.reduce((s, h) => s + h[key], 0);
  const before = best(480, 660, more);
  return {
    rides: sum(hours, "rides"),
    airports: sum(early, "to_airports") / sum(early, "rides"),
    fastest: best(0, 60, (a, b) => a.mph > b.mph).mph,
    rush: best(120, 300, more),
    slowest: best(180, 480, (a, b) => a.mph < b.mph),
    before,
    dip: best(before.minute, 780, (a, b) => a.rides < b.rides),
    peak: best(780, DAY, more),
    midnight: hours.find((h) => h.minute === 1140)!.rides,
    nightTop: corners.find((c) => c.part === "night" && Number(c.rank) === 1)!.zone.split("/")[0].replace(/^Meatpacking$/, "Meatpacking District"),
  };
}

/** How long that Friday's cabs, all day long, took for so many rides. */
function hoursFor(rides: number, hours: HourRow[]): string {
  const day = hours.reduce((s, h) => s + h.rides, 0);
  const took = (rides / day) * 24;
  return took < 36 ? `${Math.round(took)} hours` : `${Math.round(took / 24)} days`;
}

/** The day, as the meter would print it. */
function Receipt({ day, hours }: { day: string; hours: HourRow[] }) {
  const sum = (key: "rides" | "passengers" | "miles" | "fares" | "tips" | "total") => hours.reduce((s, h) => s + h[key], 0);
  const money = (n: number) => `$${n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  const [fares, tips, total, miles] = [sum("fares"), sum("tips"), sum("total"), sum("miles")];
  const [, date] = /^\w+, (.*)$/.exec(dateOf(day))!;
  return (
    <div className="receipt">
      <h2>All of New York, one Friday</h2>
      <dl>
        {[
          ["Date", date],
          ["Start", "5:00 AM"],
          ["End", "5:00 AM"],
          ["Rides", count(sum("rides"))],
          ["Riders", count(sum("passengers"))],
          ["Miles", count(miles)],
        ].map(([k, v]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd>{v}</dd>
          </div>
        ))}
        <hr />
        {[
          ["Fares", money(fares)],
          ["Tips by card", money(tips)],
          ["Tolls, taxes, extras", money(total - fares - tips)],
        ].map(([k, v]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd>{v}</dd>
          </div>
        ))}
        <div className="total">
          <dt>Total</dt>
          <dd>{money(total)}</dd>
        </div>
      </dl>
      <p>To the Moon and back {(miles / 477_710).toFixed(1)} times</p>
    </div>
  );
}

const FILM = "PGrkNXM9spk";
/** The film of how it was made. Nothing is asked of YouTube until it is played; a workbench has no room for a player, and there the link opens YouTube. */
function Film() {
  const [playing, setPlaying] = useState(false);
  if (playing) return <iframe className="film" src={`https://www.youtube-nocookie.com/embed/${FILM}?autoplay=1&rel=0`} title="How it was made" allow="autoplay; encrypted-media; picture-in-picture; fullscreen" referrerPolicy="strict-origin-when-cross-origin" allowFullScreen />;
  return (
    <a
      className={IN_WORKBENCH ? undefined : "film"}
      href={`https://youtu.be/${FILM}`}
      target="_blank"
      rel="noreferrer"
      onClick={(e) => {
        if (IN_WORKBENCH || e.ctrlKey || e.metaKey || e.shiftKey) return;
        e.preventDefault();
        setPlaying(true);
      }}
    >
      {!IN_WORKBENCH && <img src={`https://i.ytimg.com/vi/${FILM}/maxresdefault.jpg`} alt="" loading="lazy" />}
      <span>▶ Watch how it was made <i>2:16</i></span>
    </a>
  );
}
