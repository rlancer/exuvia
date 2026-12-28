/** The theatre, and what is shown in its gold frame. Every picture of a project is our own drawing of the idea, not its artwork. */
import { GOLD, INK, LIME, PINK, ROSE, guest } from "./cast";

export const wave = (t: number, every: number, at = 0) => Math.sin(((t + at) / every) * Math.PI * 2);
export const rnd = (i: number, k = 1) => { const x = Math.sin(i * 127.1 + k * 311.7) * 43758.5453; return x - Math.floor(x); };

export const defs = `<defs>
  <linearGradient id="wall" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#1c0617"/><stop offset="1" stop-color="#5c1a48"/></linearGradient>
  <linearGradient id="gilt" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#ffe69a"/><stop offset=".45" stop-color="#ffc933"/><stop offset="1" stop-color="#b97900"/></linearGradient>
  <linearGradient id="beam" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff2c8" stop-opacity=".55"/><stop offset="1" stop-color="#fff2c8" stop-opacity="0"/></linearGradient>
  <linearGradient id="floor" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#8c2f6b"/><stop offset="1" stop-color="#2b0b22"/></linearGradient>
  <linearGradient id="velvet" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#8f1246"/><stop offset=".5" stop-color="#d92d72"/><stop offset="1" stop-color="#8f1246"/></linearGradient>
  <radialGradient id="pool"><stop offset="0" stop-color="#ffb9d6" stop-opacity=".75"/><stop offset="1" stop-color="#ffb9d6" stop-opacity="0"/></radialGradient>
  <radialGradient id="halo"><stop offset="0" stop-color="#ffe69a" stop-opacity=".9"/><stop offset="1" stop-color="#ffe69a" stop-opacity="0"/></radialGradient>
  <radialGradient id="night" cx=".5" cy=".4"><stop offset="0" stop-color="#1b2560"/><stop offset="1" stop-color="#05071a"/></radialGradient>
</defs>`;

export const beam = (x: number, to: number, w: number, o = 1) => `<path d="M${x - 24}-20L${to - w} 960h${w * 2}L${x + 24}-20z" fill="url(#beam)" opacity="${o}"/>`;

/** Curtains, a gilt sunburst, footlights. */
export function theatre(t: number, dim = 0) {
  const rays = Array.from({ length: 25 }, (_, i) => {
    const a = Math.PI + (i / 24) * Math.PI, r = i % 2 ? 1150 : 1300;
    return `<path d="M960 860L${960 + Math.cos(a - 0.018) * r} ${860 + Math.sin(a - 0.018) * r}L${960 + Math.cos(a + 0.018) * r} ${860 + Math.sin(a + 0.018) * r}z"/>`;
  }).join("");
  const drape = (side: number) => Array.from({ length: 5 }, (_, i) => {
    const x = side > 0 ? 1920 - (i + 1) * 46 : i * 46, sway = wave(t, 7, i) * 4;
    return `<path d="M${x} 0h50q${sway} 460 ${-side * i * 5} 880h-50q${sway}-420 0-880z" fill="url(#velvet)" stroke="${INK}" stroke-width="4"/>`;
  }).join("");
  const swag = Array.from({ length: 6 }, (_, i) => `<path d="M${i * 320 - 6} -10h332q-20 118-166 122T${i * 320 - 6}-10z" fill="url(#velvet)" stroke="${INK}" stroke-width="6"/><path d="M${i * 320} 6q26 100 160 104t160-104" fill="none" stroke="url(#gilt)" stroke-width="9" stroke-dasharray="3 13" stroke-linecap="round"/>`).join("");
  const lamps = Array.from({ length: 24 }, (_, i) => `<circle cx="${40 + i * 80}" cy="884" r="13" fill="${(i + Math.floor(t * 4)) % 2 ? "#fff6d8" : GOLD}" stroke="${INK}" stroke-width="5"/>`).join("");
  return `<rect width="1920" height="1080" fill="url(#wall)"/><g fill="${GOLD}" opacity=".13">${rays}</g>
    <rect y="800" width="1920" height="280" fill="url(#floor)"/>${drape(-1)}${drape(1)}${swag}
    <rect width="1920" height="1080" fill="#0d020a" opacity="${dim}"/>
    <rect y="872" width="1920" height="26" fill="url(#gilt)" stroke="${INK}" stroke-width="6"/>${lamps}`;
}

