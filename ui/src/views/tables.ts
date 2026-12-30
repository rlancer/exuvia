/**
 * The page's side of the tables people change in a view (`edits` in its
 * view.json, `useEditable` in its code): reads them, saves what the view asks
 * for as the person looking, and tells the view when somebody else changed
 * one. The frame holds what is on screen; `Saver` (../tables.ts) sends it, so
 * an edit is saved once whatever becomes of the connection, or of the frame.
 */
import { api, ApiError, type EnteredRow, type RowEdit, type RowsSaved, type SavedRow } from "../api";
import { keyText, madeOf, rowId, underWay } from "../entries";
import { onPageEvent, publishPageEvent } from "../pageEvents";
import { newId } from "../presence";
import { declined, runAllowed } from "../runGate";
import { Saver } from "../tables";
import type { EditableAsk, EditableChanges, EditableData, Params, RowOutcome, ViewEdit } from "./protocol";

/** How often a page with no event stream asks what changed, and while an edit is on its way to being applied. */
const POLL_MS = 5_000;
const POLL_SOON_MS = 1_500;
/** Changes that come together are told together. */
const SETTLE_MS = 300;
/** Rows deleted one after another this fast are one deletion of many. */
const DELETES_MS = 2_000;

export interface ViewTablesOptions {
  view: string;
  /** The parameters the view shows, where they aren't the defaults. */
  params: () => Params | undefined;
  /** Whether this person may change the table's rows. */
  canEdit: (table: string) => boolean;
  /** Why they can't even open it, or null. */
  closed: (table: string) => string | null;
  /** The page has no event stream (someone who has only the app): ask instead. */
  polls: () => boolean;
  /** Ask before more than one row is deleted. Called again, with the new number, while it is asked. */
  confirmDeletes: (table: string, rows: number) => Promise<boolean>;
  /** These tables changed: the view is to read them again. */
  changed: (tables: string[]) => void;
  /** An edit was refused after the view that made it was gone. */
  lost: (table: string, row: string) => void;
}

interface Known {
  send: (request: string, edits: RowEdit[]) => Promise<RowsSaved>;
  saver: Saver;
  apply: "auto" | "manual";
  /** The node its rows are about. */
  source: string | null;
  /** What a change to it changes. */
  sign: string;
  settled: boolean;
}

export class ViewTables {
  awake = true;
  private readonly known = new Map<string, Known>();
  private readonly waiting = new Map<string, Promise<RowOutcome>>();
  private readonly deleted = new Map<string, { at: number; asking: { rows: number; answer: Promise<boolean> } | null }>();
  private readonly toTell = new Set<string>();
  private telling: ReturnType<typeof setTimeout> | undefined;
  private polling: ReturnType<typeof setTimeout> | undefined;
  private off: (() => void) | null = null;
  private gone = false;

  constructor(private readonly o: ViewTablesOptions) {}

  /** Rows not saved yet: not the time to close the page. */
  get unsaved(): number {
    return [...this.known.values()].reduce((n, k) => n + k.saver.unsaved, 0);
  }

  /** The view is gone. What it asked to save is saved all the same. */
  stop(): void {
    this.gone = true;
    this.off?.();
    clearTimeout(this.telling);
    clearTimeout(this.polling);
  }

  async read(table: string, q: EditableAsk): Promise<EditableData> {
    const why = this.o.closed(table);
    if (why) throw new Error(why);
    const t = await api.editTable(table, q, this.o.view, this.o.params());
    this.note(table, t);
    this.watch();
    if (!this.of(table).settled && !this.gone) this.poll();
    return {
      table, description: t.description ?? "", columns: t.columns, key: t.key, apply: t.apply, source: t.source, state: t.state, rows: t.rows,
      total: t.total, counts: t.counts, notice: t.notice ?? null, canEdit: this.o.canEdit(table),
    };
  }

