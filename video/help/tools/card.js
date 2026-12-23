/**
 * The dots on a help video's title card (card.html), drawn as the overview film
 * draws its own (src/shapes.js, src/light.js). They gather into the drawing that
 * `?art=` names: `mark` (exuvia's, the default), `graph` (files that feed an app)
 * or `earth` (the satellites app's).
 *
 * The drawing is a function of time, __cardSeek(t), with t the seconds the card
 * has been on camera: the studio asks for one frame at a time, as a 4K one takes
 * too long to film live. Opened in a browser, the page plays itself.
 */
import { Light } from "../../src/light.js";
import { DOTS, bezier, buffer, clamp, cloud, dice, flying, graph, ink, mix, smooth, still } from "../../src/shapes.js";

const art = new URLSearchParams(location.search).get("art") || "mark";
const MIDDLE = 470; // of the drawing, in the film's pixels from the middle of its 1920

/** What the dots turn into, and the planet behind them if it has one: { shape, planet: [x, y, radius] }. */
async function drawing() {
  if (art === "earth") {
    // The satellites app's own: the Earth with everything in orbit.
    const pose = (t) => ({ x: MIDDLE + 30, y: 0, unit: 300, yaw: -0.5 + t * 0.06, tilt: 0.36 });
    const shape = flying(await cloud("satellites", "../../../site/src/assets/clouds"), pose, { globe: 0.985 });
    return { shape, planet: [MIDDLE + 30, 0, 300 * 0.985] };
  }
  if (art === "graph") {
    const card = (x, y, w, h, tone) => ({ x: MIDDLE + x, y, w, h, tone, on: () => 1 });
    const [green, blue] = [[0.32, 0.78, 0.62], [0.55, 0.75, 1]];
    const cards = [card(-290, 190, 200, 92, green), card(-290, -40, 200, 92, green), card(-10, 75, 200, 92, green), card(-10, -210, 200, 92, green), card(300, -40, 230, 210, blue)];
    const wire = (a, b) => ({ path: bezier([cards[a].x + cards[a].w / 2, cards[a].y], [cards[b].x - cards[b].w / 2, cards[b].y]), tone: [0.07, 0.11, 0.2], on: () => 0.9 });
    return { shape: graph(cards, [wire(0, 2), wire(1, 2), wire(1, 3), wire(2, 4), wire(3, 4)], { front: () => -2000 }) };
  }
  if (art !== "mark") throw new Error(`card.js draws no "${art}"`);
  const image = new Image();
  image.src = "../../assets/exuvia-mark.svg";
  await image.decode();
  const list = ink((pen) => pen.drawImage(image, 960 - 270, 540 - 270, 540, 540), { many: 21000, deep: 50, gain: 0.95 });
  return { shape: still(list, { turn: (t) => [0.2 * Math.sin(t * 0.55), 0.07 * Math.sin(t * 0.4 + 1)], at: () => [MIDDLE, 0, 1] }) };
}

async function start() {
  const { shape, planet } = await drawing();
  const light = new Light(document.querySelector("canvas"), DOTS, Math.min(2, (innerWidth * devicePixelRatio) / 1920));
  const to = buffer();
  const draw = (t) => {
    shape(to, t);
    const here = smooth(clamp(t / 1.6));
    for (let i = 0; i < DOTS; i++) {
      // Each dot comes from its own place in the dust, the near ones first.
      const u = smooth(clamp((t - 0.5 * dice(i, 21)) / 1.3));
      const near = 2200 / (2200 - to.z[i]);
      const k = i * 6;
      light.data[k] = mix((dice(i, 22) - 0.5) * 2300, to.x[i] * near, u);
      light.data[k + 1] = mix((dice(i, 23) - 0.5) * 1300, to.y[i] * near, u);
      light.data[k + 2] = mix(1.7, to.s[i] * near, u);
      const [r, g, b] = [to.r[i], to.g[i], to.b[i]];
      light.data[k + 3] = mix(0.05, r, u);
      light.data[k + 4] = mix(0.07, g, u);
      light.data[k + 5] = mix(0.13, b, u);
    }
    light.draw({ globe: planet ? [...planet, here] : [0, 0, 1, 0], glow: [0.24, 0.42, 1], ground: [0.012, 0.024, 0.07], groundAt: [MIDDLE, 0], time: t, dim: 1 });
  };
  let playing = true;
  window.__cardSeek = (t) => {
    playing = false;
    draw(t);
  };
  const play = (now) => {
    if (!playing) return;
    draw(now / 1000);
    requestAnimationFrame(play);
  };
  requestAnimationFrame(play);
}

window.__cardReady = document.fonts.ready.then(start);
