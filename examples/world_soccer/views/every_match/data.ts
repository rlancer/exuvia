import type { Arc, Line } from "./engine";
import { rgb, shirt } from "./shirts";

export interface PackRow {
  packed_through: string;
  matches: number;
  tournaments: string;
  day: string;
  home: string;
  away: string;
  home_score: string;
  away_score: string;
  tournament: string;
  flags: string;
  swing: string;
}
export interface TeamRow {
  team: string;
  rank: number | null;
  played: number;
  won: number;
  drawn: number;
  lost: number;
  goals_for: number;
  goals_against: number;
  best_rating: number | null;
  best_date: string | null;
}
export interface ReignRow {
  team: string;
  since: string;
  until: string;
  days: number;
}
export interface CupRow {
  match_id: number;
  match_date: string;
  home_team: string;
  away_team: string;
  home_score: number;
  away_score: number;
  city: string;
  winner: string | null;
  winner_expected: number | null;
  scorers: string | null;
}

export interface Archive {
  count: number;
  teams: TeamRow[];
  index: Map<string, number>;
  tournaments: string[];
  day: Uint16Array;
  home: Uint16Array;
  away: Uint16Array;
  homeScore: Uint8Array;
  awayScore: Uint8Array;
  tournament: Uint16Array;
  flags: Uint8Array;
  /** Decades since 1870. */
  x: Float32Array;
  /** Ratings after each match, and before it. */
  homeAfter: Float32Array;
  awayAfter: Float32Array;
  homeBefore: Float32Array;
  awayBefore: Float32Array;
  /** Each team's matches, in order. */
  matchesOf: Uint32Array[];
  goals: number;
  end: number;
  field: [number, number, number, number];
}

const DAY = 86_400_000;
const EPOCH = Date.UTC(1872, 0, 1);
const START_X = 1870;
export const START = 1500;
/** The score grid: a disc of matches per score, up to 6 goals and more a side. */
export const TOP_SCORE = 6;
export const STEP = 1.1;
/** How wide a disc of one match is; its area is the number of matches. */
export const REACH = 0.0062;

const yearStart = new Map<number, number>();
export function xOfDay(day: number): number {
  const date = new Date(EPOCH + day * DAY);
  const y = date.getUTCFullYear();
  let from = yearStart.get(y);
  if (from === undefined) yearStart.set(y, (from = (Date.UTC(y, 0, 1) - EPOCH) / DAY));
  return (y + (day - from) / 365.25 - START_X) / 10;
}
export const xOf = (iso: string) => xOfDay((Date.parse(`${iso.slice(0, 10)}T00:00:00Z`) - EPOCH) / DAY);
export const xOfYear = (year: number) => (year - START_X) / 10;
export const yearOf = (x: number) => Math.floor(START_X + x * 10 + 1e-4);
export const yOf = (rating: number) => (rating - START) / 200;

const DATE = new Intl.DateTimeFormat("en-US", { month: "long", day: "numeric", year: "numeric", timeZone: "UTC" });
export const dateOf = (day: number) => DATE.format(EPOCH + day * DAY);
export const dateText = (iso: string) => DATE.format(Date.parse(`${iso.slice(0, 10)}T00:00:00Z`));
export const count = (n: number) => n.toLocaleString("en-US");

function bytes(text: string): ArrayBuffer {
  const raw = atob(text);
  const out = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out.buffer;
}

export function unpack(row: PackRow, teams: TeamRow[]): Archive {
  const n = row.matches;
  const day = new Uint16Array(bytes(row.day));
  const home = new Uint16Array(bytes(row.home));
  const away = new Uint16Array(bytes(row.away));
  const homeScore = new Uint8Array(bytes(row.home_score));
  const awayScore = new Uint8Array(bytes(row.away_score));
  const swing = new Int16Array(bytes(row.swing));
  const x = new Float32Array(n);
  const [homeAfter, awayAfter, homeBefore, awayBefore] = [0, 1, 2, 3].map(() => new Float32Array(n));
  // In tenths of a point, so that adding fifty thousand of them stays exact.
  const now = new Int32Array(teams.length).fill(START * 10);
  const played = new Uint32Array(teams.length);
  for (let i = 0; i < n; i++) {
    played[home[i]]++;
    played[away[i]]++;
  }
  const matchesOf = Array.from(played, (c) => new Uint32Array(c));
  const filled = new Uint32Array(teams.length);
  let [low, high, goals] = [START, START, 0];
  for (let i = 0; i < n; i++) {
    const [h, a] = [home[i], away[i]];
    x[i] = xOfDay(day[i]);
    homeBefore[i] = now[h] / 10;
    awayBefore[i] = now[a] / 10;
    now[h] += swing[i];
    now[a] -= swing[i];
    homeAfter[i] = now[h] / 10;
    awayAfter[i] = now[a] / 10;
    low = Math.min(low, homeAfter[i], awayAfter[i]);
    high = Math.max(high, homeAfter[i], awayAfter[i]);
    goals += homeScore[i] + awayScore[i];
    matchesOf[h][filled[h]++] = i;
    matchesOf[a][filled[a]++] = i;
  }
  return {
    count: n,
    teams,
    index: new Map(teams.map((t, i) => [t.team, i])),
    tournaments: row.tournaments.split("|"),
    day,
    home,
    away,
    homeScore,
    awayScore,
    tournament: new Uint16Array(bytes(row.tournament)),
    flags: new Uint8Array(bytes(row.flags)),
    x,
    homeAfter,
    awayAfter,
    homeBefore,
    awayBefore,
    matchesOf,
    goals,
    end: x[n - 1],
    field: [0, yOf(low) - 0.35, Math.ceil(x[n - 1]), yOf(high) + 0.45],
  };
}

