/**
 * The rows and values of a table people fill in: read as typed, and shown.
 * Shared by the workbench's editor (TablePage.tsx) and the one a view has
 * (views/EditableTable.tsx), so nothing here may need the page or its API.
 */
import type { EditColumn, Entered, EnteredRow, RowEdit, SavedRow, TableSave, TableState } from "./api";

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

/** A save this person made here: which rows it changed, in which columns (none named: the row as a whole), and what it left of each. */
export interface Made {
  revision: number;
  rows: { id: string; key: EnteredRow; columns: string[]; after: EnteredRow | null; by: string | null }[];
}

/** What a save made of these edits, `saved` for each (`undefined`: unchanged, `null`: deleted): null when it changed nothing. */
export function madeOf(revision: number, edits: RowEdit[], saved: (i: number) => SavedRow | null | undefined): Made | null {
  const rows = edits.flatMap((e, i) => {
    const row = saved(i);
    return row === undefined
      ? []
      : [{ id: rowId(e.key), key: e.key, columns: e.delete ? [] : [...Object.keys(e.set ?? {}), ...(e.unset ?? [])], after: row ? row.values : null, by: row?.updated_by ?? null }];
  });
  return rows.length ? { revision, rows } : null;
}

const sameRow = (a: EnteredRow, b: EnteredRow): boolean => {
  const keys = Object.keys(a);
  return keys.length === Object.keys(b).length && keys.every((k) => Object.hasOwn(b, k) && a[k] === b[k]);
};

type RowNow = { values: EnteredRow; revision: number; updated_by: string | null; by_agent?: string | boolean | null } | null;

/**
 * The row's entry in `last`, only while the row is still as that save left it
 * (including after undoing a later change of this person's own, which gives it a
 * newer revision with the same values).
 */
export function ownChange(last: Made | null, id: string, row: RowNow): Made["rows"][number] | undefined {
  const r = last?.rows.find((x) => x.id === id);
  if (!r) return undefined;
  if (!r.after) return row === null ? r : undefined;
  if (!row || row.by_agent || row.revision < last!.revision || row.updated_by !== r.by) return undefined;
  return sameRow(row.values, r.after) ? r : undefined;
}

/** `last` when none of its rows shown here has changed since; null otherwise, as its Undo would conflict. */
export function stillOwn(last: Made | null, shown: Iterable<{ id: string; row: RowNow }>): Made | null {
  if (!last) return null;
  for (const s of shown) if (last.rows.some((r) => r.id === s.id) && !ownChange(last, s.id, s.row)) return null;
  return last;
}

/** The rows of a save, for a person. */
export const madeText = (m: Made) => (m.rows.length > 2 ? `${m.rows.length} rows` : m.rows.map((r) => keyText(r.key)).join(" and "));

/**
 * Where what was saved is, in a few words, once nothing is left to save:
 * people want to know that it is kept, and when what they look at has it.
 */
export function savedWords(state: TableState, apply: "auto" | "manual"): { dot: "running" | "stale" | "failed" | "fresh"; text: string } {
  if (state.status === "failed") return { dot: "failed", text: "Saved, but not in use yet" };
  if (state.status === "waiting" && apply === "manual") return { dot: "stale", text: "Saved, not applied yet" };
  if (state.status !== "applied" || state.updating) return { dot: "running", text: "Saved. Updating…" };
  if (state.behind) return { dot: "failed", text: "Saved, but something that uses it couldn't update" };
  return { dot: "fresh", text: state.revision ? "Saved. Up to date" : "Nothing entered" };
}

/** Whether it is worth asking again soon: something is on its way. */
export const underWay = (state: TableState, apply: "auto" | "manual") => state.status === "publishing" || (state.status === "waiting" && apply === "auto") || !!state.updating;

/** Whether Ctrl+Z (Cmd+Z) here takes back the last save: not in a field, where it takes back typing. */
export function isUndoKey(e: KeyboardEvent): boolean {
  if (!(e.ctrlKey || e.metaKey) || e.shiftKey || e.altKey || e.key.toLowerCase() !== "z" || e.defaultPrevented) return false;
  const at = e.target as HTMLElement | null;
  return !at?.closest?.("input, textarea, [contenteditable=true], [role=dialog]");
}
