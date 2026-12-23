/**
 * The overview film. It follows one number, how many things are in orbit, back
 * to the app that counts them, the files behind it, the rule in one of them and
 * the runs it leaves, and then on to other apps. The picture is one field of
 * 30,000 dots that never leaves the screen: each scene is what they turn into.
 *
 * It is a pure function of time: `seek(t)` puts everything where it belongs at
 * second t, and tools/render.mjs calls it once per frame. Opened in a browser,
 * the page plays itself (?t=12 holds a frame, ?from=40 starts there). Scene
 * lengths come from the narration (audio/timings.json).
 */
import script from "../script.json";
import timings from "../audio/timings.json";
import marks from "../audio/marks.json";
import rule from "../shots/rule.json";
import { Light } from "./light.js";
import { AWAY, DOTS, bezier, buffer, clamp, cloud, dice, ease, facts, flying, gather, graph, hub, ink, mix, molting, one, out, piles, place, ribbons, smooth, still, text } from "./shapes.js";

const $ = (selector) => document.querySelector(selector);
const query = new URLSearchParams(location.search);

// The narrator says this number. When the data moves on, voice the line again.
if (facts.satellites.in_orbit !== 34533) throw new Error(`the film says 34,533 and the data says ${facts.satellites.in_orbit}`);

// ---- time ---------------------------------------------------------------------
const S = {};
let total = 0;
for (const s of script.segments) {
  const lead = s.lead ?? script.lead;
  const voice = timings[s.id]?.duration ?? s.est;
  S[s.id] = { start: total, said: total + lead, voice, end: total + lead + voice + s.pad, dur: lead + voice + s.pad, text: s.text };
  total = S[s.id].end;
}
/** When the narrator reaches `phrase`: as heard (audio/marks.json), or by its share of the line where nobody has listened. */
const said = (id, phrase) => {
  const at = S[id].text.indexOf(phrase);
  if (at < 0) throw new Error(`"${phrase}" is not in the line of ${id}`);
  return S[id].said + (marks[id]?.[at] ?? S[id].voice * (at / S[id].text.length));
};
/** Up over `len` from a, and down again by b. */
const during = (t, a, b, len = 0.5) => Math.min(ease(t, a, len), 1 - ease(t, b - len, len));

// ---- what is loaded and built once -----------------------------------------------
await Promise.all([document.fonts.load('700 40px "JetBrains Mono Variable"'), document.fonts.load('500 40px "Inter Variable"')]);
const picture = async (src) => {
  const image = new Image();
  image.src = src;
  await image.decode();
  return image;
};
const [satellites, climate, soccer, taxi, markImage] = await Promise.all([...["satellites", "climate", "soccer", "taxi"].map(cloud), picture("../assets/exuvia-mark.svg")]);
const FRAMES = 220;
const footage = await Promise.all(Array.from({ length: FRAMES }, (_, i) => picture(`../shots/app/${String(i).padStart(4, "0")}.jpg`)));
await Promise.all([...document.images].map((image) => image.decode()));

const white = () => [0.84, 0.9, 1];
const mark = (px, x, y) => (pen) => pen.drawImage(markImage, x - px / 2, y - px / 2, px, px);
const rock = (from, yaw = 0.16, tilt = 0.05) => (t) => [yaw * Math.sin((t - from) * 0.55), tilt * Math.sin((t - from) * 0.4 + 1)];

// ---- the shapes, in order -------------------------------------------------------------
const { number, orbit, app, ask, graph: G, code, agent, molt, ship, end } = S;
const [C, F, X] = [S.climate, S.soccer, S.taxi];

