// The film is one canvas drawn as a pure function of time: seek(t). Its answers are film/data.json's, the example's own.
import script from "../script.json";
import timings from "../audio/timings.json";
import marks from "../audio/marks.json";
import data from "./data.json";
import running from "../shots/run/states.json";
import quotes from "../shots/quotes/states.json";
import corrected from "../shots/correct/states.json";
import stopped from "../shots/stop/states.json";
import log from "../shots/log/states.json";
import clicks from "../shots/page/states.json";
import { TILES } from "../../../../examples/privacy_laws/views/state_privacy_laws/tiles";

const W = 1920, H = 1080;
const C = { bg: "#0a1c2a", band: "#12344d", line: "#2c5069", text: "#f3f7fa", soft: "#c9d9e5", muted: "#8fa9bb", law: "#6fb2e0", paper: "#f7f4ea", ink: "#1d2126", mark: "#ffdf6b", good: "#5cc79a", bad: "#ff9a6c" };
const SANS = '"Inter Variable", sans-serif', MONO = '"JetBrains Mono Variable", monospace', SERIF = '"Page", serif';

// ---- the timeline, laid out as tools/audio.py lays the voice
type Scene = { start: number; dur: number; voice: number; length: number; text: string };
const scenes: Record<string, Scene> = {};
let clock = 0;
for (const s of script.segments as any[]) {
  const length = (timings as any)[s.id]?.duration ?? s.est, lead = s.lead ?? script.lead;
  scenes[s.id] = { start: clock, dur: lead + length + s.pad, voice: clock + lead, length, text: s.text };
  clock += lead + length + s.pad;
}
/** The second a phrase of a line is said. */
function said(id: string, phrase: string) {
  const s = scenes[id], i = s.text.indexOf(phrase);
  if (i < 0) throw new Error(`"${phrase}" is not in the line ${id}`);
  const m = (marks as any)[id]?.[String(i)];
  return s.voice + (m ?? (i / s.text.length) * s.length);
}

// ---- what is spoken has to be what the data says
type Answer = { value: string; quote: string; url: string };
const states = data.states as unknown as Record<string, Record<string, Answer>>;
const kind = (name: string) => { const d = states[name].effective_date.value; return d === "no law" ? "none" : d > data.read_on ? "coming" : "force"; };
const force = TILES.filter(([n]) => kind(n) === "force").sort((a, b) => (states[a[0]].effective_date.value < states[b[0]].effective_date.value ? -1 : 1));
const check = (ok: boolean, what: string) => { if (!ok) throw new Error(`The narration no longer matches the data: ${what}`); };
check(TILES.length === 50 && force.length === 19, "nineteen states");
check(data.answers === 150 && data.on_the_page === 150, "every quote on its page");
check(states.Oregon.cure_days.value === "none", "Oregon's rule has expired");

