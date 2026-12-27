/**
 * "What could go wrong: how it was made", as a pure function of time: `seek(t)` puts the whole picture where it
 * belongs at second t, and tools/render.mjs calls it once per frame (README, "A film of a view").
 *
 * The 144 reports are the same 144 things from the first scene to the last: sheets of paper with their own text,
 * then a wall of downloads, then the squares of the page's grid, then the passages of the search index. All of it
 * is drawn from the project's tables (../data.py). The page and the workbench are footage (../capture.mjs).
 */
import reader from "../../../../examples/sec_research/lib/reader.py" with { type: "text" };
import pageCode from "../../../../examples/sec_research/views/company_worries/App.tsx" with { type: "text" };
import searchCode from "../../../../examples/sec_research/views/company_worries/Search.tsx" with { type: "text" };
import { MARK } from "../../../../examples/nyc_taxi/views/drawn_by_cabs/mark";
import marks from "../audio/marks.json";
import timings from "../audio/timings.json";
import script from "../script.json";

const $ = <T extends Element = HTMLElement>(selector: string) => document.querySelector(selector) as unknown as T;

// ---- time -----------------------------------------------------------------
type Id = keyof typeof timings;
interface Span {
  start: number;
  end: number;
  dur: number;
  /** When its line begins. */
  said: number;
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
  const where = script.segments.find((s) => s.id === id)!.text.indexOf(text);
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
const count = (n: number) => Math.round(n).toLocaleString("en-US");
const day = (date: string) => new Date(`${date}T12:00:00`).toLocaleDateString("en-US", { month: "long", day: "numeric", year: "numeric" });

// ---- the project's data (../data.py) --------------------------------------
interface Report {
  company: string;
  ticker: string;
  sector: string;
  year: number;
  filed: string;
  text: string;
}
interface Film {
  words: number;
  days: number;
  reports: Report[];
  trends: { theme: string; year: number; companies: number; filed: number }[];
  squares: { theme: string; ticker: string; year: number; weight: number }[];
  read: { company: string; filed: string; text: string; quotes: { theme: string; quote: string; from: number; to: number }[] };
  held: { full: number; questions: number; short: number; phrases: number };
  index: { question: string; groups: number; x: number[]; y: number[]; cluster: number[]; report: number[]; middle: [number, number][]; near: number[]; opened: number; best: { point: number }[] };
}
const YEARS = [2021, 2022, 2023, 2024, 2025, 2026];
const THEME = "Artificial intelligence";
const LIGHT = ["#25221a", "#51431c", "#a57f16", "#ffcf33"];
const PAPER = "#f7f2e4";
const FIRST = { company: "Costco", year: 2026 };
/** Another word in the model's sentence, to show what the check does with it. */
const CHECKED = { theme: "Hiring and labor relations", word: "qualified", instead: "loyal" };

const escape = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;");
/** Real lines of a file, with just enough color to read as code. */
const code = (text: string, from: string, lines: number) => {
  const all = text.split("\n");
  const first = all.findIndex((l) => l.trimStart().startsWith(from));
  if (first < 0) throw new Error(`no line starts with "${from}"`);
  const cut = all.slice(first, first + lines);
  const indent = Math.min(...cut.filter((l) => l.trim()).map((l) => l.search(/\S/)));
  return cut
    .map((l) => l.slice(indent))
    .map((l) =>
      /^\s*#/.test(l)
        ? `<i>${escape(l)}</i>`
        : escape(l)
            .replace(/("[^"]*")/g, "<u>$1</u>")
            .replace(/(^|[\s([])(def|for|in|return|with|as|if|from|import|and|lambda|not|None)(?=[\s,():]|$)/g, "$1<b>$2</b>"),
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
const COMMAND = "exuvia publish-view sec_research company_worries --out dist";

async function start() {
  const json = async <T>(name: string): Promise<T> => (await fetch(`../shots/${name}.json`)).json();
  const [film, run, states, bench] = await Promise.all([json<Film>("data/film"), json<[number, string][]>("run/frames"), json<Record<string, [number, number]>>("page/states"), json<Record<string, [number, number]>>("nodes/states")]);
  await Promise.all([...document.querySelectorAll<HTMLImageElement>("img[data-still]")].map((el) => footage(el, `../shots/nodes/${el.dataset.still}.png`)));
  for (const font of ['30px "Page"', '30px "Sans"', '30px "Mono"']) if (!(await document.fonts.load(font)).length) throw new Error(`${font} is missing (fonts-urw-base35 has P052)`);

  const { reports, index } = film;
  // The page's order: by sector, then by name.
  const companies = [...new Map(reports.map((r) => [r.ticker, r])).values()].sort((a, b) => a.sector.localeCompare(b.sector) || a.company.localeCompare(b.company));
  const row = new Map(companies.map((c, n) => [c.ticker, n]));
  const sector = new Map(companies.map((c) => [c.ticker, [...new Set(companies.map((o) => o.sector))].indexOf(c.sector)]));
  const weight = new Map(film.squares.filter((s) => s.theme === THEME).map((s) => [`${s.ticker}/${s.year}`, s.weight]));
  const lit = YEARS.map((y) => film.trends.find((r) => r.theme === THEME && r.year === y)!.companies);
  // The narration says these.
  if (lit.join() !== "5,5,6,16,17,21" || reports.length !== 144 || companies.length !== 24 || Math.round(film.words / 1e5) !== 15 || Math.round(index.x.length / 1000) !== 19)
    throw new Error(`the data has moved on from the narration: ${lit}, ${reports.length} reports, ${film.words} words, ${index.x.length} passages`);
  const hero = reports.findIndex((r) => r.company === FIRST.company && r.year === FIRST.year);
  const reading = reports.findIndex((r) => r.company === film.read.company && r.filed === film.read.filed);

  // ---- sheets of paper ----------------------------------------------------
  const desk = $<HTMLCanvasElement>("#desk");
  const pen = desk.getContext("2d")!;
  const SHEET = { w: 680, h: 880, pad: 52, size: 30, step: 44, top: 150 };
  type Line = { text: string; from: number };
  const wrap = (p: CanvasRenderingContext2D, text: string, width: number): Line[] => {
    const lines: Line[] = [];
    let now = "";
    let from = 0;
    for (const m of text.matchAll(/(\S+)(\s*)/g)) {
      if (now && p.measureText(now + m[1]).width > width) {
        lines.push({ text: now, from });
        [now, from] = ["", m.index];
      }
      now += m[1] + " ";
      if (m[2].includes("\n")) {
        lines.push({ text: now, from });
        [now, from] = ["", m.index + m[0].length];
      }
    }
    if (now) lines.push({ text: now, from });
    return lines;
  };
  /** The highlight behind characters a to b of a text laid out in lines. */
  const highlight = (p: CanvasRenderingContext2D, lines: Line[], a: number, b: number, x: number, y: (n: number) => number, size: number) => {
    p.fillStyle = "#ffdf6b";
    lines.forEach((l, n) => {
      const [i, j] = [Math.max(a, l.from) - l.from, Math.min(b, l.from + l.text.trimEnd().length) - l.from];
      if (j <= i) return;
      const left = p.measureText(l.text.slice(0, i)).width;
      p.fillRect(x + left - 3, y(n) - size * 0.86, p.measureText(l.text.slice(i, j)).width + 6, size * 1.2);
    });
  };
  const front = (p: CanvasRenderingContext2D, r: Report, marked = 0) => {
    p.fillStyle = PAPER;
    p.fillRect(0, 0, SHEET.w, SHEET.h);
    p.fillStyle = "#655d4b";
    p.font = '22px "Sans"';
    p.fillText(r.company, SHEET.pad, 66);
    p.fillText(`Annual report, filed ${day(r.filed)}`, SHEET.pad, 98);
    p.font = `${SHEET.size}px "Page"`;
    const lines = wrap(p, r.text, SHEET.w - SHEET.pad * 2).slice(0, Math.floor((SHEET.h - SHEET.top - 24) / SHEET.step));
    if (marked) highlight(p, lines, 0, Math.round(marked), SHEET.pad, (n) => SHEET.top + 20 + n * SHEET.step, SHEET.size);
    p.fillStyle = "#211d14";
    lines.forEach((l, n) => p.fillText(l.text, SHEET.pad, SHEET.top + 20 + n * SHEET.step));
  };
  const sprites = reports.map((r) => {
    const c = new OffscreenCanvas(SHEET.w * 0.5, SHEET.h * 0.5);
    const p = c.getContext("2d") as unknown as CanvasRenderingContext2D;
    p.scale(0.5, 0.5);
    front(p, r);
    return c;
  });
  const sentence = reports[hero].text.indexOf(".") + 1;

  // ---- where the 144 are --------------------------------------------------
  interface Place {
    x: number;
    y: number;
    w: number;
    h: number;
    alpha: number;
    /** 1 a sheet, 0 a square. */
    paper: number;
    /** 1 downloaded, 0 only its outline. */
    here: number;
  }
  const SMALL = { w: 62, h: 80 };
  const pile = (i: number) => ({ x: 116 + row.get(reports[i].ticker)! * 72.2, y: 366 + (reports[i].year - 2021) * 111 });
  const zoomed = 880 / SMALL.h;
  const zoomOut = (t: number) => 1 - ease(t, at.pile.start - 0.2, 2.6);
  const first = (i: number, t: number): Place => {
    // The camera is on one sheet, and draws back until all of them are there.
    const u = zoomOut(t);
    const z = zoomed ** u;
    const [me, one] = [pile(i), pile(hero)];
    const [ox, oy] = [mix(one.x, 1118, u), mix(one.y, 100, u)];
    return { x: ox + (me.x - one.x) * z, y: oy + (me.y - one.y) * z, w: SMALL.w * z, h: SMALL.h * z, alpha: i === hero ? 1 : 1 - ease(u, 0.45, 0.45), paper: 1, here: 1 };
  };
  const [askedAt, hadAt] = [word("fetch", "ask"), word("fetch", "reports")];
  const fetchedAt = (i: number) => mix(askedAt + 0.9, hadAt + 0.6, i / (reports.length - 1));
  const slot = (i: number) => ({ x: 1046 + (i % 13) * 62, y: 66 + Math.floor(i / 13) * 79, w: 53, h: 69 });
  const wall = (i: number, t: number): Place => ({ ...slot(i), alpha: mix(1, 0.4, ease(t, word("fetch", "so the next"), 0.8)), paper: 1, here: ease(t, fetchedAt(i), 0.35) });
  const away = (i: number): Place => ({ ...slot(i), alpha: 0, paper: 1, here: 1 });
  const square = (i: number) => {
    const { ticker, year } = reports[i];
    return { x: 1262 + (year - 2021) * 93, y: 92 + row.get(ticker)! * 36.4 + sector.get(ticker)! * 13, w: 86, h: 30 };
  };
  const grid = (i: number): Place => ({ ...square(i), alpha: 1, paper: 0, here: 1 });
  const gone = (i: number): Place => ({ ...grid(i), alpha: 0 });
  const small = (i: number): Place => ({ x: 800 + row.get(reports[i].ticker)! * 43.6, y: 216 + (reports[i].year - 2021) * 110, w: 33, h: 43, alpha: 1, paper: 1, here: 1 });
  const burst = word("meaning", "nineteen");
  const spread = (i: number): Place => ({ ...small(i), alpha: 0 });
  const steps: { from: number; over: number; each: number; place: (i: number, t: number) => Place }[] = [
    { from: 0, over: 0, each: 0, place: first },
    { from: at.build.start - 0.4, over: 0.7, each: 0, place: (i) => ({ ...first(i, at.build.start), alpha: 0 }) },
    { from: at.fetch.start - 0.2, over: 1, each: 0.004, place: (i, t) => wall(i, t) },
    { from: at.read.start - 0.3, over: 0.7, each: 0, place: away },
    { from: at.grid.start - 0.3, over: 1.5, each: 0.006, place: grid },
    { from: at.square.start - 0.4, over: 0.6, each: 0, place: gone },
    { from: at.meaning.start - 0.1, over: 0.01, each: 0, place: (i) => ({ ...small(i), alpha: 0 }) },
    { from: at.meaning.start, over: 0.9, each: 0.002, place: small },
    { from: burst, over: 0.9, each: 0.002, place: spread },
    { from: at.end.start - 1, over: 0.01, each: 0, place: gone },
    { from: at.end.start + 0.2, over: 0.9, each: 0.004, place: grid },
  ];
  const placeAt = (i: number, t: number): Place => {
    let now = steps[0].place(i, t);
    for (const s of steps.slice(1)) {
      if (t < s.from) break;
      const next = s.place(i, t);
      const u = ease(t, s.from + i * s.each, s.over);
      now = Object.fromEntries(Object.keys(now).map((k) => [k, mix(now[k as keyof Place], next[k as keyof Place], u)])) as unknown as Place;
    }
    return now;
  };

  /** When each year of the grid lights up. */
  const lights = [word("grid", "In twenty") + 0.5, word("jump", "five"), word("jump", "six."), word("jump", "sixteen"), word("jump", "By twenty"), word("jump", "it's")];
  const lightAt = (year: number, t: number) => (t > at.end.start - 1 ? 1 : ease(t, lights[year - 2021] - 0.15, 0.6));
  const rgb = (color: string) => (color[0] === "#" ? [1, 3, 5].map((k) => parseInt(color.slice(k, k + 2), 16)) : color.match(/\d+/g)!.map(Number));
  const between = (a: string, b: string, u: number) => `rgb(${rgb(a).map((v, k) => Math.round(mix(v, rgb(b)[k], u))).join(" ")})`;

  const drawReports = (t: number) => {
    const order = reports.map((_, i) => i).filter((i) => i !== hero);
    for (const i of [...order, hero]) {
      const p = placeAt(i, t);
      if (p.alpha < 0.004 || p.x > 1920 || p.y > 1080 || p.x + p.w < 0 || p.y + p.h < 0) continue;
      pen.globalAlpha = p.alpha;
      if (p.here < 1) {
        pen.globalAlpha = p.alpha * (1 - p.here) * 0.8;
        pen.strokeStyle = "#655d4b";
        pen.lineWidth = 1.5;
        pen.setLineDash([6, 5]);
        pen.strokeRect(p.x + 1, p.y + 1, p.w - 2, p.h - 2);
        pen.setLineDash([]);
        pen.globalAlpha = p.alpha * p.here;
      }
      if (p.paper < 1) {
        const { ticker, year } = reports[i];
        const w = weight.get(`${ticker}/${year}`) ?? 0;
        pen.fillStyle = between(PAPER, between(LIGHT[0], LIGHT[w], lightAt(year, t)), 1 - p.paper);
        pen.beginPath();
        pen.roundRect(p.x, p.y, p.w, p.h, 3);
        pen.fill();
        pen.globalAlpha *= p.paper;
      }
      if (p.paper < 0.01) continue;
      if (i === hero && p.w > 200) {
        // Large, it is type, not a picture of it.
        pen.save();
        pen.shadowColor = "#000b";
        pen.shadowBlur = 120;
        pen.shadowOffsetY = 40;
        pen.fillStyle = PAPER;
        pen.fillRect(p.x, p.y, p.w, p.h);
        pen.restore();
        pen.save();
        pen.translate(p.x, p.y);
        pen.scale(p.w / SHEET.w, p.h / SHEET.h);
        front(pen, reports[i], sentence * line(t, word("ask", "what") - 0.1, word("ask", "They") + 0.1));
        pen.restore();
      } else pen.drawImage(sprites[i], p.x, p.y, p.w, p.h);
    }
    pen.globalAlpha = 1;
    // The place of the next report.
    const next = during(t, word("fetch", "so the next"), at.read.start - 0.1, 0.5);
    if (next > 0.004) {
      const s = slot(144);
      const come = ease(t, word("fetch", "what's"), 0.5);
      pen.globalAlpha = next;
      pen.strokeStyle = "#ffcf33";
      pen.lineWidth = 3;
      pen.setLineDash([7, 5]);
      pen.strokeRect(s.x, s.y, s.w, s.h);
      pen.setLineDash([]);
      pen.globalAlpha = next * come;
      pen.fillStyle = "#ffcf33";
      pen.fillRect(s.x, s.y + (1 - come) * -30, s.w, s.h);
      pen.globalAlpha = 1;
    }
  };

  // ---- one report, read from top to bottom --------------------------------
  const LONG = { x: 110, y: 74, w: 800, h: 1180, pad: 56, size: 25, step: 37 };
  pen.font = `${LONG.size}px "Page"`;
  const long = wrap(pen, film.read.text, LONG.w - LONG.pad * 2);
  const { quotes } = film.read;
  const lineOf = (c: number) => long.findLastIndex((l) => l.from <= c);
  const readFrom = at.read.start + 1.3;
  const readTo = at.read.end - 1.1;
  const reached = (n: number) => mix(readFrom + 0.4, readTo, n / (quotes.length - 1));
  // It hurries between quotes and slows down at each.
  const scrollAt = (t: number) => {
    const stop = (n: number) => (n < 0 ? 0 : Math.max(0, lineOf(quotes[n].from) * LONG.step - 260));
    const n = quotes.findLastIndex((_, k) => reached(k) <= t);
    if (n === quotes.length - 1) return stop(n);
    const from = n < 0 ? readFrom - 0.6 : reached(n) + 0.12;
    return mix(stop(n), stop(n + 1), ease(t, from, reached(n + 1) - 0.06 - from));
  };
  const drawReading = (t: number) => {
    const on = during(t, at.read.start - 0.3, at.check.start + 0.1, 0.5);
    if (on < 0.004) return;
    const u = ease(t, at.read.start - 0.3, 1.1);
    const s = slot(reading);
    const box = { x: mix(s.x, LONG.x, u), y: mix(s.y, LONG.y, u), w: mix(s.w, LONG.w, u), h: mix(s.h, LONG.h, u) };
    pen.save();
    pen.globalAlpha = on;
    pen.shadowColor = "#000b";
    pen.shadowBlur = 120;
    pen.fillStyle = PAPER;
    pen.fillRect(box.x, box.y, box.w, box.h);
    pen.shadowColor = "transparent";
    pen.beginPath();
    pen.rect(box.x, box.y, box.w, box.h);
    pen.clip();
    pen.translate(box.x, box.y);
    pen.scale(box.w / LONG.w, box.w / LONG.w);
    const scroll = scrollAt(t);
    pen.font = `${LONG.size}px "Page"`;
    const y = (n: number) => 190 + n * LONG.step - scroll;
    const a = Math.max(0, Math.floor((scroll - 200) / LONG.step));
    const seen = long.slice(a, a + 40);
    quotes.forEach((q, n) => {
      const k = line(t, reached(n) - 0.05, reached(n) + 0.25);
      if (k > 0) highlight(pen, seen, q.from, mix(q.from, q.to, k), LONG.pad, (m) => y(m + a), LONG.size);
    });
    pen.fillStyle = "#211d14";
    seen.forEach((l, m) => pen.fillText(l.text, LONG.pad, y(m + a)));
    // The heading stays while the text runs under it.
    pen.fillStyle = PAPER;
    pen.fillRect(0, 0, LONG.w, 122);
    pen.fillStyle = "#655d4b";
    pen.font = '22px "Sans"';
    pen.fillText(film.read.company, LONG.pad, 58);
    pen.fillText(`Annual report, filed ${day(film.read.filed)}: risk factors`, LONG.pad, 90);
    pen.restore();
  };

  // ---- the passages of the index ------------------------------------------
  const many = index.x.length;
  const noise = (n: number) => {
    const v = Math.sin(n * 127.1 + 11.7) * 43758.5453;
    return v - Math.floor(v);
  };
  const MAP = { x: 800, y: 64, w: 1040, h: 950 };
  const onMap = (x: number, y: number) => [MAP.x + x * MAP.w, MAP.y + (1 - y) * MAP.h];
  const near = new Set(index.near);
  const middles = index.near.map((c) => onMap(...index.middle[c]));
  const centre = [middles.reduce((s, m) => s + m[0], 0) / middles.length, middles.reduce((s, m) => s + m[1], 0) / middles.length];
  const TONES = ["#a1977b", "#6f6750", "#c9bd9a", "#857a52", "#575040"];
  const buckets: number[][] = Array.from({ length: TONES.length * 2 }, () => []);
  for (let i = 0; i < many; i++) buckets[(near.has(index.cluster[i]) ? TONES.length : 0) + Math.floor(noise(index.cluster[i] + 5) * TONES.length)].push(i);
  const drawPassages = (t: number) => {
    const on = during(t, burst - 0.05, at.stale.start + 0.1, 0.5);
    if (on < 0.004) return;
    const groups = ease(t, word("meaning", "groups"), 0.9);
    const asked = ease(t, word("meaning", "opens"), 0.8);
    pen.globalAlpha = on;
    const homes = reports.map((_, i) => small(i));
    buckets.forEach((list, b) => {
      const close = b >= TONES.length;
      const base = between("#a1977b", TONES[b % TONES.length], groups);
      pen.fillStyle = between(base, close ? "#ffcf33" : "#3b362a", asked);
      const size = mix(3.4, close ? 5 : 3, asked);
      pen.beginPath();
      for (const i of list) {
        const u = ease(t, burst + noise(i) * 0.9, 1.8);
        const home = homes[index.report[i]];
        const [x, y] = onMap(index.x[i], index.y[i]);
        pen.rect(mix(home.x + noise(i + 0.3) * home.w, x, u) - size / 2, mix(home.y + noise(i + 0.7) * home.h, y, u) - size / 2, size, size);
      }
      pen.fill();
    });
    const lines = ease(t, word("meaning", "A question") + 0.2, 0.5);
    if (lines > 0) {
      pen.strokeStyle = "#f4efe2";
      pen.lineWidth = 2;
      pen.globalAlpha = on * 0.75;
      middles.forEach(([x, y], n) => {
        const u = ease(t, word("meaning", "opens") - 0.3 + n * 0.05, 0.6);
        if (!u) return;
        pen.beginPath();
        pen.moveTo(centre[0], centre[1]);
        pen.lineTo(mix(centre[0], x, u), mix(centre[1], y, u));
        pen.stroke();
      });
      pen.globalAlpha = on * lines;
      pen.fillStyle = "#f4efe2";
      pen.beginPath();
      pen.arc(centre[0], centre[1], 11, 0, 7);
      pen.fill();
    }
    pen.globalAlpha = 1;
  };

  // ---- what is laid out once ----------------------------------------------
  $("#years").innerHTML = YEARS.map((y, n) => `<span style="left:44px;top:${366 + n * 111 + 24}px">${y}</span>`).join("");
  $("#themes").innerHTML = quotes.map((q, n) => `<div style="top:${n * 78}px"><b>${q.theme}</b><span>“${escape(q.quote)}”</span></div>`).join("");
  const checked = quotes.find((q) => q.theme === CHECKED.theme)!;
  if (!checked.quote.includes(CHECKED.word)) throw new Error(`"${CHECKED.word}" is not in the sentence that is checked`);
  const wrong = checked.quote.replace(CHECKED.word, CHECKED.instead);
  const asWords = (s: string) => s.split(" ").map((w) => `<em>${escape(w)}</em>`).join(" ");
  const text = film.read.text;
  const before = text.slice(Math.max(0, text.lastIndexOf("\n", checked.from) + 1, checked.from - 200), checked.from);
  const after = `${text.slice(checked.to, text.lastIndexOf(" ", checked.to + 250))} …`;
  $("#check .found p").innerHTML = `${escape(before)}<span>${asWords(text.slice(checked.from, checked.to))}</span>${escape(after)}`;
  $("#check .found h3").textContent = `${film.read.company}, annual report, filed ${day(film.read.filed)}`;
  $("#check pre").dataset.name = "lib/reader.py, which the readings step calls";
  $("#check pre").innerHTML = code(reader, "if plain(quote) and plain(quote) in filing", 2);
  $("#names").innerHTML =
    companies.map((c, n) => `<span style="left:1010px;top:${92 + n * 36.4 + sector.get(c.ticker)! * 13}px">${c.company}</span>`).join("") +
    YEARS.map((y, n) => `<span class="year" style="left:${1262 + n * 93}px;top:52px">${y}</span>`).join("");
  $("#bars").innerHTML = YEARS.map((y, n) => `<i data-year="${y}" style="height:${(lit[n] / 24) * 100}%"></i>`).join("");
  $("#nine p").textContent = "of the passages that an exact search puts in its top ten";
  $("#nine small").innerHTML =
    `${Math.round(film.held.full * 100)}% on average over ${film.held.questions} full questions, ${Math.round(film.held.short * 100)}% over ${film.held.phrases} short phrases.<br /><br />` +
    "The layout is borrowed from turbopuffer, a search service. This is not turbopuffer and does not use it.";
  $("#brand").innerHTML = `<svg viewBox="0 0 32 32" width="78" height="78" stroke-width="0.6" stroke-linejoin="round">${MARK.map(([d, tone]) => `<path d="${d}" fill="${tone}" stroke="${tone}"/>`).join("")}</svg>exuvia`;

  // The pointer goes from place to place, and the page's picture changes on the click.
  const clicks: [number, string, boolean][] = [
    [word("square", "Every square") + 0.2, "first", true],
    [word("square", "the company's") + 0.6, "second", true],
    [word("square", "a link") + 0.3, "link", false],
    [word("words", "search") + 0.1, "typed-0", true],
    [word("words", "right in") + 0.5, "chip", true],
  ];
  // In the workbench: a line is changed and saved, the stale steps are run, and the step's runs are looked at.
  const marked = word("stale", "marks");
  const benchClicks: [number, string, boolean][] = [
    [marked - 0.1, "stale", true],
    [word("stale", "One click") + 0.2, "run", true],
    [word("stale", "the result") + 0.1, "runs-tab", true],
  ];
  const benchAt = (t: number) => {
    if (t >= benchClicks[2][0]) return "runs";
    if (t >= benchClicks[1][0] + 0.6) return "fresh";
    if (t >= benchClicks[0][0]) return "stale";
    return `edit-${Math.floor(15 * line(t, at.stale.start + 0.9, marked - 0.7))}`;
  };
  const benchCaption: Record<string, string> = {
    edit: "One line of theme_mentions.sql, changed",
    stale: "theme_mentions, and theme_trends, which reads it, are out of date. The other 14 steps are not.",
    fresh: "theme_mentions ran again. Its rows came out the same, so theme_trends kept its result.",
    runs: "Every run of theme_mentions, with its output",
  };
  const benchPointer = (t: number): [number, number] => {
    let now: [number, number] = [1690, 760];
    for (const [when, name] of benchClicks) {
      const u = ease(t, when - 0.65, 0.6);
      now = [mix(now[0], bench[name][0], u), mix(now[1], bench[name][1], u)];
    }
    return now;
  };
  /** The line of the page's code that reads a table of the graph. */
  const tableLine = (text: string, table: string) => text.split("\n").find((l) => l.includes(`useTable("${table}")`))!.trim();
  const [reads, searches] = [tableLine(pageCode, "theme_mentions"), tableLine(searchCode, "newest_reports")];
  const typing = [word("words", "search") + 0.35, word("words", "any words")];
  const pageAt = (t: number) => {
    if (t < at.words.start) return clicks.slice(0, 3).findLast(([s]) => s <= t)?.[1] ?? "board";
    if (t >= clicks[4][0]) return "chip";
    return `typed-${Math.floor(10 * line(t, ...(typing as [number, number])))}`;
  };
  const pointerAt = (t: number): [number, number] => {
    let now: [number, number] = [1420, 900];
    for (const [when, name] of clicks) {
      const u = ease(t, when - 0.75, 0.7);
      now = [mix(now[0], states[name][0], u), mix(now[1], states[name][1], u)];
    }
    return now;
  };

  const seek = async (t: number) => {
    const { pile: heap, build, fetch: get, read, check, grid: squares, jump, trust, square: open, words, meaning, enough, stale, publish, end } = at;
    pen.setTransform(2, 0, 0, 2, 0, 0);
    pen.clearRect(0, 0, 1920, 1080);
    drawReports(t);
    drawReading(t);
    drawPassages(t);

    show($("#title"), during(t, 0.5, heap.start + 0.4, 0.8));
    const heapOn = during(t, heap.start + 1.4, build.start - 0.1, 0.6);
    show($("#pile"), heapOn);
    show($("#years"), heapOn);
    $("#words b").textContent = count(film.words * ease(t, word("pile", "The pages") - 0.2, word("pile", "words") - word("pile", "The pages")));
    show($("#words"), ease(t, word("pile", "The pages") - 0.3, 0.5));

    // The step that downloads, as the workbench shows it, and the line that says how it is kept.
    show($("#step"), during(t, get.start + 0.3, read.start - 0.1, 0.5), `translateY(${(1 - ease(t, get.start + 0.3, 0.9)) * 40}px)`);
    const kept = ease(t, word("fetch", "exuvia") + 0.3, 0.5);
    show($("#step i"), kept, `scale(${mix(1.15, 1, kept)})`);
    show($("#card-readings"), during(t, read.start + 1.2, check.start, 0.45), `translateY(${(1 - ease(t, read.start + 1.2, 0.7)) * 40}px)`);
    show($("#card-index"), during(t, word("meaning", "One more"), enough.start + 0.2, 0.4), `translateY(${(1 - ease(t, word("meaning", "One more"), 0.7)) * 40}px)`);
    show($("#fetched"), during(t, askedAt, read.start - 0.1, 0.5));
    const later = t > word("fetch", "so the next") - 0.1;
    $("#fetched b").textContent = later ? "Only the new one" : `${reports.filter((_, i) => fetchedAt(i) <= t).length} of 144`;
    $("#fetched span").textContent = later ? `The reports are kept by filing day, ${film.days} of them so far` : "annual reports, from the SEC’s public archive";

    show($("#themes"), during(t, read.start + 0.5, check.start, 0.5));
    [...$("#themes").children].forEach((el, n) => {
      const k = ease(t, reached(n), 0.35);
      const [name, quote] = [...el.children] as HTMLElement[];
      name.style.color = between("#8b836f", "#ffcf33", k);
      show(quote, k);
    });

    // The check: the sentence that is in the report, then one that is not.
    const second = word("check", "If it") + 0.1;
    const bad = t >= second;
    show($("#check"), during(t, check.start + 0.1, squares.start, 0.45));
    if (t > check.start - 0.5 && t < squares.start + 0.5) {
      const said = bad ? wrong : checked.quote;
      const claim = $("#check .claim p");
      if (claim.dataset.said !== said) {
        claim.dataset.said = said;
        claim.innerHTML = asWords(said);
      }
      $("#check .claim h3").textContent = bad ? "An example: the same sentence, with one word changed" : "The sentence the model copied";
      const from = bad ? second + 0.3 : word("check", "looks for");
      const to = bad ? word("check", "word for") + 0.2 : second - 1.4;
      const inReport = checked.quote.split(" ");
      const stop = bad ? inReport.findIndex((w) => w.includes(CHECKED.word)) : inReport.length;
      const k = Math.floor(line(t, from, to) * inReport.length);
      const miss = bad && k > stop;
      [...claim.children].forEach((el, n) => (el.className = n < Math.min(k, stop) ? "hit" : miss && n === stop ? "miss" : ""));
      document.querySelectorAll("#check .found em").forEach((el, n) => (el.className = n < Math.min(k, stop) ? "hit" : ""));
      const out = ease(t, word("check", "thrown") - 0.1, 0.9);
      show($("#check .claim"), 1 - out, `translateY(${out * 130}px) rotate(${out * 4}deg)`);
      const verdict = $("#check .verdict");
      verdict.textContent = bad ? "Not in the report: dropped" : "In the report, word for word: kept";
      verdict.style.color = bad ? "#ff8a70" : "#ffcf33";
      show(verdict, bad ? ease(t, word("check", "word for") + 0.2, 0.35) : during(t, to - 0.1, second, 0.3));
    }

    // The grid.
    const gridOn = Math.max(during(t, squares.start + 0.8, open.start - 0.2, 0.6), ease(t, end.start + 0.8, 0.8));
    // First the SQL that counts, then what the counting rests on.
    const counting = during(t, trust.start + 0.2, word("trust", "The judgment") + 0.1, 0.4);
    show($("#names"), gridOn);
    show($("#key"), during(t, squares.start + 1.6, open.start - 0.2, 0.6) * (1 - counting));
    show($("#count"), during(t, lights[0] - 0.3, open.start - 0.2, 0.5));
    const upTo = Math.max(0, lights.findLastIndex((s) => s <= t + 0.1));
    const judged = t > trust.start + 0.1;
    const swap = during(t, trust.start - 0.2, trust.start + 0.4, 0.3);
    const again = word("trust", "ninety-six");
    $("#count strong").textContent = judged ? "96%" : String(lit[upTo]);
    show($("#sql"), counting, `translateY(${(1 - ease(t, trust.start + 0.2, 0.7)) * 40}px)`);
    show($("#count strong"), judged ? ease(t, again - 0.2, 0.4) : 1 - swap);
    $("#count p").textContent = judged ? (t < word("trust", "on a second") - 0.15 ? "The judgment is still the model’s" : "of the squares came out the same on a second reading") : `of 24 companies called artificial intelligence a real risk in ${YEARS[upTo]}`;
    show($("#count p"), judged ? ease(t, word("trust", "The judgment") - 0.1, 0.4) * (1 - during(t, word("trust", "on a second") - 0.45, word("trust", "on a second") + 0.15, 0.3)) : 1 - swap);
    $("#count small").textContent = "All twelve themes, 143 reports. A change of one or two companies between years may be nothing. A year is the year a report was filed.";
    show($("#count small"), judged ? ease(t, again + 0.3, 0.5) : 0);
    show($("#bars"), during(t, jump.start - 0.1, trust.start + 0.1, 0.4));
    [...$("#bars").children].forEach((el, n) => {
      (el as HTMLElement).style.transformOrigin = "bottom";
      (el as HTMLElement).style.clipPath = `inset(${(1 - ease(t, lights[n] - 0.1, 0.5)) * 100}% 0 -60px 0)`;
      (el as HTMLElement).style.opacity = n <= upTo ? "1" : "0";
    });

    // The page, then the workbench, in a window.
    const paging = during(t, open.start - 0.1, meaning.start + 0.1, 0.5);
    const running = during(t, build.start - 0.1, get.start + 0.1, 0.5);
    const editing = during(t, stale.start - 0.1, publish.start + 0.1, 0.5);
    const benching = Math.max(running, editing);
    const k = 0.86;
    const lift = 14;
    show($("#window"), Math.max(paging, benching), `translateY(${lift}px) scale(${k})`);
    $("#address").textContent = benching > 0 ? "exuvia, on this computer: 127.0.0.1:7420" : "exuvia.run/demos/sec-research";
    if (paging > 0) await footage($("#page"), `../shots/page/${pageAt(t)}.png`);
    const workbench = $<HTMLImageElement>("#run");
    let [bx, by, bz] = [0, 0, 1];
    if (running > 0) {
      const u = ease(t, build.start + 2, 6.5);
      const wide = ease(t, build.start + 0.4, 1.2);
      [bx, by, bz] = [mix(154, 1230, u), mix(560, 864, u), mix(mix(1, 1.22, wide), 2.1, u)];
      const real = run[run.length - 1][0] * line(t, build.start + 0.9, get.start - 0.5);
      await footage(workbench, `../shots/run/${(run.filter(([s]) => s <= real).pop() ?? run[0])[1]}`);
    }
    if (editing > 0) {
      // Close to the code while it changes, the whole window for the click on Save, then the bar that says what
      // is out of date, and close again for the runs. Each view is where its left top corner is, and its scale.
      const views = [[1860, 200, 1.7], [0, 0, 1], [1100, 0, 1.4], [1860, 200, 1.7]].map(([x, y, z]) => [x * (1 - z), y * (1 - z), z]);
      const turns = [marked - 1.5, marked + 0.4, word("stale", "and the result") - 0.4];
      let [tx, ty, tz] = views[0];
      turns.forEach((when, n) => ([tx, ty, tz] = [tx, ty, tz].map((v, m) => mix(v, views[n + 1][m], ease(t, when, 0.9)))));
      // As a point that stays where it is, like the other pictures.
      [bx, by, bz] = Math.abs(tz - 1) < 1e-6 ? [0, 0, 1] : [tx / (1 - tz), ty / (1 - tz), tz];
      await footage(workbench, `../shots/nodes/${benchAt(t)}.png`);
    }
    show(workbench, benching > 0 ? 1 : 0, `scale(${bz})`);
    workbench.style.transformOrigin = `${bx}px ${by}px`;
    // Closer: to the squares and the sheet, then to the search.
    const closer = ease(t, open.start + 0.5, 1.2);
    const over = t >= words.start;
    const zoom = over ? 1.15 : mix(1, 1.2, closer);
    const [ox, oy] = over ? [960, 60] : [1590, 330];
    show($("#page"), paging > 0 ? 1 : 0, `scale(${zoom})`);
    $("#page").style.transformOrigin = `${ox}px ${oy}px`;
    const pointing = Math.max(during(t, open.start + 0.3, meaning.start, 0.4), during(t, stale.start + 0.4, publish.start, 0.4));
    const [px, py] = editing > 0 ? benchPointer(t).map((v, n) => (n ? by + (v - by) * bz : bx + (v - bx) * bz)) : pointerAt(t).map((v, n) => (n ? oy + (v - oy) * zoom : ox + (v - ox) * zoom));
    show($("#pointer"), pointing, `translate(${960 + (px - 960) * k}px, ${540 + (py - 540) * k + lift}px)`);
    const pressed = [...clicks, ...benchClicks].findLast(([s, , c]) => c && s <= t)?.[0] ?? -9;
    const since = clamp((t - pressed) / 0.55);
    show($("#pointer i"), (1 - since) * 0.9, `scale(${mix(0.25, 1.1, since)})`);
    const caption = running > 0 ? `The graph’s real run of ${Math.round(run[run.length - 1][0])} seconds, sped up` : editing > 0 ? benchCaption[benchAt(t).split("-")[0]] : t < words.start ? `views/company_worries/App.tsx   <b>${reads}</b>` : `views/company_worries/Search.tsx   <b>${searches}</b>`;
    if ($("#caption").innerHTML !== caption) $("#caption").innerHTML = caption;
    $("#caption").classList.toggle("code", paging > 0);
    show($("#caption"), Math.max(benching, paging));

    // Searching by meaning.
    show($("#meaning"), during(t, meaning.start + 0.3, stale.start - 0.1, 0.5));
    const typedAt = word("meaning", "A question") - 0.7;
    const typed = index.question.slice(0, Math.round(index.question.length * line(t, typedAt, typedAt + 1.3)));
    $("#meaning h2").textContent = t < typedAt ? "The search index of the full project" : typed;
    const twelve = t > word("meaning", "opens");
    $("#opened").innerHTML = twelve
      ? `<b>12</b> of ${index.groups} groups opened<br /><b>${count(index.opened)}</b> of ${count(many)} passages read`
      : `${count(many)} passages${t > word("meaning", "groups") ? `<br />in ${index.groups} groups` : ""}`;
    show($("#opened"), during(t, burst, enough.start + 0.4, 0.3));
    show($("#nine"), ease(t, word("enough", "about nine") - 0.1, 0.5));

    // Published.
    show($("#publish"), during(t, publish.start + 0.1, end.start - 0.4, 0.45));
    const command = COMMAND.slice(0, Math.round(COMMAND.length * line(t, publish.start + 0.3, publish.start + 2.2)));
    $("#publish pre").innerHTML = `<b>$</b> ${command}${t > publish.start + 2.6 ? "\n<i>published company_worries -&gt; dist</i>" : ""}`;
    [word("publish", "plain"), word("publish", "GitHub")].forEach((s, i) => show($(`#publish li:nth-child(${i + 1})`), ease(t, s, 0.5), `translateY(${(1 - ease(t, s, 0.7)) * 26}px)`));
    const zero = ease(t, word("publish", "zero") - 0.1, 0.5);
    show($("#publish > strong"), zero, `scale(${mix(0.85, 1, zero)})`);
    show($("#publish > small"), ease(t, word("publish", "every Monday"), 0.6));

    show($("#end"), ease(t, end.start + 0.3, 0.9));
    show($("#black"), Math.max(ease(t, total - 0.9, 0.8), 1 - ease(t, 0, 0.6)));
  };

  const scenes = Object.fromEntries(Object.entries(at).map(([id, s]) => [id, { start: s.start, dur: s.dur }]));
  Object.assign(window, { FILM: { total, scenes, poster: at.end.start + 3.4 }, seek });
  await document.fonts.ready;
  await seek(0);
  Object.assign(window, { READY: true });
}
start().catch((error) => {
  throw error;
});