const globeAt = { x: 340, y: 84, unit: 349 }; // where the app's own Earth is
const satellitePose = (t) => {
  const k = ease(t, orbit.start + 1.2, orbit.dur - 1.0);
  return { x: mix(0, globeAt.x, k), y: mix(-30, globeAt.y, k), unit: mix(520, globeAt.unit, k), yaw: -0.5 + (t - orbit.start) * 0.05, tilt: 0.36 };
};
const climatePose = (t) => ({ x: 330, y: -30, unit: mix(300, 338, ease(t, C.start, C.dur)), yaw: -0.6 + (t - C.start) * 0.12, tilt: mix(1.42, 0.42, ease(t, C.start + 1.3, 3.4)) });
const soccerPose = (t) => ({ x: 0, y: mix(-60, -150, ease(t, F.start, 3.6)), z: mix(620, 60, ease(t, F.start, 4.2)), unit: 326, yaw: -0.3 + (t - F.start) * 0.075, tilt: mix(0.3, 0.72, ease(t, F.start + 0.5, 3.6)) });
const taxiPose = (t) => ({ x: mix(190, 120, ease(t, X.start + 1.6, 3)), y: mix(-10, -170, ease(t, X.start + 1.5, 3)), z: mix(60, 170, ease(t, X.start + 1.5, 3.4)), unit: 372, yaw: mix(0.95, 0.3, ease(t, X.start + 1.2, 3.8)) - (t - X.start) * 0.01, tilt: mix(1.4, 0.62, ease(t, X.start + 1.4, 3.2)) });

const CARDS = [
  ["first_seen", "sql", -765, 130, "72,252 rows", "from gcat"],
  ["latest", "sql", -765, -130, "84,198 rows", "from gcat"],
  ["objects", "sql", -378, 0, "72,092 rows", "from latest, first_seen"],
  ["breakups", "sql", 6, 282, "57 rows", "from objects"],
  ["countries", "sql", 6, 122, "123 rows", "from objects"],
  ["fleets", "sql", 6, -38, "24 rows", "from objects"],
  ["population", "sql", 6, -330, "3,277 rows", "from objects"],
  ["sky_pack", "py", 382, 122, "1 row", "(objects, breakups, …)"],
  ["name_pack", "py", 382, -190, "1 row", "(objects)"],
];
const appCard = { x: 760, y: 10, w: 340, h: 260 };
const at = Object.fromEntries(CARDS.map(([name, , x, y]) => [name, { x, y, w: name === "objects" ? 330 : 290, h: 104 }]));
at.app = appCard;
const TRAIL = new Set(["latest>objects", "objects>sky_pack", "sky_pack>app"]);
const WIRES = "first_seen>objects latest>objects objects>breakups objects>countries objects>fleets objects>population objects>sky_pack objects>name_pack breakups>sky_pack countries>sky_pack fleets>sky_pack sky_pack>app name_pack>app".split(" ");
const back = (t) => mix(1150, -1150, clamp((t - said("graph", "follow it back") + 0.3) / 3.3)); // the light on its way back
const trailOn = (t) => ease(t, said("graph", "Each one"), 0.8);
const wires = WIRES.map((wire) => {
  const [a, b] = wire.split(">").map((name) => at[name]);
  const trail = TRAIL.has(wire);
  return { path: bezier([a.x + a.w / 2, a.y], [b.x - b.w / 2, b.y]), tone: trail ? [0.5, 0.72, 1] : [0.3, 0.42, 0.72], on: (t) => (trail ? 0.7 + 0.8 * trailOn(t) : 0.6 - 0.25 * trailOn(t)) };
});
const cards = Object.entries(at).map(([name, card]) => ({ ...card, tone: name === "app" ? [0.55, 0.75, 1] : [0.32, 0.72, 0.6], on: () => (name === "app" ? 1 : 0.8) }));

const [BLUE, GRAY, ORANGE] = [[0.42, 0.66, 1], [0.7, 0.74, 0.84], [1, 0.45, 0.2]];
const PILES = [
  { name: "in orbit", rows: 34533, x: 190, across: 73, layers: [{ to: 20593 / 34533, tone: BLUE }, { to: 23980 / 34533, tone: GRAY }, { to: 1.01, tone: ORANGE }] },
  { name: "came down", rows: 35966, x: 482, across: 73, layers: [{ to: 1.01, tone: [0.25, 0.3, 0.42] }] },
  { name: "lost track", rows: 1205, x: 706, across: 30, layers: [{ to: 1.01, tone: [0.36, 0.4, 0.5] }] },
  { name: "left Earth", rows: 388, x: 850, across: 30, layers: [{ to: 1.01, tone: [0.36, 0.4, 0.5] }] },
];
const FLOOR = -372;
const GAP = 3.6;

