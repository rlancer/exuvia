import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { rows, useQuery, useTable } from "exuvia";
import type { Archive, CupRow, PackRow, ReignRow, TeamRow } from "./data";
import {
  REACH,
  STEP,
  TOP_SCORE,
  arcs,
  count,
  crownLine,
  dateOf,
  dateText,
  dots,
  find,
  firstAbroad,
  goalsByDecade,
  lastBy,
  ratingAfter,
  scoreAt,
  scoreText,
  teamFacts,
  teamLine,
  unpack,
  xOf,
  xOfYear,
  yOf,
  yearOf,
} from "./data";
import type { Arc, Line, Scene } from "./engine";
import { Engine, frame } from "./engine";
import { Explore } from "./Explore";
import { MARK } from "./mark";
import { Facts } from "./parts";
import { inkOn, shirt } from "./shirts";
import "./font.css";
import "./styles.css";

type Chapter = "hero" | "first" | "abroad" | "rule" | "crown" | "upset" | "scores" | "final" | "yours" | "made";
const FLAT: Scene = { cx: 8, cy: 0.5, dist: 20, tilt: 0, yaw: 0, sx: 0, sy: 0, now: 16, drop: 0, grid: 0, era: 1, chalk: 0.55, dots: 0.55, lines: 0, arcs: 0 };
const IN_WORKBENCH = typeof location !== "undefined" && location.protocol === "about:";
const WORKBENCH =
  typeof location !== "undefined" && /^\/demos\/world-soccer(\/|$)/.test(location.pathname)
    ? "./workbench/"
    : "https://exuvia.run/demos/world-soccer/workbench/";

/** The matches and spells the story stops at. */
interface Story {
  first: number;
  abroad: number;
  upset: number;
  final: number;
  upsetRow: CupRow;
  finalRow: CupRow;
  /** World Cup results less expected than the story's, the least expected first. */
  bigger: CupRow[];
  held: { team: string; days: number }[];
  best: TeamRow;
  goals: Map<number, number>;
  common: { home: number; away: number; matches: number };
}

function tell(r: Archive, reigns: ReignRow[], cup: CupRow[]): Story {
  const upsetRow = cup.find((m) => m.match_date.startsWith("1950-06-29") && m.winner === "United States")!;
  const finalRow = cup.find((m) => m.match_date.startsWith("2026-07-19"))!;
  const days = new Map<string, number>();
  for (const s of reigns) days.set(s.team, (days.get(s.team) ?? 0) + s.days);
  const scores = new Map<number, number>();
  for (let i = 0; i < r.count; i++) {
    const k = r.homeScore[i] * 100 + r.awayScore[i];
    scores.set(k, (scores.get(k) ?? 0) + 1);
  }
  const [k, matches] = [...scores].reduce((a, b) => (b[1] > a[1] ? b : a));
  return {
    first: 0,
    abroad: firstAbroad(r),
    upset: find(r, upsetRow.match_date, upsetRow.home_team),
    final: find(r, finalRow.match_date, finalRow.home_team),
    upsetRow,
    finalRow,
    bigger: cup.filter((m) => m.winner_expected != null && m.winner_expected < upsetRow.winner_expected!).sort((a, b) => a.winner_expected! - b.winner_expected!),
    held: [...days].map(([team, d]) => ({ team, days: d })).sort((a, b) => b.days - a.days),
    best: r.teams.reduce((a, b) => ((b.best_rating ?? 0) > (a.best_rating ?? 0) ? b : a)),
    goals: goalsByDecade(r),
    common: { home: Math.floor(k / 100), away: k % 100, matches },
  };
}

type Part = [number, number, number, number];
/** The box round one match, with room for what the two teams did before it. */
const around = (r: Archive, i: number, back: number, ahead: number, under = 0.4): Part => {
  const [h, a] = [yOf(r.homeAfter[i]), yOf(r.awayAfter[i])];
  return [r.x[i] - back, Math.min(h, a) - under, r.x[i] + ahead, Math.max(h, a) + 0.5];
};

