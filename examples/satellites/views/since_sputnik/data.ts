export interface PackRow {
  packed_through: string;
  objects: number;
  start: string;
  since_launch: string;
  lasted: string;
  first_km: string;
  latest_km: string;
  inclination: string;
  eccentricity: string;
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
  firstKm: Uint16Array;
  latestKm: Uint16Array;
  lean: Uint8Array;
  /** How stretched its orbit is, in 250ths. */
  ecc: Uint8Array;
  kind: Uint8Array;
  fate: Uint8Array;
  working: Uint8Array;
  country: Uint8Array;
  fleet: Uint8Array;
  event: Uint8Array;
  countries: CountryRow[];
  fleets: FleetRow[];
  breakups: BreakupRow[];
  /** How many were in orbit on each day, and how many of each kind. */
  inOrbit: Int32Array;
  byKind: Int32Array[];
  today: number;
}

const DAY = 86_400_000;
const EPOCH = Date.UTC(1957, 0, 1);
export const dayOf = (iso: string) => Math.round((Date.parse(`${iso.slice(0, 10)}T00:00:00Z`) - EPOCH) / DAY);
export const isoOf = (day: number) => new Date(EPOCH + day * DAY).toISOString().slice(0, 10);
export const yearOf = (day: number) => new Date(EPOCH + Math.floor(day) * DAY).getUTCFullYear();

const DATE = new Intl.DateTimeFormat("en-US", { month: "long", day: "numeric", year: "numeric", timeZone: "UTC" });
export const dateOf = (day: number) => DATE.format(EPOCH + day * DAY);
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
  const [kind, fate, working] = [0, 1, 2].map(() => new Uint8Array(n));
  const byKind = [0, 1, 2, 3].map(() => new Int32Array(today + 2));
  for (let i = 0; i < n; i++) {
    if (i) start[i] += start[i - 1];
    launch[i] = start[i] - sinceLaunch[i];
    if (end[i]) end[i] += start[i];
    kind[i] = flags[i] & 3;
    fate[i] = (flags[i] >> 2) & 3;
    working[i] = flags[i] >> 4;
    if (fate[i] === UP || fate[i] === DOWN) {
      byKind[kind[i]][Math.min(start[i], today)]++;
      if (end[i]) byKind[kind[i]][Math.min(end[i], today + 1)]--;
    }
  }
  const inOrbit = new Int32Array(today + 1);
  for (const change of byKind)
    for (let d = 0; d <= today; d++) {
      if (d) change[d] += change[d - 1];
      inOrbit[d] += change[d];
    }
  return {
    count: n,
    start,
    launch,
    end,
    firstKm,
    latestKm,
    lean: new Uint8Array(bytes(row.inclination)),
    ecc: new Uint8Array(bytes(row.eccentricity)),
    kind,
    fate,
    working,
    country: new Uint8Array(bytes(row.country)),
    fleet: new Uint8Array(bytes(row.fleet)),
    event,
    countries,
    fleets,
    breakups,
    inOrbit,
    byKind,
    today,
  };
}

export const isUp = (s: Sky, i: number, day: number) => (s.fate[i] === UP || s.fate[i] === DOWN) && s.start[i] <= day && (!s.end[i] || s.end[i] > day);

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
  lately: number;
  before: number;
  working: number;
  starlink: FleetRow;
  starlinkKm: number;
  beltUp: number;
}
const BELT = 35786;
export const inBelt = (s: Sky, i: number) => Math.abs((s.latestKm[i] || s.firstKm[i]) - BELT) <= 500;
export function totals(s: Sky): Totals {
  const y2020 = dayOf("2020-01-01");
  const t = { lately: 0, before: 0, working: 0, beltUp: 0 };
  const fleet = s.fleets.findIndex((f) => f.fleet === "Starlink") + 1;
  const heights: number[] = [];
  for (let i = 0; i < s.count; i++) {
    const up = s.fate[i] === UP;
    if (up && inBelt(s, i)) t.beltUp++;
    t.working += s.working[i];
    if (up && s.fleet[i] === fleet) heights.push(s.latestKm[i]);
    if (s.kind[i] === SATELLITE) t[s.launch[i] >= y2020 ? "lately" : "before"]++;
  }
  return { ...t, starlink: s.fleets[fleet - 1], starlinkKm: Math.round(heights.sort((a, b) => a - b)[heights.length >> 1] / 10) * 10 };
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

/** Vanguard 1: the first object that is a satellite and is still up. */
export function oldest(s: Sky): number {
  let i = 0;
  while (s.fate[i] !== UP || s.kind[i] !== SATELLITE) i++;
  return i;
}
