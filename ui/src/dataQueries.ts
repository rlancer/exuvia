/**
 * The Data tab's queries: each person's own, kept by their browser for the
 * project (DataPage.tsx). A query keeps its text as it is typed and the text
 * it last ran, so its rows come back when the tab is left and opened again.
 * Pure, so it is tested on its own (dataQueries.test.ts).
 */

import type { GraphNode } from "./api";

/** Whether a node's output can be read as a table in SQL: a table, or several outputs of which one is. A folder's list of files is one too. */
export const isTableNode = (n: Pick<GraphNode, "output_kind" | "schema">) =>
  n.output_kind === "table" || (n.output_kind === "multi" && !!n.schema?.some((c) => c.type === "table"));

/**
 * One table of the Data tab's list: a node's table output, or one table
 * output of a node with several. `key` is its name in SQL, the node's
 * (`returns`) or `<node>.<output>` (`fit.coefs`), and its address
 * (#data/<key>); `part` is the output of a node with several, else null.
 */
export interface DataTable {
  key: string;
  node: GraphNode;
  part: string | null;
  rows: number | null;
}

/** A node's outputs of one kind, for a node with several: each entry of its schema is one, with the rows a table has. */
const partsOf = (n: GraphNode, type: "table" | "json") =>
  n.output_kind === "multi" ? (n.schema ?? []).filter((c) => c.type === type) : [];

/** Every table the graph builds, in the nodes' order: a node with several outputs gives one for each table among them. A folder of files has a page of its own (FolderPage.tsx), and so has a table people fill in (TablePage.tsx). */
export function dataTables(nodes: GraphNode[]): DataTable[] {
  return nodes.filter((n) => !n.files).flatMap((n): DataTable[] =>
    // One people fill in is listed before its first, empty version is made.
    n.output_kind === "table" || n.editable
      ? [{ key: n.name, node: n, part: null, rows: n.rows }]
      : partsOf(n, "table").map((c) => ({ key: `${n.name}.${c.name}`, node: n, part: c.name, rows: c.rows ?? null })),
  );
}

/**
 * The table an address names: by its key, or a node's first table by the
 * node's name (an address from before a node had several outputs, or a
 * link to the node). Null: none.
 */
export function findTable(tables: DataTable[], name: string): DataTable | null {
  return tables.find((t) => t.key === name) ?? tables.find((t) => t.node.name === name) ?? null;
}

/** A node's outputs that are JSON, of a node with several: not tables, so not in the list, but named on its tables' pages. */
export const jsonParts = (n: GraphNode) => partsOf(n, "json").map((c) => c.name);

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
  const s = typeof v === "number" ? v.toLocaleString(undefined, { useGrouping: false }) : shownTime(String(v));
  return s.length > 40 ? `${s.slice(0, 39)}…` : s;
}

/** A time as the footers hold it (ISO): a date alone at midnight, else to the second, without its zone's Z. */
function shownTime(s: string): string {
  const m = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})(?:\.0+)?(?:Z|[+-]00:?00)?$/.exec(s);
  if (!m) return s;
  return m[2] === "00:00:00" ? m[1] : `${m[1]} ${m[2]}`;
}
