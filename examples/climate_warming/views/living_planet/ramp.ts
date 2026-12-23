/**
 * The colour of heat, in one place: the globe, the rings, the stations and the
 * page's own charts all read it, so a colour means the same thing everywhere.
 *
 * It behaves like metal. No change is dark, so 1850 looks like the Earth at
 * night; warming glows dull red, then orange, then white. Cooling is blue.
 * Values are linear light and go above 1: the brightest bloom.
 */
type RGB = [number, number, number];

const STOPS: [number, RGB][] = [
  [-4, [0.45, 1.5, 2.6]],
  [-2, [0.03, 0.42, 1.25]],
  [-1, [0.006, 0.12, 0.46]],
  [-0.4, [0.002, 0.03, 0.13]],
  [0, [0, 0, 0]],
  [0.4, [0.05, 0.002, 0.004]],
  [1, [0.26, 0.007, 0.005]],
  [2, [0.85, 0.075, 0.008]],
  [3, [1.6, 0.3, 0.018]],
  [4.5, [2.4, 0.95, 0.1]],
  [6.5, [3.2, 2.2, 0.75]],
  [8, [4, 3.7, 2.9]],
];
export const RAMP_MIN = -4;
export const RAMP_MAX = 8;
/** The planet's mean moves a third as far as a single place does: its charts stretch the ramp by this. */
export const GLOBAL_GAIN = 3.2;

export function heat(c: number): RGB {
  const v = Math.min(RAMP_MAX, Math.max(RAMP_MIN, c));
  let i = 1;
  while (i < STOPS.length - 1 && STOPS[i][0] < v) i++;
  const [a, ca] = STOPS[i - 1];
  const [b, cb] = STOPS[i];
  const t = (v - a) / (b - a);
  return [0, 1, 2].map((k) => ca[k] + (cb[k] - ca[k]) * t) as RGB;
}

/** The ramp as a row of RGBA floats for the graphics card. */
export function heatTexels(n = 256): Float32Array {
  const out = new Float32Array(n * 4);
  for (let i = 0; i < n; i++) {
    out.set(heat(RAMP_MIN + ((RAMP_MAX - RAMP_MIN) * i) / (n - 1)), i * 4);
    out[i * 4 + 3] = 1;
  }
  return out;
}

/** The same colour as CSS, through the same exposure as the globe, over the page's dark. */
export function heatCss(c: number, floor = 0.012): string {
  const [r, g, b] = heat(c);
  const tone = (x: number) => Math.round(255 * Math.pow(1 - Math.exp(-1.35 * x), 1 / 2.2));
  return `rgb(${tone(r + floor)},${tone(g + floor * 1.1)},${tone(b + floor * 1.45)})`;
}

/** For type: never so dark that it can't be read. */
export function heatText(c: number): string {
  const s = Math.sign(c) || 1;
  return heatCss(s * Math.max(2.6, Math.abs(c)), 0.05);
}
