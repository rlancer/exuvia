import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars, radiusVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { DateInput, type DateInputProps } from "@astryxdesign/core/DateInput";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { IconButton } from "@astryxdesign/core/IconButton";
import { MoreMenu } from "@astryxdesign/core/MoreMenu";
import { Pagination } from "@astryxdesign/core/Pagination";
import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
import { Selector } from "@astryxdesign/core/Selector";
import { Spinner } from "@astryxdesign/core/Spinner";
import { pixel, proportional, Table, useTableStickyColumns, type TableColumn } from "@astryxdesign/core/Table";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";
import { useAwake } from "./awake";
import { api, ApiError, type CheckedRow, type EditColumn, type EditTable, type Entered, type EnteredRow, type GraphNode, type RowsShown, type SavedRow, type TableSave, type TableState } from "./api";
import { DownloadMenu, outputGroups } from "./Export";
import { IconCheck, IconHistory, IconPlus, IconRerun, IconSearch, IconTable } from "./icons";
import { onPageEvent } from "./pageEvents";
import { newId } from "./presence";
import { runAllowed } from "./runGate";
import { byWhom, changeLines, isThere, isUndoKey, keyText, madeOf, madeText, readEntry, rowId, savedWords, shownEntry, underWay, type Made } from "./entries";
import { pasted, Saver, type Draft } from "./tables";
import { failed, notifyError } from "./toast";
import { AppDialog } from "./ui/AppDialog";
import { StateDot, statusText } from "./ui/state";
import { ago, fmtNum } from "./util";

const PAGE = 50;
/** A table with more rows than this has a box to find one. */
const FIND_FROM = 12;
/** A change to the rows is shown when they have been still this long. */
const SETTLE_MS = 300;
/** On a page of its own: how often it asks what changed, and while an edit is on its way to being applied. */
const POLL_MS = 5_000;
const POLL_SOON_MS = 1_500;
/** On a page with one: a look all the same while an edit is on its way, as no event says that all that follows has run. */
const LOOK_MS = 2_000;
/** Rows of a paste shown before it is saved. */
const PASTE_SHOWN = 100;

/** A column at least `px` wide, that takes its share of what is left: the narrow ones don't widen with the widest. */
const share = (px: number) => proportional(px / 100, { minWidth: px });
/** What a value of each type needs, with the button that resets it. */
const WIDTHS: Record<EditColumn["type"], number> = { text: 200, integer: 120, number: 120, boolean: 120, date: 200, datetime: 170 };

interface Asked {
  page: number;
  find: string;
  show: RowsShown;
}

/** One line of the editor: a row as it was read, with what is known of it since. */
interface Line extends Record<string, unknown> {
  id: string;
  key: EnteredRow;
  source: Record<string, unknown> | null;
  row: SavedRow | null;
  draft: Draft | null;
  problems: { column: string | null; message: string }[];
}

/**
 * The table's page as it is now. The rows are read again when somebody else
 * changed them or the node they are about has run, not when one's own edits
 * are published: a row that is no longer "missing" stays until one moves on.
 * With `polls` it asks every few seconds, on a page with no event stream.
 */
function useTable(node: TableNode, source: GraphNode | undefined, asked: Asked, saver: Saver, polls: boolean) {
  const [table, setTable] = useState<EditTable | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [again, setAgain] = useState(0);
  const { page, find, show } = asked;
  useEffect(() => {
    let live = true;
    api.editTable(node.name, { offset: page * PAGE, limit: PAGE, find, show }).then(
      (t) => {
        if (!live) return;
        saver.loaded(t.state.revision);
        setTable(t);
        setError(null);
      },
      (e: Error) => live && setError(e.message),
    );
    return () => {
      live = false;
    };
  }, [node.name, node.code_hash, source?.artifact_id, page, find, show, again, saver]);

  const status = useCallback(
    () =>
      api.editTable(node.name, { offset: 0, limit: 1, find: "", show: "all" }).then(
        (t) => setTable((have) => have && { ...have, state: t.state, counts: t.counts }),
        () => {}, // the page keeps what it shows; the next event asks again
      ),
    [node.name],
  );
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    let theirs = 0;
    const look = () => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        // One's own save is told here before its answer comes: wait to know whose it was.
        if (saver.state === "saving") return look();
        if (theirs > saver.revision) setAgain((n) => n + 1);
        else void status();
        theirs = 0;
      }, SETTLE_MS);
    };
    const off = onPageEvent((e) => {
      if (e.type === "table" && e.node === node.name) theirs = Math.max(theirs, Number(e.revision) || 0);
      else if (e.type === "hello") theirs = Infinity;
      else if (e.type !== "run" || (e.run as { node?: string } | undefined)?.node !== node.name) return;
      look();
    });
    return () => {
      clearTimeout(timer);
      off();
    };
  }, [node.name, saver, status]);
  const awake = useAwake();
  const slept = useRef(false);
  const settled = !!table && !underWay(table.state, table.apply);
  useEffect(() => {
    if (polls || settled) return;
    const timer = setInterval(() => saver.state === "idle" && void status(), LOOK_MS);
    return () => clearInterval(timer);
  }, [polls, settled, saver, status]);
  const [read, made] = [table?.state.revision ?? 0, table?.source?.made_at];
  useEffect(() => {
    if (!polls) return;
    if (!awake) return void (slept.current = true);
    if (slept.current) {
      slept.current = false;
      setAgain((n) => n + 1);
    }
    let live = true;
    const timer = setInterval(() => {
      if (saver.state !== "idle") return;
      const mine = saver.revision;
      api.editTable(node.name, { offset: 0, limit: 1, find: "", show: "all" }).then(
        (t) => {
          if (!live || saver.state !== "idle" || saver.revision !== mine) return; // an edit went out meanwhile: ask again
          const theirs = t.state.revision > Math.max(read, mine);
          if (theirs || t.source?.made_at !== made) setAgain((n) => n + 1);
          else setTable((have) => have && { ...have, state: t.state, counts: t.counts });
          setError(null);
        },
        (e: Error) => live && setError(e.message),
      );
    }, settled ? POLL_MS : POLL_SOON_MS);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, [polls, awake, settled, read, made, node.name, saver]);
  return { table, error, reload: useCallback(() => setAgain((n) => n + 1), []), setState: (state: TableState) => setTable((have) => have && { ...have, state }) };
}

