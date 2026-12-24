/**
 * What the film's dots make. Every shape is made of the same DOTS dots, in order
 * from left to right, so that when one turns into the next no dot has far to go.
 * A shape is a function of the time that writes where each dot is (pixels from
 * the middle of the picture, y up, z toward the viewer), its colour and its size.
 */
import facts from "../../site/src/assets/clouds/clouds.json";
import { build, STAGES } from "../../site/src/lib/poly.ts";

export const DOTS = 30000;
export const AWAY = 2200; // how far the viewer is, in pixels
export { facts };

const TAU = Math.PI * 2;
export const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v));
export const mix = (a, b, k) => a + (b - a) * k;
export const smooth = (u) => u * u * u * (u * (u * 6 - 15) + 10);
/** 0 to 1 from `from`, over `len` seconds, eased at both ends. */
export const ease = (t, from, len) => smooth(clamp((t - from) / len));
export const out = (t, from, len) => 1 - (1 - clamp((t - from) / len)) ** 3;
/** A repeatable random number for dot i. */
export const dice = (i, k = 0) => {
  const x = Math.sin(i * 12.9898 + k * 78.233) * 43758.5453;
  return x - Math.floor(x);
};

export const buffer = () => ({ x: new Float32Array(DOTS), y: new Float32Array(DOTS), z: new Float32Array(DOTS), r: new Float32Array(DOTS), g: new Float32Array(DOTS), b: new Float32Array(DOTS), s: new Float32Array(DOTS) });

/** Dots a shape has no place for: far off, faint, drifting. */
function dust(o, i, t, k = 1) {
  const p = (dice(i, 5) + t * 0.004 * (0.4 + dice(i, 6))) % 1;
  o.x[i] = (p - 0.5) * 3400;
  o.y[i] = (dice(i, 7) - 0.5) * 1900 + Math.sin(t * 0.3 + i) * 6;
  o.z[i] = -900 + dice(i, 8) * 1300;
  const light = 0.3 * k * (0.3 + 0.7 * dice(i, 9));
  o.r[i] = 0.42 * light;
  o.g[i] = 0.56 * light;
  o.b[i] = light;
  o.s[i] = 1.7;
}

/** Dots in a fixed place, from a list of [x, y, z, r, g, b, size]: turned a little about the middle as time goes. */
export function still(list, { turn = () => [0, 0], at = () => [0, 0, 1], light = () => 1, faint = 1 } = {}) {
  const dots = [...list].sort((a, b) => a[0] - b[0]);
  // The dust goes among the rest from left to right, so it leaves with them.
  const slots = new Int32Array(DOTS).fill(-1);
  if (dots.length >= DOTS) for (let i = 0; i < DOTS; i++) slots[i] = Math.floor((i * dots.length) / DOTS);
  else dots.forEach((_, j) => (slots[Math.floor((j * DOTS) / dots.length)] = j));
  return (o, t) => {
    const [yaw, tilt] = turn(t);
    const [cx, cy, scale] = at(t);
    const [cu, su, cv, sv] = [Math.cos(yaw), Math.sin(yaw), Math.cos(tilt), Math.sin(tilt)];
    for (let i = 0; i < DOTS; i++) {
      if (slots[i] < 0) {
        dust(o, i, t, faint);
        continue;
      }
      const [x, y, z, r, g, b, s] = dots[slots[i]];
      const [X, Z] = [x * cu + z * su, z * cu - x * su];
      o.x[i] = X * scale + cx;
      o.y[i] = (y * cv - Z * sv) * scale + cy;
      o.z[i] = (Z * cv + y * sv) * scale;
      const l = light(t, i, x, y);
      o.r[i] = r * l;
      o.g[i] = g * l;
      o.b[i] = b * l;
      o.s[i] = s * (0.6 + 0.4 * scale);
    }
  };
}

