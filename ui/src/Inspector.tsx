import { useCallback, useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from "react";
import * as stylex from "@stylexjs/stylex";
import { unifiedMergeView } from "@codemirror/merge";
import { colorVars, spacingVars, textSizeVars, typographyVars } from "@astryxdesign/core/theme/tokens.stylex";
import { AlertDialog } from "@astryxdesign/core/AlertDialog";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Code } from "@astryxdesign/core/Code";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { IconButton } from "@astryxdesign/core/IconButton";
import { List, ListItem } from "@astryxdesign/core/List";
import { ProgressBar } from "@astryxdesign/core/ProgressBar";
import { Spinner } from "@astryxdesign/core/Spinner";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Tab, TabList } from "@astryxdesign/core/TabList";
import { Text } from "@astryxdesign/core/Text";
import { Tooltip } from "@astryxdesign/core/Tooltip";
import { api, ApiError, type GraphNode, type Post, type RunProgressSnapshot, type RunRow } from "./api";
import { keepNodeDraft, nodeDraft, nodeSaved } from "./nodeDrafts";
import { isSaveConflict, names, savedBy, type PresenceSession, type SaveConflict } from "./presence";
import { useMe } from "./useMe";
import { cronWords } from "./cron";
import { ago, dur, fmtNum, until } from "./util";
import { formatRunProgress, resolveRunProgress } from "./runProgress";
import { IconClock, IconFolder, IconPlay, IconRerun, IconSpark, IconTable, IconTrash, MOD } from "./icons";
import { failed } from "./toast";
import { HistoryBrowser } from "./History";
import { agentAccess, useAccess } from "./Access";
import { declined } from "./runGate";
import { codeGroup, DownloadMenu, outputGroups } from "./Export";
import { nodeExportUrl, saveUrl } from "./download";
import { CodeEditor } from "./ui/CodeEditor";
import { CopyButton } from "./ui/CopyButton";
import { language } from "./lang";
import { chartedPart, DatasetSummary, isTablePart, NodeChart, OutputPicker, useNodePreview, useOutputPart, useTableStats, type OutputPart } from "./NodeOutput";
import { OutputChartPick, OutputRows, useOutputTable } from "./OutputTable";
import { PAGE_ROWS } from "./rowWindow";
import { StateDot, statusOf, statusText } from "./ui/state";
import { CollapseInspector } from "./Overview";

type Tab = "code" | "data" | "runs" | "history";

/** A node's "timeline" events: how many there have been, and the run the last one was for. */
export type Posted = { n: number; run: string | null };

/**
 * The pane of the selected node. From the top: what it is (its name and
 * kind) and what can be done to it (Run, download, delete); its state and
 * what it depends on; then its code, data (with its chart over it), runs and
 * history, a tab each.
 */
