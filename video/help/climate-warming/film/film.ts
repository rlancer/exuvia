/**
 * "Every month since 1850: how it was made", as a pure function of time:
 * `seek(t)` puts the whole picture where it belongs at second t, and
 * tools/render.mjs calls it once per frame (README, "A film of a view").
 *
 * The globe is the demo's own: this file imports the view's engine, shaders,
 * colours and data code and moves its camera itself. The rest is footage
 * (../shots, made by ../capture.mjs) or type.
 */
import planetGrid from "../../../../examples/climate_warming/nodes/planet_grid.py" with { type: "text" };
import type { Climate, CountryRow, FrameRow, MonthRow, StationRow } from "../../../../examples/climate_warming/views/living_planet/data";
import { ACROSS, BIN, CELLS, DECADES, build, loadEarth, parseCountries, signed } from "../../../../examples/climate_warming/views/living_planet/data";
import earth from "../../../../examples/climate_warming/views/living_planet/earth.json";
import type { Scene } from "../../../../examples/climate_warming/views/living_planet/engine";
import { Engine } from "../../../../examples/climate_warming/views/living_planet/engine";
import { MARK } from "../../../../examples/climate_warming/views/living_planet/mark";
import { GLOBAL_GAIN, heatCss, heatText } from "../../../../examples/climate_warming/views/living_planet/ramp";
import { GLOBE_FS } from "../../../../examples/climate_warming/views/living_planet/shaders";
import { FAHRENHEIT } from "../../../../examples/climate_warming/views/living_planet/units";

import script from "../script.json";
import timings from "../audio/timings.json";

const W = 1920;
const H = 1080;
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
let clock = 0;
for (const s of script.segments as { id: Id; lead?: number; pad: number }[]) {
  const lead = s.lead ?? script.lead;
  const dur = lead + timings[s.id].duration + s.pad;
  at[s.id] = { start: clock, said: clock + lead, end: clock + dur, dur };
  clock += dur;
}
const total = clock;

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

// ---- the camera -----------------------------------------------------------
const REST: Scene = { lon: 0, lat: 16, dist: 6, x: 0, y: 0, year: 1850, heat: 1, lights: 1, day: 0.9, ring: 0, stand: 0, spike: 0, stations: 0, fly: 0, decade: 0, ember: 0, since: 0, dim: 1 };
interface Shot {
  from: number;
  /** Seconds it takes to get there from the shot before. */
  over: number;
  scene: (t: number) => Partial<Scene>;
}
/** The state at t: every shot begun so far, each eased in over the one before. */
function camera(shots: Shot[], t: number): Scene {
  let now = { ...REST, ...shots[0].scene(t) };
  for (const shot of shots.slice(1)) {
    if (t < shot.from) break;
    const next = { ...REST, ...shot.scene(t) };
    const u = ease(t, shot.from, shot.over);
    // Longitude goes the short way round.
    const turn = ((((next.lon - now.lon) % 360) + 540) % 360) - 180;
    next.lon = now.lon + turn;
    for (const k of Object.keys(now) as (keyof Scene)[]) now[k] = mix(now[k], next[k], u);
  }
  return now;
}

