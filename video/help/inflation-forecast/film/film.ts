// The film is one canvas drawn as a pure function of time: seek(t). Its numbers are film/data.json's.
import script from "../script.json";
import timings from "../audio/timings.json";
import marks from "../audio/marks.json";
import data from "./data.json";
import run from "../shots/run/frames.json";
import states from "../shots/app/states.json";
// @ts-ignore: bun reads these as text, so the film shows the files as they are.
import numberPy from "../../../../examples/inflation_forecast/nodes/kalshi_number.py" with { type: "text" };
// @ts-ignore
import rankingSql from "../../../../examples/inflation_forecast/nodes/ranking.sql" with { type: "text" };
// @ts-ignore
import setup from "../../../../docs/agent-setup.md" with { type: "text" };

const W = 1920, H = 1080;
const C = { bg: "#05070d", line: "#2d3956", text: "#e8eaf0", soft: "#bcc3d3", muted: "#a3a9b8", bank: "#6f9bff", kalshi: "#4cc38a", miss: "#ffb454", bad: "#ff7a5c" };
const SANS = '"Inter Variable", sans-serif', MONO = '"JetBrains Mono Variable", monospace';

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
const R = data.releases, mar = R.find((r) => r.ref === "2025-03")!;
const missed = R.filter((r) => r.all_missed);
const share = (bank: string) => { const i = data.draws.banks.indexOf(bank); return data.draws.first.filter((x) => x === i).length / data.draws.first.length; };
const count = R.reduce((n, r) => n + Object.keys(r.banks).length, 0);
const check = (ok: boolean, what: string) => { if (!ok) throw new Error(`The narration no longer matches the data: ${what}`); };
check(R.length === 20 && count > 370 && count < 400, "twenty reports, nearly four hundred forecasts");
check(Object.keys(mar.banks).length === 18 && mar.all_missed === "high", "eighteen banks, all too high");
check(missed.length === 5 && missed.every((r) => r.all_missed === r.kside), "five of twenty, and Kalshi with them");
check(data.core[0].bank === "Goldman Sachs" && data.core.at(-1)!.bank === "JPMorgan" && data.core.length === 11 && data.core.filter((b) => b.diff > 0).length === 6, "the core ranking");
check(data.headline[0].bank === "UBS", "the headline winner");
check(["Goldman Sachs", "Citi"].every((b) => Math.abs(share(b) - 1 / 3) < 0.03), "a third each");
check(data.core_kalshi < data.core_consensus - 0.005 && Math.abs(data.core_kalshi - data.core_median) < 0.005, "the verdict");

