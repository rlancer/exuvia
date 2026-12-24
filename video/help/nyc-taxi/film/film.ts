/**
 * "New York, drawn by its cabs: how it was made", as a pure function of time:
 * `seek(t)` puts the whole picture where it belongs at second t, and
 * tools/render.mjs calls it once per frame (README, "A film of a view").
 *
 * The city is the demo's own: this file imports the view's engine, shaders and
 * data code and moves its camera and its clock itself. The rest is footage
 * (../shots, made by ../capture.mjs), files of the project, or type.
 */
import cityPrint from "../../../../examples/nyc_taxi/nodes/city_print.py" with { type: "text" };
import fridayHours from "../../../../examples/nyc_taxi/nodes/friday_hours.sql" with { type: "text" };
import fridayRides from "../../../../examples/nyc_taxi/nodes/friday_rides.sql" with { type: "text" };
import type { CountRow, FridayRow, HourRow, LatestRow, PrintRow } from "../../../../examples/nyc_taxi/views/drawn_by_cabs/data";
import { DAY, clock, count, monthOf, placeOf, skyline, sunOf, unpackFriday, unpackLatest, yearsOf } from "../../../../examples/nyc_taxi/views/drawn_by_cabs/data";
import type { Scene } from "../../../../examples/nyc_taxi/views/drawn_by_cabs/engine";
import { Engine, framed } from "../../../../examples/nyc_taxi/views/drawn_by_cabs/engine";
import { MARK } from "../../../../examples/nyc_taxi/views/drawn_by_cabs/mark";
import marks from "../audio/marks.json";
import timings from "../audio/timings.json";
import script from "../script.json";

const W = 1920;
const H = 1080;
const SIZE = { w: W, h: H };
const $ = <T extends Element = HTMLElement>(selector: string) => document.querySelector(selector) as unknown as T;

// ---- time -----------------------------------------------------------------
type Id = keyof typeof timings;
interface Span {
  start: number;
  /** When its line begins. */
  said: number;
  end: number;
  dur: number;
}
const at = {} as Record<Id, Span>;
let runs = 0;
for (const s of script.segments as { id: Id; lead?: number; pad: number }[]) {
  const lead = s.lead ?? script.lead;
  const dur = lead + timings[s.id].duration + s.pad;
  at[s.id] = { start: runs, said: runs + lead, end: runs + dur, dur };
  runs += dur;
}
const total = runs;
/** When a word of a line is said, as the narration was read. */
const word = (id: Id, text: string) => {
  const line = script.segments.find((s) => s.id === id)!.text;
  const where = line.indexOf(text);
  if (where < 0) throw new Error(`"${text}" is not in the line "${id}"`);
  const mark = (marks[id] as Record<string, number>)[where];
  if (mark === undefined) throw new Error(`"${text}" does not start a word of the line "${id}"`);
  return at[id].said + mark;
};

const clamp = (v: number, a = 0, b = 1) => Math.min(b, Math.max(a, v));
const mix = (a: number, b: number, u: number) => a + (b - a) * u;
/** 0 to 1 from `from`, over `len` seconds, easing at both ends. */
const ease = (t: number, from: number, len: number) => {
  const u = clamp((t - from) / len);
  return u * u * u * (u * (6 * u - 15) + 10);
};
const line = (t: number, from: number, to: number) => clamp((t - from) / (to - from));
/** Up over `len` from a, down again over `len` to b. */
const during = (t: number, a: number, b: number, len = 0.5) => Math.min(ease(t, a, len), 1 - ease(t, b - len, len));

