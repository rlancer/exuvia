import list from "./awards.json";

export interface Pick {
  repo: string;
  name: string;
  why: string;
}
export interface Category {
  name: string;
  about: string;
  winner: Pick;
  runners: Pick[];
}
export const picks: { year: number; top: Pick & { award: string }; categories: Category[] } = list;

/** What a project won, for its own page: the words, and which badge it may wear. */
export function awardOf(repo: string): { title: string; badge: "diamond" | "winner" | "runner-up" } | null {
  if (picks.top.repo === repo) return { title: picks.top.award, badge: "diamond" };
  for (const c of picks.categories) {
    if (c.winner.repo === repo) return { title: `Winner, ${c.name}`, badge: "winner" };
    if (c.runners.some((r) => r.repo === repo)) return { title: `Runner-up, ${c.name}`, badge: "runner-up" };
  }
  return null;
}
