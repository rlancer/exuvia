import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { rows, useQuery, useTable } from "exuvia";
import type { BreakupRow, CountryRow, FleetRow, PackRow, Sky } from "./data";
import { DEBRIS, SATELLITE, birthday, count, dateOf, dayOf, inBelt, isoOf, known, oldest, picks, totals, unpack } from "./data";
import day from "./day.webp";
import smallDay from "./day-small.webp";
import type { Scene, Size, Track } from "./engine";
import { Engine, framed } from "./engine";
import { Explore, FIRST_SHOWN } from "./Explore";
import galaxy from "./galaxy.webp";
import { MARK } from "./mark";
import night from "./night.webp";
import { EARTH_KM, orbits, pointOn } from "./orbits";
import type { Stop } from "./Timeline";
import { Timeline } from "./Timeline";
import "./styles.css";

type Chapter = "hero" | "first" | "start" | "blast" | "belt" | "junk" | "missile" | "flood" | "ground" | "yours" | "made";
const BASE: Scene = { lon: 0, lat: 18, high: 1, tilt: 0, head: 0, lens: 34, sx: 0, sy: 0, sun: 60, now: 0, dot: 3.4, gain: 0.9, rest: 0.2, earth: 1, tracks: 0 };
const BELT = { a: 1 + 35786 / EARTH_KM, e: 0, lean: 0, node: 0, arg: 0, e0: 0 };
const BLUE: Track["color"] = [0.5, 0.8, 1];
const IN_WORKBENCH = typeof location !== "undefined" && location.protocol === "about:";
const WORKBENCH =
  typeof location !== "undefined" && /^\/demos\/satellites(\/|$)/.test(location.pathname)
    ? "./workbench/"
    : "https://exuvia.run/demos/satellites/workbench/";

/** The breakups the story stops at. */
interface Story {
  ablestar: BreakupRow;
  fengyun: BreakupRow;
  iridium: BreakupRow;
  kosmos: BreakupRow;
}
const part = (p: number, from: number, to: number) => Math.max(0, Math.min(1, (p - from) / (to - from)));
const SPUTNIK = dayOf("1957-10-04");
const BLAST = dayOf("1961-06-29");
const MISSILE = dayOf("2007-01-11");
const CRASH = dayOf("2009-02-10");

