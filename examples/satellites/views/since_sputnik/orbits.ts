import type { Sky } from "./data";
import { DEBRIS, DOWN, LEFT, LOST, SATELLITE, dayOf } from "./data";

/** Lengths are in Earths: 1 is from its middle to the ground. */
export const EARTH_KM = 6371;
/** The Earth's own turn, in radians per second. */
export const SPIN = 7.2921e-5;
/** How long launches and breakups take to come apart, in days: along their orbit, and around the Earth. */
export const ALONG = 45;
export const AROUND = 1100;
/** Below this, an orbit counts as round, and what falls comes down in a spiral. */
export const ROUND = 0.05;
/** How suddenly something falls: small is late and fast. */
export const FALL = 0.12;
const TAU = Math.PI * 2;

/** Radians per second at `a` Earths from the middle: Kepler's third law. */
const pace = (a: number) => Math.sqrt(398600.4 / (a * EARTH_KM) ** 3);

/** The same shuffle for the same number, from 0 to 1. */
function dice(n: number): number {
  let x = Math.imul(n ^ 0x9e3779b9, 0x85ebca6b);
  x = Math.imul(x ^ (x >>> 13), 0xc2b2ae35);
  return ((x ^ (x >>> 16)) >>> 0) / 4294967296;
}

export const FIELDS: [string, number][] = [["aLife", 4], ["aOrbit", 4], ["aMore", 4], ["aDice", 2]];
export const FLOATS = 14;

/**
 * What the engine needs of every object, FLOATS numbers each:
 * start and end day, first and latest height; inclination, node, argument of perigee, place on the orbit;
 * eccentricity, pace, kind, fate; how far it strays along the orbit and around the Earth.
 *
 * The height, the shape and the lean of each orbit are in the catalog. Which way it faces, and where on it the object is,
 * are not: they are drawn, the same for everything that went up together.
 */
export function orbits(s: Sky): Float32Array {
  const out = new Float32Array(s.count * FLOATS);
  const broke = s.breakups.map((b) => ({ day: dayOf(b.broke_up), a: 1 + (b.parent_km ?? b.median_km) / EARTH_KM }));
  for (let i = 0; i < s.count; i++) {
    const [first, latest] = [(s.firstKm[i] || s.latestKm[i] || 300) / EARTH_KM, (s.latestKm[i] || s.firstKm[i] || 300) / EARTH_KM];
    const flight = s.launch[i] * 256 + s.country[i];
    const b = s.event[i] ? broke[s.event[i] - 1] : null;
    // The pieces that date from the breakup itself, and not from years later.
    const burst = b !== null && Math.abs(b.day - s.start[i]) < 60;
    const ecc = s.ecc[i] / 250;
    // Half-day orbits this far over (Molniya) are flown with the low end in the south.
    const molniya = ecc > 0.6 && s.lean[i] > 60 && s.lean[i] < 66;
    out.set(
      [
        s.start[i],
        s.end[i],
        first,
        latest,
        (s.lean[i] * Math.PI) / 180,
        dice(flight) * TAU,
        molniya ? -Math.PI / 2 : dice(flight + 77) * TAU,
        dice(burst ? s.event[i] * 7919 : flight + 7) * TAU,
        ecc,
        burst ? pace(b.a) : pace(1 + latest),
        s.kind[i],
        s.fate[i],
        dice(i * 3 + 1) * 2 - 1,
        // Only what broke up goes its own way: a constellation keeps its lanes.
        s.kind[i] === DEBRIS ? dice(i * 3 + 2) * 2 - 1 : 0,
      ],
      i * FLOATS,
    );
  }
  return out;
}

const smooth = (a: number, b: number, v: number) => {
  const t = Math.max(0, Math.min(1, (v - a) / (b - a)));
  return t * t * (3 - 2 * t);
};
const mix = (a: number, b: number, t: number) => a + (b - a) * t;

/** An orbit at a moment: size, shape, lean, node, argument of perigee, and the angle from its low end to the object. */
export interface Orbit {
  a: number;
  e: number;
  lean: number;
  node: number;
  arg: number;
  e0: number;
}
/** Where an object is, as the shader works it out, or null if it is not up. */
export function orbitAt(o: Float32Array, i: number, now: number, clock: number, today: number): Orbit | null {
  const at = i * FLOATS;
  const [start, end, first, latest, lean, node, arg, place, e, speed, kind, fate, along, around] = o.subarray(at, at + FLOATS);
  const age = now - start;
  if (age < 0 || (end && now >= end) || fate === LOST || (fate === LEFT && age > 60)) return null;
  const share = Math.min(1, age / Math.max(1, (end || today) - start));
  let h = kind === SATELLITE ? mix(first, latest, smooth(0, 150, age)) : mix(first, latest, share);
  if (fate === DOWN && e < ROUND) h = first * (1 - share) ** FALL;
  if (fate === LEFT) h = first + age * 0.4;
  let m = (place + speed * clock + along * Math.PI * smooth(0, ALONG, age)) % TAU;
  if (m < 0) m += TAU;
  let e0 = m + e * Math.sin(m);
  for (let k = 0; k < 5; k++) e0 -= (e0 - e * Math.sin(e0) - m) / (1 - e * Math.cos(e0));
  return { a: 1 + Math.max(h, 0.012), e, lean, node: node + around * Math.PI * smooth(0, AROUND, age), arg, e0 };
}

/** A point of an orbit in space: x and z are the equator, y is north. */
export function pointOn({ a, e, lean, node, arg }: Orbit, e0: number, out: [number, number, number]): [number, number, number] {
  const [px, py] = [a * (Math.cos(e0) - e), a * Math.sqrt(1 - e * e) * Math.sin(e0)];
  const [ca, sa, cn, sn, ci, si] = [Math.cos(arg), Math.sin(arg), Math.cos(node), Math.sin(node), Math.cos(lean), Math.sin(lean)];
  const [x, y] = [px * ca - py * sa, px * sa + py * ca];
  out[0] = x * cn - y * ci * sn;
  out[1] = y * si;
  out[2] = -(x * sn + y * ci * cn);
  return out;
}
