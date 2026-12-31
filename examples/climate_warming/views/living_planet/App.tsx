import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { rows, useQuery, useTable } from "exuvia";
import type { Climate, CountryRow, FrameRow, MonthRow, StationRow } from "./data";
import { ACROSS, BIN, DECADES, MONTH_NAMES, around, build, changeSince, loadEarth, mean, northOf, parseCountries, signed } from "./data";
import type { Scene } from "./engine";
import { Engine } from "./engine";
import { Explore, type Place } from "./Explore";
import { MARK } from "./mark";
import { GLOBAL_GAIN, heatCss, heatText } from "./ramp";
import { Sound } from "./sound";
import { CELSIUS, FAHRENHEIT, keepUnits, preferredUnits, type Units } from "./units";
import earth from "./earth.json";
import "./font.css";
import "./styles.css";

const BASE: Scene = { lon: -30, lat: 16, dist: 5.6, x: 0, y: 0, year: 1850, heat: 1, lights: 1, day: 0.9, ring: 0, stand: 0, spike: 0, stations: 0, fly: 0, decade: 0, ember: 0, since: 0, dim: 1 };
const IN_WORKBENCH = typeof location !== "undefined" && location.protocol === "about:";
const WORKBENCH =
  typeof location !== "undefined" && /^\/demos\/climate-warming(\/|$)/.test(location.pathname)
    ? "./workbench/"
    : "https://exuvia.run/demos/climate-warming/workbench/";

type Chapter = "hero" | "wobble" | "climb" | "rings" | "stand" | "stations" | "arctic" | "shift" | "life" | "yours" | "made";
interface Shot {
  scene: Partial<Scene>;
  /** Degrees a second; without it the globe goes to `scene.lon`. */
  spin?: number;
}

/** What each chapter shows, `p` of the way through it. */
function shot(chapter: Chapter, p: number, c: Climate, wide: boolean): Shot {
  const span = (from: number, to: number) => from + (to - from) * Math.min(1, Math.max(0, (p - 0.12) / 0.72));
  const side = wide ? { x: 0.32, y: 0 } : { x: 0, y: 0.34 };
  const last = c.lastYear;
  switch (chapter) {
    case "hero":
      return { spin: 5, scene: { ...side, x: wide ? 0.4 : 0, dist: wide ? 6.6 : 5.2, lat: 19, ring: 1, heat: 0.95, ember: 0.5 } };
    case "wobble":
      return { spin: 6, scene: { ...side, dist: 3.35, lat: 14, year: span(c.firstYear, 1950), heat: 1.15 } };
    case "climb":
      return { spin: 7, scene: { ...side, dist: 3.1, lat: 20, year: span(1950, last), heat: 1.15, ember: 1 } };
    case "rings":
      return { spin: 3, scene: { ...side, x: wide ? 0.38 : 0, dist: 6.7, lat: 86, year: last, ring: 1, heat: 0.8 } };
    case "stand":
      return { spin: 16, scene: { ...side, x: wide ? 0.38 : 0, dist: 6.9, lat: 21, year: last, ring: 1, stand: 1, heat: 0.7 } };
    case "stations":
      return { scene: { ...side, dist: 3.9, lon: -60 + p * 110, lat: 34, year: last, heat: 0.1, stations: 0.8, spike: 0.75, lights: 0.35 } };
    case "arctic":
      return { scene: { ...side, dist: 3.1, lon: 20 + p * 50, lat: 72, year: last, heat: 0.85, stations: 0.6, spike: 0.35, ember: 0.6 } };
    case "shift":
      return { scene: { x: 0, y: -2.05, dist: 1.95, lon: 60, lat: 30, year: last, heat: 0.5, lights: 1, stations: 1, spike: 0.6, fly: 1, decade: Math.min(7, Math.max(0, (p - 0.2) / 0.62) * 7) } };
    case "life":
      return { spin: 6, scene: { ...side, dist: 3.35, lat: 22, year: last, heat: 1.2, since: 1 } };
    case "yours":
      return { spin: 4, scene: { x: 0, y: wide ? -0.1 : 0.1, dist: 2.75, lat: 24, year: last, heat: 1, ember: 1, dim: 0.6 } };
    case "made":
      return { spin: 3, scene: { x: wide ? 0.55 : 0, y: 0, dist: 5.2, lat: 17, year: last, ring: 0.8, heat: 0.8, dim: 0.42 } };
  }
}

