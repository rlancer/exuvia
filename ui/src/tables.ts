/**
 * Tables people fill in (exuvia/tables.py): what the browser does with what is
 * typed. Reading a paste, and `Saver`, which sends each edit as it is made and
 * keeps the ones that could not be saved. The values themselves: entries.ts.
 */
import { ApiError, type EnteredRow, type RowEdit, type RowsSaved, type SavedRow } from "./api";
import { madeOf, rowId, type Made } from "./entries";
import { newId } from "./presence";

/** The cells of a paste: from a spreadsheet (tabs) or a CSV, with quoted cells. Empty lines are left out. */
export function cells(text: string): string[][] {
  const sep = text.includes("\t") ? "\t" : ",";
  const rows: string[][] = [];
  let row: string[] = [];
  let cell = "";
  let quoted = false;
  const endRow = () => {
    row.push(cell);
    if (row.some((c) => c.trim())) rows.push(row);
    row = [];
    cell = "";
  };
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quoted) {
      if (c !== '"') cell += c;
      else if (text[i + 1] === '"') cell += text[++i];
      else quoted = false;
    } else if (c === '"' && !cell) quoted = true;
    else if (c === sep) {
      row.push(cell);
      cell = "";
    } else if (c === "\n") endRow();
    else if (c !== "\r") cell += c;
  }
  endRow();
  return rows;
}

/** A paste as rows by column: its first line names the columns, or they come in the table's own order. */
export function pasted(text: string, columns: string[]): { rows: Record<string, string>[]; error: string | null } {
  const all = cells(text);
  if (!all.length) return { rows: [], error: null };
  const names = new Map(columns.map((c) => [c.toLowerCase(), c]));
  const first = all[0].map((c) => c.trim().toLowerCase());
  const named = first.some((c) => names.has(c));
  const unknown = named ? all[0].filter((_, i) => first[i] && !names.has(first[i])) : [];
  if (unknown.length) return { rows: [], error: `This table has no column ${unknown.join(", ")}: it has ${columns.join(", ")}.` };
  const order = named ? first.map((c) => names.get(c) ?? null) : columns;
  const widest = Math.max(...all.map((r) => r.length));
  if (widest > order.length) return { rows: [], error: `There are ${widest} cells in a row, and ${order.length} columns: ${columns.join(", ")}. Start with a line that names them.` };
  return { rows: (named ? all.slice(1) : all).map((r) => Object.fromEntries(r.flatMap((c, i) => (order[i] ? [[order[i], c]] : [])))), error: null };
}

/** A row's edits that are not saved: being sent, or waiting for the person to put something right. */
export interface Draft {
  key: EnteredRow;
  base: number;
  /** The row as it was when the edits began. */
  was: EnteredRow | null;
  set: EnteredRow;
  unset: string[];
  delete: boolean;
  /** What is wrong, by column; `""` is the row as a whole. */
  errors: Record<string, string> | null;
  /** Somebody else changed it since: the row as it is now, null when it was deleted. */
  now?: SavedRow | null;
}

const waits = (d: Draft) => !d.errors && d.now === undefined;

/** The later of two edits of a row on top of the earlier. */
function onTop(first: Draft, then: Draft): Draft {
  if (then.delete) return { ...then, base: first.base, was: first.was };
  const set = { ...first.set, ...then.set };
  for (const c of then.unset) delete set[c];
  return { ...then, base: first.base, was: first.was, set, unset: [...new Set([...first.unset, ...then.unset])].filter((c) => !(c in then.set)) };
}

const RETRY_MS = [1_000, 3_000, 10_000, 30_000];

/**
 * Sends a table's edits as they are made, one request at a time: what is
 * edited meanwhile goes in the next. A request whose answer was lost is sent
 * again as it was, under the same id, so it is saved once. An edit the table
 * refuses, or that somebody else's change came before, stays here for the
 * person to put right; the rest are saved without it.
 */
export class Saver {
  readonly drafts = new Map<string, Draft>();
  private sending = new Map<string, Draft>();
  /** Rows as the last saves left them, until the page is read again. */
  private readonly saved = new Map<string, { row: SavedRow | null; revision: number }>();
  /** What this person's own saves made of a row's revision, for an edit begun before. */
  private readonly moved = new Map<string, number>();
  state: "idle" | "saving" | "retrying" = "idle";
  /** The last revision saved from here. */
  revision = 0;
  /** The saves made from here that can be taken back, the last one last. */
  made: Made[] = [];
  /** Counts every change, for React. */
  version = 0;
  private readonly listeners = new Set<() => void>();

  constructor(
    private readonly send: (requestId: string, edits: RowEdit[]) => Promise<RowsSaved>,
    private readonly wait: (ms: number) => Promise<void> = (ms) => new Promise((ok) => setTimeout(ok, ms)),
  ) {}

  subscribe = (fn: () => void) => {
    this.listeners.add(fn);
    return () => void this.listeners.delete(fn);
  };
  private changed() {
    this.version++;
    for (const l of [...this.listeners]) l();
  }

  /** How many rows are not saved. */
  get unsaved(): number {
    return new Set([...this.drafts.keys(), ...this.sending.keys()]).size;
  }
  /** A row's edits that are not saved, sent ones too. */
  draft(id: string): Draft | null {
    const sent = this.sending.get(id);
    const more = this.drafts.get(id);
    return sent && more ? onTop(sent, more) : (more ?? sent ?? null);
  }
  /** A row as the server has it, as far as is known here. */
  row<T extends SavedRow>(id: string, read: T | null): SavedRow | T | null {
    const s = this.saved.get(id);
    return s ? s.row : read;
  }
  /** The page was read at `revision`: what was saved up to it is in it. */
  loaded(revision: number) {
    for (const [id, s] of this.saved) if (s.revision <= revision) this.saved.delete(id);
  }

