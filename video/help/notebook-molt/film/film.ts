/**
 * "The notebook molts": an upright, silent film for a feed, as a pure
 * function of time. `seek(t)` puts the whole picture where it belongs at second
 * t, and tools/render.mjs calls it once per frame (README, "A film of a view").
 *
 * A notebook grows past what anyone can follow, cracks like a shell, and its
 * dots (the overview film's field, ../../../src) become files in a graph. The
 * notebook is drawn; everything of exuvia after it is footage (../shots, made
 * by ../capture.mjs), sped up where the picture says so.
 */
import { build as mesh, STAGES } from "../../../../site/src/lib/poly";
import { Light } from "../../../src/light.js";
import { AWAY, DOTS, buffer, clamp, dice, ease, ink, mix, out, smooth } from "../../../src/shapes.js";
import script from "../script.json";

// The cut for a feed is 4:5. `--cut short` is 9:16, where YouTube lays the title over the foot of the
// picture: everything sits a little lower, clear of that, and only the notebook runs on under it.
const cut = new URLSearchParams(location.search).get("cut") as keyof typeof script.cuts | null;
const [W, H] = cut ? script.cuts[cut] : script.size;
const DROP = Math.round((H - 1350) / 3);
const MORE = H - 1350 - DROP;
for (const [name, value] of [["high", H], ["drop", DROP], ["more", MORE]] as const) document.documentElement.style.setProperty(`--${name}`, `${value}px`);
document.documentElement.classList.toggle("tall", MORE > 0);
/** A place on the 4:5 page, from its top, as the dots count: up from the middle of the picture. */
const up = (y: number) => H / 2 - DROP - y;
const $ = <T extends Element = HTMLElement>(selector: string) => document.querySelector(selector) as unknown as T;

// ---- time -----------------------------------------------------------------
type Id = "love" | "flood" | "folder" | "rerun" | "molt" | "agent" | "runs" | "lake" | "app" | "team" | "end";
const at = {} as Record<Id, { start: number; end: number; dur: number }>;
let total = 0;
for (const { id, dur } of script.segments as { id: Id; dur: number }[]) {
  at[id] = { start: total, end: total + dur, dur };
  total += dur;
}
/** Up over `len` from a, and down again by b. */
const during = (t: number, a: number, b: number, len = 0.4) => Math.min(ease(t, a, len), 1 - ease(t, b - len, len));
const show = (el: HTMLElement | SVGElement, opacity: number, transform = "") => {
  el.style.opacity = String(opacity);
  el.style.visibility = opacity > 0.002 ? "visible" : "hidden";
  el.style.transform = transform;
};
/** In from below, and out where it stands. */
const rise = (el: HTMLElement, t: number, a: number, b: number, by = 60) => show(el, Math.min(ease(t, a, 0.35), 1 - ease(t, b - 0.35, 0.35)), `translateY(${(1 - out(t, a, 0.7)) * by}px)`);