/** A smooth curve through the points that never turns back (Fritsch and Carlson). */
function through(points: [number, number][]): (t: number) => number {
  const n = points.length;
  const slope = points.slice(1).map(([x, y], i) => (y - points[i][1]) / (x - points[i][0]));
  const m = points.map((_, i) => (i === 0 ? slope[0] : i === n - 1 ? slope[n - 2] : slope[i - 1] * slope[i] <= 0 ? 0 : (2 * slope[i - 1] * slope[i]) / (slope[i - 1] + slope[i])));
  return (t) => {
    if (t <= points[0][0]) return points[0][1];
    if (t >= points[n - 1][0]) return points[n - 1][1];
    const i = points.findIndex(([x]) => x > t) - 1;
    const [[x0, y0], [x1, y1]] = [points[i], points[i + 1]];
    const h = x1 - x0;
    const u = (t - x0) / h;
    return y0 * (1 + 2 * u) * (1 - u) ** 2 + h * m[i] * u * (1 - u) ** 2 + y1 * u * u * (3 - 2 * u) + h * m[i + 1] * u * u * (u - 1);
  };
}
/** The minute of the Friday at each second of the film. */
const minuteAt = through([
  [at.five.start, 0],
  [word("five", "Every light"), 12],
  [at.rush.start, 92],
  [word("rush", "typical"), 238],
  [at.towers.start, 290],
  // Penn Station leads by most before noon.
  [word("towers", "The tallest"), 335],
  [at.towers.end - 0.8, 395],
  [word("shift", "a third"), 640],
  [at.shift.end, 712],
  [word("night", "and the city"), 800],
  [word("night", "After"), 1010],
  [word("night", "downtown"), 1180],
  [at.night.end, 1270],
]);
/** When the film reaches a minute of that day. */
const reaches = (minute: number) => {
  let [a, b] = [at.five.start, at.night.end];
  for (let i = 0; i < 40; i++) [a, b] = minuteAt((a + b) / 2) < minute ? [(a + b) / 2, b] : [a, (a + b) / 2];
  return a;
};
const EVENING = 870;
/** Minutes a second while the clock is held. */
const HURRY = 1.5;
/** The month goes from that October to the newest one. */
const yearsFrom = word("years", "let the years");
const yearsTo = at.now.start + 0.4;

// ---- the camera -----------------------------------------------------------
const REST: Scene = { x: 0, y: 0, span: 20000, pitch: 0, head: 0, sx: 0, sy: 0, t: 0, print: 1, cabs: 0, share: 1, rest: 1, nowCabs: 0, apps: 0, rise: 0, window: 60, lines: 0 };
interface Shot {
  from: number;
  /** Seconds it takes to get there from the shot before. */
  over: number;
  scene: (t: number) => Partial<Scene>;
}
/** The scene at t: every shot begun so far, each eased in over the one before. */
function camera(shots: Shot[], t: number): Scene {
  let now = { ...REST, ...shots[0].scene(t) };
  for (const shot of shots.slice(1)) {
    if (t < shot.from) break;
    const next = { ...REST, ...shot.scene(t) };
    const u = ease(t, shot.from, shot.over);
    // The compass goes the short way round, and coming closer goes by the factor.
    next.head = now.head + ((((next.head - now.head) % 360) + 540) % 360) - 180;
    const span = now.span * (next.span / now.span) ** u;
    for (const k of Object.keys(now) as (keyof Scene)[]) now[k] = mix(now[k], next[k], u);
    now.span = span;
  }
  return now;
}
const RIGHT = { x: 0.36, y: 0.06, w: 0.62, h: 0.74 };
const HERO = framed(4600, -2100, 21500, 22600, SIZE, { x: 0.27, y: 0, w: 0.73, h: 1 });