/** The inked parts of a drawing as dots, evenly spaced: `many` of them, or fewer where they would crowd. */
export function ink(draw, { many = DOTS, closest = 2.7, deep = 26, colour = null, gain = 1, size = null, sheet: [wide, high] = [1920, 1080] } = {}) {
  const sheet = document.createElement("canvas");
  [sheet.width, sheet.height] = [wide, high];
  const pen = sheet.getContext("2d", { willReadFrequently: true });
  draw(pen);
  const { data } = pen.getImageData(0, 0, wide, high);
  let area = 0;
  for (let i = 3; i < data.length; i += 4) area += data[i] > 127;
  const gap = Math.max(closest, Math.sqrt(area / many));
  const list = [];
  let n = 0;
  for (let row = 0, y = gap / 2; y < high; y += gap, row++)
    for (let x = gap / 2 + (row % 2 ? gap / 2 : 0); x < wide; x += gap) {
      const k = (Math.floor(y) * wide + Math.floor(x)) * 4;
      if (data[k + 3] < 128) continue;
      n++;
      const tone = colour ? colour(x, y, n) : [data[k] / 255, data[k + 1] / 255, data[k + 2] / 255];
      list.push([x - wide / 2, high / 2 - y, (dice(n, 2) - 0.5) * deep, tone[0] * gain, tone[1] * gain, tone[2] * gain, size ?? Math.min(4.2, gap * 1.02)]);
    }
  return list;
}

export const text = (string, { px, x = 960, y = 540, weight = 700, family = "JetBrains Mono Variable", align = "center", spacing = "0px" }) => (pen) => {
  pen.font = `${weight} ${px}px "${family}"`;
  pen.letterSpacing = spacing;
  pen.textAlign = align;
  pen.textBaseline = "alphabetic";
  pen.fillStyle = "#fff";
  const m = pen.measureText("0");
  pen.fillText(string, x, y + m.actualBoundingBoxAscent / 2);
};

// ---- the clouds of the live apps, the home page's own ---------------------------

export async function cloud(name, from = "../../site/src/assets/clouds") {
  const response = await fetch(`${from}/${name}.bin`);
  const raw = new Uint8Array(await new Response(response.body.pipeThrough(new DecompressionStream("gzip"))).arrayBuffer());
  const { reach, orbits, palette } = facts[name];
  const p = new Float32Array(DOTS * 3);
  const c = new Float32Array(DOTS * 4);
  const a = new Float32Array(DOTS * 3);
  for (let i = 0; i < DOTS; i++) {
    for (let k = 0; k < 3; k++) {
      p[i * 3 + k] = ((raw[DOTS * 2 * k + i] * 256 + raw[DOTS * (2 * k + 1) + i]) / 65535 - 0.5) * 2 * reach;
      if (orbits) a[i * 3 + k] = ((raw[DOTS * (7 + k) + i] << 24) >> 24) / 127;
    }
    const [r, g, b, s] = palette[raw[DOTS * 6 + i]];
    c.set([r / 255, g / 255, b / 255, s], i * 4);
  }
  return { p, c, a, orbits, count: DOTS };
}

/** Where a point of a cloud is: `pose` is { x, y, unit, yaw, tilt, roll } at a moment. */
function matrix({ yaw, tilt, roll = 0, unit }) {
  const [cy, sy, ct, st, cr, sr] = [Math.cos(yaw), Math.sin(yaw), Math.cos(tilt), Math.sin(tilt), Math.cos(roll), Math.sin(roll)];
  const m = [cy, 0, sy, st * sy, ct, -st * cy, -ct * sy, st, ct * cy];
  const r = [cr * m[0] - sr * m[3], cr * m[1] - sr * m[4], cr * m[2] - sr * m[5], sr * m[0] + cr * m[3], sr * m[1] + cr * m[4], sr * m[2] + cr * m[5], m[6], m[7], m[8]];
  return r.map((v) => v * unit);
}
export function place(pose, [x, y, z]) {
  const m = matrix(pose);
  const Z = m[6] * x + m[7] * y + m[8] * z;
  const near = AWAY / (AWAY - Z - (pose.z ?? 0));
  return [(m[0] * x + m[1] * y + m[2] * z + pose.x) * near, (m[3] * x + m[4] * y + m[5] * z + pose.y) * near];
}

