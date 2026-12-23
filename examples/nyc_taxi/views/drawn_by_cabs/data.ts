export interface PrintRow {
  print: string;
  spots: number;
  west: number;
  north: number;
  wide_m: number;
  tall_m: number;
  webp: string;
}
export interface FridayRow {
  friday: string;
  rides: number;
  step: number;
  west: number;
  south: number;
  since: string;
  lasted: string;
  from_x: string;
  from_y: string;
  to_x: string;
  to_y: string;
  crosses: string;
  way: string;
  way_length: string;
  way_x: string;
  way_y: string;
}
export interface HourRow {
  minute: number;
  rides: number;
  miles: number;
  fares: number;
  tips: number;
  total: number;
  passengers: number;
  mph: number;
  to_airports: number;
}
export interface CornerRow {
  part: string;
  rank: number;
  rides: number;
  zone: string;
  lon: number;
  lat: number;
}
export interface CountRow {
  month: string;
  kind: string;
  rides: number;
}
export interface LatestRow {
  friday: string;
  one_in: number;
  cab_rides: number;
  app_rides: number;
  cabs: number;
  apps: number;
  since: string;
  lasted: string;
  from_zone: string;
  to_zone: string;
  zones: string;
  boroughs: string;
  squares: string;
  spots: string;
  spot_x: string;
  spot_y: string;
}

/** A day, in minutes from 5 a.m. to 5 a.m. */
export const DAY = 1440;
export const CAB = 0;
export const APP = 1;

/** Meters east and north of the middle of the map. */
export const placeOf = (lat: number, lon: number): [number, number] => [(lon + 73.98) * 84333, (lat - 40.75) * 111050];

/** Manhattan's streets are turned this much from the compass. */
const TURN = (29 * Math.PI) / 180;
export const SIN = Math.sin(TURN);
export const COS = Math.cos(TURN);

/** The rides of a day, in the order they began. */
export interface Rides {
  count: number;
  /** Minutes since 5 a.m., and how many minutes it took. */
  start: Float32Array;
  mins: Float32Array;
  ax: Float32Array;
  ay: Float32Array;
  bx: Float32Array;
  by: Float32Array;
  /** Which way over the water, or -1. Outbound rides take it backwards. */
  way: Int32Array;
  out: Uint8Array;
  kind: Uint8Array;
  /** 0 to 255, the same for a ride every time: who stays when only some are shown. */
  seed: Uint8Array;
  /** The first ride of each minute, for each kind that is sorted by itself. */
  runs: Int32Array[];
  ways: { from: Int32Array; x: Float32Array; y: Float32Array };
}

