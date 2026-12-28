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
/** The camera: what is at x, y in the middle of the picture, `z` times larger. Closer in, it can't look past the edge of the set. */
function cam(x: number, y: number, z: number, what: string) {
  if (z >= 1) [x, y] = [clamp(x, 960 / z, 1920 - 960 / z), clamp(y, 540 / z, 1080 - 540 / z)];
  return `<g transform="translate(960 540) scale(${z}) translate(${-x} ${-y})">${what}</g>`;
}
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
function stage(t: number, more: { back?: string; front?: string; a?: Pose; b?: Pose; ax?: number; bx?: number; dim?: number; joy?: number; hats?: boolean; crowd?: boolean; play?: boolean } = {}) {
  const { ax = 430, bx = 1490, a = {}, b = {} } = more, sway = wave(t, 9) * 26;
  return `${theatre(t, more.dim ?? 0)}${beam(330 + sway, ax, 250, 0.7)}${beam(1590 - sway, bx, 250, 0.7)}${more.back ?? ""}${pool(ax)}${pool(bx)}
    ${Pig(t, ax, 862, 0.93, { hat: more.hats, ...a })}${Terry(t, bx, 862, 0.93, { hat: more.hats, holds: microphone, ...b })}${more.front ?? ""}${more.crowd === false ? "" : crowd(t, Math.max(more.joy ?? 0.12, amused(t))) + pit(t, 1, more.play || (more.joy ?? 0) >= 0.6 ? 1 : 0)}`;
}
/** Close on one of them. */
const close = (t: number, who: "pig" | "terry", more: Parameters<typeof stage>[1] = {}, push = 0, y = 330) => cam((who === "pig" ? (more.ax ?? 430) : (more.bx ?? 1490)) + (who === "pig" ? 90 : -90), y, 1.85 + push * 0.12, stage(t, { crowd: false, ...more }));

/** The award's name, and the ones in the running, each when it is named. */
function nominees(t: number, title: string, about: string, from: number, list: Card[]) {
  const gap = 620, first = 960 - ((list.length - 1) * gap) / 2;
  const cards = list.map(([said, name, why, draw], i) => {
    const when = said - 0.12, k = pop((t - when) / 0.4), now = t < (list[i + 1]?.[0] ?? 1e9) - 0.12;
    if (t < when) return "";
    return `<g transform="translate(${first + i * gap} ${mix(1500, 520, clamp(k, 0, 1.1))}) rotate(${(1 - clamp(k)) * 14 + (i - (list.length - 1) / 2) * 1.6 + (now ? wave(t, 1.6) * 0.8 : 0)}) scale(${1 + (now ? 0.05 : 0)})">
      <rect x="-262" y="-228" width="524" height="556" rx="14" fill="url(#gilt)" stroke="${INK}" stroke-width="8"/><g transform="translate(-240 -204)"><svg width="480" height="360" viewBox="0 0 480 360">${draw(t - when)}</svg></g><rect x="-240" y="-204" width="480" height="360" fill="none" stroke="${INK}" stroke-width="7"/>
      <rect x="-240" y="172" width="480" height="138" rx="6" fill="${INK}"/>${big(0, 222, name.length > 14 ? 34 : 42, GOLD, name)}${why.split("|").map((w, j) => plain(0, 258 + j * 32, 24, BLUSH, w)).join("")}</g>`;
  }).join("");
  const k = pop((t - from) / 0.4), go = seg(t, list[0][0] - 0.45, 0.4);
  const host = go < 1 ? `${pool(960)}${Terry(t, 960, 862 + go * 900, 0.8, { left: 120, right: 30, lids: 0, holds: microphone })}` : "";
  return `${theatre(t, 0.35)}${beam(200, 340 + 60 * wave(t, 2), 330, 0.5)}${beam(1720, 1580 + 60 * wave(t, 2.3), 330, 0.5)}${at(960, 190, k, `${lit(0, 0, 92, "#fff", title)}${lit(0, 54, 34, LIME, about)}`)}${host}${cards}${crowd(t, 0.5)}${pit(t)}`;
}

/** The moment the envelope opens: dark, then not. */
function reveal(t: number, id: string, phrase: string, draw: (t: number) => string, name: string, sub: string, w = 860, h = 560, shut = 0) {
  const when = word(id, phrase), k = pop((t - when) / 0.5), out = scenes[id].end;
  const dark = 0.62 * (1 - seg(t, when, 0.2));
  const x = 1190 - w / 2;
  const who = scenes[id].line.who, prior = { right: mix(8, 72, seg(t, scenes[id].start, 0.5)), holds: shut ? "" : envelope(t > when ? 1 : 0), look: 0.8 };
  const host = who === "pig" ? Pig(t, 400, 862, 0.93, prior) : Terry(t, 400, 862, 0.93, { ...prior, lids: t > when ? -1 : 0 });
  const picture = `${frame(x, 172, w, h, draw(t))}<g transform="translate(1190 812)"><rect x="-380" y="-66" width="760" height="122" rx="12" fill="${INK}" stroke="url(#gilt)" stroke-width="7"/>${big(0, 6, 58, GOLD, name)}${plain(0, 40, 25, BLUSH, sub)}</g>`;
  return `${theatre(t, 0.12)}${beam(1500, 1190, 480, 0.6 * seg(t, when, 0.2))}${k ? `<g transform="translate(1190 480) scale(${k}) translate(-1190 -480)">${picture}</g>` : ""}
    <rect width="1920" height="1080" fill="#0d020a" opacity="${dark}"/>${t < when ? `<path d="M380-20L180 900h460L420-20z" fill="url(#beam)" opacity=".9"/>` : ""}${t > when ? prize(t, when + 0.35, 1746, 400) : ""}${t < when ? at(1190, 560, 1 + 0.06 * wave(t, 0.36), lit(0, 0, 300, GOLD, "?")) : ""}${pool(400)}${host}${crowd(t, t > when ? 1.5 : 0)}${pit(t, 1, t > when ? 1 : 0)}${t > when ? confetti(t - when + 1.5, 150) : ""}`;
}

const statuette = (x: number, y: number, h: number) => `<g transform="translate(${x} ${y}) scale(${h / 700}) translate(-180 -720)">${trophy}</g>`;
/** The statuette coming up through the floor beside a winner, with a glint. */
function prize(t: number, when: number, x: number, h: number, y = 862) {
  const k = pop((t - when) / 0.55);
  if (!k) return "";
  const g = ((t - when) % 2.4) / 0.5;
  return `<circle cx="${x}" cy="${y - h / 2}" r="${h * 0.75}" fill="url(#halo)" opacity="${0.5 * clamp(k)}"/><g transform="translate(${x} ${y}) scale(1 ${k})">${statuette(0, 0, h)}</g>${g < 1 ? glint(x + h * 0.1, y - h * 0.83, h * 0.16 * Math.sin(g * Math.PI), t) : ""}`;
}
const glint = (x: number, y: number, r: number, t: number) => `<path transform="translate(${x} ${y}) rotate(${t * 60}) scale(${r / 10})" d="M0-10Q1-1 10 0 1 1 0 10-1 1-10 0-1-1 0-10z" fill="#fff"/>`;
const cloth = (t: number) => `<path d="M-150 0q-14-130 10-250t20-190q-2-110 60-150t120 0q60 40 60 150-4 80 20 190T150 0q-38 22-75 0t-75 0-75 0-75 0z" fill="url(#velvet)" stroke="${INK}" stroke-width="8"/><path d="M-60-20q10-200-6-380M50-20q-16-200 0-400M0 0q6-120 0-220" stroke="#7d0f3d" stroke-width="7" fill="none" ${L}/><path d="M-150-6q36 18 75 0t75 0 75 0 75 0" fill="none" stroke="${GOLD}" stroke-width="10" stroke-dasharray="4 13" ${L}/><title>${t}</title>`;
/** AI-built and AI-heavy projects created each month, January 2025 to December 2026. */
const MONTHS = [84, 95, 140, 116, 108, 181, 179, 176, 149, 283, 266, 379, 724, 1050, 1331, 1010, 725, 740, 738, 672, 836, 1567, 1035, 432];

const bed = (t: number) => `<rect width="1920" height="1080" fill="#ffaccd"/><g opacity=".5">${Array.from({ length: 14 }, (_, i) => `<circle cx="${rnd(i, 61) * 1920}" cy="${rnd(i, 62) * 900}" r="${60 + rnd(i, 63) * 120}" fill="#ffc0d8"/>`).join("")}</g><title>${t}</title>`;
const jeep = (t: number) => at(0, 0, 1, art.car(t, `<g transform="translate(-60 -44) scale(.42)">${pig({ mouth: mouth("pig", t), lids: 0.5, look: 0.6 })}</g>`));

const OLD_born = (t: number, b: Beat) => {
    const grow = clamp((t - word("born", "In January")) / (word("born", "one thousand") + 0.4 - word("born", "In January")));
    const shown = grow * 24, x = (i: number) => 172 + i * 67;
    const bars = MONTHS.map((n, i) => { const k = pop((shown - i) / 1.4), h = (n / 1567) * 560 * k; return k ? `<rect x="${x(i)}" y="${900 - h}" width="52" height="${h}" rx="6" fill="${i < 12 ? "#ff9fc5" : "#ee4a90"}" stroke="${INK}" stroke-width="5"/>${at(x(i) + 24, 902 - h, 0.42, runner(0, 0, 1, t * 1.6 + i * 0.3))}` : ""; }).join("");
    const label = (i: number, s: string, when: number) => arrive(t, when, x(i) + 26, 900 - (MONTHS[i] / 1567) * 560 - 74, lit(0, 0, 52, i ? LIME : "#fff", s));
    const eat = seg(t, word("born", "They have") - 0.2, 0.6);
    return cam(mix(960, x(21), eat * 0.45), mix(540, 470, eat), 1 + eat * 0.35, `<rect x="-900" y="-600" width="3800" height="2300" fill="#24305e"/><path d="M1900 560h900v400h-900z" fill="#2f4a5e"/><circle cx="1560" cy="230" r="90" fill="#ffd98a"/><path d="M0 620q300-160 620-60t700-70 600 60v300H0z" fill="#2f4a5e"/><path d="M-900 896h3800v800H-900z" fill="#3f6b48"/><g stroke="#5d9160" stroke-width="7" ${L}>${Array.from({ length: 60 }, (_, i) => `<path d="M${i * 33} 900l${wave(t, 3, i) * 5}-${14 + rnd(i, 8) * 22}"/>`).join("")}</g>${bars}${label(0, "84", word("born", "eighty-four"))}${label(21, "1,567", word("born", "one thousand"))}
      ${plain(x(0) + 26, 950, 28, "#fff", "Jan 2025")}${plain(x(12) + 26, 950, 28, "#fff", "Jan 2026")}${plain(x(21) + 26, 950, 28, "#fff", "Oct")}`) + `${fade(1 - eat, `${lit(120, 130, 66, "#fff", "The population is growing", "start")}${plain(122, 182, 28, "#cfd6ff", "New AI-built and AI-heavy projects on GitHub, by the month they were created", "")}`)}<rect width="1920" height="1080" fill="#000" opacity="${0.9 * (1 - seg(t, b.start, 0.5))}"/>`;
  };