/** Writes `count` dots of a cloud from dot `first`, every `step`th of its own. */
function lay(o, c, t, pose, { first = 0, count = DOTS, step = 1, globe = 0, dot = 2.4, gain = 1, speed = 0.16, grow = null, map = null } = {}) {
  const m = matrix(pose);
  const R = globe * pose.unit;
  for (let j = 0; j < count; j++) {
    const i = map ? map[j] : first + j;
    const k = j * step;
    let [x, y, z] = [c.p[k * 3], c.p[k * 3 + 1], c.p[k * 3 + 2]];
    if (c.orbits) {
      const [u, v, w] = [c.a[k * 3], c.a[k * 3 + 1], c.a[k * 3 + 2]];
      if (u || v || w) {
        const far = Math.max(1, Math.hypot(x, y, z));
        const turn = t * speed * far ** -1.5;
        const [cos, sin] = [Math.cos(turn), Math.sin(turn)];
        const d = (u * x + v * y + w * z) * (1 - cos);
        [x, y, z] = [x * cos + (v * z - w * y) * sin + u * d, y * cos + (w * x - u * z) * sin + v * d, z * cos + (u * y - v * x) * sin + w * d];
      }
    }
    if (grow) y *= grow(k, x);
    const X = m[0] * x + m[1] * y + m[2] * z;
    const Y = m[3] * x + m[4] * y + m[5] * z;
    const Z = m[6] * x + m[7] * y + m[8] * z;
    o.x[i] = X + pose.x;
    o.y[i] = Y + pose.y;
    o.z[i] = Z + (pose.z ?? 0);
    // Farther is dimmer, and what is behind the planet is not there.
    let l = mix(0.34, 1, clamp(Z / (pose.unit * 2.4) + 0.62)) * gain;
    if (R && Z < 0 && X * X + Y * Y < R * R * 0.985) l = 0;
    if (AWAY - o.z[i] < 260) l = 0;
    o.r[i] = c.c[k * 4] * l;
    o.g[i] = c.c[k * 4 + 1] * l;
    o.b[i] = c.c[k * 4 + 2] * l;
    o.s[i] = c.c[k * 4 + 3] * dot;
  }
}
export const flying = (c, pose, options) => (o, t) => lay(o, c, t, pose(t), typeof options === "function" ? options(t) : options);

// ---- lines, and dots that run along them ------------------------------------------

export function bezier([ax, ay], [dx, dy], bend = 0.5) {
  const span = (dx - ax) * bend;
  return (u) => {
    const v = 1 - u;
    const [a, b, c, d] = [v * v * v, 3 * v * v * u, 3 * v * u * u, u * u * u];
    return [a * ax + b * (ax + span) + c * (dx - span) + d * dx, (a + b) * ay + (c + d) * dy];
  };
}

/**
 * The graph: cards drawn in dots and dots that run along what connects them.
 * `cards` are { x, y, w, h } from the middle, `wires` { path, tone, on }.
 */