// ---- drawing
const canvas = document.getElementById("c") as HTMLCanvasElement, g = canvas.getContext("2d")!;
const DPR = devicePixelRatio || 1;
canvas.width = W * DPR; canvas.height = H * DPR;
const clamp = (x: number) => Math.max(0, Math.min(1, x));
const ease = (x: number) => { x = clamp(x); return x * x * (3 - 2 * x); };
const out = (x: number) => 1 - Math.pow(1 - clamp(x), 3);
const mix = (a: number, b: number, k: number) => a + (b - a) * k;
const at = (t: number, t0: number, d = 0.6) => ease((t - t0) / d);
const noise = (i: number) => { const x = Math.sin(i * 127.1 + 11.7) * 43758.5453; return x - Math.floor(x); };
let base = 1;
const alpha = (a: number) => { g.globalAlpha = clamp(a) * base; };
function text(s: string, x: number, y: number, size: number, o: { c?: string; w?: number; f?: string; al?: CanvasTextAlign; a?: number } = {}) {
  alpha(o.a ?? 1); g.fillStyle = o.c ?? C.text; g.textAlign = o.al ?? "center"; g.textBaseline = "middle";
  g.font = `${o.w ?? 500} ${size}px ${o.f ?? SANS}`; g.fillText(s, x, y);
}
function dot(x: number, y: number, r: number, c: string, a = 1, glow = 0) {
  if (a <= 0) return;
  if (glow) { alpha(a * 0.22); g.fillStyle = c; g.beginPath(); g.arc(x, y, r * (1 + glow), 0, 7); g.fill(); }
  alpha(a); g.fillStyle = c; g.beginPath(); g.arc(x, y, r, 0, 7); g.fill();
}
function gem(x: number, y: number, r: number, a = 1) {
  if (a <= 0) return;
  alpha(a * 0.25); g.fillStyle = C.kalshi; g.beginPath(); g.arc(x, y, r * 2, 0, 7); g.fill();
  alpha(a); g.beginPath(); g.moveTo(x, y - r * 1.25); g.lineTo(x + r * 1.25, y); g.lineTo(x, y + r * 1.25); g.lineTo(x - r * 1.25, y); g.fill();
}
function line(x0: number, y0: number, x1: number, y1: number, c: string, w = 2, a = 1, dash: number[] = []) {
  alpha(a); g.strokeStyle = c; g.lineWidth = w; g.setLineDash(dash); g.beginPath(); g.moveTo(x0, y0); g.lineTo(x1, y1); g.stroke(); g.setLineDash([]);
}
function bar(x: number, y: number, w: number, h: number, c: string, a = 1, r = 6) {
  if (w < 0) { x += w; w = -w; }
  alpha(a); g.fillStyle = c; g.beginPath(); g.roundRect(x, y, w, h, Math.min(r, w / 2, h / 2)); g.fill();
}
const pct = (v: number, d = 2) => `${v < 0 ? "−" : ""}${Math.abs(v).toFixed(d)}%`;
const month = (ref: string) => { const [y, m] = ref.split("-"); return ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][+m - 1] + " " + y.slice(2); };
const source = (s: string, a = 1) => text(s, 96, 1034, 21, { c: C.muted, al: "left", a });

// ---- 1. everyone was wrong
const hx = (v: number) => 300 + (v / 0.35) * 1320;
const hookBanks = Object.entries(mar.banks).sort((a, b) => a[1] - b[1]);
// Dots with the same forecast stand on each other.
const pile: Record<string, number> = {};
const hook = hookBanks.map(([bank, v]) => { const col = Math.round(v * 100); const k = (pile[col] = (pile[col] ?? -1) + 1); return { bank, v, x: hx(v), y: 700 - k * 52 }; });
function drawHook(t: number) {
  const s = scenes.hook, show = said("hook", "eighteen banks"), fall = said("hook", "Here are"), real = said("hook", "what actually"), all = said("hook", "Every single");
  text("US core inflation, March 2025", 960, 130, 58, { w: 700, f: MONO, a: at(t, s.start + 0.1) });
  text("Change in prices over the month, without food and energy", 960, 196, 32, { c: C.soft, a: at(t, s.start + 0.5) });
  const ax = at(t, show - 0.4);
  line(300, 740, mix(300, 1620, ax), 740, C.line, 3);
  for (let v = 0; v <= 0.35; v += 0.05) text(pct(v), hx(v), 784, 27, { c: C.muted, f: MONO, a: ax });
  const wrong = at(t, all, 0.5);
  hook.forEach((d, i) => {
    const k = out((t - fall - i * 0.07) / 0.55);
    if (k <= 0) return;
    dot(d.x, mix(-60, d.y, k), 17, wrong > 0.5 ? C.miss : C.bank, k, 0.7);
  });
  const lab = at(t, fall + 1.5);
  text("18 banks", hx(0.255), 330, 40, { w: 650, c: wrong > 0.5 ? C.miss : C.bank, a: lab });
  const drop = at(t, real, 0.35);
  if (drop > 0) {
    const x = hx(mar.actual);
    line(x, mix(200, 740, drop), x, 260, C.text, 7, drop);
    text(pct(mar.actual), x + 26, 300, 76, { w: 750, f: MONO, al: "left", a: at(t, real + 0.2, 0.3) });
    text("what happened", x + 28, 362, 32, { c: C.soft, al: "left", a: at(t, real + 0.4) });
  }
  if (wrong > 0) {
    const a = hx(mar.actual) + 8, b = hx(hook[0].v) - 30, x1 = mix(a, b, wrong);
    line(a, 860, x1, 860, C.miss, 4); line(a, 846, a, 874, C.miss, 4); line(x1, 846, x1, 874, C.miss, 4);
    text(`Even the closest was ${pct(hook[0].v)}`, (a + b) / 2 + 60, 914, 36, { c: C.miss, w: 600, a: wrong });
  }
  source("Forecasts: MNI’s table of bank previews, Apr 9, 2025. Result: first release, Apr 10, 2025.", at(t, fall));
}