// ---- drawing
const mark = new Image(); mark.src = "/video/assets/exuvia-mark.svg";
const canvas = document.getElementById("c") as HTMLCanvasElement, g = canvas.getContext("2d")!;
const DPR = devicePixelRatio || 1;
canvas.width = W * DPR; canvas.height = H * DPR;
const clamp = (x: number) => Math.max(0, Math.min(1, x));
const ease = (x: number) => { x = clamp(x); return x * x * (3 - 2 * x); };
const out = (x: number) => 1 - Math.pow(1 - clamp(x), 3);
const mix = (a: number, b: number, k: number) => a + (b - a) * k;
const at = (t: number, t0: number, d = 0.5) => ease((t - t0) / d);
let base = 1;
const alpha = (a: number) => { g.globalAlpha = clamp(a) * base; };
type Look = { c?: string; w?: number; f?: string; al?: CanvasTextAlign; a?: number };
function text(s: string, x: number, y: number, size: number, o: Look = {}) {
  if ((o.a ?? 1) <= 0) return;
  alpha(o.a ?? 1); g.fillStyle = o.c ?? C.text; g.textAlign = o.al ?? "center"; g.textBaseline = "middle";
  g.font = `${o.w ?? 500} ${size}px ${o.f ?? SANS}`; g.fillText(s, x, y);
}
function box(x: number, y: number, w: number, h: number, c: string, a = 1, r = 8) {
  if (a <= 0 || w <= 0) return;
  alpha(a); g.fillStyle = c; g.beginPath(); g.roundRect(x, y, w, h, Math.min(r, w / 2, h / 2)); g.fill();
}
function edge(x: number, y: number, w: number, h: number, c: string, a = 1, r = 8, lw = 2.5) {
  if (a <= 0) return;
  alpha(a); g.strokeStyle = c; g.lineWidth = lw; g.beginPath(); g.roundRect(x, y, w, h, r); g.stroke();
}
const title = (s: string, t: number, t0: number, a = 1) => text(s, 960, 112, 66, { f: SERIF, w: 400, a: at(t, t0) * a });
const source = (s: string, a = 1) => text(s, 96, 1034, 22, { c: C.muted, al: "left", a });
function wrap(s: string, width: number, font: string) {
  g.font = font;
  const lines: string[] = [""];
  for (const word of s.split(" ")) {
    const next = lines.at(-1) ? `${lines.at(-1)} ${word}` : word;
    if (g.measureText(next).width > width && lines.at(-1)) lines.push(word); else lines[lines.length - 1] = next;
  }
  return lines;
}
/** A sheet of paper with a sentence on it, marked as far as `lit`. */
function sheet(x: number, y: number, w: number, head: string, quote: string, o: { a?: number; lit?: number; size?: number; c?: string } = {}) {
  const a = o.a ?? 1, size = o.size ?? 36, font = `400 ${size}px ${SERIF}`, lines = wrap(quote, w - 96, font), lh = size * 1.42, h = 132 + lines.length * lh;
  if (a <= 0) return h;
  g.save(); alpha(a); g.shadowColor = "#0008"; g.shadowBlur = 50; g.shadowOffsetY = 18; g.fillStyle = C.paper; g.beginPath(); g.roundRect(x, y, w, h, 4); g.fill(); g.restore();
  text(head, x + 48, y + 50, 25, { c: "#5d6670", al: "left", a });
  const total = lines.reduce((n, l) => n + l.length, 0);
  let before = 0;
  lines.forEach((l, i) => {
    const yy = y + 108 + i * lh;
    g.font = font;
    const k = clamp(((o.lit ?? 0) * total - before) / l.length);
    before += l.length;
    if (k > 0) box(x + 44, yy - size * 0.62, (g.measureText(l).width + 8) * k, size * 1.2, o.c ?? C.mark, a, 3);
    text(l, x + 48, yy, size, { f: SERIF, w: 400, c: C.ink, al: "left", a });
  });
  return h;
}
/** The states on their grid. `look` says how one is drawn: how full (0 to 1), its colour, how bright, and a ring. */
type Tile = { k?: number; c?: string; a?: number; ring?: string; sub?: string };
const place = (x: number, y: number, size: number) => (col: number, row: number) => [x + (col - 1) * size, y + (row - 1) * size] as const;
const rows = Math.max(...TILES.map(([, , , r]) => r));
function map(x: number, y: number, size: number, look: (name: string, i: number) => Tile, a = 1) {
  const where = place(x, y, size), s = size - size * 0.09;
  TILES.forEach(([name, code, col, row], i) => {
    const o = look(name, i), [px, py] = where(col, row), aa = a * (o.a ?? 1), k = o.k ?? 0;
    if (aa <= 0) return;
    edge(px, py, s, s, C.line, aa, 7);
    if (k > 0) box(px + (s * (1 - k)) / 2, py + (s * (1 - k)) / 2, s * k, s * k, o.c ?? C.law, aa, 7);
    if (o.ring) edge(px - 4, py - 4, s + 8, s + 8, o.ring, aa, 10, 5);
    text(code, px + s / 2, py + s / 2 - (o.sub ? size * 0.13 : 0), size * 0.3, { w: 600, c: k > 0.5 ? C.bg : C.soft, a: aa });
    if (o.sub) text(o.sub, px + s / 2, py + s * 0.7, size * 0.2, { w: 600, c: k > 0.5 ? C.bg : C.soft, a: aa });
  });
}
const SIZE = 92, MX = 960 - (11 * SIZE) / 2, MY = 175;

