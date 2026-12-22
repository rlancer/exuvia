import type { Line } from "./engine";
import { AWAY, CLIMB, FALL, GROUND, SCATTER, yOf } from "./scale";

export interface PackRow {
  packed_through: string;
  objects: number;
  start: string;
  since_launch: string;
  lasted: string;
  first_km: string;
  latest_km: string;
  inclination: string;
  flags: string;
  country: string;
  fleet: string;
  event: string;
}
export interface BreakupRow {
  rank: number;
  parent_id: string;
  name: string;
  broke_up: string;
  pieces: number;
  still_up: number;
  median_km: number;
  parent_km: number | null;
}
export interface CountryRow {
  country: string;
  launched: number;
  still_up: number;
}
export interface FleetRow {
  fleet: string;
  launched: number;
  still_up: number;
  working: number;
}

export const SATELLITE = 0;
export const DEBRIS = 3;
export const UP = 0;
export const DOWN = 1;
export const LOST = 2;
export const LEFT = 3;

export interface Sky {
  count: number;
  /** Days since 1957 began. An object that is not down has no end: 0. */
  start: Uint16Array;
  launch: Uint16Array;
  end: Uint16Array;
  /** The same as places on the chart. */
  x0: Float32Array;
  x1: Float32Array;
  /** Heights on the chart: where it broke off, first recorded, latest. */
  from: Float32Array;
  first: Float32Array;
  latest: Float32Array;
  firstKm: Uint16Array;
  latestKm: Uint16Array;
  lean: Uint8Array;
  kind: Uint8Array;
  fate: Uint8Array;
  working: Uint8Array;
  country: Uint8Array;
  fleet: Uint8Array;
  event: Uint8Array;
  countries: CountryRow[];
  fleets: FleetRow[];
  breakups: BreakupRow[];
  /** How many were in orbit on each day. */
  inOrbit: Int32Array;
  today: number;
  /** Today on the chart. */
  now: number;
}

const DAY = 86_400_000;
const EPOCH = Date.UTC(1957, 0, 1);
const yearStart = new Map<number, number>();
export const dayOf = (iso: string) => Math.round((Date.parse(`${iso.slice(0, 10)}T00:00:00Z`) - EPOCH) / DAY);
export const isoOf = (day: number) => new Date(EPOCH + day * DAY).toISOString().slice(0, 10);
export function xOfDay(day: number): number {
  const y = new Date(EPOCH + Math.floor(day) * DAY).getUTCFullYear();
  let from = yearStart.get(y);
  if (from === undefined) yearStart.set(y, (from = (Date.UTC(y, 0, 1) - EPOCH) / DAY));
  return (y + (day - from) / 365.25 - 1950) / 10;
}
export const xOf = (iso: string) => xOfDay(dayOf(iso));
export const xOfYear = (year: number) => (year - 1950) / 10;
/** The day at a place on the chart, to within one. */
export const dayAt = (x: number) => Math.round((x * 10 + 1950 - 1957) * 365.25);

const DATE = new Intl.DateTimeFormat("en-US", { month: "long", day: "numeric", year: "numeric", timeZone: "UTC" });
export const dateOf = (day: number) => DATE.format(EPOCH + day * DAY);
export const yearOf = (x: number) => Math.floor(1950 + x * 10 + 1e-3);
export const count = (n: number) => n.toLocaleString("en-US");

function bytes(text: string): ArrayBuffer {
  const raw = atob(text);
  const out = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out.buffer;
}