function Copy({ at, tall = 1.6, wide, children }: { at: Chapter; tall?: number; wide?: boolean; children: ReactNode }) {
  return (
    <section data-chapter={at} style={{ height: `${tall * 100}vh` }} className={wide ? "wide" : undefined}>
      <div className="copy">{children}</div>
    </section>
  );
}

/** The planet's years as stripes, the page's timeline. */
function Stripes({ climate }: { climate: Climate }) {
  return (
    <div className="stripes" aria-hidden="true">
      {Array.from(climate.yearly, (v, i) => (
        <i key={i} style={{ background: heatCss(v * GLOBAL_GAIN, 0.02) }} />
      ))}
    </div>
  );
}

const PLOT = { min: -2, max: 5.7 };

/** Axis, normal and the 1950s outline for the stations' histogram; the dots themselves are the engine's. */
function ShiftFrame({ climate, size, units }: { climate: Climate; size: Size; units: Units }) {
  const { left, right, floor, top } = plotBox(size);
  const x = (v: number) => left + ((v - PLOT.min) / (PLOT.max - PLOT.min)) * (right - left);
  const row = (floor - top) / climate.tallest;
  let path = `M${x(PLOT.min)},${floor}`;
  for (let b = Math.round(PLOT.min / BIN); b < Math.round(PLOT.max / BIN); b++) {
    const y = floor - ((climate.firstShape.get(b) ?? 0) / ACROSS) * row;
    path += `L${x(b * BIN).toFixed(1)},${y.toFixed(1)}L${x((b + 1) * BIN).toFixed(1)},${y.toFixed(1)}`;
  }
  return (
    <svg className="plot" width={size.w} height={size.h} aria-hidden="true">
      <path d={path} />
      <line x1={left} x2={right} y1={floor + 3} y2={floor + 3} />
      <line x1={x(0)} x2={x(0)} y1={top - 6} y2={floor + 3} className="normal" />
      <text x={x(0) - 8} y={top + 4} textAnchor="end">
        their own normal
      </text>
      {units.ticks.map((v, i) => (
        <text key={v} x={x(v * units.degree)} y={floor + 22} textAnchor="middle">
          {v === 0 ? "0" : signed(v, 0)}
          {i === units.ticks.length - 1 ? ` ${units.name}` : ""}
        </text>
      ))}
    </svg>
  );
}

interface Size {
  w: number;
  h: number;
}
function plotBox({ w, h }: Size) {
  const width = Math.min(w - 32, 1100);
  return { left: (w - width) / 2, right: (w + width) / 2, floor: h * 0.8, top: h * (w > 820 ? 0.43 : 0.48) };
}

