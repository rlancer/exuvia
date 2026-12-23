// Plays the home page's story (src/components/Story.astro).
//
// The whole of it is one number, `t`: chapter 2 half way through is 2.5, and
// render(t) draws the stage for any t, so it can go forward, back and fast
// without ever being left in a state that no chapter has. Scrolling says which
// chapter to be at; time carries t to that chapter's end. A reader who stops
// sees the scene through, and one who hurries on, or goes back, is caught up
// with in a moment. With reduced motion t is always at a chapter's end.
//
// Only what a reader takes hold of is kept beside t: the home advantage, which
// week's output is in front, and the day the app is at. Leaving its chapter
// lets go of it.
import story from "../assets/story.json";
import { CARD, EDGES, NODES } from "./storygraph";

type Team = { name: string; shirt: string; trim: string; ink: string };
type State = "new" | "fresh" | "stale" | "running";
type Rect = { x: number; y: number; w: number; h: number };

/** Seconds each chapter takes: ask, file, run, doubt, molt, ship. */
const LENGTHS = [6.2, 5, 3, 6, 7, 13];
const [ASK, FILE, RUN, DOUBT, MOLT, SHIP] = [0, 1, 2, 3, 4, 5];
const DEFAULT = 100;
/** Seconds the six nodes take to run again. */
const RERUN = 1.9;
/** When each of them runs, as a part of that. The other two don't depend on the home advantage. */
const TURNS: Record<string, [number, number]> = {
  ratings: [0, 0.32],
  teams: [0.32, 0.55],
  world_cup: [0.32, 0.6],
  number_one: [0.32, 0.72],
  match_pack: [0.55, 0.78],
  number_one_days: [0.72, 1],
};

const clamp = (v: number, lo = 0, hi = 1) => Math.min(hi, Math.max(lo, v));
/** How far v is from a to b, 0 to 1. */
const part = (v: number, a: number, b: number) => clamp((v - a) / (b - a));
const ease = (v: number) => (v < 0.5 ? 4 * v ** 3 : 1 - (2 - 2 * v) ** 3 / 2);
const out = (v: number) => 1 - (1 - v) ** 3;
const mix = (a: number, b: number, k: number) => a + (b - a) * k;
const number = (n: number) => Math.round(n).toLocaleString("en-US");
const plural = (n: number, what: string) => `${n} ${what}${n === 1 ? "" : "s"}`;

const REIGNS = story.reigns as [team: number, since: number, until: number][];
const [FIRST, LAST] = [REIGNS[0][1], REIGNS[REIGNS.length - 1][2]];

/** Days at number one up to a day, by team, and who holds it then. */
function tally(day: number) {
  const days = new Array<number>(story.teams.length).fill(0);
  let [holder, held] = [REIGNS[0][0], 0];
  for (const [team, since, until] of REIGNS) {
    if (since > day) break;
    days[team] += Math.min(until, day) - since;
    [holder, held] = [team, Math.min(until, day) - since];
  }
  return { days, holder, held };
}

/** Each one's place in the order, most first. */
function places(values: number[]): number[] {
  const order = values.map((_, i) => i).sort((a, b) => values[b] - values[a] || a - b);
  const place: number[] = [];
  order.forEach((team, i) => (place[team] = i));
  return place;
}