export function unpack(row: PackRow, breakups: BreakupRow[], countries: CountryRow[], fleets: FleetRow[]): Sky {
  const n = row.objects;
  const start = new Uint16Array(bytes(row.start));
  const sinceLaunch = new Uint16Array(bytes(row.since_launch));
  const end = new Uint16Array(bytes(row.lasted));
  const firstKm = new Uint16Array(bytes(row.first_km));
  const latestKm = new Uint16Array(bytes(row.latest_km));
  const flags = new Uint8Array(bytes(row.flags));
  const event = new Uint8Array(bytes(row.event));
  const today = dayOf(row.packed_through);
  const launch = new Uint16Array(n);
  const [x0, x1, from, first, latest] = [0, 1, 2, 3, 4].map(() => new Float32Array(n));
  const [kind, fate, working] = [0, 1, 2].map(() => new Uint8Array(n));
  const change = new Int32Array(today + 2);
  const broke = breakups.map((b) => ({ day: dayOf(b.broke_up), y: b.parent_km ? yOf(b.parent_km) : null }));
  for (let i = 0; i < n; i++) {
    if (i) start[i] += start[i - 1];
    launch[i] = start[i] - sinceLaunch[i];
    if (end[i]) end[i] += start[i];
    kind[i] = flags[i] & 3;
    fate[i] = (flags[i] >> 2) & 3;
    working[i] = flags[i] >> 4;
    x0[i] = xOfDay(start[i]);
    x1[i] = end[i] ? xOfDay(end[i]) : 0;
    // Where no height is known, the object is drawn low: it was on its way to somewhere.
    first[i] = yOf(firstKm[i] || latestKm[i] || 300);
    latest[i] = fate[i] === LEFT ? AWAY : latestKm[i] ? yOf(latestKm[i]) : first[i];
    from[i] = first[i];
    if (event[i]) {
      const b = broke[event[i] - 1];
      if (b.y !== null && Math.abs(b.day - start[i]) < 60) from[i] = b.y;
    }
    // What left does so within weeks.
    if (fate[i] === LEFT) x1[i] = x0[i] + 0.006;
    if (fate[i] === UP || fate[i] === DOWN) {
      change[Math.min(start[i], today)]++;
      if (end[i]) change[Math.min(end[i], today + 1)]--;
    }
  }
  for (let d = 1; d <= today; d++) change[d] += change[d - 1];
  return {
    count: n,
    start,
    launch,
    end,
    x0,
    x1,
    from,
    first,
    latest,
    firstKm,
    latestKm,
    lean: new Uint8Array(bytes(row.inclination)),
    kind,
    fate,
    working,
    country: new Uint8Array(bytes(row.country)),
    fleet: new Uint8Array(bytes(row.fleet)),
    event,
    countries,
    fleets,
    breakups,
    inOrbit: change,
    today,
    now: xOfDay(today),
  };
}

/** start and end; three heights; kind, fate, lean and a random number, for each object. */
export function objects(s: Sky): Float32Array {
  const out = new Float32Array(s.count * 9);
  let seed = 7;
  for (let i = 0; i < s.count; i++) {
    seed = (seed * 16807) % 2147483647;
    out.set([s.x0[i], s.x1[i], s.from[i], s.first[i], s.latest[i], s.kind[i], s.fate[i], (s.lean[i] - 60) / 100, seed / 2147483647], i * 9);
  }
  return out;
}

const smooth = (a: number, b: number, v: number) => {
  const t = Math.max(0, Math.min(1, (v - a) / (b - a)));
  return t * t * (3 - 2 * t);
};
const mix = (a: number, b: number, t: number) => a + (b - a) * t;
/** The height of an object's line at a time, as the shaders work it out. */
export function heightAt(s: Sky, i: number, x: number): number {
  const age = x - s.x0[i];
  const span = Math.max((s.x1[i] || s.now) - s.x0[i], 1e-5);
  const y = mix(s.from[i], s.first[i], smooth(0, SCATTER, age));
  const share = Math.max(0, Math.min(1, age / span));
  if (s.fate[i] === DOWN) return mix(GROUND, y, (1 - share) ** FALL);
  if (s.fate[i] === LEFT) return mix(s.first[i], s.latest[i], share);
  return mix(y, s.latest[i], s.kind[i] === SATELLITE ? smooth(0, CLIMB, age) : share);
}
export const isUp = (s: Sky, i: number, day: number) => (s.fate[i] === UP || s.fate[i] === DOWN) && s.start[i] <= day && (!s.end[i] || s.end[i] > day);

/** One object's line, to be drawn on its own. */
export function trail(s: Sky, i: number, color: Line["color"], width = 4): Line {
  const to = s.x1[i] || s.now;
  const steps = 90;
  const points = new Float32Array((steps + 1) * 2);
  for (let k = 0; k <= steps; k++) {
    const u = k / steps;
    const x = mix(s.x0[i], to, u < 0.5 ? 4 * u ** 3 : 1 - 4 * (1 - u) ** 3);
    points.set([x, heightAt(s, i, x)], k * 2);
  }
  return { points, color, width };
}