// ---- 1. the question
function drawHook(t: number) {
  const s = scenes.hook, when = said("hook", "When did"), whom = said("hook", "Whom does"), two = said("hook", "two ways");
  title("Who has a consumer privacy law?", t, s.start);
  map(MX, MY, SIZE, (name) => {
    const i = force.findIndex(([n]) => n === name);
    if (i < 0) return { a: 1 - 0.45 * at(t, when) };
    const a = states[name], k = out((t - s.start - 0.5 - i * 0.09) / 0.5);
    const sub = t > whom ? (/^\d+$/.test(a.threshold.value) ? `${+a.threshold.value / 1000}k` : "any") : t > when ? a.effective_date.value.slice(0, 4) : undefined;
    return { k, sub };
  }, at(t, s.start));
  const n = Math.round(19 * clamp((t - s.start - 0.4) / 2.1));
  text(`${n} in force`, 960, 965, 44, { w: 650, c: C.law, a: at(t, s.start + 0.4) * (1 - at(t, when - 0.2, 0.2)) });
  text("The year each one started", 960, 965, 40, { c: C.soft, a: at(t, when) * (1 - at(t, whom - 0.2, 0.2)) });
  text("Consumers a year before a business is covered", 960, 965, 40, { c: C.soft, a: at(t, whom) * (1 - at(t, two - 0.7, 0.2)) });
  text("One agent, or a graph?", 960, 965, 46, { w: 650, a: at(t, two - 0.5) });
}

// ---- 2 and 3. one agent
const AX = 420, AY = 560;
function card(x: number, label: string, big: string, small: string, a: number, c = C.text) {
  edge(x, 330, 420, 330, C.line, a, 14); text(label, x + 210, 390, 30, { c: C.muted, a });
  text(big, x + 210, 500, 104, { w: 700, c, a }); text(small, x + 210, 602, 28, { c: C.soft, a });
}
function drawAgent(t: number) {
  const s = scenes.agent, five = said("agent", "Five minutes"), cents = said("agent", "Twenty-nine"), ck = said("agent", "We checked"), ok = said("agent", "Ninety-eight");
  title("One agent, one search tool, 50 states", t, s.start);
  const small = at(t, five - 0.5, 0.7), size = mix(80, 36, small), mx = mix(960 - 440, 150, small), my = mix(230, 400, small);
  // It goes from state to state, one after the other.
  const step = clamp((t - s.start - 0.6) / (five - s.start + 2)) * 50, order = [...TILES].sort((a, b) => (a[0] < b[0] ? -1 : 1)).map(([n]) => n);
  map(mx, my, size, (name) => { const i = order.indexOf(name); return { k: out(step - i), c: C.law, ring: step >= i && step < i + 1 ? C.mark : undefined }; }, at(t, s.start + 0.1));
  card(620, "Time", "5 min", "4.6, to be exact", at(t, five)); card(1060, "Cost", "$0.29", "the model and its searches", at(t, cents));
  const k = at(t, ck);
  text("Checked against three published trackers", 1050, 760, 34, { c: C.soft, a: k });
  const n = Math.round(98 * clamp((t - ck - 0.4) / Math.max(0.5, ok - ck - 0.2)));
  box(620, 815, 860, 26, C.band, k, 13); box(620, 815, (860 * n) / 98, 26, C.good, k, 13);
  text(`${n} of 98`, 1050, 905, 64, { w: 700, c: n === 98 ? C.good : C.text, a: k });
  source("49 states, two answers each: the date and the threshold. Florida is left out: the trackers disagree on whether its law counts. December 31, 2026.", at(t, ck));
}
function drawAgain(t: number) {
  const s = scenes.again, n97 = said("again", "Ninety-seven"), good = said("again", "That's very"), stop = said("again", "If you only");
  title("The same agent, a second time", t, s.start);
  const cell = 15, X = 960 - (14 * 58) / 2;
  for (let i = 0; i < 98; i++) {
    const k = out((t - s.start - 0.3 - i * 0.006) / 0.3), miss = i === 61 ? at(t, n97, 0.25) : 0;
    box(X + (i % 14) * 58 + 8, 250 + Math.floor(i / 14) * 58 + 8, 42 * k, 42 * k, miss > 0.5 ? C.bad : C.good, 0.9 * k, cell);
  }
  text("97 of 98", 960, 745, 84, { w: 700, a: at(t, n97) }); text("$0.39, in 5.7 minutes", 960, 820, 32, { c: C.soft, a: at(t, good) });
  const a = at(t, stop);
  box(960 - 430, 885, 860, 84, C.law, a, 42); text("Need the answer once? Use one agent.", 960, 928, 38, { w: 650, c: C.bg, a });
}