/** What each chapter shows, `p` of the way through it. */
function shot(chapter: Chapter, p: number, r: Archive, s: Story, crown: Float32Array, mine: number, wide: boolean, aspect: number): Partial<Scene> {
  const part: Part = wide ? [0.46, 0.14, 0.97, 0.9] : [0.04, 0.1, 0.96, 0.47];
  const [x0, y0, x1, y1] = r.field;
  switch (chapter) {
    case "hero":
      return { ...frame([x0 + 0.6, y0, x1 - 0.6, y1], wide ? [0, 0.3, 1, 1.02] : [-0.55, 0.42, 1.55, 0.95], aspect), tilt: 57, drop: 0.22, chalk: 0.85, dots: 0.62 };
    case "first":
      return { ...frame([0.05, -0.75, 1.55, 0.75], part, aspect), tilt: 34, chalk: 0.35, now: r.x[s.first] + 0.02 + Math.max(0, p - 0.4) * 2.2, drop: 0.015, dots: 1, lines: 1 };
    case "abroad":
      return { ...frame(around(r, s.abroad, 1.15, 0.35), part, aspect), tilt: 30, chalk: 0.35, now: r.x[s.abroad] + 0.02, drop: 0.015, dots: 1, lines: 1, arcs: 1 };
    case "rule":
      return { ...frame([xOfYear(1900), -0.7, xOfYear(1932), 1.8], part, aspect), now: xOfYear(1901) + Math.min(1, p * 1.5) * (xOf("1930-08-01") - xOfYear(1901)), drop: 0.06, dots: 0.4, lines: 1 };
    case "crown": {
      const now = xOfYear(1878.3) + Math.min(1, Math.max(0, (p - 0.08) / 0.8)) * (r.end - xOfYear(1878.3));
      let y = crown[1];
      for (let i = 0; i < crown.length && crown[i] <= now; i += 2) y = crown[i + 1];
      const span = wide ? 2.6 : 1.7;
      return { ...frame([now - span, y - 1.5, now + 0.25, y + 0.55], part, aspect), now, drop: 0.06, dots: 0.42, lines: 1 };
    }
    case "upset":
      return { ...frame(around(r, s.upset, 1.1, 0.5), part, aspect), tilt: 30, chalk: 0.35, now: r.x[s.upset] + 0.004, drop: 0.003, dots: 0.3, lines: 1, arcs: 1 };
    case "scores": {
      const middle = (y0 + y1) / 2;
      const half = ((TOP_SCORE + 1) / 2) * STEP;
      const mid = x1 / 2;
      const last = Math.floor(r.end);
      return {
        ...frame([mid - half, middle - half, mid + half, middle + half], wide ? [0.43, 0.08, 0.99, 0.95] : [0.02, 0.09, 0.98, 0.52], aspect),
        now: r.end + 0.3,
        grid: 1,
        chalk: 0,
        era: Math.round(1 + Math.min(1, Math.max(0, (p - 0.2) / 0.6)) * (last - 1)),
      };
    }
    case "final":
      return { ...frame(around(r, s.final, 0.9, 0.3, 1.2), part, aspect), tilt: 30, chalk: 0.35, now: r.x[s.final] + 0.004, drop: 0.003, dots: 0.3, lines: 1, arcs: 1 };
    case "yours": {
      const from = r.x[r.matchesOf[mine][0]];
      return { ...frame([Math.min(from, r.end - 1.5) - 0.2, y0 + 0.9, r.end + 0.1, y1 - 0.6], wide ? [0.42, 0.24, 0.9, 0.98] : [0.06, 0.14, 0.9, 0.48], aspect), tilt: 54, yaw: -12, now: r.end + 0.13, dots: 0.13, lines: 1, arcs: 1 };
    }
    case "made":
      return { ...frame(r.field, wide ? [0.1, 0.3, 1.1, 1.05] : [-0.55, 0.42, 1.55, 0.95], aspect), tilt: 57, now: r.end + 0.1, dots: 0.35, chalk: 0.5 };
  }
}