function shots(): Shot[] {
  const { print, streets, five, rush, towers, shift, night, years, now, end } = at;
  const night2 = word("night", "After");
  return [
    { from: 0, over: 0, scene: (t) => ({ ...HERO, span: HERO.span * mix(1.06, 1, ease(t, 0, print.end)), print: ease(t, word("print", "Every speck") + 0.6, 3.4) }) },
    { from: streets.start - 0.9, over: 3, scene: (t) => ({ ...framed(500, 1500, 6200, 6200, SIZE, { x: 0.2, y: 0.04, w: 0.8, h: 0.92 }), head: mix(0, 14, line(t, streets.start, streets.end)), pitch: 20, print: 1 }) },
    { from: five.start - 0.3, over: 2.6, scene: (t) => ({ ...framed(6200, -3000, 25000, 21000, SIZE, RIGHT), print: 0.62, cabs: 1, rest: mix(1, 0.3, during(t, word("five", "Every light"), five.end + 1, 1)) }) },
    { from: rush.start - 0.5, over: 2.6, scene: () => ({ ...framed(100, 200, 7000, 9600, SIZE, RIGHT), head: 29, pitch: 30, print: 0.34, cabs: 1 }) },
    { from: towers.start - 0.3, over: 2.6, scene: (t) => ({ ...framed(300, 700, 6000, 4900, SIZE, { x: 0.36, y: 0.32, w: 0.6, h: 0.5 }), head: 76 - 30 * line(t, towers.start, towers.end), pitch: 62, print: 0.42, rise: 13 }) },
    { from: shift.start - 0.5, over: 2.4, scene: () => ({ ...framed(100, 100, 8000, 11400, SIZE, RIGHT), head: 29, print: 0.3, cabs: 1 }) },
    { from: night.start - 0.3, over: 2.6, scene: () => ({ ...framed(100, 200, 8200, 9000, SIZE, RIGHT), head: 14, pitch: 44, print: 0.5, cabs: 1 }) },
    { from: night2 - 0.9, over: 2.6, scene: (t) => ({ ...framed(-800, -1500, 5600, 5000, SIZE, { x: 0.36, y: 0.24, w: 0.6, h: 0.56 }), head: -34 + 44 * line(t, night2 - 0.9, night.end + 1), pitch: 60, print: 0.5, rise: 8 }) },
    { from: years.start - 0.5, over: 2.8, scene: () => ({ ...framed(3800, -1500, 21000, 19000, SIZE, RIGHT), head: 10, print: 0.42, cabs: 1 }) },
    { from: now.start + 0.4, over: 6, scene: () => ({ ...framed(3800, 300, 27000, 24000, SIZE, RIGHT), head: 0, print: 0.3 }) },
    { from: end.start - 0.6, over: 0.1, scene: (t) => ({ ...HERO, span: HERO.span * mix(1, 1.05, line(t, end.start, end.end)), print: 1 }) },
  ];
}

/** Night comes over the city from the east, and so does the day: when, and which. */
interface Turn {
  from: number;
  dark: number;
}

// ---- what is drawn once ---------------------------------------------------
const SIGNS: { from: number; to: number; text: string; at: [number, number]; top?: boolean }[] = [
  { from: at.streets.start + 1.3, to: at.five.start - 0.2, text: "Times Square", at: placeOf(40.758, -73.9855) },
  { from: at.streets.start + 1.6, to: at.five.start - 0.2, text: "Grand Central", at: placeOf(40.7527, -73.9772) },
  { from: word("streets", "Central"), to: at.five.start - 0.2, text: "Central Park", at: placeOf(40.7815, -73.9665) },
  { from: at.five.start + 2.2, to: at.rush.start - 0.2, text: "LaGuardia", at: placeOf(40.7725, -73.873) },
  { from: at.five.start + 2.4, to: at.rush.start - 0.2, text: "JFK", at: placeOf(40.6446, -73.7853) },
  { from: word("towers", "train station") - 0.2, to: at.shift.start - 0.1, text: "Penn Station", at: placeOf(40.7506, -73.9922), top: true },
  { from: word("towers", "train station") + 1.1, to: at.shift.start - 0.1, text: "Grand Central", at: placeOf(40.7519, -73.9767), top: true },
  { from: word("night", "downtown"), to: at.years.start - 0.1, text: "Meatpacking District", at: placeOf(40.7401, -74.0053), top: true },
  { from: word("night", "wherever"), to: at.years.start - 0.1, text: "East Village", at: placeOf(40.7257, -73.992), top: true },
  { from: word("now", "outside"), to: at.graph.start - 0.2, text: "Bronx", at: placeOf(40.835, -73.888) },
  { from: word("now", "outside") + 0.25, to: at.graph.start - 0.2, text: "Queens", at: placeOf(40.728, -73.82) },
  { from: word("now", "outside") + 0.5, to: at.graph.start - 0.2, text: "Brooklyn", at: placeOf(40.645, -73.945) },
];