export const INK: Record<number, Line["color"]> = { 0: [0.09, 0.14, 0.6], 1: [0.32, 0.37, 0.45], 2: [0.32, 0.37, 0.45], 3: [0.88, 0.22, 0.07] };
export const KIND = ["Satellite", "Rocket stage", "Part", "Debris"];

export type Show = { key: string; label: string; test: (i: number) => boolean };
/** 255 for the objects that pass, 0 for the others. */
export function picks(s: Sky, test: (i: number) => boolean): Uint8Array {
  const out = new Uint8Array(s.count);
  for (let i = 0; i < s.count; i++) if (test(i)) out[i] = 255;
  return out;
}

/** The catalog writes debris as "deb Kosmos-1408". */
export function nameOf(names: string[] | null, i: number): string {
  const name = names?.[i] ?? "";
  const debris = /^(?:Probable )?deb (.+?)(?: \*)?$/.exec(name);
  return debris ? `Piece of ${known(debris[1])}` : name;
}

/** What the story says about the whole record. */
export interface Totals {
  up: number;
  lately: number;
  before: number;
  working: number;
  starlink: FleetRow;
  starlinkKm: number;
  low: number;
  belt: number;
  beltUp: number;
  soviet: number;
  sovietShare: number;
  sovietQuick: number;
}
const BELT = 35786;
export const inBelt = (s: Sky, i: number) => Math.abs(s.firstKm[i] - BELT) <= 300;
export function totals(s: Sky): Totals {
  const [y2020, y1992] = [dayOf("2020-01-01"), dayOf("1992-01-01")];
  const su = s.countries.findIndex((c) => c.country === "Soviet Union");
  const t = { up: 0, lately: 0, before: 0, working: 0, low: 0, belt: 0, beltUp: 0, soviet: 0, sovietQuick: 0 };
  const fleet = s.fleets.findIndex((f) => f.fleet === "Starlink") + 1;
  const heights: number[] = [];
  let early = 0;
  for (let i = 0; i < s.count; i++) {
    const up = s.fate[i] === UP;
    if (up) {
      t.up++;
      if ((s.latestKm[i] || s.firstKm[i]) <= 2000) t.low++;
    }
    if (inBelt(s, i)) {
      t.belt++;
      if (up) t.beltUp++;
    }
    t.working += s.working[i];
    if (up && s.fleet[i] === fleet) heights.push(s.latestKm[i]);
    if (s.kind[i] !== SATELLITE) continue;
    if (s.launch[i] >= y2020) t.lately++;
    else t.before++;
    if (s.launch[i] < y1992) {
      early++;
      if (s.country[i] === su) {
        t.soviet++;
        if (s.fate[i] === DOWN && s.end[i] - s.launch[i] <= 30) t.sovietQuick++;
      }
    }
  }
  return { ...t, starlink: s.fleets[fleet - 1], starlinkKm: Math.round(heights.sort((a, b) => a - b)[heights.length >> 1] / 10) * 10, sovietShare: t.soviet / early };
}

export interface Birthday {
  day: number;
  up: number;
  still: number;
  since: number;
  /** The first satellite to go up on that day or after it. */
  next: number;
}
export function birthday(s: Sky, day: number): Birthday {
  const out: Birthday = { day, up: 0, still: 0, since: 0, next: -1 };
  for (let i = 0; i < s.count; i++) {
    if (isUp(s, i, day)) {
      out.up++;
      if (s.fate[i] === UP) out.still++;
    }
    if (s.kind[i] === SATELLITE && s.launch[i] >= day) {
      out.since++;
      if (out.next < 0 || s.launch[i] < s.launch[out.next]) out.next = i;
    }
  }
  return out;
}
/** What anyone would call the first ones; the catalog has their own names. */
const KNOWN: Record<string, string> = { "1-y ISZ": "Sputnik 1", "2-y ISZ": "Sputnik 2", "8K71PS No. M1-10 Stage 2": "Its rocket", "Vanguard I": "Vanguard 1", "FY-1C": "Fengyun 1C", JWST: "James Webb Space Telescope" };
export const known = (name: string) => KNOWN[name] ?? name;