function filmShots(last: number): Shot[] {
  const { rings, spiral, page, grid, globe, stations, publish, end } = at;
  const grow = (t: number) => mix(1850, last, Math.pow(line(t, 0.6, rings.end + 0.3), 0.9));
  return [
    { from: 0, over: 0, scene: (t) => ({ lon: -70 + t * 7, lat: mix(38, 17, ease(t, 0, 9)), dist: mix(4.4, 5.5, ease(t, 0, 8)), x: 0.12, year: grow(t), ring: 1, heat: 1, ember: 0.5, dim: ease(t, 0, 1.6) }) },
    { from: spiral.start - 0.2, over: 2.6, scene: (t) => ({ lon: 5 + (t - spiral.start) * 19, lat: 13, dist: 5.9, x: 0.08, y: -0.02, year: last, ring: 1, stand: 1, heat: 0.75, ember: 0.4 }) },
    { from: page.start - 0.7, over: 1.8, scene: (t) => ({ lon: -60 + (t - page.start) * 5, lat: 19, dist: 6.6, x: 0.4, year: last, ring: 1, heat: 0.95, ember: 0.5 }) },
    { from: grid.start - 0.6, over: 0.1, scene: (t) => ({ lon: 20 + (t - grid.start) * 6, lat: 14, dist: 3.3, x: 0.66, y: 0, year: mix(1850, last, line(t, grid.start, grid.end)), heat: 1.15, ember: 0.8 }) },
    { from: globe.start - 0.6, over: 0.1, scene: (t) => ({ lon: 60 + (t - globe.start) * 7, lat: 22, dist: 3.25, x: 0.42, year: mix(1850, last, ease(t, globe.start + 4.6, 6.4)), heat: 1.2 * ease(t, globe.start + 4.2, 1.6), lights: 1, day: 1, ember: ease(t, globe.start + 7, 3) }) },
    { from: stations.start - 0.3, over: 1.8, scene: (t) => ({ lon: 195 + (t - stations.start) * 11, lat: 36, dist: 3.5, x: 0, y: -0.1, year: last, heat: 0.12, lights: 0.4, stations: 0.9 * ease(t, stations.start + 0.4, 1), spike: 0.95 * ease(t, stations.start + 0.7, 2.2) }) },
    {
      from: stations.said + 3.9,
      over: 2,
      scene: (t) => ({ lon: 260 + (t - stations.start) * 3, lat: 30, dist: 1.95, y: -2.05, year: last, heat: 0.4, stations: 1, spike: 0.6, fly: 1, decade: 7 * ease(t, stations.said + 7, 5.2) }),
    },
    { from: publish.start - 0.4, over: 1.6, scene: (t) => ({ lon: 20 + (t - publish.start) * 4, lat: 17, dist: 5.2, year: last, ring: 0.9, heat: 0.8, ember: 0.4, dim: 0.3 }) },
    { from: end.start - 0.5, over: 0.1, scene: (t) => ({ lon: 10 + (t - end.start) * 9, lat: mix(26, 15, ease(t, end.start, 7)), dist: mix(6, 6.7, ease(t, end.start, 8)), y: 0.07, year: last, ring: 1, heat: 1, ember: 0.7 }) },
  ];
}

/** The website's loop: the rings grow, then stand. Its last second fades into its first (README). */
const LOOP = 15;
const loopShots = (last: number): Shot[] => [
  { from: 0, over: 0, scene: (t) => ({ lon: -60 + t * 8, lat: 20, dist: 5.8, x: 0.3, year: mix(1850, last, line(t, 0, 8)), ring: 1, heat: 1, ember: 0.5 }) },
  { from: 8.4, over: 2.6, scene: (t) => ({ lon: 5 + (t - 8.4) * 20, lat: 14, dist: 6.2, x: 0.3, year: last, ring: 1, stand: 1, heat: 0.8, ember: 0.5 }) },
];