const bigMark = ink(mark(400, 960, 520), { many: 9000, deep: 40, gain: 0.95 });
const STREAMS = [["Built in", [-520, 250], "Use the one built in"], ["Claude Code", [-520, -210], "Claude Code"], ["Cursor", [520, 250], "Cursor"], ["Codex", [520, -210], "Codex"]];

const HERO = { yaw: 0.32 };
const POSES = [
  { ...HERO, x: -950, y: 380, z: -1000, unit: 56 },
  { ...HERO, x: -585, y: 262, z: -760, unit: 56 },
  { ...HERO, x: -225, y: 142, z: -480, unit: 56 },
  { ...HERO, x: 95, y: 28, z: -180, unit: 55 },
  { ...HERO, x: 375, y: -70, z: 120, unit: 55 },
];
const MOLTS = [said("molt", "run it again"), said("molt", "by hand") + 0.35, said("molt", "Each run leaves"), said("molt", "the exact code") - 0.2];

const hubMark = ink(mark(250, 960, 466), { many: 7200, deep: 20, gain: 0.95 });
const orbiting = (x, y, unit, tilt, spin) => (t) => ({ x, y, unit, tilt, yaw: spin(t) });
const HUB = [
  { cloud: satellites, globe: 0.985, gain: 1, pose: orbiting(-560, 218, 86, 0.36, (t) => t * 0.12) },
  { cloud: climate, globe: 0.985, gain: 1, pose: orbiting(560, 218, 60, 0.5, (t) => t * 0.2) },
  { cloud: soccer, globe: 0, gain: 1.1, pose: orbiting(-560, -72, 92, 0.75, (t) => 0.3 * Math.sin(t * 0.5)) },
  { cloud: taxi, globe: 0, gain: 1.1, pose: orbiting(560, -112, 88, 0.6, (t) => 0.4 * Math.sin(t * 0.45)) },
];
const hubAt = said("ship", "Or run a hub");

const logo = [
  ...ink(mark(290, 470, 336), { many: 11000, deep: 34, gain: 1 }),
  ...ink(text("exuvia", { px: 262, x: 1104, y: 336, spacing: "-6px" }), { many: 19000, deep: 24, colour: white, gain: 0.72 }),
];

const LAST = total - 1.9; // everything goes back into one dot
const CUES = [
  { at: -10, over: 1, shape: one((t) => ease(t, 0.15, 0.9) * (1 + 0.12 * Math.sin(t * 5))) },
  { at: 1.15, over: 2.0, stray: 700, shape: still(ink(text("34,533", { px: 482 }), { colour: white, gain: 0.8, deep: 60 }), { turn: rock(1.1, 0.13), at: (t) => [0, 0, mix(0.93, 1.03, ease(t, 1.2, 5))] }) },
  { at: orbit.start, over: 2.5, stray: 420, shape: flying(satellites, satellitePose, { globe: 0.985, dot: 2.5, speed: 0.2 }) },
  { at: app.start + 3, over: 0.1, shape: still(ink(text("34,533", { px: 330, y: 470 }), { colour: white, gain: 0.7, deep: 40 }), { turn: rock(ask.start, 0.16) }) },
  { at: said("ask", "Where did") - 0.35, over: 1.5, stray: 260, shape: still(ink(text("?", { px: 760, y: 430 }), { colour: () => [0.5, 0.7, 1], gain: 0.75, deep: 60 }), { turn: rock(ask.start + 2, 0.4) }) },
  { at: G.start - 0.15, over: 2.0, stray: 260, shape: graph(cards, wires, { front: back }) },
  { at: said("code", "You can read"), over: 2.2, stray: 200, shape: piles(PILES, { floor: FLOOR, gap: GAP }) },
  { at: agent.start - 0.2, over: 2.1, stray: 300, shape: ribbons() },
  { at: said("agent", "Use the one") - 0.7, over: 1.7, stray: 260, shape: gather(bigMark, STREAMS.map(([, from]) => from), (w, t) => ease(t, said("agent", STREAMS[w][2]) - 0.1, 0.6)) },
  { at: molt.start - 0.25, over: 2.0, stray: 300, shape: molting(POSES, MOLTS) },
  { at: C.start - 0.2, over: 2.3, stray: 420, shape: flying(climate, climatePose, { globe: 0.985, dot: 2.7 }) },
  { at: F.start - 0.2, over: 2.0, stray: 420, shape: flying(soccer, soccerPose, { dot: 3.3, gain: 1.15 }) },
  { at: X.start - 0.2, over: 2.0, stray: 300, shape: flying(taxi, taxiPose, (t) => ({ dot: 2.3, gain: 0.95, grow: (k, x) => ease(t, X.start + 1.6 + (x + 2.3) * 0.2, 1.6) })) },
  { at: ship.start - 0.2, over: 2.0, stray: 420, shape: still(ink(text("$0", { px: 640, y: 450 }), { colour: () => [0.42, 0.95, 0.66], gain: 0.72, deep: 70 }), { turn: rock(ship.start, 0.22) }) },
  { at: hubAt - 0.45, over: 2.0, stray: 300, shape: hub(hubMark, HUB, (a, t) => ease(t, hubAt + 0.5 + a * 0.25, 0.8)) },
  { at: end.start - 0.25, over: 2.0, stray: 300, shape: still(logo, { turn: rock(end.start + 2, 0.1, 0.03), at: () => [0, 0, 1] }) },
  { at: LAST, over: 1.35, stray: 90, shape: one((t) => 1 - ease(t, total - 0.42, 0.36)) },
];

