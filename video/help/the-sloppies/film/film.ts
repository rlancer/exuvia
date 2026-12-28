/**
 * The Sloppies 2026: a page that is a pure function of time. `seek(t)` puts everything where it belongs at second `t`.
 * The scenes are as long as their lines (audio/timings.json), moments sit on words (audio/marks.json), and the
 * hosts' mouths follow how loud they are (audio/levels.json, from sound.py).
 * The figures are the page's own, of 28 December 2026: check them there before rendering again.
 */
import awards from "../../../../examples/slopdex/views/this_year_in_slop/awards.json";
import script from "../script.json";
import * as art from "./art";
import { pig, terry, runner, INK, LIME, GOLD, PINK, ROSE, BLUSH, type Pose } from "./cast";
import { impostor, trophy } from "./page";
import { beam, birds, captions, ceiling, confetti, crowd, defs, frame, rnd, theatre, wave } from "./set";

const load = (name: string) => fetch(`../audio/${name}.json`).then((r) => (r.ok ? r.json() : {})).catch(() => ({}));
const [timings, marks, levels] = (await Promise.all(["timings", "marks", "levels"].map(load))) as [Record<string, { duration: number }>, Record<string, Record<string, number>>, Record<string, number[]>];

interface Line { id: string; who: string; text: string; say?: string; pad: number; lead?: number }
interface Beat { start: number; said: number; end: number; dur: number; line: Line }
const scenes: Record<string, Beat> = {};
let total = 0;
for (const s of script.segments as Line[]) {
  const lead = s.lead ?? script.lead, long = timings[s.id]?.duration ?? s.text.split(/\s+/).length / 2.55;
  scenes[s.id] = { start: total, said: total + lead, end: total + lead + long, dur: lead + long + s.pad, line: s };
  total += lead + long + s.pad;
}
const order = Object.values(scenes);
/** When a word is said. Stops the film when the line no longer has it. */
function word(id: string, phrase: string) {
  const { line, said } = scenes[id], text = line.say ?? line.text, i = text.indexOf(phrase);
  if (i < 0) throw new Error(`${id} no longer says "${phrase}"`);
  return said + (marks[id]?.[i] ?? (i / text.length) * (scenes[id].end - said));
}

const clamp = (x: number, a = 0, b = 1) => Math.min(b, Math.max(a, x));
const ease = (x: number) => { x = clamp(x); return x * x * (3 - 2 * x); };
const pop = (x: number) => { x = clamp(x); return x === 0 ? 0 : 1 + 2.2 * (x - 1) ** 3 + 1.2 * (x - 1) ** 2; };
const seg = (t: number, a: number, long: number) => ease((t - a) / long);
const mix = (a: number, b: number, k: number) => a + (b - a) * k;
const count = (n: number) => Math.round(n).toLocaleString("en-US");

const at = (x: number, y: number, s: number, what: string, r = 0) => `<g transform="translate(${x} ${y}) scale(${s}) rotate(${r})">${what}</g>`;
const fade = (o: number, what: string) => (o <= 0.004 ? "" : `<g opacity="${clamp(o)}">${what}</g>`);
const mid = 'text-anchor="middle"';
const big = (x: number, y: number, size: number, fill: string, s: string, more = mid) => `<text class="b" x="${x}" y="${y}" font-size="${size}" fill="${fill}" ${more}>${s}</text>`;
const lit = (x: number, y: number, size: number, fill: string, s: string, anchor = "middle") => big(x, y, size, fill, s, `text-anchor="${anchor}" stroke="${INK}" stroke-width="${size * 0.15}" stroke-linejoin="round" paint-order="stroke"`);
const plain = (x: number, y: number, size: number, fill: string, s: string, more = mid) => `<text class="h" x="${x}" y="${y}" font-size="${size}" fill="${fill}" font-weight="500" ${more}>${s}</text>`;
/** Something arriving with a bounce, at second `when`. */
const arrive = (t: number, when: number, x: number, y: number, what: string, r = 0) => { const k = pop((t - when) / 0.45); return k ? at(x, y, k, what, r) : ""; };
/** The camera: what is at x, y in the middle of the picture, `z` times larger. */
const cam = (x: number, y: number, z: number, what: string) => `<g transform="translate(960 540) scale(${z}) translate(${-x} ${-y})">${what}</g>`;
const L = 'stroke-linecap="round" stroke-linejoin="round"';

const microphone = `<g transform="translate(6 176) rotate(180)"><path d="M-9 0h18l-4 78h-10z" fill="#3a1531" stroke="${INK}" stroke-width="6"/><circle cy="94" r="25" fill="${GOLD}" stroke="${INK}" stroke-width="6"/><path d="M-22 88h44M-20 102h40" stroke="#b97900" stroke-width="4"/></g>`;
const envelope = (open = 0) => `<g transform="translate(6 190) rotate(150)"><path d="M-60-${40 + open * 60}h120v80h-120z" fill="${GOLD}" stroke="${INK}" stroke-width="6" opacity="${open ? 1 : 0}"/><rect x="-74" y="-48" width="148" height="96" rx="6" fill="#fff" stroke="${INK}" stroke-width="7"/>${open ? `<path d="M-74-44L0 14 74-44" fill="#ffe3ee" stroke="${INK}" stroke-width="7"/>` : `<path d="M-74-44L0 14 74-44" fill="none" stroke="${INK}" stroke-width="7"/><circle cy="12" r="17" fill="${GOLD}" stroke="${INK}" stroke-width="5"/>`}</g>`;

/** Who is speaking at t, and how wide the mouth is. */
function mouth(who: string, t: number) {
  const b = order.find((o) => t >= o.said && t < o.end);
  if (!b || b.line.who !== who) return 0;
  const l = levels[b.line.id];
  if (!l) return 0.5 + 0.5 * wave(t, 0.23);
  const f = (t - b.said) * 30, i = Math.floor(f);
  return clamp(mix(l[i] ?? 0, l[i + 1] ?? 0, f - i));
}
const speaker = (t: number) => (order.find((o) => t < o.start + o.dur) ?? order.at(-1)!).line.who;
const blink = (t: number, k: number) => { const p = (t + k) % 3.7; return p < 0.16 ? 1 - Math.abs(p - 0.08) / 0.08 : 0; };

function Pig(t: number, x: number, y: number, s: number, p: Pose = {}) {
  const m = mouth("pig", t), lids = p.lids ?? 0.5;
  return at(x, y + wave(t, 3.2) * 2, s, pig({ look: speaker(t) === "terry" ? 0.75 : 0, tilt: wave(t, 5.3) * 1.1, ...p, mouth: p.mouth ?? m, lids: Math.max(lids, blink(t, 1) * 0.98), left: (p.left ?? 8) + m * 3, right: (p.right ?? 8) + m * 5 }));
}
function Terry(t: number, x: number, y: number, s: number, p: Pose = {}) {
  const m = mouth("terry", t), lids = p.lids ?? 0;
  return at(x, y - Math.abs(wave(t, 0.91)) * (3 + 9 * m), s, terry({ look: speaker(t) === "pig" ? -0.6 : 0, ...p, tilt: (p.tilt ?? 0) + wave(t, 1.82) * (1 + 3 * m), mouth: p.mouth ?? m, lids: blink(t, 2.2) > 0.5 && lids >= 0 ? 1 : lids, left: (p.left ?? 10) + m * 14 * wave(t, 0.7), right: (p.right ?? 24) + m * 10 * wave(t, 0.83) }));
}
const pool = (x: number, s = 1) => `<ellipse cx="${x}" cy="866" rx="${250 * s}" ry="34" fill="url(#pool)"/>`;
const note = (s: string, fill = "#d9a9c3") => `<rect y="1026" width="1920" height="54" fill="#1c0617" opacity=".82"/>${plain(960, 1062, 25, fill, s)}`;

const award = (repo: string) => { const all = [awards.top, ...awards.categories.flatMap((c) => [c.winner, ...c.runners])]; const a = all.find((w) => w.repo === repo); if (!a) throw new Error(`${repo} is not in awards.json`); return a; };
for (const w of ["dopeytree/birdsong", "wilbowes/EchoMuse", "andygmassey/telephone-and-conversation-transcriber", "TecnaGamer/BeamNG.Earth", "fzakaria/tabernetes"]) if (!awards.categories.some((c) => c.winner.repo === w)) throw new Error(`${w} is not a winner any more`);
if (awards.top.repo !== "cpaczek/skylight") throw new Error("the Diamond has changed");

/** The two in front of the curtain, wherever the camera is. */
function stage(t: number, more: { back?: string; front?: string; a?: Pose; b?: Pose; ax?: number; bx?: number; dim?: number; joy?: number; hats?: boolean; crowd?: boolean } = {}) {
  const { ax = 430, bx = 1490, a = {}, b = {} } = more, sway = wave(t, 9) * 26;
  return `${theatre(t, more.dim ?? 0)}${beam(330 + sway, ax, 250, 0.7)}${beam(1590 - sway, bx, 250, 0.7)}${more.back ?? ""}${pool(ax)}${pool(bx)}
    ${Pig(t, ax, 862, 0.93, { hat: more.hats, ...a })}${Terry(t, bx, 862, 0.93, { hat: more.hats, holds: microphone, ...b })}${more.front ?? ""}${more.crowd === false ? "" : crowd(t, more.joy ?? 0.12)}`;
}
/** Close on one of them. */
const close = (t: number, who: "pig" | "terry", more: Parameters<typeof stage>[1] = {}, push = 0, y = 330) => cam((who === "pig" ? (more.ax ?? 430) : (more.bx ?? 1490)) + (who === "pig" ? 90 : -90), y, 1.85 + push * 0.12, stage(t, { crowd: false, ...more }));