export const scoreAt = (r: Archive, home: number, away: number): [number, number] => {
  const middle = (r.field[1] + r.field[3]) / 2;
  return [r.field[2] / 2 + (home - TOP_SCORE / 2) * STEP, middle + (away - TOP_SCORE / 2) * STEP];
};

/** x, y, score x, score y, side and a random number, for each side of each match. */
export function dots(r: Archive): Float32Array {
  const out = new Float32Array(r.count * 12);
  const inScore = new Uint32Array((TOP_SCORE + 1) ** 2);
  let seed = 7;
  for (let i = 0; i < r.count; i++) {
    const h = Math.min(TOP_SCORE, r.homeScore[i]);
    const a = Math.min(TOP_SCORE, r.awayScore[i]);
    // Sunflower seeds: the oldest match in the middle, and an area that is the number of matches.
    const k = inScore[h * (TOP_SCORE + 1) + a]++;
    const reach = REACH * Math.sqrt(k + 0.5);
    const [cx, cy] = scoreAt(r, h, a);
    const sx = cx + reach * Math.cos(k * 2.39996323);
    const sy = cy + reach * Math.sin(k * 2.39996323);
    seed = (seed * 16807) % 2147483647;
    const random = seed / 2147483647;
    out.set([r.x[i], yOf(r.homeAfter[i]), sx, sy, 0, random, r.x[i], yOf(r.awayAfter[i]), sx, sy, 1, random], i * 12);
  }
  return out;
}

/** A team's rating after each of its matches, as x, y pairs, from one time up to, not including, another. */
export function path(r: Archive, team: number, from = -Infinity, to = Infinity): Float32Array {
  // As exact as the times they are compared with.
  [from, to] = [Math.fround(from), Math.fround(to)];
  const out: number[] = [];
  let before: [number, number] | null = null;
  let last: [number, number] | null = null;
  for (const i of r.matchesOf[team]) {
    const at: [number, number] = [r.x[i], yOf(r.home[i] === team ? r.homeAfter[i] : r.awayAfter[i])];
    if (at[0] < from) before = at;
    else if (at[0] < to || to === Infinity) {
      if (before && at[0] > from) out.push(from, before[1]);
      before = null;
      out.push(...at);
    } else break;
    last = at;
  }
  if (before && Number.isFinite(from)) out.push(from, before[1]);
  if (last && Number.isFinite(to)) out.push(to, last[1]);
  return Float32Array.from(out);
}

const both = (team: string) => shirt(team).flatMap(rgb) as Line["colors"][number];
export const teamLine = (r: Archive, team: string, width = 4, from?: number, to?: number): Line => ({
  points: path(r, r.index.get(team)!, from, to),
  colors: [both(team)],
  width,
});

/** Which of a team's matches was its last by a time, or its first. */
export function lastBy(r: Archive, team: number, x: number): number {
  const list = r.matchesOf[team];
  let [lo, hi] = [0, list.length - 1];
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (r.x[list[mid]] <= x) lo = mid;
    else hi = mid - 1;
  }
  return lo;
}

/** One line through every number one, in the shirt of whoever it was. */
export function crownLine(r: Archive, reigns: ReignRow[]): Line {
  const points: number[] = [];
  const colors: Line["colors"] = [];
  for (const reign of reigns) {
    const part = path(r, r.index.get(reign.team)!, xOf(reign.since), xOf(reign.until));
    for (let i = 0; i < part.length; i += 2) {
      if (points.length) colors.push(both(reign.team));
      points.push(part[i], part[i + 1]);
    }
  }
  return { points: Float32Array.from(points), colors, width: 6 };
}