/** The light behind the dots: [when, over, colour, x, y]. */
const NIGHT = [0.022, 0.036, 0.085];
const GROUND = [
  [-10, 1, [0.012, 0.018, 0.04], 0, 0],
  [orbit.start, 2, [0.016, 0.03, 0.08], 300, 60],
  [ask.start, 1.5, NIGHT, 0, 60],
  [code.start + 2, 2, [0.02, 0.036, 0.08], 420, -100],
  [agent.start, 2, [0.03, 0.036, 0.1], 0, 0],
  [molt.start, 2, [0.016, 0.034, 0.09], 300, -100],
  [C.start, 2, [0.085, 0.026, 0.014], 330, -40],
  [F.start, 2, [0.01, 0.06, 0.036], 0, -200],
  [X.start, 2, [0.07, 0.046, 0.01], 60, -200],
  [ship.start, 2, [0.012, 0.06, 0.044], 0, 60],
  [hubAt - 0.4, 2, NIGHT, 0, 40],
  [end.start, 2, [0.026, 0.044, 0.11], 0, 180],
  [LAST, 1.6, [0.006, 0.009, 0.02], 0, 0],
];

// ---- drawing the dots ---------------------------------------------------------------------
const light = new Light($("#light"), DOTS, query.has("scale") ? +query.get("scale") : devicePixelRatio);
const [A, B] = [buffer(), buffer()];
const WAIT = Float32Array.from({ length: DOTS }, (_, i) => (i / DOTS) * 0.5 + dice(i) * 0.12);
const STRAY = [1, 2, 3].map((k) => Float32Array.from({ length: DOTS }, (_, i) => dice(i, k) - 0.5));