// ---- 4. the turn
function drawTurn(t: number) {
  const s = scenes.turn, where = said("turn", "Where does"), what = said("turn", "And what's");
  const a = at(t, s.start + 0.1), up = at(t, where - 0.2);
  text("Utah", 960, 330, 44, { c: C.muted, a }); text("Businesses get 30 days to fix a violation", 960, 420, 66, { f: SERIF, w: 400, a });
  text("Where does it say that?", 960, mix(660, 620, up), 72, { w: 700, c: C.mark, a: up });
  text("What changed since last month?", 960, 760, 72, { w: 700, c: C.law, a: at(t, what - 0.1) });
  source("One of the answers. Neither agent's quotes were checked by code.", a);
}

// ---- 5. the graph, filmed
const SHOTS = "/video/help/privacy-laws/shots";
const pictures = new Map<string, Promise<HTMLImageElement>>();
function picture(name: string) {
  if (!pictures.has(name)) { const img = new Image(); img.src = `${SHOTS}/${name}`; pictures.set(name, img.decode().then(() => img)); }
  return pictures.get(name)!;
}
/** A piece of a picture, in the window's own pixels (`per` of the picture's to one), in a rounded pane. */
function pane(img: HTMLImageElement, from: number[], to: number[], a = 1, per = 3) {
  const [x, y, w, h] = to;
  if (a <= 0) return;
  g.save(); alpha(a); g.beginPath(); g.roundRect(x, y, w, h, 14); g.clip();
  g.drawImage(img, from[0] * per, from[1] * per, from[2] * per, from[3] * per, x, y, w, h); g.restore();
}
type Spots = Record<string, number[]>;
const spots = corrected as unknown as Spots;
type Frame = [number, string, string];
/** The frame of a filmed run at `k`, from 0 to 1, of its frames. */
const frame = (all: Frame[], k: number) => all[Math.min(all.length - 1, Math.floor(clamp(k) * all.length))][1];
/** A window that moves from one piece of a picture to another. */
const glide = (a: number[], b: number[], k: number) => a.map((v, i) => mix(v, b[i], k));
async function drawGraph(t: number) {
  const s = scenes.graph, box_ = said("graph", "Every box"), one = said("graph", "One sends"), each = said("graph", "each answer");
  title("The same questions, as a graph", t, s.start);
  const run = running as unknown as { frames: Frame[] } & Spots, a = at(t, s.start + 0.1);
  // The real run, from new to fresh, while the camera comes down to the file that sends the agents out.
  const k = ease((t - one + 0.5) / 0.9), f = run.findings, whole = [0, 0, 400, 400], near = [f[0] - 60, f[1] - 40, 260, 260];
  const from = glide(glide(whole, [0, 205, 400, 400], ease((t - box_) / 1.8)), near, k);
  const code = at(t, one + 0.9);
  pane(await picture(`run/${frame(run.frames, (t - s.start - 0.8) / (one - s.start - 1.4))}`), from, [150, 175, 820, 820], a * (1 - code), 6);
  const names: [string, string][] = [["states", "what to cover"], ["findings", "an agent for each state"], ["judged", "try to prove it wrong"], ["corrections", "what a person knows"], ["matrix", "every answer, and how far to trust it"], ["changes", "what is new"]];
  names.forEach(([n, what], i) => {
    const b = at(t, box_ + i * 0.13) * (1 - at(t, one - 0.3, 0.3));
    text(n, 1050, 260 + i * 122, 42, { f: MONO, w: 650, al: "left", c: C.law, a: b }); text(what, 1050, 306 + i * 122, 30, { al: "left", c: C.soft, a: b });
  });
  // The file itself, and what it does.
  if (code > 0) pane(await picture("quotes/code-top.png"), [757, 84, 483, 484], [150, 175, 820, 820], code);
  const m = at(t, one);
  map(1050, 225, 66, (name) => { const i = TILES.findIndex(([n]) => n === name), q = out((t - one - 0.3 - (i % 13) * 0.05) / 0.4); return { k: q }; }, m);
  text("50 agents, each with one state", 1413, 850, 34, { c: C.soft, a: m * (1 - at(t, each - 0.2, 0.2)) });
  text("value + sentence + page", 1413, 850, 42, { f: MONO, w: 650, c: C.mark, a: at(t, each) });
}