// ---- 2. the question
function drawQuestion(t: number) {
  const s = scenes.question, k = said("question", "Kalshi"), m = said("question", "real money");
  const p = at(t, k - 0.3, 0.8);
  const bx = mix(960, 520, p);
  text("Who’s best at this?", 960, 170, 76, { w: 750, f: MONO, a: at(t, s.start + 0.2) });
  for (let i = 0; i < 18; i++) {
    const a = (i / 18) * Math.PI * 2 + t * 0.12, r = 150 + 26 * Math.sin(i * 2.4 + t);
    dot(bx + Math.cos(a) * r, 560 + Math.sin(a) * r, 20, C.bank, at(t, s.start + 0.3 + i * 0.03), 0.7);
  }
  text("The banks", bx, 560, 44, { w: 700, a: at(t, s.start + 0.5) });
  text("vs", 960, 560, 52, { c: C.muted, f: MONO, a: p });
  for (let i = 0; i < 90; i++) {
    const r = Math.sqrt(noise(i)) * 190, a = noise(i + 200) * 6.283 + t * 0.15 * (noise(i + 400) - 0.3);
    dot(1400 + Math.cos(a) * (r + (1 - p) * 700), 560 + Math.sin(a) * (r + (1 - p) * 300), 4 + 6 * noise(i + 90), C.kalshi, p * (0.35 + 0.5 * noise(i + 60)));
  }
  text("Kalshi", 1400, 560, 60, { w: 750, a: p });
  text("One economics team, one number each", 520, 800, 34, { c: C.soft, a: p });
  text("Thousands of bets, real money", 1400, 800, 34, { c: C.soft, a: at(t, m - 0.2) });
}

// ---- 3. odds into a number
function drawOdds(t: number) {
  const s = scenes.odds, od = said("odds", "odds for"), av = said("odds", "Average"), ev = said("odds", "the evening"), one = said("odds", "one number too");
  text("From odds to one number", 960, 120, 58, { w: 700, f: MONO, a: at(t, s.start + 0.1) });
  text("Core inflation, February 2026", 960, 186, 32, { c: C.soft, a: at(t, s.start + 0.3) });
  const bins = [0, 0.1, 0.2, 0.3, 0.4], X = (v: number) => 520 + (v / 0.4) * 880, Y = 800;
  const b = at(t, s.start + 0.4);
  text("Goldman Sachs", 210, 440, 36, { c: C.bank, w: 650, a: b }); text("0.17%", 210, 510, 76, { f: MONO, w: 750, a: b });
  text("one number", 210, 570, 28, { c: C.muted, a: b });
  line(420, Y, 1500, Y, C.line, 3, at(t, od - 0.4));
  bins.forEach((v, i) => {
    const p = (data.odds.bins as any)[v.toFixed(1)] as number, k = out((t - od - i * 0.12) / 0.6), h = p * 900 * k;
    bar(X(v) - 62, Y - h, 124, h, C.kalshi, mix(0.9, 0.42, at(t, av)));
    text(pct(v, 1), X(v), Y + 42, 34, { f: MONO, c: C.soft, a: k });
    if (k > 0) text(`${Math.round(p * 100)}%`, X(v), Y - h - 30, 34, { w: 650, a: k });
  });
  text("Kalshi’s odds, the evening before", 960, 905, 30, { c: C.muted, a: at(t, ev) });
  const k = at(t, av + 0.2, 1.0), x = mix(X(0.4), X(data.odds.mean), k);
  if (k > 0) {
    line(x, 270, x, Y, C.text, 4, k, [14, 10]); gem(x, 270, 20, k);
    const n = at(t, one - 0.3);
    text(pct(data.odds.mean), x + 40, 268, 64, { f: MONO, w: 750, al: "left", c: C.kalshi, a: n });
  }
  source("The other tenths, 3% of the odds between them, are counted in the average but not drawn.", at(t, od));
}