export function graph(cards, wires, { front }) {
  const dots = [];
  const perCard = 620;
  cards.forEach((card, c) => {
    for (let j = 0; j < perCard; j++) {
      const { w, h } = card;
      let d = (j / perCard) * 2 * (w + h);
      const [x, y] = d < w ? [d, 0] : (d -= w) < h ? [w, d] : (d -= h) < w ? [w - d, h] : [0, h - (d - w)];
      dots.push({ x: card.x - w / 2 + x, y: card.y + h / 2 - y, c });
    }
  });
  const room = DOTS - dots.length - 2600;
  const each = Math.floor(room / wires.length);
  wires.forEach((wire, w) => {
    for (let j = 0; j < each; j++) {
      const u = (j + dice(j, w)) / each;
      dots.push({ x: wire.path(u)[0], u, w, off: (dice(j, w + 40) + dice(j, w + 80) - 1) * 9, pace: 0.05 + 0.05 * dice(j, w + 20) });
    }
  });
  while (dots.length < DOTS) dots.push({ x: (dice(dots.length, 3) - 0.5) * 2800, dust: true });
  dots.sort((a, b) => a.x - b.x);
  return (o, t) => {
    const edge = front(t); // everything right of it has been reached
    for (let i = 0; i < DOTS; i++) {
      const d = dots[i];
      if (d.dust) {
        dust(o, i, t);
        continue;
      }
      let [x, y, tone, l, s] = [d.x, d.y, null, 0, 2.2];
      if (d.w === undefined) {
        const card = cards[d.c];
        tone = card.tone;
        l = card.on(t) * 0.75 + 0.12;
      } else {
        const wire = wires[d.w];
        const u = (d.u + t * d.pace) % 1;
        [x, y] = wire.path(u);
        y += d.off * Math.sin(Math.PI * u) ** 0.5;
        tone = wire.tone;
        l = 0.2 + 0.62 * wire.on(t) + 0.5 * (dice(i, 4) > 0.965);
        s = dice(i, 4) > 0.965 ? 4.4 : 2;
      }
      // The light goes back along the graph, and leaves it lit.
      const lit = smooth(clamp((x - edge) / 160 + 0.5));
      const crest = Math.exp(-(((x - edge) / 70) ** 2));
      l = l * mix(0.16, 1, lit) + crest * 1.5;
      o.x[i] = x;
      o.y[i] = y;
      o.z[i] = 0;
      o.r[i] = tone[0] * l;
      o.g[i] = tone[1] * l;
      o.b[i] = tone[2] * l;
      o.s[i] = s;
    }
  };
}

// ---- a pile of dots for each thing the rows were sorted into --------------------------

export function piles(groups, { floor, gap }) {
  const all = groups.reduce((n, g) => n + g.rows, 0);
  const room = DOTS - 1800;
  const dots = [];
  for (const { x, across, rows, layers } of groups) {
    const count = Math.round((rows / all) * room);
    for (let j = 0; j < count; j++) {
      const share = j / count;
      const layer = layers.find((l) => share < l.to);
      const row = Math.floor(j / across);
      dots.push([x + ((j % across) - (across - 1) / 2) * gap, floor + row * gap, 0, ...layer.tone.map((v) => v * (0.75 + 0.5 * dice(j, 11))), gap * 0.92]);
    }
  }
  return still(dots, { faint: 0.6 });
}

// ---- ribbons of light, behind a window ------------------------------------------------

export function ribbons() {
  const lanes = 26;
  return (o, t) => {
    for (let i = 0; i < DOTS; i++) {
      const u = i / DOTS;
      const lane = i % lanes;
      const v = lane / (lanes - 1) - 0.5;
      const x = (u - 0.5) * 2700;
      const swell = Math.sin(u * 5.2 + t * 0.42) * 190 + Math.sin(u * 11 - t * 0.3 + v * 2.4) * 80;
      o.x[i] = x;
      o.y[i] = swell + v * (380 + 260 * Math.sin(u * 7.3 + t * 0.35)) + (dice(i) - 0.5) * 7;
      o.z[i] = -420 + Math.cos(u * 6 + v * 3 + t * 0.4) * 300;
      const l = 0.2 + 0.55 * Math.max(0, Math.sin(u * 40 - t * 1.6 + lane * 1.7)) ** 6;
      o.r[i] = mix(0.3, 0.62, v + 0.5) * l;
      o.g[i] = mix(0.46, 0.55, v + 0.5) * l;
      o.b[i] = l;
      o.s[i] = 2.2;
    }
  };
}

