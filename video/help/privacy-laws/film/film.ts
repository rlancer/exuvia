// The film is one canvas drawn as a pure function of time: seek(t). Its answers are film/data.json's, the example's own.
import script from "../script.json";
import timings from "../audio/timings.json";
import marks from "../audio/marks.json";
import data from "./data.json";
import intro from "../shots/intro/states.json";
import build from "../shots/build/states.json";
import research from "../shots/research/states.json";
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
check(TILES.length === 50 && data.answers === TILES.length * 3, "fifty states, three facts each");
check(data.on_the_page === data.answers, "every quote on its page");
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

// ---- the pictures capture.mjs took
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
function pointer(x: number, y: number, press: number, a = 1) {
  if (a <= 0) return;
  if (press > 0 && press < 1) { alpha((1 - press) * a); g.strokeStyle = "#1f5f8b"; g.lineWidth = 6; g.beginPath(); g.arc(x, y, 14 + press * 38, 0, 7); g.stroke(); }
  g.save(); g.translate(x, y); g.scale(2, 2); alpha(a);
  g.beginPath(); g.moveTo(0, 0); g.lineTo(0, 17); g.lineTo(4, 13.4); g.lineTo(6.8, 19.6); g.lineTo(9.6, 18.3); g.lineTo(6.9, 12.4); g.lineTo(12.2, 12); g.closePath();
  g.fillStyle = "#111"; g.fill(); g.strokeStyle = "#fff"; g.lineWidth = 1.4; g.stroke(); g.restore();
}

// ---- 1 and 2. what exuvia is, on three boxes
const start = intro as unknown as Spots & { first: Frame[]; second: Frame[] };
const VIEW = [285, 105, 620, 430], VX = 384, VY = 180, VK = 1152 / 620;
const inView = (b: number[]) => [VX + (b[0] - VIEW[0]) * VK, VY + (b[1] - VIEW[1]) * VK, b[2] * VK, b[3] * VK];
function mark_(b: number[], a: number, c = "#c98a12") { const [x, y, w, h] = inView(b); edge(x - 6, y - 6, w + 12, h + 12, c, a, 14, 6); }
async function drawBox(t: number) {
  const s = scenes.box, step = said("box", "each step"), py = said("box", "a bit of"), arrows = said("box", "The arrows");
  title("This is exuvia", t, s.start);
  pane(await picture("intro/new.png"), VIEW, [VX, VY, VIEW[2] * VK, VIEW[3] * VK], at(t, s.start + 0.2));
  const on = 1 - at(t, arrows - 0.3, 0.3);
  mark_(start.weekly_earthquakes, at(t, step) * on);
  mark_(start.strong_quakes, at(t, py + 0.6) * on); mark_(start.world_countries, at(t, py + 0.9) * on);
  // The way from the one box to the next.
  const a = at(t, arrows), [x, y, w, h] = inView(start.weekly_earthquakes), next = inView(start.strong_quakes), cx = x + w / 2;
  if (a > 0) { alpha(a); g.strokeStyle = "#c98a12"; g.lineWidth = 9; g.beginPath(); g.moveTo(cx, y + h); g.lineTo(cx, mix(y + h, next[1] - 16, a)); g.stroke(); g.fillStyle = "#c98a12"; g.beginPath(); g.moveTo(cx - 18, next[1] - 22); g.lineTo(cx + 18, next[1] - 22); g.lineTo(cx, next[1] + 4); g.fill(); }
  text("This week's earthquakes, the strong ones, and an app on top", 960, 1020, 32, { c: C.soft, a: at(t, s.start + 0.6) });
}
async function drawRun(t: number) {
  const s = scenes.run, click = said("run", "Click one"), table = said("run", "and its table"), change = said("run", "Change one"), only = said("run", "only that box");
  title("Press run", t, s.start, 1 - at(t, click - 0.3, 0.2)); title("Open a box", t, click - 0.1, 1 - at(t, change - 0.3, 0.2)); title("Change one", t, change - 0.1);
  const open = at(t, click - 0.15, 0.3) * (1 - at(t, change - 0.35, 0.3)), out_ = [VX, VY, VIEW[2] * VK, VIEW[3] * VK];
  const name = t < change - 0.2 ? frame(start.first, (t - s.start - 0.7) / (click - s.start - 1.2)) : t < only ? "stale.png" : frame(start.second, (t - only - 0.7) / 1.6);
  pane(await picture(`intro/${t < s.start + 0.6 ? "new.png" : name}`), VIEW, out_, at(t, s.start + 0.1) * (1 - open));
  if (open > 0) {
    const d = at(t, table - 0.1, 0.25);
    pane(await picture("intro/code.png"), [757, 84, 483, 484], [150, 175, 820, 820], open); pane(await picture("intro/data.png"), [757, 84, 483, 484], [150, 175, 820, 820], open * d);
    text("its code", 1080, 480, 64, { f: SERIF, w: 400, al: "left", c: d > 0.5 ? C.muted : C.mark, a: open }); text("its table", 1080, 590, 64, { f: SERIF, w: 400, al: "left", c: C.mark, a: open * d });
  }
  const m = at(t, change) * (1 - open);
  if (m > 0) mark_(start.strong_quakes, m); mark_(start["view:earthquakes"], at(t, only + 0.3) * (1 - open));
  text("Only this box, and what comes after it", 960, 1020, 34, { w: 600, c: C.mark, a: at(t, only) });
}