/** Where the edits are, in a few words. */
function where(state: TableState, apply: EditTable["apply"], saver: Saver): { dot: string; text: string } {
  const n = saver.unsaved;
  const rows = `${fmtNum(n)} row${n === 1 ? "" : "s"}`;
  if (saver.state === "retrying") return { dot: "failed", text: `${rows} not saved yet: the server can't be reached. Trying again` };
  if (saver.state === "saving") return { dot: "running", text: "Saving" };
  if (n) return { dot: "failed", text: `${rows} not saved` };
  // Saved here, and not read back yet: it waits to be applied, whatever was so before.
  return savedWords(state.revision < saver.revision ? { ...state, status: "waiting" } : state, apply);
}

/** What the editor needs to know of a table's node: on a page of its own, its name. */
type TableNode = Pick<GraphNode, "name"> & Partial<GraphNode>;

/** A table people fill in: its rows, each value changed where it stands and saved at once. */
export function EditPane(props: {
  node: TableNode;
  nodes?: GraphNode[];
  canEdit: boolean;
  /** Where the rest of the project is a click away; without it the table is all there is (TableApp.tsx). */
  workbench?: { onOpen: (key: string) => void; onOpenNode: (name: string) => void; onQuery: () => void };
}) {
  const { node, nodes = [], canEdit, workbench } = props;
  const [asked, setAsked] = useState<Asked>({ page: 0, find: "", show: "all" });
  const [typed, setTyped] = useState("");
  const [adding, setAdding] = useState(false);
  const [pasting, setPasting] = useState(false);
  const [history, setHistory] = useState<{ key: EnteredRow | null } | null>(null);
  const [applying, setApplying] = useState(false);
  const applies = useRef<EditTable["apply"]>("auto");
  const saver = useMemo(() => {
    // A project that asks before it runs is asked once here, not at each edit: what is entered runs what reads it.
    let asked: Promise<void> | null = null;
    const ask = () => (asked ??= applies.current === "manual" ? Promise.resolve() : runAllowed().catch((e: Error) => ((asked = null), Promise.reject(new ApiError(e.message, 400)))));
    return new Saver((id, edits) => ask().then(() => api.saveRows(node.name, id, edits)));
  }, [node.name]);
  useSyncExternalStore(saver.subscribe, () => saver.version);
  const source = nodes.find((n) => n.name === node.editable?.rows_from);
  const { table, error, reload, setState } = useTable(node, source, asked, saver, !workbench);
  if (table) applies.current = table.apply;
  // Which row it is stays in sight as the columns scroll.
  const pinned = useTableStickyColumns<Line>({ startKeys: table?.key.map((k) => `key:${k}`) });

  useEffect(() => {
    const t = setTimeout(() => setAsked((a) => (a.find === typed.trim() ? a : { ...a, find: typed.trim(), page: 0 })), SETTLE_MS);
    return () => clearTimeout(t);
  }, [typed]);
  useEffect(() => {
    const stay = (e: BeforeUnloadEvent) => {
      if (saver.unsaved) e.preventDefault();
    };
    window.addEventListener("beforeunload", stay);
    return () => {
      window.removeEventListener("beforeunload", stay);
      const lost = [...saver.drafts.values()].filter((d) => d.errors || d.now !== undefined);
      if (lost.length) notifyError(`Not saved in ${node.name}: ${lost.map((d) => keyText(d.key)).join("; ")}`);
    };
  }, [saver, node.name]);

  const apply = async () => {
    setApplying(true);
    try {
      setState(await api.publishTable(node.name));
    } catch (e) {
      notifyError(`Couldn't apply the edits to ${node.name}`, e);
    } finally {
      setApplying(false);
    }
  };

  const last = saver.made[saver.made.length - 1] ?? null;
  const undo = async () => {
    try {
      if (await saver.undoLast((revision) => api.revertRows(node.name, newId(), revision))) reload();
    } catch (e) {
      const changed = e instanceof ApiError && e.status === 409;
      notifyError(changed ? "It can't be undone: somebody changed that row since" : "Couldn't undo it", changed ? undefined : e);
      reload();
    }
  };
  const undoing = useRef(undo);
  undoing.current = undo;
  useEffect(() => {
    if (!canEdit) return;
    const key = (e: KeyboardEvent) => {
      if (!isUndoKey(e)) return;
      e.preventDefault();
      void undoing.current();
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [canEdit]);

  if (!table)
    return (
      <div {...stylex.props(styles.center)}>
        {error ? <EmptyState isCompact title={`Couldn't read ${node.name}`} description={error} actions={<Button label="Try again" onClick={reload} />} /> : <Spinner aria-label="Reading the table" />}
      </div>
    );

  const state = table.state;
  const at = where(state, table.apply, saver);
  const lines: Line[] = table.rows
    .map((r) => {
      const id = rowId(r.key);
      const row = saver.row(id, r.row);
      return { id, key: r.key, source: r.source, row, draft: saver.draft(id), problems: row === r.row ? (r.row?.problems ?? []) : [] };
    })
    .filter(isThere);
  const conflicts = [...saver.drafts].filter(([, d]) => d.now !== undefined);
  // Refused rows that are not on this page: said above the rows, or nobody would know why they aren't saved.
  const elsewhere = [...saver.drafts].filter(([id, d]) => d.errors && !lines.some((l) => l.id === id));
  const toApply = !saver.unsaved && (state.status === "failed" ? !state.refused : state.status === "waiting" && table.apply === "manual");
  const about = table.source;
  const entered = table.columns.filter((c) => !c.key);
  const facts = [node.description ?? table.description, about ? `One row for each in ${about.node}` : null, table.agents ? "Agents can change rows too" : null].filter(Boolean).join(" · ");
  const filtered = !!asked.find || asked.show !== "all";

  const columns: TableColumn<Line>[] = [
    ...table.key.map(
      (k): TableColumn<Line> => ({
        key: `key:${k}`,
        header: k,
        width: share(160),
        renderCell: (l) => (
          <Text weight="medium" maxLines={2} xstyle={styles.words}>
            {shownEntry(l.key[k])}
          </Text>
        ),
      }),
    ),
    // A column entered in place of the source's shows the source's value itself, until there is one.
    ...(about?.columns ?? [])
      .filter((c) => !entered.some((e) => e.name === c.name && e.override))
      .map(
        (c): TableColumn<Line> => ({
          key: `source:${c.name}`,
          header: c.name,
          width: share(/CHAR|TEXT|STRING/i.test(c.type) ? 130 : 100),
          renderCell: (l) => (
            <Text color="secondary" maxLines={2}>
              {l.source ? shownEntry(l.source[c.name]) : ""}
            </Text>
          ),
        }),
      ),
    ...entered.map(
      (c): TableColumn<Line> => ({
        key: `entered:${c.name}`,
        header: c.help ? <span title={c.help}>{c.name}</span> : c.name,
        width: share(c.choices ? 140 : WIDTHS[c.type]),
        renderCell: (l) => <Cell column={c} line={l} saver={saver} canEdit={canEdit} from={about?.node ?? null} isJustSaved={isJustSaved(last, l, c.name)} />,
      }),
    ),
    {
      key: "changed",
      header: "Changed",
      width: pixel(130),
      renderCell: (l) => <Changed line={l} onUndo={canEdit && !l.draft && !l.row?.by_agent && last?.rows.some((r) => r.id === l.id) ? () => void undo() : undefined} />,
    },
    {
      key: "more",
      header: "",
      width: pixel(56),
      align: "end",
      renderCell: (l) => (
        <MoreMenu
          size="sm"
          label={`More for ${keyText(l.key)}`}
          alignment="end"
          isDisabled={!l.row && !l.draft}
          items={[
            { id: "history", label: "What was entered before", onClick: () => setHistory({ key: l.key }) },
            ...(canEdit && l.draft?.errors ? [{ id: "discard", label: "Give up these edits", onClick: () => saver.discard(l.id) }] : []),
            ...(canEdit && l.row ? [{ type: "divider" as const }, { id: "delete", label: l.source ? "Clear the row" : "Delete the row", onClick: () => saver.edit(l.key, l.row, { delete: true }) }] : []),
          ]}
        />
      ),
    },
  ];

  return (
    <div {...stylex.props(styles.pane)}>
      <div {...stylex.props(styles.head)}>
        <div {...stylex.props(styles.titleRow)}>
          <IconTable />
          <Heading level={4} accessibilityLevel={2} xstyle={styles.title}>
            <Text type="code" color="inherit" maxLines={1}>
              {node.name}
            </Text>
          </Heading>
          <span role="status" {...stylex.props(styles.status)}>
            <HStack gap={1.5} vAlign="center">
              <StateDot state={at.dot} label={at.text} />
              <Text type="supporting" color="secondary">
                {at.text}
              </Text>
            </HStack>
          </span>
          {/* There before it is of use: a toolbar that grew at the first change would move the rows under the person's hands. */}
          {canEdit && <Button size="sm" variant="ghost" label="Undo" isDisabled={!last} tooltip={last ? `Take back your last change, to ${madeText(last)} (${MOD}+Z)` : "Nothing changed here yet"} onClick={() => void undo()} />}
          <span {...stylex.props(styles.grow)} />
          {canEdit && toApply && <Button size="sm" variant="primary" label={state.status === "failed" ? "Try again" : "Apply"} tooltip={table.read_by.length ? `Use these rows in ${table.read_by.join(", ")}` : "Make these the rows SQL, Python and views read"} isLoading={applying} onClick={apply} />}
          {canEdit && <Button size="sm" label="Add a row" icon={<IconPlus />} onClick={() => setAdding(true)} />}
          {canEdit && <Button size="sm" label="Paste rows" onClick={() => setPasting(true)} />}
          <HStack gap={1} vAlign="center">
            <IconButton size="sm" variant="ghost" label="History" tooltip="Every save, and who made it" icon={<IconHistory />} onClick={() => setHistory({ key: null })} />
            {workbench && (
              <>
                <DownloadMenu small title={`Download ${node.name} as it was last applied`} groups={outputGroups(node as GraphNode)} />
                <MoreMenu
                  size="sm"
                  label="More for this table"
                  alignment="end"
                  items={[
                    { id: "query", label: "Query this table", onClick: workbench.onQuery },
                    { id: "graph", label: "Show in graph", onClick: () => workbench.onOpenNode(node.name) },
                    ...(about && source ? [{ id: "source", label: `Open ${about.node}`, onClick: () => workbench.onOpen(about.node) }] : []),
                  ]}
                />
              </>
            )}
          </HStack>
        </div>
        {facts && (
          <Text type="supporting" color="secondary" maxLines={2}>
            {facts}
          </Text>
        )}
        {(about || table.total > FIND_FROM || filtered) && (
          <HStack gap={2} vAlign="center" wrap="wrap">
            {about && !about.error && (
              <SegmentedControl size="sm" label="Rows shown" value={asked.show} onChange={(v) => setAsked((a) => ({ ...a, show: v as RowsShown, page: 0 }))}>
                {(
                  [
                    ["all", "All"],
                    ["missing", "Not filled in"],
                    ["entered", "Filled in"],
                    // Only when there are any: most tables never have one.
                    ...(table.counts.unmatched || asked.show === "unmatched" ? [["unmatched", `Not in ${about.node}`] as [RowsShown, string]] : []),
                  ] as [RowsShown, string][]
                ).map(([v, label]) => (
                  <SegmentedControlItem key={v} value={v} label={`${label} ${fmtNum(table.counts[v] ?? 0)}`} />
                ))}
              </SegmentedControl>
            )}
            <TextInput size="sm" label="Find a row" isLabelHidden placeholder="Find a row" startIcon={<IconSearch />} hasClear value={typed} onChange={setTyped} containerXstyle={styles.find} />
          </HStack>
        )}
      </div>
      <div {...stylex.props(styles.scroll)}>
        {error && <Banner status="error" title={`Couldn't read ${node.name} again`} description={error} endContent={<Button size="sm" label="Try again" onClick={reload} />} />}
        {state.status === "failed" && (
          <Banner
            status="error"
            title={state.published ? `${table.read_by.length ? table.read_by.join(", ") : "What reads this table"} still ${table.read_by.length > 1 ? "use" : "uses"} the rows applied ${state.published_at ? ago(state.published_at) : "before"}` : "The rows couldn't be applied"}
            description={state.error}
          />
        )}
        {table.notice && <Banner status="warning" title="Some of what was here is not shown" description={table.notice} />}
        {about?.error && <Banner status="warning" title={`The rows of ${about.node} can't be shown`} description={about.error} />}
        {conflicts.map(([id, d]) => (
          <Conflict key={id} draft={d} columns={table.columns} onMine={() => saver.keepMine(id)} onTheirs={() => (saver.discard(id), reload())} />
        ))}
        {elsewhere.map(([id, d]) => (
          <Banner
            key={id}
            status="error"
            title={`${keyText(d.key)} was not saved`}
            description={Object.entries(d.errors ?? {}).map(([c, m]) => `${c} ${m}`.trim()).join("; ")}
            endContent={<Button size="sm" label="Give up these edits" onClick={() => saver.discard(id)} />}
          />
        ))}
        {lines.length === 0 ? (
          <div {...stylex.props(styles.center)}>
            <EmptyState
              icon={filtered ? undefined : <IconTable size={32} />}
              title={filtered ? (asked.find ? `No row has “${asked.find}”` : "No such row") : "No rows yet"}
              description={filtered ? undefined : canEdit ? "Add them one at a time, or paste them from a spreadsheet." : "Nobody has entered one."}
              actions={!filtered && canEdit ? <Button label="Add a row" onClick={() => setAdding(true)} /> : undefined}
            />
          </div>
        ) : (
          <Table<Line> data={lines} columns={columns} idKey="id" density="compact" plugins={{ pinned }} />
        )}
      </div>
      {table.total > PAGE && (
        <div {...stylex.props(styles.foot)}>
          <Pagination size="sm" label="Pages of rows" page={asked.page + 1} pageSize={PAGE} totalItems={table.total} onChange={(p) => setAsked((a) => ({ ...a, page: p - 1 }))} />
        </div>
      )}
      {adding && <AddDialog name={node.name} columns={table.columns} onSaved={(m) => (saver.note(m), reload())} onClose={() => setAdding(false)} />}
      {pasting && <PasteDialog name={node.name} table={table} onSaved={(m) => (saver.note(m), reload())} onClose={() => setPasting(false)} />}
      {history && <HistoryDialog name={node.name} only={history.key} canEdit={canEdit} onChanged={reload} onClose={() => setHistory(null)} />}
    </div>
  );
}

const MOD = /Mac|iPhone|iPad/.test(typeof navigator === "undefined" ? "" : navigator.platform) ? "Cmd" : "Ctrl";

/** Whether a value is part of the last change made here, and saved. */
const isJustSaved = (last: Made | null, l: Line, column: string) => !l.draft && !l.row?.by_agent && !!last?.rows.some((r) => r.id === l.id && r.columns.includes(column));

/** Who last changed a row and when, or what is wrong with it as a whole. */
function Changed({ line: l, onUndo }: { line: Line; onUndo?: () => void }) {
  const wrong = l.draft?.errors?.[""] ?? l.problems.find((p) => !p.column)?.message;
  if (wrong) return <Wrong text={wrong} />;
  // The person's own last change says so where they made it, with the way back.
  if (onUndo)
    return (
      <HStack gap={0.5} vAlign="center">
        <Text type="supporting" color="secondary">
          {l.row ? "Saved" : "Cleared"}
        </Text>
        <Button size="sm" variant="ghost" label="Undo" tooltip={`Take back this change (${MOD}+Z)`} onClick={onUndo} />
      </HStack>
    );
  const text = l.draft ? (l.draft.errors ? "not saved" : l.draft.now !== undefined ? "to be settled" : "saving") : l.row ? [byWhom(l.row.updated_by, l.row.by_agent), ago(l.row.updated_at)].filter(Boolean).join(", ") : "";
  return (
    <Text type="supporting" color="secondary" maxLines={2}>
      {text}
    </Text>
  );
}

const Wrong = ({ text }: { text: string }) => (
  <Text type="supporting" xstyle={statusText.error}>
    {text}
  </Text>
);

/** One value of a row: shown as text, and changed where it stands. */
function Cell({ column: c, line: l, saver, canEdit, from, isJustSaved }: { column: EditColumn; line: Line; saver: Saver; canEdit: boolean; from: string | null; isJustSaved: boolean }) {
  const d = l.draft;
  // Nothing entered is not the same as emptied: an override falls back to the source's value.
  const values = d?.delete ? {} : { ...(l.row?.values ?? {}), ...(d?.set ?? {}) };
  const has = c.name in values && !d?.unset.includes(c.name);
  const value = has ? values[c.name] : null;
  const standing = c.override && !has ? ((l.source?.[c.name] ?? null) as Entered) : null;
  const wrong = d?.errors?.[c.name] ?? l.problems.find((p) => p.column === c.name)?.message;
  const label = `${c.name} of ${keyText(l.key)}`;
  const begun = useRef<SavedRow | null>(null);
  const save = (v: Entered, row: SavedRow | null = l.row) => {
    if (has ? v !== value : v !== standing) saver.edit(l.key, row, { set: { [c.name]: v } });
  };
  const input = !canEdit ? (
    <Text color={has ? "primary" : "secondary"} maxLines={3}>
      {shownEntry(has ? value : standing)}
    </Text>
  ) : c.choices || c.type === "boolean" ? (
    <ChoiceInput column={c} label={label} value={value} standing={standing} emptied={has && value === null && c.override} onChange={save} />
  ) : c.type === "date" ? (
    <DateInput size="sm" label={label} isLabelHidden width="100%" hasClear={!c.required} placeholder={shownEntry(standing) || "No date"} value={(value ?? undefined) as DateInputProps["value"]} onChange={(v) => save(v ?? null)} />
  ) : (
    <TypedCell column={c} label={label} text={shownEntry(has ? value : standing)} isOwn={has} emptied={has && value === null && c.override} onOpen={() => (begun.current = l.row)} onSave={(v) => save(v, begun.current)} />
  );
  const isReset = c.override && has && canEdit;
  return (
    <VStack gap={0.5}>
      <HStack gap={0.5} vAlign="center">
        <div {...stylex.props(styles.grow, styles.cell)}>{input}</div>
        {isJustSaved && !wrong && (
          <span role="img" aria-label="Saved" {...stylex.props(styles.tick)}>
            <IconCheck />
          </span>
        )}
        {isReset && (
          <IconButton
            size="sm"
            variant="ghost"
            label={`Reset ${label}`}
            tooltip={from ? `Go back to ${from}'s value${l.source ? `, ${shownEntry(l.source[c.name]) || "none"}` : ""}` : "Take the value away"}
            icon={<IconRerun />}
            onClick={() => saver.edit(l.key, l.row, { unset: [c.name] })}
          />
        )}
      </HStack>
      {wrong && <Wrong text={wrong} />}
    </VStack>
  );
}

/** One of a few values: the column's choices, or yes and no. */
function ChoiceInput(props: { column: EditColumn; label: string; value: Entered; standing?: Entered; emptied?: boolean; isLabelShown?: boolean; onChange: (v: Entered) => void }) {
  const { column: c, value } = props;
  const yesNo = c.type === "boolean";
  const options = yesNo ? ["Yes", "No"] : (c.choices ?? []);
  const shown = value === null ? null : shownEntry(value);
  const common = {
    size: props.isLabelShown ? ("md" as const) : ("sm" as const),
    label: props.label,
    isLabelHidden: !props.isLabelShown,
    isOptional: props.isLabelShown && !c.required,
    description: props.isLabelShown ? c.help || undefined : undefined,
    width: "100%",
    // One the table no longer has is still what the row holds.
    options: shown !== null && !options.includes(shown) ? [shown, ...options] : options,
    hasSearch: options.length > 10,
    placeholder: props.emptied ? "No value" : shownEntry(props.standing) || "Choose",
  };
  const pick = (v: string | null) => props.onChange(v === null ? null : yesNo ? v === "Yes" : v);
  return c.required ? <Selector {...common} value={shown ?? undefined} onChange={(v: string) => pick(v)} /> : <Selector {...common} hasClear value={shown} onChange={pick} />;
}

/** A value that is typed: text until it is clicked, then a field. Enter and leaving it save; Escape doesn't. */
function TypedCell(props: { column: EditColumn; label: string; text: string; isOwn: boolean; emptied: boolean; onOpen: () => void; onSave: (v: Entered) => void }) {
  const { column: c } = props;
  const [draft, setDraft] = useState<string | null>(null);
  const [wrong, setWrong] = useState<string | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  const back = useRef(false);
  useEffect(() => {
    if (draft === null && back.current) {
      back.current = false;
      button.current?.focus();
    }
  }, [draft]);
  const open = () => {
    props.onOpen();
    setWrong(null);
    setDraft(props.text);
  };
  const done = (refocus: boolean) => {
    if (draft === null) return;
    if (draft !== props.text) {
      const read = readEntry(c, draft);
      if ("error" in read) return setWrong(read.error);
      props.onSave(read.value);
    }
    back.current = refocus;
    setDraft(null);
  };
  if (draft === null)
    return (
      <button ref={button} type="button" aria-label={`${props.label}: ${props.text || (props.emptied ? "no value" : "empty")}. Change it`} {...stylex.props(styles.value)} onClick={open}>
        <Text color={props.isOwn && !props.emptied ? "primary" : "secondary"} maxLines={3}>
          {props.text || (props.emptied ? "No value" : "\u00a0")}
        </Text>
      </button>
    );
  const common = { size: "sm" as const, label: props.label, isLabelHidden: true, hasAutoFocus: true, width: "100%", value: draft, onChange: (v: string) => setDraft(v), status: wrong ? { type: "error" as const, message: wrong } : undefined };
  return (
    <div
      onBlur={() => done(false)}
      onKeyDownCapture={(e) => {
        if (e.nativeEvent.isComposing || (e.key !== "Escape" && (e.key !== "Enter" || e.shiftKey))) return;
        e.preventDefault();
        e.stopPropagation();
        if (e.key === "Enter") return done(true);
        back.current = true;
        setDraft(null);
      }}
    >
      {c.type === "text" ? <TextArea {...common} rows={Math.min(6, Math.max(2, draft.split("\n").length))} /> : <TextInput {...common} inputMode={c.type === "datetime" ? undefined : "decimal"} placeholder={c.type === "datetime" ? "2027-01-31 09:30 (UTC)" : undefined} />}
    </div>
  );
}

/** Two people changed one row: what each of them entered, and which to keep. */
function Conflict({ draft: d, columns, onMine, onTheirs }: { draft: Draft; columns: EditColumn[]; onMine: () => void; onTheirs: () => void }) {
  const now = d.now ?? null;
  const say = (row: EnteredRow, c: string) => (c in row ? shownEntry(row[c]) || "empty" : "nothing");
  const mine = columns.filter((c) => c.name in d.set || d.unset.includes(c.name)).map((c) => c.name);
  const who = byWhom(now?.updated_by, now?.by_agent) ?? "Somebody";
  return (
    <Banner
      status="warning"
      title={now ? `${who} changed ${keyText(d.key)} ${ago(now.updated_at)}, before your edit was saved` : `${keyText(d.key)} was deleted before your edit was saved`}
      description={d.delete ? "You deleted it." : mine.map((c) => `${c}: ${now ? `theirs “${say(now.values, c)}”, ` : ""}yours “${say(d.set, c)}”`).join(" · ")}
      endContent={
        <HStack gap={2}>
          <Button size="sm" label={now ? "Keep theirs" : "Leave it deleted"} onClick={onTheirs} />
          <Button size="sm" label={d.delete ? "Delete it" : "Use mine"} onClick={onMine} />
        </HStack>
      }
    />
  );
}

/** What a refused save said about each column of the one row it was for. */
const wrongIn = (e: unknown): Record<string, string> | null => {
  if (!(e instanceof ApiError)) return null;
  const said = (e.detail ?? {}) as { errors?: { column: string | null; message: string }[]; conflicts?: unknown[] };
  if (said.conflicts) return { "": "There is a row for this already: change it in the table." };
  return said.errors ? Object.fromEntries(said.errors.map((x) => [x.column ?? "", x.message])) : null;
};

/** A new row, by its key and whatever else is known of it. */
function AddDialog({ name, columns, onSaved, onClose }: { name: string; columns: EditColumn[]; onSaved: (m: Made | null) => void; onClose: () => void }) {
  // Text as typed; a choice or a date as its value.
  const [typed, setTyped] = useState<Record<string, string>>(() => Object.fromEntries(columns.map((c) => [c.name, shownEntry(c.default)])));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const request = useRef(newId());
  const put = (c: string, v: string) => {
    request.current = newId(); // another row than the one last sent
    setTyped((t) => ({ ...t, [c]: v }));
  };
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
      const key = Object.fromEntries(columns.filter((c) => c.key).map((c) => [c.name, values[c.name]]));
      const edits = [{ key, base: 0, set: Object.fromEntries(Object.entries(values).filter(([c]) => !(c in key))) }];
      const done = await api.saveRows(name, request.current, edits);
      onSaved(madeOf(done.revision, edits, () => true));
      onClose();
    } catch (e) {
      const said = wrongIn(e);
      if (said) setErrors(said);
      else notifyError("Couldn't add the row", e);
      setBusy(false);
    }
  };
  return (
    <AppDialog
      title="Add a row"
      subtitle={`To ${name}`}
      onClose={onClose}
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
      footer={(form) => (
        <>
          <Button label="Cancel" onClick={onClose} />
          <Button variant="primary" type="submit" form={form} label="Add" isLoading={busy} />
        </>
      )}
    >
      <VStack gap={4}>
        {errors[""] && <Banner status="error" title={errors[""]} />}
        {columns.map((c, i) => {
          const status = errors[c.name] ? { type: "error" as const, message: errors[c.name] } : undefined;
          const common = { label: c.name, description: c.help || undefined, isOptional: !c.required, width: "100%", status };
          if (c.choices || c.type === "boolean")
            return (
              <VStack key={c.name} gap={1}>
                <ChoiceInput column={c} label={c.name} isLabelShown value={typed[c.name] ? (c.type === "boolean" ? typed[c.name] === "Yes" : typed[c.name]) : null} onChange={(v) => put(c.name, shownEntry(v))} />
                {errors[c.name] && <Wrong text={errors[c.name]} />}
              </VStack>
            );
          if (c.type === "date") return <DateInput key={c.name} {...common} hasClear value={(typed[c.name] || undefined) as DateInputProps["value"]} onChange={(v) => put(c.name, v ?? "")} />;
          return c.type === "text" && !c.key ? (
            <TextArea key={c.name} {...common} rows={2} value={typed[c.name]} onChange={(v) => put(c.name, v)} />
          ) : (
            <TextInput key={c.name} {...common} hasAutoFocus={i === 0} placeholder={c.type === "datetime" ? "2027-01-31 09:30 (UTC)" : undefined} value={typed[c.name]} onChange={(v) => put(c.name, v)} />
          );
        })}
      </VStack>
    </AppDialog>
  );
}

