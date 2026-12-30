/**
 * `<EditableTable table="theme_notes" />`: the editor of a table people fill
 * in, for a view: a row for each of the node it is about, each value changed
 * where it stands and saved at once, as in the workbench (../TablePage.tsx),
 * drawn with the view's own colours (`--text`, `--line`, …).
 */
import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { ago } from "../ago";
import type { EditColumn, Entered, EnteredRow, RowsShown, SavedRow, TableSave } from "../api";
import { byWhom, changeLines, isUndoKey, keyText, madeText, ownChange, readEntry, rowId, savedWords, shownEntry, stillOwn } from "../entries";
import type { Editable, EditableOptions, EditableRow } from "./editable";
import type { RowOutcome } from "./protocol";

export interface EditableTableProps {
  /** An editable table named in `edits` in the view.json. */
  table: string;
  /** The columns to show, of those entered and those of the source, in this order (default: all). */
  columns?: string[];
  /** What is shown for a column's name. */
  labels?: Record<string, string>;
  /** Rows to a page (default 50). */
  pageSize?: number;
  /** Which rows are shown at first (default: all). */
  show?: RowsShown;
  /** Without the line above the rows: state, filters, search, adding a row and the history. */
  isBare?: boolean;
  className?: string;
  style?: CSSProperties;
}

/** What is being saved of a row, or could not be. */
interface Pending {
  set: EnteredRow;
  unset: string[];
  delete: boolean;
  errors?: Record<string, string>;
  /** Somebody else changed it first; `was` is the row as this person knew it. */
  conflict?: { theirs: SavedRow | null; was: EnteredRow };
}

const FIND_FROM = 12;
const CSS = `
.exv-et{color:var(--text);font:13px/1.45 var(--sans);display:flex;flex-direction:column;gap:8px;min-width:0}
.exv-et-bar{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
.exv-et-grow{flex:1}
.exv-et-state{min-width:128px;display:inline-flex;align-items:center;gap:6px;color:var(--muted);font-size:12px}
.exv-et-state i{width:7px;height:7px;border-radius:50%;background:var(--dot)}
.exv-et button,.exv-et input,.exv-et select,.exv-et textarea{font:inherit;color:inherit}
.exv-et-b{background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:4px 10px;cursor:pointer}
.exv-et-b:hover:not(:disabled){border-color:var(--muted)}
.exv-et-b:disabled{opacity:.5;cursor:default}
.exv-et-b[data-main]{background:var(--accent);border-color:var(--accent);color:#fff}
.exv-et-tabs{display:inline-flex;border:1px solid var(--line);border-radius:6px;overflow:hidden}
.exv-et-tabs button{background:none;border:0;padding:4px 10px;color:var(--muted);cursor:pointer}
.exv-et-tabs button[aria-pressed=true]{background:var(--panel-2);color:var(--text)}
.exv-et-scroll{overflow:auto;border:1px solid var(--line);border-radius:8px;background:var(--panel)}
.exv-et table{border-collapse:collapse;width:100%}
.exv-et th{text-align:left;font-weight:500;color:var(--muted);padding:7px 10px;border-bottom:1px solid var(--line);white-space:nowrap;position:sticky;top:0;background:var(--panel);z-index:1}
.exv-et td{padding:4px 10px;border-bottom:1px solid var(--line);vertical-align:middle;overflow-wrap:anywhere}
.exv-et tr:last-child td{border-bottom:0}
.exv-et-key{font-weight:500}
.exv-et-dim{color:var(--muted)}
.exv-et-v{display:block;width:100%;min-width:90px;min-height:28px;text-align:left;background:none;border:1px solid transparent;border-radius:5px;padding:3px 7px;cursor:text;white-space:pre-wrap;overflow-wrap:anywhere}
.exv-et-v:hover{border-color:var(--line);background:var(--panel-2)}
.exv-et-in{width:100%;min-width:110px;background:var(--bg);border:1px solid var(--line);border-radius:5px;padding:3px 7px;min-height:28px}
.exv-et textarea.exv-et-in{resize:vertical;display:block}
.exv-et-cell{display:flex;align-items:center;gap:4px}
.exv-et-cell>:first-child{flex:1}
.exv-et-x{background:none;border:0;color:var(--muted);cursor:pointer;padding:3px 6px;border-radius:5px}
.exv-et-x:hover{background:var(--panel-2);color:var(--text)}
.exv-et .exv-et-link{background:none;border:0;padding:2px 6px;border-radius:5px;color:var(--accent);cursor:pointer}
.exv-et-link:hover:not(:disabled){background:var(--panel-2)}
.exv-et .exv-et-link:disabled{color:var(--faint);cursor:default}
.exv-et-tick{color:var(--fresh);flex:none}
.exv-et-bad{color:var(--failed);font-size:12px}
.exv-et-note{border:1px solid var(--line);border-left:3px solid var(--stale);border-radius:6px;padding:8px 12px;background:var(--panel);display:flex;flex-wrap:wrap;align-items:center;gap:8px}
.exv-et-note[data-bad]{border-left-color:var(--failed)}
.exv-et-box{border:1px solid var(--line);border-radius:8px;background:var(--panel);padding:12px;display:flex;flex-direction:column;gap:10px}
.exv-et-form{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:10px}
.exv-et-form label{display:flex;flex-direction:column;gap:3px}
.exv-et-empty{padding:24px;text-align:center;color:var(--muted)}
.exv-et :focus-visible{outline:2px solid var(--accent);outline-offset:1px}`;