const mono = (x: number, y: number, size: number, fill: string, s: string) => `<text x="${x}" y="${y}" font-family="DejaVu Sans Mono, monospace" font-weight="700" font-size="${size}" fill="${fill}">${s}</text>`;
/** The camera takes a knock at `when`, for `long` seconds. */
function shake(t: number, when: number, long: number, by: number, what: string) {
  const k = clamp(1 - (t - when) / long) * (t >= when ? 1 : 0);
  return k ? cam(960 + by * k * wave(t, 0.071), 540 + by * k * wave(t, 0.053, 0.02), 1 + (by * k) / 420, what) : what;
}
const pointer = (x: number, y: number) => `<path transform="translate(${x} ${y}) scale(2.2)" d="M0 0v40l10-9 7 17 8-4-7-16h13z" fill="#fff" stroke="${INK}" stroke-width="4" ${L}/>`;
const umbrella = `<g transform="translate(6 200) rotate(-30)"><path d="M0-40v250" stroke="${INK}" stroke-width="16" ${L}/><path d="M-170 200q170 190 340 0-30-26-60 0-28-26-56 0-28-26-54 0-28-26-56 0-30-26-114 0z" fill="${ROSE}" stroke="${INK}" stroke-width="8" ${L}/></g>`;
/** Terry's eyes, leaking. */
function tears(t: number, x: number, y: number, s: number, hard = false) {
  const jet = (side: number) => Array.from({ length: hard ? 16 : 5 }, (_, i) => { const p = (t * (hard ? 1.5 : 0.7) + i / (hard ? 16 : 5)) % 1; return `<path transform="translate(${side * (48 + p * (hard ? 330 : 8))} ${-600 + (hard ? -210 * Math.sin(p * Math.PI) : 0) + p * p * (hard ? 420 : 210)}) scale(${1.3 - p * 0.5})" d="M0-20q-20 24-15 36t15 12 15-12-15-36z" fill="#9ff3ff" stroke="${INK}" stroke-width="4"/>`; }).join("");
  return at(x, y, s, jet(-1) + jet(1));
}
/** The band: pigs with brass, in the pit. `up` 1 plays, 0 has thought better of it. */
function pit(t: number, s = 1, up = 1, lit_ = false) {
  const tone = lit_ ? "#5c2347" : "#1c0617", n = 7;
  return Array.from({ length: n }, (_, i) => {
    const x = 960 + (i - 3) * 235 * (lit_ ? 1 : 1.12), beat = up * Math.max(0, wave(t, 0.36, i % 2 ? 0.18 : 0)) * 18, drum = i === 3;
    const horn = drum ? `<g transform="translate(0 40)"><path d="M-70 0h140v74h-140z" fill="${lit_ ? ROSE : tone}" stroke="${INK}" stroke-width="7"/><ellipse rx="70" ry="18" fill="${lit_ ? "#fff" : "#4a1339"}" stroke="${INK}" stroke-width="7"/><path d="M-30-70L${-14 + up * 10 * wave(t, 0.12)}-6M36-70L${18 + up * 10 * wave(t, 0.12, 0.06)}-6" stroke="#e2bd8c" stroke-width="9" ${L}/></g>`
      : `<g transform="translate(0 ${up ? -4 : 60}) rotate(${(i < 3 ? 1 : -1) * (up ? 16 + 6 * wave(t, 0.72, i * 0.1) : -34)})"><path d="M0 20V-120" stroke="${INK}" stroke-width="22" ${L}/><path d="M0 20V-120" stroke="${GOLD}" stroke-width="11" ${L}/><path d="M-10-112L-44-176h88L10-112z" fill="${GOLD}" stroke="${INK}" stroke-width="7" ${L}/><path d="M-20-20v-44q0-14 20-14M20-20v-44" fill="none" stroke="${GOLD}" stroke-width="8"/></g>`;
    const face = lit_ ? `<path d="M-46-44q-22-40-8-50 20-4 38 26zM46-44q22-40 8-50-20-4-38 26z" fill="${ROSE}" stroke="${INK}" stroke-width="6"/><circle r="66" fill="${PINK}" stroke="${INK}" stroke-width="7"/><g fill="#fff" stroke="${INK}" stroke-width="5"><circle cx="-24" cy="-14" r="15"/><circle cx="24" cy="-14" r="15"/></g><circle cx="${-24 - (up ? 0 : 7)}" cy="-12" r="6" fill="${INK}"/><circle cx="${24 - (up ? 0 : 7)}" cy="-12" r="6" fill="${INK}"/><ellipse cy="18" rx="24" ry="16" fill="${ROSE}" stroke="${INK}" stroke-width="5"/><path d="M-118 190q0-120 118-120t118 120z" fill="#241019" stroke="${INK}" stroke-width="7"/><path d="M-26 78l26 16 26-16v32l-26-16-26 16z" fill="#fff" stroke="${INK}" stroke-width="5"/>` : `<g fill="${tone}"><path d="M-46-44q-22-40-8-50 20-4 38 26zM46-44q22-40 8-50-20-4-38 26z"/><circle r="66"/><path d="M-118 170q0-118 118-118t118 118z"/></g>`;
    return `<g transform="translate(${x} ${(lit_ ? 800 : 1050) - beat}) scale(${lit_ ? s * 0.62 : 0.8})">${lit_ ? face + (drum ? `<g transform="translate(0 90)">${horn}</g>` : `<g transform="translate(0 70)">${horn}</g>`) : horn + face}</g>`;
  }).join("");
}
/** How amused the room is at t. */
const FUNNY = ["food", "long", "shipped", "mark", "timer", "bug", "legs", "bigger", "nobody2", "weekend", "limit", "havefans", "puddle", "sign", "meeting", "kiro", "moo", "install", "deposit"];
const amused = (t: number) => Math.max(0, ...FUNNY.map((id) => { const p = t - scenes[id].end; return p > 0 && p < 1.5 ? 1.5 - p * 0.7 : 0; }));

/** Seven. Six. */
function six(t: number) {
  const wrong = word("seven", "SEVEN") - 0.05, no = scenes.six.said, yes = word("right1", "SIX") - 0.05, flash = t > no && t < yes;
  const sign = arrive(t, wrong, 960, 520, `<g transform="scale(${1 + 0.05 * wave(t, 0.4)})">${t > yes ? lit(0, 0, 420, LIME, "6") : lit(0, 0, 420, GOLD, "7")}${flash ? `<path d="M-170-330L170 40M170-330L-170 40" stroke="#d3202f" stroke-width="40" ${L}/>` : ""}${lit(0, 110, 84, "#fff", "WINNERS!")}</g>`, t > yes ? 4 : -4);
  const s = stage(t, { ax: 330, bx: 1590, joy: 0.7, back: sign, a: { look: t > scenes.six.start && t < scenes.right1.start ? 0 : 0.8, tilt: 0 }, b: { left: 150, right: 30, lids: t > scenes.right1.start ? -1 : 0 } });
  return t > scenes.six.start && t < scenes.right1.start ? cam(420, 400, 1.7, s) : shake(t, yes, 0.4, 8, shake(t, wrong, 0.4, 8, s));
}
/** The methodology, and the hook. */
function played(t: number) {
  const b = scenes.rules, cue = b.end - 1.35, hook = scenes.timer.start + 0.25, out = clamp((t - hook - 0.5) / 0.8), long = seg(t, b.said, 8);
  const line = (p: string, y: number, s: string, c: string) => arrive(t, word("rules", p) - 0.05, 1230, y, lit(0, 0, 72, c, s));
  const x = 520 - 1100 * out * out, paper = `<g transform="translate(6 190) rotate(66)"><rect x="-62" y="-14" width="124" height="${130 + 640 * long}" fill="#fff" stroke="${INK}" stroke-width="6"/>${Array.from({ length: 28 }, (_, i) => (i * 26 < 90 + 640 * long ? `<path d="M-44 ${12 + i * 26}h${88 - (i % 4) * 16}" stroke="#b9aab4" stroke-width="7"/>` : "")).join("")}</g>`;
  const cane = t > hook ? `<g transform="translate(${mix(-700, -100, seg(t, hook, 0.45)) - 1100 * out * out} 500)"><path d="M-900 0H560q90 0 90-80t-80-80-76 60" fill="none" stroke="${INK}" stroke-width="46" ${L}/><path d="M-900 0H560q90 0 90-80t-80-80-76 60" fill="none" stroke="#c99a63" stroke-width="28" ${L}/></g>` : "";
  const s = stage(t, { ax: x, bx: mix(2300, 1500, seg(t, scenes.timer.start - 0.3, 0.4)), joy: t > cue ? 1 : 0.05, a: { right: 66, left: 8, holds: paper, look: t > cue ? 0.7 : 0, lids: t > cue ? 0.15 : 0.5, tilt: out * -20 }, b: { left: 140, right: 140, holds: "", lids: -1 }, back: t < cue ? `${line("chosen", 330, "Chosen by hand", "#fff")}${line("shows of", 460, "By what they show", LIME)}${line("page forty", 590, "Page 40 of 312", GOLD)}` : "", front: cane, play: t > cue });
  return t > scenes.playoff.start && t < scenes.timer.start - 0.05 ? cam(x + 60, 330, 1.8, s) : s;
}
type Card = [when: number, name: string, why: string, draw: (t: number) => string];
const field = (t: number) => nominees(t, "Field Notes", "Nature and science", scenes.flyline.start, [[word("flyline", "Desktop"), "Desktop Fly", "A fly on your desktop, run by part|of a real fly’s brain map", art.fly], [word("kitherm", "KiTherm"), "KiTherm", "Where a circuit board will get hot,|before anybody makes it", art.thermal], [word("birdnom", "Birdsong"), "Birdsong", "The birds a listening station|has heard, as one plate", art.plate]]);
const body = (t: number) => nominees(t, "It Has a Body", "Hardware and gadgets", scenes.hardware.start, [[word("hardware", "Open Trail"), "OpenTrailPaper", "A bike computer on electronic paper,|with maps that need no signal", art.trail], [word("hardware", "ESP32 sim"), "esp32sim", "Real ESP32 firmware,|with no ESP32 in sight", art.ghostchip]]);
const planets = (t: number) => nominees(t, "Whole Worlds", "Maps, planets and universes", scenes.worlds.start, [[word("worlds", "G C D"), "gcdatlas", "From here to the edge of the|universe, in text characters", art.ascii], [word("worlds", "World Orogen"), "World Orogen", "Grows planets in a browser, from|their tectonic history up", art.orogen], [word("worlds", "Beam N G"), "BeamNG.Earth", "The Earth at full size,|to drive across", art.roads]]);
const because = (t: number) => nominees(t, "Because They Could", "Wonderful ideas that nobody asked for", scenes.could.start, [[word("could", "Holoburn"), "Holoburn", "Burns 3D holograms|onto blank DVDs", art.disc], [word("could", "OS on"), "OSoniPodNano", "Android, webOS and TempleOS,|on an iPod nano", art.nano]]);
/** Terry, with an envelope. */
const opening = (t: number) => `${theatre(t, 0.5)}<path d="M930-20L640 900h640L990-20z" fill="url(#beam)" opacity=".9"/>${pool(960)}${Terry(t, 960, 862, 0.98, { right: 62, left: 20, holds: envelope(t > scenes.birdnom.end - 0.25 ? 1 : 0), look: 0.6, lids: 0 })}${crowd(t, 0)}`;
const wall400 = (n: number) => Array.from({ length: n }, (_, i) => `<g transform="translate(${(i % 25) * 78 - 14} ${Math.floor(i / 25) * 68 - 6}) rotate(${(rnd(i, 7) - 0.5) * 12})"><path d="M0 12q0-12 9-12h24q9 0 10 12h29v40H0z" fill="${["#fff", "#ffe3ee", "#fff6d8", "#e6ffc0", "#d9ecff"][i % 5]}" stroke="${INK}" stroke-width="3.500"/><rect x="6" y="18" width="60" height="28" fill="${INK}"/></g>`).join("");
/** What we have lost: grey, with candles. */
function mourn(t: number, what: string) {
  const candle = (x: number, h: number, k: number) => `<g transform="translate(${x} 1080)"><rect x="-20" y="${-h}" width="40" height="${h}" fill="#e9dfe6" stroke="${INK}" stroke-width="6"/><path d="M0 ${-h}v-16" stroke="${INK}" stroke-width="5"/><ellipse cx="${3 * wave(t, 0.7, k)}" cy="${-h - 40}" rx="11" ry="${24 + 4 * wave(t, 0.31, k)}" fill="#fff6d8"/><circle cy="${-h - 40}" r="110" fill="url(#halo)" opacity=".5"/></g>`;
  return `<rect width="1920" height="1080" fill="#1d191c"/><circle cx="960" cy="440" r="820" fill="url(#halo)" opacity=".1"/>${what}${[110, 210, 330, 1590, 1710, 1810].map((x, i) => candle(x, [230, 150, 90, 100, 170, 240][i], i * 0.17)).join("")}`;
}
const lost = (t: number, id: string, name: string, sub: string, draw: string) => mourn(t, fade(seg(t, scenes[id].start, 0.35), `${cam(960, 540, 1 + 0.05 * seg(t, scenes[id].start, 4), `<g transform="translate(960 400)"><ellipse rx="310" ry="290" fill="#6b626a" stroke="#cfc4cc" stroke-width="22"/><ellipse rx="310" ry="290" fill="none" stroke="${INK}" stroke-width="6"/>${draw}</g>${big(960, 800, 76, "#f3eef2", name)}${plain(960, 862, 38, "#a89aa4", sub)}`)}`));
/** Five agents and an agenda. */
function council(t: number) {
  const b = scenes.five, tones = ["#ff9fc5", "#c6ff4a", "#7fc4e8", "#ffc933", "#b79bf2"], lines = ["Tabs.", "Spaces.", "Rewrite it.", "In Rust?", "+1"], heavy = t > scenes.meeting.start;
  const robot = (i: number) => {
    const x = 330 + i * 315, y = 620 + 8 * wave(t, 0.7, i * 0.2), chat = Math.floor(t * 2.6 + i * 1.7) % 3 === 0;
    return `<g transform="translate(${x} ${y})"><path d="M-90 220v-110q0-66 50-66h80q50 0 50 66v110z" fill="#3a3540" stroke="${INK}" stroke-width="8"/><path d="M0-96v-34" stroke="${INK}" stroke-width="9"/><circle cy="-138" r="13" fill="${tones[i]}" stroke="${INK}" stroke-width="6"/><rect x="-84" y="-96" width="168" height="150" rx="${20 + i * 9}" fill="${tones[i]}" stroke="${INK}" stroke-width="9"/><rect x="-60" y="-66" width="120" height="86" rx="14" fill="${INK}"/><g fill="${tones[i]}"><rect x="-38" y="-48" width="16" height="26"/><rect x="22" y="-48" width="16" height="26"/><rect x="-26" y="-6" width="52" height="${chat ? 18 : 6}"/></g></g>${chat || heavy ? at(x + 10, y - 215 - (i % 2) * 74, 1, `<path d="M-108-42h216q18 0 18 18v44q0 18-18 18H16L0 62l-16-24h-92q-18 0-18-18v-44q0-18 18-18z" fill="#fff" stroke="${INK}" stroke-width="7" ${L}/>${big(0, 12, 36, INK, lines[(i + Math.floor(t / 1.3)) % 5])}`) : ""}`;
  };
  return shake(t, word("five", "FIVE") - 0.05, 0.4, 9, `<rect x="-60" y="-60" width="2040" height="1200" fill="#4a5a7a"/><rect x="560" y="60" width="800" height="150" rx="10" fill="#fff" stroke="${INK}" stroke-width="8"/>${big(960, 122, 46, INK, heavy ? "AGENDA" : "5 agents, 1 project")}${plain(960, 176, 32, "#6d3f5f", heavy ? "1. Who is taking notes?" : "The most we found")}${[0, 1, 2, 3, 4].map(robot).join("")}<path d="M40 800h1840l80 340H-40z" fill="#a8734a" stroke="${INK}" stroke-width="10"/><path d="M40 800h1840v30H40z" fill="#c99a63" stroke="${INK}" stroke-width="8"/>${heavy ? Pig(t, 960, 1530, 1.1, { look: 0, lids: 0.62 }) : Terry(t, 960, 1520, 1.05, { left: 140, right: 140, holds: "", lids: 0 })}<title>${b.start}</title>`);
}
/** The gentleman at the door. */
function gate(t: number) {
  const fact = word("door", "More than") - 0.1, done = scenes.door.end + 0.05, no = scenes.install.said - 0.05, moo = word("moo", "moo") - 0.05, snap = t > no, n = Math.floor(37 * clamp((t - fact) / 1.6));
  const squares = Array.from({ length: 100 }, (_, i) => `<rect x="${(i % 10) * 46}" y="${Math.floor(i / 10) * 46}" width="40" height="40" rx="5" fill="${i < n ? "#8d83a3" : "#ffaccd"}" stroke="${INK}" stroke-width="4"/>`).join("");
  const wall = `<rect x="-900" y="-600" width="3800" height="2300" fill="#2a1f4a"/><g fill="#33275a">${Array.from({ length: 90 }, (_, i) => `<rect x="${(i % 15) * 200 + (Math.floor(i / 15) % 2) * 100 - 60}" y="${Math.floor(i / 15) * 150}" width="184" height="134" rx="6"/>`).join("")}</g><rect x="-900" y="900" width="3800" height="900" fill="#1a1230"/><path d="M700 900l-60 180h640l-60-180z" fill="#c4215f"/>`;
  const nose = /<path d="M84 206q60[^>]*>/, snout = /<ellipse cx="210" cy="244"[^>]*>\s*<ellipse[^>]*>\s*<ellipse[^>]*>/;
  const face = snap ? impostor.replace(nose, "").replace(snout, `<ellipse cx="210" cy="226" rx="30" ry="20" fill="${INK}"/>`) : impostor;
  const off = clamp((t - no) / 0.9), drop = snap && off < 1 ? `<g transform="translate(${960 + off * 420} ${590 - Math.sin(off * Math.PI) * 330 + off * 400}) rotate(${off * 500})"><ellipse rx="66" ry="47" fill="${ROSE}" stroke="${INK}" stroke-width="9"/><ellipse cx="-22" rx="9" ry="15" fill="${INK}"/><ellipse cx="22" rx="9" ry="15" fill="${INK}"/><path d="M-66 0q-90 40-150-20M66 0q90 40 150-20" fill="none" stroke="${INK}" stroke-width="6"/></g>` : "";
  const wolf = `<g transform="translate(${960 + wave(t, 2.4) * 8} ${560 + (t > moo && t < moo + 0.5 ? 10 : 0)}) scale(1.32) rotate(${wave(t, 3.1) * 2}) translate(-210 -220)">${face}</g>`;
  const suit = `<path d="M700 1010q10-260 180-290h160q170 30 180 290z" fill="#3a3540" stroke="${INK}" stroke-width="9" ${L}/><path d="M880 730l80 180 80-180z" fill="#fff" stroke="${INK}" stroke-width="7" ${L}/>`;
  const rope = `<g ${L}><g fill="url(#gilt)" stroke="${INK}" stroke-width="7"><rect x="480" y="760" width="26" height="250"/><circle cx="493" cy="744" r="26"/><rect x="1414" y="760" width="26" height="250"/><circle cx="1427" cy="744" r="26"/></g><path d="M500 790q460 200 920 0" fill="none" stroke="${INK}" stroke-width="42"/><path d="M500 790q460 200 920 0" fill="none" stroke="#c4215f" stroke-width="28"/></g>`;
  const away = seg(t, fact, 0.5) * (1 - seg(t, done, 0.3)), here = seg(t, done, 0.3);
  const says = t > scenes.moo.start - 0.1 && t < scenes.install.start ? arrive(t, scenes.moo.start, 1420, 330, `<path d="M-180-90h360q24 0 24 24v120q0 24-24 24h-240l-110 74 24-74h-34q-24 0-24-24v-120q0-24 24-24z" fill="#fff" stroke="${INK}" stroke-width="9" ${L}/>${big(0, 30, 96, INK, "Moo.")}`, 3) : "";
  const stamp = snap ? `<g transform="translate(960 880) rotate(-6) scale(${mix(2.4, 1, clamp((t - no) / 0.15))})"><rect x="-520" y="-90" width="1040" height="170" rx="18" fill="#d3202f" stroke="${INK}" stroke-width="12"/>${big(0, 32, 92, "#fff", "DO NOT INSTALL")}</g>` : "";
  const close_ = t > scenes.oink.start && t < scenes.moo.start;
  const two = `${Pig(t, 190 - away * 520, 1290, 0.95, { look: 0.9, lids: t > scenes.oink.start ? 0.62 : 0.5 })}${here ? Terry(t, 1920 - 210 * here + 300 * (1 - here), 1290, 0.95, { look: -0.8, lids: snap ? 0 : -1, left: 30, right: 10, holds: "" }) : ""}`;
  return shake(t, no, 0.4, 14, `${cam(mix(960, 1330, away), close_ ? 620 : 540, 1 - 0.06 * away + (close_ ? 0.25 : 0), `${wall}${lit(960, 150, 60, LIME, "THE SLOPPIES: GUESTS ONLY")}${suit}${wolf}${rope}`)}${drop}${away > 0.01 ? `<g transform="translate(${mix(2100, 1290, away)} 230)"><rect x="-36" y="-40" width="528" height="680" rx="16" fill="#fff" stroke="${INK}" stroke-width="9"/>${squares}${big(228, 556, 82, INK, `${n}%`)}${plain(228, 606, 26, INK, "set off our malware screen")}</g>` : ""}${away > 0.5 ? note("2,625 of the 7,095 projects created in December with 50 stars or more. A flag is a suspicion, not proof. The true rate is unknown.") : ""}${says}${stamp}${two}`);
}

