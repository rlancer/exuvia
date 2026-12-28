import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars, radiusVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { CheckboxInput } from "@astryxdesign/core/CheckboxInput";
import { IconButton } from "@astryxdesign/core/IconButton";
import { List, ListItem } from "@astryxdesign/core/List";
import { ProgressBar } from "@astryxdesign/core/ProgressBar";
import { Selector } from "@astryxdesign/core/Selector";
import { Spinner } from "@astryxdesign/core/Spinner";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { useToast } from "@astryxdesign/core/Toast";
import { VStack } from "@astryxdesign/core/VStack";
import { api, type FileCheck, type GraphNode, type SheetPreview, type SourceFileInfo } from "./api";
import { addedText, amongThem, fieldsPrompt, filesText, folderNodes, freeName, MAX_FILES, nextSteps, sha256, tableName, toSend, whereTo, type Chosen, type NextSteps } from "./folders";
import { IconClose, IconFile, IconSearch, IconSpark, IconTable } from "./icons";
import { DataTable } from "./NodeOutput";
import { declined } from "./runGate";
import { notifyError } from "./toast";
import { AppDialog } from "./ui/AppDialog";
import { statusText } from "./ui/state";
import { ago, fmtBytes } from "./util";

/** The choice of a folder that is not there yet. */
const NEW = "";
/** Files sent at once. */
const AT_ONCE = 3;
/** Rows of the list drawn: a few hundred files are one folder dropped. */
const LISTED = 100;

/** What a page that adds files gives the dialogs. */
export interface AddingTo {
  nodes: GraphNode[];
  /** The project's code can be changed: a folder, or a table of one, can be made. Without it, files go to the folders there are. */
  canEdit: boolean;
  /** The agent can be asked: "Pull out key fields" is offered. */
  canPrompt: boolean;
  onAskAI: (prompt: string) => void;
  /** Show a folder, or a table made of one. */
  onOpen: (key: string) => void;
}

/** What to do with a file whose name the folder has: the newer of the two, or both. */
const VERSIONS = [
  { value: "version", label: "New version" },
  { value: "both", label: "Keep both" },
];

function Said({ file, tooBig, onKeep }: { file: Chosen; tooBig: string | null; onKeep: (both: boolean) => void }) {
  const c = file.check;
  if (tooBig)
    return (
      <Text type="supporting" xstyle={statusText.error}>
        {tooBig}
      </Text>
    );
  if (!c) return <Spinner size="sm" aria-label="Looking whether the folder has it" />;
  if (c.status === "changed" || c.status === "unknown")
    return <Selector size="sm" variant="secondary" label={`${file.file.name} is in the folder`} isLabelHidden options={VERSIONS} value={file.keepBoth ? "both" : "version"} onChange={(v) => onKeep(v === "both")} />;
  return (
    <Text type="supporting" color="secondary" maxLines={1}>
      {file.twin === "contents" ? `Same as ${c.as}` : c.status === "new" ? "New" : c.as && c.as !== file.file.name ? `Already here as ${c.as}` : "Already here"}
    </Text>
  );
}

/** The line under a file's name: its size, and what it takes the place of. */
const detail = (f: Chosen): string => {
  const c = f.check;
  if (f.twin === "name") return `${fmtBytes(f.file.size)} · kept beside the other ${f.file.name}`;
  const over = c && !f.keepBoth && c.status === "changed" ? `replaces version ${(c.version ?? 2) - 1}${c.added_at ? `, added ${ago(c.added_at)}` : ""}` : c?.status === "unknown" ? "compared as it is sent" : "";
  return [fmtBytes(f.file.size), over].filter(Boolean).join(" · ");
};

/**
 * Files chosen or dropped, before they are sent: which are new, which are a
 * newer version of one that is there, which are there already and are passed
 * over. Then their sending, and what can be done with them next.
 */
