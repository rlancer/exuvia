/**
 * The Sloppies 2026: a page that is a pure function of time. `seek(t)` puts everything where it belongs at second `t`.
 * It is laid out by audio/timings.json once the lines are voiced, and by an estimate of them until then.
 */
import script from "../script.json";
import { pig, terry, runner, INK, LIME, GOLD, PINK, type Pose } from "./cast";
import { beam, birds, captions, ceiling, confetti, crowd, defs, frame, rnd, theatre, wave } from "./set";

const stage = document.getElementById("stage")!;
const timings: Record<string, { duration: number }> = await fetch("../audio/timings.json").then((r) => (r.ok ? r.json() : {})).catch(() => ({}));

interface Beat { start: number; said: number; end: number; dur: number; who: string }
const scenes: Record<string, Beat> = {};
let total = 0;
for (const s of script.segments as { id: string; who: string; text: string; pad: number; lead?: number }[]) {
  const lead = s.lead ?? script.lead, long = timings[s.id]?.duration ?? s.text.split(/\s+/).length / 2.55;
  scenes[s.id] = { start: total, said: total + lead, end: total + lead + long, dur: lead + long + s.pad, who: s.who };
  total += lead + long + s.pad;
}

const at = (x: number, y: number, s: number, what: string) => `<g transform="translate(${x} ${y}) scale(${s})">${what}</g>`;
const text = (x: number, y: number, size: number, fill: string, s: string, more = 'text-anchor="middle"') => `<text class="b" x="${x}" y="${y}" font-size="${size}" fill="${fill}" ${more}>${s}</text>`;
const plain = (x: number, y: number, size: number, fill: string, s: string, more = 'text-anchor="middle"') => `<text class="h" x="${x}" y="${y}" font-size="${size}" fill="${fill}" font-weight="500" ${more}>${s}</text>`;
const microphone = `<g transform="translate(6 176) rotate(180)"><path d="M-9 0h18l-4 78h-10z" fill="#3a1531" stroke="${INK}" stroke-width="6"/><circle cy="94" r="25" fill="${GOLD}" stroke="${INK}" stroke-width="6"/><path d="M-22 88h44M-20 102h40" stroke="#b97900" stroke-width="4"/></g>`;
const envelope = `<g transform="translate(6 190) rotate(150)"><rect x="-74" y="-48" width="148" height="96" rx="6" fill="#fff" stroke="${INK}" stroke-width="7"/><path d="M-74-44L0 14 74-44" fill="none" stroke="${INK}" stroke-width="7"/><circle cy="12" r="17" fill="${GOLD}" stroke="${INK}" stroke-width="5"/></g>`;

const hosts = (t: number, a: Pose, b: Pose, x = [610, 1310], s = 0.93) => `<ellipse cx="${x[0]}" cy="866" rx="250" ry="34" fill="url(#pool)"/><ellipse cx="${x[1]}" cy="866" rx="250" ry="34" fill="url(#pool)"/>${at(x[0], 862 + wave(t, 3) * 2, s, pig(a))}${at(x[1], 862 + wave(t, 1.1) * 5, s, terry(b))}`;