  /** Change a row that was `row` when the person began. */
  edit(key: EnteredRow, row: SavedRow | null, change: { set?: EnteredRow; unset?: string[]; delete?: boolean }) {
    const id = rowId(key);
    const next: Draft = { key, base: this.follow(id, row?.revision ?? 0), was: row?.values ?? null, set: change.set ?? {}, unset: change.unset ?? [], delete: !!change.delete, errors: null };
    const have = this.drafts.get(id);
    // A conflict stays one until the person has chosen.
    this.drafts.set(id, have ? { ...onTop(have, next), now: have.now } : next);
    this.changed();
    void this.flush();
  }
  /** Give up a row's edits. */
  discard(id: string) {
    this.drafts.delete(id);
    this.changed();
  }
  /** Save a row's edits over what somebody else made of it. One they deleted is made again, whole. */
  keepMine(id: string) {
    const d = this.drafts.get(id);
    if (!d || d.now === undefined) return;
    const { now, ...rest } = d;
    if (d.delete && !now) this.drafts.delete(id);
    else this.drafts.set(id, { ...rest, base: now?.revision ?? 0, was: now?.values ?? null, set: now || d.delete ? d.set : { ...without(d.was ?? {}, d.unset), ...d.set }, unset: now ? d.unset : [] });
    this.changed();
    void this.flush();
  }

  /** A save made here some other way (a new row, a paste). */
  note(m: Made | null) {
    if (!m) return;
    this.made = [...this.made, m];
    this.changed();
  }

  /** Take back the last save made here, by `revert`; null when there is none. What is being saved is waited for: it is the last. */
  async undoLast<T>(revert: (revision: number) => Promise<T>): Promise<T | null> {
    while (this.state !== "idle") await new Promise<void>((ok) => { const off = this.subscribe(() => (off(), ok())); });
    const last = this.made[this.made.length - 1];
    if (!last) return null;
    // Off the list first, so a second press takes back the one before; one that can't be taken back isn't tried for ever.
    this.made = this.made.slice(0, -1);
    this.changed();
    return revert(last.revision);
  }

  private follow(id: string, base: number): number {
    for (let to = this.moved.get(`${id} ${base}`); to !== undefined; to = this.moved.get(`${id} ${base}`)) base = to;
    return base;
  }

  private async flush() {
    if (this.state !== "idle") return;
    this.state = "saving";
    // What is edited in the same moment goes together.
    await Promise.resolve();
    for (;;) {
      const ready = [...this.drafts].filter(([, d]) => waits(d)).slice(0, 500);
      if (!ready.length) break;
      this.sending = new Map(ready);
      for (const [id] of ready) this.drafts.delete(id);
      this.changed();
      await this.sendAll(ready);
      this.sending = new Map();
      this.changed();
    }
    this.state = "idle";
    this.changed();
  }

  private async sendAll(ready: [string, Draft][]) {
    const edits = ready.map(([, d]): RowEdit => ({ key: d.key, base: d.base, ...(d.delete ? { delete: true } : { set: d.set, unset: d.unset }) }));
    const request = newId();
    for (let tried = 0; ; tried++) {
      try {
        const done = await this.send(request, edits);
        this.state = "saving";
        this.revision = Math.max(this.revision, done.revision);
        const m = madeOf(done.revision, edits, (i) => ((done.rows[i]?.row?.revision ?? 0) !== edits[i].base ? (done.rows[i]?.row ?? null) : undefined));
        if (m) this.made = [...this.made, m];
        done.rows.forEach(({ row }, i) => {
          const [id, d] = ready[i];
          const to = row?.revision ?? 0;
          this.saved.set(id, { row, revision: done.revision });
          if (to !== d.base) this.moved.set(`${id} ${d.base}`, to);
          const more = this.drafts.get(id);
          if (more) this.drafts.set(id, { ...more, base: this.follow(id, more.base), was: row?.values ?? null });
        });
        return;
      } catch (e) {
        if (!(e instanceof ApiError) || e.status >= 500 || e.status === 429 || e.status === 408) {
          this.state = "retrying";
          this.changed();
          await this.wait(RETRY_MS[Math.min(tried, RETRY_MS.length - 1)]);
          continue;
        }
        this.state = "saving";
        this.refused(ready, e);
        return;
      }
    }
  }

  /** Nothing of a request was saved: say why on the rows it was for, and keep the others to be sent again. */
  private refused(ready: [string, Draft][], e: ApiError) {
    const said = (e.detail ?? {}) as { errors?: { index: number; column: string | null; message: string }[]; conflicts?: { index: number; now: SavedRow | null }[] };
    ready.forEach(([id, d], i) => {
      const more = this.drafts.get(id);
      const back: Draft = more ? onTop(d, more) : { ...d };
      const wrong = said.errors?.filter((x) => x.index === i);
      const conflict = said.conflicts?.find((x) => x.index === i);
      if (wrong?.length) back.errors = Object.fromEntries(wrong.map((x) => [x.column ?? "", x.message]));
      else if (conflict) back.now = conflict.now;
      else if (!said.errors && !said.conflicts) back.errors = { "": e.message };
      this.drafts.set(id, back);
    });
  }
}

const without = (row: EnteredRow, names: string[]): EnteredRow => Object.fromEntries(Object.entries(row).filter(([c]) => !names.includes(c)));