// ---- 4. twenty reports
const RX = (i: number) => 190 + i * 83, RY = (v: number) => 880 - (v / 0.5) * 640;
function drawRace(t: number) {
  const s = scenes.race, go = s.start + 0.3, five = said("race", "in five"), k0 = said("race", "So did Kalshi");
  const step = (five - 0.8 - go) / 20, hi = at(t, five, 0.6), kk = at(t, k0, 0.5);
  text("20 inflation reports", 960, 90, 54, { w: 700, f: MONO, a: at(t, s.start) * (1 - at(t, five - 0.3, 0.25)) });
  text("5 of 20: every bank on the wrong side", 960, 90, 54, { w: 700, f: MONO, c: C.miss, a: at(t, five, 0.3) });
  for (let v = 0; v <= 0.5; v += 0.1) { line(130, RY(v), 1810, RY(v), C.line, 1.5, 0.6); text(pct(v, 1), 92, RY(v), 25, { c: C.muted, f: MONO }); }
  R.forEach((r, i) => {
    const t0 = go + i * step, x = RX(i), flag = !!r.all_missed, dim = flag ? 1 : 1 - 0.78 * hi;
    if (t < t0) return;
    if (flag && hi) bar(x - 38, 215, 76, 690, C.miss, 0.1 * hi, 14);
    Object.values(r.banks).forEach((v, j) => {
      const k = out((t - t0 - 0.02 * j) / 0.4), jit = (noise(i * 40 + j) - 0.5) * 38;
      dot(x + jit, mix(130, RY(v), k), 7.5, flag && hi > 0.5 ? C.miss : C.bank, 0.75 * k * dim);
    });
    const a = at(t, t0 + 0.45, 0.25);
    bar(x - 32, RY(r.actual) - 4, 64, 8, C.text, a * dim, 4);
    gem(x, RY(r.kalshi), 10, at(t, t0 + 0.3, 0.3) * (flag ? 1 : dim) * (1 + kk));
    if (flag && kk) { alpha(kk); g.strokeStyle = C.kalshi; g.lineWidth = 4; g.beginPath(); g.arc(x, RY(r.kalshi), 26, 0, 7); g.stroke(); }
    text(month(r.ref), x, 932, 20, { c: flag && hi > 0.5 ? C.miss : C.muted, f: MONO, a: at(t, t0) });
  });
  const L = at(t, s.start + 0.2);
  dot(560, 985, 9, hi > 0.5 ? C.miss : C.bank, L); text("a bank’s forecast", 582, 985, 27, { al: "left", c: C.soft, a: L });
  gem(870, 985, 10, L); text("Kalshi", 895, 985, 27, { al: "left", c: C.soft, a: L });
  bar(1040, 981, 52, 8, C.text, L, 4); text("what happened", 1106, 985, 27, { al: "left", c: C.soft, a: L });
  source("Core CPI, change over the month. Forecasts: MNI. Results: first release. Oct and Nov 2025 left out: the shutdown cancelled a report.", at(t, go + 1));
}