// ---- what is drawn once ---------------------------------------------------
const escape = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;");
/** Real lines of planet_grid.py, from the decorator to where the missing values go. */
function python(): string {
  const all = planetGrid.split("\n");
  const from = all.findIndex((l) => l.startsWith("@exuvia.node"));
  const to = all.findIndex((l) => l.includes("anom[anom <"));
  return all
    .slice(from, to + 1)
    .map((l) =>
      escape(l)
        .replace(/("[^"]*"|'[^']*')/g, "<u>$1</u>")
        .replace(/(^|\s)(def|if|not|with|as|raise|return)(?=\s)/g, "$1<b>$2</b>"),
    )
    .join("\n");
}
const glsl = () =>
  GLOBE_FS.slice(GLOBE_FS.indexOf("void main"))
    .split("\n")
    .map((l) => escape(l).replace(/(\/\/.*)$/, "<i>$1</i>").replace(/\b(float|vec2|vec3|vec4|void|if|return|for|int)\b/g, "<b>$1</b>"))
    .join("\n");

/** Each year's map as a small picture with the coastline on it. */
function tiles(climate: Climate, countries: ReturnType<typeof parseCountries>): HTMLCanvasElement[] {
  const w = 256;
  const h = 128;
  const land = new Path2D();
  for (const c of countries) for (const p of c.polygons) for (const ring of p) ring.forEach(([x, y], i) => (i ? land.lineTo : land.moveTo).call(land, ((x + 180) / 360) * w, ((90 - y) / 180) * h));
  const cells = document.createElement("canvas");
  cells.width = 72;
  cells.height = 36;
  const small = cells.getContext("2d")!;
  return Array.from({ length: climate.years }, (_, year) => {
    for (let i = 0; i < CELLS; i++) {
      small.fillStyle = heatCss(climate.cells[year * CELLS + i] / 10, 0.02);
      small.fillRect(i % 72, 35 - Math.floor(i / 72), 1, 1);
    }
    const tile = document.createElement("canvas");
    tile.width = w;
    tile.height = h;
    const ctx = tile.getContext("2d")!;
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(cells, 0, 0, w, h);
    ctx.strokeStyle = "rgb(225 235 255 / 0.34)";
    ctx.lineWidth = 0.7;
    ctx.stroke(land);
    return tile;
  });
}

const PLOT = { min: -2, max: 5.7, left: 230, right: 1690, floor: 975, top: 440 };
const plotX = (v: number) => PLOT.left + ((v - PLOT.min) / (PLOT.max - PLOT.min)) * (PLOT.right - PLOT.left);
function plot(climate: Climate): string {
  const row = (PLOT.floor - PLOT.top) / climate.tallest;
  let path = `M${PLOT.left},${PLOT.floor}`;
  for (let b = Math.round(PLOT.min / BIN); b < Math.round(PLOT.max / BIN); b++) {
    const y = PLOT.floor - ((climate.firstShape.get(b) ?? 0) / ACROSS) * row;
    path += `L${plotX(b * BIN)},${y}L${plotX((b + 1) * BIN)},${y}`;
  }
  const ticks = FAHRENHEIT.ticks.map((v, i, all) => `<text x="${plotX(v * FAHRENHEIT.degree)}" y="${PLOT.floor + 42}" text-anchor="middle">${v ? signed(v, 0) : 0}${i === all.length - 1 ? " °F" : ""}</text>`).join("");
  return (
    `<path d="${path}"/><line x1="${PLOT.left}" x2="${PLOT.right}" y1="${PLOT.floor + 4}" y2="${PLOT.floor + 4}"/>` +
    `<line class="normal" x1="${plotX(0)}" x2="${plotX(0)}" y1="${PLOT.top - 20}" y2="${PLOT.floor}"/>` +
    `<text x="${plotX(0) - 16}" y="${PLOT.top}" text-anchor="end">their own normal</text>${ticks}`
  );
}

// ---- the picture ----------------------------------------------------------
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
const COMMAND = "exuvia publish-view climate_warming living_planet --out dist";

async function start() {
  const json = async <T>(name: string): Promise<T> => (await fetch(`../shots/${name}.json`)).json();
  const [frames, months, stationRows, countryRows, run, pointer] = await Promise.all([
    json<FrameRow[]>("data/frames"),
    json<MonthRow[]>("data/months"),
    json<StationRow[]>("data/stations"),
    json<CountryRow[]>("data/countries"),
    json<[number, string][]>("run/frames"),
    json<[number, number, number][]>("explore/pointer"),
  ]);
  const climate = build(frames, months, stationRows);
  const last = climate.lastYear;
  window.requestAnimationFrame = () => 0; // the engine draws when seek says so
  const canvas = $<HTMLCanvasElement>("#planet");
  const engine = new Engine(canvas, climate, await loadEarth(earth), { ...REST }, false);
  const inner = engine as unknown as { draw(): void; clock: number; ringLon: number };
  const perDegree = (((PLOT.right - PLOT.left) / (PLOT.max - PLOT.min)) / W) * 2;
  engine.plot = { x0: (PLOT.left / W) * 2 - 1 - PLOT.min * perDegree, perDegree, floor: 1 - (PLOT.floor / H) * 2, perRow: ((PLOT.floor - PLOT.top) / climate.tallest / H) * 2 };

  $("#code").innerHTML = python();
  $("#glsl").innerHTML = glsl();
  $("#plot").innerHTML = plot(climate);
  $("#brand").innerHTML = `<svg viewBox="0 0 32 32" width="84" height="84" stroke-width="0.6" stroke-linejoin="round">${MARK.map(([d, tone]) => `<path d="${d}" fill="${tone}" stroke="${tone}"/>`).join("")}</svg>exuvia`;
  const sheet = tiles(climate, parseCountries(countryRows));
  const maps = $<HTMLCanvasElement>("#maps");
  const mapsCtx = maps.getContext("2d")!;
  mapsCtx.imageSmoothingQuality = "high";
  const readings = climate.months.length * CELLS;

  const draw = (scene: Scene, t: number) => {
    engine.scene = scene;
    inner.ringLon = scene.lon;
    inner.clock = t;
    inner.draw();
  };

  /** The sheet of maps: laid out a year at a time, then pulled into the globe. */
  const drawMaps = (t: number) => {
    const { maps: m, globe } = at;
    const on = t > m.start - 0.4 && t < globe.start + 2.4;
    show(maps, on ? 1 : 0);
    if (!on) return;
    mapsCtx.setTransform(2, 0, 0, 2, 0, 0);
    mapsCtx.globalAlpha = 1;
    mapsCtx.clearRect(0, 0, W, H);
    mapsCtx.fillStyle = "#04060b";
    mapsCtx.globalAlpha = Math.min(ease(t, m.start - 0.4, 0.4), 1 - ease(t, globe.start - 0.2, 1.2));
    mapsCtx.fillRect(0, 0, W, H);
    const cols = 15;
    const w = 110;
    const h = 55;
    const gap = 6;
    const left = (W - cols * (w + gap) + gap) / 2;
    const top = (H - 12 * (h + gap + 16) + 16) / 2;
    const [cx, cy] = [W / 2 + 0.42 * (W / 2), H / 2];
    mapsCtx.font = '600 21px "Archivo"';
    mapsCtx.fillStyle = "#a9b2c3";
    mapsCtx.textBaseline = "middle";
    sheet.forEach((tile, i) => {
      const born = m.start + 0.1 + (i / sheet.length) * 5.2;
      const inn = ease(t, born, 0.45);
      const gone = ease(t, globe.start - 0.35 + (i / sheet.length) * 0.9, 1.2);
      const row = Math.floor(i / cols);
      if (i % cols === 0) {
        mapsCtx.globalAlpha = inn * (1 - ease(t, globe.start - 0.4, 0.4));
        mapsCtx.fillText(String(climate.firstYear + i), left - 62, top + row * (h + gap + 16) + h / 2);
      }
      // Each lands on its own spot of the globe.
      const angle = i * 2.4;
      const reach = 330 * Math.sqrt((i + 0.5) / sheet.length);
      const alpha = inn * (1 - gone * gone);
      if (alpha <= 0) return;
      const x = mix(left + (i % cols) * (w + gap) + w / 2, cx + reach * Math.cos(angle), gone);
      const y = mix(top + row * (h + gap + 16) + h / 2, cy + reach * Math.sin(angle), gone);
      const k = mix(1.5, 1, inn) * mix(1, 0.7, gone);
      mapsCtx.globalAlpha = alpha;
      mapsCtx.drawImage(tile, x - (w * k) / 2, y - (h * k) / 2, w * k, h * k);
    });
  };

  const film = async (t: number) => {
    const { rings, spiral, page, graph, grid, maps: m, globe, stations, publish, explore, end } = at;
    const scene = camera(filmShots(last), t);
    draw(scene, t);

    // The window: whole screen, then a browser showing the page, then the workbench, then the page again.
    const framed = t < grid.start;
    const small = framed ? ease(t, page.start + 1.7, 1.5) : 0;
    const workbench = ease(t, graph.start - 0.1, 0.5) * (framed ? 1 : 0);
    const trying = during(t, explore.start - 0.3, explore.end + 0.3, 0.6);
    let k = mix(1, 0.76, small);
    k = mix(k, mix(0.84, 0.93, line(t, graph.start, graph.end)), workbench);
    const frame = $("#window");
    frame.style.transform = `translateY(${22 * clamp((1 - k) * 6)}px) scale(${k})`;
    frame.style.opacity = String(framed ? 1 - ease(t, grid.start - 0.4, 0.38) : ease(t, grid.start, 0.4));
    $("#bar").style.opacity = String(small > 0.01 ? 1 : 0);
    $("#screen").style.borderRadius = k < 0.999 ? "0 0 22px 22px" : "0";
    $("#address").textContent = workbench > 0.5 ? "127.0.0.1:7420" : "exuvia.run/demos/climate-warming";
    show($("#controls"), during(t, page.start + 0.7, graph.start + 0.5, 0.7));
    const runImg = $<HTMLImageElement>("#run");
    // Closer on the graph while it runs, from its first files across to its last.
    show(runImg, workbench, `scale(${mix(1, 1.5, ease(t, graph.start + 1.2, 2.2))})`);
    runImg.style.transformOrigin = `${mix(6, 92, ease(t, graph.start + 3.6, 5))}% 58%`;
    if (workbench > 0) {
      const real = run[run.length - 1][0] * line(t, graph.start + 1.2, graph.end - 1.6);
      await footage(runImg, `../shots/run/${(run.filter(([s]) => s <= real).pop() ?? run[0])[1]}`);
    }
    const exploreImg = $<HTMLImageElement>("#explore");
    show(exploreImg, trying);
    const mark = $("#pointer");
    if (trying > 0) {
      const f = Math.floor(clamp((t - explore.start + 0.3) * 30, 0, pointer.length - 1));
      await footage(exploreImg, `../shots/explore/${String(f).padStart(4, "0")}.jpg`);
      const [x, y] = pointer[f];
      show(mark, trying, `translate(${x}px, ${y}px)`);
      const pressed = pointer.findLastIndex(([, , c], i) => c && i <= f);
      const since = pressed < 0 ? 1 : clamp((f - pressed) / 16);
      show($("#pointer i"), (1 - since) * 0.9, `scale(${mix(0.25, 1.1, since)})`);
    } else {
      show(mark, 0);
      show($("#pointer i"), 0);
    }

    drawMaps(t);
    show($("#shade"), Math.max(during(t, grid.start - 0.2, grid.end + 0.1), 0.9 * during(t, globe.start + 1, globe.end + 0.3, 0.8)));

    // The year on the globe, where the globe is alone.
    const index = clamp(Math.round(scene.year - climate.firstYear), 0, climate.years - 1);
    const degrees = climate.yearly[index];
    const year = $("#year");
    show(year, Math.max(during(t, 0.8, page.start + 0.2, 0.7), during(t, globe.start + 4.2, globe.end, 0.6)));
    $("#year strong").textContent = String(climate.firstYear + index);
    $("#year span").textContent = FAHRENHEIT.change(degrees, 2);
    $("#year span").style.color = heatText(degrees * GLOBAL_GAIN);
    const mark15 = engine.project(engine.ringPoint(climate.months.length - (climate.months.length % 12) + 122, 1.8));
    show($("#limit"), during(t, spiral.start + 1.8, page.start - 0.3, 0.4) * (scene.stand > 0.9 ? 1 : 0), `translate(${mark15.x}px, ${mark15.y}px) translate(-50%, calc(-135% - 62px))`);
    show($("#title"), during(t, 1, spiral.start + 0.2, 0.9));

    // One file, and what it brings in.
    const code = during(t, grid.start, grid.end, 0.5);
    show($("#code"), code, `translateY(${(1 - ease(t, grid.start, 0.9)) * 30}px)`);
    show($("#readings"), code);
    $("#readings strong").textContent = Math.round(readings * ease(t, grid.start + 0.3, 5)).toLocaleString("en-US");

    // The globe, layer by layer, and the shader that draws it.
    const third = globe.said + 7;
    const steps = [globe.start + 1.4, globe.start + 4.4, third, globe.end];
    [...$("#layers").children].forEach((p, i) => show(p as HTMLElement, during(t, steps[i], steps[i + 1], 0.45), `translateY(${(1 - ease(t, steps[i], 0.7)) * 24}px)`));
    show($("#layers"), 1);
    show($("#glsl"), 0.26 * during(t, third - 0.2, globe.end, 0.6), `translateY(${-(t - third) * 60}px)`);

    // The stations as a histogram.
    const flown = during(t, stations.said + 5.3, publish.start, 0.6);
    show($("#plot"), flown);
    const d = Math.min(DECADES.length - 1, Math.round(scene.decade));
    show($("#shift"), flown);
    const share = climate.above[d] * 100;
    $("#shift").innerHTML = `<span>${DECADES[d]}s</span>: <span>${share.toFixed(share > 99 ? 1 : 0)}%</span> ran warmer than normal`;

    // Published.
    const out = during(t, publish.start + 0.1, explore.start + 0.1, 0.5);
    show($("#publish"), out);
    const typed = COMMAND.slice(0, Math.round(COMMAND.length * line(t, publish.start + 0.3, publish.start + 2.3)));
    $("#publish pre").innerHTML = `<i>$</i> ${typed}${t > publish.start + 2.7 ? "\n<u>published living_planet -&gt; dist</u>" : ""}`;
    [2.6, 5.4, 7.2].forEach((s, i) => show($(`#publish li:nth-child(${i + 1})`), ease(t, publish.said + s, 0.5), `translateY(${(1 - ease(t, publish.said + s, 0.7)) * 26}px)`));
    const zero = ease(t, publish.said + 9.7, 0.5);
    show($("#publish > strong"), zero, `scale(${mix(0.8, 1, zero)})`);

    show($("#end"), ease(t, end.start + 0.5, 0.9));
    show($("#black"), Math.max(1 - ease(t, 0, 0.8), ease(t, total - 0.9, 0.8), during(t, explore.end - 0.35, end.start + 0.6, 0.35)));
  };

  let play = film;
  const scenes = Object.fromEntries(Object.entries(at).map(([id, s]) => [id, { start: s.start, dur: s.dur }]));
  Object.assign(window, {
    FILM: { total, scenes, poster: at.end.start + 3.4 },
    seek: (t: number) => play(t),
    play(name: string) {
      if (name !== "loop") throw new Error(`no clip "${name}"`);
      for (const el of document.querySelectorAll<HTMLElement>("#stage > :not(#window), #bar, #screen > :not(canvas)")) el.style.display = "none";
      const shots = loopShots(last);
      play = async (t) => draw(camera(shots, t), t);
      Object.assign(window, { FILM: { total: LOOP, scenes: { loop: { start: 0, dur: LOOP } } } });
    },
  });
  await document.fonts.ready;
  await new Promise((done) => setTimeout(done, 100)); // the canvas has its size
  await film(0);
  Object.assign(window, { READY: true });
}
start().catch((error) => {
  throw error;
});
