import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { rows, useQuery, useTable } from "exuvia";
import type { BreakupRow, CountryRow, FleetRow, PackRow, Sky } from "./data";
import {
  INK,
  SATELLITE,
  birthday,
  count,
  dateOf,
  dayOf,
  heightAt,
  inBelt,
  isUp,
  isoOf,
  known,
  objects,
  picks,
  totals,
  trail,
  unpack,
  xOf,
  xOfYear,
  yearOf,
} from "./data";
import type { Scene } from "./engine";
import { Engine, frame } from "./engine";
import { Explore, FIRST_SHOWN } from "./Explore";
import { MARK } from "./mark";
import { HEIGHTS, RING, yOf } from "./scale";
import "./font.css";
import "./styles.css";

type Chapter = "hero" | "first" | "oldest" | "race" | "belt" | "burst" | "low" | "flood" | "scale" | "yours" | "made";
type Part = [number, number, number, number];
const FLAT: Scene = { cx: 4.3, cy: 2, dist: 14, stretch: 1, turn: 0, lift: 0, sx: 0, sy: 0, now: 8, ink: 0.2, rest: 0, depth: 0, dots: 0, dot: 2, ring: 0, grid: 1, lines: 0, fadeFrom: -2, fadeTo: -1 };

/** The three breakups the story stops at, as their ranks. */
interface Story {
  fengyun: BreakupRow;
  iridium: BreakupRow;
  kosmos2251: BreakupRow;
  kosmos1408: BreakupRow;
}
const at = (p: number, from: number, to: number) => Math.max(0, Math.min(1, (p - from) / (to - from)));

/** What each chapter shows, `p` of the way through it. */
function shot(chapter: Chapter, p: number, s: Sky, born: number, wide: boolean, aspect: number): Partial<Scene> {
  const part: Part = wide ? [0.5, 0.1, 0.96, 0.9] : [0.16, 0.1, 0.96, 0.44];
  const fade = wide ? { fadeFrom: 0.4, fadeTo: 0.44 } : { fadeFrom: 0.52, fadeTo: 0.485 };
  const [from, to] = [xOf("1957-10-04"), s.now];
  const chart = (x0: number, y0: number, x1: number, y1: number) => ({ ...frame([x0, y0, x1, y1], part, aspect), ...fade });
  switch (chapter) {
    case "hero":
      return wide
        ? { cx: 6, cy: 1.8, dist: 8.2, turn: 45, lift: 2.5, sx: 0.44, sy: 0, depth: 1.4, ink: 0.06, dots: 0.3, dot: 2.2, grid: 0, fadeFrom: 0.12, fadeTo: 0.52 }
        : { cx: 6.4, cy: 1.1, dist: 8.4, turn: 52, lift: 7, sx: 0.1, sy: -0.42, depth: 1.5, ink: 0.05, dots: 0.3, dot: 1.7, grid: 0, fadeFrom: 0.34, fadeTo: 0.58 };
    case "first":
      return { ...chart(from, 0, xOf("1958-07-04"), 1.6), now: from + at(p, 0.15, 0.75) * (xOf("1958-07-04") - from), ink: 0.5, rest: 0.5, lines: 1 };
    case "oldest":
      return { ...chart(from, 0, to, 4.6), now: xOf("1958-06-01") + at(p, 0.12, 0.8) * (to - xOf("1958-06-01")), ink: 0.03, rest: 0.03, lines: 1 };
    case "race":
      return { ...chart(from, 0, xOfYear(1992), 2.6), now: xOfYear(1960) + at(p, 0, 0.6) * (xOfYear(1992) - xOfYear(1960)), ink: 0.2, rest: 0.004 };
    case "belt":
      return { ...chart(xOfYear(1960), 0, to, 4.6), now: xOfYear(1964) + at(p, 0, 0.6) * (to - xOfYear(1964)), ink: 0.2, rest: 0.004 };
    case "burst":
      return { ...chart(xOf("2006-07-01"), 1, xOf("2010-12-31"), 2.1), now: xOf("2006-12-01") + at(p, 0.12, 0.85) * (xOf("2010-12-31") - xOf("2006-12-01")), ink: 0.06, rest: 0.006 };
    case "low":
      return { ...chart(xOf("2021-08-01"), 0, xOf("2025-06-01"), 1.7), now: xOf("2021-10-15") + at(p, 0.1, 0.8) * (xOf("2025-06-01") - xOf("2021-10-15")), ink: 0.1, rest: 0.002 };
    case "flood":
      return { ...chart(xOfYear(2012), 0, to, 2.6), now: xOfYear(2016) + at(p, 0, 0.7) * (to - xOfYear(2016)), ink: 0.03, rest: 0.004 };
    case "scale": {
      const near = 1 - at(p, 0.3, 0.62);
      const reach = 0.46 * near + 2.12 * (1 - near);
      const [l, t, r, b]: Part = wide ? [0.42, 0.06, 0.99, 0.94] : [0.04, 0.08, 0.96, 0.5];
      // A circle fits the shorter side.
      const tall = Math.max(reach / (b - t), reach / (r - l) / aspect) * (b - t);
      return { ...frame([RING[0] - reach, RING[1] - tall, RING[0] + reach, RING[1] + tall], [l, t, r, b], aspect), stretch: 1, ...fade, now: to + 0.01, ink: 0.02, ring: 1, dots: 0.5, dot: 1.9, grid: 0 };
    }
    case "yours":
      return { ...chart(from, 0, to, 4.6), now: to + 0.01, ink: Math.min(0.5, 80 / (s.inOrbit[Math.min(s.today, Math.max(0, born))] + 160)), rest: 0.001 };
    case "made":
      return { cx: 5.4, cy: 1.2, dist: 8.5, turn: 44, lift: 9, sx: 0.4, sy: -0.1, depth: 1.5, ink: 0.03, dots: 0.2, now: to + 0.01, grid: 0 };
  }
}

