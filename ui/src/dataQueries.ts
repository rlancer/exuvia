/**
 * The Data tab's queries: each person's own, kept by their browser for the
 * project (DataPage.tsx). A query keeps its text as it is typed and the text
 * it last ran, so its rows come back when the tab is left and opened again.
 * Pure, so it is tested on its own (dataQueries.test.ts).
 */

import type { GraphNode } from "./api";
import { fmtNum } from "./util";

/** Whether a node's output can be read as a table in SQL: a table, or several outputs of which one is. */
export const isTableNode = (n: Pick<GraphNode, "output_kind" | "schema">) =>
  n.output_kind === "table" || (n.output_kind === "multi" && !!n.schema?.some((c) => c.type === "table"));

export interface SavedQuery {
  id: string;
  name: string;
  /** The text as typed. */
  sql: string;
  /** The text it last ran, whose rows it shows; null: not run yet. */
  ran: string | null;
}

const isQuery = (v: unknown): v is SavedQuery => {
  if (!v || typeof v !== "object") return false;
  const q = v as Record<string, unknown>;
  return typeof q.id === "string" && typeof q.name === "string" && typeof q.sql === "string" && (q.ran === null || typeof q.ran === "string");
};

/** What is stored, as the queries it holds: anything that is not one is dropped. */
export function acceptQueries(v: unknown): SavedQuery[] | undefined {
  return Array.isArray(v) ? v.filter(isQuery) : undefined;
}

/** The name a new query is given: "Query <n>", after the highest such name there is. */
export function nextName(queries: SavedQuery[]): string {
  const taken = queries.map((q) => /^Query (\d+)$/.exec(q.name)).map((m) => (m ? Number(m[1]) : 0));
  return `Query ${Math.max(0, ...taken) + 1}`;
}

/** A new query, not run yet: named `name`, else the next "Query <n>". */
export function newQuery(queries: SavedQuery[], sql: string, name?: string): SavedQuery {
  const id = `q${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
  return { id, name: name ?? nextName(queries), sql, ran: null };
}

/** The first rows of a table: what a query of it starts as. */
export const firstRows = (table: string) => `select * from ${table} limit 100`;

/** `queries` with the one whose id is `id` changed. */
export function withQuery(queries: SavedQuery[], id: string, change: Partial<Omit<SavedQuery, "id">>): SavedQuery[] {
  return queries.map((q) => (q.id === id ? { ...q, ...change } : q));
}

/** A least or greatest value as the footers hold it: text, a number or a time, cut short when long. */
export function shownValue(v: unknown): string {
  if (v == null) return "–";
  const s = typeof v === "number" ? fmtNum(v) : shownTime(String(v));
  return s.length > 40 ? `${s.slice(0, 39)}…` : s;
}

/** A time as the footers hold it (ISO): a date alone at midnight, else to the second, without its zone's Z. */
function shownTime(s: string): string {
  const m = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})(?:\.0+)?(?:Z|[+-]00:?00)?$/.exec(s);
  if (!m) return s;
  return m[2] === "00:00:00" ? m[1] : `${m[1]} ${m[2]}`;
}