export function start(root: HTMLElement) {
  const one = <T extends Element = HTMLElement>(selector: string, within: Element = root) => within.querySelector<T>(selector)!;
  const all = <T extends Element = HTMLElement>(selector: string) => [...root.querySelectorAll<T>(selector)];
  const calm = matchMedia("(prefers-reduced-motion: reduce)");
  const narrow = matchMedia("(max-width: 900px)");
  const teams: Team[] = JSON.parse(root.dataset.teams!);

  const stage = one("[data-stage]");
  const steps = all("[data-step]");
  const canvas = one("[data-canvas]");
  const world = one("[data-world]");
  const cards = new Map(all("[data-card]").map((el) => [el.dataset.card!, { el, label: one("[data-label]", el), rows: one("[data-rows]", el) }]));
  const wires = EDGES.map(([from, to], i) => ({ from, to, el: all<SVGPathElement>("[data-edge]")[i] }));
  const panes = { agent: one('[data-pane="agent"]'), file: one('[data-pane="file"]'), data: one('[data-pane="data"]') };
  const said = one("[data-said]");
  const ask = said.textContent!;
  const [typed, send, acts] = [one("[data-typed]"), one("[data-send]"), all("[data-acts] li")];
  const lines = all("[data-line]").map((el) => ({ el, length: +el.dataset.line! }));
  const written = lines.reduce((sum, line) => sum + line.length, 0);
  const token = one("[data-token]");
  /** How much of the file is written once the table it reads is named. */
  const named = (() => {
    let before = 0;
    for (const line of lines) {
      before += line.length;
      if (line.el.contains(token)) return before / written;
    }
    return 1;
  })();
  const chart = one("[data-chart]");
  const rows = all("[data-row]").map((el) => ({ el, bar: one("[data-bar]", el), days: one("[data-days]", el) }));
  const [knob, home, homeValue, verdict] = [one("[data-knob]"), one<HTMLInputElement>("[data-home]"), one("[data-home-value]"), one("[data-verdict]")];
  const [molts, weeks, week] = [one("[data-molts]"), one("[data-weeks]"), one<HTMLInputElement>("[data-week]")];
  const shells = all("[data-shell]");
  const weekNames = all(".week-names span");
  const [app, years, day, race] = [one("[data-app]"), one("[data-years]"), one<HTMLInputElement>("[data-day]"), one("[data-race]")];
  const lanes = all("[data-lane]").map((el) => ({ el, bar: one("[data-bar]", el), days: one("[data-days]", el) }));
  const [pitch, year, holder, spell] = [one("[data-pitch]"), one("[data-year]"), one("[data-holder]"), one("[data-spell]")];
  const [log, count] = [one("[data-log]"), one("[data-count]")];

  let t = 0;
  /** What the reader has hold of. */
  let held: { advantage?: number; ran?: number; before?: number; week?: number; day?: number; playing?: boolean } = {};
  /** Home advantages that have an output already: asking for one again runs nothing. */
  let kept = new Set([DEFAULT, 0]);
  /** What moves toward where it should be, rather than being put there. */
  const now = { chart: new Array<number>(teams.length).fill(0), place: places(story.slider["100"]).map(Number), lane: places(story.slider["100"]).map(Number), top: 1, week: 0 };
  let size = { w: 0, h: 0 };
  /** When something last changed: a scene that has settled is not drawn again. */
  let stirred = 0;

  // Text and attributes are only written when they change.
  const text = (el: Element, value: string) => el.textContent !== value && (el.textContent = value);
  const flag = (el: Element, name: string, on: boolean) => el.hasAttribute(name) !== on && el.toggleAttribute(name, on);
  const state = (el: HTMLElement, value: State) => el.dataset.state !== value && (el.dataset.state = value);
  const show = (el: HTMLElement, on: boolean) => (el.style.visibility = on ? "visible" : "hidden");
  /** A control can be reached only while it can be seen. */
  const reach = (el: HTMLElement, on: boolean) => el.inert === on && (el.inert = !on);

  // -- the camera ------------------------------------------------------------------

  /** What of the graph each chapter looks at, and how much of the stage is left for it. */
  const LOOKS: { at: Rect; free: number }[] = [
    { at: { x: 40, y: 0, w: 772, h: 504 }, free: 0.54 },
    { at: { x: 380, y: 400, w: 372, h: 290 }, free: 0.44 },
    { at: { x: 386, y: 420, w: 360, h: 250 }, free: 0.5 },
    { at: { x: 40, y: 0, w: 772, h: 662 }, free: 0.5 },
    { at: { x: 440, y: 520, w: 372, h: 206 }, free: 1 },
    { at: { x: 330, y: 742, w: CARD.w, h: CARD.h }, free: 1 },
  ];
  function look(i: number) {
    const { at, free } = LOOKS[clamp(i, 0, LOOKS.length - 1)];
    const [w, h] = narrow.matches ? [size.w, size.h * (free === 1 ? 1 : 0.32)] : [size.w * free, size.h];
    const zoom = Math.min((w * 0.9) / at.w, (h * 0.86) / at.h, narrow.matches ? 1.1 : 1.5);
    return { zoom, x: at.x + at.w / 2, y: at.y + at.h / 2, cx: w / 2, cy: h / 2 };
  }
  function camera(chapter: number, p: number) {
    const [a, b, k] = [look(chapter - 1), look(chapter), ease(part(p, 0, chapter === SHIP ? 0.1 : 0.24))];
    const zoom = Math.exp(mix(Math.log(a.zoom), Math.log(b.zoom), k));
    return { zoom, left: mix(a.cx, b.cx, k) - mix(a.x, b.x, k) * zoom, top: mix(a.cy, b.cy, k) - mix(a.y, b.y, k) * zoom };
  }

  // -- the chapters ------------------------------------------------------------------

  /** Which home advantage the slider is at, the one the chart shows, and how far the run between them is. */
  function advantage(time: number, clock: number) {
    if (held.advantage !== undefined) {
      const run = held.ran === undefined ? 1 : part(clock, held.ran, held.ran + (calm.matches ? 0 : RERUN) + 1e-6);
      return { set: held.advantage, shown: run < 1 ? held.before! : held.advantage, run, ran: held.ran !== undefined };
    }
    const p = time - DOUBT;
    if (p < 0 || p > 1) return { set: DEFAULT, shown: DEFAULT, run: 1, ran: false };
    const set = Math.round(mix(DEFAULT, 0, ease(part(p, 0.24, 0.46))) / 25) * 25;
    const run = part(p, 0.5, 0.86);
    return { set, shown: run < 1 ? DEFAULT : 0, run, ran: p > 0.5 };
  }

  function stateOf(name: string, doubt: ReturnType<typeof advantage>): State {
    if (name === "number_one_days" && t < RUN + 0.5) return t < RUN + 0.2 ? "new" : "running";
    const turn = TURNS[name];
    if (!turn || doubt.run >= 1) return "fresh";
    if (!doubt.ran) return doubt.set === DEFAULT ? "fresh" : "stale";
    return doubt.run < turn[0] ? "stale" : doubt.run < turn[1] ? "running" : "fresh";
  }

  /** The line at the foot of the stage: what is happening. */
  function say(chapter: number, p: number, doubt: ReturnType<typeof advantage>, newest: number) {
    if (chapter === ASK) return p < 0.44 ? "7 nodes, all up to date" : "agent: reading the project";
    if (chapter === FILE) return p < 0.86 ? "agent: writing number_one_days.sql" : `agent: saved number_one_days.sql, ${lines.length} lines`;
    if (chapter === RUN) return p < 0.2 ? "number_one_days has not run yet" : p < 0.5 ? "running number_one_days" : "number_one_days: 15 rows, kept as Parquet";
    if (chapter === DOUBT) {
      if (held.advantage !== undefined && !doubt.ran) return `home_advantage = ${doubt.set}: kept from an earlier run, nothing to do`;
      if (doubt.run < 1) return doubt.ran ? `home_advantage = ${doubt.set}: running what depends on it` : doubt.set === DEFAULT ? "8 nodes, all up to date" : "6 nodes are stale";
      return "6 nodes ran, 2 had no need to";
    }
    if (chapter === MOLT) return `scheduled for Mondays at 06:00: ${plural(newest + 1, "output")} kept`;
    return p < 0.12 ? "a view reads number_one and number_one_days" : "Best in the world: ready";
  }

  function render(time: number, dt: number, clock: number) {
    const chapter = Math.min(LENGTHS.length - 1, Math.floor(time));
    const p = time - chapter;
    // How much closer to its place a thing gets in this frame.
    const pull = calm.matches ? 1 : 1 - Math.exp(-dt * 9);
    const doubt = advantage(time, clock);
    const cam = camera(chapter, p);
    world.style.transform = `translate(${cam.left}px, ${cam.top}px) scale(${cam.zoom})`;

    // The nodes.
    const landed = ease(part(time, FILE + 0.16, FILE + 0.3));
    const board = ease(part(time, SHIP + 0.02, SHIP + 0.08));
    const tour = part(time, 0.5, 0.64);
    const states: State[] = [];
    for (const n of NODES) {
      const card = cards.get(n.name)!;
      const here = n.name === "number_one_days" ? landed : n.name === "board" ? board : 1;
      card.el.style.opacity = String(here);
      if (here < 1) card.el.style.transform = `translateY(${(1 - here) * -26}px) scale(${mix(1.12, 1, here)})`;
      else card.el.style.removeProperty("transform");
      const is = stateOf(n.name, doubt);
      if (here && n.kind !== "view") states.push(is);
      state(card.el, is);
      text(card.label, n.kind === "view" ? "ready" : is);
      if (n.name === "number_one_days") text(card.rows, time < RUN + 0.5 ? "no output yet" : n.rows);
      // The agent looks the graph over, from the top, and stops at the node it needs.
      const passing = tour > 0 && tour < 1 && Math.abs(tour * 640 - 80 - n.y) < 75;
      const reading = n.name === "number_one" && time > 0.64 && time < FILE + 0.95;
      flag(card.el, "data-lit", passing || reading || (n.name === "number_one_days" && time > FILE + 0.3 && time < DOUBT));
    }
    for (const { from, to, el } of wires) {
      const drawn = to === "number_one_days" ? part(time, FILE + 0.2 + 0.55 * named, FILE + 0.4 + 0.55 * named) : to === "board" ? ease(part(time, SHIP + 0.04, SHIP + 0.1)) : 1;
      const live = cards.get(to)!.el.dataset.state === "running" && drawn === 1;
      el.style.strokeDashoffset = live ? "" : String(1 - drawn);
      el.style.opacity = drawn ? "1" : "0";
      flag(el, "data-live", live);
      flag(el, "data-lit", from === "number_one" && to === "number_one_days" && time < DOUBT);
      flag(el, "data-view", to === "board");
    }
    const running = states.filter((s) => s === "running").length;
    const stale = states.filter((s) => s === "stale" || s === "new").length;
    state(count, running ? "running" : stale ? "stale" : "fresh");
    text(count.lastElementChild!, running ? `${running} running` : stale ? `${stale} to run` : `${states.length} fresh`);

    // The panes: each slides in over the one before it.
    const slide = (el: HTMLElement, from: number, to: number) => {
      const k = from < 0 ? 1 : ease(part(time, from, from + 0.18));
      const gone = ease(part(time, to, to + (to === MOLT ? 0.1 : 0.18)));
      const away = to === MOLT ? gone * 100 : 0;
      show(el, k > 0 && gone < 1);
      el.style.transform = narrow.matches ? `translateY(${(1 - k) * 100 + away}%)` : `translateX(${(1 - k) * 100 + away}%)`;
    };
    slide(panes.agent, -1, FILE);
    slide(panes.file, FILE, RUN);
    slide(panes.data, RUN, MOLT);

    // Ask.
    const sent = time > 0.44;
    text(typed, sent ? "" : ask.slice(0, Math.floor(ask.length * part(time, 0.05, 0.38))));
    flag(typed, "data-caret", !sent && time > 0.03);
    flag(send, "data-on", time > 0.38 && !sent);
    const rise = out(part(time, 0.44, 0.5));
    said.style.opacity = String(rise);
    said.style.transform = `translateY(${(1 - rise) * 40}px)`;
    acts.forEach((act, i) => {
      flag(act, "data-on", time > 0.5 + i * 0.13);
      flag(act, "data-done", time > 0.62 + i * 0.13 && (i < 3 || time >= FILE));
    });

    // The file.
    if (chapter === FILE || chapter === RUN) {
      let left = written * part(time, FILE + 0.2, FILE + 0.75);
      for (const { el, length } of lines) {
        const on = left > 0 || time > FILE + 0.75;
        const chars = Math.min(length, Math.ceil(left));
        el.style.clipPath = chars >= length ? "none" : `inset(0 ${(1 - chars / Math.max(1, length)) * 100}% 0 0)`;
        el.parentElement!.style.setProperty("--shown", on ? "1" : "0");
        left -= length;
      }
      flag(token, "data-lit", time > FILE + 0.2 + 0.55 * named);
    }

    // Its rows.
    const target = (story.slider as Record<string, number[]>)[doubt.shown];
    const place = places(target);
    if (time > RUN && time < MOLT + 0.2) {
      const high = chart.clientHeight;
      const fits = clamp(Math.floor(high / (narrow.matches ? 21 : 27)), 5, 15);
      const row = high / fits;
      chart.style.setProperty("--row", `${row}px`);
      const top = Math.max(...target);
      rows.forEach(({ el, bar, days }, i) => {
        const grown = time < DOUBT ? out(part(time, RUN + 0.5 + place[i] * 0.02, RUN + 0.78 + place[i] * 0.02)) : 1;
        now.chart[i] = grown < 1 ? target[i] * grown : mix(now.chart[i], target[i], pull);
        now.place[i] = mix(now.place[i], place[i], pull);
        el.style.transform = `translateY(${now.place[i] * row}px)`;
        el.style.opacity = grown > 0 ? "1" : "0.35";
        bar.style.transform = `scaleX(${now.chart[i] / top})`;
        text(days, grown > 0 ? number(Math.abs(now.chart[i] - target[i]) < 1 ? target[i] : now.chart[i]) : "");
        flag(el, "data-first", place[i] === 0 && grown > 0);
      });
    }

    // The home advantage.
    const offered = ease(part(time, DOUBT + 0.02, DOUBT + 0.2));
    knob.style.display = offered ? "" : "none";
    knob.style.opacity = String(offered);
    reach(knob, time > DOUBT + 0.2 && time <= MOLT);
    flag(knob, "data-invite", held.advantage === undefined && time > MOLT - 0.1);
    if (document.activeElement !== home || held.advantage === undefined) home.value = String(doubt.set);
    text(homeValue, `${doubt.set} points`);
    const [first, second] = [place.indexOf(0), place.indexOf(1)];
    text(verdict, doubt.run < 1 ? "Running again…" : `${teams[first].name} leads ${teams[second].name} by ${number(target[first] - target[second])} days.`);

    // The shells.
    const molting = part(time, MOLT, MOLT + 0.14);
    const packed = 1 - ease(part(time, SHIP, SHIP + 0.05));
    const newest = Math.floor(mix(0, shells.length - 0.001, part(time, MOLT + 0.14, MOLT + 0.86)));
    const front = held.week ?? newest;
    show(molts, molting > 0 && packed > 0);
    molts.style.opacity = String(ease(molting) * packed);
    if (molting > 0 && packed > 0) {
      now.week = mix(now.week, front, calm.matches ? 1 : 1 - Math.exp(-dt * 7));
      const unit = narrow.matches ? 0.56 : 1;
      shells.forEach((el, i) => {
        const back = now.week - i; // how many runs behind the one in front; less than 0, ahead of it
        const born = i <= newest || held.week !== undefined ? 1 : 0;
        const x = back >= 0 ? -back * 34 : -back * 90;
        const y = back >= 0 ? -back * 39 : -back * 50;
        const z = back >= 0 ? -back * 58 : -back * 120;
        el.style.transform = `translate3d(${x * unit}px, ${y * unit}px, ${z}px) rotateY(-14deg) rotateX(5deg)`;
        el.style.opacity = String(born * (back >= 0 ? 1 - back * 0.09 : Math.max(0, 1 + back * 1.15)));
        el.style.setProperty("--full", String(clamp(1 - Math.abs(back) * 1.8)));
        el.style.zIndex = String(i);
      });
      if (document.activeElement !== week || held.week === undefined) week.value = String(front);
      const name = weekNames[front].textContent!;
      if (week.getAttribute("aria-valuetext") !== name) week.setAttribute("aria-valuetext", `${name}: ${teams[story.runs[front].leader].name} at number one`);
      weekNames.forEach((el, i) => flag(el, "data-on", i === front));
      weeks.style.opacity = String(part(time, MOLT + 0.8, MOLT + 0.9));
    }
    reach(weeks, time > MOLT + 0.85 && time <= SHIP);
    flag(weeks, "data-invite", held.week === undefined && time > SHIP - 0.05);

    // The app, out of its card.
    const open = ease(part(time, SHIP + 0.12, SHIP + 0.2));
    show(app, open > 0);
    reach(years, open === 1);
    if (open > 0) {
      const edge = { x: 330 * cam.zoom + cam.left, y: 742 * cam.zoom + cam.top, w: CARD.w * cam.zoom, h: CARD.h * cam.zoom };
      const k = 1 - open;
      app.style.clipPath = open === 1 ? "none" : `inset(${edge.y * k}px ${(size.w - edge.x - edge.w) * k}px ${(size.h - edge.y - edge.h) * k}px ${edge.x * k}px round ${12 * k}px)`;
      const at = held.day ?? mix(FIRST, LAST, calm.matches ? 1 : part(time, SHIP + 0.2, SHIP + 0.99));
      const { days, holder: who, held: long } = tally(at);
      const order = places(days);
      const high = race.clientHeight;
      const fits = clamp(Math.floor(high / (narrow.matches ? 34 : 46)), 3, 8);
      const lane = high / fits;
      race.style.setProperty("--lane", `${lane}px`);
      const most = Math.max(...days, 1);
      lanes.forEach(({ el, bar, days: label }, i) => {
        // A team comes in from below the last place.
        const goal = days[i] ? order[i] : fits + 0.5;
        now.lane[i] = mix(now.lane[i], goal, pull);
        el.style.transform = `translateY(${now.lane[i] * lane}px)`;
        el.style.opacity = String(clamp(fits - now.lane[i]));
        bar.style.transform = `scaleX(${days[i] / most})`;
        text(label, number(days[i]));
      });
      const when = String(new Date(at * 864e5).getUTCFullYear());
      text(year, when);
      text(spell, `for ${long < 365 ? plural(Math.round(long), "day") : plural(Math.floor(long / 365.25) || 1, "year")} so far`);
      pitch.style.setProperty("--at", String((at - FIRST) / (LAST - FIRST)));
      if (text(holder, teams[who].name)) {
        holder.style.setProperty("--shirt", teams[who].shirt);
        holder.style.setProperty("--trim", teams[who].trim);
        holder.style.setProperty("--ink", teams[who].ink);
      }
      if (document.activeElement !== day || held.playing || held.day === undefined) day.value = String(Math.round(at));
      if (day.getAttribute("aria-valuetext") !== `${when}, ${teams[who].name}`) day.setAttribute("aria-valuetext", `${when}, ${teams[who].name}`);
      flag(years, "data-invite", held.day === undefined && time > SHIP + 0.98);
    }
    canvas.style.opacity = String(1 - 0.92 * ease(molting) * packed);
    text(log, say(chapter, p, doubt, newest));
  }

  // -- time ----------------------------------------------------------------------------

  /** The chapter the reader is at, or -1 before the first. */
  function reading() {
    const line = innerHeight * (narrow.matches ? 0.86 : 0.56);
    if (stage.getBoundingClientRect().top > innerHeight * 0.62) return -1;
    let at = 0;
    steps.forEach((step, i) => step.getBoundingClientRect().top < line && (at = i));
    return at;
  }

  let [last, frame, near] = [0, 0, false];
  function tick(ms: number) {
    frame = 0;
    if (!near || document.hidden) return;
    const dt = Math.min(0.05, last ? (ms - last) / 1000 : 0.016);
    last = ms;
    const chapter = reading();
    steps.forEach((step, i) => flag(step, "data-on", i === Math.max(0, chapter)));
    const was = t;
    // Just short of the next chapter, whose first moment is its own.
    const goal = chapter < 0 ? 0 : chapter + 1 - 1e-4;
    if (calm.matches) t = goal;
    else if (t > goal) t = Math.max(goal, t - dt * Math.max(2.6, (t - goal) * 4));
    else if (t < chapter) t = Math.min(chapter, t + dt * Math.max(2.6, (chapter - t) * 4));
    else t = Math.min(goal, t + dt / LENGTHS[Math.max(0, chapter)]);
    if (t !== was || held.playing) stirred = ms;
    const at = Math.floor(t);
    if (at !== DOUBT) held.advantage = held.ran = held.before = undefined;
    if (at !== MOLT) held.week = undefined;
    if (at !== SHIP) held.day = held.playing = undefined;
    if (held.playing) {
      held.day = Math.min(LAST, held.day! + (dt * (LAST - FIRST)) / 10);
      held.playing = held.day < LAST;
    }
    if (ms - stirred < 4000) render(t, dt, ms / 1000);
    frame = requestAnimationFrame(tick);
  }
  const wake = () => {
    if (!frame && near && !document.hidden) {
      last = 0;
      frame = requestAnimationFrame(tick);
    }
  };

  root.addEventListener("input", () => (stirred = performance.now()));
  home.addEventListener("input", () => {
    const set = +home.value;
    const before = advantage(t, performance.now() / 1000).shown;
    held = { ...held, advantage: set, before, ran: kept.has(set) ? undefined : performance.now() / 1000 };
    kept.add(set);
  });
  week.addEventListener("input", () => (held.week = +week.value));
  day.addEventListener("input", () => {
    held.day = +day.value;
    held.playing = false;
  });
  one("[data-replay]").addEventListener("click", () => {
    held.day = calm.matches ? LAST : FIRST;
    held.playing = !calm.matches;
  });

  /** Edges leave a node at the foot and come in at the top, in the graph's own units. */
  const spot = (name: string) => NODES.find((n) => n.name === name)!;
  for (const { from, to, el } of wires) {
    const [a, b] = [spot(from), spot(to)];
    const [x1, y1, x2, y2] = [a.x + CARD.w / 2, a.y + CARD.h, b.x + CARD.w / 2, b.y];
    const bend = Math.max(30, (y2 - y1) * 0.5);
    el.setAttribute("d", `M${x1},${y1} C${x1},${y1 + bend} ${x2},${y2 - bend} ${x2},${y2}`);
  }
  new ResizeObserver(() => {
    size = { w: canvas.clientWidth, h: canvas.clientHeight };
    render(t, 1, performance.now() / 1000);
  }).observe(canvas);
  new IntersectionObserver(
    ([entry]) => {
      near = entry.isIntersecting;
      wake();
    },
    { rootMargin: "20% 0px" },
  ).observe(root);
  document.addEventListener("visibilitychange", wake);
}