export const ratingAfter = (r: Archive, i: number, team: number) => (r.home[i] === team ? r.homeAfter[i] : r.awayAfter[i]);
export const ratingBefore = (r: Archive, i: number, team: number) => (r.home[i] === team ? r.homeBefore[i] : r.awayBefore[i]);

/** 1 for a win, 0 for a draw, -1 for a defeat. */
export const outcome = (r: Archive, i: number, team: number) => Math.sign(r.homeScore[i] - r.awayScore[i]) * (r.home[i] === team ? 1 : -1);

/** Every match of a team, as a ball in from where its opponent stood. */
export function arcs(r: Archive, team: number): Arc[] {
  return Array.from(r.matchesOf[team], (i) => {
    const them = r.home[i] === team ? r.away[i] : r.home[i];
    const [from, to] = [yOf(ratingAfter(r, i, them)), yOf(ratingAfter(r, i, team))];
    const won = outcome(r, i, team);
    return { x: r.x[i], from, to, height: 0.3 + Math.abs(to - from) * 0.75, tint: won > 0 ? [1, 0.86, 0.1, 0.9] : won < 0 ? [0.01, 0.06, 0.04, 0.85] : [0.96, 0.98, 0.93, 0.7] };
  });
}

/** The share of the points the home side could expect: a draw is half. */
export function expected(r: Archive, i: number): number {
  return chance(r.homeBefore[i] - r.awayBefore[i] + (r.flags[i] & 1 ? 0 : 100));
}
export const chance = (edge: number) => 1 / (1 + 10 ** (-edge / 400));

export interface TeamFacts {
  row: TeamRow;
  now: number;
  /** The win the ratings least expected. */
  upset: { match: number; expected: number } | null;
  rival: { team: string; played: number; won: number; drawn: number; lost: number };
}
export function teamFacts(r: Archive, name: string): TeamFacts {
  const team = r.index.get(name)!;
  const list = r.matchesOf[team];
  let upset: TeamFacts["upset"] = null;
  const against = new Map<number, [number, number, number]>();
  list.forEach((i, nth) => {
    const atHome = r.home[i] === team;
    const them = atHome ? r.away[i] : r.home[i];
    const won = outcome(r, i, team);
    const tally = against.get(them) ?? [0, 0, 0];
    tally[1 - won]++;
    against.set(them, tally);
    const share = atHome ? expected(r, i) : 1 - expected(r, i);
    // Ratings mean little until both sides have played a few.
    if (won > 0 && nth >= 10 && (!upset || share < upset.expected)) upset = { match: i, expected: share };
  });
  const [rival, [won, drawn, lost]] = [...against].reduce((a, b) => (b[1][0] + b[1][1] + b[1][2] > a[1][0] + a[1][1] + a[1][2] ? b : a));
  return { row: r.teams[team], now: ratingAfter(r, list[list.length - 1], team), upset, rival: { team: r.teams[rival].team, played: won + drawn + lost, won, drawn, lost } };
}

/** "Spain 1–0 Argentina", with the shootout when there was one. */
export function scoreText(r: Archive, i: number): string {
  const [h, a] = [r.teams[r.home[i]].team, r.teams[r.away[i]].team];
  const shootout = r.flags[i] >> 1;
  return `${h} ${r.homeScore[i]}–${r.awayScore[i]} ${a}${shootout ? ` (${shootout === 1 ? h : a} on penalties)` : ""}`;
}

export function meetings(r: Archive, a: number, b: number): number[] {
  return Array.from(r.matchesOf[a]).filter((i) => r.home[i] === b || r.away[i] === b);
}

/** Goals a match in each decade, by its first year. */
export function goalsByDecade(r: Archive): Map<number, number> {
  const sums = new Map<number, [number, number]>();
  for (let i = 0; i < r.count; i++) {
    const d = Math.floor(r.x[i]);
    const s = sums.get(d) ?? [0, 0];
    s[0] += r.homeScore[i] + r.awayScore[i];
    s[1]++;
    sums.set(d, s);
  }
  return new Map([...sums].map(([d, [g, m]]) => [d, g / m]));
}

const BRITISH = ["England", "Scotland", "Wales", "Northern Ireland"];
/** The first match with no British team in it. */
export function firstAbroad(r: Archive): number {
  const british = new Set(BRITISH.map((t) => r.index.get(t)));
  for (let i = 0; i < r.count; i++) if (!british.has(r.home[i]) && !british.has(r.away[i])) return i;
  return 0;
}
export function find(r: Archive, date: string, home: string): number {
  const day = (Date.parse(`${date.slice(0, 10)}T00:00:00Z`) - EPOCH) / DAY;
  const team = r.index.get(home)!;
  return r.matchesOf[team].find((i) => r.day[i] === day && r.home[i] === team) ?? -1;
}