function bytes(text: string): Uint8Array {
  const raw = atob(text);
  const out = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out;
}
/** Two bytes a number, all the low ones first. */
function halves(text: string): Int32Array {
  const b = bytes(text);
  const n = b.length / 2;
  const out = new Int32Array(n);
  for (let i = 0; i < n; i++) out[i] = b[i] | (b[n + i] << 8);
  return out;
}
/** Steps from one number to the next, a small one either way being a small number. */
function swings(text: string): Int32Array {
  const out = halves(text);
  let at = 0;
  for (let i = 0; i < out.length; i++) out[i] = at += out[i] & 1 ? -(out[i] + 1) / 2 : out[i] / 2;
  return out;
}
/** Random, and the same on every visit. */
function dice(seed: number): () => number {
  let s = seed;
  return () => {
    s = (s + 0x6d2b79f5) | 0;
    let t = Math.imul(s ^ (s >>> 15), 1 | s);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
const minutesOf = (lasted: string, i: number) => 2 ** ((lasted.charCodeAt(i) - 35) / 5);

function empty(n: number): Rides {
  return {
    count: n,
    start: new Float32Array(n),
    mins: new Float32Array(n),
    ax: new Float32Array(n),
    ay: new Float32Array(n),
    bx: new Float32Array(n),
    by: new Float32Array(n),
    way: new Int32Array(n).fill(-1),
    out: new Uint8Array(n),
    kind: new Uint8Array(n),
    seed: new Uint8Array(n),
    runs: [],
    ways: { from: new Int32Array(1), x: new Float32Array(0), y: new Float32Array(0) },
  };
}
/** Minutes for the rides from `from` to `to`, and where each minute starts among them. */
function times(r: Rides, since: Uint8Array, lasted: string, from: number, to: number, random: () => number): void {
  const run = new Int32Array(DAY + 1).fill(to);
  let minute = 0;
  let next = 0;
  for (let i = from; i < to; i++) {
    minute += since[i];
    while (next <= minute) run[next++] = i;
    // The files have whole minutes for half the rides.
    r.start[i] = minute + random();
    r.mins[i] = minutesOf(lasted, i);
    r.seed[i] = random() * 256;
  }
  r.runs.push(run);
}

export function unpackFriday(row: FridayRow): Rides {
  const n = Number(row.rides);
  const r = empty(n);
  const random = dice(2010);
  const spot = (at: number, low: number) => low + (at + random() - 0.5) * row.step;
  times(r, bytes(row.since), row.lasted, 0, n, random);
  const [fx, fy, tx, ty] = [swings(row.from_x), swings(row.from_y), halves(row.to_x), halves(row.to_y)];
  for (let i = 0; i < n; i++) {
    r.ax[i] = spot(fx[i], row.west);
    r.ay[i] = spot(fy[i], row.south);
    r.bx[i] = spot(tx[i], row.west);
    r.by[i] = spot(ty[i], row.south);
  }
  const lengths = bytes(row.way_length);
  const [wx, wy] = [swings(row.way_x), swings(row.way_y)];
  const from = new Int32Array(lengths.length + 1);
  lengths.forEach((length, w) => (from[w + 1] = from[w] + length));
  r.ways = { from, x: Float32Array.from(wx, (v) => row.west + v * row.step), y: Float32Array.from(wy, (v) => row.south + v * row.step) };
  const [crosses, way] = [halves(row.crosses), halves(row.way)];
  let at = 0;
  for (let k = 0; k < crosses.length; k++) {
    at += crosses[k];
    r.way[at] = way[k];
    const w = from[way[k]];
    const far = (x: number, y: number) => Math.hypot(x - r.ways.x[w], y - r.ways.y[w]);
    r.out[at] = far(r.bx[at], r.by[at]) < far(r.ax[at], r.ay[at]) ? 1 : 0;
  }
  return r;
}

/** What a spot is called, and the latest Friday. */
export interface Zones {
  names: string[];
  boroughs: string[];
  /** The zone of a spot, or -1 in the water and out of town. */
  at: (x: number, y: number) => number;
  /** A spot on a street of each zone, close to its middle. */
  middle: (zone: number) => [number, number];
}
export function unpackZones(row: LatestRow): Zones {
  const names = row.zones.split("|");
  const squares = swings(row.squares);
  const at = (x: number, y: number) => {
    const [i, j] = [Math.floor((x + 23700) / 120), Math.floor((y + 28800) / 120)];
    return i >= 0 && i < 396 && j >= 0 && j < 400 ? squares[j * 396 + i] - 1 : -1;
  };
  const sums = names.map(() => [0, 0, 0]);
  for (let k = 0; k < squares.length; k++)
    if (squares[k]) {
      const s = sums[squares[k] - 1];
      s[0] += -23640 + (k % 396) * 120;
      s[1] += -28740 + Math.floor(k / 396) * 120;
      s[2]++;
    }
  return { names, boroughs: row.boroughs.split("|"), at, middle: (z) => [sums[z][0] / (sums[z][2] || 1), sums[z][1] / (sums[z][2] || 1)] };
}

export interface Latest {
  rides: Rides;
  friday: string;
  oneIn: number;
  cabRides: number;
  appRides: number;
  /** The part of each kind's rides that begin outside Manhattan, 0 to 1. */
  cabsOutside: number;
  appsOutside: number;
}
export function unpackLatest(row: LatestRow): Latest {
  const [cabs, apps] = [Number(row.cabs), Number(row.apps)];
  const n = cabs + apps;
  const r = empty(n);
  const random = dice(2026);
  const since = bytes(row.since);
  times(r, since, row.lasted, 0, cabs, random);
  times(r, since, row.lasted, cabs, n, random);
  const spots = bytes(row.spots);
  const first = new Int32Array(spots.length + 1);
  spots.forEach((many, z) => (first[z + 1] = first[z] + many));
  // Out here they are signed.
  const signed = (v: number) => (v > 32767 ? v - 65536 : v);
  const [sx, sy] = [halves(row.spot_x), halves(row.spot_y)];
  const put = (zone: number) => first[zone] + Math.floor(random() * spots[zone]);
  const boroughs = row.boroughs.split("|");
  const outside = [0, 0];
  const [from, to] = [halves(row.from_zone), halves(row.to_zone)];
  for (let i = 0; i < n; i++) {
    const [a, b] = [put(from[i]), put(to[i])];
    r.kind[i] = i < cabs ? CAB : APP;
    r.ax[i] = signed(sx[a]) + random() * 30 - 15;
    r.ay[i] = signed(sy[a]) + random() * 30 - 15;
    r.bx[i] = signed(sx[b]) + random() * 30 - 15;
    r.by[i] = signed(sy[b]) + random() * 30 - 15;
    if (boroughs[from[i]] !== "Manhattan") outside[r.kind[i]]++;
  }
  return {
    rides: r,
    friday: String(row.friday).slice(0, 10),
    oneIn: Number(row.one_in),
    cabRides: Number(row.cab_rides),
    appRides: Number(row.app_rides),
    cabsOutside: outside[0] / cabs,
    appsOutside: outside[1] / apps,
  };
}

/** The points a ride goes by, into `px` and `py`, and how many. Only the ends are in the data. */
export function route(r: Rides, i: number, px: Float32Array, py: Float32Array): number {
  let n = 0;
  const put = (x: number, y: number) => {
    px[n] = x;
    py[n++] = y;
  };
  /** Along the avenue and along the street, one of them first. */
  const turn = (ax: number, ay: number, bx: number, by: number) => {
    const across = (r.seed[i] & 1 ? [ax, ay] : [bx, by]) as [number, number];
    const along = (r.seed[i] & 1 ? [bx, by] : [ax, ay]) as [number, number];
    const u = across[0] * COS - across[1] * SIN;
    const v = along[0] * SIN + along[1] * COS;
    put(u * COS + v * SIN, v * COS - u * SIN);
  };
  put(r.ax[i], r.ay[i]);
  const w = r.way[i];
  if (w < 0) turn(r.ax[i], r.ay[i], r.bx[i], r.by[i]);
  else {
    const { from, x, y } = r.ways;
    const [a, b] = [from[w], from[w + 1] - 1];
    if (r.out[i]) {
      turn(r.ax[i], r.ay[i], x[b], y[b]);
      for (let k = b; k >= a; k--) put(x[k], y[k]);
    } else {
      for (let k = a; k <= b; k++) put(x[k], y[k]);
      turn(x[b], y[b], r.bx[i], r.by[i]);
    }
  }
  put(r.bx[i], r.by[i]);
  return n;
}

/** Rides begun per square of the city, for a skyline of them. Squares are turned with the streets. */
export interface Skyline {
  count: number;
  /** Across and along, in squares. */
  at: Float32Array;
  /** Rides begun before each ten minutes, square after square. */
  before: Uint16Array;
}
export const SQUARE = 100;
const SLOTS = DAY / 10 + 1;
export function skyline(r: Rides): Skyline {
  const squares = new Map<number, number>();
  const tally: number[] = [];
  const of = new Int32Array(r.count);
  for (let i = 0; i < r.count; i++) {
    const u = Math.floor((r.ax[i] * COS - r.ay[i] * SIN) / SQUARE);
    const v = Math.floor((r.ax[i] * SIN + r.ay[i] * COS) / SQUARE);
    const key = (v + 1000) * 4096 + u + 1000;
    let square = squares.get(key);
    if (square === undefined) squares.set(key, (square = tally.push(0) - 1));
    tally[square]++;
    of[i] = square;
  }
  const rank = tally.map((many, k) => (many >= 8 ? k : -1)).filter((k) => k >= 0);
  const place = new Int32Array(tally.length).fill(-1);
  rank.forEach((k, n) => (place[k] = n));
  const at = new Float32Array(rank.length * 2);
  for (const [key, k] of squares) if (place[k] >= 0) at.set([(key % 4096) - 1000, Math.floor(key / 4096) - 1000], place[k] * 2);
  const before = new Uint16Array(rank.length * SLOTS);
  for (let i = 0; i < r.count; i++) if (place[of[i]] >= 0) before[place[of[i]] * SLOTS + Math.floor(r.start[i] / 10) + 1]++;
  for (let n = 0; n < rank.length; n++) for (let s = 1; s < SLOTS; s++) before[n * SLOTS + s] += before[n * SLOTS + s - 1];
  return { count: rank.length, at, before };
}
/** Rides begun in a square before a minute, between ten minutes a mix of both. */
export function begunBefore(s: Skyline, n: number, minute: number): number {
  const at = Math.max(0, Math.min(SLOTS - 1, minute / 10));
  const k = Math.min(SLOTS - 2, Math.floor(at));
  const a = s.before[n * SLOTS + k];
  return a + (s.before[n * SLOTS + k + 1] - a) * (at - k);
}

/** Rides a month since 2009, yellow cabs beside the cars you call with a phone. */
export interface Years {
  months: string[];
  cabs: number[];
  apps: number[];
  /** The month of the Friday. */
  then: number;
  last: number;
  all: number;
}
export function yearsOf(rows: CountRow[], friday: string): Years {
  const months = [...new Set(rows.filter((r) => r.kind === "yellow").map((r) => r.month))].sort();
  const of = new Map(rows.map((r) => [`${r.kind} ${r.month}`, Number(r.rides)]));
  const cabs = months.map((m) => of.get(`yellow ${m}`)!);
  // Uber and Lyft have files of their own since February 2019, and were among the other for-hire cars before.
  const apps = months.map((m) => of.get(`fhvhv ${m}`) ?? (m < "2019-02" ? of.get(`fhv ${m}`) : undefined) ?? 0);
  // The newest month of one can be out before the other's.
  while (apps[apps.length - 1] === 0) [months, cabs, apps].forEach((list) => list.pop());
  return { months, cabs, apps, then: months.indexOf(friday.slice(0, 7)), last: months.length - 1, all: rows.reduce((sum, r) => sum + Number(r.rides), 0) };
}

/** When the sun rises and sets in New York on a date, in minutes since 5 a.m. on the clock. */
export function sunOf(iso: string): { rise: number; set: number } {
  const date = new Date(`${iso}T12:00:00Z`);
  const day = (date.getTime() - Date.UTC(date.getUTCFullYear(), 0, 0)) / 86_400_000;
  // The series of G. W. Spencer, 1971.
  const g = ((day - 1) / 365) * 2 * Math.PI;
  const late = 229.18 * (0.000075 + 0.001868 * Math.cos(g) - 0.032077 * Math.sin(g) - 0.014615 * Math.cos(2 * g) - 0.040849 * Math.sin(2 * g));
  const lean = 0.006918 - 0.399912 * Math.cos(g) + 0.070257 * Math.sin(g) - 0.006758 * Math.cos(2 * g) + 0.000907 * Math.sin(2 * g) - 0.002697 * Math.cos(3 * g) + 0.00148 * Math.sin(3 * g);
  const lat = (40.75 * Math.PI) / 180;
  const half = (Math.acos((Math.sin(-0.01454) - Math.sin(lat) * Math.sin(lean)) / (Math.cos(lat) * Math.cos(lean))) * 720) / Math.PI;
  const hour = Number(new Intl.DateTimeFormat("en-US", { hour: "numeric", hourCycle: "h23", timeZone: "America/New_York" }).format(date));
  // `hour` is what the clock says at 12:00 UTC; the sun is overhead four minutes later for each degree west.
  const noon = hour * 60 + 73.98 * 4 - late;
  return { rise: noon - half - 300, set: noon + half - 300 };
}

export const count = (n: number) => Math.round(n).toLocaleString("en-US");
export const percent = (part: number) => `${Math.round(part * 100)}%`;
/** A minute since 5 a.m., as a clock says it. */
export function clock(minute: number): string {
  const m = (((Math.floor(minute) + 300) % DAY) + DAY) % DAY;
  const h = Math.floor(m / 60);
  return `${h % 12 || 12}:${String(m % 60).padStart(2, "0")} ${h < 12 ? "a.m." : "p.m."}`;
}
const DATE = new Intl.DateTimeFormat("en-US", { weekday: "long", month: "long", day: "numeric", year: "numeric", timeZone: "UTC" });
export const dateOf = (iso: string) => DATE.format(Date.parse(`${iso.slice(0, 10)}T00:00:00Z`));
const MONTH = new Intl.DateTimeFormat("en-US", { month: "long", year: "numeric", timeZone: "UTC" });
export const monthOf = (iso: string) => MONTH.format(Date.parse(`${iso.slice(0, 7)}-01T00:00:00Z`));