/** The award's name, and its three in the running, each on its own word. */
function nominees(t: number, id: string, title: string, about: string, list: [string, string, string, (t: number) => string][], from = scenes[id].start) {
  const cards = list.map(([phrase, name, why, draw], i) => {
    const when = word(id, phrase) - 0.12, x = 340 + i * 620;
    const now = i === list.length - 1 || t < word(id, list[i + 1][0]) - 0.12;
    const k = pop((t - when) / 0.5);
    if (t < when) return "";
    return `<g transform="translate(${x} ${mix(1500, 520, clamp(k, 0, 1.1))}) rotate(${(1 - clamp(k)) * 14 + (i - 1) * 1.2}) scale(${1 + (now ? 0.05 * seg(t, when, 0.4) : 0)})">
      <rect x="-262" y="-228" width="524" height="556" rx="14" fill="url(#gilt)" stroke="${INK}" stroke-width="8"/><rect x="-240" y="-204" width="480" height="360" fill="#000"/><g transform="translate(-240 -204)"><svg width="480" height="360" viewBox="0 0 480 360">${draw(t - when)}</svg></g><rect x="-240" y="-204" width="480" height="360" fill="none" stroke="${INK}" stroke-width="7"/>
      <rect x="-240" y="172" width="480" height="138" rx="6" fill="${INK}"/>${big(0, 222, name.length > 14 ? 34 : 42, GOLD, name)}${why.split("|").map((w, j) => plain(0, 258 + j * 32, 24, BLUSH, w)).join("")}</g>`;
  }).join("");
  const k = pop((t - from) / 0.5), go = seg(t, word(id, list[0][0]) - 0.55, 0.5);
  const host = go < 1 ? `${pool(960)}${Terry(t, 960, 862 + go * 900, 0.8, { left: 120, right: 30, lids: 0, holds: microphone })}` : "";
  return `${theatre(t, 0.35)}${beam(200, 340, 330, 0.5)}${beam(1720, 1580, 330, 0.5)}${at(960, 190, k, `${lit(0, 0, 92, "#fff", title)}${lit(0, 54, 34, LIME, about)}`)}${host}${cards}${crowd(t, 0.25)}`;
}

/** The moment the envelope opens: dark, then not. */
function reveal(t: number, id: string, phrase: string, draw: (t: number) => string, name: string, sub: string, w = 860, h = 560) {
  const when = word(id, phrase), k = pop((t - when) / 0.5), out = scenes[id].end;
  const dark = 0.62 * (1 - seg(t, when, 0.2));
  const x = 1190 - w / 2;
  const who = scenes[id].line.who, prior = { right: mix(8, 72, seg(t, scenes[id].start, 0.5)), holds: envelope(t > when ? 1 : 0), look: 0.8 };
  const host = who === "pig" ? Pig(t, 400, 862, 0.93, prior) : Terry(t, 400, 862, 0.93, { ...prior, lids: t > when ? -1 : 0 });
  const picture = `${frame(x, 172, w, h, draw(t))}<g transform="translate(1190 812)"><rect x="-380" y="-66" width="760" height="122" rx="12" fill="${INK}" stroke="url(#gilt)" stroke-width="7"/>${big(0, 6, 58, GOLD, name)}${plain(0, 40, 25, BLUSH, sub)}</g>`;
  return `${theatre(t, 0.12)}${beam(1500, 1190, 480, 0.6 * seg(t, when, 0.2))}${k ? `<g transform="translate(1190 480) scale(${k}) translate(-1190 -480)">${picture}</g>` : ""}
    <rect width="1920" height="1080" fill="#0d020a" opacity="${dark}"/>${t < when ? `<path d="M380-20L180 900h460L420-20z" fill="url(#beam)" opacity=".9"/>` : ""}${t < when ? at(1190, 560, 1 + 0.06 * wave(t, 0.36), lit(0, 0, 300, GOLD, "?")) : ""}${pool(400)}${host}${crowd(t, t > when ? 1 : 0)}${t > out - 0.5 ? confetti(t - when, 90) : ""}`;
}

const statuette = (x: number, y: number, h: number) => `<g transform="translate(${x} ${y}) scale(${h / 700}) translate(-180 -720)">${trophy}</g>`;
const cloth = (t: number) => `<path d="M-150 0q-14-130 10-250t20-190q-2-110 60-150t120 0q60 40 60 150-4 80 20 190T150 0q-38 22-75 0t-75 0-75 0-75 0z" fill="url(#velvet)" stroke="${INK}" stroke-width="8"/><path d="M-60-20q10-200-6-380M50-20q-16-200 0-400M0 0q6-120 0-220" stroke="#7d0f3d" stroke-width="7" fill="none" ${L}/><path d="M-150-6q36 18 75 0t75 0 75 0 75 0" fill="none" stroke="${GOLD}" stroke-width="10" stroke-dasharray="4 13" ${L}/><title>${t}</title>`;
/** AI-built and AI-heavy projects created each month, January 2025 to December 2026. */
const MONTHS = [84, 95, 140, 116, 108, 181, 179, 176, 149, 283, 266, 379, 724, 1050, 1331, 1010, 725, 740, 738, 672, 836, 1567, 1035, 432];

const bed = (t: number) => `<rect width="1920" height="1080" fill="#ffaccd"/><g opacity=".5">${Array.from({ length: 14 }, (_, i) => `<circle cx="${rnd(i, 61) * 1920}" cy="${rnd(i, 62) * 900}" r="${60 + rnd(i, 63) * 120}" fill="#ffc0d8"/>`).join("")}</g><title>${t}</title>`;
const jeep = (t: number) => at(0, 0, 1, art.car(t, `<g transform="translate(-60 -44) scale(.42)">${pig({ mouth: mouth("pig", t), lids: 0.5, look: 0.6 })}</g>`));