function dots(t) {
  let k = CUES.length - 1;
  while (CUES[k].at > t) k--;
  const cue = CUES[k];
  const m = clamp((t - cue.at) / cue.over);
  cue.shape(B, t);
  const moving = m < 1 && k > 0;
  if (moving) CUES[k - 1].shape(A, t);
  const { data } = light;
  // Behind a window the dots keep quiet.
  const hush = 1 - 0.85 * during(t, code.start + 0.2, said("code", "You can read") + 0.9, 0.7);
  for (let i = 0; i < DOTS; i++) {
    let [x, y, z, r, g, b, s] = [B.x[i], B.y[i], B.z[i], B.r[i], B.g[i], B.b[i], B.s[i]];
    if (moving) {
      const u = smooth(clamp((m - WAIT[i]) / 0.38));
      if (u < 1) {
        const off = Math.sin(Math.PI * u);
        const far = off * cue.stray;
        x = mix(A.x[i], x, u) + STRAY[0][i] * far * 0.5;
        y = mix(A.y[i], y, u) + STRAY[1][i] * far;
        z = mix(A.z[i], z, u) + STRAY[2][i] * far * 1.6;
        // Light while it flies, so the change itself is bright.
        const lift = 1 + off * 0.5;
        r = mix(A.r[i], r, u) * lift + off * 0.035;
        g = mix(A.g[i], g, u) * lift + off * 0.05;
        b = mix(A.b[i], b, u) * lift + off * 0.09;
        s = mix(A.s[i], s, u);
      }
    }
    const near = AWAY / Math.max(200, AWAY - z);
    data[i * 6] = x * near;
    data[i * 6 + 1] = y * near;
    data[i * 6 + 2] = s * near;
    data[i * 6 + 3] = r * hush;
    data[i * 6 + 4] = g * hush;
    data[i * 6 + 5] = b * hush;
  }
  const ground = [0, 0, 0, 0, 0];
  for (const [from, over, tone, x, y] of GROUND) {
    const u = ease(t, from, over);
    [...tone, x, y].forEach((v, j) => (ground[j] = mix(ground[j], v, u)));
  }
  const earth = during(t, orbit.start + 0.7, app.start + 1.4, 1.1);
  const warm = during(t, C.start + 0.5, F.start + 0.9, 1.1);
  const pose = warm > 0 ? climatePose(t) : satellitePose(t);
  light.draw({
    globe: [pose.x, pose.y, pose.unit * 0.985, Math.max(earth, warm)],
    glow: warm > 0 ? [0.95, 0.3, 0.1] : [0.24, 0.42, 1],
    ground: ground.slice(0, 3),
    groundAt: ground.slice(3),
    time: t,
    dim: 1 - ease(t, total - 0.3, 0.28),
  });
}

// ---- the rest of the picture --------------------------------------------------------------------
const show = (el, k, move = "") => {
  el.style.opacity = k;
  el.style.visibility = k > 0.002 ? "visible" : "hidden";
  el.style.transform = move;
};
/** In from a little below, and out where it stands. */
const rise = (el, t, a, b, { by = 26, len = 0.55, base = "" } = {}) => show(el, Math.min(out(t, a, len), 1 - ease(t, b - 0.4, 0.4)), `${base} translateY(${(1 - out(t, a, len)) * by}px)`);
const make = (into, className, html) => {
  const el = document.createElement("div");
  el.className = className;
  el.innerHTML = html;
  $(into).append(el);
  return el;
};
const put = (el, x, y) => {
  el.style.left = `${x + 960}px`;
  el.style.top = `${540 - y}px`;
};

const cardEls = CARDS.map(([name, kind, x, y, rows, from]) => {
  const el = make("#cards", "card", `<b>${name}<em>${kind}</em></b><span>${rows}</span><span class="from">${from}</span>`);
  el.style.width = `${at[name].w}px`;
  put(el, x - at[name].w / 2, y + 52);
  return { el, x, rows: el.children[1], from: el.children[2] };
});
const appEl = make("#cards", "card app", `<img src="../shots/app/${FRAMES - 1}.jpg" alt=""><b>the app<em>view</em></b>`.replace(`${FRAMES - 1}.jpg`, `${String(FRAMES - 1).padStart(4, "0")}.jpg`));
put(appEl, appCard.x - 170, appCard.y + 130);
await appEl.querySelector("img").decode();

const count = (n) => Math.round(n).toLocaleString("en-US");
const pileEls = PILES.map((p) => {
  const big = p.across > 40;
  const el = make("#piles", `pile${big ? "" : " small"}`, `<b></b><span>${p.name}</span>`);
  const height = (((p.rows / 72092) * (DOTS - 1800)) / p.across) * GAP;
  put(el, p.x, FLOOR + height + (big ? 122 : 104));
  return el;
});
const nameEls = STREAMS.map(([name, [x, y]]) => {
  const el = make("#names", "name", name);
  el.style.top = `${540 - y - 27}px`;
  if (x < 0) el.style.right = `${1920 - (x + 960) + 14}px`;
  else el.style.left = `${x + 960 + 14}px`;
  return el;
});
const runEls = POSES.map((pose, k) => {
  const el = make("#shells", `run${k === 4 ? " now" : ""}`, k === 4 ? "now" : `run ${k + 1}`);
  const near = AWAY / (AWAY - pose.z);
  put(el, (pose.x + 10) * near, (pose.y - 236) * near);
  return el;
});
const perkEls = [["sign-in", "sign-in"], ["sharing", "sharing"], ["emailed reports", "emailed reports"]].map(([name, phrase]) => ({ el: make("#perks", "", name), at: said("ship", phrase) }));

