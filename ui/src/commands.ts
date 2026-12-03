/**
 * The command menu's search (Ctrl/⌘K, CommandMenu.tsx): what it lists and in
 * which order. Pure, so it is tested on its own (commands.test.ts).
 */
import type { ReactNode } from "react";

/** The menu's sections, in the order they are listed before anything is typed. */
export const GROUPS = ["Actions", "Go to", "Nodes", "Views", "Docs", "Helpers", "Projects", "Groups", "Agent"] as const;
export type Group = (typeof GROUPS)[number];

export interface Command {
  /** Unique in the menu: `node:prices`, `go:views`, `run-stale`. */
  id: string;
  label: string;
  group: Group;
  /** One supporting line beside the label: a node's description, a document's path. */
  detail?: string;
  /** Other words it is found by: a node's tags, a view's name, "dark" for the theme. */
  keywords?: string[];
  /** A node's state, drawn as its dot. */
  state?: string;
  /** Drawn before the label, where there is no state. */
  icon?: ReactNode;
  /** A shortcut that does the same, as Astryx's Kbd writes it (`mod+s`). */
  shortcut?: string;
  /** Listed only once something is typed: the hub's less recent projects, from inside a project. */
  isTypedOnly?: boolean;
  run: () => void;
}

/**
 * How well `query` names a command, lower is better, or null when it doesn't.
 * Every word typed must be found, in the label or in a keyword: a label that
 * starts with the query beats one with a word that does, which beats one that
 * holds it anywhere, which beats a match on keywords alone.
 */
export function score(c: Pick<Command, "label" | "detail" | "keywords">, query: string): number | null {
  const q = query.trim().toLowerCase();
  if (!q) return 0;
  const label = c.label.toLowerCase();
  const rest = [...(c.keywords ?? []), c.detail ?? ""].join(" ").toLowerCase();
  const words = q.split(/\s+/);
  if (!words.every((w) => label.includes(w) || rest.includes(w))) return null;
  if (label.startsWith(q)) return 0;
  if (wordStarts(label, q)) return 1;
  if (label.includes(q)) return 2;
  if (words.every((w) => label.includes(w))) return 3;
  return 4;
}

/** `q` starts a word of `text`: after a space, `_`, `/`, `.` or `-`. */
function wordStarts(text: string, q: string): boolean {
  for (let i = text.indexOf(q); i > 0; i = text.indexOf(q, i + 1)) {
    if (/[\s_/.\-:]/.test(text[i - 1])) return true;
  }
  return false;
}

/**
 * The commands a query finds, best first; with nothing typed, all of them
 * (but those listed only once something is typed) in their sections' order,
 * `order` or else `GROUPS`'s. Ties keep the order they were given in.
 */
export function search(commands: Command[], query: string, order: readonly Group[] = GROUPS): Command[] {
  const at = (g: Group) => (order.includes(g) ? order.indexOf(g) : order.length + GROUPS.indexOf(g));
  const byGroup = (a: Command, b: Command) => at(a.group) - at(b.group);
  if (!query.trim()) return commands.filter((c) => !c.isTypedOnly).sort(byGroup);
  return commands
    .map((c, i) => ({ c, i, s: score(c, query) }))
    .filter((x): x is { c: Command; i: number; s: number } => x.s !== null)
    .sort((a, b) => a.s - b.s || a.i - b.i)
    .map((x) => x.c);
}