// ---- 3. a box that asks a model
async function drawModel(t: number) {
  const s = scenes.model, web = said("model", "let it search"), all = said("model", "that's all");
  title("A box can ask an AI model", t, s.start);
  const m = (research as unknown as Spots).model, k = 1000 / 483, y0 = m[1] - 60, a = at(t, s.start + 0.1);
  pane(await picture("research/code-llm.png"), [757, y0, 483, 330], [150, 210, 1000, 330 * k], a);
  edge(150 + (788 - 757) * k, 210 + (m[1] - 5 - y0) * k, 446 * k, 176 * k, "#c98a12", at(t, s.start + 0.8), 10, 5);
  [["asks a model", s.start + 0.9], ["searches the web", web], ["reads the pages", web + 0.5]].forEach(([what, when], i) => { const q = at(t, when as number); dot_(1240, 330 + i * 110, q); text(what as string, 1275, 330 + i * 110, 46, { al: "left", w: 600, a: q }); });
  text("That's deep research", 1240, 740, 60, { f: SERIF, w: 400, al: "left", c: C.mark, a: at(t, all) });
}
function dot_(x: number, y: number, a: number) { box(x - 12, y - 12, 24, 24, C.law, a, 12); }

// ---- 4. the question
function drawQuestion(t: number) {
  const s = scenes.question, facts: [string, number][] = [["When does it start?", said("question", "when it starts")], ["Whom does it cover?", said("question", "whom it covers")], ["How long to fix a violation?", said("question", "how long")]], fifty = said("question", "Fifty states");
  title("A real question", t, s.start);
  const lit = clamp((t - s.start - 0.5) / 2.2) * 50;
  map(110, 215, 82, (_n, i) => ({ k: out(lit - i) }), at(t, s.start + 0.1));
  facts.forEach(([q, when], i) => { const a = at(t, when); edge(1110, 260 + i * 130, 690, 100, C.law, a, 14); text(q, 1150, 312 + i * 130, 38, { al: "left", a }); });
  text("50 states × 3 facts = 150 answers", 960, 965, 50, { w: 700, c: C.mark, a: at(t, fifty) });
}

// ---- 5. somebody asks for it
async function drawBuild(t: number) {
  const s = scenes.build, writes = said("build", "and it writes"), end = s.start + s.dur;
  title("Say what you want to know", t, s.start, 1 - at(t, writes - 0.3, 0.2)); title("The agent writes the boxes", t, writes - 0.1);
  const all = (build as any).ask as string[], some = (build as any).boxes as [number, string][], b = at(t, writes - 0.2, 0.3);
  pane(await picture(`build/${all[Math.min(all.length - 1, Math.floor(clamp((t - s.start - 0.3) / (writes - s.start - 0.8)) * all.length))]}`), [310, 175, 640, 340], [150, 185, 1520, 807], at(t, s.start + 0.1) * (1 - b));
  if (b > 0) {
    // Its own work: the boxes at the left, what it says at the right. The first picture is of a file it had not finished.
    const real = some.slice(1), img = await picture(`build/${real[Math.min(real.length - 1, Math.floor(clamp((t - writes) / (end - 1.1 - writes)) * real.length))][1]}`);
    pane(img, [0, 84, 546, 636], [150, 180, 700, 815], b); pane(img, [942, 90, 330, 262], [890, 180, 880, 699], b);
    text("exuvia's own agent, or yours", 1330, 940, 36, { c: C.soft, a: b });
  }
  source("The real agent, sped up: it took about a minute. What follows is the finished example.", b);
}