// ---- 5 and 6. the ranking, against Kalshi on the same reports
function drawRank(t: number, which: "core" | "headline") {
  const s = scenes[which], list = data[which], core = which === "core";
  const go = core ? said("core", "On core") : s.start + 0.6, X = (d: number) => 1010 + (d / 0.022) * 640;
  text(core ? "Core inflation: closer than Kalshi?" : "With food and energy: closer than Kalshi?", 960, 92, 54, { w: 700, f: MONO, a: at(t, s.start) });
  const z = at(t, s.start + 0.2);
  text("◀ closer", X(-0.0125), 170, 30, { c: C.kalshi, a: z, w: 600 }); text("further off ▶", X(0.0125), 170, 30, { c: C.bad, a: z, w: 600 });
  list.forEach((b, i) => {
    const y = 236 + i * 66, k = out((t - go - i * (core ? 0.16 : 0.07)) / 0.7), good = b.diff < 0;
    if (k <= 0) return;
    const last = core && i === list.length - 1, first = i === 0;
    const hot = first ? 1 : last ? at(t, said("core", "JPMorgan")) : 0;
    const quiet = core ? 1 - 0.55 * at(t, said("core", "JPMorgan")) * (first || last ? 0 : 1) : 1 - 0.55 * at(t, said("headline", "Now it")) * (first ? 0 : 1);
    bar(X(0), y - 21, X(b.diff * k) - X(0), 42, good ? C.kalshi : C.bad, (0.55 + 0.45 * hot) * quiet);
    text(b.bank, 420, y, 34, { al: "right", w: hot > 0.5 ? 750 : 500, a: k * quiet });
    text(Math.abs(b.diff) < 0.0005 ? "tie" : `${b.diff > 0 ? "+" : "−"}${Math.abs(b.diff).toFixed(3)}`, X(b.diff * k) + (good ? -16 : 16), y, 28, { al: good ? "right" : "left", f: MONO, c: C.soft, a: k * quiet });
  });
  line(X(0), 200, X(0), 930, C.text, 4, z); gem(X(0), 200, 15, z); text("Kalshi", X(0), 958, 32, { w: 700, c: C.kalshi, a: z });
  source("Difference in average miss, in percentage points, on the same reports. Citi, BofA, Morgan Stanley, Barclays and JPMorgan are missing 1 to 3 of the 20.", at(t, go));
}

// ---- 7. luck
function drawLuck(t: number) {
  const s = scenes.luck, go = said("luck", "Draw"), six = said("luck", "six thousand"), gold = said("luck", "Goldman"), citi = said("luck", "So does Citi");
  text("Skill, or luck?", 960, 110, 64, { w: 750, f: MONO, a: at(t, s.start) });
  const N = data.draws.first.length, k = clamp((t - go) / (gold - 0.4 - go));
  const n = t < go ? 0 : Math.max(1, Math.round(N * Math.pow(k, 4)));
  const wins = data.draws.banks.map(() => 0);
  for (let i = 0; i < n; i++) wins[data.draws.first[i]]++;
  const order = data.draws.banks.map((bank, i) => ({ bank, i, f: share(bank) })).sort((a, b) => b.f - a.f).slice(0, 6);
  text("20 reports drawn at random. Who comes first?", 960, 184, 34, { c: C.soft, a: at(t, go - 0.3) });
  order.forEach((o, j) => {
    const y = 330 + j * 92, f = n ? wins[o.i] / n : 0, hot = o.bank === "Goldman Sachs" ? at(t, gold) : o.bank === "Citi" ? at(t, citi) : 0;
    const a = at(t, go - 0.2 + j * 0.06) * (1 - 0.5 * at(t, gold) * (j > 1 ? 1 : 0));
    text(o.bank, 560, y, 38, { al: "right", w: hot > 0.5 ? 750 : 500, a });
    bar(600, y - 29, Math.max(4, Math.min(f, 0.6) * 1500), 58, hot > 0.5 ? C.miss : C.bank, a * (0.75 + 0.25 * hot));
    if (n) text(`${Math.round(f * 100)}%`, 620 + Math.min(f, 0.6) * 1500, y, 38, { al: "left", f: MONO, w: 650, a });
  });
  if (n) text(`${n.toLocaleString("en-US")} ${n === 1 ? "draw" : "draws"}`, 960, 925, 44, { f: MONO, w: 700, c: C.soft });
  source("Core CPI. The other five banks came first in under 2% of draws between them.", at(t, six));
}

// ---- 8. the verdict
function drawVerdict(t: number) {
  const s = scenes.verdict, k0 = said("verdict", "Kalshi was"), tie = said("verdict", "Against");
  text("No proven winner", 960, 130, 72, { w: 750, f: MONO, a: at(t, s.start + 0.2) });
  text("Average miss on core inflation, in percentage points", 960, 212, 34, { c: C.soft, a: at(t, k0 - 0.6) });
  const rows = [["Kalshi", data.core_kalshi, C.kalshi, k0 - 0.3], ["Consensus, rounded to a tenth", data.core_consensus, C.bad, k0 + 0.5], ["Middle bank, exact number", data.core_median, C.bank, tie + 0.2]] as const;
  rows.forEach(([name, v, c, t0], i) => {
    const y = 370 + i * 170, k = out((t - t0) / 0.8);
    text(name, 760, y, 40, { al: "right", w: 650, a: k });
    bar(800, y - 40, v * 11000 * k, 80, c, 0.85 * k); if (k > 0) text(v.toFixed(3), 826 + v * 11000 * k, y, 46, { al: "left", f: MONO, w: 700, a: k });
  });
  text("shorter is better", 800, 855, 28, { al: "left", c: C.muted, a: at(t, k0) });
  source("20 reports. Part of the consensus’s gap is its rounding.", at(t, k0));
}