export default function App() {
  const framesQ = useTable("planet_frames");
  const monthsQ = useTable("planet_monthly");
  const stationsQ = useQuery(`
    with wide as (
      pivot (select station_id, 'd' || decade as d, anomaly_c from station_decades)
      on d in ('d1950', 'd1960', 'd1970', 'd1980', 'd1990', 'd2000', 'd2010', 'd2020')
      using any_value(anomaly_c)
    )
    select t.station_name as name, round(t.lat, 2) as lat, round(t.lon, 2) as lon,
           round(t.slope_c_decade, 3) as trend, t.years_covered as years,
           w.d1950, w.d1960, w.d1970, w.d1980, w.d1990, w.d2000, w.d2010, w.d2020
    from station_trends t join wide w using (station_id)
    order by t.lat, t.lon
  `);
  const countriesQ = useQuery(`
    select iso_a3, country, station_count, warming_c_decade, avg_hot_days_35c, peak_tmax_c, focus_year,
           round(lon, 1) as lon, round(lat, 1) as lat,
           ST_AsGeoJSON(ST_ReducePrecision(geom, 0.01)) as geom
    from country_warming order by country
  `);

  const climate = useMemo(
    () => (framesQ.data && monthsQ.data && stationsQ.data ? build(rows<FrameRow>(framesQ.data), rows<MonthRow>(monthsQ.data), rows<StationRow>(stationsQ.data)) : null),
    [framesQ.data, monthsQ.data, stationsQ.data],
  );
  const countries = useMemo(() => (countriesQ.data ? parseCountries(rows<CountryRow>(countriesQ.data)) : []), [countriesQ.data]);
  const error = framesQ.error ?? monthsQ.error ?? stationsQ.error ?? countriesQ.error;

  const canvas = useRef<HTMLCanvasElement>(null);
  const root = useRef<HTMLElement>(null);
  const year = useRef<HTMLElement>(null);
  const degrees = useRef<HTMLElement>(null);
  const head = useRef<HTMLDivElement>(null);
  const slider = useRef<HTMLInputElement>(null);
  const decadeText = useRef<HTMLSpanElement>(null);
  const shareText = useRef<HTMLSpanElement>(null);
  const labels = useRef<HTMLDivElement>(null);
  const sound = useRef<Sound | null>(null);
  const [engine, setEngine] = useState<Engine | null>(null);
  const [noGl, setNoGl] = useState<string | null>(null);
  const [size, setSize] = useState<Size>({ w: innerWidth, h: innerHeight });
  const [chapter, setChapter] = useState<Chapter>("hero");
  const [explore, setExplore] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [loud, setLoud] = useState(false);
  /** The way back to exuvia steps aside while the story is read, and returns on the way up. */
  const [away, setAway] = useState(false);
  const [born, setBorn] = useState(1990);
  const [units, setUnits] = useState(preferredUnits);
  const startPlace = useRef<Place | null>(null);
  const live = useRef({ chapter, explore, playing, heroAt: 0 });
  live.current.explore = explore;
  live.current.playing = playing;

  // The engine, once: it is given everything it draws up front.
  useEffect(() => {
    if (!climate || !canvas.current) return;
    let made: Engine | null = null;
    let gone = false;
    const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
    loadEarth(earth)
      .then((map) => {
        if (gone || !canvas.current) return;
        made = new Engine(canvas.current, climate, map, { ...BASE, dim: 0, dist: 9 }, calm);
        setEngine(made);
        const link = /^#at=(-?[\d.]+),(-?[\d.]+)$/.exec(location.hash);
        if (link) startPlace.current = { lat: Math.max(-90, Math.min(90, +link[1])), lon: Math.max(-180, Math.min(180, +link[2])) };
        if (link || location.hash === "#explore") setExplore(true);
      })
      .catch((e: unknown) => setNoGl(e instanceof Error ? e.message : String(e)));
    return () => {
      gone = true;
      made?.dispose();
      setEngine(null);
    };
  }, [climate]);

  useEffect(() => {
    const read = () => setSize({ w: root.current?.clientWidth || innerWidth, h: innerHeight });
    read();
    addEventListener("resize", read);
    return () => removeEventListener("resize", read);
  }, []);
  const wide = size.w > 820;

  // Scrolling picks the shot; the engine does the moving between shots.
  useEffect(() => {
    if (!engine || !climate) return;
    const box = plotBox(size);
    const clipX = (px: number) => (px / size.w) * 2 - 1;
    const perDegree = ((box.right - box.left) / (PLOT.max - PLOT.min) / size.w) * 2;
    engine.plot = { x0: clipX(box.left) - PLOT.min * perDegree, perDegree, floor: 1 - (box.floor / size.h) * 2, perRow: ((box.floor - box.top) / climate.tallest / size.h) * 2 };
    const sections = [...document.querySelectorAll<HTMLElement>("[data-chapter]")];
    const copies = sections.flatMap((s) => {
      const el = s.querySelector<HTMLElement>(".copy");
      return el ? [{ el, rest: parseFloat(getComputedStyle(el).top) }] : [];
    });
    let was = scrollY;
    const read = () => {
      if (live.current.explore) return;
      if (Math.abs(scrollY - was) > 6 || scrollY < 40) {
        setAway(scrollY > was && scrollY >= 40);
        was = scrollY;
      }
      const middle = innerHeight / 2;
      // Text is there while it rests, and fades as it comes and goes.
      for (const { el, rest } of copies) {
        const { top } = el.getBoundingClientRect();
        const away = top > rest ? (top - rest) / (innerHeight * 0.3) : (rest - top) / (innerHeight * 0.22);
        el.style.opacity = String(Math.max(0, 1 - away));
      }
      const on = sections.find((s) => s.getBoundingClientRect().bottom > middle) ?? sections[sections.length - 1];
      const r = on.getBoundingClientRect();
      const name = on.dataset.chapter as Chapter;
      const { scene, spin } = shot(name, Math.max(0, Math.min(1, (middle - r.top) / r.height)), climate, wide);
      const keepYear = engine.target.year;
      Object.assign(engine.target, BASE, { lon: engine.target.lon }, scene);
      if (name === "hero") engine.target.year = keepYear;
      engine.spin = spin ?? 0;
      engine.ringsFollow = true;
      if (name !== live.current.chapter) {
        live.current.chapter = name;
        setChapter(name);
      }
    };
    read();
    addEventListener("scroll", read, { passive: true });
    return () => removeEventListener("scroll", read);
  }, [engine, climate, size, wide, explore]);

  // What changes on every frame is written straight to the page.
  useEffect(() => {
    if (!engine || !climate) return;
    let shown = -1;
    engine.onFrame = (scene, dt) => {
      const now = live.current;
      const end = climate.lastYear;
      if (!now.explore && now.chapter === "hero") {
        // The title plays the whole record, rests on the present, and starts over.
        now.heroAt += dt;
        const t = engine.calm ? 1 : (now.heroAt % 26) / 15;
        engine.target.year = climate.firstYear + (end - climate.firstYear) * Math.min(1, t);
        if (t < 0.02 && scene.year > 1900) scene.year = climate.firstYear;
      } else if (now.playing) {
        engine.target.year = Math.min(end, engine.target.year + dt * 12);
        if (engine.target.year >= end) setPlaying(false);
      }
      const at = Math.max(0, Math.min(climate.years - 1, scene.year - climate.firstYear));
      const y = Math.round(at);
      if (head.current) head.current.style.left = `${((at + 0.5) / climate.years) * 100}%`;
      if (y !== shown) {
        shown = y;
        const v = climate.yearly[y];
        // Kept in step while it plays, so arrow keys carry on from what is shown.
        if (slider.current && now.playing) slider.current.value = String(climate.firstYear + y);
        if (year.current) year.current.textContent = String(climate.firstYear + y);
        if (degrees.current) {
          degrees.current.textContent = units.change(v, 2);
          degrees.current.style.color = heatText(v * GLOBAL_GAIN);
        }
        sound.current?.note(v);
        sound.current?.warmth(v);
      }
      const d = Math.min(DECADES.length - 1, Math.round(scene.decade));
      if (decadeText.current) decadeText.current.textContent = `${DECADES[d]}s`;
      if (shareText.current) shareText.current.textContent = `${(climate.above[d] * 100).toFixed(climate.above[d] > 0.99 ? 1 : 0)}%`;
      for (const el of labels.current?.children ?? []) {
        const { month, anomaly, stand } = (el as HTMLElement).dataset;
        const p = engine.project(engine.ringPoint(Number(month), Number(anomaly)));
        const on = Math.max(0, 1 - Math.abs(scene.stand - Number(stand)) * 3) * (scene.ring > 0.7 && (stand === "1" || scene.lat > 60) ? 1 : 0) * (p.visible ? 1 : 0);
        (el as HTMLElement).style.opacity = String(on);
        (el as HTMLElement).style.transform = `translate(${p.x}px, ${p.y}px) translate(-50%, -50%)`;
      }
    };
    return () => {
      engine.onFrame = null;
    };
  }, [engine, climate, units]);

  useEffect(() => {
    if (engine && climate) engine.setSince(changeSince(climate, born));
  }, [engine, climate, born]);

  useEffect(() => {
    document.documentElement.style.overflow = explore ? "hidden" : "";
    return () => {
      document.documentElement.style.overflow = "";
    };
  }, [explore]);

  const setYear = useCallback(
    (y: number) => {
      if (!engine || !climate) return;
      setPlaying(false);
      engine.target.year = Math.max(climate.firstYear, Math.min(climate.lastYear, y));
    },
    [engine, climate],
  );
  const togglePlay = useCallback(() => {
    if (!engine || !climate) return;
    if (!live.current.playing && engine.target.year >= climate.lastYear - 0.5) engine.scene.year = engine.target.year = climate.firstYear;
    setPlaying(!live.current.playing);
  }, [engine, climate]);
  const close = useCallback(() => {
    setExplore(false);
    setPlaying(false);
    startPlace.current = null;
    try {
      history.replaceState(null, "", location.pathname + location.search);
    } catch {
      /* no address in the workbench's sandbox */
    }
  }, []);
  const toggleSound = () => {
    if (sound.current) {
      sound.current.close();
      sound.current = null;
    } else sound.current = new Sound();
    setLoud(!!sound.current);
  };
  useEffect(() => () => sound.current?.close(), []);

  const facts = useMemo(() => {
    if (!climate) return null;
    const { months, yearly, years, firstYear, stationRows } = climate;
    let cold = 0;
    months.forEach((v, i) => v < 0 && (cold = i));
    const ranked = Array.from(yearly, (v, i) => ({ v, year: firstYear + i })).sort((a, b) => b.v - a.v);
    // The longest run for which the n warmest years are also the last n.
    let run = 1;
    for (let n = 2; n <= 40; n++) if (ranked.slice(0, n).every((r) => r.year > climate.lastYear - n)) run = n;
    const over = Array.from(months).filter((v) => v >= 1.5).length;
    const firstOver = firstYear + Math.floor(Array.from(months).findIndex((v) => v >= 1.5) / 12);
    const recent = mean(yearly, years - 10);
    const arctic = northOf(climate, 65);
    return {
      coldMonth: `${MONTH_NAMES[cold % 12]} ${firstYear + Math.floor(cold / 12)}`,
      coldAge: climate.lastYear - (firstYear + Math.floor(cold / 12)),
      run,
      over,
      firstOver,
      recent,
      arctic,
      at1950: yearly[1950 - firstYear],
      up: stationRows.filter((s) => s.trend > 0).length / stationRows.length,
      top20: ranked.slice(0, 20).map((r) => r.year),
      fastest: stationRows.reduce((a, b) => (b.trend > a.trend ? b : a)),
    };
  }, [climate]);

  const life = useMemo(() => {
    if (!climate || !facts) return null;
    const [from, to] = around(climate, born);
    const rise = facts.recent - mean(climate.yearly, from, to);
    return { rise, share: rise / facts.recent, hot: facts.top20.filter((y) => y >= born).length };
  }, [climate, facts, born]);

  if (error) return <p className="failed">{error}</p>;
  const count = (n: number) => n.toLocaleString("en-US");

  return (
    <main ref={root} className={`planet${explore ? " exploring" : ""}${engine ? " ready" : ""}`} data-at={chapter}>
      <canvas ref={canvas} aria-label="The Earth, coloured by how much each place has warmed" role="img" />

      <header className={away && !explore && chapter !== "made" ? "away" : undefined}>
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
              {climate && !explore && (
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
              <a href="https://exuvia.run/examples/climate-warming/">Build your own</a>
            </div>
          </div>
        )}
        <nav>
          <button onClick={toggleSound} aria-pressed={loud}>
            {loud ? "Sound on" : "Sound off"}
          </button>
          {engine && (
            <button className="solid" onClick={explore ? close : () => setExplore(true)}>
              {explore ? "Back to the story" : "Explore the globe"}
            </button>
          )}
        </nav>
      </header>

      {climate && (
        <div ref={labels} className="ring-labels" aria-hidden="true">
          {["Jan", "Apr", "Jul", "Oct"].map((m, i) => (
            <span key={m} data-month={climate.months.length - (climate.months.length % 12) + 120 + i * 3} data-anomaly="0" data-stand="0">
              {m}
            </span>
          ))}
          <span className="strong" data-month={climate.months.length - (climate.months.length % 12) + 122} data-anomaly="1.8" data-stand="1">
            {units.limit}
          </span>
          <span data-month="6" data-anomaly="0.35" data-stand="1">
            {climate.firstYear}
          </span>
        </div>
      )}

      {climate && facts && life ? (
        <article aria-hidden={explore} inert={explore}>
          <Copy at="hero" tall={1.5}>
            <h1>Every month since {climate.firstYear}</h1>
            <p>
              {count(climate.months.length)} months of the whole planet’s temperature, read from ships, buoys and weather stations. Each ring around the Earth is one year. Dark is normal. Bright is heat.
            </p>
            <p className="scroll">Scroll to run them</p>
          </Copy>
          <Copy at="wobble" tall={2.4}>
            <h2>For a century, it wobbles</h2>
            <p>
              Warm years and cold years come and go, and they cancel out. By 1950 the planet is {units.change(facts.at1950, 2)} from where it began: a hundred years, and almost nothing to show for it.
            </p>
          </Copy>
          <Copy at="climb" tall={3}>
            <h2>Then it stops coming back</h2>
            <p>
              The last month cooler than the 1850–1900 average was {facts.coldMonth}. If you are under {facts.coldAge}, you have never lived through one.
            </p>
            <p>The {facts.run} warmest years on record are the last {facts.run}.</p>
          </Copy>
          <Copy at="rings" tall={1.8}>
            <h2>One ring a year, one lap per twelve months</h2>
            <p>
              Like a tree, read from the inside out. The quiet dust at the centre is the nineteenth century. The fire at the rim is the last {facts.run} years.
            </p>
          </Copy>
          <Copy at="stand" tall={2}>
            <h2>Stand the rings on end</h2>
            <p>Now height is time, and distance from the axis is heat. The months climb, and the circle opens.</p>
            <p>
              The thin line at the top is {units.limitText}, the long-term limit in the Paris Agreement. {count(facts.over)} single months have crossed it, all since {facts.firstOver}.
            </p>
          </Copy>
          <Copy at="stations" tall={2}>
            <h2>{count(climate.stationRows.length)} thermometers agree</h2>
            <p>Each spike is one weather station with at least 40 years of readings. The taller it stands, the faster that place is warming.</p>
            <p>{(facts.up * 100).toFixed(1)}% of them point up.</p>
          </Copy>
          <Copy at="arctic" tall={1.8}>
            <h2>The top of the world goes first</h2>
            <p>
              North of 65° the last ten years average {units.change(facts.arctic)}, {(facts.arctic / facts.recent).toFixed(1)} times the planet’s {units.change(facts.recent)}. White ice reflects sunlight. The dark water under it does not.
            </p>
          </Copy>
          <Copy at="shift" tall={5} wide>
            <h2>
              In the <span ref={decadeText}>1950s</span>, <span ref={shareText} /> of stations ran warmer than their own normal
            </h2>
            <p>Every dot is one of those stations, placed by how far its decade was from its 1961–1990 average. The outline is where they stood in the 1950s.</p>
          </Copy>
          <Copy at="life" tall={2.2}>
            <h2>Your part of it</h2>
            <label className="born">
              <span>
                I was born in <b>{born}</b>
              </span>
              <input type="range" min={1930} max={climate.lastYear - 14} value={born} onChange={(e) => setBorn(+e.target.value)} />
            </label>
            <p>
              Since then the planet has warmed <b style={{ color: heatText(life.rise * GLOBAL_GAIN) }}>{units.change(life.rise).slice(1)}</b>. That is {life.share >= 0.995 ? "all" : `${Math.round(life.share * 100)}%`} of the warming since {climate.firstYear}, and you were here for {life.hot === 20 ? "all 20 hottest years" : `${life.hot} of the 20 hottest years`}.
            </p>
            <p>The globe now shows how much each place has changed in your lifetime.</p>
          </Copy>
          <Copy at="yours" tall={1.4} wide>
            <h2>Find your own corner of it</h2>
            <p>Turn the globe, run the years, and click anywhere on land or sea for its {climate.years}-year history.</p>
            <button className="solid big" onClick={() => setExplore(true)} disabled={!engine}>
              Explore the globe
            </button>
          </Copy>
          <section id="made" data-chapter="made" className="made">
            <Film />
            <h2>This page has no server</h2>
            <p>
              It is an exuvia project: eleven Python and SQL files that fetch the public record, and a React view that draws it. Every Monday a free GitHub Action runs the files and publishes the result as static pages. The globe is WebGL written for this page, with no graphics library.
            </p>
            <ol className="graph">
              <li>
                <b>planet_grid.py</b> NOAAGlobalTemp v6.1, land and ocean, {count(climate.months.length * 2592)} readings
              </li>
              <li>
                <b>planet_monthly.sql</b> the planet’s mean for each month, against 1850–1900
              </li>
              <li>
                <b>planet_frames.py</b> one map a year, packed for a 3D texture
              </li>
              <li>
                <b>station_trends.py</b> a fitted trend for each station in NOAA’s GHCN-Monthly v4
              </li>
              <li>
                <b>station_decades.sql</b> how the stations move, decade by decade
              </li>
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
              <a href="https://github.com/rlancer/exuvia/tree/main/examples/climate_warming">Read the source</a>
              <a href="https://exuvia.run/docs/data-sources/">Connect your own data</a>
              <a href="https://exuvia.run/docs/deploy-free/">Publish one like it</a>
              <a href="https://exuvia.run/examples/climate-warming/">Build your own</a>
            </p>
            <p className="quiet">
              Degrees are against 1850–1900 unless the text says otherwise. {climate.lastMonths < 12 ? `${climate.lastYear} covers January to ${MONTH_NAMES[climate.lastMonths - 1]}. ` : ""}Readings were sparse in the nineteenth century, most of all in the far south, and NOAA reconstructs what is missing, so early maps are less certain than late ones. Stations are not spread evenly: North America and Europe have most of them. Relief and city lights: NASA. Coastlines and borders: Natural Earth.
            </p>
          </section>
        </article>
      ) : (
        <div className="loading">
          <h1>Every month since 1850</h1>
          <p>Loading the record…</p>
        </div>
      )}

      {climate && chapter === "shift" && !explore && engine && <ShiftFrame climate={climate} size={size} units={units} />}

      {climate && (
        <footer>
          <p className="now">
            <strong ref={year}>{climate.firstYear}</strong>
            <span ref={degrees} />
          </p>
          <div className="timeline">
            <Stripes climate={climate} />
            <div ref={head} className="head" />
            {explore && (
              <input ref={slider} type="range" aria-label="Year" min={climate.firstYear} max={climate.lastYear} step={1} defaultValue={climate.lastYear} onInput={(e) => setYear(+e.currentTarget.value)} />
            )}
          </div>
          <Key
            global={chapter === "rings" || chapter === "stand"}
            units={units}
            onUnits={(u) => {
              keepUnits(u);
              setUnits(u);
            }}
          />
        </footer>
      )}

      {explore && engine && climate && root.current && (
        <Explore engine={engine} climate={climate} units={units} countries={countries} stage={root.current} start={startPlace.current} onYear={setYear} playing={playing} onPlay={togglePlay} onClose={close} />
      )}
      {noGl && <p className="failed">The globe needs WebGL2, which this browser would not start. The story and the timeline still work. ({noGl})</p>}
    </main>
  );
}