/** What is on the screen while each line is said. */
const SHOTS: Record<string, (t: number, b: Beat) => string> = {
  welcome(t) {
    const open = seg(t, 1.55, 1.5), name = 2.6, drape = (side: number) => Array.from({ length: 9 }, (_, i) => `<path d="M${960 + side * (i * 110 + open * 1050) - (side < 0 ? 112 : 0)}-10h112q${wave(t, 3, i) * 10} 500 0 900h-112z" fill="url(#velvet)" stroke="${INK}" stroke-width="5"/>`).join("");
    const title = `${arrive(t, name, 960, 330, lit(0, 0, 100, "#fff", "The"))}${arrive(t, name + 0.18, 960, 450, lit(0, 0, 116, GOLD, "Sloppies"))}${arrive(t, name + 0.36, 960, 540, lit(0, 0, 72, LIME, "2026"))}${fade(seg(t, name + 0.8, 0.5), plain(960, 600, 34, BLUSH, "Presented by exuvia"))}`;
    const s = stage(t, { back: title, joy: 0.9, a: { left: 8, right: 8 }, b: { left: mix(12, 150, seg(t, scenes.welcome.said - 0.3, 0.5)), lids: t > word("welcome", "WELCOME") ? -1 : 0 }, ax: mix(-200, 430, seg(t, 2.7, 0.9)), bx: mix(2150, 1490, seg(t, 2.7, 0.9)) });
    return `${cam(960, 540, mix(1.12, 1, seg(t, 1.5, 3)), s)}${open < 1 ? `<g>${drape(-1)}${drape(1)}<circle cx="${960 + 420 * wave(t, 1.6)}" cy="520" r="210" fill="#fff2c8" opacity="${0.35 * (1 - open)}"/><rect y="872" width="1920" height="26" fill="url(#gilt)" stroke="${INK}" stroke-width="6"/><rect y="898" width="1920" height="182" fill="#3a0f2c"/>${crowd(t, 0.4)}</g>` : ""}${confetti(t - 2.6, t > 2.6 ? 70 : 0)}<rect width="1920" height="1080" fill="#000" opacity="${1 - seg(t, 0, 0.7)}"/>`;
  },
  eighth(t, b) {
    const n = 10860 * seg(t, b.said, 2.6), one = word("eighth", "One in EIGHT") - 0.1;
    const herd = Array.from({ length: 8 }, (_, i) => arrive(t, b.start + 0.25 + i * 0.13, 300 + i * 190, 770, runner(0, 0, 1.55, 0, i === 5 && t > one ? GOLD : PINK) + (i === 5 && t > one ? `<g transform="translate(6 -170)"><path d="M-22-34h44M0-34v68M-22 34h44" stroke="${INK}" stroke-width="22" ${L}/><path d="M-22-34h44M0-34v68M-22 34h44" stroke="${LIME}" stroke-width="11" ${L}/></g>` : ""))).join("");
    return `${bed(0)}${big(960, 330, 250, INK, count(n))}${plain(960, 410, 42, INK, "new projects in 2026 with an agent’s mark on at least half their recent commits")}${herd}<path d="M180 776h1560" stroke="${INK}" stroke-width="8" ${L}/>${arrive(t, one, 960, 930, lit(0, 0, 90, LIME, "1 in 8"))}${plain(960, 1030, 25, INK, "10,860 of 84,514 public projects created in 2026 with 50 stars or more (12.8%), counted on 28 December. In 2025 it was 4.2%.")}`;
  },
  absent(t) {
    const we = word("absent", "We have"), stand = `<path d="M960 862v-330" stroke="${INK}" stroke-width="16" ${L}/><path d="M960 862v-330" stroke="#8d6d83" stroke-width="7" ${L}/><ellipse cx="960" cy="862" rx="74" ry="13" fill="${INK}"/><g transform="translate(960 520) rotate(-20)"><circle r="30" fill="${GOLD}" stroke="${INK}" stroke-width="7"/><path d="M-26-8h52M-26 8h52" stroke="#b97900" stroke-width="4"/></g>`;
    return t < we - 0.1 ? cam(960, 560, 1.05, `${theatre(t, 0.55)}<path d="M930-20L740 900h440L990-20z" fill="url(#beam)"/>${pool(960)}${stand}${Pig(t, 330, 862, 0.93, { look: 0.9 })}${crowd(t, 0)}`) : close(t, "pig", { dim: 0.45, bx: 2400, a: { look: t > scenes.absent.end + 0.7 ? 0.9 : 0, lids: 0.5 } }, seg(t, we, 2));
  },
  echomuse: (t) => reveal(t, "echomuse", "ECHO", (u) => `<rect width="860" height="560" fill="#ffd98a"/><rect y="410" width="860" height="150" fill="#b9793f"/><g transform="translate(430 330)">${art.puck(u, clamp((u - word("echomuse", "ECHO")) / 0.9), 2)}</g>`, "EchoMuse", "It Has a Body: wilbowes/EchoMuse"),
  kiro(t, b) {
    const one = word("kiro", "Kiro signed") - 0.1, tell = word("kiro", "Kiro has") - 0.1, n = Math.round(80 * clamp((t - b.said) / 1.4));
    const row = (y: number, name: string, k: number, c: string) => `${big(480, y + 62, 84, "#fff", name, 'text-anchor="end"')}<rect x="520" y="${y}" width="${Math.max(6, k * 11.5)}" height="84" rx="8" fill="${c}" stroke="${INK}" stroke-width="7"/>${big(546 + Math.max(6, k * 11.5), y + 62, 84, c, String(k), "")}`;
    const finger = `<g transform="translate(6 190) rotate(180)"><path d="M-46-10h92v110q0 24-24 24h-4v104q0 24-22 24t-22-24V124h-6q-14 0-14-14z" fill="${LIME}" stroke="${INK}" stroke-width="8" ${L}/><g transform="translate(0 74)">${big(0, 0, 30, INK, "KIRO")}</g></g>`;
    return `${theatre(t, 0.45)}${lit(960, 210, 64, GOLD, "EchoMuse: who signed?")}${row(320, "Claude", n, "#ff9fc5")}${t > one ? row(470, "Kiro", 1, LIME) : ""}${t > tell ? `<g transform="translate(${mix(2200, 1500, seg(t, tell, 0.35))} ${990 - 60 * Math.abs(wave(t, 0.6))}) rotate(${wave(t, 0.6) * 6}) scale(.62)">${pig({ lids: 0.05, mouth: 0.9, left: 150, right: 158 + 8 * wave(t, 0.4), holds: finger, tilt: 6 * wave(t, 0.6) })}</g>${arrive(t, tell + 0.2, 1130, 720, `<path d="M-190-70h380q22 0 22 22v80q0 22-22 22l-10 0 60 50-130-50h-300q-22 0-22-22v-80q0-22 22-22z" fill="#fff" stroke="${INK}" stroke-width="8" ${L}/>${big(0, 14, 56, INK, "THAT ONE!")}`, -4)}` : ""}${Pig(t, 300, 1300, 0.95, { look: t > tell ? 0.8 : 0 })}${crowd(t, 0.3)}${note("Of the 93 recent commits we read. 12 more have no signature.")}`;
  },
  drawer(t, b) {
    const wake = word("drawer", "wakes") - 0.1, out = seg(t, b.said, 1.3), up = seg(t, wake - 1.6, 1.4), on = clamp((t - wake) / 0.8), end = seg(t, word("drawer", "answers") - 0.2, 0.7);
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
      ${plain(100, 1040, 25, "#d9a9c3", "Projects created January to October of each year. Commits include merges and automation. This shows pace, not a proven effect of AI.", "")}${t < c + 0.5 ? Pig(t, 1480, 1240 + 900 * seg(t, c, 0.45), 1.1, { look: -0.8, tilt: -4 }) : ""}`;
  },
  parent(t, b) { return cam(mix(960, 925, seg(t, b.start, 11)), mix(540, 440, seg(t, b.start, 11)), mix(1, 1.34, seg(t, b.start, 11)), `${lights(1)}${telephone(t, word("parent", "writes") - 0.2)}${fade(1 - seg(t, b.start + 1.5, 1), label)}`); },
  condensation(t, b) {
    const drop = (k: number) => { const p = ((t - b.start + k) % 1.7) / 1.7; return `<path transform="translate(${k ? 52 : -46} ${-600 + p * 190}) scale(${1.6 * clamp(p * 5)})" d="M0-20q-20 24-15 36t15 12 15-12-15-36z" fill="#9ff3ff" stroke="${INK}" stroke-width="4" opacity="${1 - seg(p, 0.85, 0.15)}"/>`; };
    return `${lights(1)}<path d="M930-20L640 1080h640L990-20z" fill="url(#beam)" opacity=".8"/>${cam(960, 470, 1.35, `${Terry(t, 960, 1060, 1.12, { lids: 0, look: 0.4, left: 10, right: 10, tilt: 3 })}<g transform="translate(960 1060) scale(1.12)">${drop(0)}${drop(0.9)}</g>`)}`;
  },
  games(t, b) {
    const fall = word("games", "seven hundred") - 0.4, burst = seg(t, b.said, 0.6), n = Math.floor(clamp((t - fall) / 1.4) * 190);
    const cart = (i: number) => `<g><path d="M-34-40h68v72h-12v10h-44v-10h-12z" fill="${[PINK, LIME, GOLD, "#7fc4e8", "#b79bf2"][i % 5]}" stroke="${INK}" stroke-width="6" ${L}/><rect x="-22" y="-28" width="44" height="32" fill="#fff" stroke="${INK}" stroke-width="4"/></g>`;
    const heap = Array.from({ length: n }, (_, i) => { const p = clamp((t - fall - (i / 190) * 1.4) / 0.6), x = 760 + (rnd(i, 11) + rnd(i, 12) - 1) * 880 + 260, y = 1010 - (i / 190) * 420 * (1 - Math.abs(x - 1020) / 1000); return at(x, mix(-60, y, p * p), 0.95, cart(i), rnd(i, 13) * 360 * p); }).join("");
    const shelf = Array.from({ length: 48 }, (_, i) => arrive(t, word("games", "forty-eight") - 0.3 + i * 0.012, 160 + (i % 8) * 64, 330 + Math.floor(i / 8) * 96, at(0, 0, 0.62, cart(i)))).join("");
    return `<rect width="1920" height="1080" fill="#5a4a9a"/><rect y="980" width="1920" height="100" fill="#3a2f6a"/>${lit(90, 120, 66, "#fff", "It has found the games cupboard", "start")}${plain(92, 172, 27, "#d8d0ff", "New projects that say they recompile or decompile something. Games, and other software too.", "")}
      <rect x="90" y="250" width="600" height="740" fill="#8a5a3c" stroke="${INK}" stroke-width="10"/><rect x="114" y="274" width="552" height="692" fill="#3a2230"/><g fill="#a8734a" stroke="${INK}" stroke-width="5">${[0, 1, 2, 3, 4, 5].map((i) => `<rect x="114" y="${366 + i * 96}" width="552" height="14"/>`).join("")}</g>${shelf}<g transform="translate(90 250) scale(${mix(1, 0.16, burst)} 1)"><rect width="300" height="740" fill="#a8734a" stroke="${INK}" stroke-width="9"/></g><g transform="translate(690 250) scale(${mix(-1, -0.16, burst)} 1)"><rect width="300" height="740" fill="#a8734a" stroke="${INK}" stroke-width="9"/></g>
      ${arrive(t, word("games", "forty-eight") - 0.1, 390, 238, lit(0, 0, 50, PINK, "2025: 48"))}${Terry(t, 1010, 1010, 0.8, { lids: n > 60 ? 1 : 0, left: n > 20 ? 150 : 20, right: n > 20 ? 150 : 20 })}${heap}${arrive(t, fall + 0.3, 1540, 330, lit(0, 0, 104, LIME, "2026: 778"))}`;
  },
  cluster(t, b) {
    const shut = word("cluster", "Close one") + 0.25, move = seg(t, shut + 0.4, 1.1), tones = ["#fff", "#ffe3ee", "#fff6d8", "#e6ffc0", "#d9ecff", "#eadcff"];
    const spots = Array.from({ length: 12 }, (_, i) => [70 + (i % 4) * 455, 200 + Math.floor(i / 4) * 282]);
    const [fx, fy] = spots[5], [tx, ty] = spots[6];
    return `<rect width="1920" height="1080" fill="#3a6ad8"/>${lit(960, 120, 70, GOLD, "Tabernetes")}${spots.map(([x, y], i) => art.tab(x, y, 410, t, i === 5 ? 1 : i === 6 && move === 1 ? 1.5 : 0.9, tones[i % 6], `node-${i + 1}`, pop((t - b.start - i * 0.07) / 0.35) * (i === 5 ? 1 - seg(t, shut, 0.35) : 1))).join("")}
      ${t > shut && move < 1 ? at(mix(fx, tx) + 205, 0, 1, "") + `<g transform="translate(${mix(fx, tx, move) + 205} ${mix(fy, ty, move) + 150 - Math.sin(move * Math.PI) * 170}) rotate(${move * 360})"><rect x="-44" y="-44" width="88" height="88" rx="14" fill="${LIME}" stroke="${INK}" stroke-width="8"/><path d="M-44-10h88M0-44v34" stroke="${INK}" stroke-width="6"/></g>` : ""}
      ${t < shut + 0.2 && t > shut - 1.1 ? `<path transform="translate(${mix(1200, fx + 182, seg(t, shut - 1.1, 0.8))} ${mix(1000, fy + 18, seg(t, shut - 1.1, 0.8))}) scale(1.7)" d="M0 0v40l10-9 7 17 8-4-7-16h13z" fill="#fff" stroke="${INK}" stroke-width="4" ${L}/>` : ""}`;
  },
  tabs(t, b) { const n = Math.floor(400 * clamp((t - b.start) / 1.6)); return `<rect width="1920" height="1080" fill="#3a6ad8"/>${wall400(n)}${Terry(t, 960, 1210, 1.45, { left: 140, right: 140, lids: -1, holds: "" })}`; },
  newyear: (t, b) => `${stage(t, { play: true, ax: 290, bx: 1640, hats: true, joy: 1.6, a: { left: 150, right: 20, lids: 0.35 }, b: { left: 155, right: 155, lids: -1, holds: "" }, back: `<circle cx="960" cy="420" r="700" fill="url(#halo)" opacity=".7"/>${arrive(t, b.start, 960, 560, lit(0, 0, 270, GOLD, "2027"), -3)}${arrive(t, b.said + 0.1, 960, 300, lit(0, 0, 76, "#fff", "Happy New Year!"), 2)}` })}${works(t, b.start)}${confetti(t - b.start + 3, 230)}<rect width="1920" height="1080" fill="#fff" opacity="${1 - seg(t, b.start, 0.5)}"/>`,
  diamond(t, b) {
    const k = word("diamond", "SKYLIGHT"), off = pop((t - k) / 0.55), gone = clamp((t - k) / 0.7), look = k + 1.5, back = look + 3.0;
    const near = seg(t, look, 0.7) * (1 - seg(t, back, 0.8)), climb = seg(t, look + 0.3, 2.3);
    const rays = Array.from({ length: 18 }, (_, i) => `<path d="M0 0L-70-1500H70z" transform="rotate(${i * 20 + t * 9})"/>`).join("");
    const shine = [[0.7, 560, 690], [1.3, 700, 470], [1.9, 530, 262], [2.4, 690, 250]].map(([d, x, y]) => { const g = (t - look - d) / 0.5; return g > 0 && g < 1 ? glint(x, y, 62 * Math.sin(g * Math.PI), t) : ""; }).join("");
    const name = t < k ? `${lit(1300, 420, 64, "#fff", "The Diamond")}${lit(1300, 500, 64, "#9ff3ff", "of the Year")}` : fade(1 - near, `<g transform="translate(1330 440) scale(${off})">${lit(0, -110, 50, "#fff", "Diamond of the Year")}${lit(0, 30, 156, GOLD, "Skylight")}${plain(0, 96, 36, BLUSH, "cpaczek/skylight")}</g>`);
    return cam(mix(960, 620, near), mix(540, mix(700, 330, climb), near), mix(mix(1, 1.05, seg(t, b.start, k - b.start)), 2.15, near), `${theatre(t, 0.1)}<rect x="-900" y="-600" width="3800" height="2300" fill="#0d020a" opacity="${0.6 * (1 - gone) + 0.45 * near}"/><g transform="translate(620 480)" fill="${GOLD}" opacity="${0.13 * gone + 0.12 * near}">${rays}</g>${beam(300, 620, 330, 0.9)}${beam(1000, 620, 330, 0.9)}<ellipse cx="620" cy="866" rx="380" ry="46" fill="url(#pool)"/>${statuette(620, 862, 690)}${shine}${gone < 1 ? `<g transform="translate(${620 + gone * 700} ${862 - gone * 900}) rotate(${gone * 60}) scale(1.13)">${cloth(1)}</g>` : ""}
      ${name}${crowd(t, t > k ? 1.7 : 0.1)}${pit(t, 1, t > k ? 1 : 0)}`) + (t > k ? fade(1 - 2 * near, works(t, k) + works(t, back)) + confetti(t - k + 2, 180) : "");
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
    const nap = seg(t, scenes.right3.start - 0.3, 0.8);
    return `${desk(t, nap)}${fade(seg(t, b.said, 0.6), `${lit(960, 176, 58, GOLD, "13,016 projects in the Slopdex")}`)}${arrive(t, word("goodnight", "slop dot") - 0.1, 960, 270, lit(0, 0, 88, LIME, "slop.exuvia.run"))}${fade(1 - seg(t, b.start, 0.8), `<rect width="1920" height="1080" fill="#05030a"/>`)}`;
  },
  onemore(t, b) {
    const out = seg(t, b.end + 0.7, 0.6), k = b.end + 1.2, close = seg(t, total - 1.2, 1);
    const card = `<rect width="1920" height="1080" fill="#1c0617"/><circle cx="960" cy="430" r="700" fill="url(#halo)" opacity=".18"/>${arrive(t, k, 960, 330, lit(0, 0, 124, GOLD, "The Sloppies 2026"))}${fade(seg(t, k + 0.4, 0.5), `${plain(960, 412, 44, BLUSH, "Presented by exuvia")}${lit(960, 570, 92, LIME, "slop.exuvia.run")}`)}${fade(seg(t, k + 0.9, 0.5), `${plain(960, 700, 31, BLUSH, "The winners and all 13,016 projects are there. Chosen by hand, from what each project says and shows of itself.")}${plain(960, 748, 31, BLUSH, "The makers were not asked, and did not take part. All the projects are drawn by us.")}${plain(960, 850, 27, "#b98aa6", "Voices: synthetic, by ElevenLabs. Music: our own, and Auld Lang Syne (traditional), on the FluidR3 soundfont.")}${plain(960, 892, 27, "#b98aa6", "Written, drawn and scored in code by Claude, with exuvia")}`)}`;
    return `${out < 1 ? desk(t, 1) : ""}${fade(out, card)}<rect width="1920" height="1080" fill="#000" opacity="${close}"/>`;
  },
  food(t, b) { return close(t, "pig", { a: { look: t > word("food", "I was told") ? 0.8 : 0, tilt: t > word("food", "I was told") ? -4 : 0 } }, seg(t, b.start, 3)); },
  seven: (t) => six(t), six: (t) => six(t), right1: (t) => six(t),
  long(t, b) { return cam(960, 480, 1.1 + 0.5 * seg(t, b.start, 3.4), stage(t, { ax: 860, bx: 1500, dim: 0.35 * seg(t, b.start, 2), a: { look: 0, lids: 0.6, tilt: 0 }, b: { left: 150, right: 150, lids: -1, holds: "" } })); },
  shipped(t, b) {
    const so = word("shipped", "So did"), four = word("shipped", "four boxes") - 0.1, screws = word("shipped", "with the wrong") - 0.1;
    const words = t < so ? `${arrive(t, b.said, 960, 330, lit(0, 0, 62, "#fff", "They called it slop."))}${arrive(t, word("shipped", "It shipped"), 960, 470, lit(0, 0, 104, LIME, "It shipped."))}` : "";
    const box = (i: number) => { const when = four + i * 0.16, k = clamp((t - when) / 0.35), y = [770, 770, 640, 520][i], x = [850, 1060, 940, 985][i]; return t < when ? "" : at(x, mix(-200, y, k * k), 1, `<rect x="-100" y="-66" width="200" height="132" fill="#c99a63" stroke="${INK}" stroke-width="8"/><path d="M-100-20h200M-16-66v46h32v-46" fill="#e2bd8c" stroke="${INK}" stroke-width="5"/>${big(0, 38, 26, INK, `${i + 1} OF 4`)}`, [0, 3, -5, 9][i]); };
    const loose = t > screws ? Array.from({ length: 16 }, (_, i) => { const p = clamp((t - screws - i * 0.03) / 0.9); return `<g transform="translate(${960 + (rnd(i, 81) - 0.5) * 900 * p} ${mix(520, 850, p * p) - Math.abs(Math.sin(p * 9)) * 70 * (1 - p)}) rotate(${p * 700 * (rnd(i, 82) - 0.5)})"><path d="M-14-12h28v9h-28zM-6-3h12l-3 30h-6z" fill="#cfc6d6" stroke="${INK}" stroke-width="4" ${L}/></g>`; }).join("") : "";
    const up = screws + 0.75, k = pop((t - up) / 0.4), lean = 9 + 7 * wave(t - up, 0.9) * Math.exp(-(t - up) * 0.8);
    const built = k ? `<circle cx="955" cy="540" r="${430 * clamp(k)}" fill="url(#halo)" opacity=".7"/><g transform="translate(955 860) rotate(${lean}) scale(${0.95 * k})">${statuette(0, 0, 600)}</g>` : "";
    return shake(t, four, 0.7, 7, stage(t, { ax: 330, bx: 1620, back: words, a: { right: t > so ? 62 : 8, look: t > so ? 0.8 : 0 }, b: { lids: t > four ? -1 : 0 }, front: (t < up ? [0, 1, 2, 3].map(box).join("") : "") + built + loose }));
  },
  born(t, b) {
    const s = OLD_born(t, b), cut = word("born", "Only") - 0.05;
    return shake(t, cut, 0.4, 14, s + (t > cut ? `<g transform="translate(960 520) rotate(-9) scale(${mix(2.6, 1, clamp((t - cut) / 0.16))})"><rect x="-560" y="-120" width="1120" height="220" rx="20" fill="#fff" fill-opacity=".92" stroke="#d3202f" stroke-width="20"/>${big(0, 28, 88, "#d3202f", "CHANGES REQUESTED")}</g>` : ""));
  },
  mark(t) {
    const tired = word("mark", "There is") - 0.1, k = seg(t, tired, 0.5), no = word("mark", "no, not like") - 0.1;
    const card = `<g transform="translate(${mix(960, 560, k)} ${mix(500, 330, k)})"><rect x="-430" y="-200" width="860" height="400" rx="22" fill="#fff" stroke="${INK}" stroke-width="9"/><circle cx="-350" cy="-120" r="34" fill="${PINK}" stroke="${INK}" stroke-width="6"/>${big(-290, -106, 40, INK, "Fix the thing", "")}<path d="M-390-60h780" stroke="#ffd3e4" stroke-width="5"/>${plain(-390, 0, 34, "#6d3f5f", "It is fixed now. Probably.", "")}<g transform="translate(0 ${mix(30, 0, seg(t, word("mark", "an agent") - 0.2, 0.3))})" opacity="${seg(t, word("mark", "an agent") - 0.2, 0.3)}"><rect x="-398" y="50" width="700" height="76" rx="12" fill="${LIME}"/>${plain(-376, 101, 36, INK, "Co-Authored-By: an agent", "")}</g></g>`;
    return `${bed(0)}${card}${k ? `<g transform="translate(${mix(2250, 1500, k)} 660) scale(${1.75 + (t > no ? 0.1 * Math.abs(wave(t, 0.4)) : 0)})">${art.person(t)}</g>` : ""}${arrive(t, no, 1010, 700, `<path d="M-300-110h560q24 0 24 24v24l70 30-70 26v70q0 24-24 24h-560q-24 0-24-24v-150q0-24 24-24z" fill="#fff" stroke="${INK}" stroke-width="9" ${L}/>${big(-20, 10, 62, INK, "No. Not like")}${big(-20, 66, 62, "#d3202f", "THAT.")}`, -3)}${Pig(t, 200, 1340, 0.95, { look: 0.9 })}`;
  },
  sign(t, b) {
    const pct = word("sign", "Claude signed") - 0.1, all = word("sign", "It would") - 0.1, last = word("sign", "furniture") - 0.05;
    const inked = (when: number, x: number, y: number, size: number, r: number, ink = "#2456c4") => (t < when ? "" : `<g transform="translate(${x} ${y}) rotate(${r}) scale(${mix(1.8, 1, clamp((t - when) / 0.12))})"><text class="h" text-anchor="middle" font-size="${size}" font-style="italic" font-weight="800" fill="${ink}">Claude</text><path d="M${-size * 1.5} ${size * 0.28}q${size * 1.5} ${size * 0.35} ${size * 3.1}-${size * 0.12}" fill="none" stroke="${ink}" stroke-width="${size * 0.09}" ${L}/></g>`);
    if (t < all) return `${bed(0)}${Array.from({ length: 20 }, (_, i) => { const x = 210 + (i % 5) * 375, y = 170 + Math.floor(i / 5) * 215; return `<g transform="translate(${x} ${y})"><rect x="-165" y="-84" width="330" height="168" rx="14" fill="#fff" stroke="${INK}" stroke-width="7"/><path d="M-130-46h${120 + rnd(i, 3) * 120}M-130-14h${60 + rnd(i, 4) * 170}" stroke="#d9c7d2" stroke-width="13" ${L}/></g>${i === 13 ? "" : inked(pct + (i * 7 % 20) * 0.075, x + 10, y + 52, 50, -7 + rnd(i, 5) * 10)}`; }).join("")}${t > word("sign", "ninety-five") - 0.1 ? arrive(t, word("sign", "ninety-five") - 0.1, 960, 560, lit(0, 0, 330, LIME, "95%"), -4) : ""}${note("Signatures, not market share: some agents sign every commit and others rarely do. AI-built and AI-heavy projects of 2026, by recent commits.")}`;
    const wood = `stroke="${INK}" stroke-width="9" ${L}`;
    return `${theatre(t, 0.1)}${pool(620, 1.6)}${pool(1420, 1.4)}<g ${wood}><path d="M560 470q0-60 60-60h330q60 0 60 60v220H560z" fill="#7fc4b0"/><path d="M500 610q0-44 44-44t44 44v80h394v-80q0-44 44-44t44 44v210H500z" fill="#8fd4c0"/><path d="M588 690h394v66H588z" fill="#a5e4d1"/><path d="M530 820v40M1040 820v40" stroke-width="20"/><path d="M1300 640h330v28h-330zM1340 668v190M1590 668v190" fill="#a8734a"/><path d="M1400 640h130M1465 640V430" fill="none"/><path d="M1380 430l44-150h84l44 150z" fill="#ffe69a"/></g>${Pig(t, 260, 862, 0.93, { look: t > last + 0.8 ? 0 : 0.8, lids: t > last + 0.8 ? 0.2 : 0.5, tilt: 0 })}${Terry(t, 1770, 862, 0.8, { holds: "", look: -0.6 })}
      ${inked(all + 0.05, 785, 540, 74, -5)}${inked(all + 0.35, 786, 738, 48, 2)}${inked(all + 0.6, 1466, 378, 34, -6)}${inked(all + 0.8, 1465, 664, 30, 0, "#fff")}${inked(last + 0.35, 1772, 336, 34, 3, LIME)}${inked(last + 0.8, 262, 262, 46, -6)}${crowd(t, amused(t))}`;
  },
  codex: (t, b) => close(t, "terry", { b: { lids: 0, look: -0.9, left: 20 } }, seg(t, b.start, 1)),
  window(t, b) {
    const out = word("window", "window") - 0.15, found = word("window", "branches") - 0.15, n = Math.round(993 * clamp((t - word("window", "nine hundred") + 0.1) / 0.9)), gone = seg(t, out + 0.25, 0.8);
    const twig = (i: number) => { const k = pop((t - found - i * 0.09) / 0.4); return k ? `<g transform="translate(${[1160, 1160, 1175, 1165, 1150][i]} ${[300, 430, 555, 660, 760][i]}) rotate(${[-16, 9, -7, 14, 4][i]}) scale(${k})"><path d="M0 0H-430M-120 0l-70-54M-250 0l-60 48M-330 0l-50-40" stroke="${INK}" stroke-width="30" ${L}/><path d="M0 0H-430M-120 0l-70-54M-250 0l-60 48M-330 0l-50-40" stroke="#8a5a3c" stroke-width="16" ${L}/><g fill="#6fae5a" stroke="${INK}" stroke-width="5"><ellipse cx="-206" cy="-66" rx="28" ry="15" transform="rotate(38 -206 -66)"/><ellipse cx="-324" cy="60" rx="28" ry="15" transform="rotate(-38 -324 60)"/><ellipse cx="-446" rx="28" ry="15"/></g></g>` : ""; };
    const tag = (i: number) => (t > found + i * 0.09 + 0.25 ? `<g transform="translate(${[930, 1010, 900, 1010, 930][i]} ${[352, 470, 570, 690, 800][i]}) rotate(${[-5, 4, -3, 5, -2][i]})"><rect x="-96" y="-22" width="192" height="46" rx="6" fill="#fff" stroke="${INK}" stroke-width="6"/>${mono(-84, 11, 26, INK, ["codex/fix", "codex/fix-2", "codex/oops", "codex/fix-3", "codex/done"][i])}</g>` : "");
    const legs = gone < 1 ? `<g transform="translate(${1290 + gone * 190} ${640 - Math.sin(gone * Math.PI) * 90 + gone * 120}) rotate(${gone * 55})"><path d="M-30 0q-120 10-160 90M10 10q-70 70-60 150" fill="none" stroke="${INK}" stroke-width="54" ${L}/><path d="M-30 0q-120 10-160 90M10 10q-70 70-60 150" fill="none" stroke="#3a4a6a" stroke-width="38" ${L}/><path d="M-222 84l54 26-20 26-58-24zM-86 156h64l6 28h-76z" fill="${INK}"/><path d="M-50-60h130v120H-50z" fill="#c9a86a" stroke="${INK}" stroke-width="8"/></g>` : "";
    return `<rect width="1920" height="1080" fill="#3a2a55"/><g fill="#443263">${Array.from({ length: 12 }, (_, i) => `<rect x="${i * 160}" width="80" height="860"/>`).join("")}</g><rect y="860" width="1920" height="220" fill="#241838"/>
      <rect x="1080" y="190" width="520" height="640" fill="#0b1238"/><circle cx="1470" cy="320" r="58" fill="#f6efd2"/>${Array.from({ length: 18 }, (_, i) => `<circle cx="${1100 + rnd(i, 21) * 480}" cy="${210 + rnd(i, 22) * 560}" r="3" fill="#fff"/>`).join("")}<clipPath id="pane"><path d="M600 100h1000v730H600z"/></clipPath><g clip-path="url(#pane)">${legs}</g><rect x="1080" y="190" width="520" height="640" fill="none" stroke="${INK}" stroke-width="34"/><rect x="1080" y="190" width="520" height="640" fill="none" stroke="#e9dfe6" stroke-width="20"/><path d="M1040 838h600" stroke="${INK}" stroke-width="44" ${L}/><path d="M1040 838h600" stroke="#e9dfe6" stroke-width="28" ${L}/>
      ${[0, 1].map((i) => `<path d="M${i ? 1640 : 1040} 170q${(i ? 1 : -1) * (30 + 50 * Math.abs(wave(t, 1.3, i * 0.2)))} 330 ${(i ? 1 : -1) * (10 + 70 * Math.abs(wave(t, 1.7)))} 640h${i ? -110 : 110}q${i ? 30 : -30}-300 ${i ? -20 : 20}-640z" fill="url(#velvet)" stroke="${INK}" stroke-width="7"/>`).join("")}${[0, 1, 2, 3, 4].map(twig).join("")}${[0, 1, 2, 3, 4].map(tag).join("")}
      ${Pig(t, 300, 1040, 1.12, { look: 0.9, right: 58, holds: `<g transform="translate(6 196) rotate(-58)"><circle cy="-60" r="52" fill="#cfe8ff" fill-opacity=".45" stroke="${INK}" stroke-width="11"/><path d="M0-6v60" stroke="${INK}" stroke-width="18" ${L}/></g>` })}${n ? `${lit(790, 160, 150, LIME, String(n))}${lit(790, 220, 40, "#fff", "projects with its branches")}` : ""}${t > word("window", "Mostly") - 0.1 ? arrive(t, word("window", "Mostly") - 0.1, 1340, 960, lit(0, 0, 66, "#fff", "Signed: ______"), -3) : ""}${note("Projects of 2026 with branches named the way Codex names them. 887 of the 993 have no Codex signature on their recent commits.")}<title>${b.start}</title>`;
  },
  five: (t) => council(t), meeting: (t) => council(t),
  rules: (t) => played(t), playoff: (t) => played(t), timer: (t) => played(t),
  flyline: (t) => field(t), kitherm: (t) => field(t), birdnom: (t) => (t < word("birdnom", "The Sloppy") - 0.1 ? field(t) : opening(t)),
  bug(t, b) {
    const p = t - b.start, land = seg(t, word("bug", "put there") - 0.2, 0.8), x = mix(560 + 330 * wave(p, 1.1), 531, land), y = mix(230 + 130 * wave(p, 0.7, 0.2), 306, land);
    return cam(520, 330, 1.9, `${stage(t, { crowd: false, a: { look: mix(wave(p, 1.1), 0, land), lids: mix(0.3, 0.5, land), tilt: 0 } })}<g transform="translate(${x - 90} ${y + 40}) scale(.62)"><g stroke="${INK}" ${L}><path d="M-10 14l-8 22M4 14v22M18 12l10 22" stroke-width="5"/><ellipse rx="30" ry="16" fill="#8a6a4a" stroke-width="5"/><circle cx="28" cy="-4" r="13" fill="#c23b3b" stroke-width="5"/><ellipse cx="-16" cy="-20" rx="34" ry="${land === 1 ? 7 : 9 + 5 * wave(t, 0.07)}" transform="rotate(${-24 + (land === 1 ? 0 : wave(t, 0.06) * 26)})" fill="#fff" opacity=".9" stroke-width="4"/></g></g>`);
  },
  legs(t) {
    const smoke = Array.from({ length: 9 }, (_, i) => { const p = (t * 0.7 + i / 9) % 1; return `<circle cx="${960 + (i % 3 - 1) * 150 + wave(t, 1.4, i) * 24}" cy="${640 - p * 380}" r="${18 + p * 50}" fill="#fff" opacity="${0.5 * (1 - p)}"/>`; }).join("");
    return `${bed(0)}${Pig(t, 960, 1010, 1.25, { left: -14, right: -14, look: 0, tilt: 0, lids: t > scenes.legs.end ? 0.1 : 0.5 })}${smoke}<g transform="translate(960 730)"><path d="M-240 0h480l50 60h-580z" fill="#cfc6d6" stroke="${INK}" stroke-width="9" ${L}/><path d="M-210 60h420" stroke="#ff4a2a" stroke-width="${16 + 8 * wave(t, 0.3)}" ${L}/><rect x="-220" y="-250" width="440" height="250" rx="16" fill="#8a8592" stroke="${INK}" stroke-width="9"/>${big(0, -100, 70, "#ff4a2a", "97°")}</g>`;
  },
  head(t, b) {
    const n = Math.floor(clamp((t - b.said) / (word("head", "HEAD") - b.said)) * 7) + (t > word("head", "HEAD") ? 1 : 0);
    return `${theatre(t, 0.4)}${beam(300, 420, 300, 0.7)}${Terry(t, 380, 900, 1.05, { look: 0.9, lids: t > word("head", "HEAD") ? 0 : 0, right: 78, tilt: t > word("head", "HEAD") ? 14 : 3, holds: "" })}<g transform="translate(1200 500) rotate(${2 + wave(t, 2)})"><rect x="-560" y="-300" width="1120" height="600" rx="16" fill="#fffdf6" stroke="${INK}" stroke-width="10"/><rect x="-520" y="-262" width="1040" height="524" fill="none" stroke="url(#gilt)" stroke-width="8"/>${mono(-470, -170, 62, "#d3202f", "&lt;".repeat(Math.min(7, n)) + (n > 7 ? " HEAD" : ""))}${n > 7 ? `${mono(-470, -80, 54, INK, "Birdsong")}${mono(-470, 10, 54, "#8a8592", "=======")}${mono(-470, 100, 54, INK, "Birdsong")}${mono(-470, 196, 50, "#d3202f", "&gt;&gt;&gt;&gt;&gt;&gt;&gt; final-FINAL-2")}` : ""}</g>`;
  },
  conflict(t) { return cam(960, 500, 1.06, `${SHOTS.head(scenes.head.end, scenes.head)}${Pig(t, 860, 1500, 0.95, { look: 0.5 })}`); },
  birdsong: (t) => reveal(t, "birdsong", "Birdsong", birds, "Birdsong", "Field Notes: dopeytree/birdsong", 860, 560, 1),
  plate(t, b) { const k = seg(t, b.start, 1.4), w = seg(t, word("plate", "Whoever") - 0.3, 1.2); return cam(mix(1190, 1060, w), mix(452, 470, w), 1 + 0.42 * k + 0.35 * w, reveal(t, "birdsong", "Birdsong", birds, "Birdsong", "Field Notes: dopeytree/birdsong", 860, 560, 1)); },
  loud(t, b) {
    const k = seg(t, b.said - 0.1, 0.25), z = mix(0.6, 2.2, k) + 0.25 * mouth("terry", t);
    const words = ["WHAT", "IF", "SOMEBODY", "IS", "VERY", "LOUD?"];
    return shake(t, b.said, 3, 26, `<rect width="1920" height="1080" fill="#efe3c6"/><rect x="30" y="30" width="1860" height="1020" fill="none" stroke="#8a7350" stroke-width="5"/>${at(330, 330, 1, `<g transform="scale(.7)">${birds(t).slice(birds(t).indexOf("<g transform"), birds(t).lastIndexOf("<text"))}</g>`, -24)}${Terry(t, 960, 540 + 560 * z, z, { left: 150, right: 150, holds: "", tilt: 5 * wave(t, 0.17), mouth: 1 })}${words.map((w, i) => t > b.said + (i / 6) * (b.end - b.said) ? at([300, 1640, 340, 1650, 300, 1560][i], [220, 200, 560, 500, 900, 880][i], 1 + 0.08 * wave(t, 0.13, i), lit(0, 0, w.length > 5 ? 100 : 150, i % 2 ? LIME : "#fff", w), (i % 2 ? 1 : -1) * 8) : "").join("")}`);
  },
  bigger(t) { return `<rect width="1920" height="1080" fill="#efe3c6"/><rect x="30" y="30" width="1860" height="1020" fill="none" stroke="#8a7350" stroke-width="5"/>${Terry(t, 860, 1900, 2.45, { left: 20, right: 20, holds: "", look: 0.9, lids: -1 })}${Pig(t, 1640, 1010, 0.5, { look: 0, left: 8, right: 8 })}${plain(76, 1020, 34, "#5b4527", "Terry, not to scale", 'font-style="italic"')}`; },
  hardware: (t) => body(t),
  nobody2(t) { return cam(960, 560, 1.08, `${body(t)}${Pig(t, 1700, 1150, 0.95, { look: -0.9, left: 74, right: 8 })}`); },
  indrawer(t, b) {
    const cable = (i: number) => `<path d="M${rnd(i, 91) * 1920}-20q${(rnd(i, 92) - 0.5) * 900} ${400 + wave(t, 1.3, i) * 40} ${(rnd(i, 93) - 0.5) * 700} 1140" fill="none" stroke="${["#3a3540", "#5a2a4a", "#2a4a5a"][i % 3]}" stroke-width="26"/>`;
    return shake(t, b.start, 5, 9, `<rect width="1920" height="1080" fill="#07030a"/>${[0, 1, 2, 3, 4].map(cable).join("")}<path d="M0 0h1920v${40 + 20 * wave(t, 1.2)}H0z" fill="#ffe69a" opacity=".5"/>${at(960, 1500, 1.9, terry({ mouth: mouth("terry", t), look: wave(t, 0.4), lids: 0, tilt: 4 * wave(t, 0.23), left: 20, right: 20 }))}<rect width="1920" height="1080" fill="#07030a" opacity="${0.25 + 0.2 * Math.abs(wave(t, 0.34))}"/>${[5, 6, 7].map(cable).join("")}${lit(960, 1030, 40, "#fff", "Dramatic reconstruction")}`);
  },
  weekend(t) {
    return `<rect width="1920" height="1080" fill="#6d3f5f"/><g fill="#7d4c6e">${Array.from({ length: 12 }, (_, i) => `<rect x="${i * 160}" width="80" height="620"/>`).join("")}</g><rect x="620" y="620" width="1180" height="460" fill="#8a5a3c" stroke="${INK}" stroke-width="10"/><rect x="680" y="650" width="1060" height="280" fill="#3a2230" stroke="${INK}" stroke-width="9"/>${Terry(t, 1210, 1180, 0.95, { left: 20, right: 20, holds: "", look: -0.9, lids: 0, tilt: -6 })}<path d="M650 850h1120v240H650z" fill="#a8734a" stroke="${INK}" stroke-width="10"/><rect x="1100" y="930" width="220" height="38" rx="19" fill="${GOLD}" stroke="${INK}" stroke-width="8"/>${Pig(t, 330, 1040, 1.15, { look: 0.9 })}`;
  },
  tokens(t, b) {
    const gone = word("tokens", "You had") - 0.1, left = 1 - seg(t, b.said + 1, gone - b.said - 0.6);
    const drape = Array.from({ length: 7 }, (_, i) => `<path d="M-50 ${120 + i * 150}q500 ${wave(t, 4, i) * 120} 1000 0t1000 0" fill="none" stroke="url(#gilt)" stroke-width="${60 - i * 6}" opacity=".16"/>`).join("");
    return `<rect width="1920" height="1080" fill="#0c0508"/>${drape}<circle cx="1300" cy="520" r="520" fill="url(#halo)" opacity=".4"/>${cam(960 + 20 * wave(t, 8), 540, 1.02 + 0.06 * seg(t, b.start, 6), `${at(560, 1240, 1.5, terry({ mouth: mouth("terry", t), look: 0.7, lids: 1 - Math.abs(wave(t, 6)) > 0.5 ? 1 : 0, tilt: -13 + 3 * wave(t, 3), left: 10, right: 130 }), -5)}<g transform="translate(1330 560)"><path d="M-54-300h108v80h-108z" fill="url(#gilt)" stroke="${INK}" stroke-width="8"/><path d="M-70-220h140l80 90v320q0 40-40 40h-220q-40 0-40-40v-320z" fill="#ffe3ee" fill-opacity=".25" stroke="#fff" stroke-width="9" ${L}/><clipPath id="flask"><path d="M-70-220h140l80 90v320q0 40-40 40h-220q-40 0-40-40v-320z"/></clipPath><rect clip-path="url(#flask)" x="-160" y="${230 - 330 * left}" width="320" height="340" fill="${LIME}" opacity=".85"/><path d="M-110-90v240" stroke="#fff" stroke-width="12" opacity=".5" ${L}/>${lit(0, 60, 52, "#fff", "TOKENS")}</g>`)}
      ${t < gone ? fade(seg(t, word("tokens", "Tokens") + 0.1, 0.6), `${big(1330, 900, 62, "#fff", "Tokens")}${plain(1330, 950, 32, "#d9c79a", "pour machine")}`) : `${big(1330, 910, 62, "#fff", "You had some.")}`}${plain(960, 1050, 24, "#8d6d83", "Not a real sponsor")}`;
  },
  limit(t) { return `<rect width="1920" height="1080" fill="#2456c4"/>${big(960, 330, 118, "#fff", "Back soon")}<g transform="translate(560 420)"><rect width="800" height="60" rx="30" fill="#17398a"/><rect width="800" height="60" rx="30" fill="#ff5a4a"/>${big(400, 43, 34, "#fff", "LIMIT REACHED")}</g>${plain(960, 545, 38, "#cfe0ff", "Resets in 4 h 59 min")}${Pig(t, 960, 1290, 0.95, { look: 0 })}`; },
  whosleep(t, b) {
    const cup = (x: number, y: number, i: number) => at(x, y, 0.9, `<path d="M-40-60h80l-8 100h-64z" fill="#fff" stroke="${INK}" stroke-width="7" ${L}/><path d="M-37-24h74l-3 34h-68z" fill="${ROSE}" stroke="${INK}" stroke-width="5"/><path d="M-46-60h92v-16h-92z" fill="#3a1531" stroke="${INK}" stroke-width="6"/>`, i * 17 % 30 - 15);
    return shake(t, b.start, 3, 10, `<rect width="1920" height="1080" fill="#2b0b22"/>${Terry(t, 960, 1330, 1.75, { left: 160, right: 160, holds: "", lids: 0, tilt: 5 * wave(t, 0.2), look: wave(t, 0.12) })}${Array.from({ length: 22 }, (_, i) => cup(60 + (i % 11) * 180 + (i > 10 ? 80 : 0), i > 10 ? 1040 : 960, i)).join("")}`);
  },
  fans(t, b) { return close(t, "pig", { a: { look: 0.6 } }, seg(t, b.start, 2.5)); },
  havefans(t, b) {
    const spin = (x: number, y: number, s: number, k: number) => `<g transform="translate(${x} ${y + 14 * wave(t, 0.7, k)}) scale(${s})"><path d="M0 60v240" stroke="${INK}" stroke-width="22" ${L}/><path d="M0 60v240" stroke="#cfc6d6" stroke-width="10" ${L}/><circle r="104" fill="#fff" fill-opacity=".25" stroke="${INK}" stroke-width="10"/><g transform="rotate(${t * 700 + k * 50})" fill="${[PINK, LIME, GOLD][k % 3]}" stroke="${INK}" stroke-width="6">${[0, 120, 240].map((a) => `<path d="M0 0q-60-40-30-86 60-6 40 60z" transform="rotate(${a})"/>`).join("")}</g><circle r="16" fill="${INK}"/><circle r="104" fill="none" stroke="#fff" stroke-width="4"/></g>`;
    const heart = Array.from({ length: 14 }, (_, i) => { const p = (t * 0.5 + rnd(i, 95)) % 1; return `<path transform="translate(${rnd(i, 96) * 1920} ${1000 - p * 900}) scale(${0.6 + rnd(i, 97)})" d="M0 20C-40-10-30-40-12-40-4-40 0-30 0-30S4-40 12-40C30-40 40-10 0 20z" fill="${ROSE}" stroke="${INK}" stroke-width="5" opacity="${1 - p}"/>`; }).join("");
    const sign = (x: number, y: number, s: string, r: number) => at(x, y + 10 * wave(t, 0.8, x), 1, `<path d="M0 40v220" stroke="${INK}" stroke-width="16"/><rect x="-150" y="-60" width="300" height="116" rx="8" fill="#fff" stroke="${INK}" stroke-width="8"/>${big(0, 20, 50, "#ee4a90", s)}`, r);
    return `${theatre(t, 0.1)}<circle cx="960" cy="380" r="700" fill="url(#halo)" opacity="${0.8 * seg(t, b.start, 0.5)}"/>${Terry(t, 960, 830, 0.95, { left: 60, right: 60, holds: "", lids: -1, tilt: 8 })}${heart}${spin(260, 640, 1.15, 0)}${spin(1650, 620, 1.2, 1)}${spin(620, 790, 0.9, 2)}${spin(1300, 800, 0.9, 4)}${sign(450, 800, "TERRY", -6)}${sign(1480, 820, "MARRY ME", 5)}${crowd(t, 1.5)}`;
  },
  stampede(t, b) { return herd(t, b.start); },
  inside(t) { return herd(t, scenes.stampede.start, `<g transform="translate(${mix(-500, 960, seg(t, scenes.inside.start - 0.2, 1)) + wave(t, 2.1) * 26} ${960 + wave(t, 0.33) * 7}) rotate(${wave(t, 0.4) * 1.4}) scale(1.75)">${jeep(t)}</g>`); },
  someone(t, b) {
    const n = word("someone", "Open Ham") - 0.1, w = word("someone", "And the Sloppy") - 0.1;
    if (t > w) return `${lights(1)}${fade(seg(t, w, 0.8), telephone(t, -9))}${fade(seg(t, word("someone", "Telephone") - 0.1, 0.6), label)}`;
    return `${lights(seg(t, b.start, 0.6))}${fade(seg(t, b.said - 0.3, 0.6) * (1 - seg(t, n - 0.3, 0.3)), `${big(960, 520, 120, GOLD, "Made for Someone")}${plain(960, 600, 40, BLUSH, "Built to help a person, or a community")}`)}${fade(seg(t, n, 0.5), `<g transform="translate(720 220)"><rect x="-20" y="-20" width="520" height="400" rx="12" fill="url(#gilt)" stroke="${INK}" stroke-width="8"/><svg width="480" height="360" viewBox="0 0 480 360">${art.ham(t)}</svg></g>${big(960, 700, 62, GOLD, "OpenHamClock")}${plain(960, 756, 32, BLUSH, "Carries on for radio amateurs where the much-loved HamClock leaves off")}`)}`;
  },
  band(t, b) {
    const say = t > b.said - 0.15;
    return `<rect width="1920" height="1080" fill="#170713"/><circle cx="960" cy="560" r="800" fill="url(#halo)" opacity=".22"/>${pit(t, 1.55, say ? 0 : 1, true)}${say ? `<g transform="translate(${mix(-500, 330, seg(t, b.said - 0.15, 0.2))} 0)">${at(0, 1100, 1.1, terry({ mouth: mouth("terry", t), look: 1, lids: 0, right: 92, left: 8, tilt: 8 }))}<path d="M-92 408l66 34M100 408l-66 34" stroke="${LIME}" stroke-width="15" ${L}/></g>` : ""}`;
  },
  puddle(t) {
    const duck = (x: number, k: number) => at(x, 925 + 5 * wave(t, 1.6, k), 0.9, `<path d="M-46 0q-6-34 26-32 14-44 48-26 12 12 6 28 18 0 14 16-14 34-52 32t-42-18z" fill="${GOLD}" stroke="${INK}" stroke-width="7" ${L}/><path d="M34-34l20 4-18 10z" fill="#ff8a2a" stroke="${INK}" stroke-width="4"/><circle cx="20" cy="-40" r="4.500" fill="${INK}"/>`);
    return `${lights(1)}<path d="M930-20L520 1080h880L990-20z" fill="url(#beam)" opacity=".7"/><ellipse cx="1180" cy="960" rx="560" ry="76" fill="#7fd4f0" stroke="${INK}" stroke-width="8"/><ellipse cx="1130" cy="945" rx="300" ry="30" fill="#c4f0ff" opacity=".7"/>${Terry(t, 1180, 960, 0.95, { left: 10, right: 10, holds: "", look: -0.6, lids: 0, tilt: -4 })}${duck(900, 0)}${duck(1490, 0.6)}${tears(t, 1180, 960, 0.95)}${Pig(t, 520, 960, 0.95, { look: 0.8, right: 150, holds: umbrella })}`;
  },
  memoriam(t, b) { return mourn(t, `${fade(seg(t, b.said - 0.2, 0.8), `${big(960, 500, 130, "#e9dfe6", "In memoriam")}${plain(960, 580, 40, "#a89aa4", "2026")}`)}`); },
  lost1: (t) => lost(t, "lost1", "The weekend", "2026, briefly", `<rect x="-150" y="-150" width="300" height="300" rx="16" fill="#f3eef2" stroke="${INK}" stroke-width="9"/><rect x="-150" y="-150" width="300" height="76" fill="#8a8088" stroke="${INK}" stroke-width="9"/>${big(-72, 60, 66, INK, "SAT")}${big(76, 60, 66, INK, "SUN")}<path d="M-140-66L140 146M140-66L-140 146" stroke="#5a5058" stroke-width="16" ${L}/>`),
  lost2: (t) => lost(t, "lost2", "The semicolon", "Found on Wednesday. Line 4.", `<path d="M-60 0q-150-120-190-30 70 10 60 70 70-20 130 0zM60 0q150-120 190-30-70 10-60 70-70-20-130 0z" fill="#fff" stroke="${INK}" stroke-width="8" ${L}/><ellipse cy="-168" rx="70" ry="17" fill="none" stroke="#fff" stroke-width="12"/>${big(0, 90, 330, "#fff", ";", `text-anchor="middle" stroke="${INK}" stroke-width="16" paint-order="stroke"`)}`),
  lost3: (t) => lost(t, "lost3", "Port 3000", "Already in use. By you.", `<rect x="-130" y="-160" width="260" height="320" rx="30" fill="#f3eef2" stroke="${INK}" stroke-width="10"/><g fill="${INK}"><rect x="-62" y="-70" width="24" height="84" rx="8"/><rect x="38" y="-70" width="24" height="84" rx="8"/><path d="M-30 86a30 30 0 0 1 60 0z"/></g>${big(0, -98, 40, "#8a8088", ":3000")}`),
  lost4: (t) => lost(t, "lost4", "“Quick question”", t > word("lost4", "It was not") - 0.1 ? "2:00 pm to 6:45 pm" : "", `<path d="M-180-120h360q26 0 26 26v140q0 26-26 26h-210l-80 70v-70h-70q-26 0-26-26v-140q0-26 26-26z" fill="#f3eef2" stroke="${INK}" stroke-width="10" ${L}/>${big(0, -30, 44, INK, "got 2 mins")}${big(0, 28, 44, INK, "for a quick q?")}`),
  knew(t, b) { return shake(t, b.said, 4, 5, mourn(t, `${Terry(t, 960, 1300, 1.7, { left: 130, right: 130, holds: "", lids: 1, tilt: 9 * wave(t, 0.9), look: 0 })}${tears(t, 960, 1300, 1.7, true)}`)); },
  worlds: (t) => planets(t),
  beamng: (t) => reveal(t, "beamng", "Beam N G", (u) => `<g transform="scale(1.792)">${art.roads(u)}</g>`, "BeamNG.Earth", "Whole Worlds: TecnaGamer/BeamNG.Earth"),
  fullsize: (t) => drive(t), arewe: (t) => drive(t), always: (t) => drive(t),
  fine(t) { return `${SHOTS.games(Math.max(t, scenes.games.end + 0.6), scenes.games)}${at(1010, 1010, 0.8, "")}<g transform="translate(1010 ${mix(760, 560, pop((t - scenes.fine.start) / 0.3))}) rotate(${wave(t, 0.8) * 9})"><path d="M0 260V60" stroke="${INK}" stroke-width="66" ${L}/><path d="M0 260V60" stroke="#ee4a90" stroke-width="50" ${L}/><path d="M-40 40q-14-60 20-66l4-50q26-10 30 20l-2 34q40 4 34 30t-14 40q-34 16-72-8z" fill="#fff" stroke="${INK}" stroke-width="8" ${L}/></g>${arrive(t, scenes.fine.said, 1290, 520, `<path d="M-130-60h260q20 0 20 20v70q0 20-20 20h-190l-70 50 14-50h-14q-20 0-20-20v-70q0-20 20-20z" fill="#fff" stroke="${INK}" stroke-width="8" ${L}/>${big(0, 16, 50, INK, "I’m fine!")}`, 3)}`; },
  door(t) { return gate(t); }, says: (t) => gate(t), oink: (t) => gate(t), moo: (t) => gate(t), install: (t) => gate(t),
  could: (t) => because(t),
  tabernetes: (t) => reveal(t, "tabernetes", "Taber", (u) => `<g transform="scale(1.792) translate(0 -24)">${art.tabsmall(u)}</g>`, "Tabernetes", "Because They Could: fzakaria/tabernetes"),
  closeone(t) { return `${SHOTS.tabs(scenes.tabs.end, scenes.tabs)}${Pig(t, 330, 1200, 1.3, { look: 0.9, right: 80 })}${pointer(mix(560, 1230, seg(t, scenes.closeone.said, 0.5)), mix(700, 300, seg(t, scenes.closeone.said, 0.5)))}`; },
  needit(t, b) { return shake(t, b.said, 2.4, 16, `<rect width="1920" height="1080" fill="#3a6ad8"/>${wall400(400)}${Terry(t, 960, 1330, 1.75, { left: -28, right: -28, holds: "", lids: 0, tilt: 7 * wave(t, 0.25), mouth: 1 })}<g transform="translate(700 700)">${art.tab(0, 0, 520, t, 1, "#fff", "♪ untitled (37)")}</g>`); },
  which(t, b) { return `<rect width="1920" height="1080" fill="#3a6ad8"/>${wall400(400)}${Pig(t, 960, 1330, 1.7, { look: wave(t, 1.6), lids: 0.55 })}<title>${b.start}</title>`; },
  music(t, b) {
    const shut = b.end + 0.75, k = clamp((t - shut) / 0.05), near = seg(t, b.end, 0.6);
    if (k) return `<rect width="1920" height="1080" fill="#3a6ad8"/>${Terry(t, 960, 1010, 0.8, { left: 6, right: 6, holds: "", look: 0, lids: 0, tilt: 0 })}${pointer(1180, 330)}`;
    const notes = Array.from({ length: 7 }, (_, i) => { const p = (t * 0.8 + i / 7) % 1; return big(1000 + (i % 3 - 1) * 130 + 30 * wave(t, 1, i), 300 - p * 230, 80, [LIME, GOLD, "#fff"][i % 3], i % 2 ? "♪" : "♫", `${mid} opacity="${1 - p}"`); }).join("");
    return `<rect width="1920" height="1080" fill="#3a6ad8"/>${wall400(400)}${Terry(t, 380, 1130, 1.1, { left: 6, right: 6, holds: "", look: 0.9, lids: 0, tilt: 6 })}<g transform="translate(720 260) rotate(${wave(t, 0.87) * 3} 260 180)">${art.tab(0, 0, 560, t, 1.6, "#fff", "♪ untitled (37)")}</g>${notes}${pointer(mix(1700, 975, near), mix(900, 276, near))}`;
  },
  found(t, b) { return `<rect width="1920" height="1080" fill="#3a6ad8"/>${cam(960, mix(540, 640, seg(t, b.start, 1.4)), 1 + 0.5 * seg(t, b.start, 1.4), `${Terry(t, 960, 1010, 0.8, { left: 6, right: 6, holds: "", look: 0, lids: 0, tilt: 0 })}`)}`; },
  midnight(t, b) { return stage(t, { hats: t > b.start + 0.3, joy: 1, a: { left: t > word("midnight", "Trotters") ? 150 : 8, right: 8 }, b: { left: 150, right: t > word("midnight", "Everybody") ? 150 : 24, lids: 0, holds: "" }, back: `${clock(t)}` }); },
  ten: (t) => countdown(t), sevenp: (t) => countdown(t), right2: (t) => countdown(t), three: (t) => countdown(t), zero: (t) => countdown(t),
  hadroof: (t) => SHOTS.roof(t, scenes.roof), deposit: (t) => SHOTS.roof(t, scenes.roof),
  right3(t) { return SHOTS.goodnight(t, scenes.goodnight); },
};