// ---- the notebook -----------------------------------------------------------
const escape = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;");
const colour = (code: string) =>
  escape(code)
    .replace(/(#.*)$/gm, "<a>$1</a>")
    .replace(/("[^"]*")/g, "<q>$1</q>")
    .replace(/\b(import|from|as|def|return|for|in|if|lambda|try|except|not|pass)\b(?![^<]*<\/a>)/g, "<s>$1</s>");

/** The chart, as a plotting library draws one: white, with a blue line. */
function chart(yearly: [number, number][], wide: number, high: number, id = ""): string {
  const [l, r, top, floor] = [84, wide - 26, 26, high - 52];
  const x = (year: number) => mix(l, r, (year - 1850) / 176);
  const y = (v: number) => mix(floor, top, (v + 0.35) / 1.95);
  const path = yearly.map(([year, v], i) => `${i ? "L" : "M"}${x(year).toFixed(1)},${y(v).toFixed(1)}`).join("");
  const size = high > 300 ? 24 : 19;
  const ticks = [1850, 1900, 1950, 2000].map((v) => `<path d="M${x(v)},${floor}v8" stroke="#222" stroke-width="2"/><text x="${x(v)}" y="${floor + 36}" text-anchor="middle">${v}</text>`).join("");
  const marks = [0, 0.5, 1, 1.5].map((v) => `<path d="M${l},${y(v)}h-8" stroke="#222" stroke-width="2"/><text x="${l - 14}" y="${y(v) + size / 3}" text-anchor="end">${v.toFixed(1)}</text>`).join("");
  return `<svg ${id} width="${wide}" height="${high}" viewBox="0 0 ${wide} ${high}" font-family="Inter Variable" font-size="${size}" fill="#222"><rect x="${l}" y="${top}" width="${r - l}" height="${floor - top}" fill="none" stroke="#222" stroke-width="2"/>${ticks}${marks}<path class="line" pathLength="1" d="${path}" fill="none" stroke="#1f77b4" stroke-width="4" stroke-linejoin="round"/></svg>`;
}

// What an agent leaves in a notebook when it is asked for one more thing, twenty times over.
const WRITTEN = [
  `df2 = df.copy()\ndf2["decade"] = df2.year // 10 * 10`,
  `# fix: handle missing months\ndf_fixed = df2.dropna(subset=["temp"])`,
  `def smooth(s, w=10):\n    return s.rolling(w).mean()`,
  `yearly_v2 = smooth(yearly, w=5)\nyearly_v2.plot()`,
  `# try again without outliers\ndf_final = df_fixed[df_fixed.temp.abs() < 9]`,
  `df_final2 = df_final.merge(stations,\n    on="id", how="left")`,
  `for d in decades:\n    plot_one(df_final2, d)`,
  `# TODO: remove\ntmp = df_final2.head(500)`,
  `df_clean = df_final2.query("ok")\ndf_clean.shape`,
  `import numpy as np\nslope = np.polyfit(x, y, 1)[0]`,
  `df = df_clean  # overwrite`,
  `results = results_v3 if ok else results`,
];
const CELLS = 64;

interface Cell {
  el: HTMLElement;
  count: HTMLElement;
  out: HTMLElement | null;
  bottom: number;
  top: number;
}
function notebook(yearly: [number, number][]): Cell[] {
  const page = $("#cells");
  const add = (code: string, output = "") => {
    const el = document.createElement("div");
    el.className = "cell";
    el.innerHTML = `<div class="in"><small></small><pre>${colour(code)}</pre></div>${output}`;
    page.append(el);
  };
  add(`import pandas as pd`);
  add(`df = pd.read_csv("noaa_monthly.csv")`);
  add(`yearly = df.groupby("year").temp.mean()\nyearly.plot()`, `<div class="out">${chart(yearly, 838, 500, 'id="first"')}</div>`);
  add(
    `plot_decades(df_clean)`,
    `<div class="out error"><pre><b>NameError</b>\n----> 1 plot_decades(df_clean)\n\n<b>NameError</b>: name 'df_clean' is not defined</pre></div><div class="out fine">${chart(yearly.filter(([year]) => year % 10 === 0), 838, 230)}</div>`,
  );
  for (let i = 4; i < CELLS; i++) {
    const code = WRITTEN[(i * 5 + 1) % WRITTEN.length];
    add(code, /plot/.test(code) ? `<div class="out">${chart(yearly.map(([year, v]) => [year, v * (0.6 + dice(i) * 0.4)]), 838, 210)}</div>` : /shape$/.test(code) ? `<div class="out"><pre>(${Math.round(900 + dice(i) * 90000)}, ${3 + (i % 9)})</pre></div>` : "");
  }
  return [...page.children].map((el) => ({ el: el as HTMLElement, count: el.querySelector("small")!, out: el.querySelector<HTMLElement>(".out:not(.error)"), top: 0, bottom: 0 }));
}

// ---- the dots' shapes ---------------------------------------------------------
type Dot = [x: number, y: number, z: number, r: number, g: number, b: number, size: number];
type Buffer = ReturnType<typeof buffer>;
type Shape = (o: Buffer, t: number) => void;
interface Spec {
  x: number;
  put(t: number, i: number): Dot;
}
const LIGHT = [0.62, 0.74, 1];
const fixed = (list: Dot[], light: (t: number) => number = () => 1): Spec[] =>
  list.map((d) => ({
    x: d[0],
    put: (t) => {
      const l = light(t);
      return [d[0], d[1], d[2], d[3] * l, d[4] * l, d[5] * l, d[6]];
    },
  }));
/** All DOTS of them, from left to right, those left over as dust. */
function shape(specs: Spec[]): Shape {
  const all = specs.length > DOTS ? specs.filter((_, i) => Math.floor((i * DOTS) / specs.length) !== Math.floor(((i - 1) * DOTS) / specs.length)) : [...specs];
  while (all.length < DOTS) {
    const n = all.length;
    const [x, y, z] = [(dice(n, 5) - 0.5) * 2300, (dice(n, 7) - 0.5) * 2100 * (H / 1350), dice(n, 8) * 1200 - 900];
    const l = 0.3 * (0.3 + 0.7 * dice(n, 9));
    all.push({ x, put: (t) => [x + Math.sin(t * 0.2 + n) * 14, y + Math.sin(t * 0.3 + n) * 8, z, 0.42 * l, 0.56 * l, l, 1.7] });
  }
  all.sort((a, b) => a.x - b.x);
  return (o, t) => all.forEach((spec, i) => ([o.x[i], o.y[i], o.z[i], o.r[i], o.g[i], o.b[i], o.s[i]] = spec.put(t, i)));
}
const round = (pen: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number) => {
  pen.beginPath();
  pen.roundRect(x, y, w, h, r);
  pen.stroke();
};
const NOTE = { x: 40, y: 366, w: 1000, h: 1100 + MORE };
/** Where the notebook gives: down its middle, in facets. */
const CRACK: [number, number][] = [[520, 366], [574, 452], [492, 560], [590, 668], [500, 770], [566, 880], [470, 988], [556, 1100], [496, 1210], [560, 1350], ...(MORE ? ([[486, 1470], [570, 1590], [510, 1350 + MORE]] as [number, number][]) : [])];

/** The outline the notebook leaves, the crack in it: what is left behind. */
const outline = (many: number, deep: number) =>
  ink(
    (pen: CanvasRenderingContext2D) => {
      pen.strokeStyle = "#fff";
      pen.lineWidth = 5;
      round(pen, 60, 60, 760, 660, 22);
      pen.lineWidth = 3.4;
      pen.beginPath();
      pen.moveTo(60, 128);
      pen.lineTo(820, 128);
      pen.stroke();
      for (const [y, h] of [[156, 66], [240, 66], [324, 190], [532, 66], [616, 80]]) round(pen, 160, y, 632, h, 10);
    },
    { many, deep, colour: () => LIGHT, gain: 0.85, size: 2.6, closest: 2.4, sheet: [880, 780] },
  ) as Dot[];

const FILES = [
  { name: "planet_grid", kind: "py", x: 262, y: 470, w: 330 },
  { name: "ghcn_monthly", kind: "py", x: 800, y: 470, w: 340 },
  { name: "planet_frames", kind: "py", x: 196, y: 720, w: 312 },
  { name: "planet_monthly", kind: "sql", x: 540, y: 720, w: 336 },
  { name: "station_trends", kind: "py", x: 884, y: 720, w: 312 },
  { name: "app", kind: "", x: 540, y: 1080, w: 560 },
];
const WIRES = [[0, 2], [0, 3], [1, 4], [2, 5], [3, 5], [4, 5]];
const tall = (i: number) => (i === 5 ? 300 : 92);

function files(): Shape {
  const specs: Spec[] = [];
  FILES.forEach((f, c) => {
    const [w, h] = [f.w, tall(c)];
    const many = Math.round((w + h) * 2.1);
    for (let j = 0; j < many; j++) {
      let d = (j / many) * 2 * (w + h);
      const [x, y] = d < w ? [d, 0] : (d -= w) < h ? [w, d] : (d -= h) < w ? [w - d, h] : [0, h - (d - w)];
      const tone = c === 5 ? [0.55, 0.75, 1] : [0.32, 0.72, 0.6];
      specs.push(...fixed([[f.x - w / 2 + x - W / 2, up(f.y - h / 2 + y), 0, tone[0], tone[1], tone[2], 2.8]]));
    }
  });
  WIRES.forEach(([a, b], w) => {
    const [ax, ay] = [FILES[a].x - W / 2, up(FILES[a].y) - tall(a) / 2];
    const [bx, by] = [FILES[b].x - W / 2, up(FILES[b].y) + tall(b) / 2];
    const bend = (ay - by) * 0.55;
    const path = (u: number) => {
      const v = 1 - u;
      const k = [v * v * v, 3 * v * v * u, 3 * v * u * u, u * u * u];
      return [(k[0] + k[1]) * ax + (k[2] + k[3]) * bx, k[0] * ay + k[1] * (ay - bend) + k[2] * (by + bend) + k[3] * by];
    };
    for (let j = 0; j < 1100; j++) {
      const from = j / 1100;
      const pace = 0.07 + 0.07 * dice(j, w + 20);
      const off = (dice(j, w + 40) + dice(j, w + 80) - 1) * 10;
      const spark = dice(j, w + 4) > 0.965;
      specs.push({
        x: path(from)[0],
        put: (t) => {
          const u = (from + t * pace) % 1;
          const [x, y] = path(u);
          const l = spark ? 1.2 : 0.42;
          return [x + off * Math.sqrt(Math.sin(Math.PI * u)), y, 0, 0.42 * l, 0.62 * l, l, spark ? 4.6 : 2.2];
        },
      });
    }
  });
  return shape(specs);
}

/** The lobster, out of the shell it had: its surface in dots, lit from the upper left. */
function lobster(pose: (t: number) => { x: number; y: number; z: number; unit: number; yaw: number }): Spec[] {
  const { v, tris } = mesh(STAGES[4]);
  const corner = (i: number) => [v[i * 3], v[i * 3 + 1], v[i * 3 + 2]];
  const sum: number[] = [];
  let area = 0;
  for (let f = 0; f < tris.length; f += 3) {
    const [a, b, c] = [corner(tris[f]), corner(tris[f + 1]), corner(tris[f + 2])];
    const [p, q] = [b.map((n, k) => n - a[k]), c.map((n, k) => n - a[k])];
    sum.push((area += Math.hypot(p[1] * q[2] - p[2] * q[1], p[2] * q[0] - p[0] * q[2], p[0] * q[1] - p[1] * q[0]) + 0.02));
  }
  const [tc, ts] = [Math.cos(0.62), Math.sin(0.62)];
  const live = new Float32Array(v.length);
  const lit = new Float32Array(tris.length / 3);
  let now = Number.NaN;
  const move = (t: number) => {
    if (t === now) return;
    now = t;
    const { x, y, z, unit, yaw } = pose(t);
    const [cos, sin] = [Math.cos(yaw), Math.sin(yaw)];
    for (let i = 0; i < v.length; i += 3) {
      const [X, Y] = [v[i] * cos - v[i + 1] * sin, v[i] * sin + v[i + 1] * cos];
      live[i] = X * unit + x;
      live[i + 1] = -(Y * tc - v[i + 2] * ts) * unit + y;
      live[i + 2] = (Y * ts + v[i + 2] * tc) * unit + z;
    }
    for (let f = 0; f < tris.length; f += 3) {
      const [a, b, c] = [tris[f] * 3, tris[f + 1] * 3, tris[f + 2] * 3];
      const p = [0, 1, 2].map((k) => live[b + k] - live[a + k]);
      const q = [0, 1, 2].map((k) => live[c + k] - live[a + k]);
      let n = [p[1] * q[2] - p[2] * q[1], p[2] * q[0] - p[0] * q[2], p[0] * q[1] - p[1] * q[0]];
      const long = Math.hypot(...n) || 1;
      if (n[2] < 0) n = n.map((k) => -k);
      lit[f / 3] = clamp((n[0] * -0.42 + n[1] * 0.5 + n[2] * 0.76) / long);
    }
  };
  const many = 17500;
  let f = 0;
  return Array.from({ length: many }, (_, j) => {
    while (sum[f] < ((j + 0.5) / many) * area) f++;
    let [p, q] = [dice(j, 1), dice(j, 2)];
    if (p + q > 1) [p, q] = [1 - p, 1 - q];
    const face = f;
    const [a, b, c] = [tris[face * 3] * 3, tris[face * 3 + 1] * 3, tris[face * 3 + 2] * 3];
    const spec: Spec = {
      x: 0,
      put: (t) => {
        move(t);
        const on = (k: number) => live[a + k] * (1 - p - q) + live[b + k] * p + live[c + k] * q;
        const l = 0.12 + 0.95 * lit[face] ** 1.7;
        const glint = clamp((lit[face] - 0.8) * 2.4);
        return [on(0), on(1), on(2), (mix(0.2, 0.44, l) + glint * 0.5) * l, (mix(0.32, 0.61, l) + glint * 0.35) * l, l, 2.7];
      },
    };
    spec.x = spec.put(at.end.start + 1)[0];
    return spec;
  });
}

// ---- the picture --------------------------------------------------------------
async function footage(el: HTMLImageElement, src: string): Promise<void> {
  if (el.dataset.src === src) return;
  el.dataset.src = src;
  el.src = src;
  await el.decode();
}
interface Box {
  x: number;
  y: number;
  width: number;
  height: number;
}

async function start() {
  const json = async <T>(name: string): Promise<T> => (await fetch(`../shots/${name}.json`)).json();
  type Frames = [number, string][];
  const [yearly, take, shellFrames, graphFrames] = await Promise.all([
    json<[number, number][]>("yearly"),
    json<{ node: string; marks: Record<"type" | "sent" | "file" | "done", number>; after: Record<string, Box> }>("agent"),
    json<Frames>("claude/frames"),
    json<Frames>("graph/frames"),
  ]);
  await Promise.all([document.fonts.load('700 40px "JetBrains Mono Variable"'), document.fonts.load('500 40px "JetBrains Mono Variable"'), document.fonts.load('500 40px "Inter Variable"')]);

  const heads = script.segments.flatMap(({ id, dur, lines }) =>
    (lines as [number, string][]).map(([from, text], i) => {
      const el = document.createElement("h1");
      el.textContent = text;
      $("#heads").append(el);
      const begin = at[id as Id].start + from;
      return { el, begin, end: i + 1 < lines.length ? at[id as Id].start + (lines[i + 1][0] as number) : at[id as Id].start + dur };
    }),
  );

  // The notebook, and where each of its cells is while it has its charts.
  const cells = notebook(yearly);
  const error = cells[3].el.querySelector<HTMLElement>(".error")!;
  error.style.display = "none";
  for (const c of cells) [c.top, c.bottom] = [c.el.offsetTop, c.el.offsetTop + c.el.offsetHeight];
  const VIEW = 924 + MORE;
  const line = $<SVGPathElement>("#first .line");
  line.style.strokeDasharray = "1";
  const rerunAt = at.rerun.start + 1.0;
  const ran = [0.75, 1.0, 1.35].map((s) => rerunAt + s); // the first three cells, then the fourth stops
  const stop = rerunAt + 1.75;
  const crackAt = at.molt.start + 0.25;
  const burst = at.molt.start + 1.15;

  function drawNotebook(t: number) {
    const again = t >= rerunAt;
    // Cells come faster and faster.
    const n = Math.min(CELLS, 3 + Math.floor((CELLS - 3) * clamp((t - at.flood.start - 0.1) / (at.flood.dur - 0.5)) ** 1.7 + (t > at.flood.start + 0.1 ? 1 : 0)));
    cells.forEach((c, i) => {
      c.el.style.visibility = i < n ? "visible" : "hidden";
      let count = i < 3 ? String(i + 1) : String(3 + Math.floor(dice(i, 3) * 140));
      if (again) count = t < rerunAt + 0.4 ? " " : i < 3 ? (t >= ran[i] ? String(i + 1) : "*") : i === 3 ? (t >= stop ? "4" : "*") : " ";
      c.count.textContent = `[${count}]:`;
      if (c.out) c.out.style.visibility = i < n && (!again || (i === 2 && t >= ran[2])) ? "inherit" : "hidden";
    });
    const failed = again && t >= stop;
    error.style.display = failed ? "" : "none";
    cells[3].out!.style.display = failed ? "none" : "";
    line.style.strokeDashoffset = String(1 - ease(t, 0.2, 2.0));
    $("#count").textContent = `${n} cells`;
    const down = Math.max(0, cells[n - 1].bottom + 24 - VIEW);
    // Newest cell in view as they come; then back to the top, to where it stops.
    let y = down;
    if (t > at.flood.start && !again) {
      const exact = 3 + (CELLS - 3) * clamp((t - at.flood.start - 0.1) / (at.flood.dur - 0.5)) ** 1.7;
      const k = Math.min(CELLS - 1, Math.floor(exact));
      y = Math.max(0, mix(cells[Math.max(0, k - 1)].bottom, cells[k].bottom, exact - Math.floor(exact)) + 24 - VIEW);
      if (n === CELLS) y = down;
    }
    if (again) y = mix(down, 0, ease(t, rerunAt + 0.15, 0.6)) + mix(0, cells[3].top - 575, ease(t, stop - 0.35, 0.6));
    $("#cells").style.transform = `translateY(${-y}px)`;
    $("#again").style.background = again && t < rerunAt + 0.5 ? "#3d5fae" : "";
  }

  // ---- the dots
  const lines = ink(
    (pen: CanvasRenderingContext2D) => {
      drawNotebook(at.molt.start);
      pen.strokeStyle = pen.fillStyle = "#9db9ff";
      pen.lineWidth = 5;
      round(pen, NOTE.x, NOTE.y + DROP, NOTE.w, NOTE.h, 18);
      pen.lineWidth = 3;
      const stage = $("#stage").getBoundingClientRect();
      for (const el of document.querySelectorAll<HTMLElement>("#cells .in pre, #cells .out")) {
        const box = el.getBoundingClientRect();
        const y = box.top - stage.top;
        if (y > H || y < NOTE.y + DROP + 100 || getComputedStyle(el).visibility === "hidden" || !box.height) continue;
        pen.strokeStyle = el.classList.contains("error") ? "#ff7b8e" : "#7fa2f5";
        round(pen, box.left - stage.left, y, box.width, box.height, 8);
        if (el.tagName === "PRE") {
          pen.font = '700 26px "JetBrains Mono Variable"';
          pen.fillStyle = "#c5d5ff";
          (el.textContent ?? "").split("\n").forEach((text, i) => pen.fillText(text, box.left - stage.left + 18, y + 42 + i * 37.7));
        }
      }
    },
    { many: 26000, deep: 30, gain: 0.8, closest: 2.2, sheet: [W, H] },
  ) as Dot[];
  /** The outline, open where it cracked: its right half pulled off a little. */
  const opened = ([x, y, z, ...rest]: Dot): Dot => {
    const seam = 34 * (Math.abs((((y + 1000) / 62) % 2) - 1) * 2 - 1);
    const side = x > seam ? 1 : -1;
    const lean = side * 0.045;
    return [(x * Math.cos(lean) + y * Math.sin(lean) + side * 17) * 0.76 - 170, (y * Math.cos(lean) - x * Math.sin(lean)) * 0.76 + up(705), z - 120, ...rest];
  };
  const poseOf = (t: number) => {
    const k = ease(t, at.end.start + 1.5, 2.9);
    return { x: mix(-170, 70, k), y: up(mix(705, 880, k)) + Math.sin(t * 1.5) * 4, z: mix(-60, 190, k), unit: 47, yaw: 0.3 + 0.06 * Math.sin(t * 0.9) - 0.1 * Math.sin(Math.PI * k) };
  };
  const shell = outline(11500, 24).map(opened);
  const CUES: { at: number; over: number; stray: number; shape: Shape }[] = [
    { at: -10, over: 1, stray: 0, shape: shape([]) },
    { at: at.rerun.start, over: 2, stray: 0, shape: shape(fixed(lines, (t) => ease(t, burst - 0.25, 0.4))) }, // behind the notebook, unseen
    { at: burst + 0.15, over: 1.9, stray: 330, shape: files() },
    { at: at.agent.start, over: 1.4, stray: 200, shape: shape([]) },
    { at: at.end.start - 0.25, over: 2.0, stray: 320, shape: shape([...fixed(shell, (t) => 0.5 + 0.5 * ease(t, at.end.start + 1.6, 1)), ...lobster(poseOf)]) },
  ];
  const canvas = $<HTMLCanvasElement>("#light");
  const light = new Light(canvas, DOTS, devicePixelRatio, [W, H]);
  const [A, B] = [buffer(), buffer()];
  const WAIT = Float32Array.from({ length: DOTS }, (_, i) => (i / DOTS) * 0.3 + dice(i) * 0.3);

  function drawDots(t: number) {
    let k = CUES.length - 1;
    while (CUES[k].at > t) k--;
    const cue = CUES[k];
    const m = clamp((t - cue.at) / cue.over);
    cue.shape(B, t);
    const moving = m < 1 && k > 0;
    if (moving) CUES[k - 1].shape(A, t);
    for (let i = 0; i < DOTS; i++) {
      let [x, y, z, r, g, b, s] = [B.x[i], B.y[i], B.z[i], B.r[i], B.g[i], B.b[i], B.s[i]];
      if (moving) {
        const u = smooth(clamp((m - WAIT[i]) / 0.4));
        const off = Math.sin(Math.PI * u);
        const far = off * cue.stray;
        x = mix(A.x[i], x, u) + (dice(i, 1) - 0.5) * far;
        y = mix(A.y[i], y, u) + (dice(i, 2) - 0.5) * far;
        z = mix(A.z[i], z, u) + (dice(i, 3) - 0.5) * far * 1.6;
        const lift = 1 + off * 0.5;
        [r, g, b] = [mix(A.r[i], r, u) * lift + off * 0.035, mix(A.g[i], g, u) * lift + off * 0.05, mix(A.b[i], b, u) * lift + off * 0.09];
        s = mix(A.s[i], s, u);
      }
      const near = AWAY / Math.max(200, AWAY - z);
      light.data.set([x * near, y * near, s * near, r, g, b], i * 6);
    }
    const flash = Math.exp(-(((t - burst - 0.1) / 0.35) ** 2));
    light.draw({ globe: [0, 0, 1, 0], glow: [0.24, 0.42, 1], ground: [0.022 + flash * 0.05, 0.04 + flash * 0.09, 0.105 + flash * 0.24], groundAt: [0, -160], time: t, dim: 1 });
  }

  // ---- the files' names, on their dots
  const names = FILES.map((f, i) => {
    const el = document.createElement("div");
    el.className = `file${i === 5 ? " app" : ""}`;
    el.innerHTML = i === 5 ? '<img src="../../../../examples/climate_warming/views/living_planet/card.png" alt=""><span>the app</span>' : `<span>${f.name}<em>.${f.kind}</em></span>`;
    Object.assign(el.style, { left: `${f.x - f.w / 2}px`, top: `${f.y - tall(i) / 2}px`, width: `${f.w}px`, height: `${tall(i)}px` });
    $("#files").append(el);
    return el;
  });
  $("#crack polyline").setAttribute("points", CRACK.map((p) => p.join(",")).join(" "));
  $("#crack polyline").setAttribute("pathLength", "1");
  ($("#crack polyline") as unknown as SVGElement).style.strokeDasharray = "1";
  await Promise.all([...document.images].filter((image) => image.src).map((image) => image.decode()));

  // Where the take is at second t of the film: typing, then waiting, faster than they were; then what came of it.
  const { marks } = take;
  const begin = at.agent.start + 0.5;
  const TAKE = [[begin, marks.type], [begin + 2.5, marks.sent], [begin + 4.6, marks.file], [begin + 5.4, marks.file + 1.6], [at.agent.end, marks.done + 0.8]];
  const realAt = (t: number) => {
    const k = Math.max(1, TAKE.findIndex(([s]) => s >= t));
    const [[a, from], [b, to]] = [TAKE[k - 1], TAKE[k]];
    return mix(from, to, clamp((t - a) / (b - a)));
  };
  const frame = (frames: Frames, second: number) => (frames.findLast(([s]) => s <= second) ?? frames[0])[1];
  // The node is on the canvas from about when its file was written.
  const born = begin + 5.0;
  const box = take.after[take.node];
  const TOP = 360; // where the node's own panel begins in those pictures

  // Everyone has this folder.
  const DUMPED = [["noaa_monthly.csv", "38 MB"], ["clean.parquet", "4.1 MB"], ["clean_v2.parquet", "4.1 MB"], ["clean_v2_final.parquet", "3.9 MB"], ["clean_v2_final_FIXED.parquet", "3.9 MB"], ["yearly (1).parquet", "12 KB"], ["df_old.pkl", "61 MB"], ["tmp.parquet", "0 B"], ["use_this_one.parquet", "4.0 MB"], ["test3.parquet", "4.0 MB"], ["dont_delete.parquet", "88 MB"], ["tmp2.parquet", "0 B"]];
  const dumped = DUMPED.map(([name, size]) => {
    const el = document.createElement("li");
    el.innerHTML = `${name}<span>${size}</span>`;
    $("#folder ul").append(el);
    return el;
  });

  function halves(t: number) {
    const on = t >= crackAt && t < burst + 0.7;
    const whole = $("#notebook");
    show(whole, t < crackAt ? 1 : 0);
    for (const [id, side] of [["left", -1], ["right", 1]] as const) {
      const el = $(`#${id}`);
      if (on && !el.childElementCount) {
        el.innerHTML = whole.innerHTML.replace('id="cells"', 'class="cells"').replace(/ id="[^"]*"/g, "");
        const cut = CRACK.map(([x, y]) => `${x - NOTE.x}px ${y - NOTE.y + (y === 1350 + MORE ? 60 : 0)}px`);
        const edge = side < 0 ? ["-60px -60px", ...cut, `-60px ${NOTE.h}px`] : ["1060px -60px", ...cut, `1060px ${NOTE.h}px`];
        el.style.clipPath = `polygon(${edge.join(",")})`;
        el.style.transformOrigin = "50% 110%";
      }
      const apart = ease(t, burst - 0.25, 0.9);
      const strain = 0.12 * ease(t, crackAt + 0.1, 0.7);
      show(el, on ? 1 - ease(t, burst, 0.5) : 0, `translateX(${side * (apart + strain) * 46}px) rotate(${side * (apart + strain) * 3.4}deg)`);
    }
    const crack = $<SVGElement>("#crack");
    show(crack, on ? 1 - ease(t, burst + 0.05, 0.5) : 0);
    ($("#crack polyline") as unknown as SVGElement).style.strokeDashoffset = String(1 - ease(t, crackAt, 0.75));
  }

  const film = async (t: number) => {
    const { folder, rerun, molt, agent, runs, lake, app, team, end } = at;
    drawDots(t);
    for (const { el, begin: from, end: to } of heads) {
      // The first is there from the first frame: a feed shows that one still.
      const on = Math.min(from === 0 ? 1 : ease(t, from, 0.3), 1 - ease(t, to - 0.2, 0.2));
      show(el, on, `translateY(${from === 0 ? 0 : (1 - out(t, from, 0.5)) * 26}px)`);
    }

    // The notebook.
    if (t < crackAt) drawNotebook(t);
    else drawNotebook(molt.start);
    halves(t);
    const shake = Math.exp(-Math.max(0, t - stop) * 9) * (t >= stop ? 1 : 0);
    if (t < crackAt) $("#notebook").style.transform = `translateX(${Math.sin((t - stop) * 70) * 9 * shake}px)`;

    // Where its data went.
    rise($("#folder"), t, folder.start + 0.1, folder.end + 0.15, 120);
    dumped.forEach((el, i) => show(el, ease(t, folder.start + 0.35 + 2.4 * (i / dumped.length) ** 0.8, 0.12)));

    // The pointer goes for the button that has never worked for anyone.
    const press = clamp((t - rerunAt) / 0.4);
    const go = ease(t, rerun.start + 0.15, 0.7);
    show($("#pointer"), during(t, rerun.start + 0.1, rerunAt + 0.9, 0.25), `translate(${mix(760, 330, go)}px, ${mix(880, 452, go)}px)`);
    show($("#pointer i"), t >= rerunAt ? 1 - press : 0, `scale(${mix(0.3, 1.2, press)})`);

    // Files.
    names.forEach((el, i) => {
      const from = burst + 1.25 + i * 0.12;
      show(el, Math.min(ease(t, from, 0.4), 1 - ease(t, agent.start - 0.1, 0.35)), `scale(${mix(0.94, 1, out(t, from, 0.5))})`);
    });

    // Claude Code, over the graph it is working in.
    const real = realAt(t);
    const [term, graph] = [$("#claude"), $("#graph")];
    rise(term, t, agent.start + 0.1, agent.end + 0.1);
    rise(graph, t, agent.start + 0.25, agent.end + 0.1);
    if (t > agent.start && t < agent.end + 0.2) {
      const [img, picture] = [$<HTMLImageElement>("#claude img"), $<HTMLImageElement>("#graph img")];
      await footage(img, `../shots/claude/${frame(shellFrames, real)}`);
      // The foot of the terminal, where it is asked and answers.
      img.style.width = "1000px";
      const scrolled = mix(933 - 376, 262, ease(t, begin + 2.75, 0.5));
      img.style.transform = `translateY(${-scrolled}px)`;
      await footage(picture, `../shots/graph/${frame(graphFrames, real)}`);
      const close = ease(t, born + 0.25, 1.2);
      const k = mix(1000 / 760, 2.7, close);
      const [cx, cy] = [mix(380, Math.min(box.x + box.width / 2 - 60, 760 - 500 / 2.7), close), mix(555, box.y - 25, close)];
      picture.style.width = "760px";
      picture.style.transform = `translate(${500 - cx * k}px, ${mix(273, 250, close) - cy * k}px) scale(${k})`;
      const ring = $("#graph u");
      Object.assign(ring.style, { width: `${box.width * k + 16}px`, height: `${box.height * k + 16}px` });
      show(ring, ease(t, born + 0.9, 0.4), `translate(${500 + (box.x - cx) * k - 8}px, ${mix(273, 250, close) + (box.y - cy) * k - 8}px)`);
    }

    // What it made: its chart, then its runs.
    for (const id of ["data", "kept"]) {
      const img = $<HTMLImageElement>(`#${id} img`);
      img.style.width = "1000px";
      img.style.transform = `translateY(${-TOP * (1000 / 600)}px)`;
    }
    rise($("#data"), t, runs.start + 0.1, runs.end + 0.1);
    rise($("#kept"), t, runs.start + 1.9, runs.end + 0.1, 90);

    // The app.
    rise($("#app"), t, app.start + 0.1, app.end + 0.1, 90);
    if (t > app.start && t < app.end + 0.2) {
      const img = $<HTMLImageElement>("#app img");
      img.style.width = "1000px";
      await footage(img, `../shots/page/${String(Math.floor(clamp((t - app.start - 0.1) * 30 * (168 / 135), 0, 167))).padStart(4, "0")}.jpg`);
    }

    // The lake, then a hub with a team on it: of each page the part that matters, as wide as the window.
    const pages: [id: string, x: number, y: number, wide: number, from: number, to: number][] = [
      ["storage", 0, 130, 640, lake.start + 0.1, lake.end + 0.1],
      ["tables", 0, 88, 640, lake.start + 0.7, lake.start + 3.6],
      ["query", 0, 349, 640, lake.start + 3.4, lake.end + 0.1],
      ["share", 40, 48, 560, team.start + 0.1, team.start + 3.15],
      ["databases", 49, 78, 591, team.start + 2.9, team.start + 5.95],
      ["audit", 49, 78, 591, team.start + 5.7, team.end + 0.1],
    ];
    pages.forEach(([id, x, y, wide, from, to]) => {
      rise($(`#${id}`), t, from, to, 90);
      const img = $<HTMLImageElement>(`#${id} img`);
      img.style.width = "640px";
      img.style.transform = `scale(${1000 / wide}) translate(${-x}px, ${-y}px)`;
    });

    show($("#define"), ease(t, end.start + 0.5, 0.5), `translateY(${(1 - out(t, end.start + 0.5, 0.7)) * 26}px)`);
    show($("#define p"), ease(t, end.start + 2.4, 0.5));
    show($("#where"), ease(t, end.start + 3.9, 0.5), `translateY(${(1 - out(t, end.start + 3.9, 0.7)) * 26}px)`);
    const windowed = Math.max(1 - ease(t, burst - 0.1, 0.5), during(t, agent.start, team.end + 0.1, 0.5));
    show($("#glow"), windowed);
  };

  await film(0);
  Object.assign(window, { FILM: { total, scenes: at, poster: 2.8 }, seek: film, READY: true });
}
start().catch((error) => {
  throw error;
});