// ---- 9. how it was made: the project itself, filmed by capture.mjs
const SHOTS = "/video/help/inflation-forecast/shots";
const pictures = new Map<string, Promise<HTMLImageElement>>();
function picture(name: string) {
  if (!pictures.has(name)) {
    const img = new Image(); img.src = `${SHOTS}/${name}`;
    pictures.set(name, img.decode().then(() => img));
    // Only a few at a time: each is a large picture.
    if (pictures.size > 8) pictures.delete(pictures.keys().next().value!);
  }
  return pictures.get(name)!;
}
/** A piece of a picture in a rounded window. */
function pane(img: HTMLImageElement, from: number[], to: number[], a = 1) {
  const [x, y, w, h] = to;
  g.save(); alpha(a); g.beginPath(); g.roundRect(x, y, w, h, 18); g.clip();
  g.drawImage(img, from[0], from[1], from[2], from[3], x, y, w, h); g.restore();
  alpha(a); g.strokeStyle = C.line; g.lineWidth = 2; g.beginPath(); g.roundRect(x, y, w, h, 18); g.stroke();
}
function pointer(x: number, y: number, press: number, a = 1) {
  if (press > 0 && press < 1) { alpha((1 - press) * a); g.strokeStyle = C.bank; g.lineWidth = 5; g.beginPath(); g.arc(x, y, 14 + press * 34, 0, 7); g.stroke(); }
  g.save(); g.translate(x, y); g.scale(1.7, 1.7); alpha(a);
  g.beginPath(); g.moveTo(0, 0); g.lineTo(0, 17); g.lineTo(4, 13.4); g.lineTo(6.8, 19.6); g.lineTo(9.6, 18.3); g.lineTo(6.9, 12.4); g.lineTo(12.2, 12); g.closePath();
  g.fillStyle = "#fff"; g.fill(); g.strokeStyle = "#111"; g.lineWidth = 1.2; g.stroke(); g.restore();
}
// Most of the real run is one step waiting for Kalshi's rate limit: its middle goes by in two dozen pictures.
const RUN = run.filter((_, i) => i < 6 || i >= run.length - 8 || i % Math.ceil(run.length / 24) === 0);
async function drawMade(t: number) {
  const s = scenes.made, box = said("made", "Every box"), end = said("made", "the real run") + 0.7;
  const k = clamp((t - s.start - 0.6) / (end - s.start - 0.6));
  const img = await picture(`run/${RUN[Math.min(RUN.length - 1, Math.floor(k * RUN.length))][1]}`);
  // The strip is 640 by 610 of the window, six pixels to one. The camera goes down it, from the files that read to the ranking.
  const w = 600, h = (w * 800) / 1728, top = mix(6, 610 - h - 22, ease((t - box + 0.6) / (end - box)));
  text("Made in exuvia", 960, 92, 58, { w: 700, f: MONO, a: at(t, s.start + 0.1) });
  text("10 small Python and SQL files, and the arrows between them", 960, 158, 32, { c: C.soft, a: at(t, box - 0.2) });
  pane(img, [20 * 6, top * 6, w * 6, h * 6], [96, 210, 1728, 800], at(t, s.start + 0.2));
}