// ---- 6. the list, and a researcher for each
async function drawList(t: number) {
  const s = scenes.list, second = said("list", "The second"), brings = said("list", "it brings"), sentence = said("list", "with the sentence");
  title("Box 1: the list", t, s.start, 1 - at(t, second - 0.3, 0.2)); title("Box 2: a researcher for each", t, second - 0.1);
  const one = at(t, s.start + 0.1) * (1 - at(t, second - 0.3, 0.3)), two = at(t, second - 0.1) * (1 - at(t, brings - 0.3, 0.3)), three = at(t, brings - 0.1, 0.3);
  pane(await picture("research/list.png"), [757, 84, 483, 484], [550, 175, 820, 820], one);
  map(MX, MY, SIZE, (_n, i) => { const q = clamp((t - second - 0.4 - (i % 13) * 0.09) / 0.5); return { k: out(q), ring: q > 0 && q < 1 ? C.mark : undefined }; }, two);
  text("50 researchers, one state each", 960, 965, 42, { c: C.soft, a: two });
  if (three > 0) {
    pane(await picture("answers/table.png"), [270, 362, 960, 330], [150, 210, 1620, 557], three);
    const k = 1620 / 960; edge(150 + (668 - 270) * k, 214, (1225 - 668) * k, 549, "#c98a12", at(t, sentence), 8, 6);
    text("The sentence behind each answer", 960, 860, 44, { w: 650, c: C.mark, a: at(t, sentence) });
  }
}