const title26 = `${lit(960, 350, 84, "#fff", "The")}${lit(960, 450, 104, GOLD, "Sloppies")}${lit(960, 530, 60, LIME, "2026")}`;
const lights = (o: number) => `<rect width="1920" height="1080" fill="#170713" opacity="${o}"/><circle cx="960" cy="470" r="900" fill="url(#halo)" opacity="${0.16 * o}"/>`;
const telephone = (t: number, from: number) => frame(370, 120, 1180, 640, captions(from < 0 ? 0 : clamp((t - from) * 15, 0, 200), t > scenes.parent.start && t < from ? (((t * 0.5) % 1) < 0.55 ? wave(t, 0.09) * 5 : 0) : 0));
const label = `${plain(960, 876, 40, BLUSH, "Made for Someone")}${big(960, 948, 54, GOLD, "Telephone and Conversation Transcriber")}${plain(960, 996, 27, "#d9a9c3", "andygmassey/telephone-and-conversation-transcriber")}${statuette(1740, 1000, 380)}`;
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
  const a = scenes.fullsize.start, out = seg(t, word("fullsize", "At full size") - 0.2, 1.4), far = seg(t, scenes.always.said + 0.8, 1.6), spin = (t - a) * 9;
  const R = 1500, hills = Array.from({ length: 46 }, (_, i) => { const h = 60 + rnd(i, 41) * 170; return `<g transform="rotate(${i * 7.83 - spin})"><path d="M-150-${R - 14}L-40-${R + h}l34 40 50-${20 + rnd(i, 42) * 50}L160-${R - 14}z" fill="${rnd(i, 43) > 0.5 ? "#7a8f62" : "#8f8a6e"}" stroke="${INK}" stroke-width="7" ${L}/>${h > 160 ? `<path d="M-62-${R + h * 0.8}L-40-${R + h}l18 21z" fill="#fff"/>` : ""}</g>`; }).join("");
  const trees = Array.from({ length: 80 }, (_, i) => `<g transform="rotate(${i * 4.5 - spin * 1.0 + 2}) translate(0 -${R - 30}) scale(${0.7 + rnd(i, 44) * 0.6})"><path d="M0 8v-26" stroke="${INK}" stroke-width="8"/><path d="M-22-14L0-74l22 60z" fill="#3f7a4a" stroke="${INK}" stroke-width="5" ${L}/></g>`).join("");
  const world = `<g><circle r="${R}" fill="#5f9e58" stroke="${INK}" stroke-width="10"/><circle r="${R - 46}" fill="none" stroke="#4a4550" stroke-width="56"/><circle r="${R - 46}" fill="none" stroke="#fff" stroke-width="5" stroke-dasharray="40 34" stroke-dashoffset="${spin * 26.18}"/><circle r="${R - 90}" fill="#6fb0dc"/>${[[-300, -900, 420], [500, -500, 380], [-500, 200, 460], [300, 700, 400]].map(([x, y, r]) => `<g transform="rotate(${-spin})"><path d="M${x - r} ${y}q${r * 0.3}-${r} ${r}-${r * 0.7}t${r * 0.8} ${r * 0.8}-${r * 0.9} ${r * 0.5}-${r * 0.9}-${r * 0.6}z" fill="#5f9e58"/></g>`).join("")}</g>`;
  const z = mix(mix(1.25, 0.8, out), 0.2, far);
  const both = art.car(t, `<g transform="translate(-86 -34) scale(.4)">${pig({ mouth: mouth("pig", t), look: 0.7, lids: 0.5 })}</g><g transform="translate(40 -34) scale(.36)">${terry({ mouth: mouth("terry", t), look: -0.4 })}</g>`);
  return `<rect width="1920" height="1080" fill="#8fd0f0"/>${Array.from({ length: 7 }, (_, i) => `<g transform="translate(${((i * 330 - t * 26 + 4000) % 2300) - 180} ${110 + rnd(i, 47) * 250}) scale(${0.7 + rnd(i, 48) * 0.6})" fill="#fff" opacity=".9"><circle r="46"/><circle cx="50" cy="10" r="36"/><circle cx="-50" cy="12" r="32"/></g>`).join("")}
    <g transform="translate(960 ${mix(850, 560, far)}) scale(${z})"><g transform="translate(0 ${mix(R - 20, 0, far)})">${hills}${world}${trees}<g transform="translate(0 -${R - 12}) rotate(${wave(t, 0.7) * 1.5}) scale(1.5)">${both}</g></g></g>
    ${fade(seg(t, a + 0.4, 0.6) * (1 - clamp(far * 6)), `${lit(960, 130, 76, GOLD, "BeamNG.Earth")}${lit(960, 182, 30, "#fff", "TecnaGamer/BeamNG.Earth")}`)}${fade(clamp(far * 3 - 1), lit(960, 130, 62, "#fff", "You are here"))}`;
}
/** The gold ball, on its way down. */
const ball = (y: number, inside: string) => `<path d="M960-20V${y - 230}" stroke="${GOLD}" stroke-width="12"/><circle cx="960" cy="${y}" r="246" fill="url(#gilt)" stroke="${INK}" stroke-width="10"/><g stroke="#b97900" stroke-width="4" fill="none" opacity=".7">${[60, 130, 200].map((r) => `<ellipse cx="960" cy="${y}" rx="${r}" ry="242"/>`).join("")}${[-150, -75, 0, 75, 150].map((d) => `<path d="M${960 - Math.sqrt(242 ** 2 - d * d)} ${y + d}h${2 * Math.sqrt(242 ** 2 - d * d)}"/>`).join("")}</g>${inside}`;
const clock = (t: number) => { const k = scenes.midnight; return `<circle cx="960" cy="420" r="480" fill="url(#halo)" opacity=".5"/><g transform="translate(960 440)"><circle r="230" fill="#fff" stroke="url(#gilt)" stroke-width="26"/><circle r="244" fill="none" stroke="${INK}" stroke-width="7"/>${Array.from({ length: 12 }, (_, i) => `<path transform="rotate(${i * 30})" d="M0-206v${i % 3 ? 22 : 40}" stroke="${INK}" stroke-width="${i % 3 ? 8 : 14}" ${L}/>`).join("")}<path d="M0 0v-120" transform="rotate(${mix(-1.6, -0.1, seg(t, k.start, k.dur))})" stroke="${INK}" stroke-width="18" ${L}/><path d="M0 0v-176" transform="rotate(${mix(-20, -1, (t - k.start) / k.dur)})" stroke="${INK}" stroke-width="11" ${L}/><path d="M0 26v-206" transform="rotate(${Math.floor((t - k.start) * 2) * 30})" stroke="${ROSE}" stroke-width="6" ${L}/><circle r="15" fill="${ROSE}" stroke="${INK}" stroke-width="6"/></g>`; };
const TICKS: [string, string, number][] = [["ten", "Ten", 10], ["ten", "Nine", 9], ["ten", "Eight", 8], ["ten", "SIX", 6], ["sevenp", "Seven", 7], ["right2", "Seven", 7], ["right2", "Six", 6], ["right2", "Five", 5], ["right2", "Four", 4], ["three", "Three", 3], ["three", "Two", 2], ["three", "One", 1], ["zero", "ZERO", 0]];
function countdown(t: number) {
  const ticks = TICKS.map(([id, w, n]) => ({ n, when: word(id, w) - 0.05 })), now = ticks.filter((k) => t >= k.when).at(-1);
  const from = ticks[0].when, to = scenes.newyear.start, y = mix(-120, 440, clamp((t - from) / (to - from - 0.8)));
  const calm = (t > scenes.three.start && t < scenes.zero.start) || (t > scenes.sevenp.start && t < scenes.right2.start), oops = t > word("ten", "SIX") && t < scenes.right2.start, k = now ? pop((t - now.when) / 0.3) : 0;
  const s = stage(t, { hats: true, play: true, joy: 1.1, dim: 0.15, a: { left: 10, right: calm ? 150 : 120, lids: 0.45 }, b: { left: 150, right: 150, lids: calm ? 0 : -1, holds: "" }, back: `<circle cx="960" cy="${y}" r="560" fill="url(#halo)" opacity=".55"/>${ball(y, "")}` });
  return `${cam(960, 540, 1 + 0.05 * (now ? Math.max(0, 1 - (t - now.when) / 0.4) : 0), s)}${now ? at(960, 640, mix(0.6, 1, k), lit(0, 0, 420, now.n < 4 ? LIME : "#fff", String(now.n)) + (oops && now.n === 6 ? `<path d="M-170-330L170 40M170-330L-170 40" stroke="#d3202f" stroke-width="40" ${L}/>` : "")) : ""}${confetti(t, 26)}`;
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
const WIPES = ["born", "mark", "rules", "flyline", "hardware", "drawer", "sleep", "worlds", "games", "door", "could", "midnight"].map((id) => scenes[id].start);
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
