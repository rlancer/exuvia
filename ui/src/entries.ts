/**
 * The rows and values of a table people fill in: read as typed, and shown.
 * Shared by the workbench's editor (TablePage.tsx) and the one a view has
 * (views/EditableTable.tsx), so nothing here may need the page or its API.
 */
import type { EditColumn, Entered, EnteredRow, TableSave } from "./api";

/** A row's name among the others: its key, whatever order its columns come in. */
export const rowId = (key: EnteredRow) => JSON.stringify(Object.keys(key).sort().map((k) => [k, key[k]]));
/** A row's key as a person says it. */
export const keyText = (key: EnteredRow) => Object.values(key).map(String).join(", ");

/** Whether there is still a row to show: one that was deleted, and that the source hasn't either, is gone. */
export const isThere = (l: { source: unknown; row: unknown; draft: unknown }) => !!(l.source || l.row || l.draft);

/** A value as it is shown, and typed. */
export function shownEntry(v: unknown): string {
  if (v === null || v === undefined) return "";
  if (typeof v === "boolean") return v ? "Yes" : "No";
  // A day the source keeps as a time: midnight says nothing.
  if (typeof v === "string" && /^\d{4}-\d\d-\d\d 00:00:00$/.test(v)) return v.slice(0, 10);
  if (typeof v === "string") return /^\d{4}-\d\d-\d\dT\d\d:\d\d/.test(v) ? v.replace("T", " ").replace(/:00$/, "") : v;
  return String(v);
}

/** What was typed for a column, or why it can't be. Nothing typed is no value. */
export function readEntry(col: Pick<EditColumn, "type">, text: string): { value: Entered } | { error: string } {
  const t = text.trim();
  if (!t) return { value: null };
  if (col.type === "integer" || col.type === "number") {
    const n = /^[+-]?(\d+|\d{1,3}(,\d{3})+)?(\.\d*)?(e[+-]?\d+)?$/i.test(t) && /\d/.test(t) ? Number(t.replace(/,/g, "")) : NaN;
    if (!Number.isFinite(n)) return { error: "must be a number" };
    if (col.type === "integer" && !Number.isSafeInteger(n)) return { error: "must be a whole number" };
    return { value: n };
  }
  if (col.type === "datetime") {
    const m = /^(\d{4}-\d\d-\d\d)(?:[T ](\d\d:\d\d(?::\d\d)?))?$/.exec(t);
    return m && !Number.isNaN(Date.parse(m[1])) ? { value: `${m[1]}T${m[2] ?? "00:00"}` } : { error: "must be a date and time, as 2027-01-31 09:30" };
  }
  return { value: text };
}

/** What a save did to a row, a line for each column; `name` is what a column is called. */
export function changeLines(r: TableSave["rows"][number], name: (column: string) => string = (c) => c): string[] {
  const say = (v: Entered | undefined) => (v === undefined ? "nothing" : v === null || v === "" ? "empty" : shownEntry(v));
  const from = r.before ?? {};
  const to = r.after ?? {};
  return [...new Set([...Object.keys(from), ...Object.keys(to)])]
    .filter((c) => !(c in r.key) && from[c] !== to[c] && (r.before || to[c] !== null))
    .map((c) => `${name(c)}: ${!r.before ? say(to[c]) : !r.after ? say(from[c]) : `${say(from[c])} → ${say(to[c])}`}`);
}

/** Who made a save, as its table says it: a person, or an agent for them. Null: nobody signed in made it. */
export function byWhom(who: string | null | undefined, agent: string | boolean | null | undefined): string | null {
  return agent ? (who ? `an agent of ${who}` : "an agent") : (who ?? null);
}