export function Inspector(props: {
  node: GraphNode;
  nodes: GraphNode[];
  logs: Record<string, string>;
  /** Live application progress by run_id (`exuvia.progress(...)`). */
  runProgress?: Record<string, RunProgressSnapshot>;
  /** This node's posts kept: each time a run of it posts, which is after the run has finished. */
  posted?: Posted;
  dark: boolean;
  onDeleted: () => void;
  onAskAI: (prompt: string) => void;
  aiEnabled: boolean;
  /** Add a package to the project and re-run this node once it is installed. */
  onInstall: (pkg: string) => Promise<void>;
  /** An install started from this node is under way. */
  installing: boolean;
  /** Changes when the node's file is picked in the side panel: show the Code tab. */
  showCode?: number;
  /** Fold the inspector away, to its rail beside the canvas (or its bar under it, `down`). */
  onCollapse?: () => void;
  down?: boolean;
  /** The others on this node (presence.ts), those editing it first. */
  present?: PresenceSession[];
  /** Whether the Code tab has unsaved edits, for the others to see. */
  onEditing?: (editing: boolean) => void;
  /** Show a folder of files, or a table people fill in, on its own page: what one has in place of Run. */
  onOpenFiles?: (folder: string) => void;
}) {
  const { node, logs, posted, dark, onDeleted, onAskAI, onInstall, installing } = props;
  const runProgress = props.runProgress ?? {};
  // A viewer of a shared project reads the node but changes nothing (sharing.py).
  const { canEdit, canRun, canChat } = useAccess();
  const agent = agentAccess({ canEdit, canRun, canChat }, props.aiEnabled);
  const aiEnabled = agent.edit;
  const [tab, setTab] = useState<Tab>(props.node.files || props.node.editable ? "data" : "code");
  // Edits left unsaved when this node's editor was last closed (nodeDrafts.ts). It is mounted anew for each node.
  const [kept] = useState(() => nodeDraft(node.name));
  const [source, setSource] = useState(kept?.source ?? "");
  const [saved, setSaved] = useState(kept?.saved ?? "");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [confirmRefresh, setConfirmRefresh] = useState(false);
  const panelId = useId();
  const dirty = source !== saved;
  const loadedFor = useRef<string>(kept?.seen ?? "");
  // The file's hash as the editor loaded or last saved it: what a save says it started from.
  const base = useRef<string | undefined>(kept?.base);
  // The text a save in flight is writing: the change it makes is announced before its answer comes back.
  const saving = useRef<string | null>(null);
  // Someone saved the file since: what it is now, until this person picks theirs or keeps their own.
  const [conflict, setConflict] = useState<SaveConflict | null>(kept?.conflict ?? null);
  // The conflict as a diff in the editor: their version against these edits.
  const [compare, setCompare] = useState(false);
  // Who saved the version the editor last reloaded to, when it was someone else ("updated by bob").
  const [updatedBy, setUpdatedBy] = useState<string | null>(null);
  const me = useMe()?.user?.id ?? null;
  const present = props.present ?? [];
  const editors = present.filter((s) => s.editing);
  const { onEditing } = props;
  useEffect(() => {
    onEditing?.(dirty);
  }, [dirty, onEditing]);
  useEffect(() => () => onEditing?.(false), [onEditing]);
  useEffect(() => {
    // Nothing to keep until the code has come: an edit starts from it.
    keepNodeDraft(node.name, dirty && base.current !== undefined ? { source, saved, base: base.current, seen: loadedFor.current, conflict } : null);
  }, [node.name, dirty, source, saved, conflict]);
  useEffect(() => {
    if (props.showCode) setTab("code");
  }, [props.showCode]);

  // Load source on selection, and again when the file changes on disk
  // (agent or external editor) — unless the user has unsaved edits.
  useEffect(() => {
    const key = `${node.name}:${node.code_hash}`;
    if (loadedFor.current === key) return;
    if (loadedFor.current.startsWith(`${node.name}:`) && dirty) {
      // Changed elsewhere under unsaved edits: say so now, rather than at the save.
      // (The hash also moves with a helper the node imports: only a change to its own file counts.)
      loadedFor.current = key;
      api.node(node.name).then(async (r) => {
        // Still what the edit started from (or put back to it), or this tab's own save: no conflict.
        if (r.source_hash === base.current || r.source === saving.current) {
          if (r.source_hash === base.current) setConflict(null);
          return;
        }
        const [rev] = await api.codeRevisions({ node: node.name, limit: 1 }).catch(() => []);
        setConflict({ conflict: true, message: "", source: r.source, source_hash: r.source_hash, revision: rev?.hash === r.source_hash ? rev : null });
      });
      return;
    }
    const reloading = loadedFor.current.startsWith(`${node.name}:`);
    loadedFor.current = key;
    api.node(node.name).then(async (r) => {
      const mine = r.source_hash === base.current;
      base.current = r.source_hash;
      setSource(r.source);
      setSaved(r.source);
      setConflict(null);
      // Changed under a clean editor by someone else: say who, so a change doesn't come in unseen.
      if (reloading && !mine) {
        const [rev] = await api.codeRevisions({ node: node.name, limit: 1 }).catch(() => []);
        setUpdatedBy(savedBy(rev?.hash === r.source_hash ? rev : null));
      }
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [node.name, node.code_hash]);

  useEffect(() => {
    setErr(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [node.name]);

  /** Save the Code tab: false when it wasn't (an error, or someone saved the file since it was loaded). */
  const save = useCallback(async (): Promise<boolean> => {
    if (!dirty || !canEdit) return true;
    setErr(null);
    saving.current = source;
    try {
      const r = await api.save(node.name, source, base.current ?? "");
      base.current = r.source_hash;
      nodeSaved(node.name, source, r.source_hash); // the editor may have been closed while it saved
      setSaved(source);
      setConflict(null);
      setCompare(false);
      setUpdatedBy(null);
      return true;
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && isSaveConflict(e.detail)) setConflict(e.detail);
      else setErr((e as Error).message);
      return false;
    } finally {
      saving.current = null;
    }
  }, [dirty, canEdit, node.name, source]);

  /** Drop these edits for the version someone else saved. */
  const takeTheirs = () => {
    if (!conflict) return;
    base.current = conflict.source_hash ?? "";
    setSource(conflict.source ?? "");
    setSaved(conflict.source ?? "");
    setConflict(null);
    setCompare(false);
  };
  /** Save these edits over the version someone else saved (still refused if it moves again). */
  const keepMine = async () => {
    if (!conflict) return;
    base.current = conflict.source_hash ?? "";
    await save();
  };
  // The merge view reads `original` once: a new conflict or a toggle is a new editor (keyed below).
  const editorExtensions = useMemo(
    () => [
      ...language(node.path),
      ...(compare && conflict ? [unifiedMergeView({ original: conflict.source ?? "", mergeControls: true, collapseUnchanged: { margin: 3, minSize: 6 } })] : []),
    ],
    [node.path, compare, conflict],
  );

  // A node's first run, started here: once it succeeds, show what it made
  // (the Data tab) rather than the code that was already on screen.
  const firstRun = useRef<string | null>(null);
  useEffect(() => {
    if (firstRun.current !== node.name) {
      firstRun.current = null;
      return;
    }
    if (node.state === "fresh") {
      firstRun.current = null;
      setTab("data");
    } else if (node.state === "failed" || node.state === "error") {
      firstRun.current = null; // the error shows with the code
    }
  }, [node.name, node.state]);

  const run = async (fullRefresh = false) => {
    if (!canRun) return;
    if (!node.last_run) firstRun.current = node.name;
    setBusy(true);
    try {
      if (!(await save())) return;
      await api.run(node.name, true, fullRefresh);
    } catch (e) {
      if (!declined(e)) setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const del = async () => {
    setConfirmDelete(false);
    try {
      await api.remove(node.name);
      keepNodeDraft(node.name, null);
      onDeleted();
    } catch (e) {
      setErr((e as Error).message);
    }
  };
  // Nodes that take this one as an input: they fail once it is gone.
  const readers = props.nodes.filter((n) => n.deps.includes(node.name)).map((n) => n.name);

  const running = node.state === "running" || node.state === "queued";
  const problem = node.parse_error || (node.state === "failed" ? node.reason : null);
  // What went wrong with a save, a run or a delete shows on every tab; the node's own error with its code.
  const shownErr = err || (tab === "code" ? problem : null);

  /** The editor's shortcuts, taken before CodeMirror sees the keys (it would add a line on Ctrl+Enter). */
  const onKeys = (e: KeyboardEvent) => {
    if (!(e.ctrlKey || e.metaKey) || (e.key !== "s" && e.key !== "Enter")) return;
    e.preventDefault();
    e.stopPropagation();
    if (e.key === "s") save();
    else if (node.files || node.editable) save();
    else run();
  };

  return (
    <div {...stylex.props(styles.root)}>
      <header {...stylex.props(styles.head)}>
        <div {...stylex.props(styles.titleRow)}>
          <div {...stylex.props(styles.title)}>
            <Heading level={3} maxLines={1}>
              {node.name}
            </Heading>
          </div>
          <span {...stylex.props(styles.fixed)}>
            <Badge label={node.files ? "files" : node.editable ? "table" : node.kind === "python" ? "py" : node.store === "view" ? "sql · view" : "sql"} />
          </span>
          <span {...stylex.props(styles.grow)} />
          <div {...stylex.props(styles.actions)}>
            {canRun && running && node.last_run && (
              <Button label="Stop" onClick={() => api.cancel(node.last_run!.id).catch(failed("Couldn't stop the run"))} />
            )}
            {node.files && props.onOpenFiles && <Button variant="primary" label="Open the files" icon={<IconFolder />} onClick={() => props.onOpenFiles!(node.name)} />}
            {node.editable && props.onOpenFiles && <Button variant="primary" label="Open the table" icon={<IconTable />} onClick={() => props.onOpenFiles!(node.name)} />}
            {canEdit && (node.files || node.editable) && dirty && <Button label="Save" onClick={() => void save()} />}
            {canRun && !node.files && !node.editable && (
              <Button
                variant="primary"
                label={running ? "Running…" : dirty ? "Save & run" : "Run"}
                icon={running || dirty ? undefined : <IconPlay size={11} />}
                isDisabled={busy || running || !!node.parse_error}
                onClick={() => run()}
              />
            )}
            {canRun && node.partition_by && (
              // An icon, so a short name isn't cut to a letter or two beside it in a narrow inspector.
              <IconButton
                variant="ghost"
                label="Full refresh"
                tooltip="Full refresh: rebuild the output from nothing, so what the run returns becomes all of it"
                icon={<IconRerun />}
                isDisabled={busy || running || !!node.parse_error}
                onClick={() => setConfirmRefresh(true)}
              />
            )}
            <DownloadMenu
              title={`Download ${node.name}: its output or its code`}
              groups={[...outputGroups(node, { title: "Output" }), codeGroup({ node: node.name })]}
            />
            {canEdit && (
              <IconButton variant="ghost" label={`Delete node ${node.name}`} tooltip="Delete node" icon={<IconTrash />} onClick={() => setConfirmDelete(true)} />
            )}
            {props.onCollapse && <CollapseInspector onCollapse={props.onCollapse} down={props.down} />}
          </div>
        </div>
        <div {...stylex.props(styles.sub)}>
          <HStack gap={1.5} vAlign="center">
            <StateDot state={node.state} />
            <Text type="supporting" weight="medium" xstyle={statusText[statusOf(node.state)]}>
              {node.state}
            </Text>
            {node.state === "running" && node.progress && (
              <Text type="supporting" color="secondary" hasTabularNumbers>
                · {formatRunProgress(node.progress)}
              </Text>
            )}
            {node.reason && node.state !== "failed" && node.state !== "error" && (
              <Text type="supporting" color="secondary">
                · {node.reason}
              </Text>
            )}
          </HStack>
          {node.partition_by && (
            <Text type="supporting" color="secondary" maxLines={1}>
              partitioned by {node.partition_by}
            </Text>
          )}
          {node.key && node.key.length > 0 && (
            <Text type="supporting" color="secondary" maxLines={1}>
              key {node.key.join(", ")}
              {node.on_duplicate === "last" ? " (last row wins)" : ""}
              {node.merge ? ", runs merge by key" : ""}
            </Text>
          )}
          {node.deps.length > 0 && (
            <Text type="supporting" color="secondary" maxLines={1} xstyle={styles.deps}>
              ← {node.deps.join(", ")}
            </Text>
          )}
          {node.schedule && (
            <HStack gap={1} vAlign="center">
              <IconClock size={12} />
              {cronWords(node.schedule.cron) ? (
                <Tooltip content={`cron ${node.schedule.cron}`}>
                  <Text type="supporting" color="secondary">
                    {cronWords(node.schedule.cron)}
                  </Text>
                </Tooltip>
              ) : (
                <Text type="code" size="sm" color="secondary">
                  {node.schedule.cron}
                </Text>
              )}
              <Text type="supporting" color="secondary">
                {node.schedule.paused ? "(paused)" : node.schedule.next ? `(next ${until(node.schedule.next)})` : ""}
              </Text>
              {canEdit && (
                <Button
                  size="sm"
                  variant="ghost"
                  label={node.schedule.paused ? "Resume" : "Pause"}
                  onClick={() => api.pause(node.name, !node.schedule!.paused).catch(failed("Couldn't change the schedule"))}
                />
              )}
            </HStack>
          )}
          {present.length > 0 && (
            <Text type="supporting" color="secondary" maxLines={1} data-testid="node-presence">
              {editors.length ? `${names(editors, me)} editing` : ""}
              {editors.length && editors.length < present.length ? " · " : ""}
              {editors.length < present.length ? `${names(present.filter((s) => !s.editing), me)} here` : ""}
            </Text>
          )}
          {!node.cascade && (
            <Tooltip content="Does not auto-refresh when upstream changes">
              <Text type="supporting" color="secondary">
                cascade off
              </Text>
            </Tooltip>
          )}
        </div>
        {node.state === "running" && node.progress && node.progress.total != null && node.progress.total > 0 && (
          <ProgressBar
            label={`${node.name} progress`}
            isLabelHidden
            value={Math.min(node.progress.completed, node.progress.total)}
            max={node.progress.total}
          />
        )}
        <TabList value={tab} onChange={(t) => setTab(t as Tab)} role="tablist" aria-label={`${node.name}: code, data, runs and history`} xstyle={styles.tabs}>
          <Tab
            value="code"
            label="Code"
            panelId={panelId}
            endContent={dirty ? <StatusDot variant="accent" label="Unsaved changes" tooltip="Unsaved changes" /> : undefined}
          />
          <Tab value="data" label="Data" panelId={panelId} endContent={node.rows != null ? <Badge label={fmtNum(node.rows)} /> : undefined} />
          <Tab value="runs" label="Runs" panelId={panelId} />
          <Tab value="history" label="History" panelId={panelId} />
        </TabList>
      </header>
      {shownErr && (
        <div {...stylex.props(styles.problem)}>
          <Banner
            status="error"
            title={
              <Text type="code" wordBreak="break-word" xstyle={styles.pre}>
                {shownErr}
              </Text>
            }
            isDismissable={!!err}
            onDismiss={() => setErr(null)}
            dismissLabel="Dismiss the error"
            endContent={
                <HStack gap={1.5} vAlign="center">
                  {!err && canEdit && node.missing_package && (
                    <Button
                      size="sm"
                      label={installing ? "Installing…" : `Install ${node.missing_package.package}`}
                      isDisabled={installing}
                      tooltip={`Add ${node.missing_package.package} to the project's pyproject.toml, install it, and re-run ${node.name}`}
                      onClick={() => onInstall(node.missing_package!.package).catch((e) => setErr((e as Error).message))}
                    />
                  )}
                  {!err && aiEnabled && (
                    <Button
                      size="sm"
                      label="Fix with AI"
                      icon={<IconSpark size={12} />}
                      onClick={() => onAskAI(`Fix \`${node.name}\` — it's failing. Read the error, fix the code, and re-run it.`)}
                    />
                  )}
                  <CopyButton text={shownErr} label="Copy error" />
                </HStack>
            }
          />
        </div>
      )}
      <div id={panelId} role="tabpanel" {...stylex.props(styles.body)}>
        {tab === "code" && (
          <div {...stylex.props(styles.fill)} onKeyDownCapture={onKeys}>
            {canEdit && conflict && (
              <div {...stylex.props(styles.problem)} data-testid="save-conflict">
                <Banner
                  status="warning"
                  title={`${savedBy(conflict.revision)} saved ${node.name} while you were editing it`}
                  description={
                    compare
                      ? "Their lines show in red, yours in green: Reject a change to take theirs there, Accept to keep yours, then Keep mine to save the result."
                      : "Your edits are not saved. Take their version, or save yours over it."
                  }
                  collapsible={false}
                  endContent={
                    <HStack gap={1.5}>
                      <Button size="sm" variant="ghost" label={compare ? "Hide changes" : "Compare"} onClick={() => setCompare((c) => !c)} />
                      <Button size="sm" label="Load theirs" tooltip="Drop your edits for the version they saved" onClick={takeTheirs} />
                      <Button size="sm" label="Keep mine" tooltip="Save your version over theirs (theirs stays in History)" onClick={() => void keepMine()} />
                    </HStack>
                  }
                />
              </div>
            )}
            {canEdit && !conflict && editors.length > 0 && (
              <div {...stylex.props(styles.problem)} data-testid="co-editing">
                <Banner
                  status="info"
                  title={`${names(editors, me)} ${editors.length === 1 ? "is" : "are"} also editing ${node.name}`}
                  description="Whoever saves second is asked which version to keep."
                  collapsible={false}
                />
              </div>
            )}
            <CodeEditor
              key={compare && conflict ? `compare:${conflict.source_hash}` : "edit"}
              value={source}
              onChange={setSource}
              editable={canEdit}
              readOnly={!canEdit}
              dark={dark}
              extensions={editorExtensions}
            />
            <div {...stylex.props(styles.foot)}>
              <Text type="code" size="sm" color="secondary" maxLines={1} xstyle={styles.footText}>
                {node.path}
              </Text>
              {canEdit ? (
                <>
                  <Text type="supporting" color="secondary" maxLines={1} xstyle={styles.footHint}>
                    {dirty ? `unsaved · ${MOD}S save · ${MOD}Enter run` : updatedBy ? `${updatedBy} saved a new version` : "saved"}
                  </Text>
                  {dirty && !conflict && (
                    <Button
                      size="sm"
                      variant="ghost"
                      label="Discard"
                      tooltip="Throw away the unsaved edits to this node"
                      isDisabled={busy}
                      onClick={() => setSource(saved)}
                      xstyle={styles.footButton}
                    />
                  )}
                  <Button size="sm" label="Save" isDisabled={!dirty} onClick={save} xstyle={styles.footButton} />
                </>
              ) : (
                <Text type="supporting" color="secondary">
                  read-only
                </Text>
              )}
            </div>
          </div>
        )}
        {tab === "data" && <DataTab node={node} dark={dark} canPrompt={agent.filter} />}
        {tab === "runs" && <RunsTab node={node} logs={logs} runProgress={runProgress} posted={posted} />}
        {tab === "history" && (
          <HistoryBrowser
            filter={{ node: node.name }}
            tick={node.code_hash}
            dark={dark}
            layout="stack"
            restoreNote={() => (dirty ? "Your unsaved edits in the Code tab will be replaced." : null)}
            onRestored={() => {
              // Show the restored code even over unsaved edits.
              loadedFor.current = "";
              api.node(node.name).then((r) => {
                base.current = r.source_hash;
                setSource(r.source);
                setSaved(r.source);
                setConflict(null);
              });
            }}
          />
        )}
      </div>
      <AlertDialog
        isOpen={confirmDelete}
        onOpenChange={setConfirmDelete}
        title={`Delete ${node.name}?`}
        description={
          `This removes ${node.path} from the project. Its code stays in the project's history, so the node can be restored.` +
          (readers.length > 0
            ? ` ${readers.length === 1 ? "One node reads" : `${readers.length} nodes read`} it and will fail without it: ${readers.join(", ")}.`
            : "")
        }
        actionLabel="Delete node"
        onAction={del}
      />
      <AlertDialog
        isOpen={confirmRefresh}
        onOpenChange={setConfirmRefresh}
        title={`Rebuild ${node.name} from nothing?`}
        description={
          `The run starts from an empty output: exuvia.partitions() is empty, and every ${node.partition_by} the run ` +
          "doesn't return is dropped from the output. Earlier runs' outputs stay readable in its history."
        }
        actionLabel="Full refresh"
        onAction={() => {
          setConfirmRefresh(false);
          run(true);
        }}
      />
    </div>
  );
}

/**
 * A node's output: every row of a table under its chart when it has one,
 * asked for as OutputTable.tsx lets them be (filtered, sorted, picked on the
 * chart, queried); or its JSON.
 */
export function DataTab({ node, dark, canPrompt, output }: { node: GraphNode; dark: boolean; canPrompt: boolean; output?: OutputPart }) {
  // A node with several outputs shows one at a time: the one picked here, or where `output` is picked.
  const own = useOutputPart(node);
  const { parts, shown, pick } = output ?? own;
  // The chart, over the rows, when the output shown is the one it charts;
  // what is selected on it is what the table shows.
  const hasChart = !!node.chart && !!node.artifact_id && shown === chartedPart(node);
  const multi = node.output_kind === "multi";
  const { preview: p, failed: readFailed } = useNodePreview(node, PAGE_ROWS, shown);
  const isTable = p?.kind === "table";
  // What the output's Parquet footers say: no row is read for it.
  const stats = useTableStats(node, shown, isTable);
  const t = useOutputTable(node, shown, p, { canPrompt, isTable });
  const picker = (shown !== null || (isTable && stats)) && (
    <div {...stylex.props(styles.strip)}>
      {parts.length > 1 && shown !== null && <OutputPicker node={node} parts={parts} shown={shown} onPick={pick} />}
      {shown !== null &&
        (isTablePart(node, shown) ? (
          <Text type="supporting" color="secondary">
            SQL: <Code size="inherit">{`${node.name}.${shown}`}</Code>
          </Text>
        ) : (
          <Text type="supporting" color="secondary">
            JSON (not in SQL)
          </Text>
        ))}
      {isTable && stats && <DatasetSummary stats={stats} />}
    </div>
  );
  // A node with several outputs: all of them at once, as stored.
  const zipAll = multi
    ? [{ items: [{ key: "zip", label: "All outputs (.zip)", hint: "every output as it is stored", onPick: () => saveUrl(nodeExportUrl(node.name, "zip")) }] }]
    : [];
  // Written out once per value, not on every render: a JSON output can be large.
  const json = useMemo(() => (p && p.kind !== "table" && p.kind ? JSON.stringify(p.value, null, 2) : ""), [p]);
  if (!p)
    return (
      <div {...stylex.props(styles.fill)}>
        {picker}
        <div {...stylex.props(styles.center)}>
          {readFailed ? (
            <EmptyState isCompact title="Couldn't read the output" description="Run the node again, or reload the page." />
          ) : (
            <Spinner aria-label="Loading…" />
          )}
        </div>
      </div>
    );
  if (!p.kind)
    return (
      <div {...stylex.props(styles.center)}>
        <EmptyState isCompact title="No output yet" description="Run the node." />
      </div>
    );
  if (p.kind === "table" && p.columns && p.rows)
    return (
      <div {...stylex.props(styles.fill, styles.tableFill)}>
        {picker}
        {node.store === "view" && (
          <Banner
            status="info"
            title="View node — full output not stored"
            description="Showing a 200-row preview sample. Downstream nodes query the source live with filter and column pushdown."
          />
        )}
        {hasChart && (
          <div {...stylex.props(styles.chart)}>
            <NodeChart node={node} dark={dark} height={200} canPrompt={canPrompt} onSelect={t.onSelect} reset={t.cleared} where={t.chartWhere} />
            <OutputChartPick t={t} />
          </div>
        )}
        <OutputRows t={t} dark={dark} stats={stats} />
      </div>
    );
  return (
    <div {...stylex.props(styles.fill)}>
      {picker}
      <pre {...stylex.props(styles.scroll, styles.mono, styles.json)}>{json}</pre>
      <div {...stylex.props(styles.foot)}>
        <Text type="supporting" color="secondary" maxLines={1} xstyle={styles.footText}>
          JSON · {ago(node.finished_at)}
        </Text>
        <div {...stylex.props(styles.footEnd)}>
          <DownloadMenu
            small
            up
            label="Download"
            title={`Download ${shown ? `${node.name}.${shown}` : node.name}`}
            groups={[
              {
                items: [{ key: "json", label: "JSON", hint: ".json: the value as it was returned", onPick: () => saveUrl(nodeExportUrl(node.name, "json", { part: shown })) }],
              },
              ...zipAll,
            ]}
          />
        </div>
      </div>
    </div>
  );
}

/** A run's posts in one line: the first's opening words, how many more, and whether it shows a view. */
function postedText(posts: Post[]): string {
  const first = posts[0].markdown.replace(/[*_`#>[\]]/g, "").split("\n").find((l) => l.trim()) ?? "";
  const more = posts.length > 1 ? ` and ${posts.length - 1} more` : "";
  const view = posts.some((p) => p.view) ? ", with a view" : "";
  const hidden = posts[0].by_hand ? " (by hand: hidden from the timeline unless asked for)" : "";
  return `Posted “${first.trim().slice(0, 80)}”${more}${view}${hidden}`;
}

function RunsTab({
  node,
  logs,
  runProgress,
  posted,
}: {
  node: GraphNode;
  logs: Record<string, string>;
  runProgress: Record<string, RunProgressSnapshot>;
  posted?: Posted;
}) {
  const [runs, setRuns] = useState<RunRow[]>([]);
  const [sel, setSel] = useState<string | null>(null);
  const [detail, setDetail] = useState<RunRow | null>(null);
  const tick = `${node.last_run?.id}:${node.last_run?.status}`;
  useEffect(() => {
    api.runs(node.name).then((r) => {
      setRuns(r);
      setSel((s) => (s && r.some((x) => x.id === s) ? s : r[0]?.id ?? null));
    });
  }, [node.name, tick]);
  // What each run posted to the timeline (exuvia.post), by hand or not. A run's posts are kept after it
  // has finished, with a line in its log, so they are read again when that happens (`posted`: a post of
  // this node, not of another), not only when the run ends: the node's own "posted" doesn't move for a
  // post of a run by hand.
  const [posts, setPosts] = useState<Map<string, Post[]>>(new Map());
  useEffect(() => {
    let live = true;
    api.timeline({ nodes: [node.name], byHand: true, limit: 100 }).then(
      (p) => {
        if (!live) return;
        const m = new Map<string, Post[]>();
        for (const x of p.posts) m.set(x.run_id, [...(m.get(x.run_id) ?? []), x]);
        setPosts(m);
      },
      () => {},
    );
    return () => {
      live = false;
    };
  }, [node.name, tick, posted?.n]);
  // The picked run's detail, read again only when that run changed: its status, or a post of its own kept.
  const selStatus = runs.find((r) => r.id === sel)?.status;
  const selPosted = posted && posted.run === sel ? posted.n : 0;
  useEffect(() => {
    if (sel) api.runDetail(sel).then(setDetail);
    else setDetail(null);
  }, [sel, selStatus, selPosted]);
  if (!runs.length)
    return (
      <div {...stylex.props(styles.center)}>
        <EmptyState isCompact title="No runs yet" />
      </div>
    );
  const live = sel ? logs[sel] : undefined;
  const isLive = detail && (detail.status === "running" || detail.status === "queued");
  const log = isLive ? live : detail?.log;
  const detailProgress = detail ? resolveRunProgress(detail, runProgress) : null;
  return (
    <div {...stylex.props(styles.fill)}>
      {/* The runs keep to the top of the pane, so the picked run's log is always in view under them. */}
      <div {...stylex.props(styles.runs)}>
        <List density="compact" hasDividers>
          {runs.map((r) => {
            const rp = resolveRunProgress(r, runProgress);
            return (
            <ListItem
              key={r.id}
              isSelected={r.id === sel}
              onClick={() => setSel(r.id)}
              startContent={<StateDot state={r.status} />}
              label={
                <Text maxLines={1}>
                  <Text weight="medium">{r.status}</Text>{" "}
                  <Text color="secondary">
                    · {r.trigger}
                    {r.started_by ? ` · ${r.started_by}` : ""}
                    {r.authorized_by ? ` · as ${r.authorized_by}` : ""}
                    {r.boundary?.startsWith("pool:") ? ` · pool ${r.boundary.slice(5)}` : ""}
                    {!r.error && r.rows != null ? ` · ${fmtNum(r.rows)} rows` : ""}
                  </Text>
                </Text>
              }
              description={
                r.error ? (
                  <Text type="supporting" maxLines={1} xstyle={statusText.error}>
                    {r.error}
                  </Text>
                ) : rp ? (
                  <Text type="supporting" color="secondary" hasTabularNumbers maxLines={1}>
                    {formatRunProgress(rp)}
                  </Text>
                ) : posts.get(r.id) ? (
                  <Text type="supporting" color="accent" maxLines={1}>
                    {postedText(posts.get(r.id)!)}
                  </Text>
                ) : undefined
              }
              endContent={
                <Text type="supporting" color="secondary" hasTabularNumbers textWrap="nowrap">
                  {[dur(r.started_at, r.finished_at), ago(r.queued_at)].filter(Boolean).join(" · ")}
                </Text>
              }
            />
            );
          })}
        </List>
      </div>
      {detail && (
        <>
          <div {...stylex.props(styles.strip, styles.logHead)}>
            <Heading level={5} accessibilityLevel={4}>
              Log
            </Heading>
            {isLive && detailProgress && (
              <Text type="supporting" color="secondary" hasTabularNumbers maxLines={1}>
                · {formatRunProgress(detailProgress)}
              </Text>
            )}
            <span {...stylex.props(styles.grow)} />
            {log && <CopyButton text={log} label="Copy log" />}
            {detail.status === "success" && detail.artifact_id && node.output_kind && node.output_kind !== "none" && (
              <DownloadMenu
                small
                label="Output of this run"
                title="Download the output this run made"
                groups={outputGroups(node, { runId: detail.id, rows: detail.rows ?? null })}
              />
            )}
          </div>
          <pre {...stylex.props(styles.scroll, styles.mono, styles.log)}>
            {log || (isLive ? "waiting for output…" : "(no output)")}
          </pre>
        </>
      )}
    </div>
  );
}

const rule = {
  borderBottomWidth: "1px",
  borderBottomStyle: "solid",
  borderBottomColor: colorVars["--color-border"],
} as const;

const styles = stylex.create({
  // The pane is App's (its ground and its edge); this fills it.
  root: { display: "flex", flexDirection: "column", flexGrow: 1, minWidth: 0, minHeight: 0 },
  // The tabs sit on the head's bottom edge, so the head has no padding there.
  head: {
    display: "flex",
    flexDirection: "column",
    gap: spacingVars["--spacing-1"],
    flexShrink: 0,
    paddingBlockStart: spacingVars["--spacing-3"],
    paddingInline: spacingVars["--spacing-4"],
    ...rule,
  },
  titleRow: { display: "flex", alignItems: "center", gap: spacingVars["--spacing-2"], minWidth: 0 },
  // The name gives way, and is cut short, before the controls do.
  title: { flexShrink: 1, minWidth: 0 },
  fixed: { display: "inline-flex", flexShrink: 0 },
  actions: { display: "flex", alignItems: "center", gap: spacingVars["--spacing-1"], flexShrink: 0 },
  grow: { flexGrow: 1 },
  sub: {
    display: "flex",
    flexWrap: "wrap",
    alignItems: "center",
    columnGap: spacingVars["--spacing-3"],
    rowGap: spacingVars["--spacing-0-5"],
    minHeight: "24px",
    color: colorVars["--color-text-secondary"],
  },
  deps: { minWidth: 0 },
  // A tab's label, not its padding, starts on the title's line.
  tabs: { marginBlockStart: spacingVars["--spacing-1"], marginInlineStart: `calc(${spacingVars["--spacing-3"]} * -1)`, minWidth: 0 },
  // An error keeps to its share of the pane: a long traceback scrolls.
  problem: {
    flexShrink: 0,
    maxHeight: "40%",
    overflow: "auto",
    paddingBlockStart: spacingVars["--spacing-3"],
    paddingInline: spacingVars["--spacing-4"],
  },
  pre: { whiteSpace: "pre-wrap" },
  body: { position: "relative", display: "flex", flexDirection: "column", flexGrow: 1, minHeight: 0, overflow: "auto" },
  // A tab that lays itself out: what scrolls in it, and a bar that stays put under it.
  fill: { display: "flex", flexDirection: "column", flexGrow: 1, minWidth: 0, minHeight: 0 },
  // The Data tab of a table: where its chart leaves the rows too little room, all of it scrolls.
  tableFill: { overflowY: "auto" },
  scroll: { flexGrow: 1, minWidth: 0, minHeight: 0, overflow: "auto" },
  center: { display: "grid", placeItems: "center", flexGrow: 1, padding: spacingVars["--spacing-6"] },
  // The bar under a tab's content: what is shown, and what can be done with it.
  foot: {
    display: "flex",
    alignItems: "center",
    gap: spacingVars["--spacing-2"],
    flexShrink: 0,
    minHeight: "36px",
    paddingBlock: spacingVars["--spacing-1"],
    paddingInline: spacingVars["--spacing-4"],
    borderTopWidth: "1px",
    borderTopStyle: "solid",
    borderTopColor: colorVars["--color-border"],
  },
  footText: { flexGrow: 1, minWidth: 0 },
  // The shortcut hint gives way after the path; the Save button never does.
  footHint: { flexShrink: 1, minWidth: 0 },
  footButton: { flexShrink: 0 },
  // What can be done, at the bar's end: it keeps its width, and the text gives way.
  footEnd: { display: "flex", flexShrink: 0 },
  // A bar over a tab's content: which output, which run.
  strip: {
    display: "flex",
    flexWrap: "wrap",
    alignItems: "center",
    gap: spacingVars["--spacing-2"],
    flexShrink: 0,
    paddingBlock: spacingVars["--spacing-2"],
    paddingInline: spacingVars["--spacing-4"],
    ...rule,
  },
  mono: {
    margin: 0,
    fontFamily: typographyVars["--font-family-code"],
    fontSize: textSizeVars["--font-size-sm"],
    lineHeight: 1.5,
    whiteSpace: "pre-wrap",
    overflowWrap: "anywhere",
  },
  json: { paddingBlock: spacingVars["--spacing-3"], paddingInline: spacingVars["--spacing-4"] },
  log: {
    paddingBlock: spacingVars["--spacing-3"],
    paddingInline: spacingVars["--spacing-4"],
    backgroundColor: "var(--exuvia-code-background)",
  },
  // The Data tab's chart, over its rows: as tall as it draws, the rows scroll under it.
  chart: {
    display: "flex",
    flexDirection: "column",
    gap: spacingVars["--spacing-3"],
    flexShrink: 0,
    paddingBlock: spacingVars["--spacing-3"],
    paddingInline: spacingVars["--spacing-4"],
    ...rule,
  },
  // A row's own padding and this one put its dot on the title's line.
  runs: { flexShrink: 0, maxHeight: "45%", overflow: "auto", paddingInline: spacingVars["--spacing-2"], ...rule },
  logHead: { minHeight: "36px", paddingBlock: spacingVars["--spacing-1"] },
});