// ---- 6. the quote
const UTAH = states.Utah.cure_days;
async function drawQuote(t: number) {
  const s = scenes.quote, code = said("quote", "looks for"), not = said("quote", "If it isn't"), again = said("quote", "the agent has");
  const first = 1 - at(t, code - 0.35, 0.3), second = at(t, code, 0.3) * (1 - at(t, not - 0.4, 0.3)), third = at(t, not - 0.1, 0.3);
  title("Is the sentence on the page?", t, s.start);
  sheet(360, 330, 1200, new URL(UTAH.url).hostname.replace(/^www\./, ""), UTAH.quote, { a: at(t, s.start + 0.1) * first, lit: clamp((t - s.start - 0.5) / 1.0), size: 46 });
  // The table: the states whose law gives days to fix a violation, and the check of each quote.
  if (second > 0) {
    pane(await picture("quotes/table.png"), glide([270, 362, 960, 330], [545, 362, 695, 239], ease((t - code - 0.7) / 1.1)), [150, 210, 1620, 557], second);
    text("150 of 150 quotes on their page", 960, 860, 40, { w: 650, c: C.good, a: second * at(t, code + 0.6) });
  }
  if (third > 0) {
    const c = (quotes as unknown as Spots).check, k = 1100 / 483, y0 = c[1] - 100, h = 330;
    pane(await picture("quotes/code-check.png"), [757, y0, 483, h], [150, 200, 1100, h * k], third);
    // The lines that look for the quote, and send the agent back.
    edge(150 + (788 - 757) * k, 200 + (c[1] - 3 - y0) * k, 446 * k, 102 * k, C.bad, at(t, not + 0.3), 10, 5);
    text("not on the page?", 1300, 440, 40, { al: "left", w: 650, c: C.bad, a: third }); text("↺ try again", 1300, 510, 40, { al: "left", w: 650, a: at(t, again) });
  }
  source("After two tries, a quote that still isn't there is kept, and marked.", third);
}

// ---- 7. the reviewer: Oregon's rule, planted
async function drawJudge(t: number) {
  const s = scenes.judge, slip = said("judge", "We slipped"), caught = said("judge", "It caught");
  title("A second model tries to prove it wrong", t, s.start);
  const m = 1 - at(t, slip - 0.4, 0.4);
  map(MX, MY, SIZE, (_n, i) => { const k = clamp((t - s.start - 0.3) / 2.4) * 50 - i; return { k: 1, c: k > 0 ? C.good : C.law, ring: k > 0 && k < 2 ? C.mark : undefined }; }, m * at(t, s.start));
  const a = at(t, slip), c = at(t, caught - 0.1);
  text("Oregon", 150, 260, 44, { al: "left", c: C.muted, a }); text("Days a business gets to fix a violation", 150, 318, 36, { al: "left", c: C.soft, a });
  text("30", 150, 430, 130, { al: "left", w: 700, c: c > 0.5 ? C.bad : C.text, a });
  text("planted by us: this rule ended in 2026", 340, 446, 32, { al: "left", c: C.mark, a });
  // The reviewer's own table: the planted row, and its reason.
  if (c > 0) {
    pane(await picture("verdicts/table.png"), [270, 362, 970, 240], [150, 540, 1620, 401], c);
    edge(154, 540 + (411 - 362) * 1.67, 1612, 36, C.bad, c, 6, 5);
  }
  source("We planted two old values. It caught this one. On Montana's it ran out of turns, so the state was marked “not judged”, never “checked”.", c);
}