export function crowd(t: number, joy = 0.3) {
  const row = (n: number, y: number, s: number, tone: string, k: number) => Array.from({ length: n }, (_, i) => guest(i * (1920 / (n - 1)) + (rnd(i, k) - 0.5) * 40, y, s, Math.max(0, wave(t, 0.62, rnd(i, k + 3))) * 26 * joy, tone)).join("");
  return row(15, 1026, 0.72, "#4a1339", 1) + row(12, 1076, 0.9, "#1c0617", 2);
}

/** The gold frame in the middle of the stage, with a picture in it. */
export const frame = (x: number, y: number, w: number, h: number, inside: string) =>
  `<g transform="translate(${x} ${y})"><rect x="-26" y="-26" width="${w + 52}" height="${h + 52}" rx="14" fill="url(#gilt)" stroke="${INK}" stroke-width="8"/><rect x="-9" y="-9" width="${w + 18}" height="${h + 18}" fill="none" stroke="#8a5a00" stroke-width="4"/>
  <svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}">${inside}</svg><rect width="${w}" height="${h}" fill="none" stroke="${INK}" stroke-width="7"/></g>`;

export const confetti = (t: number, n = 130) => Array.from({ length: n }, (_, i) => {
  const y = ((rnd(i, 1) * 1300 + t * (150 + rnd(i, 2) * 130)) % 1300) - 100, x = rnd(i, 3) * 1920 + wave(t, 2 + rnd(i, 4) * 2, i) * 34, a = t * 200 * (rnd(i, 5) - 0.5) + i * 40;
  return `<rect x="-9" y="-6" width="${11 + rnd(i, 6) * 12}" height="${8 + rnd(i, 7) * 9}" fill="${[GOLD, LIME, PINK, "#fff", ROSE][i % 5]}" transform="translate(${x} ${y}) rotate(${a}) skewX(${wave(t, 1.3, i) * 30})"/>`;
}).join("");

/** One made-up songbird in an old plate's manner. */
function bird(x: number, y: number, s: number, back: string, breast: string, flip = 1) {
  const barbs = Array.from({ length: 6 }, (_, i) => `<path d="M${-34 + i * 11}-4q8 16 24 20" fill="none" stroke="#3b2a1c" stroke-width="1.6" opacity=".7"/>`).join("");
  return `<g transform="translate(${x} ${y}) scale(${s * flip} ${s})" stroke="#3b2a1c" stroke-width="2.6" stroke-linejoin="round" stroke-linecap="round">
    <path d="M-52 6l-56 26 8 12 62-20z" fill="${back}"/><path d="M8 40v26m-10 0h22M-8 40v26m-10 0h22" fill="none"/>
    <path d="M-60 4c6-42 60-52 82-44 8-26 54-30 60 4 4 44-34 78-78 78-34 0-60-14-64-38z" fill="${breast}"/>
    <path d="M-60 4c6-42 60-52 82-44 8-26 54-30 58 0-12-6-26 0-36 14-24 34-66 36-104 30z" fill="${back}"/>
    <path d="M-48 2c20-22 56-22 72-2-8 26-52 34-78 22z" fill="${back}"/>${barbs}
    <path d="M80-40l24 8-23 7z" fill="#d79a3a"/><circle cx="62" cy="-42" r="5" fill="#20130c"/><circle cx="63.500" cy="-43.500" r="1.500" fill="#fff" stroke="none"/></g>`;
}
export function birds(t: number) {
  const nod = (k: number) => wave(t, 1.6, k) * 3;
  return `<rect width="860" height="560" fill="#efe3c6"/><rect x="18" y="18" width="824" height="524" fill="none" stroke="#8a7350" stroke-width="2"/>
    <path d="M60 408q190 34 390 6t360 16M470 210q150-26 330 10M70 196q100-20 210 4" fill="none" stroke="#6b5236" stroke-width="9" stroke-linecap="round"/>
    ${bird(300, 292 + nod(0), 1.72, "#8a5a34", "#e2743a")}${bird(655, 372 + nod(0.5), 0.86, "#4d6a7c", "#e8c04c", -1)}${bird(640, 154 + nod(0.9), 0.84, "#5c6b3a", "#dfd08a")}${bird(155, 150 + nod(0.3), 0.66, "#3e3a44", "#d8d2c4")}${bird(790, 178 + nod(0.7), 0.46, "#7a4632", "#e9b9a0", -1)}${bird(500, 390 + nod(0.2), 0.42, "#7a6a4a", "#efe0b8")}
    <text class="h" x="430" y="516" text-anchor="middle" font-size="25" font-style="italic" fill="#5b4527">Drawn to the size of their opinions</text>`;
}