const SAYS: Record<CheckedRow["status"], { dot: string; text: string }> = {
  new: { dot: "fresh", text: "New" },
  changed: { dot: "stale", text: "Changes" },
  same: { dot: "new", text: "Same as now" },
  wrong: { dot: "failed", text: "Wrong" },
};

/** Rows from a spreadsheet: what each would do is shown before any is saved, and all are saved together. */
function PasteDialog({ name, table, onSaved, onClose }: { name: string; table: EditTable; onSaved: (m: Made | null) => void; onClose: () => void }) {
  const [text, setText] = useState("");
  const [got, setGot] = useState<{ text: string; rows: CheckedRow[]; error: string | null } | null>(null);
  const [busy, setBusy] = useState(false);
  const names = useMemo(() => table.columns.map((c) => c.name), [table.columns]);
  const request = useRef("");
  useEffect(() => {
    if (!text.trim()) return setGot(null);
    let live = true;
    const t = setTimeout(async () => {
      const read = pasted(text, names);
      const most = table.limits.edits;
      const error = read.error ?? (read.rows.length > most ? `That is ${fmtNum(read.rows.length)} rows: paste up to ${fmtNum(most)} at a time.` : read.rows.length ? null : "There are no rows under the names.");
      try {
        const rows = error ? [] : (await api.checkRows(name, read.rows)).rows;
        request.current = newId();
        if (live) setGot({ text, rows, error });
      } catch (e) {
        if (live) setGot({ text, rows: [], error: e instanceof Error ? e.message : String(e) });
      }
    }, SETTLE_MS);
    return () => {
      live = false;
      clearTimeout(t);
    };
  }, [text, names, name, table.limits.edits]);
  const count = (s: CheckedRow["status"]) => got?.rows.filter((r) => r.status === s).length ?? 0;
  const edits = (got?.rows ?? []).flatMap((r) => (r.edit && (r.status === "new" || r.status === "changed") ? [r.edit] : []));
  const wrong = count("wrong");
  const save = async () => {
    setBusy(true);
    try {
      const done = await api.saveRows(name, request.current, edits);
      onSaved(madeOf(done.revision, edits, (i) => (done.rows[i]?.row?.revision ?? 0) !== edits[i].base));
      onClose();
    } catch (e) {
      notifyError("Couldn't save the rows", e);
      setBusy(false);
      setText((t) => `${t} `); // somebody may have changed one of them: look again
    }
  };
  // The wrong ones first: they are what is to be put right.
  const shown = [...(got?.rows ?? [])].map((r, i) => ({ ...r, id: String(i), line: i + 1 })).sort((a, b) => Number(b.status === "wrong") - Number(a.status === "wrong"));
  return (
    <AppDialog
      title="Paste rows"
      subtitle={`Copied from a spreadsheet, or as CSV, with a first line that names the columns: ${names.join(", ")}`}
      width={760}
      purpose="form"
      onClose={onClose}
      footerNote={
        got && !got.error ? (
          <Text type="supporting" color="secondary" hasTabularNumbers>
            {[`${fmtNum(count("new"))} new`, `${fmtNum(count("changed"))} changed`, count("same") ? `${fmtNum(count("same"))} the same` : null, wrong ? `${fmtNum(wrong)} to put right` : null].filter(Boolean).join(" · ")}
          </Text>
        ) : undefined
      }
      footer={
        <>
          <Button label="Cancel" onClick={onClose} />
          <Button variant="primary" label={edits.length ? `Save ${fmtNum(edits.length)} row${edits.length === 1 ? "" : "s"}` : "Save"} isDisabled={!edits.length || wrong > 0 || got?.text !== text} isLoading={busy} onClick={save} />
        </>
      }
    >
      <VStack gap={3}>
        <TextArea label="Rows" isLabelHidden hasAutoFocus rows={6} width="100%" placeholder={`${names.join("\t")}\n…`} value={text} onChange={setText} />
        {got?.error && <Banner status="error" title={got.error} />}
        {shown.length > 0 && (
          <Table<(typeof shown)[number] & Record<string, unknown>>
            data={shown.slice(0, PASTE_SHOWN)}
            idKey="id"
            density="compact"
            columns={[
              { key: "line", header: "Row", width: pixel(60), align: "end" },
              { key: "key", header: table.key.join(", "), width: proportional(1, { minWidth: 120 }), renderCell: (r) => <Text maxLines={1}>{Object.values(r.key).map(shownEntry).join(", ")}</Text> },
              {
                key: "status",
                header: "",
                width: pixel(130),
                renderCell: (r) => (
                  <HStack gap={1.5} vAlign="center">
                    <StateDot state={SAYS[r.status].dot} label={SAYS[r.status].text} />
                    <Text type="supporting">{SAYS[r.status].text}</Text>
                  </HStack>
                ),
              },
              {
                key: "what",
                header: "What it enters",
                width: proportional(2, { minWidth: 160 }),
                renderCell: (r) =>
                  r.errors.length ? (
                    <Wrong text={r.errors.map((x) => `${x.column ?? ""} ${x.message}`.trim()).join("; ")} />
                  ) : (
                    <Text color="secondary" maxLines={2}>
                      {Object.entries(r.edit?.set ?? {}).map(([c, v]) => `${c}: ${shownEntry(v)}`).join(", ")}
                    </Text>
                  ),
              },
            ]}
          />
        )}
        {shown.length > PASTE_SHOWN && (
          <Text type="supporting" color="secondary">
            {`And ${fmtNum(shown.length - PASTE_SHOWN)} more.`}
          </Text>
        )}
      </VStack>
    </AppDialog>
  );
}