/** The pictures the film is made of. So far the ones the look is judged by. */
const SHOTS: Record<string, (t: number) => string> = {
  hello: (t) => `${theatre(t)}${beam(330, 430, 250, 0.8)}${beam(1590, 1490, 250, 0.8)}
    ${text(960, 330, 112, "#fff", "The", `text-anchor="middle" stroke="${INK}" stroke-width="16" paint-order="stroke"`)}${text(960, 450, 132, GOLD, "Sloppies", `text-anchor="middle" stroke="${INK}" stroke-width="18" paint-order="stroke"`)}${text(960, 540, 72, LIME, "2026", `text-anchor="middle" stroke="${INK}" stroke-width="14" paint-order="stroke"`)}${plain(960, 600, 34, "#ffe3ee", "Presented by exuvia")}
    ${hosts(t, { left: 10, right: 32, mouth: 0, look: 0.6 }, { left: 128, right: 20, mouth: 0.9, look: -0.5, tilt: -4, holds: microphone }, [430, 1490])}${crowd(t, 0.4)}`,
  birdsong: (t) => `${theatre(t, 0.18)}${beam(1500, 1190, 480, 0.6)}${frame(760, 172, 860, 560, birds(t))}
    ${at(420, 862, 0.93, pig({ right: 72, left: 8, mouth: 0.5, look: 0.9, holds: envelope }))}
    <g transform="translate(1190 812)"><rect x="-360" y="-62" width="720" height="118" rx="12" fill="${INK}" stroke="url(#gilt)" stroke-width="7"/>${text(0, 10, 58, GOLD, "Birdsong")}${plain(0, 42, 24, "#ffe3ee", "Field Notes. dopeytree/birdsong")}</g>${crowd(t, 0.2)}`,
  stampede: (t) => {
    const herd = (n: number, y: number, h: number, s: number, k: number) => Array.from({ length: n }, (_, i) => ({ x: 90 + rnd(i, k) * 1700, y: y + rnd(i, k + 1) * h, i })).sort((a, b) => a.y - b.y).map((o) => runner(o.x, o.y, s, t * 2.6 + rnd(o.i, 9), o.i % 5 ? PINK : "#ffc0d8")).join("");
    return `<rect width="1920" height="1080" fill="#ffaccd"/><rect y="150" width="1920" height="232" fill="#ffe3ee"/><rect y="500" width="1920" height="520" fill="#ffe3ee"/>
      ${text(80, 112, 62, INK, "A thousand stars in the first week", "")}${text(1840, 112, 62, INK, "2025: 10", 'text-anchor="end"')}${herd(10, 260, 100, 0.95, 21)}${text(1840, 466, 62, INK, "2026: 160", 'text-anchor="end"')}${herd(160, 590, 415, 0.95, 31)}
      <rect y="1020" width="1920" height="60" fill="#ffaccd"/>${plain(80, 1060, 25, INK, "AI-built and AI-heavy projects by the year they were created, by calendar day 7, counting stars they still had on 28 December 2026.", "")}`;
  },
  parent: (t) => `<rect width="1920" height="1080" fill="#170713"/><circle cx="960" cy="470" r="900" fill="url(#halo)" opacity=".16"/>${frame(370, 120, 1180, 640, captions(999))}
    ${plain(960, 876, 40, "#ffe3ee", "Made for Someone")}${text(960, 948, 54, GOLD, "Telephone and Conversation Transcriber")}${plain(960, 996, 27, "#d9a9c3", "andygmassey/telephone-and-conversation-transcriber")}`,
  midnight: (t) => `${theatre(t, 0.3)}${beam(260, 960, 420, 0.7)}${beam(1660, 960, 420, 0.7)}<circle cx="960" cy="420" r="560" fill="url(#halo)" opacity=".55"/>
    <path d="M960 0v160" stroke="${GOLD}" stroke-width="12"/><circle cx="960" cy="396" r="246" fill="url(#gilt)" stroke="${INK}" stroke-width="10"/>
    <g stroke="#b97900" stroke-width="4" fill="none" opacity=".7">${[60, 130, 200].map((r) => `<ellipse cx="960" cy="396" rx="${r}" ry="242"/>`).join("")}${[-150, -75, 0, 75, 150].map((d) => `<path d="M${960 - Math.sqrt(242 ** 2 - d * d)} ${396 + d}h${2 * Math.sqrt(242 ** 2 - d * d)}"/>`).join("")}</g>
    ${text(960, 500, 290, "#fff", "3", `text-anchor="middle" stroke="${INK}" stroke-width="26" paint-order="stroke"`)}
    ${hosts(t, { hat: true, left: 12, right: 150, mouth: 0.35, lids: 0.45 }, { hat: true, left: 150, right: 150, mouth: 1, lids: -1, tilt: 5 }, [430, 1490])}${crowd(t, 1)}${confetti(t)}`,
  skylight: (t) => `${ceiling(t)}<path d="M0 0h1920v1080H0zM120 90v900h1680V90z" fill="#1d0a18" fill-rule="evenodd" opacity=".96"/><path d="M0 0l120 90M1920 0l-120 90M0 1080l120-90M1920 1080l-120-90" stroke="#3d1a33" stroke-width="5"/>
    ${text(170, 905, 96, GOLD, "Skylight", "")}${plain(174, 952, 30, "#ffe3ee", "Diamond of the Year. cpaczek/skylight", "")}`,
};

function film(t: number) {
  const shot = new URLSearchParams(location.search).get("shot") ?? "hello";
  stage.innerHTML = defs + SHOTS[shot](t);
}
await Promise.all(["40px Bowlby", "500 40px Hanken"].map((f) => document.fonts.load(f)));
Object.assign(window, { FILM: { total, scenes, poster: 0 }, SHOTS: Object.keys(SHOTS), show: (name: string, t: number) => { stage.innerHTML = defs + SHOTS[name](t); }, seek: film, READY: true });
