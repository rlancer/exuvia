import type { HubProject } from "./api";

/** The server's limits (exuvia/project.py DESCRIPTION_MAX, TAG_MAX, TAGS_MAX). */
export const DESCRIPTION_MAX = 500;
export const TAG_MAX = 30;
export const TAGS_MAX = 12;

/** What was typed as the tags it names, as the server keeps them (exuvia/project.py clean_tags): lower case, without a `#`, split at commas. */
export function tagsFrom(typed: string): string[] {
  const tags = typed.split(",").map((t) => t.split(/\s+/).filter(Boolean).join(" ").replace(/^#+/, "").trim().toLowerCase());
  return [...new Set(tags.filter(Boolean))];
}

/** `tags` with what `typed` names added, each once. */
export const withTags = (tags: string[], typed: string): string[] => [...new Set([...tags, ...tagsFrom(typed)])];

/** Why these can't be a project's tags, or null when they can. */
export function tagsProblem(tags: string[]): string | null {
  const long = tags.find((t) => [...t].length > TAG_MAX);
  if (long) return `A tag is at most ${TAG_MAX} characters: “${long}” is ${[...long].length}.`;
  if (tags.length > TAGS_MAX) return `At most ${TAGS_MAX} tags (these are ${tags.length}).`;
  return null;
}

/** Why `text` can't be a project's description, or null when it can. Line breaks are fine: they are kept as spaces. */
export function descriptionProblem(text: string): string | null {
  const length = [...text.trim().replace(/\s+/g, " ")].length;
  return length > DESCRIPTION_MAX ? `At most ${DESCRIPTION_MAX} characters (this is ${length}).` : null;
}

/** The tags these projects have, the most used first, then by name. */
export function tagCounts(projects: Pick<HubProject, "tags">[]): { tag: string; count: number }[] {
  const n = new Map<string, number>();
  for (const p of projects) for (const t of p.tags ?? []) n.set(t, (n.get(t) ?? 0) + 1);
  return [...n].map(([tag, count]) => ({ tag, count })).sort((a, b) => b.count - a.count || a.tag.localeCompare(b.tag));
}

/** Whether a project has every one of `tags`. */
export const hasTags = (p: Pick<HubProject, "tags">, tags: string[]): boolean => tags.every((t) => p.tags?.includes(t));