// ---- 7. the quote
const UTAH = states.Utah.cure_days;
async function drawQuote(t: number) {
  const s = scenes.quote, code = said("quote", "looks for"), not = said("quote", "If it isn't"), again = said("quote", "the researcher tries");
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

// ---- 8. the reviewer: Oregon's rule, planted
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

// ---- 9. the page, and a correction, filmed
async function drawCorrect(t: number) {
  const s = scenes.correct, spot = said("correct", "Spot a"), type = said("correct", "Type in"), stays = said("correct", "and it stays"), pg = clicks as unknown as Spots;
  const p = at(t, spot - 0.2, 0.3);
  title("A page anyone can use", t, s.start, 1 - at(t, spot - 0.3, 0.2)); title("Correct a mistake", t, spot - 0.1);
  if (p < 1) {
    const turn = s.start + 1.5, k = 1420 / 1280, b = pg.VA, m = ease((t - turn + 0.7) / 0.6);
    pane(await picture(`page/${t < turn ? "MD" : "VA"}.png`), [0, 0, 1280, 720], [250, 180, 1420, 720 * k], at(t, s.start + 0.1) * (1 - p));
    pointer(250 + mix(900, b[0] + 32, m) * k, 180 + mix(600, b[1] + 32, m) * k, t >= turn ? (t - turn) / 0.45 : -1, at(t, s.start + 0.3) * (1 - p));
  }
  if (p > 0) {
    const typed = type + 0.3, saved = Math.max(typed + 0.8, stays - 0.3), name = t < typed ? "form" : t < saved ? "filled" : "corrected";
    const X = 150, Y = 175, w = 545, h = 480, k = 835 / h, f = spots.form, v = spots.filled;
    pane(await picture(`correct/${name}.png`), [711, 0, w, h], [X, Y, w * k, 835], p);
    const m1 = ease((t - typed + 0.6) / 0.5), m2 = ease((t - saved + 0.5) / 0.4), px = mix(mix(1000, f[0] + 60, m1), v[0] + v[2] / 2, m2), py = mix(mix(330, f[1] + 18, m1), v[1] + v[3] / 2, m2);
    pointer(X + (px - 711) * k, Y + py * k, t >= saved ? (t - saved) / 0.45 : t >= typed ? (t - typed) / 0.45 : -1, p * (1 - at(t, saved + 0.9)));
    const a = at(t, stays);
    text("It stands", 1230, 500, 66, { f: SERIF, w: 400, al: "left", c: C.mark, a }); text("in every later run", 1230, 575, 40, { al: "left", c: C.soft, a });
    source("The rule we planted, corrected on the real page.", p);
  }
}

// ---- 10. run again, and a run that was stopped, filmed
async function drawAgain(t: number) {
  const s = scenes.again, tells = said("again", "it tells"), stops = said("again", "If a run"), half = said("again", "halfway"), picks = said("again", "it picks"), end = s.start + s.dur;
  const two = at(t, stops - 0.2, 0.3);
  title("Next month", t, s.start, 1 - at(t, stops - 0.3, 0.2)); title("If it stops halfway", t, stops - 0.1);
  if (two < 1) pane(await picture("post/post.png"), glide([318, 95, 860, 440], [318, 95, 520, 266], ease((t - tells + 0.4) / 1.0)), [150, 175, 1620, 829], at(t, s.start + 0.1) * (1 - two));
  if (two > 0) {
    const f = stopped as unknown as { first: Frame[]; second: Frame[]; stop: number[]; run: number[] }, k = 1320 / 483, X = 300, Y = 175, click = half, on = picks + 0.9;
    const l = (log as unknown as Spots).kept, top = l[1] + l[3] + 14 - 300, read = at(t, click + 0.45, 0.2) * (1 - at(t, on - 0.1, 0.25));
    const name = t < click ? frame(f.first, (t - stops) / (click - stops)) : t < on ? "stopped.png" : frame(f.second, (t - on) / (end - 0.7 - on));
    pane(await picture(`stop/${name}`), [0, 0, 483, 300], [X, Y, 1320, 300 * k], two);
    const b = [X + (f.stop[0] + f.stop[2] / 2) * k, Y + (f.stop[1] + f.stop[3] / 2) * k], n = ease((t - stops) / Math.max(0.3, click - stops - 0.1));
    pointer(mix(1100, b[0], n), mix(700, b[1], n), t >= click ? (t - click) / 0.45 : -1, two * (1 - read) * (1 - at(t, on)));
    if (read > 0) { pane(await picture("log/log.png"), [757, top, 483, 300], [X, Y, 1320, 300 * k], read); edge(X + (l[0] - 763) * k, Y + (l[1] - top - 4) * k, (l[2] + 12) * k, (l[3] + 8) * k, "#c98a12", read, 10, 6); }
  }
  source(two > 0.5 ? "A real run with ten states, stopped and started again. The waiting is cut." : "A real post by the project. Oregon's rule did end in 2026; the older answer was put back for this film.", at(t, tells - 0.3));
}

// ---- 11. when not to
function drawWhen(t: number) {
  const s = scenes.when, no = said("when", "No."), one = said("when", "For one quick"), same = said("when", "On these same"), cents = said("when", "for twenty-nine"), five = said("when", "instead of");
  title("Do you always need this?", t, s.start);
  text("No", 960, 235, 110, { f: SERIF, w: 400, c: C.mark, a: at(t, no, 0.25) });
  const card = (x: number, head: string, sub: string, cost: string, right: string, a: number, b: number, r: number, c: string) => {
    edge(x, 320, 770, 560, c, a, 18, 3); text(head, x + 385, 405, 54, { f: SERIF, w: 400, a }); text(sub, x + 385, 470, 32, { c: C.soft, a });
    text(cost, x + 385, 620, 120, { w: 700, c, a: b }); text(right, x + 385, 780, 42, { w: 600, a: r });
  };
  card(160, "One AI agent", "for one quick question", "$0.29", "98 and 97 of 98 right", at(t, one), at(t, cents), at(t, same + 0.6), C.mark);
  card(990, "Built in steps", "for answers you'll keep", "about $5", "98 of 98 right", at(t, same), at(t, five), at(t, same + 0.6), C.law);
  source("The second try with one agent cost $0.39. One question, one day: a test, not a benchmark. The $5 comes from several runs. December 2026.", at(t, same));
}

// ---- 12. when to, and how to start
function drawTips(t: number) {
  const s = scenes.tips, start_ = said("tips", "And start");
  title("Build it in steps when…", t, s.start);
  const cards: [string, string, number][] = [["The list is long", "50 states, 200 suppliers", said("tips", "when the list")], ["You'll ask again", "next month, next quarter", said("tips", "when you'll")], ["Someone will check", "your boss, a client, a court", said("tips", "when someone")]];
  cards.forEach(([head, sub, when], i) => { const q = out((t - when) / 0.45), x = 130 + i * 567, y = 220 + (1 - q) * 30; box(x, y, 527, 330, C.band, q, 18); edge(x, y, 527, 330, C.law, q, 18, 3); text(head, x + 263, y + 135, 52, { f: SERIF, w: 400, c: C.mark, a: q }); text(sub, x + 263, y + 215, 32, { c: C.soft, a: q }); });
  const a = at(t, start_);
  text("Start small", 960, 680, 56, { f: SERIF, w: 400, a });
  for (let i = 0; i < 100; i++) { const x = 460 + (i % 25) * 40, y = 745 + Math.floor(i / 25) * 40, first = i < 10; box(x, y, 28, 28, first ? C.mark : C.line, first ? out((t - start_ - 0.2 - i * 0.05) / 0.25) : 0.7 * at(t, start_ + 0.9), 5); }
  text("ten rows first, then the rest", 960, 960, 36, { c: C.soft, a: at(t, start_ + 0.6) });
}

// ---- 13. your turn
function drawEnd(t: number) {
  const s = scenes.end, go = said("end", "Go to"), steps = [[go + 0.2, "Go to exuvia.run"], [said("end", "copy the"), "Copy the prompt"], [said("end", "and paste"), "Paste it into your agent"]] as const;
  text("Try it on a question of your own", 960, 190, 62, { f: SERIF, w: 400, a: at(t, s.start + 0.1) });
  const a = at(t, go - 0.1); alpha(a); if (a > 0) g.drawImage(mark, 372, 340, 180, 180); text("exuvia.run", 596, 432, 168, { al: "left", w: 750, f: MONO, a });
  steps.forEach(([when, what], i) => { const x = 340 + i * 620, b = at(t, when - 0.1, 0.4); box(x - 38, 662, 76, 76, i === 2 ? C.mark : C.law, b, 38); text(String(i + 1), x, 702, 38, { w: 750, f: MONO, c: C.bg, a: b }); text(what, x, 790, 38, { w: 650, a: b }); });
  text("Claude Code, Cursor, Codex or any agent with a terminal", 960, 890, 30, { c: C.muted, a: at(t, steps[2][0] + 0.4) });
  source("The answers: exuvia.run/demos/privacy-laws. Research by language models, not legal advice.", at(t, s.start + 0.4));
}

const DRAW: Record<string, (t: number) => void | Promise<void>> = { box: drawBox, run: drawRun, model: drawModel, question: drawQuestion, build: drawBuild, list: drawList, quote: drawQuote, judge: drawJudge, correct: drawCorrect, again: drawAgain, when: drawWhen, tips: drawTips, end: drawEnd };
/** The thumbnail, at any second before the film: `render.mjs --stills -1`. */
async function drawPoster() {
  text("Deep research", 110, 330, 132, { f: SERIF, w: 400, al: "left" }); text("with exuvia", 110, 480, 132, { f: SERIF, w: 400, al: "left", c: C.mark });
  text("Build it, check it, run it again", 116, 620, 48, { al: "left", c: C.soft });
  g.globalAlpha = 1; g.drawImage(mark, 110, 760, 130, 130); text("exuvia.run", 262, 826, 72, { al: "left", w: 700, f: MONO });
  pane(await picture("build/done.png"), [350, 105, 520, 600], [1000, 80, 797, 920]);
}
async function seek(t: number) {
  g.setTransform(DPR, 0, 0, DPR, 0, 0); g.globalAlpha = 1;
  const bg = g.createLinearGradient(0, 0, 0, H); bg.addColorStop(0, C.band); bg.addColorStop(0.55, C.bg); g.fillStyle = bg; g.fillRect(0, 0, W, H);
  if (t < 0) { base = 1; return drawPoster(); }
  const id = Object.keys(scenes).findLast((k) => t >= scenes[k].start) ?? "box", s = scenes[id], end = s.start + s.dur;
  base = id === "end" ? 1 - ease((t - end + 0.8) / 0.8) : 1 - ease((t - end + 0.3) / 0.3);
  await DRAW[id](t);
}
const w = window as any;
w.FILM = { total: clock, scenes, poster: scenes.box.start + scenes.box.dur - 0.6 }; w.seek = seek;
Promise.all([document.fonts.load(`400 40px "Page"`).then((f) => { if (!f.length) throw new Error("The font P052 is missing: apt install fonts-urw-base35"); }), document.fonts.load(`700 40px ${MONO}`), document.fonts.load(`500 40px ${SANS}`), mark.decode()]).then(() => {
  w.READY = true;
  const q = new URLSearchParams(location.search);
  if (q.has("render")) return;
  if (q.has("t")) return seek(+q.get("t")!);
  const from = +(q.get("from") ?? 0), t0 = performance.now(); const tick = () => { seek((from + (performance.now() - t0) / 1000) % clock); requestAnimationFrame(tick); }; tick();
});