/** The mark in the middle with streams running into it from `from`, each lit when it is named. */
export function gather(mark, from, on) {
  const inner = Math.min(9000, mark.length);
  const each = 4300;
  const dots = Array.from({ length: inner }, (_, j) => ({ m: mark[Math.floor((j * mark.length) / inner)] }));
  dots.forEach((d) => (d.x = d.m[0]));
  from.forEach((at, w) => {
    const path = bezier(at, [at[0] < 0 ? -130 : 130, at[1] * 0.12], 0.55);
    for (let j = 0; j < each; j++) {
      const u = dice(j, w + 3);
      dots.push({ x: path(u)[0], u, w, path, off: (dice(j, w + 13) + dice(j, w + 23) - 1) * 46, pace: 0.12 + 0.12 * dice(j, w + 33) });
    }
  });
  while (dots.length < DOTS) dots.push({ x: (dice(dots.length, 3) - 0.5) * 2800, dust: true });
  dots.sort((a, b) => a.x - b.x);
  return (o, t) => {
    const breath = 1 + 0.012 * Math.sin(t * 2);
    for (let i = 0; i < DOTS; i++) {
      const d = dots[i];
      if (d.dust) dust(o, i, t);
      else if (d.m) {
        const [x, y, z, r, g, b, s] = d.m;
        o.x[i] = x * breath;
        o.y[i] = y * breath;
        o.z[i] = z;
        [o.r[i], o.g[i], o.b[i], o.s[i]] = [r, g, b, s];
      } else {
        const u = (d.u + t * d.pace) % 1;
        const [x, y] = d.path(u);
        o.x[i] = x;
        o.y[i] = y + d.off * (1 - u) ** 1.4 * Math.min(1, u * 8);
        o.z[i] = 0;
        const l = (0.08 + 0.85 * on(d.w, t)) * Math.min(1, u * 6) * (0.35 + 0.65 * u);
        [o.r[i], o.g[i], o.b[i], o.s[i]] = [0.5 * l, 0.68 * l, l, 2.3];
      }
    }
  };
}

// ---- the lobster, and the shells it leaves ----------------------------------------------

/**
 * Five animals, the site's own, from the Cambrian to a lobster. Each time it molts
 * it moves on as the next one, and its outline stays. `poses` are { x, y, z, unit, yaw },
 * `molts` the moments.
 */