const KEYWORDS = /^(select|from|group|by|order|as|filter|count|avg|def|for|in|return|import|if|else|with|join)$/;
function code(lines: string[], x: number, y: number, size: number, a: number, hot?: RegExp) {
  g.font = `450 ${size}px ${MONO}`; g.textAlign = "left"; g.textBaseline = "middle";
  const cw = g.measureText("0").width;
  lines.forEach((row, i) => {
    const yy = y + i * size * 1.55, lit = hot?.test(row);
    if (lit) bar(x - 16, yy - size * 0.75, 1660, size * 1.5, C.kalshi, 0.16 * a, 6);
    alpha(a); g.font = `450 ${size}px ${MONO}`; g.textAlign = "left"; g.textBaseline = "middle";
    const note = row.search(/--|#/);
    for (const m of row.matchAll(/"[^"]*"|[A-Za-z_]+|\d+(\.\d+)?|[^\sA-Za-z_\d"]+/g)) {
      g.fillStyle = note >= 0 && m.index! >= note ? C.muted : m[0][0] === '"' ? "#e6b673" : KEYWORDS.test(m[0]) ? "#94b5ff" : /^\d/.test(m[0]) ? "#7fd1ae" : C.text;
      g.fillText(m[0], x + m.index! * cw, yy);
    }
  });
}
const python = (numberPy as string).split("\n"), from_ = python.findIndex((l) => l.includes("rows = []"));
const PY = python.slice(from_).filter((l) => l !== undefined).join("\n").trimEnd().split("\n").map((l) => l.replace(/^ {4}/, ""));
const SQL = (rankingSql as string).trimEnd().split("\n").filter((l) => !l.startsWith("--"));
check(from_ > 0 && PY.length < 16 && SQL.length < 20, "the two files on screen");
function drawCode(t: number) {
  const s = scenes.code, two = said("code", "This one scores"), change = said("code", "Change a file");
  const first = at(t, s.start + 0.1) * (1 - at(t, two - 0.35, 0.3)), second = at(t, two, 0.3);
  text("nodes/kalshi_number.py", 120, 110, 44, { w: 700, f: MONO, al: "left", a: first });
  text("Kalshi’s odds become one number", 120, 172, 32, { al: "left", c: C.soft, a: first });
  if (first > 0) code(PY, 136, 300, 26, first, /append/);
  text("nodes/ranking.sql", 120, 110, 44, { w: 700, f: MONO, al: "left", a: second });
  text("Everyone against Kalshi, on the same reports", 120, 172, 32, { al: "left", c: C.soft, a: second });
  if (second > 0) code(SQL, 136, 280, 34, second, /against_kalshi,/);
  const chain = ["kalshi_number", "everyone", "misses", "ranking", "the app"], c = at(t, change);
  if (c > 0) {
    let x = 136;
    chain.forEach((name, i) => {
      const on = at(t, change + 0.5 + i * 0.35, 0.3), w = 60 + name.length * 17;
      bar(x, 950, w, 62, mixed(on), c, 14); text(name, x + w / 2, 982, 27, { f: MONO, w: 600, a: c });
      if (i < chain.length - 1) text("→", x + w + 24, 981, 32, { c: C.muted, a: c });
      x += w + 48;
    });
  }
}
const mixed = (k: number) => (k > 0.5 ? "#246a4c" : "#18233c");

const CLICKS = states as unknown as Record<string, [number, number] | null>;
async function drawApp(t: number) {
  const s = scenes.app, pick = said("app", "Pick a bank"), see = said("app", "every call"), end = s.start + s.dur;
  const steps: [number, string][] = [[pick + 0.45, "jpmorgan"], [Math.min(see + 0.7, end - 1.6), "headline"], [end - 0.9, "ubs"]];
  let name = "core"; for (const [when, n] of steps) if (t >= when) name = n;
  // The window is 1280 by 540 of the page, three pixels to one.
  const k = 1728 / 1280, X = 96, Y = 196, a = at(t, s.start + 0.1);
  text("And the app on top", 960, 104, 58, { w: 700, f: MONO, a });
  pane(await picture(`app/${name}.png`), [0, 0, 3840, 1620], [X, Y, 1728, 729], a);
  let [px, py] = [900, 560], press = -1;
  for (const [when, n] of steps) {
    const [tx, ty] = CLICKS[n]!, m = ease((t - when + 0.75) / 0.7);
    px = mix(px, tx, m); py = mix(py, ty, m); if (t >= when) press = (t - when) / 0.45;
  }
  pointer(X + px * k, Y + py * k, press, at(t, pick - 0.6));
  source("examples/inflation_forecast, in exuvia’s repository on GitHub.", a);
}