/** Puts the point (fx, fy) of a 1600x1000 window, as shares of it, at (cx, cy) on the stage, z times its size. */
const aim = ([fx, fy, z, cx = 960, cy = 540]) => `translate(${cx - fx * 1600 * z}px, ${cy - fy * 1000 * z}px) scale(${z})`;
/** Where a camera is that eases from one key to the next: [when, over, ...values]. */
function path(t, keys) {
  let now = keys[0].slice(2);
  for (const [from, over, ...to] of keys.slice(1)) {
    const u = ease(t, from, over);
    now = now.map((v, j) => mix(v, to[j], u));
  }
  return now;
}
// As many pixels as the footage has, so a 4K render shows all of them.
[$("#footage").width, $("#footage").height] = [footage[0].naturalWidth, footage[0].naturalHeight];
const film = $("#footage").getContext("2d");
let shown = -1;
const typed = (string, t, from, over) => string.slice(0, Math.round(string.length * clamp((t - from) / over)));

function seek(t) {
  dots(t);

  // orbit
  rise($("#legend"), t, said("orbit", "Satellites"), app.start + 0.2);

  // app: the dots' Earth becomes the app's own, and the camera pulls back to the browser it is in.
  {
    const k = during(t, app.start - 0.1, ask.start + 0.35, 0.7);
    const z = mix(1, 0.8, ease(t, app.start + 0.7, 1.9)) - 0.12 * ease(t, ask.start - 0.35, 0.7);
    show($("#app"), k, `translate(${960 - 960 * z}px, ${540 - mix(600, 570, clamp((1 - z) * 5)) * z}px) scale(${z})`);
    if (k > 0) {
      const f = Math.round(clamp((t - app.start) * 30, 0, FRAMES - 1));
      if (f !== shown) film.drawImage(footage[(shown = f)], 0, 0);
    }
  }

  // ask
  {
    const from = said("ask", "Where did");
    rise($("#question"), t, from - 0.45, G.start + 0.2);
    $("#question span").textContent = typed("Where did that come from?", t, from - 0.3, 1.0) || "\u00a0";
  }

  // graph
  {
    const gone = 1 - ease(t, code.start + 0.1, 0.6);
    show($("#cards"), gone > 0 && t > G.start ? 1 : 0);
    const names = ease(t, said("graph", "names the data"), 0.6);
    for (const { el, x, rows, from } of cardEls) {
      show(el, clamp((x + 170 - back(t)) / 130) * gone);
      rows.style.opacity = clamp(1 - names * 2);
      from.style.opacity = clamp(names * 2 - 1);
    }
    show(appEl, ease(t, G.start + 1.0, 0.7) * gone);
    rise($("#graph-title"), t, said("graph", "plain Python"), code.start + 0.4);
  }

  // code: the workbench, then only its editor
  {
    const k = during(t, code.start + 0.15, agent.start + 0.35, 0.7);
    const u = ease(t, code.start + 1.5, 1.5);
    const unit = 1600 / 1440;
    const { panel } = rule;
    const [left, top, wide, tall] = [panel.x * unit, 88 * unit, panel.width * unit, 512 * unit];
    const big = 1.74;
    const z = mix(1 + 0.03 * ease(t, code.start, 2), big, u);
    show($("#bench"), k, `translate(${mix(960 - 800 * z, 64 - left * big, u)}px, ${mix(540 - 500 * z, 540 - (top + tall / 2) * big, u)}px) scale(${z})`);
    $("#bench").style.clipPath = u > 0 ? `inset(${top * u}px ${(1600 - left - wide) * u}px ${(1000 - top - tall) * u}px ${left * u}px round 10px)` : "";
    const ring = $("#rule");
    const r = rule.rule;
    Object.assign(ring.style, { left: `${r.x * unit - 4}px`, top: `${r.y * unit - 4}px`, width: `${r.width * unit - 6}px`, height: `${r.height * unit + 6}px`, opacity: ease(t, said("code", "read the rule") - 0.1, 0.5) });
    show($("#piles"), t > code.start && t < agent.start + 1 ? 1 : 0);
    pileEls.forEach((el, j) => {
      const from = said("code", "change it") + j * 0.18;
      const o = Math.min(out(t, from, 0.6), 1 - ease(t, agent.start - 0.25, 0.4));
      show(el, o, "translateX(-50%)");
      el.firstChild.textContent = count(PILES[j].rows * out(t, from, 1.3));
    });
  }

  // agent
  {
    const a = agent.start;
    const [files, checks, use] = ["adds the file", "checks the result", "Use the one"].map((p) => said("agent", p));
    const k = during(t, a + 0.1, use - 0.1, 0.7);
    const wanted = said("agent", "Ask for");
    show($("#agent"), k, aim(path(t, [[0, 1, 0.5, 0.5, 0.98], [wanted - 0.5, 1.2, 0.82, 0.24, 1.72], [files - 0.55, 1.2, 0.365, 0.6, 1.36], [checks - 0.2, 1.0, 0.63, 0.45, 1.5]])));
    show($("#agent-after"), ease(t, wanted - 0.4, 0.5));
    $("#added").style.opacity = during(t, files + 0.2, checks + 0.4, 0.4);
    show($("#names"), t > use - 1 && t < molt.start + 1 ? 1 : 0);
    nameEls.forEach((el, w) => show(el, Math.min(out(t, said("agent", STREAMS[w][2]) - 0.1, 0.5), 1 - ease(t, molt.start - 0.3, 0.4)), `translateX(${(1 - out(t, said("agent", STREAMS[w][2]) - 0.1, 0.5)) * (STREAMS[w][1][0] < 0 ? -30 : 30)}px)`));
    rise($("#same-tools"), t, said("agent", "or bring"), molt.start + 0.1);
  }

  // molt
  {
    show($("#shells"), t > molt.start && t < C.start + 1 ? 1 : 0);
    runEls.forEach((el, k) => show(el, 0.95 * Math.min(ease(t, k < 4 ? MOLTS[k] + 0.4 : MOLTS[3] + 0.9, 0.5), 1 - ease(t, C.start - 0.3, 0.4)), "translateX(-50%)"));
    const why = said("molt", "That's an");
    rise($("#kept"), t, said("molt", "the rows"), why);
    $("#kept").children[1].style.opacity = ease(t, said("molt", "the exact code"), 0.4);
    rise($("#define"), t, why + 0.15, C.start + 0.2);
  }

  // three more
  for (const [id, scene, next] of [["climate", C, F], ["soccer", F, X], ["taxi", X, ship]]) rise($(`#${id}`), t, id === "climate" ? said("climate", "A hundred") - 0.2 : scene.start + 0.75, next.start + 0.15);

  // ship
  rise($("#free"), t, said("ship", "as static"), hubAt - 0.1);
  show($("#fence"), during(t, hubAt + 0.7, end.start + 0.1, 0.7));
  show($("#perks"), t > hubAt && t < end.start + 1 ? 1 : 0);
  for (const { el, at: from } of perkEls) rise(el, t, from - 0.1, end.start + 0.1);

  // end
  const tag = said("end", "Build and ship");
  rise($("#tagline"), t, tag - 0.1, LAST + 0.1);
  rise($("#command"), t, tag + 1.3, LAST + 0.1);
  $("#command b").innerHTML = (typed("uvx exuvia init my-app", t, tag + 1.6, 1.1) || "&nbsp;") + "";
  rise($("#where"), t, tag + 2.5, LAST + 0.1);
}

window.FILM = { total, scenes: S, poster: LAST - 0.35, cues: CUES.slice(1).map((c) => c.at), molts: MOLTS };
window.seek = seek;
seek(0);
window.READY = true;
if (!query.has("render")) {
  if (query.has("t")) seek(+query.get("t"));
  else {
    const from = +(query.get("from") ?? 0);
    const begun = performance.now();
    const play = () => {
      seek((from + (performance.now() - begun) / 1000) % total);
      requestAnimationFrame(play);
    };
    play();
  }
}