// ---- 8. the correction, filmed
function pointer(x: number, y: number, press: number, a = 1) {
  if (a <= 0) return;
  if (press > 0 && press < 1) { alpha((1 - press) * a); g.strokeStyle = "#1f5f8b"; g.lineWidth = 6; g.beginPath(); g.arc(x, y, 14 + press * 38, 0, 7); g.stroke(); }
  g.save(); g.translate(x, y); g.scale(2, 2); alpha(a);
  g.beginPath(); g.moveTo(0, 0); g.lineTo(0, 17); g.lineTo(4, 13.4); g.lineTo(6.8, 19.6); g.lineTo(9.6, 18.3); g.lineTo(6.9, 12.4); g.lineTo(12.2, 12); g.closePath();
  g.fillStyle = "#111"; g.fill(); g.strokeStyle = "#fff"; g.lineWidth = 1.4; g.stroke(); g.restore();
}
async function drawCorrect(t: number) {
  const s = scenes.correct, type = said("correct", "type it in"), stands = said("correct", "Your answer"), later = said("correct", "every later"), tells = said("correct", "When an answer");
  title("If you know better", t, s.start, 1 - at(t, said("correct", "When an answer") - 0.25, 0.25));
  title("When an answer changes", t, said("correct", "When an answer") - 0.05);
  const typed = type + 0.35, saved = Math.min(stands, typed + 1.0) + 0.1;
  const name = t < typed ? "form" : t < saved ? "filled" : "corrected";
  const X = 150, Y = 175, w = 545, h = 480, k = 835 / h;
  const tl = at(t, tells - 0.25, 0.3);
  pane(await picture(`correct/${name}.png`), [711, 0, w, h], [X, Y, w * k, 835], at(t, s.start + 0.1) * (1 - tl));
  const f = spots.form, v = spots.filled, m1 = ease((t - typed + 0.9) / 0.8), m2 = ease((t - saved + 0.6) / 0.5);
  const px = mix(mix(1000, f[0] + 60, m1), v[0] + v[2] / 2, m2), py = mix(mix(330, f[1] + 18, m1), v[1] + v[3] / 2, m2);
  pointer(X + (px - 711) * k, Y + py * k, t >= saved ? (t - saved) / 0.45 : t >= typed ? (t - typed) / 0.45 : -1, at(t, s.start + 0.4) * (1 - at(t, saved + 1.2)));
  const a = at(t, later - 0.2) * (1 - tl), y = 330;
  ["January", "February", "March"].forEach((mo, i) => { const b = a * at(t, later - 0.2 + i * 0.2); text(mo, 1260, y + i * 92, 34, { al: "left", c: C.muted, a: b }); text("None", 1500, y + i * 92, 40, { al: "left", w: 700, c: C.law, a: b }); });
  // What the project posts by itself when an answer is no longer what it was.
  if (tl > 0) pane(await picture("post/post.png"), glide([318, 95, 860, 440], [318, 95, 520, 266], ease((t - tells) / 1.2)), [150, 175, 1620, 829], tl);
  source(tl > 0.5 ? "A real post by the project. Oregon's rule did end in 2026; the older answer was put back for this film." : "The rule we planted, corrected on the real page. The months are an illustration.", at(t, later));
}

// ---- 9. stopped halfway, filmed
async function drawStop(t: number) {
  const s = scenes.stop, half = said("stop", "halfway"), keeps = said("stop", "it keeps"), next = said("stop", "The next run"), rest = said("stop", "does the rest");
  title("Stopped halfway", t, s.start);
  const f = stopped as unknown as { first: Frame[]; second: Frame[]; stop: number[]; run: number[] };
  const click1 = half + 0.25, click2 = next - 0.15, end = s.start + s.dur;
  const name = t < click1 ? frame(f.first, (t - s.start - 0.3) / (click1 - s.start - 0.5)) : t < click2 ? "stopped.png" : frame(f.second, (t - click2 - 0.2) / (end - 0.9 - click2));
  const k = 1320 / 483, X = 300, Y = 185;
  const read = at(t, keeps - 0.15, 0.25) * (1 - at(t, click2 - 0.95, 0.25));
  pane(await picture(`stop/${name}`), [0, 0, 483, 300], [X, Y, 1320, 300 * k], at(t, s.start + 0.1));
  const [b1, b2] = [f.stop, f.run].map((b) => [X + (b[0] + b[2] / 2) * k, Y + (b[1] + b[3] / 2) * k]);
  const m = ease((t - click2 + 0.7) / 0.6), n = ease((t - s.start - 0.3) / Math.max(0.4, click1 - s.start - 0.5));
  pointer(mix(mix(1100, b1[0], n), b2[0], m), mix(mix(800, b1[1], n), b2[1], m), t >= click2 ? (t - click2) / 0.45 : (t - click1) / 0.45, at(t, s.start + 0.2) * (1 - at(t, rest)) * (1 - read));
  // Its own words: what it kept.
  if (read > 0) {
    const l = (log as unknown as Spots).kept, top = l[1] + l[3] + 14 - 300;
    pane(await picture("log/log.png"), [757, top, 483, 300], [X, Y, 1320, 300 * k], read);
    edge(X + (l[0] - 757 - 6) * k, Y + (l[1] - top - 4) * k, (l[2] + 12) * k, (l[3] + 8) * k, "#c98a12", read * at(t, keeps + 0.1, 0.3), 10, 6);
  }
  source("A real run of the review with ten states, stopped and started again. The waiting is cut.", at(t, s.start + 0.5));
}