const escape = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;");
/** Real lines of a file, with just enough color to read as code. */
const code = (text: string, from: string, lines: number) => {
  const all = text.split("\n");
  const first = all.findIndex((l) => l.startsWith(from));
  if (first < 0) throw new Error(`no line starts with "${from}"`);
  return all
    .slice(first, first + lines)
    .map((l) =>
      /^\s*(--|#)/.test(l)
        ? `<i>${escape(l)}</i>`
        : escape(l)
            .replace(/('[^']*')/g, "<u>$1</u>")
            .replace(/(^|[\s(])(select|from|where|and|as|group by|order by|case when|end|with|def|for|in|return)(?=[\s,(]|$)/g, "$1<b>$2</b>"),
    )
    .join("\n");
};

const show = (el: HTMLElement | SVGElement, opacity: number, transform = "") => {
  el.style.opacity = String(opacity);
  el.style.visibility = opacity > 0.002 ? "visible" : "hidden";
  el.style.transform = transform;
};
async function footage(el: HTMLImageElement, src: string): Promise<void> {
  if (el.dataset.src === src) return;
  el.dataset.src = src;
  el.src = src;
  await el.decode();
}
const COMMAND = "exuvia publish-view nyc_taxi drawn_by_cabs --out dist";

async function start() {
  const json = async <T>(name: string): Promise<T> => (await fetch(`../shots/${name}.json`)).json();
  const [prints, pack, hourRows, counts, latestRow, run, pointer] = await Promise.all([
    json<PrintRow[]>("data/city_print"),
    json<FridayRow[]>("data/friday_pack"),
    json<HourRow[]>("data/friday_hours"),
    json<CountRow[]>("data/ride_counts"),
    json<LatestRow[]>("data/latest_pack"),
    json<[number, string][]>("run/frames"),
    json<[number, number, number][]>("corner/pointer"),
  ]);
  const hours = hourRows.sort((a, b) => a.minute - b.minute);
  const friday = unpackFriday(pack[0]);
  const day = String(pack[0].friday).slice(0, 10);
  const latest = unpackLatest(latestRow[0]);
  const years = yearsOf(counts, day);
  const sun = sunOf(day);
  const spots = Number(prints.find((p) => p.print === "city")!.spots);

  // The engine draws when seek says so, and at the size of the render.
  window.requestAnimationFrame = () => 0;
  const by = (name: string) => {
    const p = prints.find((row) => row.print === name)!;
    return { url: `data:image/webp;base64,${p.webp}`, west: Number(p.west), north: Number(p.north), wide: Number(p.wide_m), tall: Number(p.tall_m) };
  };
  const engine = new Engine($<HTMLCanvasElement>("#city"), [by("city"), by("core")], { ...REST, ...HERO }, false, false);
  engine.held = true;
  engine.setFriday(friday, skyline(friday));
  engine.setLatest(latest.rides);
  const inner = engine as unknown as { draw(): void; sweep: number[]; shown: number[]; ready: boolean[]; speed: number };
  inner.shown = [1, 1];
  // Whom the airport line is about.
  const airport = new Uint8Array(friday.count);
  for (const spot of [placeOf(40.7725, -73.873), placeOf(40.6446, -73.7853)]) for (let i = 0; i < friday.count; i++) if (Math.hypot(friday.bx[i] - spot[0], friday.by[i] - spot[1]) < 2000) airport[i] = 1;

  const turns: Turn[] = [
    { from: at.five.start - 0.1, dark: 1 },
    { from: reaches(sun.rise) - 0.6, dark: 0 },
    { from: reaches(sun.set) - 0.8, dark: 1 },
    { from: at.end.start - 2, dark: 0 },
  ];
  const sweepAt = (t: number) => {
    const n = turns.findLastIndex((turn) => t >= turn.from);
    return n < 0 ? [0, 0, 1] : [1 - turns[n].dark, turns[n].dark, clamp((t - turns[n].from) / 1.7)];
  };
  const allShots = shots();

  const held = (t: number) => t >= at.years.start - 0.5;
  const minutes = (t: number) => (held(t) ? EVENING + HURRY * (t - at.years.start) : minuteAt(t));
  const monthAt = (t: number) => mix(years.then, years.last, line(t, yearsFrom, yearsTo));
  const draw = (t: number): Scene => {
    const scene = camera(allShots, t);
    scene.t = minutes(t);
    if (t >= at.years.start - 0.5 && t < at.end.start - 0.6) {
      const m = Math.round(monthAt(t));
      // One light is one in four rides from here on, as on the newest Friday.
      const sparse = ease(t, at.years.start - 0.5, 1.6);
      scene.share = mix(1, Math.min(1, years.cabs[m] / years.cabs[years.then]) / latest.oneIn, sparse);
      const swap = ease(t, yearsTo - 0.2, 1);
      scene.cabs = 1 - swap;
      scene.nowCabs = swap;
      scene.apps = years.apps[m] / years.apps[years.last];
    }
    engine.setPicks(t > at.five.start && t < at.rush.start + 0.5 ? airport : null);
    // A fast clock draws long tails; past this they would run into each other.
    inner.speed = held(t) ? HURRY : Math.min(9, Math.abs(minuteAt(t + 0.02) - minuteAt(t - 0.02)) / 0.04);
    inner.sweep = sweepAt(t);
    engine.scene = scene;
    inner.draw();
    return scene;
  };

  // The first second and a half: spots of that Friday, one, ten, a hundred, in no order.
  const specks = $<HTMLCanvasElement>("#specks");
  const ink = specks.getContext("2d")!;
  const drawSpecks = (t: number) => {
    const until = word("print", "Every speck") + 4.4;
    const on = t < until ? 1 - ease(t, until - 1.6, 1.6) : 0;
    show(specks, on);
    if (!on) return;
    // More than this would only be darker than the print that takes over.
    const all = friday.count * 2;
    const most = 150_000;
    const many = Math.min(most, Math.floor(most ** clamp((t - 0.35) / (until - 2.2)) - (t < 0.35 ? 1 : 0)));
    ink.setTransform(2, 0, 0, 2, 0, 0);
    ink.clearRect(0, 0, W, H);
    ink.fillStyle = "#13100c";
    // The first ones are large enough to be seen by themselves.
    const size = mix(9, 1.25, clamp(Math.log10(Math.max(1, many)) / 4.6));
    ink.globalAlpha = mix(1, 0.5, clamp((Math.log10(Math.max(1, many)) - 4) / 2));
    for (let k = 0; k < many; k++) {
      const i = (k * 386_093) % all; // a prime step: every spot once, far from the one before
      const [x, y] = i < friday.count ? [friday.ax[i], friday.ay[i]] : [friday.bx[i - friday.count], friday.by[i - friday.count]];
      const p = engine.project(x, y);
      if (p.visible) ink.fillRect(p.x - size / 2, p.y - size / 2, size, size);
    }
  };

  // What is laid out once.
  const signs = $("#signs");
  signs.innerHTML = SIGNS.map((s) => `<span><i>${s.text}</i></span>`).join("");
  const say = (id: string, html: string, words = false) => `<div id="say-${id}"${words ? ' class="words"' : ""}>${html}</div>`;
  const slow = hours.filter((h) => h.minute >= 180 && h.minute < 480).reduce((a, b) => (b.mph < a.mph ? b : a));
  const before = hours.filter((h) => h.minute >= 480 && h.minute < 660).reduce((a, b) => (b.rides > a.rides ? b : a));
  const dip = hours.filter((h) => h.minute >= before.minute && h.minute < 780).reduce((a, b) => (b.rides < a.rides ? b : a));
  $("#says").innerHTML =
    say("five", `<h2>Friday, 5 a.m.</h2><p>October 15, 2010</p><small>Where and when each ride began and ended is from its meter. The way between is drawn in.</small>`, true) +
    say("rush", `<h2>${slow.mph.toFixed(1)}</h2><p>miles an hour: the typical cab at ${clock(slow.minute)}</p>`) +
    say("towers", `<h2>As tall as the rides that begin there</h2>`, true) +
    say("shift", `<h2>−${Math.round((1 - dip.rides / before.rides) * 100)}%</h2><p>rides begun, from ${clock(before.minute)} to ${clock(dip.minute)}</p>`) +
    say("years", `<h2>Half past seven, for sixteen years</h2><p>One light is ${latest.oneIn} rides</p>`, true) +
    say("now", `<h2>${Math.round((years.cabs[years.last] / years.cabs[years.then]) * 100)}%</h2><p>of the cab rides there were in ${monthOf(day)}</p>`);
  $("#brand").innerHTML = `<svg viewBox="0 0 32 32" width="84" height="84" stroke-width="0.6" stroke-linejoin="round">${MARK.map(([d, tone]) => `<path d="${d}" fill="${tone}" stroke="${tone}"/>`).join("")}</svg>exuvia`;
  $("#files").innerHTML = [
    ["city_print.py", code(cityPrint, "@exuvia.node", 17)],
    ["friday_rides.sql", code(fridayRides, "--", 17)],
    ["friday_hours.sql", code(fridayHours, "select", 17)],
  ]
    .map(([name, html]) => `<pre data-name="${name}">${html}</pre>`)
    .join("");

  // The foot, drawn as the view draws it.
  const most = Math.max(...hours.map((h) => h.rides));
  const top = Math.max(...years.apps, ...years.cabs) * 1.05;
  const xOf = (month: number) => ((month - years.then) / (years.last - years.then)) * 100;
  const curve = (list: number[]) => list.map((v, m) => (v && m >= years.then ? `${xOf(m).toFixed(2)},${(100 - (v / top) * 100).toFixed(2)}` : "")).filter(Boolean).join("L");
  const twice = (inside: string) => `<svg viewBox="0 0 100 100" preserveAspectRatio="none"><linearGradient id="bar-ink" gradientUnits="userSpaceOnUse" x1="0" x2="100" y1="0" y2="0">${Array.from({ length: 13 }, (_, i) => `<stop offset="${i / 12}"/>`).join("")}</linearGradient><clipPath id="CLIP"><rect class="lit-to" x="0" y="-5" width="0" height="110"/></clipPath><g class="dim">${inside}</g><g clip-path="url(#CLIP)">${inside}</g></svg>`;
  const ticks = (list: [number, string][]) => list.map(([left, text]) => `<span class="tick" style="left:${left}%">${text}</span>`).join("");
  $("#strip").innerHTML =
    `<div id="days" style="position:absolute;inset:0">${twice(`<path class="bars" d="${hours.map((h) => `M${((h.minute / DAY) * 100).toFixed(3)},100v${((-h.rides / most) * 100).toFixed(2)}h0.52V100z`).join("")}"/>`).replaceAll("CLIP", "so-far")}` +
    `${ticks([60, 240, 420, 600, 780, 960, 1140, 1320].map((m) => [(m / DAY) * 100, clock(m).replace(":00", "")]))}<div class="gap" style="left:${((dip.minute - 45) / DAY) * 100}%;width:${(110 / DAY) * 100}%;height:122px"></div></div>` +
    `<div id="months" style="position:absolute;inset:0">${twice(`<path class="cabs" d="M0,100L${curve(years.cabs)}L100,100Z"/><path class="apps" vector-effect="non-scaling-stroke" d="M${curve(years.apps)}"/>`).replaceAll("CLIP", "till-now")}` +
    `${ticks([2012, 2014, 2016, 2018, 2020, 2022, 2024, 2026].map((y) => [xOf(years.months.indexOf(`${y}-01`)), String(y)]))}</div><div class="head"></div>`;
  let sum = 0;
  let fares = 0;
  const sums = [[0, 0], ...hours.map((h) => [(sum += h.rides), (fares += h.fares)])];

  const textAt = (x: number) => {
    const dark = ease(engine.darkAt(x, H - 80), 0.3, 0.4);
    return `rgb(${[19, 16, 12].map((d, i) => Math.round(mix(d, [255, 216, 115][i], dark))).join(" ")})`;
  };
  const paperAt = (x: number) => {
    const dark = engine.darkAt(x, H - 80);
    const [from, to] = inner.sweep;
    const dusk = from === to ? 0 : dark * (1 - dark) * 4 * 0.72;
    const [day, night, low] = [[251, 187, 6], [11, 10, 9], [237, 69, 18]];
    return `rgb(${day.map((d, i) => Math.round(mix(mix(d, night[i], dark), low[i], dusk))).join(" ")})`;
  };
  const foot = (t: number) => {
    const on = Math.max(during(t, at.five.start + 0.8, at.years.start + 0.1, 0.6), during(t, at.years.start + 0.3, at.graph.start, 0.6));
    show($("#foot"), on);
    if (!on) return;
    // The night passes over the paper under it as it does over the city.
    const paper = Array.from({ length: 13 }, (_, i) => paperAt((i / 12) * W));
    const strip = $("#strip");
    [...$("#bar-ink").children].forEach((stop, i) => stop.setAttribute("stop-color", textAt(strip.offsetLeft + (i / 12) * strip.offsetWidth)));
    for (const tick of document.querySelectorAll<HTMLElement>("#days .tick")) tick.style.color = textAt(strip.offsetLeft + tick.offsetLeft);
    $("#paper").style.backgroundImage = `linear-gradient(90deg, ${paper.join()})`;
    const later = t > at.years.start + 0.2;
    show($("#days"), later ? 0 : 1);
    show($("#months"), later ? 1 : 0);
    const m = Math.round(monthAt(t));
    const minute = minuteAt(t);
    const left = later ? xOf(monthAt(t)) : (minute / DAY) * 100;
    for (const r of document.querySelectorAll(".lit-to")) r.setAttribute("width", String(left));
    $("#strip .head").style.left = `${left}%`;
    $("#strip .head").style.background = textAt($("#strip").offsetLeft + (left / 100) * $("#strip").offsetWidth);
    const [big, one, two] = [...$("#meter").children];
    if (later) {
      big.textContent = monthOf(years.months[m]).replace(/^(\w{3})\w*/, "$1");
      one.textContent = `${count(years.cabs[m])} by cab`;
      two.textContent = years.apps[m] ? `${count(years.apps[m])} by app` : "No apps yet";
    } else {
      const k = Math.min(hours.length - 1, Math.floor(minute / 10));
      const part = minute / 10 - k;
      big.textContent = clock(minute);
      one.textContent = `${count(mix(sums[k][0], sums[k + 1][0], part))} rides`;
      two.textContent = `$${count(mix(sums[k][1], sums[k + 1][1], part))}`;
    }
    const gap = during(t, word("shift", "a third"), at.night.start + 0.2, 0.4);
    show($("#strip .gap"), gap, `scale(${mix(1.5, 1, gap)})`);
  };

  const film = async (t: number) => {
    const { print, streets, five, rush, towers, shift, years: yrs, now, graph, publish, corner, end } = at;
    const scene = draw(t);
    drawSpecks(t);
    $("#stage").classList.toggle("night", engine.darkAt(W * 0.2, H * 0.4) > 0.5);
    $("#stage").classList.toggle("years", t > yrs.start + 0.2);

    // The window: the whole screen, then a browser showing the page, then the workbench, then the page again.
    const small = ease(t, graph.start - 0.2, 1.3) * (t < corner.start ? 1 : 1 - ease(t, corner.start + 0.2, 1.2));
    const built = word("graph", "Seventeen");
    const running = word("graph", "read the");
    const bench = during(t, running - 0.3, publish.start + 1.2, 0.5);
    const trying = during(t, corner.start - 0.1, end.start - 0.35, 0.5);
    const k = mix(1, mix(0.74, 0.9, bench), small);
    $("#window").style.transform = `translateY(${24 * clamp((1 - k) * 6)}px) scale(${k})`;
    show($("#window"), 1 - during(t, publish.start - 0.1, corner.start + 0.1, 0.4), $("#window").style.transform);
    show($("#bar"), small > 0.01 ? 1 : 0);
    $("#screen").style.borderRadius = small > 0.01 ? "0 0 22px 22px" : "0";
    $("#address").textContent = bench > 0.5 ? "127.0.0.1:7420" : "exuvia.run/demos/nyc-taxi";
    const runImg = $<HTMLImageElement>("#run");
    show(runImg, bench, `scale(${mix(1, 1.62, ease(t, running + 0.3, 1.8))})`);
    runImg.style.transformOrigin = `${mix(80, 6, ease(t, running + 1.8, 4))}% ${mix(52, 64, ease(t, running + 2, 3.6))}%`;
    if (bench > 0) {
      const real = run[run.length - 1][0] * line(t, running + 0.5, publish.start - 0.6);
      await footage(runImg, `../shots/run/${(run.filter(([s]) => s <= real).pop() ?? run[0])[1]}`);
    }
    const cornerImg = $<HTMLImageElement>("#corner");
    show(cornerImg, trying);
    const mark = $("#pointer");
    show(mark, 0);
    show($("#pointer i"), 0);
    if (trying > 0) {
      const f = Math.floor(clamp((t - corner.start) * 30, 0, pointer.length - 1));
      await footage(cornerImg, `../shots/corner/${String(f).padStart(4, "0")}.jpg`);
      const [x, y] = pointer[f];
      show(mark, Math.min(trying, ease(t, corner.start + 0.9, 0.5)), `translate(${x}px, ${y}px)`);
      const pressed = pointer.findLastIndex(([, , c], i) => c && i <= f);
      const since = pressed < 0 ? 1 : clamp((f - pressed) / 16);
      show($("#pointer i"), (1 - since) * 0.9, `scale(${mix(0.25, 1.1, since)})`);
    }
    show($("#shade"), during(t, built - 0.2, running + 0.1, 0.4));

    // Words.
    show($("#title"), during(t, 0.5, streets.start - 0.3, 0.9));
    show($("#spots"), ease(t, word("print", "Every speck"), 0.6));
    $("#spots b").textContent = count(spots * clamp(ease(t, word("print", "Every speck"), print.end - 1.6 - word("print", "Every speck"))));
    const says: [string, number, number][] = [
      ["five", five.start + 1, rush.start],
      ["rush", word("rush", "nine miles") - 0.5, towers.start + 0.1],
      ["towers", towers.start + 1, word("towers", "The tallest") - 0.1],
      ["shift", word("shift", "a third"), at.night.start + 0.2],
      ["years", yrs.start + 0.8, now.start + 0.3],
      ["now", word("now", "less than"), graph.start - 0.2],
    ];
    for (const [id, a, b] of says) show($(`#say-${id}`), during(t, a, b, 0.45), `translateY(${(1 - ease(t, a, 0.7)) * 26}px)`);
    [...signs.children].forEach((el, n) => {
      const sign = SIGNS[n];
      const on = during(t, sign.from, sign.to, 0.35);
      const p = on > 0 ? engine.project(...sign.at, sign.top ? engine.topAt(...sign.at) : 0) : null;
      show(el as HTMLElement, p?.visible ? on : 0, p ? `translate(${p.x}px, ${p.y}px)` : "");
    });
    foot(t);

    // Three of the files.
    [...$("#files").children].forEach((el, n) => {
      const from = built - 0.2 + n * 0.35;
      show(el as HTMLElement, during(t, from, running + 0.1, 0.4), `translate(${110 + n * 480}px, ${200 + n * 70 + (1 - ease(t, from, 0.7)) * 90}px)`);
    });

    // Published.
    show($("#publish"), during(t, publish.start + 0.1, corner.start + 0.1, 0.4));
    const typed = COMMAND.slice(0, Math.round(COMMAND.length * line(t, publish.start + 0.3, publish.start + 2.2)));
    $("#publish pre").innerHTML = `<i>$</i> ${typed}${t > publish.start + 2.6 ? "\n<u>published drawn_by_cabs -&gt; dist</u>" : ""}`;
    [word("publish", "no server"), word("publish", "every Monday")].forEach((s, i) => show($(`#publish li:nth-child(${i + 1})`), ease(t, s, 0.5), `translateY(${(1 - ease(t, s, 0.7)) * 26}px)`));
    const zero = ease(t, word("publish", "zero") - 0.1, 0.5);
    show($("#publish > strong"), zero, `scale(${mix(0.8, 1, zero)})`);

    show($("#end"), ease(t, end.start + 0.5, 0.9));
    show($("#black"), Math.max(ease(t, total - 0.9, 0.8), during(t, end.start - 0.75, end.start + 0.45, 0.35)));
    return scene;
  };

  const scenes = Object.fromEntries(Object.entries(at).map(([id, s]) => [id, { start: s.start, dur: s.dur }]));
  Object.assign(window, { FILM: { total, scenes, poster: at.end.start + 3.4 }, seek: (t: number) => film(t) });
  await document.fonts.ready;
  while (!inner.ready.every(Boolean)) await new Promise((done) => setTimeout(done, 50));
  await film(0);
  Object.assign(window, { READY: true });
}
start().catch((error) => {
  throw error;
});