export function molting(poses, molts) {
  const meshes = STAGES.map(build);
  const { tris, edges } = meshes[4];
  const surface = 14200;
  const shell = 3500;
  const pick = (weights, count) => {
    const sum = [];
    let all = 0;
    for (const w of weights) sum.push((all += w));
    let at = 0;
    return Array.from({ length: count }, (_, j) => {
      const want = ((j + 0.5) / count) * all;
      while (sum[at] < want) at++;
      return at;
    });
  };
  const V = (m, i) => [m.v[i * 3], m.v[i * 3 + 1], m.v[i * 3 + 2]];
  const areas = [];
  for (let f = 0; f < tris.length; f += 3) {
    const [a, b, c] = [V(meshes[4], tris[f]), V(meshes[4], tris[f + 1]), V(meshes[4], tris[f + 2])];
    const [u, v] = [b.map((q, k) => q - a[k]), c.map((q, k) => q - a[k])];
    areas.push(Math.hypot(u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]) + 0.02);
  }
  const lengths = [];
  for (let e = 0; e < edges.length; e += 2) lengths.push(Math.hypot(...V(meshes[4], edges[e]).map((q, k) => q - V(meshes[4], edges[e + 1])[k])) + 0.03);
  const dots = [];
  pick(areas, surface).forEach((f, j) => {
    let [p, q] = [dice(j, 1), dice(j, 2)];
    if (p + q > 1) [p, q] = [1 - p, 1 - q];
    dots.push({ f: f * 3, p, q });
  });
  for (let k = 0; k < 4; k++) pick(lengths, shell).forEach((e, j) => dots.push({ e: e * 2, p: dice(j, k + 5), k }));
  while (dots.length < DOTS) dots.push({ dust: true });

  const n = meshes[0].v.length / 3;
  const world = [0, 1, 2, 3, 4].map(() => new Float32Array(n * 3));
  const live = new Float32Array(n * 3);
  const blend = new Float32Array(n * 3);
  const [tc, ts] = [Math.cos(0.62), Math.sin(0.62)];
  const project = (v, { x, y, z, unit, yaw }, to) => {
    const [cos, sin] = [Math.cos(yaw), Math.sin(yaw)];
    for (let i = 0; i < n; i++) {
      const [a, b, c] = [v[i * 3], v[i * 3 + 1], v[i * 3 + 2]];
      const [X, Y] = [a * cos - b * sin, a * sin + b * cos];
      to[i * 3] = X * unit + x;
      to[i * 3 + 1] = -(Y * tc - c * ts) * unit + y;
      to[i * 3 + 2] = (Y * ts + c * tc) * unit + z;
    }
  };
  meshes.forEach((m, k) => project(m.v, poses[k], world[k]));
  // From left to right, as it stands at the end.
  const start = (d) => (d.dust ? (dice(dots.indexOf(d), 3) - 0.5) * 2600 : d.k !== undefined ? world[d.k][edges[d.e] * 3] : world[4][tris[d.f] * 3]);
  dots.forEach((d, j) => (d.x = d.dust ? (dice(j, 3) - 0.5) * 2600 : start(d)));
  dots.sort((a, b) => a.x - b.x);
  const lit = new Float32Array(tris.length / 3);

  return (o, t) => {
    let k = 0;
    while (k < 4 && t >= molts[k]) k++;
    const from = Math.max(0, k - 1);
    const u = k ? ease(t, molts[k - 1], 1.15) : 1;
    const to = k;
    for (let i = 0; i < blend.length; i++) blend[i] = mix(meshes[from].v[i], meshes[to].v[i], u);
    const pose = Object.fromEntries(["x", "y", "z", "unit", "yaw"].map((q) => [q, mix(poses[from][q], poses[to][q], u)]));
    pose.y += Math.sin(Math.PI * u) * 46 * (k ? 1 : 0) + Math.sin(t * 1.5) * 5;
    pose.yaw += 0.1 * Math.sin(t * 0.9);
    project(blend, pose, live);
    for (let f = 0; f < tris.length; f += 3) {
      const [a, b, c] = [tris[f] * 3, tris[f + 1] * 3, tris[f + 2] * 3];
      const [ux, uy, uz] = [live[b] - live[a], live[b + 1] - live[a + 1], live[b + 2] - live[a + 2]];
      const [vx, vy, vz] = [live[c] - live[a], live[c + 1] - live[a + 1], live[c + 2] - live[a + 2]];
      let [nx, ny, nz] = [uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx];
      const len = Math.hypot(nx, ny, nz) || 1;
      if (nz < 0) [nx, ny, nz] = [-nx, -ny, -nz];
      lit[f / 3] = clamp((nx * -0.42 + ny * 0.5 + nz * 0.76) / len);
    }
    const flash = k ? Math.exp(-(t - molts[k - 1]) * 2.6) : 0;
    for (let i = 0; i < DOTS; i++) {
      const d = dots[i];
      if (d.dust) {
        dust(o, i, t);
        continue;
      }
      if (d.k === undefined) {
        const [a, b, c] = [tris[d.f] * 3, tris[d.f + 1] * 3, tris[d.f + 2] * 3];
        const r = 1 - d.p - d.q;
        o.x[i] = live[a] * r + live[b] * d.p + live[c] * d.q;
        o.y[i] = live[a + 1] * r + live[b + 1] * d.p + live[c + 1] * d.q;
        o.z[i] = live[a + 2] * r + live[b + 2] * d.p + live[c + 2] * d.q;
        const l = 0.12 + 0.95 * lit[d.f / 3] ** 1.7 + flash * 0.5;
        const glint = clamp((lit[d.f / 3] - 0.8) * 2.4);
        o.r[i] = (mix(0.2, 0.44, l) + glint * 0.5) * l;
        o.g[i] = (mix(0.32, 0.61, l) + glint * 0.35) * l;
        o.b[i] = l;
        o.s[i] = 2.6;
      } else {
        const left = k > d.k;
        const body = left ? world[d.k] : live;
        const [a, b] = [edges[d.e] * 3, edges[d.e + 1] * 3];
        o.x[i] = mix(body[a], body[b], d.p);
        o.y[i] = mix(body[a + 1], body[b + 1], d.p);
        o.z[i] = mix(body[a + 2], body[b + 2], d.p);
        const since = left ? t - molts[d.k] : 0;
        const l = left ? 0.62 + 1.2 * Math.exp(-since * 1.6) : 0.1;
        [o.r[i], o.g[i], o.b[i]] = [0.66 * l, 0.76 * l, l];
        o.s[i] = left ? 2.7 : 2.1;
      }
    }
  };
}