const FILM = "xyVGri4ct10";
/** The film of how it was made. Nothing is asked of YouTube until it is played, and inside the workbench's sandbox no external image is requested at all. */
function Film() {
  const embedded = window.parent !== window;
  const [playing, setPlaying] = useState(false);
  const [poster, setPoster] = useState(!embedded);
  if (playing) return <iframe className="film" src={`https://www.youtube-nocookie.com/embed/${FILM}?autoplay=1&rel=0`} title="How it was made" allow="autoplay; encrypted-media; picture-in-picture; fullscreen" referrerPolicy="strict-origin-when-cross-origin" allowFullScreen />;
  return (
    <a
      className={poster ? "film" : "film film-link"}
      href={`https://youtu.be/${FILM}`}
      target="_blank"
      rel="noreferrer"
      onClick={(e) => {
        // The workbench's sandbox has no room for a player: there the link opens YouTube.
        if (embedded || e.ctrlKey || e.metaKey || e.shiftKey) return;
        e.preventDefault();
        setPlaying(true);
      }}
    >
      {poster && <img src={`https://i.ytimg.com/vi/${FILM}/maxresdefault.jpg`} alt="" loading="lazy" onError={() => setPoster(false)} />}
      <span>
        <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true">
          <path d="M6 3.5v17l14-8.5z" fill="currentColor" />
        </svg>
        Watch how it was made <i>1:53</i>
      </span>
    </a>
  );
}

/** What the colours mean, on the scale of what is being shown. */
function Key({ global, units, onUnits }: { global: boolean; units: Units; onUnits: (units: Units) => void }) {
  const [from, to] = global ? units.globalScale : units.scale;
  const gain = (global ? GLOBAL_GAIN : 1) * units.degree;
  const stops = Array.from({ length: 17 }, (_, i) => heatCss((from + ((to - from) * i) / 16) * gain, 0.02));
  return (
    <div className="key" style={{ "--ramp": `linear-gradient(90deg, ${stops.join(",")})` } as CSSProperties}>
      <span>{signed(from, from % 1 ? 1 : 0)}</span>
      <i />
      <span>{signed(to, 0)}</span>
      <div className="units" role="group" aria-label="Degrees in">
        {[FAHRENHEIT, CELSIUS].map((u) => (
          <button key={u.name} aria-pressed={u === units} onClick={() => onUnits(u)}>
            {u.name}
          </button>
        ))}
      </div>
    </div>
  );
}