/** The teams whose lines are named where they end. */
const named = (chapter: Chapter, r: Archive, s: Story, mine: string): string[] => {
  const of = (i: number) => [r.teams[r.home[i]].team, r.teams[r.away[i]].team];
  if (chapter === "first") return of(s.first);
  if (chapter === "abroad") return [...of(s.first), ...of(s.abroad)];
  if (chapter === "rule") return ["Uruguay"];
  if (chapter === "upset") return of(s.upset);
  if (chapter === "final") return of(s.final);
  return chapter === "yours" ? [mine] : [];
};

function Copy({ at, tall = 1.7, children }: { at: Chapter; tall?: number; children: ReactNode }) {
  return (
    <section data-chapter={at} style={{ height: `${tall * 100}vh` }}>
      <div className="copy">{children}</div>
    </section>
  );
}

const dress = (el: HTMLElement, team: string) => {
  const [main, trim] = shirt(team);
  el.textContent = team;
  el.style.background = main;
  el.style.color = inkOn(main);
  el.style.boxShadow = `inset 0 -0.14em ${trim}`;
};

/** A score that stays on one line. */
const Score = ({ a, b }: { a: number; b: number }) => (
  <span className="nowrap">
    {a}–{b}
  </span>
);
const ordinal = (n: number) => ["", "", "second-", "third-", "fourth-", "fifth-"][n] ?? `${n}th-`;
const list = (parts: string[]) => (parts.length < 2 ? parts.join("") : `${parts.slice(0, -1).join(", ")} and ${parts[parts.length - 1]}`);
const percent = (v: number) => `${Math.round(v * 100)}%`;

/** Something written on the field. */
interface Mark {
  key: string;
  x: number;
  y: number;
  z?: number;
  text: ReactNode;
  className: string;
  /** Shown while the scene is like this. */
  on: (s: Scene) => boolean;
}