/** What each chapter shows, `p` of the way through it. */
function shot(chapter: Chapter, p: number, s: Sky, born: number, size: Size): Partial<Scene> {
  const days = (from: number, to: number, a = 0.08, b = 0.82) => from + (to - from) * part(p, a, b);
  const dot = size.w > 820 ? 3.4 : 2.7;
  switch (chapter) {
    case "hero":
      return { ...framed(0.66, size), lon: 20, lat: 20, sun: 56, dot: dot * 1.15 };
    case "first":
      return { ...framed(0.74, size), lon: 40, lat: 24, sun: 100, now: days(SPUTNIK + 1, dayOf("1957-11-02")), dot: dot * 5, gain: 1.3, tracks: 1 };
    case "start":
      return { ...framed(0.6, size), lon: 70, lat: 20, sun: 125, now: days(dayOf("1958-03-18"), BLAST - 1), dot: dot * 2.8, gain: 1.2, tracks: 0.7 };
    case "blast":
      return { ...framed(0.7, size), lon: 100, lat: 30, sun: 150, now: p < 0.3 ? days(BLAST, BLAST + 40, 0.02, 0.3) : days(BLAST + 40, BLAST + 1300, 0.3, 0.86), dot: dot * 1.8, gain: 1.2, rest: 0.4 };
    case "belt":
      return { ...framed(0.14, size), lon: 130, lat: 26, sun: 185, now: days(dayOf("1964-08-19"), dayOf("1992-01-01")), dot: dot * 1.6, gain: 1.3, rest: 0.22, tracks: 0.35 };
    case "junk":
      return { ...framed(0.62, size), lon: 165, lat: 16, sun: 215, now: days(dayOf("1992-01-01"), dayOf("2000-01-01"), 0, 0.4), dot: dot * 1.15, gain: 1, rest: 0.25 };
    case "missile":
      return { ...framed(0.7, size), lon: 200, lat: 34, sun: 250, now: p < 0.22 ? days(MISSILE, MISSILE + 30, 0.02, 0.22) : p < 0.5 ? days(MISSILE + 30, CRASH - 1, 0.22, 0.5) : p < 0.62 ? days(CRASH, CRASH + 25, 0.5, 0.62) : days(CRASH + 25, dayOf("2010-06-01"), 0.62, 0.9), dot: dot * 1.2, gain: 1.05, rest: 0.13 };
    case "flood":
      return { ...framed(0.7, size), lon: 235, lat: 22, sun: 290, now: days(dayOf("2017-01-01"), s.today, 0.04, 0.66), dot: dot * 1.05, gain: 1, rest: 0.22 };
    case "ground":
      return { high: -7.6, lon: 260, lat: 40, tilt: 90 + (size.w > 820 ? 21 : 34), head: 180, lens: size.w > 820 ? 74 : 88, sx: 0, sy: 0, sun: 85, now: days(SPUTNIK + 1, s.today, 0.3, 0.8), dot: dot * 2, gain: 1.2 };
    case "yours":
      return { ...framed(0.66, size), lon: 290, lat: 18, sun: 345, now: born, dot: dot * 1.1, gain: 1 };
    case "made":
      return { ...framed(1.25, size, size.w > 820 ? [0.9, 0.75] : [0.5, 0.95]), lon: 310, lat: 14, sun: 375, now: s.today, dot, gain: 0.7 };
  }
}

function Copy({ at, tall = 2.4, children }: { at: Chapter; tall?: number; children: ReactNode }) {
  return (
    <section data-chapter={at} style={{ height: `${tall * 100}vh` }}>
      <div className="copy">{children}</div>
    </section>
  );
}