/** The transcriber: a small screen by a telephone. `n` letters have been said. */
export function captions(n: number, ring = 0) {
  const said = ["Hello, it’s only me.", "I just rang to ask", "how your day was."];
  let left = n;
  const lines = said.map((s, i) => { const part = s.slice(0, Math.max(0, left)); left -= s.length; return `<text class="h" x="250" y="${238 + i * 82}" font-size="60" font-weight="600" fill="#fff">${part}</text>`; }).join("");
  return `<rect width="1180" height="640" fill="#3a2230"/><rect y="500" width="1180" height="140" fill="#8a5a3c"/><rect y="500" width="1180" height="9" fill="#b67f57"/>
    <circle cx="1010" cy="120" r="330" fill="url(#halo)" opacity=".5"/>
    <path d="M330 470h420l40 64H290z" fill="#20131b"/><rect x="190" y="112" width="700" height="386" rx="26" fill="#20131b" stroke="${INK}" stroke-width="8"/><rect x="216" y="138" width="648" height="334" rx="8" fill="#0c0a12"/>${lines}
    <g transform="translate(1010 520) rotate(${ring})" stroke="${INK}" stroke-width="8" stroke-linejoin="round" stroke-linecap="round"><path d="M-84 0q0-92 40-104h88q40 12 40 104z" fill="#d8c7a8"/><circle cy="-46" r="31" fill="#f3e8d0"/><circle cy="-46" r="9" fill="${INK}" stroke="none"/><path d="M-104-104q0-54 104-54t104 54l-44 10q-6-22-60-22t-60 22z" fill="#d8c7a8"/></g>`;
}

const plane = (x: number, y: number, a: number, s: number, tone = "#fff") => `<g transform="translate(${x} ${y}) rotate(${a}) scale(${s})" fill="${tone}"><path d="M0-62q9 6 9 26v22l58 34v13L9 20v26l18 14v10L0 62l-27 8V60l18-14V20l-58 13V20L-9-14v-22q0-20 9-26z"/></g>`;
/** A bedroom ceiling that is not there any more. */
export function ceiling(t: number) {
  const stars = Array.from({ length: 260 }, (_, i) => `<circle cx="${rnd(i, 1) * 1920}" cy="${rnd(i, 2) * 1080}" r="${0.8 + rnd(i, 3) ** 4 * 3.4}" fill="#fff" opacity="${0.35 + 0.5 * rnd(i, 4) + 0.15 * wave(t, 2 + rnd(i, 5) * 3, i)}"/>`).join("");
  const trail = (x: number, y: number, a: number, s: number, name: string, far: string) => `<g transform="translate(${x} ${y})"><g transform="rotate(${a})"><path d="M0 50v${520 * s}" stroke="${LIME}" stroke-width="3" stroke-dasharray="3 13" stroke-linecap="round" opacity=".8"/></g>${plane(0, 0, a, s)}<g transform="translate(${76 * s + 14} 4)"><text class="b" font-size="30" fill="${LIME}">${name}</text><text class="h" y="32" font-size="25" fill="#cfd6ff">${far}</text></g></g>`;
  return `<rect width="1920" height="1080" fill="url(#night)"/><path d="M-100 860Q700 330 2020 130v230Q900 520 60 1180z" fill="#9fb0ff" opacity=".09"/>${stars}
    <circle cx="1560" cy="250" r="150" fill="#fffbe0" opacity=".1"/><circle cx="1560" cy="250" r="86" fill="#f6efd2"/><g fill="#d9cfa8"><circle cx="1530" cy="226" r="17"/><circle cx="1592" cy="268" r="24"/><circle cx="1552" cy="296" r="11"/></g>
    ${trail(620 + t * 16, 330 - t * 7, 66, 1.5, "To Lisbon", "9,217 km to go")}${trail(1230 - t * 11, 610 - t * 9, -50, 1.05, "To Osaka", "8,694 km to go")}${trail(330 + t * 6, 720 - t * 11, 28, 0.8, "To Denver", "1,552 km to go")}`;
}
