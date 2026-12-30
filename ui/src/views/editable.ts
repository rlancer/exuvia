/**
 * `useEditable("theme_notes")`: a table people fill in, for a view to show and
 * change its own way. The page does the reading and the saving (tables.ts);
 * here is what is on screen of it, and the rows as they were read, which say
 * whether somebody else changed one since.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { EnteredRow } from "../api";
import { madeOf, rowId, underWay, type Made } from "../entries";
import type { EditableAsk, EditableChanges, EditableData, Method, RequestArgs, ResultOf, RowOutcome, ViewEdit } from "./protocol";

/** A row of an editable table: what its source says of it, and what was entered. */
export interface EditableRow {
  key: EnteredRow;
  /** The columns shown of the node the table is about; null when that has no such row (or the table is about none). */
  source: Record<string, unknown> | null;
  /** What was entered, by column; empty when nothing was. */
  values: EnteredRow;
  /** The save that last changed it; 0: nothing was entered. */
  revision: number;
  updatedAt: number | null;
  updatedBy: string | null;
  /** An agent saved it, for `updatedBy`. */
  byAgent: boolean;
  /** Why it doesn't fit the table as it is declared now. */
  problems: { column: string | null; message: string }[];
}

/** A row as `useEditable` gave it, or just its key (`{theme_id: "ai"}`). */
export type RowRef = EditableRow | EnteredRow;

export interface EditableOptions {
  /** Only rows with this in them. */
  find?: string;
  /** `missing`: nothing entered; `entered`; `unmatched`: the source has no such row (any more). */
  show?: EditableAsk["show"];
  /** Rows to a page, 100 unless said, 500 at most. */
  limit?: number;
  offset?: number;
}

export interface Editable extends Omit<Partial<EditableData>, "rows" | "table"> {
  rows: EditableRow[];
  /** Whether this person may change rows: hide what would. */
  canEdit: boolean;
  loading: boolean;
  /** Why it could not be read. */
  error: string | null;
  /** How many rows are being saved. */
  saving: number;
  /** An edit is on its way to what shows it: being saved, applied, or used by what reads the table. */
  updating: boolean;
  /** The last change made here that can be taken back. */
  lastChange: Made | null;
  /** Take it back, and then the one before; `ok` false: somebody changed the row since, or there is none. */
  undoLast: () => Promise<{ ok: boolean }>;
  /** Change values of a row, or make it: `save(row, { status: "done" })`. */
  save: (row: RowRef, values: EnteredRow) => Promise<RowOutcome>;
  /** A new row, by its whole key and what else is known of it; `conflict` when there is one already. */
  add: (values: EnteredRow) => Promise<RowOutcome>;
  /** Several rows at once, each saved (or refused) by itself. */
  saveAll: (rows: { row: RowRef; values: EnteredRow }[]) => Promise<RowOutcome[]>;
  /** Take what was entered in these columns away: an override goes back to the source's value. */
  clear: (row: RowRef, columns: string[]) => Promise<RowOutcome>;
  /** Take away all that was entered for a row. */
  remove: (row: RowRef) => Promise<RowOutcome>;
  /** Every save, newest first; of one row with `row`, those before a revision with `before`. */
  history: (q?: { row?: RowRef; before?: number }) => Promise<EditableChanges>;
  /** Put a save's rows back as they were; `ok` false: some were changed again since. */
  undo: (revision: number) => Promise<{ ok: boolean }>;
  /** Apply what is saved now, for a table that waits for it (`apply="manual"`), or try again. */
  applyNow: () => Promise<void>;
  reload: () => void;
}

type Call = <M extends Method>(method: M, args: RequestArgs[M]) => Promise<ResultOf[M]>;
type Read = EditableData["rows"][number];

const isRow = (r: RowRef): r is EditableRow => typeof (r as EditableRow).key === "object" && (r as EditableRow).key !== null;

const shown = (r: Read): EditableRow => ({
  key: r.key, source: r.source, values: r.row?.values ?? {}, revision: r.row?.revision ?? 0,
  updatedAt: r.row?.updated_at ?? null, updatedBy: r.row?.updated_by ?? null, byAgent: !!r.row?.by_agent, problems: r.row?.problems ?? [],
});

/** For tests: the rows on screen once one was saved, or found changed by somebody else. A new one goes last until the table is read again. */
export function placed(rows: Read[], key: EnteredRow, row: Read["row"]): Read[] {
  const id = rowId(key);
  const at = rows.findIndex((r) => rowId(r.key) === id);
  if (at < 0) return row ? [...rows, { key, source: null, row }] : rows;
  if (!row && !rows[at].source) return rows.filter((_, i) => i !== at);
  return rows.map((r, i) => (i === at ? { ...r, row } : r));
}

function mergeMade(a: Made["rows"], b: Made["rows"]): Made["rows"] {
  const out = [...a];
  for (const r of b) {
    const i = out.findIndex((x) => x.id === r.id);
    if (i < 0) out.push(r);
    else out[i] = { ...r, columns: [...new Set([...out[i].columns, ...r.columns])] };
  }
  return out;
}

