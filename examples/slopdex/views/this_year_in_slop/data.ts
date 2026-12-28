import { awardOf } from "./picks";

export interface Month {
  month: string;
  ai_built: number;
  ai_heavy: number;
  how_many: number;
  read_on: string;
}
export interface Pace {
  year: number;
  through_month: number;
  how_many: number;
  over_100_commits_pct: number;
  released_pct: number;
  over_1000_commits: number;
}
export interface Platform {
  agent: string;
  repositories: number;
  pr_checked: number;
  pr_without_mark: number | null;
  branch_repos: number | null;
  config_repos: number | null;
}
export interface Specimen {
  commits_read: number;
  commits_marked: number;
  early_read: number | null;
  early_marked: number | null;
  prs_read: number | null;
  pr_agents: string | null;
  branch_agents: string | null;
  setup_files: string | null;
  repo: string;
  built: boolean;
  stars: number;
  forks: number;
  language: string;
  created: string;
  agents: string;
  commits: number;
  first_month: number;
  marked_pct: number;
  people: number;
  /** How often agents and unmarked commits took turns, in the commits that were read. */
  handoffs: number;
  releases: number;
  days_to_release: number | null;
  archived: boolean;
  about: string;
}

export interface Racer {
  repo: string;
  built: boolean;
  totals: string;
  first_day: string;
  last_day: string;
}
export interface FastStart {
  year: number;
  reached_1000: number;
  within_a_week: number;
}
export interface Recompiled {
  month: string;
  how_many: number;
  marked: number;
}
export interface Shift {
  language: string;
  pct_2025: number;
  pct_2026: number;
}
export interface Fakes {
  month: string;
  how_many: number;
  suspects: number;
  how_many_100: number;
  suspects_100: number;
  suspects_all: number;
  without_forks: number;
}
export interface Curve {
  repo: string;
  totals: string;
  last_day: string;
}
export interface Suspect {
  repo: string;
  stars: number;
  created: string;
  reason: string;
}

const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
export const monthName = (n: number) => MONTHS[n - 1];
export const monthOf = (iso: string) => `${MONTHS[Number(iso.slice(5, 7)) - 1]} ${iso.slice(0, 4)}`;
export const dateOf = (iso: string) => `${Number(iso.slice(8, 10))} ${monthOf(iso)}`;
export const count = (n: number) => n.toLocaleString("en-US");
export const some = (n: number, one: string, many = `${one}s`) => `${count(n)} ${n === 1 ? one : many}`;

export function firstRelease(days: number): string {
  if (days < 1) return "Within a day";
  return `After ${some(Math.round(days), "day")}`;
}

export const SORTS = {
  stars: { label: "Most stars", by: (p: Specimen) => p.stars },
  new: { label: "Newest", by: (p: Specimen) => Date.parse(p.created) },
  busy: { label: "Busiest first month", by: (p: Specimen) => p.first_month },
  forks: { label: "Most forks", by: (p: Specimen) => p.forks },
} as const;
export type Sort = keyof typeof SORTS;

/** What the catalogue is narrowed down to. Empty means everything. */
export interface Ask {
  q: string;
  language: string;
  agent: string;
  month: string;
  label: string;
  sort: Sort;
}
export const ALL: Ask = { q: "", language: "", agent: "", month: "", label: "", sort: "stars" };

export function search(all: Specimen[], ask: Ask): Specimen[] {
  const words = ask.q.toLowerCase().split(/\s+/).filter(Boolean);
  const found = all.filter(
    (p) =>
      (!ask.language || p.language === ask.language) &&
      (!ask.agent || p.agents.split(", ").includes(ask.agent)) &&
      (!ask.month || p.created.startsWith(ask.month)) &&
      (!ask.label || (ask.label === "built") === p.built) &&
      (!words.length || words.every((w) => `${p.repo} ${p.about}`.toLowerCase().includes(w))),
  );
  const by = SORTS[ask.sort].by;
  // They come with the most stars first, and a sort keeps that among equals.
  return ask.sort === "stars" ? found : found.sort((a, b) => by(b) - by(a));
}

/** The values of a filter with how many projects have each, most first. */
export function tally(all: Specimen[], of: (p: Specimen) => string[]): [string, number][] {
  const n = new Map<string, number>();
  for (const p of all) for (const v of of(p)) if (v) n.set(v, (n.get(v) ?? 0) + 1);
  return [...n].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
}

export const agentsOf = (p: Specimen) => p.agents.replace(/, ([^,]*)$/, " and $1");
export const labelOf = (p: Specimen) => (p.built ? "AI-built" : "AI-heavy");
export const ownerOf = (repo: string) => repo.split("/")[0];

/** A project with this many stars, or an award, has a page of its own on the site, with a picture for the links to it (tools/pages.py). */
export const OWN_PAGE = 1000;
/** Where the Slopdex is served, also when it is looked at somewhere else. */
export const siteUrl = () => {
  const path = /^\/demos\/slopdex\//.exec(location.pathname);
  return path ? `${location.origin}${path[0]}` : "https://exuvia.run/demos/slopdex/";
};
export const projectUrl = (p: Specimen) => `${siteUrl()}${p.stars >= OWN_PAGE || awardOf(p.repo) ? `p/${p.repo}/` : `#project=${p.repo}`}`;

/** The address of the catalogue as it is shown: `#slopdex?language=Rust`. */
export function toHash(ask: Ask): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(ask)) if (v && v !== ALL[k as keyof Ask]) p.set(k, v);
  return `#slopdex${p.size ? `?${p}` : ""}`;
}
export function fromHash(hash: string): Ask | null {
  if (!/^#slopdex(\?|$)/.test(hash)) return null;
  const p = new URLSearchParams(hash.split("?")[1] ?? "");
  const ask = { ...ALL };
  for (const k of ["q", "language", "agent", "month", "label"] as const) ask[k] = p.get(k) ?? "";
  const sort = p.get("sort") ?? "";
  if (Object.hasOwn(SORTS, sort)) ask.sort = sort as Sort;
  return ask;
}