// ---- 10. the prompt, as the docs, the README and the site give it
const mark = new Image(); mark.src = "/video/assets/exuvia-mark.svg";
const PROMPT = /```text\n([\s\S]*?)\n```/.exec(setup as string)![1].split("\n");
check(PROMPT[0].startsWith("Set up exuvia for me") && PROMPT.length <= 9, "the setup prompt");
function drawEnd(t: number) {
  const s = scenes.end, copy = said("end", "Copy this"), where = said("end", "It's at"), paste = said("end", "Paste it"), a = at(t, s.start + 0.1);
  text("Ask your own question", 960, 110, 74, { w: 750, f: MONO, a });
  const b = at(t, s.start + 0.5), x = 290, y = 206, w = 1340, h = 470;
  alpha(b); g.fillStyle = "#080d1c"; g.beginPath(); g.roundRect(x, y, w, h, 22); g.fill(); g.strokeStyle = C.bank; g.lineWidth = 3; g.stroke();
  PROMPT.forEach((l, i) => text(l, x + 48, y + 58 + i * 45, 29, { f: MONO, al: "left", a: b }));
  const press = (t - copy - 0.55) / 0.45, done = press > 0, bx = x + w - 300, by = y + h - 92;
  bar(bx, by, 256, 62, done ? C.kalshi : C.bank, b, 12);
  text(done ? "Copied" : "Copy prompt", bx + 128, by + 32, 29, { w: 700, c: "#05070d", a: b });
  const m = ease((t - copy + 0.4) / 0.85); pointer(mix(1500, bx + 150, m), mix(900, by + 38, m), press, b * (1 - at(t, where + 0.6)));
  text("Paste it into Claude Code, Cursor, Codex or any agent with a terminal.", 960, 772, 36, { c: C.soft, a: at(t, paste - 0.1) });
  const c = at(t, where - 0.1); alpha(c); g.drawImage(mark, 782, 838, 84, 84); text("exuvia.run", 890, 882, 58, { al: "left", w: 700, f: MONO, a: c });
  text("Not affiliated with Kalshi, MNI or any bank. Not investment advice.", 960, 1010, 24, { c: C.muted, a: c });
}

const DRAW: Record<string, (t: number) => void | Promise<void>> = { hook: drawHook, question: drawQuestion, odds: drawOdds, race: drawRace, core: (t) => drawRank(t, "core"), headline: (t) => drawRank(t, "headline"), luck: drawLuck, verdict: drawVerdict, made: drawMade, code: drawCode, app: drawApp, end: drawEnd };
async function seek(t: number) {
  g.setTransform(DPR, 0, 0, DPR, 0, 0); g.globalAlpha = 1;
  const bg = g.createRadialGradient(960, 420, 100, 960, 540, 1200); bg.addColorStop(0, "#0c1424"); bg.addColorStop(1, C.bg); g.fillStyle = bg; g.fillRect(0, 0, W, H);
  const id = Object.keys(scenes).findLast((k) => t >= scenes[k].start) ?? "hook", s = scenes[id], end = s.start + s.dur;
  base = id === "end" ? 1 - ease((t - end + 0.8) / 0.8) : 1 - ease((t - end + 0.3) / 0.3);
  await DRAW[id](t);
}
const w = window as any;
w.FILM = { total: clock, scenes, poster: scenes.hook.start + scenes.hook.dur - 0.6 }; w.seek = seek;
Promise.all([document.fonts.load(`700 40px ${MONO}`), document.fonts.load(`500 40px ${SANS}`), mark.decode()]).then(() => {
  w.READY = true;
  const q = new URLSearchParams(location.search);
  if (q.has("render")) return;
  if (q.has("t")) return seek(+q.get("t")!);
  const from = +(q.get("from") ?? 0), t0 = performance.now(); const tick = () => { seek((from + (performance.now() - t0) / 1000) % clock); requestAnimationFrame(tick); }; tick();
});