export function AddFiles(props: AddingTo & {
  files: File[];
  /** The folder they were dropped on; null: it is asked. */
  folder: string | null;
  /** The name of the folder they came in, when one was dropped whole. */
  dropped?: string | null;
  /** The biggest file the server takes. */
  maxBytes?: number;
  onClose: () => void;
  /** Given instead of the next steps: the files' folder and names as they are there. */
  onAdded?: (folder: string, names: string[]) => void;
}) {
  const { nodes, folder } = props;
  const showToast = useToast();
  const folders = useMemo(() => folderNodes(nodes).map((n) => n.name), [nodes]);
  const taken = useMemo(() => nodes.map((n) => n.name), [nodes]);
  const [start] = useState(() => whereTo(props.dropped ?? null, folders, taken));
  const [to, setTo] = useState<string>(folder ?? start.to ?? NEW);
  const [name, setName] = useState(start.name);
  const [chosen, setFiles] = useState<Chosen[]>(() => props.files.map((file, id) => ({ id, file, sha: null, check: null, keepBoth: false })));
  const files = useMemo(() => amongThem(chosen), [chosen]);
  const tooMany = files.length > MAX_FILES;
  const [hashed, setHashed] = useState(false);
  const [readBy, setReadBy] = useState<string[]>([]);
  const maxBytes = props.maxBytes ?? Infinity;
  const [runs, setRuns] = useState(true);
  const [err, setErr] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  // All sent: what is left is the folder's one change, which is not stopped half way.
  const [changing, setChanging] = useState(false);
  const [next, setNext] = useState<{ folder: string; said: string; steps: NextSteps } | null>(null);
  const stop = useRef<AbortController | null>(null);
  useEffect(() => () => stop.current?.abort(), []);

  // Each file's hash, once: what tells the folder has it without sending it.
  const first = useRef(chosen);
  useEffect(() => {
    if (first.current.length > MAX_FILES) return;
    let live = true;
    void (async () => {
      const shas = new Map<number, string | null>();
      for (const f of first.current) {
        shas.set(f.id, await sha256(f.file).catch(() => null));
        if (!live) return;
      }
      setFiles((all) => all.map((f) => ({ ...f, sha: shas.get(f.id) ?? null })));
      setHashed(true);
    })();
    return () => {
      live = false;
    };
  }, []);

  // What the folder says of them: asked again when another folder is chosen.
  const latest = useRef(chosen);
  latest.current = chosen;
  useEffect(() => {
    if (!hashed) return;
    let live = true;
    const asked = latest.current;
    const answer = (checks: FileCheck[]) => {
      const by = new Map(asked.map((f, i) => [f.id, checks[i]]));
      setFiles((all) => all.map((f) => ({ ...f, check: by.get(f.id) ?? f.check })));
    };
    setErr(null);
    if (to === NEW) {
      setReadBy([]);
      answer(asked.map(() => ({ status: "new" })));
      return;
    }
    setFiles((all) => all.map((f) => ({ ...f, check: null })));
    api.checkFiles(to, asked.map((f) => ({ name: f.file.name, size: f.file.size, sha256: f.sha }))).then(
      (r) => {
        if (!live) return;
        setReadBy(r.read_by);
        answer(r.files);
      },
      (e: Error) => live && setErr(e.message),
    );
    return () => {
      live = false;
    };
  }, [to, hashed]);

  const going = toSend(files, maxBytes);
  const waiting = files.some((f) => !f.check);
  const nameTaken = to === NEW && taken.includes(name);
  const here = files.filter((f) => f.check?.status === "same");
  // Dropped to be asked about, and there already: nothing to send, and still something to ask.
  const asks = !!props.onAdded && !waiting && !going.length && here.length > 0;
  const hereNames = here.map((f) => f.check?.as ?? f.file.name);
  const [sent, setSent] = useState(0);
  const total = going.reduce((n, f) => n + f.file.size, 0);

  const add = async () => {
    if (asks) {
      props.onClose();
      return props.onAdded?.(to, [...new Set(hereNames)]);
    }
    if (!going.length || sending || waiting) return;
    setErr(null);
    setSending(true);
    setSent(0);
    const abort = new AbortController();
    stop.current = abort;
    const done: { chosen: Chosen; info: SourceFileInfo }[] = [];
    let folderName = to;
    let workers: Promise<void>[] = [];
    try {
      if (to === NEW) {
        await api.createFolder(name);
        folderName = name;
      }
      const gone = new Map<number, number>();
      const queue = [...going];
      const worker = async () => {
        for (let f = queue.shift(); f; f = queue.shift()) {
          const mine = f;
          const info = await api.stageFile(
            folderName,
            f.file,
            (bytes) => {
              gone.set(mine.id, Math.min(bytes, mine.file.size));
              setSent([...gone.values()].reduce((a, b) => a + b, 0));
            },
            abort.signal,
          );
          done.push({ chosen: f, info });
        }
      };
      abort.signal.throwIfAborted(); // stopped while the folder was made
      workers = Array.from({ length: Math.min(AT_ONCE, going.length) }, worker);
      await Promise.all(workers);
      // In the order they were chosen, so that of two with one name the later is the newer.
      done.sort((a, b) => a.chosen.id - b.chosen.id);
      abort.signal.throwIfAborted();
      setChanging(true);
      const r = await api.changeFolder(folderName, { add: done.map((d) => ({ id: d.info.id, keep_both: d.chosen.keepBoth })), cascade: runs && readBy.length > 0 });
      const said = addedText([...r.files, ...here.map(() => ({ status: "same" }))], folderName);
      if (props.onAdded) {
        props.onClose();
        return props.onAdded(folderName, [...new Set([...r.files.map((f) => f.as ?? f.name), ...hereNames])]);
      }
      const steps = nextSteps(done.map((d) => d.info), r.files);
      props.onOpen(folderName);
      if (!props.canEdit) steps.spreadsheets = [];
      // A spreadsheet's table is made of that one file; what reads the documents one by one reads the new ones too.
      if (!props.canEdit || nodes.some((n) => n.partition_by && n.deps.includes(folderName))) steps.documents = 0;
      if (steps.spreadsheets.length || steps.scans.length || steps.documents) return setNext({ folder: folderName, said, steps });
      props.onClose();
      void showToast({ body: r.cascade.length ? `${said}. Running ${r.cascade.join(", ")}.` : `${said}.`, type: "info", isAutoHide: true, autoHideDuration: 5000 });
    } catch (e) {
      abort.abort(); // the others of its batch
      await Promise.allSettled(workers);
      if (folderName && done.length) await api.discardFiles(folderName, done.map((d) => d.info.id)).catch(() => {});
      // A folder made for them goes again with nothing in it. Kept if it can't: the next try is then into it.
      let back = false;
      if (to === NEW && folderName !== NEW) {
        back = await api.removeUnusedFolder(folderName).then(() => true, () => false);
        if (!back) {
          // A just-aborted upload on the server may still be unwinding its staged file.
          await new Promise((r) => setTimeout(r, 200));
          back = await api.removeUnusedFolder(folderName).then(() => true, () => false);
        }
      }
      if (!back) setTo(folderName);
      if (!declined(e) && (e as Error).name !== "AbortError") setErr((e as Error).message);
    } finally {
      stop.current = null;
      setSending(false);
      setChanging(false);
    }
  };

  if (next) return <NextStepsDialog {...props} {...next} />;

  const left = files.length - LISTED;
  return (
    <AppDialog
      title={files.length === 1 ? "Add a file" : `Add ${filesText(files.length)}`}
      subtitle={folder ? `To ${folder}` : "They are kept in this project, in a folder the graph can read"}
      width={560}
      purpose="form"
      onClose={() => {
        stop.current?.abort();
        props.onClose();
      }}
      onSubmit={add}
      footerNote={sending ? <ProgressBar label={sent < total ? `Sending: ${fmtBytes(sent)} of ${fmtBytes(total)}` : "Adding them to the folder"} value={sent} max={total || 1} isIndeterminate={sent >= total} xstyle={styles.progress} /> : undefined}
      footer={(formId) => (
        <>
          <Button
            variant="ghost"
            label={sending ? "Stop" : "Cancel"}
            isDisabled={changing}
            onClick={() => (sending ? stop.current?.abort() : props.onClose())}
          />
          <Button
            variant="primary"
            type="submit"
            form={formId}
            label={asks ? (here.length === 1 ? "Ask about it" : "Ask about them") : going.length ? `Add ${filesText(going.length)}` : waiting ? "Add files" : "Nothing to add"}
            isDisabled={tooMany || waiting || !(going.length || asks) || (to === NEW && (!name || (nameTaken && !sending)))}
            isLoading={sending}
          />
        </>
      )}
    >
      <VStack gap={4}>
        {err && <Banner status="error" title="The files were not added" description={err} />}
        {folder === null && (
          <div {...stylex.props(styles.where)}>
            {/* Not as it is sent to a folder just made for it, which would be offered beside its own name. */}
            {folders.length > 0 && !(sending && to === NEW) && (
              <Selector
                label="Folder"
                isDisabled={sending}
                options={props.canEdit ? [...folders, { type: "divider" as const }, { value: "+", label: "New folder…" }] : folders}
                value={to === NEW ? "+" : to}
                onChange={(v) => setTo(v === "+" || v === null ? NEW : v)}
                width="100%"
              />
            )}
            {to === NEW && (
              <TextInput
                label={folders.length && !sending ? "Its name" : "Folder"}
                hasSpellCheck={false}
                autoCapitalize="none"
                autoComplete="off"
                isDisabled={sending}
                value={name}
                status={nameTaken && !sending ? { type: "error", message: `Something here is called ${name} already` } : undefined}
                onChange={(v) => setName(v.toLowerCase().replace(/[^a-z0-9_]/g, "_"))}
              />
            )}
          </div>
        )}
        {tooMany ? (
          <Banner status="warning" title={`${filesText(files.length)} are too many for one folder`} description={`A folder holds up to ${filesText(MAX_FILES)}. Add them in parts, to more than one.`} />
        ) : (
        <List density="compact" hasDividers>
          {files.slice(0, LISTED).map((f) => {
            const tooBig = f.file.size > maxBytes ? `Over ${fmtBytes(maxBytes)}` : null;
            const out = !!tooBig || f.check?.status === "same";
            return (
              <ListItem
                key={f.id}
                startContent={<IconFile />}
                label={
                  <Text maxLines={1} color={out ? "secondary" : "primary"}>
                    {f.file.name}
                  </Text>
                }
                description={detail(f)}
                endContent={
                  <>
                    <Said file={f} tooBig={tooBig} onKeep={(keepBoth) => setFiles((all) => all.map((x) => (x.id === f.id ? { ...x, keepBoth } : x)))} />
                    {!sending && files.length > 1 && (
                      <IconButton size="sm" variant="ghost" label={`Leave out ${f.file.name}`} tooltip="Leave it out" icon={<IconClose />} onClick={() => setFiles((all) => all.filter((x) => x.id !== f.id))} />
                    )}
                  </>
                }
              />
            );
          })}
        </List>
        )}
        {left > 0 && !tooMany && (
          <Text type="supporting" color="secondary">
            And {filesText(left)} more
          </Text>
        )}
        {readBy.length > 0 && (going.length > 0 || waiting) && (
          <CheckboxInput label="Run what reads this folder" description={`${readBy.join(", ")}, and what follows from ${readBy.length === 1 ? "it" : "them"}`} value={runs} isDisabled={sending} onChange={setRuns} />
        )}
      </VStack>
    </AppDialog>
  );
}