// ---- 11. what the graph buys
function drawScore(t: number) {
  const s = scenes.score, score = said("score", "Not a better"), both = said("score", "Both got"), more = said("score", "and the graph cost"), get = said("score", "What you get");
  const wins = [said("score", "check,"), said("score", "correct,"), said("score", "run again")];
  title("What does the graph buy you?", t, s.start);
  // The score and the price first, large; then they make room for what the money is for.
  const k = ease((t - get + 0.35) / 0.7), y1 = mix(400, 800, k), y2 = mix(590, 905, k), big = mix(76, 46, k), small = mix(40, 32, k);
  const h = at(t, both - 0.2);
  text("One agent", 1000, y1 - mix(110, 62, k), 32, { c: C.muted, w: 600, a: h }); text("The graph", 1500, y1 - mix(110, 62, k), 32, { c: C.law, w: 600, a: h });
  text("Right", 200, y1, small, { al: "left", c: C.soft, a: at(t, score) });
  text("98 of 98", 1000, y1, big, { w: 700, a: h }); text("98 of 98", 1500, y1, big, { w: 700, a: h });
  const c = at(t, more);
  box(200, (y1 + y2) / 2, 1520, 2, C.line, c, 0);
  text("Cost", 200, y2, small, { al: "left", c: C.soft, a: c }); text("$0.29", 1000, y2, big, { w: 700, a: c }); text("about $5", 1500, y2, big, { w: 700, a: c });
  const cards = [["Check", "150 of 150 quotes", "found on their page by code"], ["Correct", "What you type in", "stands in every later run"], ["Run again", "It says what changed,", "and goes on if it's stopped"]];
  cards.forEach(([head, a, b], i) => {
    const q = out((t - wins[i] + 0.15) / 0.45), x = 130 + i * 567;
    box(x, 210 + (1 - q) * 30, 527, 420, C.band, q, 18); edge(x, 210 + (1 - q) * 30, 527, 420, C.law, q, 18, 3);
    text(head, x + 263, 330 + (1 - q) * 30, 76, { f: SERIF, w: 400, c: C.mark, a: q });
    text(a, x + 263, 460 + (1 - q) * 30, 36, { w: 600, a: q }); text(b, x + 263, 516 + (1 - q) * 30, 32, { c: C.soft, a: q });
  });
  source("A second try with one agent got 97, for $0.39. One question, one day: a test, not a benchmark. The graph's cost comes from several runs. December 2026.", at(t, more));
}

// ---- 10. the limits
function drawLimits(t: number) {
  const s = scenes.limits, old = said("limits", "A page can"), only = said("limits", "And the graph");
  title("What it can't promise", t, s.start);
  const a = at(t, s.start + 0.1), age = at(t, old + 0.3, 0.6);
  sheet(150, 230, 760, "a page, some years ago", "The attorney general shall give a business 30 days to fix a violation.", { a, lit: clamp((t - s.start - 0.3) / 0.8), size: 42 });
  text("✓ the sentence is there", 150, 610, 38, { al: "left", w: 650, c: C.good, a });
  text("✕ the law has changed since", 150, 680, 38, { al: "left", w: 650, c: C.bad, a: age });
  const o = at(t, only);
  ["When did it start?", "Whom does it cover?", "How long to fix a violation?"].forEach((q, i) => { const b = o * at(t, only + 0.1 + i * 0.12); edge(1040, 250 + i * 120, 720, 92, C.law, b, 14); text(q, 1080, 298 + i * 120, 36, { al: "left", a: b }); });
  const d = at(t, only + 0.9);
  g.setLineDash([10, 10]); edge(1040, 610, 720, 92, C.muted, d, 14); g.setLineDash([]); text("Anything you didn't think to ask", 1080, 658, 36, { al: "left", c: C.muted, a: d });
}

// ---- 12. the rule
function drawRule(t: number) {
  const s = scenes.rule, once = said("rule", "one quick"), one = said("rule", "One agent"), keep = said("rule", "Answers you'll"), who = said("rule", "and have to"), build = said("rule", "what the graph"), both = said("rule", "And exuvia");
  title("Which to use", t, s.start);
  const half = (x: number, q: string, sub: string, ans: string, a: number, b: number, c: string, n: number) => {
    edge(x, 190, 800, 610, C.line, a, 18); text(q, x + 400, 275, 54, { f: SERIF, w: 400, a }); text(sub, x + 400, 348, 32, { c: C.soft, a: n });
    box(x + 120, 660, 560, 96, c, b, 48); text(ans, x + 400, 709, 46, { w: 700, c: C.bg, a: b });
  };
  const a = at(t, once - 0.1), b = at(t, keep - 0.1);
  half(130, "One quick answer", "a question, once", "One agent", a, at(t, one), C.mark, a);
  half(990, "Answers you'll keep", "and have to defend", "A graph", b, at(t, build), C.law, at(t, who - 0.1));
  box(500, 465, 60, 60, C.mark, a, 30);
  for (let i = 0; i < 12; i++) box(1390 - 165 + (i % 6) * 58, 440 + Math.floor(i / 6) * 58, 40, 40, C.law, b * out((t - keep - i * 0.06) / 0.3), 8);
  const e = at(t, both);
  alpha(e); if (e > 0) g.drawImage(mark, 690, 850, 92, 92);
  text("exuvia runs both", 806, 898, 56, { al: "left", w: 700, a: e });
}