// ---- four apps around the hub --------------------------------------------------------------

export function hub(mark, apps, on) {
  const inner = 7200;
  const each = 5000;
  const lane = 550;
  const slots = [];
  for (let j = 0; j < inner; j++) slots.push({ x: mark[Math.floor((j * mark.length) / inner)][0], m: mark[Math.floor((j * mark.length) / inner)] });
  apps.forEach((app, a) => {
    const pose = app.pose(0);
    for (let j = 0; j < each; j++) slots.push({ x: pose.x + (j / each - 0.5) * 420, a, j });
    const path = bezier([pose.x * 0.72, pose.y * 0.72], [Math.sign(pose.x) * 120, pose.y * 0.14], 0.5);
    for (let j = 0; j < lane; j++) slots.push({ x: path(j / lane)[0], a, u: j / lane, path });
  });
  while (slots.length < DOTS) slots.push({ x: (dice(slots.length, 3) - 0.5) * 2800, dust: true });
  slots.sort((p, q) => p.x - q.x);
  const maps = apps.map(() => new Int32Array(each));
  slots.forEach((s, i) => s.j !== undefined && (maps[s.a][s.j] = i));
  return (o, t) => {
    apps.forEach((app, a) => lay(o, app.cloud, t, app.pose(t), { count: each, step: 6, map: maps[a], globe: app.globe, dot: 1.9, gain: app.gain * (0.15 + 0.95 * on(a, t)) }));
    for (let i = 0; i < DOTS; i++) {
      const s = slots[i];
      if (s.dust) dust(o, i, t);
      else if (s.m) {
        [o.x[i], o.y[i], o.z[i], o.r[i], o.g[i], o.b[i], o.s[i]] = s.m;
      } else if (s.path) {
        const u = (s.u + t * 0.16) % 1;
        const [x, y] = s.path(1 - u);
        const l = 0.8 * on(s.a, t) * Math.sin(Math.PI * u);
        [o.x[i], o.y[i], o.z[i], o.r[i], o.g[i], o.b[i], o.s[i]] = [x, y + (dice(i) - 0.5) * 6, 0, 0.44 * l, 0.61 * l, l, 2.4];
      }
    }
  };
}

/** One dot, breathing. All the others are in it, and dark. */
export function one(light) {
  return (o, t) => {
    const l = light(t);
    for (let i = 0; i < DOTS; i++) {
      const lead = i === DOTS >> 1;
      o.x[i] = o.y[i] = o.z[i] = 0;
      o.r[i] = lead ? 1.6 * l : 0;
      o.g[i] = lead ? 2 * l : 0;
      o.b[i] = lead ? 3 * l : 0;
      o.s[i] = lead ? 11 * (0.8 + 0.2 * l) : 2.4;
    }
  };
}
export { TAU };