/** Every save of the table, or those of one row: who made it, what it changed, and taking it back. */
function HistoryDialog({ name, only, canEdit, onChanged, onClose }: { name: string; only: EnteredRow | null; canEdit: boolean; onChanged: () => void; onClose: () => void }) {
  const [saves, setSaves] = useState<TableSave[] | null>(null);
  const [more, setMore] = useState(false);
  const [busy, setBusy] = useState<number | null>(null);
  const read = useCallback(
    (before?: number) =>
      api.tableChanges(name, { before, key: only ?? undefined }).then((r) => {
        setSaves((have) => (before == null ? r.saves : [...(have ?? []), ...r.saves]));
        setMore(r.more);
      }, failed("Couldn't read the history")),
    [name, only],
  );
  useEffect(() => void read(), [read]);
  const undo = async (s: TableSave) => {
    setBusy(s.revision);
    try {
      await api.revertRows(name, newId(), s.revision);
      onChanged();
      await read();
    } catch (e) {
      const changed = e instanceof ApiError && e.status === 409;
      notifyError(changed ? "It can't be undone: some of its rows were changed again since. Undo those changes first" : "Couldn't undo it", changed ? undefined : e);
    } finally {
      setBusy(null);
    }
  };
  return (
    <AppDialog title={only ? `What was entered for ${keyText(only)}` : `Changes to ${name}`} width={640} onClose={onClose}>
      {!saves ? (
        <div {...stylex.props(styles.center)}>
          <Spinner aria-label="Reading the history" />
        </div>
      ) : !saves.length ? (
        <EmptyState isCompact title="Nothing was entered yet" />
      ) : (
        <VStack gap={4}>
          {saves.map((s) => (
            <HStack key={s.revision} gap={3} vAlign="start">
              <VStack gap={1} xstyle={styles.save}>
                <Text type="supporting" color="secondary">
                  {[byWhom(s.saved_by, s.by_agent), ago(s.saved_at), s.reverts ? "undid an earlier change" : null, s.reverted ? "undone since" : null].filter(Boolean).join(" · ")}
                </Text>
                {s.rows.map((r) => (
                  <Change key={rowId(r.key)} row={r} named={!only} />
                ))}
                {!only && s.total > s.rows.length && (
                  <Text type="supporting" color="secondary">
                    {`and ${fmtNum(s.total - s.rows.length)} more rows`}
                  </Text>
                )}
              </VStack>
              {canEdit && !s.reverted && <Button size="sm" variant="ghost" label="Undo" tooltip={s.total > 1 ? `Put its ${fmtNum(s.total)} rows back as they were` : "Put the row back as it was"} isLoading={busy === s.revision} isDisabled={busy !== null} onClick={() => void undo(s)} />}
            </HStack>
          ))}
          {more && <Button size="sm" label="Show earlier changes" onClick={() => void read(saves[saves.length - 1].revision)} />}
        </VStack>
      )}
    </AppDialog>
  );
}