/** Make the component over `useEditable` (the runtime's, or a test's). */
export function createEditableTable(useEditable: (table: string, options?: EditableOptions) => Editable) {
  return function EditableTable(props: EditableTableProps) {
    const size = props.pageSize ?? 50;
    const [show, setShow] = useState<RowsShown>(props.show ?? "all");
    const [typed, setTyped] = useState("");
    const [find, setFind] = useState("");
    const [page, setPage] = useState(0);
    const [panel, setPanel] = useState<"add" | "history" | null>(null);
    const [pending, setPending] = useState<ReadonlyMap<string, Pending>>(new Map());
    const t = useEditable(props.table, { find, show, limit: size, offset: page * size });
    useEffect(() => {
      const timer = setTimeout(() => {
        setFind(typed.trim());
        setPage(0);
      }, 300);
      return () => clearTimeout(timer);
    }, [typed]);

    const put = (id: string, p: Pending | null) =>
      setPending((have) => {
        const next = new Map(have);
        if (p) next.set(id, p);
        else next.delete(id);
        return next;
      });

    /** Save a change to a row on top of what could not be saved of it before, and keep it if it can't be either. */
    const change = async (row: EditableRow, what: Partial<Pick<Pending, "set" | "unset" | "delete">>) => {
      const id = rowId(row.key);
      const before = pending.get(id);
      const had = before?.conflict ? undefined : before; // refused, or still being saved: they go together
      const set = { ...had?.set, ...what.set };
      for (const c of what.unset ?? []) delete set[c];
      const unset = [...new Set([...(had?.unset ?? []), ...(what.unset ?? [])])].filter((c) => !(c in (what.set ?? {})));
      const mine: Pending = { set, unset, delete: !!what.delete };
      put(id, mine);
      let done: RowOutcome;
      try {
        if (mine.delete) done = await t.remove(row);
        else {
          done = Object.keys(set).length || !unset.length ? await t.save(row, set) : { ok: true, row: null };
          if (done.ok && unset.length) done = await t.clear(done.row ? { ...row, revision: done.row.revision } : row, unset);
        }
      } catch (e) {
        done = { ok: false, row: null, errors: { "": e instanceof Error ? e.message : String(e) } };
      }
      setPending((have) => {
        const next = new Map(have);
        // Changed again meanwhile: the later one says what became of it.
        if (have.get(id) !== mine) return have;
        if (done.ok || done.declined) next.delete(id);
        else if (done.conflict) next.set(id, { ...mine, conflict: { theirs: done.row, was: row.values } });
        else next.set(id, { ...mine, errors: done.errors ?? { "": "was not saved" } });
        return next;
      });
    };

    const [undone, setUndone] = useState<string | null>(null);
    const undo = async () => {
      setUndone(null);
      try {
        if (t.lastChange && !(await t.undoLast()).ok) setUndone("It can't be undone: somebody changed that row since.");
      } catch (e) {
        setUndone(e instanceof Error ? e.message : String(e));
      }
    };
    const undoing = useRef(undo);
    undoing.current = undo;
    useEffect(() => {
      if (!t.canEdit) return;
      const key = (e: KeyboardEvent) => {
        if (!isUndoKey(e)) return;
        e.preventDefault();
        void undoing.current();
      };
      window.addEventListener("keydown", key);
      return () => window.removeEventListener("keydown", key);
    }, [t.canEdit]);

    const style = <style>{CSS}</style>;
    if (!t.columns)
      return (
        <div className={`exv-et ${props.className ?? ""}`} style={props.style}>
          {style}
          {t.error ? <div className="exv-et-note" data-bad role="alert">{t.error}</div> : <div className="exv-et-empty">Loading…</div>}
        </div>
      );

    const name = (c: string) => props.labels?.[c] ?? c;
    const keys = t.columns.filter((c) => c.key);
    const entered = t.columns.filter((c) => !c.key);
    const beside = (t.source?.columns ?? []).filter((c) => !entered.some((e) => e.name === c.name && e.override));
    const all: { name: string; entered: EditColumn | null }[] = [...beside.map((c) => ({ name: c.name, entered: null })), ...entered.map((c) => ({ name: c.name, entered: c }))];
    const columns = props.columns ? props.columns.flatMap((n) => all.filter((c) => c.name === n)) : all;
    const state = t.state!;
    const unsaved = [...pending.values()].filter((p) => p.errors || p.conflict).length;
    const words = savedWords(t.updating && state.status === "applied" ? { ...state, updating: true } : state, t.apply!);
    const [dot, said] = unsaved ? ["failed", `${unsaved} row${unsaved === 1 ? "" : "s"} not saved`] : t.saving ? ["running", "Saving"] : [words.dot, words.text];
    const last = t.canEdit ? t.lastChange : null;
    const rowOf = (r: EditableRow) => (r.revision ? { values: r.values, revision: r.revision, updated_by: r.updatedBy, by_agent: r.byAgent } : null);
    const shownLast = stillOwn(last, t.rows.map((r) => ({ id: rowId(r.key), row: rowOf(r) })));
    const toApply = t.canEdit && !unsaved && !t.saving && (state.status === "failed" ? !state.refused : state.status === "waiting" && t.apply === "manual");
    const filters: [RowsShown, string][] = [["all", "All"], ["missing", "Not filled in"], ["entered", "Filled in"], ...(t.counts?.unmatched ? [["unmatched", `Not in ${t.source!.node}`] as [RowsShown, string]] : [])];
    const total = t.total ?? 0;
    const pages = Math.max(1, Math.ceil(total / size));

    return (
      <div className={`exv-et ${props.className ?? ""}`} style={props.style}>
        {style}
        {!props.isBare && (
          <div className="exv-et-bar">
            {t.source && !t.source.error && (
              <span className="exv-et-tabs" role="group" aria-label="Rows shown">
                {filters.map(([v, label]) => (
                  <button key={v} type="button" aria-pressed={show === v} onClick={() => (setShow(v), setPage(0))}>
                    {`${label} ${t.counts?.[v] ?? 0}`}
                  </button>
                ))}
              </span>
            )}
            {(typed || (t.counts?.all ?? total) > FIND_FROM) && <input className="exv-et-in" style={{ width: 200 }} type="search" aria-label="Find a row" placeholder="Find a row" value={typed} onChange={(e) => setTyped(e.target.value)} />}
            <span className="exv-et-state" role="status">
              <i style={{ "--dot": `var(--${dot})` } as CSSProperties} />
              {said}
            </span>
            {t.canEdit && <button type="button" className="exv-et-link" disabled={!last} title={last ? `Take back your last change, to ${madeText(last)} (Ctrl+Z)` : undefined} onClick={() => void undo()}>Undo</button>}
            <span className="exv-et-grow" />
            {toApply && <button type="button" className="exv-et-b" data-main onClick={() => void t.applyNow()}>{state.status === "failed" ? "Try again" : "Apply"}</button>}
            {t.canEdit && <button type="button" className="exv-et-b" aria-expanded={panel === "add"} onClick={() => setPanel(panel === "add" ? null : "add")}>Add a row</button>}
            <button type="button" className="exv-et-b" aria-expanded={panel === "history"} onClick={() => setPanel(panel === "history" ? null : "history")}>History</button>
          </div>
        )}
        {t.error && <div className="exv-et-note" data-bad role="alert">{t.error}<button type="button" className="exv-et-b" onClick={t.reload}>Try again</button></div>}
        {state.status === "failed" && state.error && <div className="exv-et-note" data-bad role="alert">{state.error}</div>}
        {undone && <div className="exv-et-note" role="alert">{undone}<button type="button" className="exv-et-b" onClick={() => setUndone(null)}>Dismiss</button></div>}
        {t.notice && <div className="exv-et-note">{t.notice}</div>}
        {t.source?.error && <div className="exv-et-note">{t.source.error}</div>}
        {[...pending].map(([id, p]) => {
          if (!p.conflict) return null;
          const { theirs, was } = p.conflict;
          const key = Object.fromEntries(JSON.parse(id) as [string, Entered][]);
          const now = t.rows.find((r) => rowId(r.key) === id);
          const said = (v: EnteredRow, c: string) => (c in v ? shownEntry(v[c]) || "empty" : "nothing");
          const over = now ?? { key, source: null, values: {}, revision: theirs?.revision ?? 0, updatedAt: null, updatedBy: null, byAgent: false, problems: [] };
          return (
            <div key={id} className="exv-et-note" role="alert">
              <div className="exv-et-grow">
                <b>{theirs ? `${byWhom(theirs.updated_by, theirs.by_agent) ?? "Somebody"} changed ${keyText(key)} ${ago(theirs.updated_at)}, before your edit was saved` : `${keyText(key)} was deleted before your edit was saved`}</b>
                <div className="exv-et-dim">
                  {p.delete ? "You deleted it." : [...Object.keys(p.set), ...p.unset].map((c) => `${name(c)}: ${theirs ? `theirs “${said(theirs.values, c)}”, ` : ""}yours “${said(p.set, c)}”`).join(" · ")}
                </div>
              </div>
              <button type="button" className="exv-et-b" onClick={() => put(id, null)}>{theirs ? "Keep theirs" : "Leave it deleted"}</button>
              {/* One that was deleted is made again whole, not with the one value. */}
              <button type="button" className="exv-et-b" onClick={() => void change(over, p.delete ? { delete: true } : theirs ? { set: p.set, unset: p.unset } : { set: { ...without(was, [...keys.map((k) => k.name), ...p.unset]), ...p.set } })}>{p.delete ? "Delete it" : "Use mine"}</button>
            </div>
          );
        })}
        {panel === "add" && <AddRow columns={t.columns} name={name} add={t.add} onDone={() => (setPanel(null), t.reload())} />}
        {panel === "history" && <History editable={t} name={name} />}
        <div className="exv-et-scroll">
          {t.rows.length === 0 ? (
            <div className="exv-et-empty">{find ? `No row has “${find}”` : show !== "all" ? "No such row" : "No rows yet"}</div>
          ) : (
            <table>
              <thead>
                <tr>
                  {keys.map((c) => <th key={c.name} scope="col">{name(c.name)}</th>)}
                  {columns.map((c) => <th key={c.name} scope="col" title={c.entered?.help || undefined}>{name(c.name)}</th>)}
                  <th scope="col">Changed</th>
                  {t.canEdit && <th aria-label="Clear" />}
                </tr>
              </thead>
              <tbody>
                {t.rows.map((r) => {
                  const id = rowId(r.key);
                  const p = pending.get(id);
                  const own = p ? undefined : ownChange(shownLast, id, rowOf(r)); // this person's last change, still as saved
                  const whole = p?.errors?.[""] ?? r.problems.find((x) => !x.column)?.message;
                  return (
                    <tr key={id}>
                      {keys.map((c) => <td key={c.name} className="exv-et-key">{shownEntry(r.key[c.name])}</td>)}
                      {columns.map((c) => (
                        <td key={c.name}>
                          {c.entered ? <Cell column={c.entered} label={`${name(c.name)} of ${keyText(r.key)}`} row={r} pending={p} canEdit={t.canEdit && !p?.conflict} from={t.source?.node ?? null} isJustSaved={!!own?.columns.includes(c.name)} onChange={(what) => void change(r, what)} /> : <span className="exv-et-dim">{shownEntry(r.source?.[c.name])}</span>}
                        </td>
                      ))}
                      <td className="exv-et-dim" style={{ fontSize: 12, whiteSpace: "nowrap" }}>
                        {whole ? <span className="exv-et-bad">{whole}</span> : p ? (p.errors ? "not saved" : p.conflict ? "to be settled" : "saving") : own ? <>{r.revision ? "Saved" : "Cleared"}<button type="button" className="exv-et-link" onClick={() => void undo()}>Undo</button></> : r.updatedAt ? [byWhom(r.updatedBy, r.byAgent), ago(r.updatedAt)].filter(Boolean).join(", ") : ""}
                      </td>
                      {t.canEdit && (
                        <td>
                          {p?.errors ? (
                            <button type="button" className="exv-et-x" onClick={() => put(id, null)}>Give up</button>
                          ) : r.revision > 0 && !p ? (
                            <button type="button" className="exv-et-x" aria-label={`${r.source ? "Clear" : "Delete"} ${keyText(r.key)}`} title={r.source ? "Clear the row" : "Delete the row"} onClick={() => void change(r, { delete: true })}>✕</button>
                          ) : null}
                        </td>
                      )}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
        {pages > 1 && (
          <div className="exv-et-bar">
            <button type="button" className="exv-et-b" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
            <span className="exv-et-dim">{`Page ${page + 1} of ${pages}`}</span>
            <button type="button" className="exv-et-b" disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>Next</button>
          </div>
        )}
      </div>
    );
  };
}

const without = (row: EnteredRow, names: string[]): EnteredRow => Object.fromEntries(Object.entries(row).filter(([c]) => !names.includes(c)));

/** One value of a row: shown, and changed where it stands. */
function Cell(props: { column: EditColumn; label: string; row: EditableRow; pending: Pending | undefined; canEdit: boolean; from: string | null; isJustSaved: boolean; onChange: (c: Partial<Pick<Pending, "set" | "unset">>) => void }): ReactNode {
  const { column: c, label, row, pending: p, canEdit } = props;
  const values: EnteredRow = p?.delete ? {} : { ...row.values, ...p?.set };
  const has = c.name in values && !p?.unset.includes(c.name);
  const value = has ? values[c.name] : null;
  // An override that isn't entered is the source's value, which emptied on purpose is not.
  const standing = c.override && !has ? ((row.source?.[c.name] ?? null) as Entered) : null;
  const text = shownEntry(has ? value : standing);
  const isEmptied = has && value === null && c.override;
  const wrong = p?.errors?.[c.name] ?? row.problems.find((x) => x.column === c.name)?.message;
  const save = (v: Entered) => (has ? v !== value : v !== standing) && props.onChange({ set: { [c.name]: v } });
  const input = !canEdit ? (
    <span className={has ? undefined : "exv-et-dim"}>{text}</span>
  ) : c.choices || c.type === "boolean" ? (
    <Choice column={c} label={label} value={value} none={isEmptied ? "No value" : text || "Choose"} onChange={save} />
  ) : (
    <Typed column={c} label={label} text={text} isOwn={has && !isEmptied} none={isEmptied ? "No value" : "\u00a0"} onSave={save} />
  );
  return (
    <>
      <div className="exv-et-cell">
        <div>{input}</div>
        {props.isJustSaved && !wrong && <span className="exv-et-tick" role="img" aria-label="Saved">✓</span>}
        {c.override && has && canEdit && <button type="button" className="exv-et-x" aria-label={`Reset ${label}`} title={props.from ? `Go back to ${props.from}'s value${row.source ? `, ${shownEntry(row.source[c.name]) || "none"}` : ""}` : "Take the value away"} onClick={() => props.onChange({ unset: [c.name] })}>↺</button>}
      </div>
      {wrong && <div className="exv-et-bad" role="alert">{wrong}</div>}
    </>
  );
}

function Choice(props: { column: EditColumn; label: string; value: Entered; none: string; onChange: (v: Entered) => void }) {
  const { column: c, value } = props;
  const options = c.type === "boolean" ? ["Yes", "No"] : (c.choices ?? []);
  const now = value === null ? "" : shownEntry(value);
  return (
    <select className="exv-et-in" aria-label={props.label} value={now} onChange={(e) => props.onChange(e.target.value === "" ? null : c.type === "boolean" ? e.target.value === "Yes" : e.target.value)}>
      {(!c.required || !now) && <option value="">{props.none}</option>}
      {/* One the table no longer has is still what the row holds. */}
      {(now && !options.includes(now) ? [now, ...options] : options).map((o) => <option key={o}>{o}</option>)}
    </select>
  );
}

/** Text until it is clicked, then a field. Enter and leaving it save; Escape doesn't. */
function Typed(props: { column: EditColumn; label: string; text: string; isOwn: boolean; none: string; onSave: (v: Entered) => void }) {
  const { column: c, text } = props;
  const [draft, setDraft] = useState<string | null>(null);
  const [wrong, setWrong] = useState<string | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  const back = useRef(false);
  useEffect(() => {
    if (draft !== null || !back.current) return;
    back.current = false;
    button.current?.focus();
  }, [draft]);
  const done = (refocus: boolean) => {
    if (draft === null) return;
    if (draft !== text) {
      const read = readEntry(c, draft);
      if ("error" in read) return setWrong(read.error);
      props.onSave(read.value);
    }
    back.current = refocus;
    setDraft(null);
  };
  if (draft === null)
    return (
      <button ref={button} type="button" className={`exv-et-v ${props.isOwn ? "" : "exv-et-dim"}`} aria-label={`${props.label}: ${text || "empty"}. Change it`} onClick={() => (setWrong(null), setDraft(text))}>
        {text || props.none}
      </button>
    );
  return (
    <div
      onBlur={() => done(false)}
      onKeyDown={(e) => {
        if (e.nativeEvent.isComposing || (e.key !== "Escape" && (e.key !== "Enter" || e.shiftKey))) return;
        e.preventDefault();
        if (e.key === "Enter") return done(true);
        back.current = true;
        setDraft(null);
      }}
    >
      <Field column={c} label={props.label} value={draft} onChange={setDraft} isWrong={!!wrong} autoFocus />
      {wrong && <div className="exv-et-bad" role="alert">{wrong}</div>}
    </div>
  );
}

function Field(props: { column: EditColumn; label: string; value: string; onChange: (v: string) => void; isWrong?: boolean; autoFocus?: boolean }) {
  const { column: c } = props;
  const common = { className: "exv-et-in", "aria-label": props.label, "aria-invalid": props.isWrong || undefined, autoFocus: props.autoFocus, value: props.value };
  if (c.type === "text" && !c.key) return <textarea {...common} rows={Math.min(6, Math.max(1, props.value.split("\n").length))} onChange={(e) => props.onChange(e.target.value)} />;
  return (
    <input
      {...common}
      type={c.type === "date" ? "date" : "text"}
      inputMode={c.type === "integer" || c.type === "number" ? "decimal" : undefined}
      placeholder={c.type === "datetime" ? "2027-01-31 09:30 (UTC)" : undefined}
      onChange={(e) => props.onChange(e.target.value)}
    />
  );
}

/** A new row, by its key and whatever else is known of it. */
function AddRow({ columns, name, add, onDone }: { columns: EditColumn[]; name: (c: string) => string; add: Editable["add"]; onDone: () => void }) {
  const [typed, setTyped] = useState<Record<string, string>>(() => Object.fromEntries(columns.map((c) => [c.name, shownEntry(c.default)])));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const submit = async () => {
    const wrong: Record<string, string> = {};
    const values: EnteredRow = {};
    for (const c of columns) {
      const read = c.type === "boolean" ? { value: typed[c.name] ? typed[c.name] === "Yes" : null } : readEntry(c, typed[c.name]);
      if ("error" in read) wrong[c.name] = read.error;
      else if (read.value !== null) values[c.name] = read.value;
      // Emptied where there is a default: that is none, not the default.
      else if (c.default !== null && !c.required) values[c.name] = null;
      else if (c.required) wrong[c.name] = "needs a value";
    }
    setErrors(wrong);
    if (Object.keys(wrong).length) return;
    setBusy(true);
    try {
      const done = await add(values);
      if (done.ok) return onDone();
      setErrors(done.conflict ? { "": "There is a row for this already: change it in the table." } : (done.errors ?? { "": "It was not saved." }));
    } catch (e) {
      setErrors({ "": e instanceof Error ? e.message : String(e) });
    }
    setBusy(false);
  };
  return (
    <form
      className="exv-et-box"
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
    >
      <div className="exv-et-form">
        {columns.map((c) => {
          const put = (v: string) => setTyped((t) => ({ ...t, [c.name]: v }));
          return (
            <label key={c.name}>
              <span title={c.help || undefined}>{name(c.name)}{c.required ? "" : <span className="exv-et-dim"> (optional)</span>}</span>
              {c.choices || c.type === "boolean" ? (
                <Choice column={{ ...c, required: false }} label={name(c.name)} value={typed[c.name] ? (c.type === "boolean" ? typed[c.name] === "Yes" : typed[c.name]) : null} none="Choose" onChange={(v) => put(shownEntry(v))} />
              ) : (
                <Field column={c} label={name(c.name)} value={typed[c.name]} onChange={put} isWrong={!!errors[c.name]} />
              )}
              {errors[c.name] && <span className="exv-et-bad" role="alert">{errors[c.name]}</span>}
            </label>
          );
        })}
      </div>
      {errors[""] && <div className="exv-et-bad" role="alert">{errors[""]}</div>}
      <div className="exv-et-bar">
        <button type="submit" className="exv-et-b" data-main disabled={busy}>Add</button>
      </div>
    </form>
  );
}

/** Every save of the table: who made it, what it changed, and taking it back. */
function History({ editable: t, name }: { editable: Editable; name: (c: string) => string }) {
  const [saves, setSaves] = useState<TableSave[] | null>(null);
  const [more, setMore] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const { history } = t;
  const read = async (before?: number) => {
    try {
      const r = await history({ before });
      setSaves((have) => (before === undefined ? r.saves : [...(have ?? []), ...r.saves]));
      setMore(r.more);
    } catch (e) {
      setSaid(e instanceof Error ? e.message : String(e));
    }
  };
  const latest = useRef(read);
  latest.current = read;
  // Read again as saves are made, here or by somebody else.
  useEffect(() => void latest.current(), [t.state?.revision]);
  const undo = async (s: TableSave) => {
    setBusy(true);
    setSaid(null);
    try {
      if (!(await t.undo(s.revision)).ok) setSaid("It wasn't undone: some of its rows were changed again since. Undo those changes first.");
      await read();
    } catch (e) {
      setSaid(e instanceof Error ? e.message : String(e));
    }
    setBusy(false);
  };
  return (
    <div className="exv-et-box" style={{ maxHeight: 320, overflow: "auto" }} role="region" aria-label="History">
      {said && <div className="exv-et-bad" role="alert">{said}</div>}
      {saves === null ? (said ? null : "Loading…") : !saves.length ? "Nothing was entered yet" : null}
      {saves?.map((s) => (
        <div key={s.revision} className="exv-et-cell" style={{ alignItems: "flex-start" }}>
          <div>
            <div className="exv-et-dim">{[byWhom(s.saved_by, s.by_agent), ago(s.saved_at), s.reverts ? "undid an earlier change" : null, s.reverted ? "undone since" : null].filter(Boolean).join(" · ")}</div>
            {s.rows.map((r) => {
              const what = !r.before ? "added" : !r.after ? "deleted" : null;
              const lines = changeLines(r, name);
              return <div key={rowId(r.key)}>{`${[keyText(r.key), what].filter(Boolean).join(" ")}${lines.length ? ": " : ""}`}<span className="exv-et-dim">{lines.join(", ")}</span></div>;
            })}
            {s.total > s.rows.length && <div className="exv-et-dim">{`and ${s.total - s.rows.length} more rows`}</div>}
          </div>
          {t.canEdit && !s.reverted && <button type="button" className="exv-et-x" disabled={busy} onClick={() => void undo(s)}>Undo</button>}
        </div>
      ))}
      {more && <button type="button" className="exv-et-b" onClick={() => void read(saves![saves!.length - 1].revision)}>Show earlier changes</button>}
    </div>
  );
}