  async changes(table: string, q: { before?: number; key?: EnteredRow }): Promise<EditableChanges> {
    const why = this.o.closed(table);
    if (why) throw new Error(why);
    return api.tableChanges(table, q, this.o.view);
  }

  /** Save rows, each by itself: what became of each, in the order they came. */
  async save(table: string, edits: ViewEdit[]): Promise<RowOutcome[]> {
    this.mayEdit(table);
    const deletes = edits.filter((e) => e.delete).length;
    const sure = deletes ? await this.sure(table, deletes) : true;
    return Promise.all(edits.map((e) => (e.delete && !sure ? { ok: false, row: null, declined: true } : e.isNew ? this.addOne(table, e) : this.saveOne(table, e))));
  }

  /** A new row. Not through the Saver, which takes an edit of a row this person saved before as one more change to it. */
  private async addOne(table: string, e: ViewEdit): Promise<RowOutcome> {
    try {
      const done = await this.of(table).send(newId(), [{ key: e.key, base: 0, set: e.set }]);
      this.of(table).saver.note(madeOf(done.revision, [e], (i) => done.rows[i]?.row ?? null));
      return { ok: true, row: done.rows[0]?.row ?? null, revision: done.revision };
    } catch (err) {
      if (!(err instanceof ApiError)) throw err;
      const said = (err.detail ?? {}) as { errors?: { column: string | null; message: string }[]; conflicts?: { now: SavedRow | null }[] };
      if (said.conflicts) return { ok: false, row: said.conflicts[0]?.now ?? null, conflict: true };
      return { ok: false, row: null, errors: said.errors ? Object.fromEntries(said.errors.map((x) => [x.column ?? "", x.message])) : { "": err.message } };
    }
  }

  async undo(table: string, revision: number): Promise<{ ok: boolean }> {
    this.mayEdit(table);
    try {
      await api.revertRows(table, newId(), revision, this.o.view);
    } catch (e) {
      // Some of its rows were changed again since, or the person thought better of it.
      if (declined(e) || (e instanceof ApiError && e.status === 409)) return { ok: false };
      throw e;
    }
    this.saved(table);
    return { ok: true };
  }

  async apply(table: string): Promise<void> {
    this.mayEdit(table);
    try {
      await api.publishTable(table, this.o.view);
    } catch (e) {
      if (!declined(e)) throw e;
    }
    this.saved(table);
  }

  private mayEdit(table: string): void {
    if (!this.o.canEdit(table)) throw new Error(this.o.closed(table) ?? `You can't change ${table}: ask the project's owner to give it to you to fill in.`);
  }

  private of(table: string): Known {
    let k = this.known.get(table);
    if (!k) {
      // A project that asks before it runs is asked once, not at each edit: what is entered runs what reads it.
      let asked: Promise<void> | null = null;
      const send = async (request: string, edits: RowEdit[]) => {
        if (known.apply === "auto") {
          asked ??= runAllowed();
          await asked.catch((e: Error) => {
            asked = null;
            throw new ApiError(e.message, 400);
          });
        }
        const done = await api.saveRows(table, request, edits, this.o.view);
        this.saved(table);
        return done;
      };
      const known: Known = { apply: "auto", source: null, sign: "", settled: true, send, saver: new Saver(send) };
      this.known.set(table, (k = known));
    }
    return k;
  }