export default function App() {
  const packQ = useTable("match_pack");
  const teamsQ = useQuery(`
    select team, rank, played, won, drawn, lost, goals_for, goals_against, best_rating, strftime(best_date, '%Y-%m-%d') as best_date
    from teams order by team
  `);
  const reignsQ = useQuery(`
    select team, strftime(since, '%Y-%m-%d') as since, strftime(until, '%Y-%m-%d') as until, days
    from number_one order by since
  `);
  const cupQ = useQuery(`
    select match_id, strftime(match_date, '%Y-%m-%d') as match_date, home_team, away_team, home_score, away_score, city, winner, winner_expected,
           concat_ws(', ', home_scorers, away_scorers) as scorers
    from world_cup order by match_id
  `);
  const r = useMemo(() => (packQ.data && teamsQ.data ? unpack(rows<PackRow>(packQ.data)[0], rows<TeamRow>(teamsQ.data)) : null), [packQ.data, teamsQ.data]);
  const reigns = useMemo(() => (reignsQ.data ? rows<ReignRow>(reignsQ.data) : null), [reignsQ.data]);
  const cup = useMemo(() => (cupQ.data ? rows<CupRow>(cupQ.data) : null), [cupQ.data]);
  const story = useMemo(() => (r && reigns && cup ? tell(r, reigns, cup) : null), [r, reigns, cup]);
  const crown = useMemo(() => (r && reigns ? crownLine(r, reigns) : null), [r, reigns]);
  const error = packQ.error ?? teamsQ.error ?? reignsQ.error ?? cupQ.error;

  const canvas = useRef<HTMLCanvasElement>(null);
  const bug = useRef<HTMLDivElement>(null);
  const year = useRef<HTMLElement>(null);
  const holder = useRef<HTMLSpanElement>(null);
  const tips = useRef<HTMLDivElement>(null);
  const crownYear = useRef<HTMLSpanElement>(null);
  const crownTeam = useRef<HTMLSpanElement>(null);
  const era = useRef<HTMLSpanElement>(null);
  const eraGoals = useRef<HTMLSpanElement>(null);
  const marksAt = useRef<HTMLDivElement>(null);
  const [engine, setEngine] = useState<Engine | null>(null);
  const [noGl, setNoGl] = useState<string | null>(null);
  const [size, setSize] = useState({ w: innerWidth, h: innerHeight });
  const [chapter, setChapter] = useState<Chapter>("hero");
  const [explore, setExplore] = useState<string[] | null>(null);
  const [away, setAway] = useState(false);
  const [mine, setMine] = useState("United States");
  const live = useRef({ chapter, exploring: false, heroAt: 0, mine });
  live.current.exploring = !!explore;
  live.current.mine = mine;
  const wide = size.w > 820;

  useEffect(() => {
    if (!r || !canvas.current) return;
    let made: Engine | null = null;
    try {
      made = new Engine(canvas.current, dots(r), r.field, { ...FLAT, tilt: 57, now: 0, chalk: 0 }, matchMedia("(prefers-reduced-motion: reduce)").matches);
      setEngine(made);
      const link = /^#teams=(.+)$/.exec(location.hash);
      const named = link ? decodeURIComponent(link[1]).split(",").filter((t) => r.index.has(t)) : [];
      if (named.length) setExplore(named.slice(0, 4));
      else if (location.hash === "#explore") setExplore(["United States", "Mexico"]);
    } catch (e) {
      setNoGl(e instanceof Error ? e.message : String(e));
    }
    return () => {
      made?.dispose();
      setEngine(null);
    };
  }, [r]);

  useEffect(() => {
    const read = () => setSize({ w: document.documentElement.clientWidth, h: innerHeight });
    read();
    addEventListener("resize", read);
    return () => removeEventListener("resize", read);
  }, []);

  // Scrolling picks the shot; the engine does the moving between shots.
  useEffect(() => {
    if (!engine || !r || !story || !crown) return;
    const sections = [...document.querySelectorAll<HTMLElement>("[data-chapter]")];
    const copies = sections.flatMap((s) => {
      const el = s.querySelector<HTMLElement>(".copy");
      return el ? [{ el, rest: parseFloat(getComputedStyle(el).top) }] : [];
    });
    const team = r.index.get(mine)!;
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
      const on = sections.find((s) => s.getBoundingClientRect().bottom > middle) ?? sections[sections.length - 1];
      const box = on.getBoundingClientRect();
      const name = on.dataset.chapter as Chapter;
      const keep = engine.target.now;
      Object.assign(engine.target, FLAT, shot(name, Math.max(0, Math.min(1, (middle - box.top) / box.height)), r, story, crown.points, team, wide, size.w / size.h));
      if (name === "hero") engine.target.now = keep;
      if (name !== live.current.chapter) {
        live.current.chapter = name;
        setChapter(name);
      }
    };
    read();
    addEventListener("scroll", read, { passive: true });
    return () => removeEventListener("scroll", read);
  }, [engine, r, story, crown, size, wide, explore, mine]);

  // The lines and balls of the chapter on screen.
  useEffect(() => {
    if (!engine || !r || !story || !crown || explore) return;
    const of = (i: number): Line[] => [r.home[i], r.away[i]].map((t) => teamLine(r, r.teams[t].team, 5));
    const ball = (i: number): Arc[] => {
      const [h, a] = [yOf(r.homeAfter[i]), yOf(r.awayAfter[i])];
      const homeWon = r.homeScore[i] > r.awayScore[i];
      // A few strands side by side, so that the one ball that matters is not a hairline.
      return [-0.004, -0.002, 0, 0.002, 0.004].map((dx) => ({ x: r.x[i] + dx, from: homeWon ? a : h, to: homeWon ? h : a, height: 0.35 + Math.abs(h - a) * 0.25, tint: [1, 0.86, 0.1, 1] }));
    };
    if (chapter === "first" || chapter === "abroad") engine.setLines(named(chapter, r, story, mine).map((t) => teamLine(r, t, 5)));
    else if (chapter === "rule") engine.setLines([teamLine(r, "Uruguay", 6)]);
    else if (chapter === "crown") engine.setLines([crown]);
    else if (chapter === "upset") engine.setLines(of(story.upset));
    else if (chapter === "final") engine.setLines(of(story.final));
    else if (chapter === "yours") engine.setLines([teamLine(r, mine, 5)]);
    if (chapter === "abroad") engine.setArcs(ball(story.abroad));
    else if (chapter === "upset") engine.setArcs(ball(story.upset));
    else if (chapter === "final") engine.setArcs(ball(story.final));
    else if (chapter === "yours") engine.setArcs(arcs(r, r.index.get(mine)!));
  }, [engine, r, story, crown, chapter, explore, mine]);

  const marks = useMemo<Mark[]>(() => {
    if (!r || !story) return [];
    const flat = (s: Scene) => s.grid < 0.3;
    const out: Mark[] = Array.from({ length: r.field[2] }, (_, d) => ({
      key: `d${d}`,
      x: d + 0.5,
      y: r.field[1] + 0.22,
      text: `${1870 + d * 10}s`,
      className: "decade",
      on: flat,
    }));
    const board = (key: string, i: number, when: Chapter): Mark => ({
      key,
      x: r.x[i],
      y: Math.max(yOf(r.homeAfter[i]), yOf(r.awayAfter[i])) + 0.12,
      z: 0.1,
      text: (
        <>
          <b>{scoreText(r, i)}</b>
          {dateOf(r.day[i])}
        </>
      ),
      className: "board",
      on: () => live.current.chapter === when,
    });
    out.push(board("first", story.first, "first"), board("abroad", story.abroad, "abroad"), board("upset", story.upset, "upset"), board("final", story.final, "final"));
    const per = new Map<number, number>();
    for (let i = 0; i < r.count; i++) {
      const k = Math.min(TOP_SCORE, r.homeScore[i]) * 10 + Math.min(TOP_SCORE, r.awayScore[i]);
      per.set(k, (per.get(k) ?? 0) + 1);
    }
    for (const [k, n] of per) {
      const [h, a] = [Math.floor(k / 10), k % 10];
      const [x, y] = scoreAt(r, h, a);
      out.push({ key: `s${k}`, x, y: y - REACH * Math.sqrt(n) - 0.09, text: `${h}${h === TOP_SCORE ? "+" : ""}–${a}${a === TOP_SCORE ? "+" : ""}`, className: "score", on: (s) => s.grid > 0.75 });
    }
    return out;
  }, [r, story]);

  // What changes on every frame is written straight to the page.
  useEffect(() => {
    if (!engine || !r || !reigns || !story || !crown) return;
    const starts = reigns.map((s) => xOf(s.since));
    let shownYear = -1;
    let shownTeam = "";
    let shownEra = -1;
    engine.onFrame = (scene, dt) => {
      const now = live.current;
      if (!now.exploring && now.chapter === "hero") {
        // The title plays the whole record, rests on the present, and starts over.
        now.heroAt += dt;
        const t = engine.calm ? 1 : (now.heroAt % 30) / 18;
        engine.target.now = 0.2 + (r.end + 0.3 - 0.2) * Math.min(1, t);
        if (t < 0.02 && scene.now > 2) scene.now = 0;
      }
      const at = Math.min(scene.now, r.end);
      const y = yearOf(Math.max(at, r.x[0]));
      if (y !== shownYear) {
        shownYear = y;
        for (const el of [year.current, crownYear.current]) if (el) el.textContent = String(y);
      }
      let k = -1;
      while (k + 1 < starts.length && starts[k + 1] <= at) k++;
      const team = k < 0 ? "" : reigns[k].team;
      if (team !== shownTeam) {
        shownTeam = team;
        for (const el of [holder.current, crownTeam.current]) if (el && team) dress(el, team);
      }
      if (bug.current) bug.current.dataset.held = String(!!team);
      const ends = now.exploring ? [] : now.chapter === "crown" ? [team] : named(now.chapter, r, story, now.mine);
      const taken: number[] = [];
      [...(tips.current?.children ?? [])].forEach((child, n) => {
        const el = child as HTMLElement;
        const id = r.index.get(ends[n] ?? "");
        const i = id === undefined ? -1 : r.matchesOf[id][lastBy(r, id, at)];
        // Not before its first match.
        if (id === undefined || r.x[i] > at) {
          el.style.opacity = "0";
          return;
        }
        if (el.textContent !== ends[n]) dress(el, ends[n]);
        const p = engine.project(now.chapter === "crown" ? at : r.x[i], yOf(ratingAfter(r, i, id)));
        while (taken.some((t) => Math.abs(t - p.y) < 30)) p.y += 6;
        taken.push(p.y);
        el.style.opacity = p.visible && scene.lines > 0.5 ? "1" : "0";
        el.style.transform = `translate(${Math.min(p.x + 14, innerWidth - el.offsetWidth - 22)}px, ${p.y}px) translate(0, -50%)`;
      });
      const e = Math.round(scene.era);
      if (e !== shownEra) {
        shownEra = e;
        if (era.current) era.current.textContent = `${1870 + e * 10}s`;
        if (eraGoals.current) eraGoals.current.textContent = (story.goals.get(e) ?? 0).toFixed(1);
      }
      const els = marksAt.current?.children;
      // On a small field, only as many decades as there is room for.
      const middle = engine.project(8, r.field[1]);
      const every = Math.max(1, Math.ceil(46 / Math.max(1, engine.project(9, r.field[1]).x - middle.x)));
      // Zoomed in, the near edge of the field is out of sight: the decades stay at the foot of the chart, each in the part of its stripe that shows.
      const panel = now.exploring ? document.querySelector(".explore aside")?.getBoundingClientRect() : undefined;
      const beside = panel && panel.left > 0;
      const right = beside ? panel.left : innerWidth;
      const foot = (panel && !beside ? panel.top : innerHeight) - 18;
      if (els)
        marks.forEach((m, n) => {
          const el = els[n] as HTMLElement;
          const p = engine.project(m.x, m.y, m.z);
          const decade = m.className === "decade";
          if (decade && panel) {
            const from = Math.max(0, engine.project(m.x - 0.5, m.y).x);
            const to = Math.min(right, engine.project(m.x + 0.5, m.y).x);
            p.x = (from + to) / 2;
            p.y = Math.min(p.y, foot);
            p.visible = to - from > (every > 1 ? 0 : 40);
          }
          const on = p.visible && m.on(scene) && (decade ? n % every === 0 : !now.exploring);
          el.style.opacity = on ? "1" : "0";
          if (on) el.style.transform = `translate(${p.x}px, ${p.y}px) translate(-50%, ${m.className === "board" ? "-130%" : "-50%"})`;
        });
    };
    return () => {
      engine.onFrame = null;
    };
  }, [engine, r, reigns, story, crown, marks]);

  useEffect(() => {
    document.documentElement.style.overflow = explore ? "hidden" : "";
    return () => {
      document.documentElement.style.overflow = "";
    };
  }, [explore]);

  const link = useCallback((teams: string[] | null) => {
    setExplore(teams);
    try {
      history.replaceState(null, "", teams ? `#teams=${encodeURIComponent(teams.join(","))}` : location.pathname + location.search);
    } catch {
      /* no address in the workbench's sandbox */
    }
  }, []);

  const facts = useMemo(() => (r ? teamFacts(r, mine) : null), [r, mine]);
  const names = useMemo(() => r?.teams.map((t) => t.team) ?? [], [r]);

  if (error) return <p className="failed">{error}</p>;
  return (
    <main className={`ground${explore ? " exploring" : ""}${engine ? " ready" : ""}`} data-at={chapter}>
      <canvas ref={canvas} role="img" aria-label="A soccer field where every stripe of grass is a decade and every match since 1872 is a mark" />
      <div className="shade" aria-hidden="true" />
      <div ref={marksAt} className="marks" aria-hidden="true">
        {marks.map((m) => (
          <span key={m.key} className={m.className}>
            {m.text}
          </span>
        ))}
      </div>
      <div ref={tips} className="ends" aria-hidden="true">
        {[0, 1, 2, 3].map((n) => (
          <span key={n} className="plate" />
        ))}
      </div>

      <header className={away && !explore && chapter !== "made" ? "away" : undefined}>
        {IN_WORKBENCH ? <span /> : (
          <div className="site">
            <a className="brand" href="https://exuvia.run/">
              <svg viewBox="0 0 32 32" width="26" height="26" strokeWidth="0.6" strokeLinejoin="round" aria-hidden="true">
                {MARK.map(([d]) => (
                  <path key={d} d={d} fill="currentColor" stroke="#14532d" />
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
              {r && !explore && (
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
              <a href="https://exuvia.run/examples/world-soccer/">Build your own</a>
            </div>
          </div>
        )}
        {engine && (
          <button className="solid" onClick={() => link(explore ? null : [mine, mine === "Mexico" ? "United States" : "Mexico"])}>
            {explore ? "Back to the story" : "Compare teams"}
          </button>
        )}
      </header>

      {r && story && facts ? (
        <article aria-hidden={!!explore} inert={!!explore}>
          <Copy at="hero" tall={1.5}>
            <h1>Every match since 1872</h1>
            <p>
              {count(r.count)} soccer matches between men’s national teams. Each stripe of grass is ten years. Each match is two dots, one for each team, and the better the team, the farther up the field.
            </p>
            <p className="scroll">Scroll to kick off</p>
          </Copy>
          <Copy at="first" tall={2}>
            <h2>The first one ended {r.homeScore[story.first]}–{r.awayScore[story.first]}</h2>
            <p>Scotland hosted England in Glasgow on {dateOf(r.day[story.first])}.</p>
            <p>For the next {Math.round((r.x[story.abroad] - r.x[story.first]) * 10)} years, every match on record had a British team in it.</p>
          </Copy>
          <Copy at="abroad">
            <h2>Then came New Jersey</h2>
            <p>The first match on record without a British team was played in Newark, on {dateOf(r.day[story.abroad])}. Canada beat the United States <Score a={Math.max(r.homeScore[story.abroad], r.awayScore[story.abroad])} b={Math.min(r.homeScore[story.abroad], r.awayScore[story.abroad])} />.</p>
          </Copy>
          <Copy at="rule" tall={2.2}>
            <h2>Win, and you move up the field</h2>
            <p>Every team starts with 1500 points. The winner of a match takes points from the loser: a few when everyone saw it coming, a lot when nobody did. A World Cup match counts three times as much as a friendly.</p>
            <p>This is Uruguay, on its way to winning the first World Cup in 1930.</p>
          </Copy>
          <Copy at="crown" tall={7}>
            <h2 className="crown">
              <span ref={crownYear}>1878</span>
              <span ref={crownTeam} className="plate" />
            </h2>
            <p>The line follows whoever was the best in the world, in that team’s colors.</p>
            <p>
              {story.held.length} teams have been number one. {story.held[0].team} has held it longest, {Math.round(story.held[0].days / 365.25)} years in all, then {story.held[1].team} with {Math.round(story.held[1].days / 365.25)}.
            </p>
          </Copy>
          <Copy at="upset" tall={2}>
            <h2>United States 1, England 0</h2>
            <p>
              {story.upsetRow.city}, Brazil, {dateText(story.upsetRow.match_date)}. The ratings gave the United States {percent(story.upsetRow.winner_expected!)} of the points. Joe Gaetjens scored in the 38th minute.
            </p>
            <p>
              It is still the {ordinal(story.bigger.length + 1)}biggest upset in World Cup history.
              {story.bigger.length > 0 && ` Only ${list(story.bigger.map((m) => `${m.winner} over ${m.winner === m.home_team ? m.away_team : m.home_team} (${m.match_date.slice(0, 4)})`))} ${story.bigger.length > 1 ? "were" : "was"} less likely.`}
            </p>
          </Copy>
          <Copy at="scores" tall={4.5}>
            <h2>
              In the <span ref={era}>1880s</span>, a match had <span ref={eraGoals}>5.6</span> goals
            </h2>
            <p>Every match has gone to its final score: home goals to the right, away goals up. Each disc grew outward from its oldest match, like a tree. The yellow ring is that decade.</p>
            <p>
              The most common score of all is <Score a={story.common.home} b={story.common.away} />{story.common.home > story.common.away ? " to the home team" : ""}: {count(story.common.matches)} times.
            </p>
          </Copy>
          <Copy at="final" tall={2}>
            <h2>Back in New Jersey</h2>
            <p>
              The 2026 World Cup final was played in East Rutherford, a few miles from that first match in Newark. Spain beat Argentina <Score a={1} b={0} />. Ferran Torres scored in the 106th minute.
            </p>
            <p>
              {story.best.team === "Spain"
                ? `Spain has kept climbing. On ${dateText(story.best.best_date!)} it reached ${count(Math.round(story.best.best_rating!))}, the highest rating any team has ever had.`
                : `The highest rating any team has ever had is ${story.best.team}’s ${count(Math.round(story.best.best_rating!))}, on ${dateText(story.best.best_date!)}.`}
            </p>
          </Copy>
          <Copy at="yours" tall={2.4}>
            <h2>Now your team</h2>
            <label className="pick">
              <span className="hidden">Your team</span>
              <select value={mine} onChange={(e) => setMine(e.target.value)}>
                {names.map((n) => (
                  <option key={n}>{n}</option>
                ))}
              </select>
            </label>
            <Facts r={r} facts={facts} />
            <p className="legend">
              Each arc is a match, kicked in from where the opponent stood. <i className="won" /> won <i className="drawn" /> drawn <i className="lost" /> lost
            </p>
            <button className="solid big" onClick={() => link([mine, facts.rival.team])} disabled={!engine}>
              Compare with {facts.rival.team}
            </button>
          </Copy>
          <section id="made" data-chapter="made" className="made">
            <h2>This page has no server</h2>
            <p>
              It is an exuvia project: seven Python and SQL files that fetch the results and rate every team, and a React view that draws them. Every Monday a free GitHub Action runs the files and publishes the result as static pages. The field is WebGL written for this page, with no graphics library.
            </p>
            <ol className="graph">
              <li><b>matches.sql</b> {count(r.count)} results and {count(Array.from(r.flags).filter((f) => f > 1).length)} shootouts</li>
              <li><b>ratings.py</b> both teams’ ratings after every match</li>
              <li><b>teams.sql</b> the whole record of {names.length} teams</li>
              <li><b>number_one.py</b> {reigns!.length} spells at the top</li>
              <li><b>world_cup.sql</b> {count(cup!.length)} World Cup matches, and how likely each result was</li>
              <li><b>scorelines.sql</b> how often each score happened, by decade</li>
              <li><b>match_pack.py</b> all of it packed into one small row</li>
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
              <a href="https://github.com/rlancer/exuvia/tree/main/examples/world_soccer">Read the source</a>
              <a href="https://exuvia.run/docs/data-sources/">Connect your own data</a>
              <a href="https://exuvia.run/docs/deploy-free/">Publish one like it</a>
              <a href="https://exuvia.run/examples/world-soccer/">Build your own</a>
            </p>
            <p className="quiet">
              Results: the <a href="https://github.com/martj42/international_results">international results</a> kept by Mart Jürisoo and contributors (CC0), through {dateOf(r.day[r.count - 1])}. Men’s full internationals only, including teams outside FIFA. Teams go by their present names, so Germany includes West Germany and Russia the Soviet Union. The ratings are Elo ratings worked out for this page, with every team starting equal, so they differ from published ones, and they compare teams of one time better than teams of different ones. A match decided on penalties counts as a draw.
            </p>
          </section>
        </article>
      ) : (
        <div className="loading">
          <h1>Every match since 1872</h1>
          <p>Loading the results…</p>
        </div>
      )}

      {r && (
        <div ref={bug} className="bug" data-held="false">
          <strong ref={year}>1872</strong>
          <span>
            Best in the world <span ref={holder} className="plate" />
          </span>
        </div>
      )}

      {explore && engine && r && <Explore engine={engine} r={r} teams={explore} names={names} onTeams={link} size={size} />}
      {noGl && <p className="failed">The field needs WebGL2, which this browser would not start. The story still works. ({noGl})</p>}
    </main>
  );
}