function Change({ row: r, named }: { row: TableSave["rows"][number]; named: boolean }): ReactNode {
  const what = !r.before ? "added" : !r.after ? "deleted" : null;
  const lines = changeLines(r);
  return (
    <Text xstyle={styles.words}>
      {[named ? keyText(r.key) : null, what].filter(Boolean).join(" ")}
      {(named || what) && lines.length ? ": " : ""}
      <Text color="secondary">{lines.join(", ")}</Text>
    </Text>
  );
}

const rule = { borderBottomWidth: "1px", borderBottomStyle: "solid", borderBottomColor: colorVars["--color-border"] } as const;

const styles = stylex.create({
  pane: { display: "flex", flexDirection: "column", flexGrow: 1, minWidth: 0, minHeight: 0 },
  head: {
    display: "flex",
    flexDirection: "column",
    gap: spacingVars["--spacing-2"],
    flexShrink: 0,
    paddingBlock: spacingVars["--spacing-3"],
    paddingInline: spacingVars["--spacing-4"],
    backgroundColor: colorVars["--color-background-surface"],
    ...rule,
  },
  titleRow: { display: "flex", flexWrap: "wrap", alignItems: "center", gap: spacingVars["--spacing-2"], minWidth: 0 },
  title: { minWidth: 0 },
  // As wide as what it says from day to day, so that the rows below stay put as that changes.
  status: { minWidth: "124px" },
  grow: { flexGrow: 1 },
  cell: { minWidth: 0 },
  tick: { display: "flex", flexShrink: 0, color: colorVars["--color-success"] },
  scroll: { display: "flex", flexDirection: "column", flexGrow: 1, minHeight: 0, overflow: "auto" },
  foot: {
    flexShrink: 0,
    paddingBlock: spacingVars["--spacing-2"],
    paddingInline: spacingVars["--spacing-4"],
    borderTopWidth: "1px",
    borderTopStyle: "solid",
    borderTopColor: colorVars["--color-border"],
  },
  find: { maxWidth: "240px" },
  center: { display: "grid", placeItems: "center", flexGrow: 1, padding: spacingVars["--spacing-6"] },
  // A value that opens as a field where it is: it fills its cell, so that there is somewhere to click when it is empty.
  value: {
    display: "block",
    width: "100%",
    minHeight: "28px",
    paddingBlock: spacingVars["--spacing-1"],
    paddingInline: spacingVars["--spacing-2"],
    textAlign: "start",
    font: "inherit",
    color: "inherit",
    cursor: "text",
    backgroundColor: { default: "transparent", ":hover": colorVars["--color-background-muted"] },
    borderWidth: "1px",
    borderStyle: "solid",
    borderColor: { default: "transparent", ":hover": colorVars["--color-border"] },
    borderRadius: radiusVars["--radius-element"],
  },
  save: { flexGrow: 1, minWidth: 0 },
  words: { overflowWrap: "anywhere", whiteSpace: "pre-wrap" },
});