  private saveOne(table: string, e: RowEdit): Promise<RowOutcome> {
    const { saver } = this.of(table);
    const id = rowId(e.key);
    const at = `${table} ${id}`;
    saver.edit(e.key, e.base ? { revision: e.base, values: {}, updated_at: 0, updated_by: null } : null, { set: e.set, unset: e.unset, delete: e.delete });
    let done = this.waiting.get(at); // another edit of the same row, not saved yet: they go together
    if (!done) {
      const known = new Set(saver.made.map((m) => m.revision));
      done = new Promise<RowOutcome>((resolve) => {
        const off = saver.subscribe(() => {
          const d = saver.draft(id);
          if (d && !d.errors && d.now === undefined) return;
          off();
          this.waiting.delete(at);
          const made = [...saver.made].reverse().find((m) => m.rows.some((r) => r.id === id));
          if (!d) return resolve({ ok: true, row: saver.row(id, null), ...(made && !known.has(made.revision) && { revision: made.revision }) });
          saver.discard(id); // the view has it, and shows it to the person
          if (this.gone) this.o.lost(table, keyText(e.key));
          resolve(d.errors ? { ok: false, row: null, errors: d.errors } : { ok: false, row: d.now ?? null, conflict: true });
        });
      });
      this.waiting.set(at, done);
    }
    return done;
  }

  /** One row is deleted as asked; more, at once or one after another, only when the person says so. */
  private async sure(table: string, rows: number): Promise<boolean> {
    const last = this.deleted.get(table);
    const now = Date.now();
    if (rows === 1 && !last?.asking && !(last && now - last.at < DELETES_MS)) {
      this.deleted.set(table, { at: now, asking: null });
      return true;
    }
    const all = rows + (last?.asking?.rows ?? 0);
    const answer = this.o.confirmDeletes(table, all);
    const mine = { at: now, asking: { rows: all, answer } };
    this.deleted.set(table, mine);
    const yes = await answer;
    if (this.deleted.get(table) === mine) this.deleted.set(table, { at: Date.now(), asking: null });
    return yes;
  }

  // -- what others change ------------------------------------------------------------

  /** Remember how a table was last read; whether it had changed. */
  private note(table: string, t: Pick<EditableData, "state" | "source" | "apply">): boolean {
    const k = this.of(table);
    const sign = JSON.stringify([t.state, t.source?.made_at, t.source?.error]);
    const [was, wasSettled] = [k.sign, k.settled];
    Object.assign(k, {
      apply: t.apply, source: t.source?.node ?? null, sign,
      settled: !underWay(t.state, t.apply),
    });
    if (!wasSettled && k.settled) publishPageEvent({ type: "caught-up", node: table });
    return was !== sign;
  }

  /** An edit was saved from here: it is applied soon, and what reads the table runs. */
  private saved(table: string): void {
    this.of(table).settled = false;
    publishPageEvent({ type: "edited", node: table });
    if (this.gone) return;
    this.tell(table);
    this.poll(); // sooner than was planned, or for as long as it is under way
  }

  private tell(table: string): void {
    this.toTell.add(table);
    clearTimeout(this.telling);
    this.telling = setTimeout(() => {
      const tables = [...this.toTell];
      this.toTell.clear();
      this.o.changed(tables);
    }, SETTLE_MS);
  }

  private watch(): void {
    if (this.off || this.gone) return;
    this.off = onPageEvent((e) => {
      const node = e.type === "run" ? (e.run as { node?: string } | undefined)?.node : e.node;
      for (const [table, k] of this.known)
        if (e.type === "hello" || (e.type === "table" && node === table) || (e.type === "run" && (node === table || node === k.source))) this.tell(table);
    });
    if (this.o.polls()) this.poll();
  }

  private poll(): void {
    clearTimeout(this.polling);
    const soon = [...this.known.values()].some((k) => !k.settled);
    // The event stream says who changed what, but not that all that follows from an edit has run.
    if (!soon && !this.o.polls()) return;
    this.polling = setTimeout(async () => {
      if (this.awake)
        for (const table of this.known.keys())
          try {
            const t = await api.editTable(table, { offset: 0, limit: 1, find: "", show: "all" }, this.o.view, this.o.params());
            if (this.note(table, t)) this.tell(table);
          } catch {
            /* asked again soon; the view says what is wrong when it reads the table itself */
          }
      if (!this.gone) this.poll();
    }, soon ? POLL_SOON_MS : POLL_MS);
  }
}