// ---- 13. where it is
async function drawEnd(t: number) {
  const s = scenes.end, link = said("end", "The link's"), go = said("end", "go to exuvia");
  const a = at(t, s.start + 0.1) * (1 - at(t, go - 0.5, 0.4));
  // The live page: a state is picked, then another.
  const spot = clicks as unknown as Spots, order = ["MD", "VA", "TX"], times = [0, said("end", "on the page") + 0.1, link + 0.3];
  const now = times.findLastIndex((x) => t >= x), k = 1480 / 1280, X = 220, Y = 70;
  if (a > 0) {
    pane(await picture(`page/${order[now]}.png`), [0, 0, 1280, 720], [X, Y, 1480, 720 * k], a);
    let [px, py] = [900, 640];
    for (let i = 1; i < 3; i++) { const b = spot[order[i]], m = ease((t - times[i] + 0.7) / 0.6); px = mix(px, b[0] + b[2] * 0.6, m); py = mix(py, b[1] + b[3] * 0.6, m); }
    pointer(X + px * k, Y + py * k, now ? (t - times[now]) / 0.45 : -1, a);
    text("exuvia.run/demos/privacy-laws", 960, 960, 44, { f: MONO, w: 650, c: C.mark, a: a * at(t, link) });
  }
  const b = at(t, go - 0.1, 0.5);
  alpha(b); if (b > 0) g.drawImage(mark, 372, 380, 180, 180);
  text("exuvia.run", 596, 472, 168, { al: "left", w: 750, f: MONO, a: b });
  text("How to build one: exuvia.run/docs/deep-research", 960, 690, 38, { c: C.soft, a: at(t, go + 0.7) });
  source("Research by language models, not legal advice. Read the statute before you rely on an answer.", at(t, s.start + 0.4));
}

const DRAW: Record<string, (t: number) => void | Promise<void>> = { hook: drawHook, agent: drawAgent, again: drawAgain, turn: drawTurn, graph: drawGraph, quote: drawQuote, judge: drawJudge, correct: drawCorrect, stop: drawStop, score: drawScore, limits: drawLimits, rule: drawRule, end: drawEnd };
async function seek(t: number) {
  g.setTransform(DPR, 0, 0, DPR, 0, 0); g.globalAlpha = 1;
  const bg = g.createLinearGradient(0, 0, 0, H); bg.addColorStop(0, C.band); bg.addColorStop(0.55, C.bg); g.fillStyle = bg; g.fillRect(0, 0, W, H);
  const id = Object.keys(scenes).findLast((k) => t >= scenes[k].start) ?? "hook", s = scenes[id], end = s.start + s.dur;
  base = id === "end" ? 1 - ease((t - end + 0.8) / 0.8) : 1 - ease((t - end + 0.3) / 0.3);
  await DRAW[id](t);
}
const w = window as any;
w.FILM = { total: clock, scenes, poster: scenes.rule.start + scenes.rule.dur - 0.6 }; w.seek = seek;
Promise.all([document.fonts.load(`400 40px "Page"`).then((f) => { if (!f.length) throw new Error("The font P052 is missing: apt install fonts-urw-base35"); }), document.fonts.load(`700 40px ${MONO}`), document.fonts.load(`500 40px ${SANS}`), mark.decode()]).then(() => {
  w.READY = true;
  const q = new URLSearchParams(location.search);
  if (q.has("render")) return;
  if (q.has("t")) return seek(+q.get("t")!);
  const from = +(q.get("from") ?? 0), t0 = performance.now(); const tick = () => { seek((from + (performance.now() - t0) / 1000) % clock); requestAnimationFrame(tick); }; tick();
});