function Copy({ at, tall = 1.7, children }: { at: Chapter; tall?: number; children: ReactNode }) {
  return (
    <section data-chapter={at} style={{ height: `${tall * 100}vh` }}>
      <div className="copy">{children}</div>
    </section>
  );
}

/** Something written on the chart. */
interface Mark {
  key: string;
  x: number;
  y: number;
  text: string;
  className: string;
  chapters?: Chapter[];
}
const heightText = (km: number) => `${count(km)} km`;

export default function App() {
  const packQ = useTable("sky_pack");
  const namesQ = useTable("name_pack");
  const breakupsQ = useQuery(`
    select rank, parent_id, name, strftime(broke_up, '%Y-%m-%d') as broke_up, pieces, still_up, median_km, parent_km
    from breakups order by rank
  `);
  const countriesQ = useQuery(`select country, launched, still_up from countries order by launched desc, state`);
  const fleetsQ = useQuery(`select fleet, launched, still_up, working from fleets order by launched desc, fleet`);
  const s = useMemo(
    () => (packQ.data && breakupsQ.data && countriesQ.data && fleetsQ.data ? unpack(rows<PackRow>(packQ.data)[0], rows<BreakupRow>(breakupsQ.data), rows<CountryRow>(countriesQ.data), rows<FleetRow>(fleetsQ.data)) : null),
    [packQ.data, breakupsQ.data, countriesQ.data, fleetsQ.data],
  );
  const names = useMemo(() => (namesQ.data ? rows<{ names: string }>(namesQ.data)[0].names.split("\n") : null), [namesQ.data]);
  const t = useMemo(() => (s ? totals(s) : null), [s]);
  const story = useMemo<Story | null>(() => {
    if (!s) return null;
    const of = (id: string) => s.breakups.find((b) => b.parent_id === id)!;
    return { fengyun: of("S25730"), iridium: of("S24946"), kosmos2251: of("S22675"), kosmos1408: of("S13552") };
  }, [s]);
  const error = packQ.error ?? namesQ.error ?? breakupsQ.error ?? countriesQ.error ?? fleetsQ.error;

  const canvas = useRef<HTMLCanvasElement>(null);
  const year = useRef<HTMLElement>(null);
  const inOrbit = useRef<HTMLElement>(null);
  const readYear = useRef<HTMLElement>(null);
  const readCount = useRef<HTMLElement>(null);
  const marksAt = useRef<HTMLDivElement>(null);
  const heightsAt = useRef<HTMLDivElement>(null);
  const [engine, setEngine] = useState<Engine | null>(null);
  const [noGl, setNoGl] = useState<string | null>(null);
  const [size, setSize] = useState({ w: innerWidth, h: innerHeight });
  const [chapter, setChapter] = useState<Chapter>("hero");
  const [explore, setExplore] = useState<string | null>(null);
  const [away, setAway] = useState(false);
  const [born, setBorn] = useState("1990-06-15");
  const live = useRef({ chapter, exploring: false, heroAt: 0 });
  live.current.exploring = explore !== null;
  const wide = size.w > 820;
  const bornDay = s ? Math.min(s.today, dayOf(born)) : 0;
  const mine = useMemo(() => (s && bornDay >= 0 ? birthday(s, bornDay) : null), [s, bornDay]);

  useEffect(() => {
    if (!s || !canvas.current) return;
    let made: Engine | null = null;
    try {
      made = new Engine(canvas.current, objects(s), s.count, s.now, { ...FLAT, ...shot("hero", 0, s, 0, wide, size.w / size.h), now: xOf("1957-10-04") }, matchMedia("(prefers-reduced-motion: reduce)").matches);
      setEngine(made);
      const link = /^#show=(.+)$/.exec(location.hash);
      if (link) setExplore(decodeURIComponent(link[1]));
      else if (location.hash === "#explore") setExplore(FIRST_SHOWN);
    } catch (e) {
      setNoGl(e instanceof Error ? e.message : String(e));
    }
    return () => {
      made?.dispose();
      setEngine(null);
    };
  }, [s]);

  useEffect(() => {
    const read = () => setSize({ w: document.documentElement.clientWidth, h: innerHeight });
    read();
    addEventListener("resize", read);
    return () => removeEventListener("resize", read);
  }, []);

  // Scrolling picks the shot; the engine does the moving between shots.
  useEffect(() => {
    if (!engine || !s) return;
    const sections = [...document.querySelectorAll<HTMLElement>("[data-chapter]")];
    const copies = sections.flatMap((section) => {
      const el = section.querySelector<HTMLElement>(".copy");
      return el ? [{ el, rest: parseFloat(getComputedStyle(el).top) }] : [];
    });
    engine.fadeDown = !wide;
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
      const keep = engine.target.now;
      const none = wide ? {} : { fadeFrom: 3, fadeTo: 2 };
      Object.assign(engine.target, FLAT, none, shot(name, Math.max(0, Math.min(1, (middle - box.top) / box.height)), s, bornDay, wide, size.w / size.h));
      if (name === "hero") engine.target.now = keep;
      if (name !== live.current.chapter) {
        // A chapter that starts long ago is not reached by rewinding.
        if (["first", "oldest", "race", "belt", "burst", "low", "flood"].includes(name)) engine.scene.now = engine.target.now;
        live.current.chapter = name;
        setChapter(name);
      }
    };
    read();
    addEventListener("scroll", read, { passive: true });
    return () => removeEventListener("scroll", read);
  }, [engine, s, size, wide, explore, bornDay]);

  // The objects the chapter on screen is about.
  useEffect(() => {
    if (!engine || !s || !story || explore !== null) return;
    const of = (...events: BreakupRow[]) => (i: number) => events.some((e) => s.event[i] === e.rank);
    const soviet = s.countries.findIndex((c) => c.country === "Soviet Union");
    const starlink = s.fleets.findIndex((f) => f.fleet === "Starlink") + 1;
    engine.setPicks(
      chapter === "race" ? picks(s, (i) => s.country[i] === soviet && s.kind[i] === SATELLITE)
      : chapter === "belt" ? picks(s, (i) => inBelt(s, i))
      : chapter === "burst" ? picks(s, of(story.fengyun, story.iridium, story.kosmos2251))
      : chapter === "low" ? picks(s, of(story.kosmos1408))
      : chapter === "flood" ? picks(s, (i) => s.fleet[i] === starlink)
      : chapter === "yours" ? picks(s, (i) => isUp(s, i, bornDay))
      : null,
    );
    // The first three days of the record: Sputnik's rocket, Sputnik, and in 1958 Vanguard.
    if (chapter === "first") engine.setLines([trail(s, 0, INK[1], 5), trail(s, 1, INK[0], 6)]);
    else if (chapter === "oldest") engine.setLines([trail(s, vanguard(s), INK[0], 5)]);
  }, [engine, s, story, chapter, explore, bornDay]);

  const marks = useMemo<Mark[]>(() => {
    if (!s || !story || !names) return [];
    const out: Mark[] = Array.from({ length: 8 }, (_, d) => ({ key: `y${d}`, x: d, y: -0.12, text: String(1950 + d * 10), className: "year decade" })).slice(1);
    for (let y = 1957; y <= yearOf(s.now) + 1; y++) if (y % 10) out.push({ key: `y${y}`, x: xOfYear(y), y: -0.12, text: String(y), className: "year" });
    const note = (key: string, i: number, x: number, chapters: Chapter[], text = known(names[i])): Mark => ({ key, x, y: heightAt(s, i, x), text, className: "note", chapters });
    out.push(note("sputnik", 1, xOf("1957-11-20"), ["first"]), note("vanguard", vanguard(s), xOf("1963-01-01"), ["oldest"], "Vanguard 1"));
    const say = (key: string, e: BreakupRow, chapters: Chapter[], text: string): Mark => ({ key, x: xOf(e.broke_up), y: yOf(e.parent_km ?? e.median_km), text, className: `note ${key}`, chapters });
    out.push(say("fengyun", story.fengyun, ["burst"], "Fengyun 1C"), say("crash", story.kosmos2251, ["burst"], "Kosmos 2251 hits Iridium 33"), say("low", story.kosmos1408, ["low"], "Kosmos 1408"));
    return out;
  }, [s, story, names]);

  // What changes on every frame is written straight to the page.
  useEffect(() => {
    if (!engine || !s) return;
    const [sputnik, today] = [xOf("1957-10-04"), s.now];
    let shown = "";
    engine.onFrame = (scene, dt) => {
      const now = live.current;
      const hero = !now.exploring && now.chapter === "hero";
      if (hero) {
        // The title plays the whole record, rests on the present, and starts over.
        now.heroAt += dt;
        const u = engine.calm ? 1 : (now.heroAt % 34) / 18;
        engine.target.now = sputnik + (today + 0.01 - sputnik) * Math.min(1, u);
        if (u < 0.02 && scene.now > sputnik + 0.5) scene.now = sputnik;
      }
      const x = Math.max(sputnik, Math.min(scene.now, today));
      const day = Math.max(0, Math.min(s.today, Math.round((x * 10 + 1950 - 1957) * 365.25)));
      const text = `${yearOf(x)}|${count(s.inOrbit[day])}`;
      if (text !== shown) {
        shown = text;
        const [y, n] = text.split("|");
        for (const el of [year.current, readYear.current]) if (el) el.textContent = y;
        for (const el of [inOrbit.current, readCount.current]) if (el) el.textContent = n;
      }
      const flat = Math.abs(scene.turn) < 1 && scene.ring < 0.1 && scene.grid > 0.5;
      const panel = now.exploring ? document.querySelector(".explore aside")?.getBoundingClientRect() : undefined;
      const beside = panel && panel.left > 0;
      const left = now.exploring || !wide ? 0 : size.w * 0.44;
      const right = beside ? panel.left : size.w;
      const foot = now.exploring ? (panel && !beside ? panel.top : size.h) : wide ? size.h : size.h * 0.485;
      // As many years as there is room for.
      const apart = (engine.project(6, 0).x - engine.project(5, 0).x) / 10;
      const els = marksAt.current?.children;
      if (els)
        marks.forEach((m, n) => {
          const el = els[n] as HTMLElement;
          const p = engine.project(m.x, m.y);
          let on = flat && p.x > left - 4 && p.x < right - 16;
          if (m.className.startsWith("year")) {
            // The ground may be out of sight: the years stay at the foot of the chart.
            p.y = Math.min(p.y, foot - 16);
            on &&= m.className.endsWith("decade") ? true : apart > 46;
            el.dataset.air = String(engine.project(m.x, 0).y < p.y + 4);
          } else on &&= !now.exploring && m.chapters!.includes(now.chapter) && m.x <= scene.now + 1e-4;
          el.style.opacity = on ? "1" : "0";
          if (on) el.style.transform = `translate(${p.x}px, ${p.y}px)`;
        });
      const heights = heightsAt.current?.children;
      if (heights)
        HEIGHTS.forEach((km, n) => {
          const el = heights[n] as HTMLElement;
          const y = engine.project(scene.cx, yOf(km)).y;
          const on = flat && y > 60 && y < foot - 34 && !(km === 60000 && n === 8 && y < 80);
          el.style.opacity = on ? "1" : "0";
          if (on) el.style.transform = `translate(${left + (wide ? 14 : 10)}px, ${y}px) translate(0, -108%)`;
        });
    };
    return () => {
      engine.onFrame = null;
    };
  }, [engine, s, marks, size, wide]);

  useEffect(() => {
    document.documentElement.style.overflow = explore !== null ? "hidden" : "";
    return () => {
      document.documentElement.style.overflow = "";
    };
  }, [explore]);

  const link = useCallback((show: string | null) => {
    setExplore(show);
    try {
      history.replaceState(null, "", show ? `#show=${encodeURIComponent(show)}` : location.pathname + location.search);
    } catch {
      /* no address in the workbench's sandbox */
    }
  }, []);

  if (error) return <p className="failed">{error}</p>;
  return (
    <main className={`plate${explore !== null ? " exploring" : ""}${engine ? " ready" : ""}`} data-at={chapter}>
      <canvas ref={canvas} role="img" aria-label="A chart of every object tracked in orbit since 1957: time runs to the right, height goes up, and each object is one line" />
      <div ref={heightsAt} className="marks" aria-hidden="true">
        {HEIGHTS.map((km) => (
          <span key={km} className="height">
            {heightText(km)}
          </span>
        ))}
      </div>
      <div ref={marksAt} className="marks" aria-hidden="true">
        {marks.map((m) => (
          <span key={m.key} className={m.className}>
            <i>{m.text}</i>
          </span>
        ))}
      </div>

      <header className={away && explore === null && chapter !== "made" ? "away" : undefined}>
        <div className="site">
          <a className="brand" href="https://exuvia.run/">
            <svg viewBox="0 0 32 32" width="26" height="26" strokeWidth="0.6" strokeLinejoin="round" aria-hidden="true">
              {MARK.map(([d, tone]) => (
                <path key={d} d={d} fill={tone} stroke={tone} />
              ))}
            </svg>
            exuvia
          </a>
          {s && explore === null && (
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
          <a href="https://exuvia.run/examples/satellites/">Build your own</a>
        </div>
        {engine && (
          <button className="solid" onClick={() => link(explore !== null ? null : FIRST_SHOWN)}>
            {explore !== null ? "Back to the story" : "Explore the chart"}
          </button>
        )}
      </header>

      {s && t && story ? (
        <article aria-hidden={explore !== null} inert={explore !== null}>
          <Copy at="hero" tall={1.5}>
            <h1>Everything since Sputnik</h1>
            <p>
              {count(s.count)} objects have been tracked in space. Each one is a line. It starts when the object went up, runs as high as it flew, and ends when it came down.
            </p>
            <p className="key">
              <span className="satellites">Satellites</span> <span className="rockets">Rockets and parts</span> <span className="debris">Debris</span>
            </p>
            <p className="tally">
              <strong ref={inOrbit}>0</strong>
              <span>
                in orbit in <b ref={year}>1957</b>
              </span>
            </p>
          </Copy>
          <Copy at="first" tall={2.2}>
            <h2>The first one lasted three months</h2>
            <p>Sputnik went up on {dateOf(s.start[1])}, and burned up on {dateOf(s.end[1])}. The rocket stage that carried it had come down a month before.</p>
            <p>Higher on the chart is farther from the ground. The blue along the bottom is the air, and nothing that dips into it stays up.</p>
          </Copy>
          <Copy at="oldest" tall={3}>
            <h2>This one is still up there</h2>
            <p>
              Vanguard 1 is the size of a grapefruit. The United States launched it on {dateOf(s.start[vanguard(s)])}. Its radio went quiet in 1964, and it is now the oldest satellite in orbit.
            </p>
            <p>It flies about {count(Math.round(s.latestKm[vanguard(s)] / 100) * 100)} km up, where there is almost no air to slow it down.</p>
          </Copy>
          <Copy at="race" tall={2.6}>
            <h2>For thirty years, most were Soviet</h2>
            <p>
              The Soviet Union launched {count(t.soviet)} satellites, {Math.round(t.sovietShare * 100)}% of the world’s total before 1992. Those are the blue lines.
            </p>
            <p>{count(t.sovietQuick)} of them were back down within a month. Many were spy satellites, which had to bring their film home.</p>
          </Copy>
          <Copy at="belt" tall={2.6}>
            <h2>At 35,786 km, things stay</h2>
            <p>At this height a satellite takes exactly a day to go around, so it hangs over one spot on the ground. That is where TV and weather satellites are parked.</p>
            <p>
              {count(t.belt)} objects were first tracked within 300 km of this height. {count(t.beltUp)} of them are still in orbit.
            </p>
          </Copy>
          <Copy at="burst" tall={3.4}>
            <h2>One satellite became {count(story.fengyun.pieces)} pieces</h2>
            <p>
              On {dateOf(dayOf(story.fengyun.broke_up))}, China destroyed its own weather satellite, Fengyun 1C, to test a missile. {count(story.fengyun.still_up)} of the pieces are still up.
            </p>
            <p>
              Two years later a dead Russian satellite ran into a working American one. That left {count(story.iridium.pieces + story.kosmos2251.pieces)} more.
            </p>
          </Copy>
          <Copy at="low" tall={2.8}>
            <h2>Lower down, it falls</h2>
            <p>
              In November 2021, Russia blew up Kosmos 1408 the same way. Most of its pieces were only about {story.kosmos1408.median_km} km up, and at that height there is still a little air.
            </p>
            <p>
              Of {count(story.kosmos1408.pieces)} pieces, {story.kosmos1408.still_up === 0 ? "none is" : story.kosmos1408.still_up === 1 ? "one is" : `${count(story.kosmos1408.still_up)} are`} left.
            </p>
          </Copy>
          <Copy at="flood" tall={3}>
            <h2>Then we launched {count(t.lately)} more</h2>
            <p>That is how many satellites have gone up since 2020. In all the years before, it was {count(t.before)}.</p>
            <p>
              The blue lines are Starlink. It has {count(t.starlink.working)} working satellites, {Math.round((t.starlink.working / t.working) * 100)}% of all that work today. They fly low, near {count(t.starlinkKm)} km, so one that fails falls within a few years.
            </p>
          </Copy>
          <Copy at="scale" tall={3.4}>
            <h2>Here it is to scale</h2>
            <p>The chart stretches the lowest heights so that you can see them. At their real size, {Math.round((t.low / t.up) * 100)}% of the {count(t.up)} objects in orbit are in the thin layer next to the Earth.</p>
            <p>The wide ring around them is the 35,786 km belt.</p>
            <p className="quiet">Each dot is one object at its real height and speed, five minutes to the second. Where it sits on its circle is made up.</p>
          </Copy>
          <Copy at="yours" tall={2.4}>
            <h2>The day you were born</h2>
            <label className="pick">
              <span className="hidden">Your date of birth</span>
              <input type="date" value={born} min="1900-01-01" max={isoOf(s.today)} onChange={(e) => /^\d{4}-\d\d-\d\d$/.test(e.target.value) && e.target.value >= "1900" && setBorn(e.target.value)} />
            </label>
            {mine && bornDay >= s.start[1] ? (
              <ul className="facts">
                <li>
                  <b>{count(mine.up)}</b> objects were in orbit. Those are the lines drawn here.
                </li>
                <li>
                  <b>{count(mine.still)}</b> of them are still up.
                </li>
                {mine.next >= 0 && names && (
                  <li>
                    The next satellite to go up was <b>{known(names[mine.next])}</b> ({s.countries[s.country[mine.next]].country}), {s.launch[mine.next] === bornDay ? "that same day" : `on ${dateOf(s.launch[mine.next])}`}.
                  </li>
                )}
                <li>
                  <b>{count(mine.since)}</b> satellites have been launched since.
                </li>
              </ul>
            ) : (
              <p>Nothing we made was in orbit yet. Sputnik went up {beforeSputnik(born)}.</p>
            )}
            <button className="solid big" onClick={() => link(FIRST_SHOWN)} disabled={!engine}>
              Explore the chart
            </button>
          </Copy>
          <section id="made" data-chapter="made" className="made">
            <h2>This page has no server</h2>
            <p>
              It is an exuvia project: nine SQL and Python files that read a public catalog and work out every line, and a React view that draws them. Every Monday a free GitHub Action runs the files and publishes the result as static pages. The chart is WebGL written for this page, with no graphics library.
            </p>
            <ol className="graph">
              <li><b>first_seen.sql</b> the first orbit recorded for each object</li>
              <li><b>latest.sql</b> what became of it, and its orbit now</li>
              <li><b>objects.sql</b> both of them as {count(s.count)} clean rows</li>
              <li><b>population.sql</b> how many were in orbit, month by month</li>
              <li><b>breakups.sql</b> {s.breakups.length} breakups that left 100 pieces or more</li>
              <li><b>countries.sql</b> who owns what</li>
              <li><b>fleets.sql</b> Starlink, Kosmos and {s.fleets.length - 2} other families</li>
              <li><b>sky_pack.py, name_pack.py</b> all of it packed small for the view</li>
            </ol>
            <p className="links">
              <a href="https://github.com/rlancer/exuvia/tree/main/examples/satellites">Read the source</a>
              <a href="https://exuvia.run/docs/deploy-free/">Publish one like it for $0</a>
            </p>
            <p className="quiet">
              Data from <a href="https://planet4589.org/space/gcat">GCAT</a>, the General Catalog of Artificial Space Objects by Jonathan McDowell (<a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>), with launches through {dateOf(s.today)}, reworked for this page. It covers objects with a number in the U.S. satellite catalog or waiting for one, which are about 10 cm across or larger; there are many more too small to track. A line’s height is the average of the lowest and highest point of the orbit, when first recorded and, for what is still up, now. What happened in between is drawn in, and so is the way down. A Starlink that has come down is drawn near 300 km, where it was first recorded, not at the height where it worked. “In orbit” leaves out {count(s.fate.filter((f) => f === 2).length)} objects nobody has tracked lately and {count(s.fate.filter((f) => f === 3).length)} that went to the Sun, the Moon or a planet. In the picture at the top, depth is how far each orbit tilts.
            </p>
          </section>
        </article>
      ) : (
        <div className="loading">
          <h1>Everything since Sputnik</h1>
          <p>Loading the catalog…</p>
        </div>
      )}

      {s && (
        <div className="readout" aria-hidden="true">
          <strong ref={readYear}>1957</strong>
          <span>
            <b ref={readCount}>0</b> in orbit
          </span>
        </div>
      )}

      {explore !== null && engine && s && <Explore engine={engine} s={s} names={names} show={explore} onShow={link} size={size} />}
      {noGl && <p className="failed">The chart needs WebGL2, which this browser would not start. The story still works. ({noGl})</p>}
    </main>
  );
}

/** Vanguard 1: the first object that is still up and is a satellite. */
let oldest = -1;
function vanguard(s: Sky): number {
  if (oldest < 0) for (oldest = 0; s.fate[oldest] !== 0 || s.kind[oldest] !== SATELLITE; ) oldest++;
  return oldest;
}
function beforeSputnik(iso: string): string {
  const years = Math.floor((dayOf("1957-10-04") - dayOf(iso)) / 365.25);
  return years < 1 ? "within the year" : years === 1 ? "a year later" : `${years} years later`;
}