/**
 * After an upload: what the files are good for, each a step that is one click.
 * It comes back after each with what is left, over the page of what was made,
 * until it is closed or nothing is left. Asking the agent closes it: its answer
 * is in the panel behind.
 */
function NextStepsDialog(props: AddingTo & { folder: string; said: string; steps: NextSteps; onClose: () => void }) {
  const { folder, steps, onClose } = props;
  const [table, setTable] = useState(false);
  // What was made of them so far: the files that are tables now, and whether their text is one.
  const [made, setMade] = useState<{ tables: string[]; text: boolean; said: string | null }>({ tables: [], text: false, said: null });
  const spreadsheets = steps.spreadsheets.filter((f) => !made.tables.includes(f));
  const searchable = steps.documents > 0 && !made.text;
  const fields = steps.documents > 0 && props.canPrompt;
  const offers = spreadsheets.length > 0 || searchable || fields;
  const { scans } = steps;
  const over = made.said !== null && !offers;
  useEffect(() => {
    if (over) onClose();
  }, [over, onClose]);
  const text = useMakeText({ nodes: props.nodes, onOpen: props.onOpen, onMade: () => setMade((m) => ({ ...m, text: true, said: "The files are searchable" })) });
  if (over) return null;
  if (table)
    return (
      <TableDialog
        nodes={props.nodes}
        onOpen={props.onOpen}
        folder={folder}
        files={spreadsheets}
        onMade={(file) => setMade((m) => ({ ...m, tables: [...m.tables, file], said: `${file} is a table` }))}
        onClose={() => setTable(false)}
      />
    );
  const step = (icon: ReactNode, label: string, description: string, onClick: () => void) => <ListItem startContent={icon} label={label} description={<Text type="supporting" color="secondary">{description}</Text>} onClick={onClick} />;
  return (
    <AppDialog
      title={made.said ?? props.said}
      subtitle={made.said ? "What else would you like to do with them?" : offers ? "What would you like to do with them?" : undefined}
      width={520}
      onClose={props.onClose}
      footer={<Button label={offers && !made.said ? "Just keep them" : "Done"} onClick={props.onClose} />}
    >
      <VStack gap={4}>
        {scans.length > 0 && !made.said && (
          <Banner
            status="warning"
            title={scans.length === 1 ? `${scans[0]} has no text to read` : `${filesText(scans.length)} have no text to read`}
            description={`${scans.length === 1 ? "It is" : "They are"} most likely scanned: pictures of pages. You can open ${scans.length === 1 ? "it" : "them"} here, but a search won't find what ${scans.length === 1 ? "it says" : "they say"}.`}
          />
        )}
        {offers && (
          <List hasDividers>
            {spreadsheets.length > 0 &&
              step(<IconTable />, spreadsheets.length === 1 ? `Use ${spreadsheets[0]} as a table` : "Use a spreadsheet as a table", "See its rows, and read it from SQL, views and other nodes", () => setTable(true))}
            {searchable && step(<IconSearch />, "Make them searchable", "A table of their text, a row for each page, with search over it", () => void text.make(folder))}
            {fields &&
              step(<IconSpark />, "Pull out key fields", "The agent reads some and suggests the fields. Their text goes to your model's provider.", () => {
                props.onClose();
                props.onAskAI(fieldsPrompt(folder));
              })}
          </List>
        )}
        {text.busy && <Spinner size="sm" aria-label="Making the table of their text" />}
      </VStack>
    </AppDialog>
  );
}

