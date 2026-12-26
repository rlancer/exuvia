import type { ShownRows } from "./api";
import { ago, fmtNum } from "./util";

/** How many rows a table or chart in the chat has. */
export function rowsText(d: Pick<ShownRows, "rows" | "truncated">): string {
  if (!d.rows.length) return "No rows";
  const n = fmtNum(d.rows.length);
  return d.truncated ? `The first ${n} rows` : `${n} row${d.rows.length === 1 ? "" : "s"}`;
}

const names = (nodes: string[]) => (nodes.length > 2 ? `${nodes[0]} and ${nodes.length - 1} more` : nodes.join(" and "));

/** Which figures these are, where there are newer ones than the answer's (shown `at`); null where they are the same. */
export function sinceText(d: Pick<ShownRows, "changed" | "gone">, at: number, current: boolean): string | null {
  if (!d.changed.length) return null;
  if (current) return "The current figures";
  if (d.gone.length) return `The output this was drawn from is no longer kept (${names(d.gone)})`;
  return `As of ${ago(at)}; ${names(d.changed)} ${d.changed.length > 1 ? "have" : "has"} changed since`;
}