/** What is on the screen while each line is said. */
const SHOTS: Record<string, (t: number, b: Beat) => string> = {
  welcome(t) {
    const open = seg(t, 1.55, 1.5), name = 2.6, drape = (side: number) => Array.from({ length: 9 }, (_, i) => `<path d="M${960 + side * (i * 110 + open * 1050) - (side < 0 ? 112 : 0)}-10h112q${wave(t, 3, i) * 10} 500 0 900h-112z" fill="url(#velvet)" stroke="${INK}" stroke-width="5"/>`).join("");
    const title = `${arrive(t, name, 960, 330, lit(0, 0, 100, "#fff", "The"))}${arrive(t, name + 0.18, 960, 450, lit(0, 0, 116, GOLD, "Sloppies"))}${arrive(t, name + 0.36, 960, 540, lit(0, 0, 72, LIME, "2026"))}${fade(seg(t, name + 0.8, 0.5), plain(960, 600, 34, BLUSH, "Presented by exuvia"))}`;
    const s = stage(t, { back: title, joy: 0.9, a: { left: 8, right: 8 }, b: { left: mix(12, 150, seg(t, scenes.welcome.said - 0.3, 0.5)), lids: t > word("welcome", "Welcome") ? -1 : 0 }, ax: mix(-200, 430, seg(t, 2.7, 0.9)), bx: mix(2150, 1490, seg(t, 2.7, 0.9)) });
    return `${cam(960, 540, mix(1.12, 1, seg(t, 1.5, 3)), s)}${open < 1 ? `<g>${drape(-1)}${drape(1)}<circle cx="${960 + 420 * wave(t, 1.6)}" cy="520" r="210" fill="#fff2c8" opacity="${0.35 * (1 - open)}"/><rect y="872" width="1920" height="26" fill="url(#gilt)" stroke="${INK}" stroke-width="6"/><rect y="898" width="1920" height="182" fill="#3a0f2c"/>${crowd(t, 0.4)}</g>` : ""}${confetti(t - 2.6, t > 2.6 ? 70 : 0)}<rect width="1920" height="1080" fill="#000" opacity="${1 - seg(t, 0, 0.7)}"/>`;
  },
  tie(t) { return t < word("tie", "This") - 0.1 ? close(t, "pig", {}, seg(t, scenes.tie.start, 3)) : t < word("tie", "We") - 0.05 ? close(t, "terry", { b: { lids: 0, look: 0.2 } }) : cam(960, 480, 1.12, stage(t, { back: title26 })); },
  tonight(t) {
    const put = (p: string, x: number, y: number, n: string, s: string, c: string, r: number) => arrive(t, word("tonight", p) - 0.08, x, y, `${lit(0, 0, 170, c, n)}${lit(0, 66, 50, "#fff", s)}`, r);
    return cam(960, 540, 1.04, stage(t, { ax: 330, bx: 1590, joy: 0.6, b: { left: 140, lids: 0 }, back: `${put("Five", 690, 380, "5", "winners", GOLD, -5)}${put("One", 1160, 380, "1", "Diamond", "#9ff3ff", 4)}${put("countdown", 925, 650, "12:00", "and a countdown to midnight", LIME, -2)}` }));
  },
  shipped(t, b) {
    const so = word("shipped", "So we"), roll = mix(2250, 960, seg(t, so, 1.3));
    const words = t < so ? `${arrive(t, b.said, 960, 330, lit(0, 0, 62, "#fff", "They called it slop."))}${arrive(t, word("shipped", "It shipped"), 960, 470, lit(0, 0, 104, LIME, "It shipped."))}` : "";
    return cam(960, 520, mix(1.08, 1, seg(t, so, 1)), stage(t, { ax: 330, bx: 1620, back: words, a: { right: t > so ? 60 : 8 }, front: t > so ? `<g transform="translate(${roll} 852) rotate(${(1 - seg(t, so, 1.3)) * 4}) scale(.86)">${cloth(0)}<g fill="${INK}"><circle cx="-110" cy="16" r="15"/><circle cx="110" cy="16" r="15"/></g></g>${fade(seg(t, so + 1.3, 0.4), lit(960, 230, 44, GOLD, "Not until midnight"))}` : "" }));
  },
  born(t, b) {
    const grow = clamp((t - word("born", "In January")) / (word("born", "one thousand") + 0.4 - word("born", "In January")));
    const shown = grow * 24, x = (i: number) => 172 + i * 67;
    const bars = MONTHS.map((n, i) => { const k = pop((shown - i) / 1.4), h = (n / 1567) * 560 * k; return k ? `<rect x="${x(i)}" y="${900 - h}" width="52" height="${h}" rx="6" fill="${i < 12 ? "#ff9fc5" : "#ee4a90"}" stroke="${INK}" stroke-width="5"/>${at(x(i) + 24, 902 - h, 0.42, runner(0, 0, 1, t * 1.6 + i * 0.3))}` : ""; }).join("");
    const label = (i: number, s: string, when: number) => arrive(t, when, x(i) + 26, 900 - (MONTHS[i] / 1567) * 560 - 74, lit(0, 0, 52, i ? LIME : "#fff", s));
    const eat = seg(t, word("born", "Nobody") - 0.2, 0.6);
    return cam(mix(960, x(21), eat * 0.45), mix(540, 470, eat), 1 + eat * 0.35, `<rect x="-900" y="-600" width="3800" height="2300" fill="#24305e"/><path d="M1900 560h900v400h-900z" fill="#2f4a5e"/><circle cx="1560" cy="230" r="90" fill="#ffd98a"/><path d="M0 620q300-160 620-60t700-70 600 60v300H0z" fill="#2f4a5e"/><path d="M-900 896h3800v800H-900z" fill="#3f6b48"/><g stroke="#5d9160" stroke-width="7" ${L}>${Array.from({ length: 60 }, (_, i) => `<path d="M${i * 33} 900l${wave(t, 3, i) * 5}-${14 + rnd(i, 8) * 22}"/>`).join("")}</g>${bars}${label(0, "84", word("born", "eighty-four"))}${label(21, "1,567", word("born", "one thousand"))}
      ${plain(x(0) + 26, 950, 28, "#fff", "Jan 2025")}${plain(x(12) + 26, 950, 28, "#fff", "Jan 2026")}${plain(x(21) + 26, 950, 28, "#fff", "Oct")}`) + `${fade(1 - eat, `${lit(120, 130, 66, "#fff", "The population is growing", "start")}${plain(122, 182, 28, "#cfd6ff", "New AI-built and AI-heavy projects on GitHub, by the month they were created", "")}`)}<rect width="1920" height="1080" fill="#000" opacity="${0.9 * (1 - seg(t, b.start, 0.5))}"/>`;
  },
  eighth(t, b) {
    const n = 10860 * seg(t, b.said, 2.6), one = word("eighth", "one in eight") - 0.1;
    const herd = Array.from({ length: 8 }, (_, i) => arrive(t, word("eighth", "with an agent") + i * 0.16, 300 + i * 190, 770, runner(0, 0, 1.55, 0, i === 5 && t > one ? GOLD : PINK) + (i === 5 && t > one ? `<g transform="translate(6 -170)"><path d="M-22-34h44M0-34v68M-22 34h44" stroke="${INK}" stroke-width="22" ${L}/><path d="M-22-34h44M0-34v68M-22 34h44" stroke="${LIME}" stroke-width="11" ${L}/></g>` : ""))).join("");
    return `${bed(0)}${big(960, 330, 250, INK, count(n))}${plain(960, 410, 42, INK, "new projects in 2026 with an agent’s mark on at least half their recent commits")}${herd}<path d="M180 776h1560" stroke="${INK}" stroke-width="8" ${L}/>${arrive(t, one, 960, 930, lit(0, 0, 90, LIME, "1 in 8"))}${plain(960, 1030, 25, INK, "10,860 of 84,514 public projects created in 2026 with 50 stars or more (12.8%), counted on 28 December. In 2025 it was 4.2%.")}`;
  },
  mark(t) {
    const tired = word("mark", "The person") - 0.2, k = seg(t, tired, 0.6);
    const card = `<g transform="translate(${mix(960, 660, k)} ${mix(500, 380, k)})"><rect x="-430" y="-200" width="860" height="400" rx="22" fill="#fff" stroke="${INK}" stroke-width="9"/><circle cx="-350" cy="-120" r="34" fill="${PINK}" stroke="${INK}" stroke-width="6"/>${big(-290, -106, 40, INK, "Fix the thing", "")}<path d="M-390-60h780" stroke="#ffd3e4" stroke-width="5"/>${plain(-390, 0, 34, "#6d3f5f", "It is fixed now. Probably.", "")}<g transform="translate(0 ${mix(30, 0, seg(t, word("mark", "an agent") - 0.2, 0.3))})" opacity="${seg(t, word("mark", "an agent") - 0.2, 0.3)}"><rect x="-398" y="50" width="700" height="76" rx="12" fill="${LIME}"/>${plain(-376, 101, 36, INK, "Co-Authored-By: an agent", "")}</g></g>`;
    return `${bed(0)}${card}${k ? `<g transform="translate(${mix(2250, 1420, k)} 640) scale(1.75)">${art.person(t)}</g>` : ""}${Pig(t, 200, 1340, 0.95, { look: 0.9 })}`;
  },
  rules(t) {
    const line = (p: string, y: number, s: string, c: string) => arrive(t, word("rules", p) - 0.05, 1180, y, lit(0, 0, 76, c, s));
    return cam(960, 540, 1.02, stage(t, { bx: 2300, a: { right: 40, look: 0 }, back: `${line("chosen", 330, "Chosen by hand", "#fff")}${line("not tested", 470, "Not tested", ROSE)}${line("admired", 610, "Admired", LIME)}` }));
  },
  field: (t) => nominees(t, "field", "Field Notes", "Nature and science", [["Desktop Fly", "Desktop Fly", "A fly on your desktop, run by part|of a real fly’s brain map", art.fly], ["KiTherm", "KiTherm", "Where a circuit board will get hot,|before anybody makes it", art.thermal], ["Birdsong", "Birdsong", "The birds a listening station|has heard, as one plate", art.plate]]),
  birdsong: (t) => reveal(t, "birdsong", "Birdsong", birds, "Birdsong", "Field Notes: dopeytree/birdsong"),
  plate(t, b) { const k = seg(t, b.start, 1.4), w = seg(t, word("plate", "Whoever") - 0.3, 1.2); return cam(mix(1190, 1060, w), mix(452, 470, w), 1 + 0.42 * k + 0.35 * w, reveal(t, "birdsong", "Birdsong", birds, "Birdsong", "Field Notes: dopeytree/birdsong")); },
  billing(t, b) {
    return cam(960, 540, 1, `${theatre(t, 0.3)}${beam(960, 700, 400, 0.8)}<g transform="translate(1230 330) rotate(3) scale(${pop((t - b.start) / 0.4)})"><rect x="-470" y="-190" width="940" height="400" rx="22" fill="${INK}" stroke="url(#gilt)" stroke-width="16"/>${Array.from({ length: 26 }, (_, i) => `<circle cx="${-440 + (i % 13) * 73}" cy="${i < 13 ? -168 : 188}" r="11" fill="${(i + Math.floor(t * 6)) % 2 ? "#fff6d8" : GOLD}"/>`).join("")}${big(0, 70, 230, LIME, "TERRY")}${plain(0, 146, 32, BLUSH, "and a pig")}</g>${Terry(t, 470, 1000, 1.15, { right: 118, lids: -1 })}`);
  },
  absent(t) {
    const we = word("absent", "We have"), stand = `<path d="M960 862v-330" stroke="${INK}" stroke-width="16" ${L}/><path d="M960 862v-330" stroke="#8d6d83" stroke-width="7" ${L}/><ellipse cx="960" cy="862" rx="74" ry="13" fill="${INK}"/><g transform="translate(960 520) rotate(-20)"><circle r="30" fill="${GOLD}" stroke="${INK}" stroke-width="7"/><path d="M-26-8h52M-26 8h52" stroke="#b97900" stroke-width="4"/></g>`;
    return t < we - 0.1 ? cam(960, 560, 1.05, `${theatre(t, 0.55)}<path d="M930-20L740 900h440L990-20z" fill="url(#beam)"/>${pool(960)}${stand}${Pig(t, 330, 862, 0.93, { look: 0.9 })}${crowd(t, 0)}`) : close(t, "pig", { dim: 0.45, bx: 2400, a: { look: t > scenes.absent.end + 0.7 ? 0.9 : 0, lids: 0.5 } }, seg(t, we, 2));
  },
  body(t) { const said = word("body", "It Has a Body") - 0.05; return t < said ? close(t, "pig", {}, seg(t, scenes.body.start, 3)) : t < word("body", "I try") - 0.1 ? cam(960, 540, 1, `${theatre(t, 0.35)}${arrive(t, said, 960, 440, `${lit(0, 0, 150, "#fff", "It Has a Body")}${lit(0, 84, 48, LIME, "Hardware and gadgets")}`)}${crowd(t, 0.2)}`) : cam(960, 480, 1.22, stage(t, { ax: 640, bx: 1280, a: { look: 0, tilt: -3 }, b: { lids: 0, look: -1, left: 12, right: 12 } })); },
  hardware: (t) => nominees(t, "hardware", "It Has a Body", "Hardware and gadgets", [["Open Trail", "OpenTrailPaper", "A bike computer on electronic paper,|with maps that need no signal", art.trail], ["esp32sim", "esp32sim", "Real ESP32 firmware,|with no ESP32 in sight", art.ghostchip], ["Echo Muse", "EchoMuse", "A second life|for old Amazon Echoes", art.echo]]),
  echomuse: (t) => reveal(t, "echomuse", "Echo Muse", (u) => `<rect width="860" height="560" fill="#ffd98a"/><rect y="410" width="860" height="150" fill="#b9793f"/><g transform="translate(430 330)">${art.puck(u, clamp((u - word("echomuse", "Echo Muse")) / 0.9), 2)}</g>`, "EchoMuse", "It Has a Body: wilbowes/EchoMuse"),
  drawer(t, b) {
    const wake = word("drawer", "wakes") - 0.1, out = seg(t, b.said, 1.3), up = seg(t, wake - 1.6, 1.4), on = clamp((t - wake) / 0.8), end = seg(t, word("drawer", "Nothing") - 0.2, 0.7);
    const junk = `<g ${L}><path d="M420 800q80-110 190-30t170-40" fill="none" stroke="${INK}" stroke-width="20"/><path d="M420 800q80-110 190-30t170-40" fill="none" stroke="#fff" stroke-width="9"/><rect x="1280" y="700" width="90" height="170" rx="14" transform="rotate(-24 1325 785)" fill="#8a8592" stroke="${INK}" stroke-width="8"/><rect x="1298" y="722" width="54" height="54" transform="rotate(-24 1325 785)" fill="#c8d8b0" stroke="${INK}" stroke-width="5"/><circle cx="1470" cy="790" r="62" fill="#d8d0e8" stroke="${INK}" stroke-width="8"/><circle cx="1470" cy="790" r="16" fill="#8a5a3c" stroke="${INK}" stroke-width="5"/><path d="M560 850l60-140 26 10-54 140z" fill="${GOLD}" stroke="${INK}" stroke-width="7"/><rect x="700" y="790" width="130" height="60" rx="8" transform="rotate(9 760 820)" fill="#5a7ad0" stroke="${INK}" stroke-width="7"/></g>`;
    return cam(960, mix(540, 570, end), 1 + 0.12 * end, `<rect width="1920" height="1080" fill="#6d3f5f"/><g fill="#7d4c6e">${Array.from({ length: 12 }, (_, i) => `<rect x="${i * 160}" width="80" height="620"/>`).join("")}</g><circle cx="960" cy="560" r="620" fill="url(#halo)" opacity="${0.5 * on}"/>
      <rect x="220" y="620" width="1480" height="460" fill="#8a5a3c" stroke="${INK}" stroke-width="10"/><rect x="300" y="${mix(840, 660, out)}" width="1320" height="280" fill="#3a2230" stroke="${INK}" stroke-width="9"/>${out > 0.2 ? fade((out - 0.2) * 1.4, junk) : ""}
      <g transform="translate(960 ${mix(790, 520, up)}) rotate(${(1 - up) * -9})">${fade(out * 1.5, art.puck(t, on, 1.75))}</g><path d="M260 ${mix(700, 860, out)}h1400v240H260z" fill="#a8734a" stroke="${INK}" stroke-width="10"/><rect x="850" y="${mix(760, 930, out)}" width="220" height="38" rx="19" fill="${GOLD}" stroke="${INK}" stroke-width="8"/>`) + `${fade(seg(t, wake, 0.4), `${lit(960, 130, 70, GOLD, "EchoMuse")}${plain(960, 180, 28, BLUSH, "wilbowes/EchoMuse")}`)}`;
  },
  sleep(t) {
    const a = word("sleep", "sixty-four"), c = word("sleep", "nine hundred") - 0.5, n = Math.floor(970 * clamp((t - c) / 1.7)), was = Math.floor(64 * clamp((t - a + 0.2) / 0.7));
    const grid = (k: number, x0: number, y0: number, cols: number, size: number, fill: string) => { let s = ""; for (let i = 0; i < k; i++) s += `<rect x="${x0 + (i % cols) * size}" y="${y0 + Math.floor(i / cols) * size}" width="${size - 4}" height="${size - 4}" rx="3" fill="${wave(t, 1.4, rnd(i, 5) * 1.4) > 0.55 ? LIME : fill}"/>`; return s; };
    return `<rect width="1920" height="1080" fill="#2b0b22"/>${lit(100, 130, 70, "#fff", "It does not appear to sleep", "start")}${plain(102, 182, 30, "#d9a9c3", "Each square is a new project that made 1,000 commits or more in its first month", "")}
      ${was ? big(100, 330, 84, "#ff9fc5", `2025: ${was}`, "") : ""}${grid(was, 100, 370, 16, 26, "#ff9fc5")}${t > c ? `${big(700, 330, 84, "#ee4a90", `2026: ${n}`, "")}${grid(n, 700, 370, 43, 26, "#ee4a90")}` : ""}
      ${plain(100, 1040, 25, "#d9a9c3", "Projects created January to October of each year. Commits include merges and automation. This shows pace, not a proven effect of AI.", "")}`;
  },
  stampede(t, b) { return herd(t, b.start); },
  legs(t) { return herd(t, scenes.stampede.start, `<g transform="translate(${mix(-500, 960, seg(t, scenes.legs.start - 0.2, 1.1)) + wave(t, 2.1) * 26} ${960 + wave(t, 0.33) * 7}) rotate(${wave(t, 0.4) * 1.4}) scale(1.75)">${jeep(t)}</g>`); },
  someone(t, b) {
    const n = word("someone", "OpenHamClock") - 0.1;
    return `${lights(seg(t, b.start, 0.8))}${fade(seg(t, b.said, 0.8) * (1 - seg(t, n - 0.4, 0.4)), `${big(960, 520, 120, GOLD, "Made for Someone")}${plain(960, 600, 40, BLUSH, "Built to help a person, or a community")}`)}${fade(seg(t, n, 0.6), `<g transform="translate(720 220)"><rect x="-20" y="-20" width="520" height="400" rx="12" fill="url(#gilt)" stroke="${INK}" stroke-width="8"/><svg width="480" height="360" viewBox="0 0 480 360">${art.ham(t)}</svg></g>${big(960, 700, 62, GOLD, "OpenHamClock")}${plain(960, 756, 32, BLUSH, "Carries on for radio amateurs where the much-loved HamClock leaves off")}`)}`;
  },
  transcriber(t, b) { return `${lights(1)}${fade(seg(t, b.start, 0.8), telephone(t, -9))}${fade(seg(t, word("transcriber", "Telephone") - 0.1, 0.8), label)}`; },
  parent(t, b) { return cam(mix(960, 925, seg(t, b.start, 11)), mix(540, 440, seg(t, b.start, 11)), mix(1, 1.34, seg(t, b.start, 11)), `${lights(1)}${telephone(t, word("parent", "writes") - 0.2)}${fade(1 - seg(t, b.start + 1.5, 1), label)}`); },
  nojoke(t) { return `${lights(1)}<path d="M930-20L640 1080h640L990-20z" fill="url(#beam)" opacity=".8"/>${Pig(t, 960, 1060, 1.12, { look: 0, lids: 0.42 })}`; },
  condensation(t, b) {
    const drop = (k: number) => { const p = ((t - b.start + k) % 1.7) / 1.7; return `<path transform="translate(${k ? 52 : -46} ${-600 + p * 190}) scale(${1.6 * clamp(p * 5)})" d="M0-20q-20 24-15 36t15 12 15-12-15-36z" fill="#9ff3ff" stroke="${INK}" stroke-width="4" opacity="${1 - seg(p, 0.85, 0.15)}"/>`; };
    return `${lights(1)}<path d="M930-20L640 1080h640L990-20z" fill="url(#beam)" opacity=".8"/>${cam(960, 470, 1.35, `${Terry(t, 960, 1060, 1.12, { lids: 0, look: 0.4, left: 10, right: 10, tilt: 3 })}<g transform="translate(960 1060) scale(1.12)">${drop(0)}${drop(0.9)}</g>`)}`;
  },
  worlds: (t) => nominees(t, "worlds", "Whole Worlds", "Maps, planets and universes", [["G C D Atlas", "gcdatlas", "From here to the edge of the|universe, in text characters", art.ascii], ["World Orogen", "World Orogen", "Grows planets in a browser, from|their tectonic history up", art.orogen], ["Beam N G", "BeamNG.Earth", "The Earth at full size,|to drive across", art.roads]]),
  beamng: (t) => reveal(t, "beamng", "BeamNG", (u) => `<g transform="scale(1.792)">${art.roads(u)}</g>`, "BeamNG.Earth", "Whole Worlds: TecnaGamer/BeamNG.Earth"),
  fullsize: (t) => drive(t), howlong: (t) => drive(t), havegot: (t) => drive(t),
  games(t, b) {
    const fall = word("games", "seven hundred") - 0.4, burst = seg(t, b.said, 0.6), n = Math.floor(clamp((t - fall) / 1.4) * 190);
    const cart = (i: number) => `<g><path d="M-34-40h68v72h-12v10h-44v-10h-12z" fill="${[PINK, LIME, GOLD, "#7fc4e8", "#b79bf2"][i % 5]}" stroke="${INK}" stroke-width="6" ${L}/><rect x="-22" y="-28" width="44" height="32" fill="#fff" stroke="${INK}" stroke-width="4"/></g>`;
    const heap = Array.from({ length: n }, (_, i) => { const p = clamp((t - fall - (i / 190) * 1.4) / 0.6), x = 760 + (rnd(i, 11) + rnd(i, 12) - 1) * 880 + 260, y = 1010 - (i / 190) * 420 * (1 - Math.abs(x - 1020) / 1000); return at(x, mix(-60, y, p * p), 0.95, cart(i), rnd(i, 13) * 360 * p); }).join("");
    const shelf = Array.from({ length: 48 }, (_, i) => arrive(t, word("games", "forty-eight") - 0.3 + i * 0.012, 160 + (i % 8) * 64, 330 + Math.floor(i / 8) * 96, at(0, 0, 0.62, cart(i)))).join("");
    return `<rect width="1920" height="1080" fill="#5a4a9a"/><rect y="980" width="1920" height="100" fill="#3a2f6a"/>${lit(90, 120, 66, "#fff", "It has found the games cupboard", "start")}${plain(92, 172, 27, "#d8d0ff", "New projects that say they recompile or decompile something. Games, and other software too.", "")}
      <rect x="90" y="250" width="600" height="740" fill="#8a5a3c" stroke="${INK}" stroke-width="10"/><rect x="114" y="274" width="552" height="692" fill="#3a2230"/><g fill="#a8734a" stroke="${INK}" stroke-width="5">${[0, 1, 2, 3, 4, 5].map((i) => `<rect x="114" y="${366 + i * 96}" width="552" height="14"/>`).join("")}</g>${shelf}<g transform="translate(90 250) scale(${mix(1, 0.16, burst)} 1)"><rect width="300" height="740" fill="#a8734a" stroke="${INK}" stroke-width="9"/></g><g transform="translate(690 250) scale(${mix(-1, -0.16, burst)} 1)"><rect width="300" height="740" fill="#a8734a" stroke="${INK}" stroke-width="9"/></g>
      ${arrive(t, word("games", "forty-eight") - 0.1, 390, 238, lit(0, 0, 50, PINK, "2025: 48"))}${Terry(t, 1010, 1010, 0.8, { lids: n > 60 ? 1 : 0, left: n > 20 ? 150 : 20, right: n > 20 ? 150 : 20 })}${heap}${arrive(t, fall + 0.3, 1540, 330, lit(0, 0, 104, LIME, "2026: 778"))}`;
  },
  hard(t, b) {
    const bar = (y: number, name: string, a: number, c: number, p1: string, p2: string) => { const w1 = 112 * a * seg(t, word("hard", p1) - 0.2, 0.4), k = seg(t, p2 === "five" ? word("hard", "to five") : word("hard", "to four"), 0.6), w2 = 112 * mix(0, c, k); return `${big(420, y + 66, 110, INK, name, 'text-anchor="end"')}<rect x="470" y="${y - 20}" width="${w1}" height="46" rx="8" fill="#ff9fc5" stroke="${INK}" stroke-width="6"/><rect x="470" y="${y + 38}" width="${w2}" height="62" rx="8" fill="#ee4a90" stroke="${INK}" stroke-width="6"/>${w1 > 20 ? big(490 + w1, y + 20, 40, INK, `2025: ${a}%`, "") : ""}${k > 0.05 ? big(490 + w2, y + 90, 60, INK, `2026: ${Math.round(mix(a, c, k))}%`, "") : ""}`; };
    return `${bed(0)}${lit(100, 150, 70, "#fff", "It is learning the difficult ones", "start")}${plain(102, 204, 29, INK, "Main language of AI-built and AI-heavy projects, by the year they were created", "")}${bar(350, "C++", 2, 5, "two percent", "five")}${bar(620, "C", 1, 4, "one percent", "four")}${Terry(t, 1660, 1090, 0.95, { left: 130, lids: -1, holds: `<g transform="translate(8 214) rotate(180)"><rect x="-4" y="0" width="8" height="190" fill="${INK}"/></g>` })}<title>${b.start}</title>`;
  },
  proud(t) { return close(t, "pig", { a: { look: t > word("proud", "and a little") ? 0.9 : 0, lids: t > word("proud", "and a little") ? 0.3 : 0.5 } }, seg(t, scenes.proud.start, 2.5)); },
  door(t, b) {
    const fact = word("door", "More than") - 0.1, warn = word("door", "But if") - 0.1, snap = seg(t, word("door", "string") - 0.05, 0.25), n = Math.floor(37 * clamp((t - fact) / 1.6));
    const squares = Array.from({ length: 100 }, (_, i) => `<rect x="${(i % 10) * 46}" y="${Math.floor(i / 10) * 46}" width="40" height="40" rx="5" fill="${i < n ? "#8d83a3" : "#ffaccd"}" stroke="${INK}" stroke-width="4"/>`).join("");
    const wall = `<rect x="-900" y="-600" width="3800" height="2300" fill="#2a1f4a"/><g fill="#33275a">${Array.from({ length: 90 }, (_, i) => `<rect x="${(i % 15) * 200 + (Math.floor(i / 15) % 2) * 100 - 60}" y="${Math.floor(i / 15) * 150}" width="184" height="134" rx="6"/>`).join("")}</g><rect x="-900" y="900" width="3800" height="900" fill="#1a1230"/><path d="M700 900l-60 180h640l-60-180z" fill="#c4215f"/>`;
    const wolf = `<g transform="translate(${960 + wave(t, 2.4) * 8} 560) scale(1.32) rotate(${wave(t, 3.1) * 2}) translate(-210 -220)">${snap ? impostor.replace(/<path d="M84 206q60[^>]*>/, "") : impostor}</g>`;
    const body = `<path d="M700 1010q10-260 180-290h160q170 30 180 290z" fill="#3a3540" stroke="${INK}" stroke-width="9" ${L}/><path d="M880 730l80 180 80-180z" fill="#fff" stroke="${INK}" stroke-width="7" ${L}/>`;
    const rope = `<g ${L}><g fill="url(#gilt)" stroke="${INK}" stroke-width="7"><rect x="480" y="760" width="26" height="250"/><circle cx="493" cy="744" r="26"/><rect x="1414" y="760" width="26" height="250"/><circle cx="1427" cy="744" r="26"/></g><path d="M500 790q460 200 920 0" fill="none" stroke="${INK}" stroke-width="42"/><path d="M500 790q460 200 920 0" fill="none" stroke="#c4215f" stroke-width="28"/></g>`;
    const zoom = seg(t, warn, 0.8), away = seg(t, fact, 0.6) - zoom;
    return `${cam(mix(960, 1330, away) , mix(540, 600, zoom), 1 + 0.25 * zoom - 0.06 * away, `${wall}${lit(960, 150, 60, LIME, "THE SLOPPIES: GUESTS ONLY")}${body}${wolf}${rope}`)}${away > 0.01 ? `<g transform="translate(${mix(2100, 1290, away)} 230)"><rect x="-36" y="-40" width="528" height="680" rx="16" fill="#fff" stroke="${INK}" stroke-width="9"/>${squares}${big(228, 556, 82, INK, `${n}%`)}${plain(228, 606, 26, INK, "set off our malware screen")}</g>` : ""}${away > 0.5 ? note("2,625 of the 7,095 projects created in December with 50 stars or more. A flag is a suspicion, not proof. The true rate is unknown.") : ""}${Pig(t, 190 - Math.max(0, away) * 500, 1290, 0.95, { look: 0.9 })}<title>${b.start}</title>`;
  },
  could(t, b) { const w = word("could", "Because") - 0.05; return t < w ? cam(960, 520, 1.1, stage(t, { back: title26 })) : `${theatre(t, 0.35)}${arrive(t, w, 960, 440, `${lit(0, 0, 124, "#fff", "Because They Could")}${t > word("could", "Wonderful") ? lit(0, 84, 46, LIME, "Wonderful ideas that nobody asked for") : ""}`)}${crowd(t, 0.2)}<title>${b.start}</title>`; },
  nobody: (t) => nominees(t, "nobody", "Because They Could", "Wonderful ideas that nobody asked for", [["Holoburn", "Holoburn", "Burns 3D holograms|onto blank DVDs", art.disc], ["OSoniPodNano", "OSoniPodNano", "Android, webOS and TempleOS,|on an iPod nano", art.nano], ["Taber", "Tabernetes", "A Kubernetes cluster|made of browser tabs", art.tabsmall]]),
  tabernetes: (t) => reveal(t, "tabernetes", "Taber", (u) => `<g transform="scale(1.792) translate(0 -24)">${art.tabsmall(u)}</g>`, "Tabernetes", "Because They Could: fzakaria/tabernetes"),
  cluster(t, b) {
    const shut = word("cluster", "Close one") + 0.25, move = seg(t, shut + 0.4, 1.1), tones = ["#fff", "#ffe3ee", "#fff6d8", "#e6ffc0", "#d9ecff", "#eadcff"];
    const spots = Array.from({ length: 12 }, (_, i) => [70 + (i % 4) * 455, 200 + Math.floor(i / 4) * 282]);
    const [fx, fy] = spots[5], [tx, ty] = spots[6];
    return `<rect width="1920" height="1080" fill="#3a6ad8"/>${lit(960, 120, 70, GOLD, "Tabernetes")}${spots.map(([x, y], i) => art.tab(x, y, 410, t, i === 5 ? 1 : i === 6 && move === 1 ? 1.5 : 0.9, tones[i % 6], `node-${i + 1}`, pop((t - b.start - i * 0.07) / 0.35) * (i === 5 ? 1 - seg(t, shut, 0.35) : 1))).join("")}
      ${t > shut && move < 1 ? at(mix(fx, tx) + 205, 0, 1, "") + `<g transform="translate(${mix(fx, tx, move) + 205} ${mix(fy, ty, move) + 150 - Math.sin(move * Math.PI) * 170}) rotate(${move * 360})"><rect x="-44" y="-44" width="88" height="88" rx="14" fill="${LIME}" stroke="${INK}" stroke-width="8"/><path d="M-44-10h88M0-44v34" stroke="${INK}" stroke-width="6"/></g>` : ""}
      ${t < shut + 0.2 && t > shut - 1.1 ? `<path transform="translate(${mix(1200, fx + 182, seg(t, shut - 1.1, 0.8))} ${mix(1000, fy + 18, seg(t, shut - 1.1, 0.8))}) scale(1.7)" d="M0 0v40l10-9 7 17 8-4-7-16h13z" fill="#fff" stroke="${INK}" stroke-width="4" ${L}/>` : ""}`;
  },
  tabs(t, b) { const n = Math.floor(400 * clamp((t - b.start) / 1.6)); return `<rect width="1920" height="1080" fill="#3a6ad8"/>${Array.from({ length: Math.min(n, 400) }, (_, i) => `<g transform="translate(${(i % 25) * 78 - 14} ${Math.floor(i / 25) * 68 - 6}) rotate(${(rnd(i, 7) - 0.5) * 12})"><path d="M0 12q0-12 9-12h24q9 0 10 12h29v40H0z" fill="${["#fff", "#ffe3ee", "#fff6d8", "#e6ffc0", "#d9ecff"][i % 5]}" stroke="${INK}" stroke-width="3.500"/><rect x="6" y="18" width="60" height="28" fill="${INK}"/></g>`).join("")}${Terry(t, 960, 1210, 1.45, { left: 140, right: 140, lids: -1, holds: "" })}`; },
  datacentre(t) { return `${close(t, "pig", { bx: 2400 }, seg(t, scenes.datacentre.start, 2))}`; },
  midnight(t, b) { return cam(960, 540, 1, stage(t, { hats: t > b.start + 0.5, joy: 0.8, a: { left: t > word("midnight", "Trotters") ? 150 : 8, right: 8 }, b: { left: 150, right: t > word("midnight", "Everybody") ? 150 : 24, lids: 0, holds: "" }, back: `${clock(t)}` })); },
  ten: (t) => countdown(t), three: (t) => countdown(t),
  newyear: (t, b) => `${stage(t, { ax: 290, bx: 1640, hats: true, joy: 1.6, a: { left: 150, right: 20, lids: 0.35 }, b: { left: 155, right: 155, lids: -1, holds: "" }, back: `<circle cx="960" cy="420" r="700" fill="url(#halo)" opacity=".7"/>${arrive(t, b.start, 960, 560, lit(0, 0, 270, GOLD, "2027"), -3)}${arrive(t, b.said + 0.1, 960, 300, lit(0, 0, 76, "#fff", "Happy New Year!"), 2)}` })}${works(t, b.start)}${confetti(t - b.start + 3, 230)}<rect width="1920" height="1080" fill="#fff" opacity="${1 - seg(t, b.start, 0.5)}"/>`,
  diamond(t, b) {
    const k = word("diamond", "Skylight"), off = pop((t - k) / 0.55), gone = clamp((t - k) / 0.7);
    return cam(960, 540, mix(1, 1.05, seg(t, b.start, k - b.start)) + 0.03 * (1 - seg(t, k, 0.4)) * (t > k ? 1 : 0), `${theatre(t, 0.1)}<rect width="1920" height="1080" fill="#0d020a" opacity="${0.6 * (1 - gone)}"/>${beam(300, 620, 330, 0.9)}${beam(1000, 620, 330, 0.9)}<ellipse cx="620" cy="866" rx="380" ry="46" fill="url(#pool)"/>${statuette(620, 862, 690)}${gone < 1 ? `<g transform="translate(${620 + gone * 700} ${862 - gone * 900}) rotate(${gone * 60}) scale(1.13)">${cloth(1)}</g>` : ""}
      ${t < k ? `${lit(1300, 420, 64, "#fff", "The Diamond")}${lit(1300, 500, 64, "#9ff3ff", "of the Year")}` : `<g transform="translate(1330 440) scale(${off})">${lit(0, -110, 50, "#fff", "Diamond of the Year")}${lit(0, 30, 156, GOLD, "Skylight")}${plain(0, 96, 36, BLUSH, "cpaczek/skylight")}</g>`}${crowd(t, t > k ? 1.7 : 0.1)}${t > k ? works(t, k) + confetti(t - k + 2, 230) : ""}`);
  },
  skylight(t, b) {
    const k = seg(t, b.start, 2.2);
    return `${ceiling(t - b.start)}${iss(t, word("skylight", "space station") - 1.2)}${room(1)}${fade(seg(t, b.start + 1, 1), `${big(170, 905, 96, GOLD, "Skylight", "")}${plain(174, 952, 30, BLUSH, "Diamond of the Year: cpaczek/skylight", "")}`)}${k < 1 ? fade(1 - k, SHOTS.diamond(t, scenes.diamond)) : ""}`;
  },
  roof(t, b) {
    const up = seg(t, word("roof", "you look up") - 0.3, 2.4), lie = seg(t, b.start, 1.2);
    return `${cam(960, 540 - up * 30, 1 + up * 0.12, `${ceiling(t - scenes.skylight.start)}${iss(t, word("skylight", "space station") - 1.2)}`)}${fade(1 - up, room(1 + up * 0.5))}<g transform="translate(0 ${mix(420, 0, lie)})"><path d="M0 1080v-96q960-60 1920 0v96z" fill="#05030a"/>${at(620, 940, 0.8, `<g fill="#05030a"><circle r="138"/><path d="M-92-88q-34-74-4-86 32-6 62 50zM92-88q34-74 4-86-32-6-62 50z"/><ellipse cy="-62" rx="0" ry="0"/></g>`, -8)}${at(1290, 925, 0.8, `<rect x="-160" y="-128" width="320" height="262" rx="24" fill="#05030a"/><rect x="-130" y="-100" width="260" height="16" rx="8" fill="${LIME}" opacity="${0.35 + 0.15 * wave(t, 2)}"/>`, 6)}</g>`;
  },
  goodnight(t, b) {
    const nap = seg(t, word("goodnight", "Good night") + 0.2, 1);
    return `${desk(t, nap)}${fade(seg(t, b.said, 0.6), `${lit(960, 176, 58, GOLD, "13,016 projects in the Slopdex")}`)}${arrive(t, word("goodnight", "slop dot") - 0.1, 960, 270, lit(0, 0, 88, LIME, "slop.exuvia.run"))}${fade(1 - seg(t, b.start, 0.8), `<rect width="1920" height="1080" fill="#05030a"/>`)}`;
  },
  onemore(t, b) {
    const out = seg(t, b.end + 0.7, 0.6), k = b.end + 1.2, close = seg(t, total - 1.2, 1);
    const card = `<rect width="1920" height="1080" fill="#1c0617"/><circle cx="960" cy="430" r="700" fill="url(#halo)" opacity=".18"/>${arrive(t, k, 960, 330, lit(0, 0, 124, GOLD, "The Sloppies 2026"))}${fade(seg(t, k + 0.4, 0.5), `${plain(960, 412, 44, BLUSH, "Presented by exuvia")}${lit(960, 570, 92, LIME, "slop.exuvia.run")}`)}${fade(seg(t, k + 0.9, 0.5), `${plain(960, 700, 31, BLUSH, "The winners and all 13,016 projects are there. Chosen by hand, from what each project says and shows of itself.")}${plain(960, 748, 31, BLUSH, "The makers were not asked, and did not take part. All the projects are drawn by us.")}${plain(960, 850, 27, "#b98aa6", "Voices: synthetic, by ElevenLabs. Music: our own, and Auld Lang Syne (traditional), on the FluidR3 soundfont.")}${plain(960, 892, 27, "#b98aa6", "Written, drawn and scored in code by Claude, with exuvia")}`)}`;
    return `${out < 1 ? desk(t, 1) : ""}${fade(out, card)}<rect width="1920" height="1080" fill="#000" opacity="${close}"/>`;
  },
};

const title26 = `${lit(960, 350, 84, "#fff", "The")}${lit(960, 450, 104, GOLD, "Sloppies")}${lit(960, 530, 60, LIME, "2026")}`;
const lights = (o: number) => `<rect width="1920" height="1080" fill="#170713" opacity="${o}"/><circle cx="960" cy="470" r="900" fill="url(#halo)" opacity="${0.16 * o}"/>`;
const telephone = (t: number, from: number) => frame(370, 120, 1180, 640, captions(from < 0 ? 0 : clamp((t - from) * 15, 0, 200), t > scenes.parent.start && t < from ? (((t * 0.5) % 1) < 0.55 ? wave(t, 0.09) * 5 : 0) : 0));
const label = `${plain(960, 876, 40, BLUSH, "Made for Someone")}${big(960, 948, 54, GOLD, "Telephone and Conversation Transcriber")}${plain(960, 996, 27, "#d9a9c3", "andygmassey/telephone-and-conversation-transcriber")}`;
const room = (z: number) => `<g transform="translate(960 540) scale(${z}) translate(-960 -540)"><path d="M-900-600h3720v2280H-900zM120 90v900h1680V90z" fill="#1d0a18" fill-rule="evenodd"/><path d="M0 0l120 90M1920 0l-120 90M0 1080l120-90M1920 1080l-120-90" stroke="#3d1a33" stroke-width="5"/></g>`;
const iss = (t: number, from: number) => { const p = (t - from) / 13; return p < 0 || p > 1 ? "" : `<g transform="translate(${mix(560, 1880, p)} ${mix(790, 540, p)}) rotate(-11)"><g fill="#ffd98a" stroke="#05071a" stroke-width="2"><rect x="-62" y="-22" width="34" height="17"/><rect x="-62" y="5" width="34" height="17"/><rect x="28" y="-22" width="34" height="17"/><rect x="28" y="5" width="34" height="17"/></g><path d="M-62 0H62" stroke="#fff" stroke-width="6"/><rect x="-14" y="-10" width="28" height="20" rx="5" fill="#fff"/>${plain(0, 58, 23, "#cfd6ff", "Space station")}</g>`; };

/** Ten, and then a hundred and sixty. */
function herd(t: number, from: number, front = "") {
  const more = word("stampede", "A hundred") - 0.15, pack = (n: number, y: number, h: number, s: number, k: number, start: number) => Array.from({ length: n }, (_, i) => {
    const v = 380 + rnd(i, k + 2) * 130, run = (t - start) * v - 120 - rnd(i, k) * (n > 20 ? 2100 : 700);
    return { x: n > 20 && run > 0 ? run % 2160 - 120 : n > 20 ? run : ((run + 120) % 2160) - 120, y: y + rnd(i, k + 1) * h, i };
  }).filter((o) => o.x > -110).sort((a, b) => a.y - b.y).map((o) => runner(o.x, o.y, s, t * 2.6 + rnd(o.i, 9), o.i % 5 ? PINK : "#ffc0d8")).join("");
  const ten = word("stampede", "Ten") - 0.6;
  return `<rect width="1920" height="1080" fill="#ffaccd"/><rect y="150" width="1920" height="232" fill="#ffe3ee"/><rect y="500" width="1920" height="526" fill="#ffe3ee"/>
    ${big(80, 112, 62, INK, "A thousand stars in the first week", "")}${t > ten ? `${big(1840, 112, 62, INK, "2025: 10", 'text-anchor="end"')}${pack(10, 262, 98, 0.95, 21, ten - 1)}` : ""}${t > more ? `${big(1840, 466, 72, INK, "2026: 160", 'text-anchor="end"')}${pack(160, 590, 420, 0.95, 31, more - 1.2)}` : ""}${front}
    <rect y="1026" width="1920" height="54" fill="#ffaccd"/>${plain(80, 1062, 25, INK, "AI-built and AI-heavy projects by the year they were created, by calendar day 7, counting stars they still had on 28 December 2026.", "")}<title>${from}</title>`;
}
/** All the way round. */
function drive(t: number) {
  const a = scenes.fullsize.start, out = seg(t, word("fullsize", "At full size") - 0.2, 1.4), far = seg(t, scenes.havegot.said, 1.8), spin = (t - a) * 9;
  const R = 1500, hills = Array.from({ length: 46 }, (_, i) => { const h = 60 + rnd(i, 41) * 170; return `<g transform="rotate(${i * 7.83 - spin})"><path d="M-150-${R - 14}L-40-${R + h}l34 40 50-${20 + rnd(i, 42) * 50}L160-${R - 14}z" fill="${rnd(i, 43) > 0.5 ? "#7a8f62" : "#8f8a6e"}" stroke="${INK}" stroke-width="7" ${L}/>${h > 160 ? `<path d="M-62-${R + h * 0.8}L-40-${R + h}l18 21z" fill="#fff"/>` : ""}</g>`; }).join("");
  const trees = Array.from({ length: 80 }, (_, i) => `<g transform="rotate(${i * 4.5 - spin * 1.0 + 2}) translate(0 -${R - 30}) scale(${0.7 + rnd(i, 44) * 0.6})"><path d="M0 8v-26" stroke="${INK}" stroke-width="8"/><path d="M-22-14L0-74l22 60z" fill="#3f7a4a" stroke="${INK}" stroke-width="5" ${L}/></g>`).join("");
  const world = `<g><circle r="${R}" fill="#5f9e58" stroke="${INK}" stroke-width="10"/><circle r="${R - 46}" fill="none" stroke="#4a4550" stroke-width="56"/><circle r="${R - 46}" fill="none" stroke="#fff" stroke-width="5" stroke-dasharray="40 34" stroke-dashoffset="${spin * 26.18}"/><circle r="${R - 90}" fill="#6fb0dc"/>${[[-300, -900, 420], [500, -500, 380], [-500, 200, 460], [300, 700, 400]].map(([x, y, r]) => `<g transform="rotate(${-spin})"><path d="M${x - r} ${y}q${r * 0.3}-${r} ${r}-${r * 0.7}t${r * 0.8} ${r * 0.8}-${r * 0.9} ${r * 0.5}-${r * 0.9}-${r * 0.6}z" fill="#5f9e58"/></g>`).join("")}</g>`;
  const z = mix(mix(1.25, 0.8, out), 0.2, far);
  const both = art.car(t, `<g transform="translate(-86 -34) scale(.4)">${pig({ mouth: mouth("pig", t), look: 0.7, lids: 0.5 })}</g><g transform="translate(40 -34) scale(.36)">${terry({ mouth: mouth("terry", t), look: -0.4 })}</g>`);
  return `<rect width="1920" height="1080" fill="#8fd0f0"/>${Array.from({ length: 7 }, (_, i) => `<g transform="translate(${((i * 330 - t * 26 + 4000) % 2300) - 180} ${110 + rnd(i, 47) * 250}) scale(${0.7 + rnd(i, 48) * 0.6})" fill="#fff" opacity=".9"><circle r="46"/><circle cx="50" cy="10" r="36"/><circle cx="-50" cy="12" r="32"/></g>`).join("")}
    <g transform="translate(960 ${mix(850, 560, far)}) scale(${z})"><g transform="translate(0 ${mix(R - 20, 0, far)})">${hills}${world}${trees}<g transform="translate(0 -${R - 12}) rotate(${wave(t, 0.7) * 1.5}) scale(1.5)">${both}</g></g></g>
    ${fade(seg(t, a + 0.4, 0.6) * (1 - clamp(far * 6)), `${lit(960, 130, 76, GOLD, "BeamNG.Earth")}${lit(960, 182, 30, "#fff", "TecnaGamer/BeamNG.Earth")}`)}${fade(clamp(far * 3 - 1), lit(960, 130, 62, "#fff", "40,075 km, and no short cuts"))}`;
}
/** The gold ball, on its way down. */
const ball = (y: number, inside: string) => `<path d="M960-20V${y - 230}" stroke="${GOLD}" stroke-width="12"/><circle cx="960" cy="${y}" r="246" fill="url(#gilt)" stroke="${INK}" stroke-width="10"/><g stroke="#b97900" stroke-width="4" fill="none" opacity=".7">${[60, 130, 200].map((r) => `<ellipse cx="960" cy="${y}" rx="${r}" ry="242"/>`).join("")}${[-150, -75, 0, 75, 150].map((d) => `<path d="M${960 - Math.sqrt(242 ** 2 - d * d)} ${y + d}h${2 * Math.sqrt(242 ** 2 - d * d)}"/>`).join("")}</g>${inside}`;
const clock = (t: number) => { const k = scenes.midnight; return `<circle cx="960" cy="420" r="480" fill="url(#halo)" opacity=".5"/><g transform="translate(960 440)"><circle r="230" fill="#fff" stroke="url(#gilt)" stroke-width="26"/><circle r="244" fill="none" stroke="${INK}" stroke-width="7"/>${Array.from({ length: 12 }, (_, i) => `<path transform="rotate(${i * 30})" d="M0-206v${i % 3 ? 22 : 40}" stroke="${INK}" stroke-width="${i % 3 ? 8 : 14}" ${L}/>`).join("")}<path d="M0 0v-120" transform="rotate(${mix(-1.6, -0.1, seg(t, k.start, k.dur))})" stroke="${INK}" stroke-width="18" ${L}/><path d="M0 0v-176" transform="rotate(${mix(-20, -1, (t - k.start) / k.dur)})" stroke="${INK}" stroke-width="11" ${L}/><path d="M0 26v-206" transform="rotate(${Math.floor((t - k.start) * 2) * 30})" stroke="${ROSE}" stroke-width="6" ${L}/><circle r="15" fill="${ROSE}" stroke="${INK}" stroke-width="6"/></g>`; };
const TICKS: [string, string, number][] = [["ten", "Ten", 10], ["ten", "Nine", 9], ["ten", "Eight", 8], ["ten", "Seven", 7], ["ten", "Six", 6], ["ten", "Five", 5], ["ten", "Four", 4], ["three", "Three", 3], ["three", "Two", 2], ["three", "One", 1]];
function countdown(t: number) {
  const ticks = TICKS.map(([id, w, n]) => ({ n, when: word(id, w) - 0.05 })), now = ticks.filter((k) => t >= k.when).at(-1);
  const from = ticks[0].when, to = scenes.newyear.start, y = mix(-120, 440, clamp((t - from) / (to - from - 0.8)));
  const calm = t > scenes.three.start, k = now ? pop((t - now.when) / 0.3) : 0;
  const s = stage(t, { hats: true, joy: 1.1, dim: 0.15, a: { left: 10, right: calm ? 150 : 120, lids: 0.45 }, b: { left: 150, right: 150, lids: calm ? 0 : -1, holds: "" }, back: `<circle cx="960" cy="${y}" r="560" fill="url(#halo)" opacity=".55"/>${ball(y, "")}` });
  return `${cam(960, 540, 1 + 0.05 * (now ? Math.max(0, 1 - (t - now.when) / 0.4) : 0), s)}${now ? at(960, 640, mix(0.6, 1, k), lit(0, 0, 420, now.n < 4 ? LIME : "#fff", String(now.n))) : ""}${confetti(t, 26)}`;
}
/** Fireworks. */
const works = (t: number, from: number) => Array.from({ length: 9 }, (_, i) => {
  const p = (t - from - i * 0.42) / 1.3;
  if (p < 0 || p > 1) return "";
  const r = (1 - (1 - p) ** 3) * (170 + rnd(i, 52) * 130), c = [LIME, GOLD, "#fff", PINK, "#9ff3ff"][i % 5];
  return `<g transform="translate(${200 + rnd(i, 50) * 1520} ${130 + rnd(i, 51) * 330})" opacity="${1 - p * p}">${Array.from({ length: 18 }, (_, k) => `<path d="M0-${r * 0.72}V-${r}" transform="rotate(${k * 20 + i * 7})" stroke="${c}" stroke-width="9" ${L}/><circle cy="-${r * 0.45}" r="5" transform="rotate(${k * 20 + 10})" fill="${c}"/>`).join("")}</g>`;
}).join("");
/** After the party. */
function desk(t: number, nap: number) {
  const b = scenes.onemore, typed = "git push".slice(0, clamp(Math.floor((t - b.said - 0.3) * 7), 0, 8));
  const litter = Array.from({ length: 90 }, (_, i) => `<rect x="${rnd(i, 71) * 1920}" y="${800 + rnd(i, 72) * 66}" width="${10 + rnd(i, 73) * 12}" height="8" fill="${[GOLD, LIME, PINK, "#fff", ROSE][i % 5]}" transform="rotate(${rnd(i, 74) * 20 - 10} ${rnd(i, 71) * 1920} 830)"/>`).join("");
  const zs = [0, 1, 2].map((i) => { const p = ((t * 0.38 + i / 3) % 1); return big(760 + p * 130, 420 - p * 240, 34 + p * 50, BLUSH, "z", `opacity="${nap * Math.sin(p * Math.PI)}"`); }).join("");
  return `${theatre(t, 0.5)}${litter}<path d="M930-20L560 900h860L990-20z" fill="url(#beam)" opacity=".6"/>${pool(960, 2)}<g transform="translate(960 862) scale(.74) translate(-960 -862)">
    ${Pig(t, 620, 862, 0.93, { lids: mix(0.55, 1, nap), tilt: nap * 13 + wave(t, 3.5) * 1.5, look: 0, hat: true })}${Terry(t, 1230, 862, 0.93, { hat: true, left: -24 + 5 * wave(t, 0.21), right: -24 + 5 * wave(t, 0.27), lids: 0, look: 0, holds: "", tilt: 2 })}
    <g transform="translate(1230 700)"><rect x="-230" y="0" width="460" height="26" rx="6" fill="#a8734a" stroke="${INK}" stroke-width="8"/><path d="M-200 26v136M200 26v136" stroke="${INK}" stroke-width="16"/><rect x="-140" y="-30" width="280" height="32" rx="8" fill="#fff" stroke="${INK}" stroke-width="7"/><path d="M-116-14h232" stroke="${INK}" stroke-width="9" stroke-dasharray="1 17" ${L}/></g>${zs}
    ${t > b.start ? arrive(t, b.said, 1560, 330, `<path d="M-200-70h400q20 0 20 20v100q0 20-20 20H-120l-60 60v-60h-20q-20 0-20-20V-50q0-20 20-20z" fill="${INK}" stroke="${LIME}" stroke-width="6"/><text x="-180" y="20" font-family="monospace" font-weight="700" font-size="52" fill="${LIME}">$ ${typed}${wave(t, 0.8) > 0 ? "▍" : ""}</text>`) : ""}</g>${crowd(t, 0)}`;
}

/** Between two parts of the show, the giant cursor goes past. */
const WIPES = ["born", "rules", "body", "sleep", "worlds", "games", "door", "could", "midnight", "drawer", "mark"].map((id) => scenes[id].start);
function wipe(t: number) {
  const w = WIPES.find((s) => Math.abs(t - s) < 0.34);
  if (w === undefined) return "";
  const x = mix(-420, 2340, (t - w + 0.34) / 0.68);
  return `<g transform="translate(${x} 540) skewX(-8)"><rect x="-330" y="-620" width="660" height="1240" fill="${PINK}"/><rect x="-330" y="-620" width="60" height="1240" fill="${GOLD}"/><rect x="270" y="-620" width="60" height="1240" fill="${GOLD}"/><path d="M-120-420H120M0-420V420M-120 420H120" stroke="${INK}" stroke-width="130" stroke-linecap="square"/><path d="M-120-420H120M0-420V420M-120 420H120" stroke="${LIME}" stroke-width="86" stroke-linecap="square"/></g>`;
}

const root = document.getElementById("stage")!;
function film(t: number) {
  t = clamp(t, 0, total - 1e-4);
  const b = order.find((o) => t < o.start + o.dur)!;
  root.innerHTML = defs + SHOTS[b.line.id](t, b) + wipe(t);
}
for (const { line } of order) if (!SHOTS[line.id]) throw new Error(`nothing to show for ${line.id}`);
await Promise.all(["40px Bowlby", "500 40px Hanken"].map((f) => document.fonts.load(f)));
/** The picture people click on. */
const thumbnail = () => { root.innerHTML = defs + stage(1.2, { ax: 330, bx: 1590, hats: true, joy: 1, a: { left: 10, right: 128, lids: 0.45, mouth: 0, look: 0.5, tilt: -3 }, b: { left: 140, right: 150, lids: -1, mouth: 1, holds: "" }, back: `<circle cx="960" cy="460" r="700" fill="url(#halo)" opacity=".75"/>${ball(350, "")}`, front: `${lit(960, 590, 176, "#fff", "The")}${lit(960, 770, 200, GOLD, "Sloppies")}` }) + `<g transform="translate(960 962)">${lit(0, 0, 92, LIME, "THE YEAR IN SLOP")}</g>` + confetti(3, 120); };
Object.assign(window, { thumbnail, FILM: { total, scenes: Object.fromEntries(Object.entries(scenes).map(([k, b]) => [k, { start: b.start, dur: b.dur }])), poster: scenes.newyear.start + 2 }, seek: film, READY: true });