/** The hook, over the runtime's connection to the page; `useVersion` counts what the page says of a table. */
export function createUseEditable(client: { call: Call; useVersion: (table: string) => number }): (table: string, options?: EditableOptions) => Editable {
  return function useEditable(table, options = {}) {
    const { find = "", show = "all", limit = 100, offset = 0 } = options;
    const version = client.useVersion(table);
    const [data, setData] = useState<EditableData | null>(null);
    const [error, setError] = useState<string | null>(null);
    const [loading, setLoading] = useState(true);
    const [saving, setSaving] = useState(0);
    const [again, setAgain] = useState(0);
    const latest = useRef<EditableData | null>(null);
    latest.current = data;
    // The last save made here: what is read before it is out of date, and reading it back is no news.
    const mine = useRef(0);
    const going = useRef(0);
    const asked = useRef("");
    const [made, setMade] = useState<Made[]>([]);
    const stack = useRef(made);
    const put = useCallback((next: Made[]) => setMade((stack.current = next)), []);
    // Saves on their way: what is undone meanwhile is the last of them.
    const sent = useRef<Promise<unknown>>(Promise.resolve());

    useEffect(() => {
      let live = true;
      const what = JSON.stringify([table, find, show, limit, offset, again]);
      const isNew = asked.current !== what;
      asked.current = what;
      if (isNew) setLoading(true);
      client.call("editable", { table, find, show, limit, offset }).then(
        (t) => {
          if (!live) return;
          setLoading(false);
          setError(null);
          setData((have) => {
            if (isNew || !have) return t;
            const same = t.state.revision <= mine.current && t.source?.made_at === have.source?.made_at && t.notice === have.notice;
            // Only one's own edits: the rows stay where they are, also one that is no longer "missing", until the person moves on.
            return same || going.current ? { ...t, rows: have.rows } : t;
          });
        },
        (e: unknown) => {
          if (!live) return;
          setLoading(false);
          setError(e instanceof Error ? e.message : String(e));
        },
      );
      return () => {
        live = false;
      };
    }, [table, find, show, limit, offset, again, version]);

    const reload = useCallback(() => setAgain((n) => n + 1), []);

    const send = useCallback(
      async (edits: { row: RowRef; change: Pick<ViewEdit, "set" | "unset" | "delete" | "isNew"> }[]): Promise<RowOutcome[]> => {
        const rows = latest.current?.rows ?? [];
        const all = edits.map(({ row, change }): ViewEdit => {
          const key = isRow(row) ? row.key : row;
          const base = isRow(row) ? row.revision : (rows.find((r) => rowId(r.key) === rowId(key))?.row?.revision ?? 0);
          return { key, base, ...change };
        });
        going.current += all.length;
        setSaving(going.current);
        try {
          const call = client.call("saveRows", { table, edits: all });
          sent.current = Promise.allSettled([sent.current, call]);
          const done = await call;
          for (const o of done) if (o.ok) mine.current = Math.max(mine.current, o.revision ?? o.row?.revision ?? 0);
          // Rows saved together are one save, or a few: each is taken back by itself.
          for (const revision of [...new Set(done.flatMap((o) => o.revision ?? []))].sort((a, b) => a - b)) {
            const m = madeOf(revision, all, (i) => (done[i].revision === revision ? done[i].row : undefined))!;
            const same = stack.current.find((x) => x.revision === revision);
            put(same ? stack.current.map((x) => (x === same ? { revision, rows: mergeMade(x.rows, m.rows) } : x)) : [...stack.current, m]);
          }
          // A conflict shows what somebody else made of the row, so saving again is over what the person has seen.
          setData((have) => have && { ...have, rows: done.reduce((r, o, i) => (o.ok || o.conflict ? placed(r, all[i].key, o.row) : r), have.rows) });
          return done;
        } finally {
          going.current -= all.length;
          setSaving(going.current);
        }
      },
      [table, put],
    );
    const undo = useCallback(
      async (revision: number) => {
        const r = await client.call("undoRows", { table, revision });
        reload();
        return r;
      },
      [table, reload],
    );

    const rows = useMemo(() => (data?.rows ?? []).map(shown), [data?.rows]);
    return {
      ...data, rows, error, loading, saving, canEdit: data?.canEdit ?? false, reload, undo,
      updating: saving > 0 || (!!data && (underWay(data.state, data.apply) || (data.apply === "auto" && data.state.status !== "failed" && data.state.revision < mine.current))),
      lastChange: made[made.length - 1] ?? null,
      undoLast: useCallback(async () => {
        await sent.current;
        await Promise.resolve(); // what they came to is noted
        const last = stack.current[stack.current.length - 1];
        if (!last) return { ok: false };
        put(stack.current.slice(0, -1));
        return undo(last.revision);
      }, [undo, put]),
      save: useCallback(async (row, values) => (await send([{ row, change: { set: values } }]))[0], [send]),
      add: useCallback(
        async (values) => {
          const keys = latest.current?.key ?? [];
          const part = (inKey: boolean) => Object.fromEntries(Object.entries(values).filter(([c]) => keys.includes(c) === inKey));
          return (await send([{ row: part(true), change: { set: part(false), isNew: true } }]))[0];
        },
        [send],
      ),
      saveAll: useCallback((list) => (list.length ? send(list.map(({ row, values }) => ({ row, change: { set: values } }))) : Promise.resolve([])), [send]),
      clear: useCallback(async (row, columns) => (await send([{ row, change: { unset: columns } }]))[0], [send]),
      remove: useCallback(async (row) => (await send([{ row, change: { delete: true } }]))[0], [send]),
      history: useCallback((q = {}) => client.call("editableChanges", { table, ...(q.before !== undefined && { before: q.before }), ...(q.row && { key: isRow(q.row) ? q.row.key : q.row }) }), [table]),
      applyNow: useCallback(async () => void (await client.call("applyRows", { table })), [table]),
    };
  };
}