/** A name that follows a dot, or a point in space. */
interface Label {
  key: string;
  chapter: Chapter;
  text: string;
  object?: number;
  point?: [number, number, number];
  /** Gone after this day. */
  until?: number;
}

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
  const vanguard = useMemo(() => (s ? oldest(s) : 0), [s]);
  const story = useMemo<Story | null>(() => {
    if (!s) return null;
    const of = (id: string) => s.breakups.find((b) => b.parent_id === id)!;
    return { ablestar: of("S00118"), fengyun: of("S25730"), iridium: of("S24946"), kosmos: of("S22675") };
  }, [s]);
  const error = packQ.error ?? namesQ.error ?? breakupsQ.error ?? countriesQ.error ?? fleetsQ.error;

  const canvas = useRef<HTMLCanvasElement>(null);
  const labelsAt = useRef<HTMLDivElement>(null);
  const overhead = useRef<HTMLElement>(null);
  const move = useRef<((day: number) => void) | null>(null);
  const [engine, setEngine] = useState<Engine | null>(null);
  const [noGl, setNoGl] = useState<string | null>(null);
  const [size, setSize] = useState({ w: innerWidth, h: innerHeight });
  const [chapter, setChapter] = useState<Chapter>("hero");
  const [explore, setExplore] = useState<string | null>(null);
  const [away, setAway] = useState(false);
  const [born, setBorn] = useState("1990-06-15");
  const [playing, setPlaying] = useState(false);
  const live = useRef({ chapter, exploring: false, heroAt: 0, growing: -1, playing: false });
  live.current.exploring = explore !== null;
  live.current.playing = playing;
  const bornDay = s ? Math.min(s.today, dayOf(born)) : 0;
  const mine = useMemo(() => (s && bornDay >= 0 ? birthday(s, bornDay) : null), [s, bornDay]);

  useEffect(() => {
    if (!s || !canvas.current) return;
    let made: Engine | null = null;
    try {
      const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
      const small = innerWidth <= 820;
      made = new Engine(canvas.current, orbits(s), s.today, { day: small ? smallDay : day, night, galaxy }, { ...BASE, ...shot("hero", 0, s, 0, { w: innerWidth, h: innerHeight }), now: calm ? s.today : SPUTNIK }, calm);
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

  // Scrolling picks the shot and the day; the engine does the moving between shots.
  useEffect(() => {
    if (!engine || !s) return;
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
      const { now } = engine.target;
      Object.assign(engine.target, { ...BASE, now }, shot(name, part(middle, box.top, box.bottom), s, bornDay, size));
      if (name === "yours" && live.current.growing >= 0) engine.target.now = now;
      if (name !== live.current.chapter) {
        live.current.growing = -1;
        // Coming back from exploring or from the end, the camera takes the short way round.
        for (const key of ["lon", "sun"] as const) engine.scene[key] += Math.round((engine.target[key] - engine.scene[key]) / 360) * 360;
        live.current.chapter = name;
        setChapter(name);
      }
    };
    read();
    addEventListener("scroll", read, { passive: true });
    return () => removeEventListener("scroll", read);
  }, [engine, s, size, explore, bornDay]);

  // What the chapter on screen is about.
  useEffect(() => {
    if (!engine || !s || !story || explore !== null) return;
    const of = (...events: BreakupRow[]) => (i: number) => events.some((e) => s.event[i] === e.rank);
    const starlink = s.fleets.findIndex((f) => f.fleet === "Starlink") + 1;
    engine.setPicks(
      chapter === "blast" ? picks(s, of(story.ablestar))
      : chapter === "belt" ? picks(s, (i) => inBelt(s, i))
      : chapter === "junk" ? picks(s, (i) => s.kind[i] !== SATELLITE)
      : chapter === "missile" ? picks(s, of(story.fengyun, story.iridium, story.kosmos))
      : chapter === "flood" ? picks(s, (i) => s.fleet[i] === starlink)
      : null,
    );
    engine.setTracks(
      chapter === "first" ? [{ object: 1, color: BLUE, size: 2.4, alpha: 0.9 }]
      : chapter === "start" ? [{ object: vanguard, color: BLUE, size: 2, alpha: 0.8 }]
      : chapter === "belt" ? [{ orbit: BELT, color: BLUE, size: 1.6, alpha: 0.6 }]
      : [],
    );
  }, [engine, s, story, chapter, explore, vanguard]);

  const labels = useMemo<Label[]>(() => {
    if (!s || !story) return [];
    const piece = (e: BreakupRow) => s.event.findIndex((rank, i) => rank === e.rank && s.start[i] >= dayOf(e.broke_up));
    return [
      { key: "sputnik", chapter: "first", text: "Sputnik 1", object: 1 },
      { key: "vanguard", chapter: "start", text: "Vanguard 1", object: vanguard },
      { key: "ablestar", chapter: "blast", text: "The rocket stage", object: piece(story.ablestar), until: BLAST + 12 },
      { key: "belt", chapter: "belt", text: "35,786 km up", point: pointOn(BELT, ((130 - 62) * Math.PI) / 180, [0, 0, 0]) },
      { key: "fengyun", chapter: "missile", text: "Fengyun 1C", object: piece(story.fengyun), until: MISSILE + 12 },
      { key: "kosmos", chapter: "missile", text: "Kosmos 2251", object: piece(story.kosmos), until: CRASH + 30 },
      { key: "iridium", chapter: "missile", text: "Iridium 33", object: piece(story.iridium), until: CRASH + 30 },
    ];
  }, [s, story, vanguard]);

  const stops = useMemo<Stop[]>(
    () => [
      { chapter: "first", day: SPUTNIK, title: "Sputnik" },
      { chapter: "blast", day: BLAST, title: "The first explosion" },
      { chapter: "belt", day: dayOf("1980-01-01"), title: "The ring" },
      { chapter: "junk", day: dayOf("2000-01-01"), title: "Mostly junk" },
      { chapter: "missile", day: MISSILE, title: "The missile test" },
      { chapter: "flood", day: dayOf("2020-01-01"), title: "The flood" },
    ],
    [],
  );

  // What changes on every frame is written straight to the page.
  useEffect(() => {
    if (!engine || !s) return;
    engine.onFrame = (scene, dt) => {
      const now = live.current;
      if (!now.exploring && now.chapter === "hero") {
        // The title plays the whole record, rests on the present, and starts over.
        now.heroAt += dt;
        const at = now.heroAt % 40;
        engine.target.now = engine.calm ? s.today : SPUTNIK + (s.today - SPUTNIK) * Math.min(1, at / 22);
        if (at < 0.3 && now.heroAt > 1) scene.now = SPUTNIK;
      }
      if (!now.exploring && now.chapter === "yours" && now.growing >= 0) {
        now.growing += dt;
        engine.target.now = bornDay + (s.today - bornDay) * Math.min(1, engine.calm ? 1 : now.growing / 9);
      }
      if (now.exploring && now.playing) {
        engine.target.now = Math.min(s.today, engine.target.now + (dt * (s.today - SPUTNIK)) / 30);
        if (engine.target.now >= s.today) setPlaying(false);
      }
      move.current?.(scene.now);
      if (now.chapter === "ground" && overhead.current) {
        const found = engine.overhead();
        if (found !== null) overhead.current.textContent = count(found);
      }
      const els = labelsAt.current?.children;
      if (els)
        labels.forEach((label, n) => {
          const el = els[n] as HTMLElement;
          const p = !now.exploring && now.chapter === label.chapter && !(label.until && scene.now > label.until) ? (label.point ? engine.project(label.point) : engine.find(label.object!)) : null;
          el.style.opacity = p?.visible ? "1" : "0";
          if (p?.visible) el.style.transform = `translate(${p.x}px, ${p.y}px)`;
        });
    };
    return () => {
      engine.onFrame = null;
    };
  }, [engine, s, labels, bornDay]);

  useEffect(() => {
    document.documentElement.style.overflow = explore !== null ? "hidden" : "";
    return () => {
      document.documentElement.style.overflow = "";
    };
  }, [explore]);

  const link = useCallback((show: string | null) => {
    setExplore(show);
    setPlaying(false);
    try {
      history.replaceState(null, "", show ? `#show=${encodeURIComponent(show)}` : location.pathname + location.search);
    } catch {
      /* no address in the workbench's sandbox */
    }
  }, []);
  const goTo = (name: string) => {
    const section = document.querySelector<HTMLElement>(`[data-chapter="${name}"]`);
    // To where its words are in place.
    if (section) scrollTo({ top: section.offsetTop + innerHeight * 0.04, behavior: engine?.calm ? "instant" : "smooth" });
  };
  const y2000 = dayOf("2000-01-01");

  if (error) return <p className="failed">{error}</p>;
  return (
    <main className={`space${explore !== null ? " exploring" : ""}${engine ? " ready" : ""}`} data-at={chapter}>
      <canvas ref={canvas} role="img" aria-label="The Earth in space, with a dot of light for every object that was in orbit on the day shown" />
      <div ref={labelsAt} className="labels" aria-hidden="true">
        {labels.map((label) => (
          <span key={label.key}>
            <i>{label.text}</i>
          </span>
        ))}
      </div>

      <header className={away && explore === null && chapter !== "made" ? "away" : undefined}>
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
          </div>
        )}
        {engine && (
          <button className="solid" onClick={() => link(explore !== null ? null : FIRST_SHOWN)}>
            {explore !== null ? "Back to the story" : "Explore the sky"}
          </button>
        )}
      </header>

      {s && t && story ? (
        <article aria-hidden={explore !== null} inert={explore !== null}>
          <Copy at="hero" tall={1.6}>
            <h1>Everything since Sputnik</h1>
            <p>Every dot is something people put in orbit that is big enough to track. In October 1957 there were two. Now there are {count(s.inOrbit[s.today])}.</p>
            <p className="key">
              <span className="satellites">Satellites</span> <span className="rockets">Rockets and parts</span> <span className="debris">Debris</span>
            </p>
            <p className="cue">Scroll to watch the sky fill up</p>
          </Copy>
          <Copy at="first" tall={2}>
            <h2>In 1957, this was all of it</h2>
            <p>On {dateOf(SPUTNIK)}, the Soviet Union put Sputnik in orbit. It went around the Earth every 96 minutes. The other dot is the rocket that carried it.</p>
            <p>Three months later, both had fallen back and burned up.</p>
          </Copy>
          <Copy at="start">
            <h2>Then more went up, and some stayed</h2>
            <p>Vanguard 1 is the size of a grapefruit. The United States launched it on {dateOf(s.start[vanguard])}, and it is still up there: the oldest satellite in orbit.</p>
            <p>By the summer of 1961, {count(s.inOrbit[BLAST - 1])} objects were going around the Earth. New ones flash as they arrive.</p>
          </Copy>
          <Copy at="blast" tall={3.2}>
            <h2>The first explosion</h2>
            <p>
              On {dateOf(BLAST)}, a used American rocket stage blew up in orbit. It left {count(story.ablestar.pieces)} pieces big enough to track, more than four times everything that was up there the day before.
            </p>
            <p>The pieces drift apart, first into a ring and then all the way around the Earth. {count(story.ablestar.still_up)} of them are still up.</p>
          </Copy>
          <Copy at="belt" tall={2.8}>
            <h2>Far out, a ring forms</h2>
            <p>At 35,786 km, a satellite takes exactly a day to go around, so it hangs over one spot on the ground. TV and weather satellites are parked there.</p>
            <p>There is no air that high to bring anything down. The ring now has {count(t.beltUp)} objects in it, and many stopped working long ago.</p>
          </Copy>
          <Copy at="junk" tall={2.6}>
            <h2>Most of it is junk</h2>
            <p>
              When the year 2000 began, {count(s.inOrbit[y2000])} objects were in orbit. Only {count(s.byKind[SATELLITE][y2000])} of them were satellites, working or not.
            </p>
            <p>The rest were {count(s.byKind[1][y2000])} empty rockets, {count(s.byKind[2][y2000])} loose parts, and {count(s.byKind[DEBRIS][y2000])} pieces of things that broke up.</p>
          </Copy>
          <Copy at="missile" tall={4}>
            <h2>One missile, {count(story.fengyun.pieces)} pieces</h2>
            <p>
              On {dateOf(MISSILE)}, China destroyed its own weather satellite, Fengyun 1C, to test a missile. No other breakup has left as many pieces, and {count(story.fengyun.still_up)} are still up.
            </p>
            <p>
              Two years later, a dead Russian satellite ran into a working American one. That left {count(story.iridium.pieces + story.kosmos.pieces)} more.
            </p>
          </Copy>
          <Copy at="flood" tall={3.2}>
            <h2>Then we launched {count(t.lately)} more</h2>
            <p>That is how many satellites have gone up since 2020. In all the years before, it was {count(t.before)}.</p>
            <p>
              The bright ones are Starlink. It has {count(t.starlink.working)} working satellites, {Math.round((t.starlink.working / t.working) * 100)}% of all that work today. They fly low, at about {count(t.starlinkKm)} km.
            </p>
          </Copy>
          <Copy at="ground" tall={3.4}>
            <h2>Now look up</h2>
            <p>This is the sky from the ground, looking south from as far north as New York, Madrid or Beijing.</p>
            <p className="over">
              <strong ref={overhead} /> <span>above the horizon</span>
            </p>
            <p className="quiet">You could see only a few of them, just after dusk or before dawn. The others are too faint, or in the Earth’s shadow.</p>
          </Copy>
          <Copy at="yours" tall={2.4}>
            <h2>The day you were born</h2>
            <label className="pick">
              <span className="hidden">Your date of birth</span>
              <input
                type="date"
                value={born}
                min="1900-01-01"
                max={isoOf(s.today)}
                onChange={(e) => {
                  if (!/^\d{4}-\d\d-\d\d$/.test(e.target.value) || e.target.value < "1900") return;
                  live.current.growing = -1;
                  setBorn(e.target.value);
                }}
              />
            </label>
            {mine && bornDay >= SPUTNIK ? (
              <ul className="facts">
                <li>
                  <b>{count(mine.up)}</b> objects were in orbit, and <b>{count(mine.still)}</b> of them are still up.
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
            <p className="buttons">
              <button className="solid big" onClick={() => (live.current.growing = 0)} disabled={!engine}>
                Watch it fill since then
              </button>
              <button className="big" onClick={() => link(FIRST_SHOWN)} disabled={!engine}>
                Explore the sky
              </button>
            </p>
          </Copy>
          <section id="made" data-chapter="made" className="made">
            <h2>This page has no server</h2>
            <p>
              It is an exuvia project: nine SQL and Python files that read a public catalog and work out every orbit, and a React view that draws them. Every Monday a free GitHub Action runs the files and publishes the result as static pages. The Earth and the dots are WebGL written for this page, with no graphics library.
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
              <a href="https://github.com/rlancer/exuvia/tree/main/examples/satellites">Read the source</a>
              <a href="https://exuvia.run/docs/data-sources/">Connect your own data</a>
              <a href="https://exuvia.run/docs/deploy-free/">Publish one like it</a>
              <a href="https://exuvia.run/examples/satellites/">Build your own</a>
            </p>
            <h3>What is measured, and what is drawn in</h3>
            <p className="quiet">
              Dates, heights, and the shape and lean of each orbit come from the catalog. Which way an orbit faces, and where on it the object is, do not: they are made up, the same for everything that went up together. Things fly at their real speed, five minutes to the second. How a height changed between the first record and the last, how something fell, and how pieces drifted apart are drawn in. Dots are far larger than what they stand for.
            </p>
            <p className="quiet">
              “In orbit” leaves out {count(s.fate.filter((f) => f === 2).length)} objects nobody has tracked lately and {count(s.fate.filter((f) => f === 3).length)} that went to the Sun, the Moon or a planet. The catalog covers what is about 10 cm across or larger; there are many more too small to track.
            </p>
            <p className="quiet">
              Data from <a href="https://planet4589.org/space/gcat">GCAT</a>, the General Catalog of Artificial Space Objects by Jonathan McDowell (<a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>), with launches through {dateOf(s.today)}, reworked for this page. The Earth is NASA’s <a href="https://science.nasa.gov/earth/earth-observatory/">Blue Marble and Black Marble</a>, with the city lights of 2016. The Milky Way is NASA’s <a href="https://svs.gsfc.nasa.gov/4851/">Deep Star Maps</a>, from Gaia data (ESA/Gaia/DPAC). The single stars are not real ones.
            </p>
          </section>
        </article>
      ) : (
        <div className="loading">
          <h1>Everything since Sputnik</h1>
          <p>Loading the catalog…</p>
        </div>
      )}

      {explore !== null && engine && s && <Explore engine={engine} s={s} names={names} show={explore} onShow={link} size={size} />}
      {s && (
        <Timeline
          s={s}
          move={move}
          stops={stops}
          on={chapter}
          onStop={goTo}
          playing={playing}
          {...(explore !== null && engine
            ? {
                onDay: (d: number) => {
                  setPlaying(false);
                  engine.target.now = d;
                },
                onPlay: () => {
                  if (!playing && engine.target.now >= s.today) engine.jump({ now: SPUTNIK });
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

function beforeSputnik(iso: string): string {
  const years = Math.floor((SPUTNIK - dayOf(iso)) / 365.25);
  return years < 1 ? "within the year" : years === 1 ? "a year later" : `${years} years later`;
}