/** Run a table just made, before its page is opened: opened first, the page says that there is no table yet. */
const startRun = (name: string) => api.run(name).catch((e: unknown) => notifyError(`Couldn't run ${name}`, e));

/** Make a folder's text a table of its own (exuvia/folders.py `make_text`), run it, and show it. */
export function useMakeText(props: Pick<AddingTo, "nodes" | "onOpen"> & { onMade?: () => void }) {
  const [busy, setBusy] = useState(false);
  const { nodes, onOpen, onMade } = props;
  const make = useCallback(
    async (folder: string) => {
      if (busy) return;
      setBusy(true);
      try {
        const { node } = await api.folderText(folder, freeName(`${folder}_text`, nodes.map((n) => n.name)));
        await startRun(node);
        onMade?.();
        onOpen(node);
      } catch (e) {
        notifyError("Couldn't make them searchable", e);
      } finally {
        setBusy(false);
      }
    },
    [busy, nodes, onOpen, onMade],
  );
  return { busy, make };
}

/** A spreadsheet of a folder made a table: which sheet, how it reads, and the node's name. */
export function TableDialog(props: Pick<AddingTo, "nodes" | "onOpen"> & { folder: string; files: string[]; onClose: () => void; /** The file was made a table. */ onMade?: (file: string) => void }) {
  const { folder, files, nodes } = props;
  const taken = useMemo(() => nodes.map((n) => n.name), [nodes]);
  const [file, setFile] = useState(files[0]);
  const [sheet, setSheet] = useState<string | null>(null);
  const [seen, setSeen] = useState<SheetPreview | null>(null);
  const [name, setName] = useState(() => tableName(files[0], taken));
  const [unread, setUnread] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let live = true;
    setSeen((s) => (s && s.sheet !== sheet ? { ...s, rows: [], columns: [] } : s));
    setUnread(null);
    api.sheet(folder, file, sheet).then(
      (s) => live && setSeen(s),
      (e: Error) => live && setUnread(e.message),
    );
    return () => {
      live = false;
    };
  }, [folder, file, sheet]);
  const submit = async () => {
    if (busy || !name) return;
    setBusy(true);
    setErr(null);
    try {
      await api.folderTable(folder, file, sheet ?? seen?.sheet ?? null, name);
    } catch (e) {
      setBusy(false);
      return setErr((e as Error).message);
    }
    await startRun(name);
    props.onMade?.(file);
    props.onClose();
    props.onOpen(name);
  };
  return (
    <AppDialog
      title="Use a spreadsheet as a table"
      subtitle="Each new version of the file becomes the table's new rows"
      width={720}
      onClose={props.onClose}
      onSubmit={submit}
      footer={(formId) => (
        <>
          <Button variant="ghost" label="Cancel" onClick={props.onClose} />
          <Button variant="primary" type="submit" form={formId} label="Make the table" isDisabled={!name || !seen?.columns.length} isLoading={busy} />
        </>
      )}
    >
      <VStack gap={4}>
        {err && <Banner status="error" title="Couldn't make the table" description={err} />}
        {(files.length > 1 || (seen && seen.sheets.length > 1)) && (
          <div {...stylex.props(styles.where)}>
            {files.length > 1 && (
              <Selector
                label="File"
                options={files}
                value={file}
                width="100%"
                onChange={(v) => {
                  if (!v || v === file) return;
                  setFile(v);
                  setSheet(null);
                  setSeen(null);
                  setName(tableName(v, taken));
                }}
              />
            )}
            {seen && seen.sheets.length > 1 && <Selector label="Sheet" options={seen.sheets} value={sheet ?? seen.sheet ?? undefined} width="100%" onChange={(v) => setSheet(v)} />}
          </div>
        )}
        {unread ? (
          <Banner status="warning" title={`${file} can't be read as a table`} description={unread} />
        ) : (
          <VStack gap={1}>
            <div {...stylex.props(styles.rows)}>
              {seen?.columns.length ? (
                <DataTable columns={seen.columns} rows={seen.rows} />
              ) : (
                <div {...stylex.props(styles.center)}>{seen && !seen.columns.length && sheet === seen.sheet ? <Text color="secondary">This sheet is empty</Text> : <Spinner aria-label="Reading the sheet" />}</div>
              )}
            </div>
            {seen && seen.columns.length > 0 && (
              <Text type="supporting" color="secondary">
                {seen.more ? `Its first ${seen.rows.length} rows` : `${seen.rows.length} row${seen.rows.length === 1 ? "" : "s"}`} · {seen.columns.length} column{seen.columns.length === 1 ? "" : "s"}
              </Text>
            )}
          </VStack>
        )}
        <TextInput
          label="Name"
          hasSpellCheck={false}
          autoCapitalize="none"
          autoComplete="off"
          value={name}
          description="What SQL, views and other nodes call it"
          onChange={(v) => setName(v.toLowerCase().replace(/[^a-z0-9_]/g, "_"))}
        />
      </VStack>
    </AppDialog>
  );
}

const styles = stylex.create({
  where: { display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))", gap: spacingVars["--spacing-3"] },
  rows: {
    height: "260px",
    overflow: "auto",
    borderWidth: "1px",
    borderStyle: "solid",
    borderColor: colorVars["--color-border"],
    borderRadius: radiusVars["--radius-element"],
  },
  center: { display: "grid", placeItems: "center", height: "100%" },
  progress: { width: "260px" },
});
