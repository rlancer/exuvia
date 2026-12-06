import { useEffect, useRef, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars, sizeVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { IconButton } from "@astryxdesign/core/IconButton";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Tab, TabList } from "@astryxdesign/core/TabList";
import { Text } from "@astryxdesign/core/Text";
import { Token } from "@astryxdesign/core/Token";
import { ApiError, api, type HelperFile, type Project } from "./api";
import { HistoryBrowser } from "./History";
import { language } from "./lang";
import { IconClose, IconFile, MOD } from "./icons";
import { useAccess } from "./Access";
import { CodeEditor } from "./ui/CodeEditor";
import { StateDot } from "./ui/state";
import { isSaveConflict, savedBy, type SaveConflict } from "./presence";
import { helperBases, helperDrafts } from "./Files";

// A helper open in the main area, with its editor: fetched when one is first opened.

/**
 * A shared helper (lib/**.py) open in the main area: the nodes that import it,
 * its text in an editor and its saved versions. Helpers have no other home in
 * the workbench, unlike node and view files.
 */
export function HelperEditor(props: {
  path: string;
  project: Project;
  dark: boolean;
  onClose: () => void;
  onOpenNode: (name: string) => void;
}) {
  const { path, project } = props;
  const { canEdit } = useAccess();
  const [file, setFile] = useState<(HelperFile & { source: string }) | null>(null);
  const [draft, setDraftState] = useState<string | undefined>(helperDrafts[path]);
  // The hash of the file as last read; a draft started now starts from it.
  const loaded = useRef<string | undefined>(undefined);
  const [conflict, setConflict] = useState<SaveConflict | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [warn, setWarn] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [tab, setTab] = useState<"code" | "history">("code");
  const setDraft = (text: string | null) => {
    if (text === null) {
      delete helperDrafts[path];
      delete helperBases[path];
      setConflict(null);
    } else {
      if (helperDrafts[path] === undefined && loaded.current !== undefined) helperBases[path] = loaded.current;
      helperDrafts[path] = text;
    }
    setDraftState(text ?? undefined);
  };

  // Unsaved edits: ask before the page goes away.
  useEffect(() => {
    if (draft === undefined) return;
    const stop = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", stop);
    return () => window.removeEventListener("beforeunload", stop);
  }, [draft]);

  // Another file: nothing read of it yet.
  useEffect(() => {
    loaded.current = undefined;
    setConflict(null);
  }, [path]);

  // A helper has no hash in the graph: read it again on every graph change (a save here, the agent, an editor on disk).
  useEffect(() => {
    let live = true;
    api.helper(path).then(
      (f) => live && ((loaded.current = f.source_hash), setFile(f), setErr(null)),
      (e: Error) => live && setErr(e.message),
    );
    return () => {
      live = false;
    };
  }, [path, project]);

  // An edit that now matches the saved file is no longer unsaved.
  useEffect(() => {
    if (file && draft === file.source) setDraft(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [file]);

  const saved = file?.source ?? null;
  const text = draft ?? saved ?? "";
  const dirty = draft !== undefined;

  const save = async () => {
    if (!canEdit) return;
    if (!dirty || busy) return;
    setBusy(true);
    setErr(null);
    setWarn(null);
    try {
      const r = await api.saveHelper(path, draft, helperBases[path]);
      loaded.current = r.source_hash;
      setWarn(r.parse_error);
      setFile((f) => (f ? { ...f, source: draft, used_by: r.used_by } : f));
      setDraft(null);
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && isSaveConflict(e.detail)) setConflict(e.detail);
      else setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  /** Drop the draft for the version someone else saved. */
  const takeTheirs = () => {
    if (!conflict) return;
    loaded.current = conflict.source_hash ?? "";
    setFile((f) => (f ? { ...f, source: conflict.source ?? "" } : f));
    setDraft(null);
  };
  /** Save the draft over the version someone else saved (still refused if it moves again). */
  const keepMine = () => {
    if (!conflict) return;
    helperBases[path] = conflict.source_hash ?? "";
    setConflict(null);
    void save();
  };

  const state = (name: string) => project.nodes.find((n) => n.name === name)?.state;
  return (
    <div {...stylex.props(styles.helper)}>
      {/* The file and what is done to it as a whole; under it who imports it, then its two faces. */}
      <div {...stylex.props(styles.head)}>
        <div {...stylex.props(styles.titleRow)}>
          <span {...stylex.props(styles.sign)}>
            <IconFile />
          </span>
          <Heading level={4} accessibilityLevel={2} maxLines={1} xstyle={styles.title}>
            {path}
          </Heading>
          <Text type="supporting" color="secondary" xstyle={styles.kind}>
            helper
          </Text>
          <span {...stylex.props(styles.grow)} />
          {dirty && (
            <Button size="sm" variant="ghost" label="Discard" tooltip="Throw away the unsaved edits to this file" isDisabled={busy} onClick={() => setDraft(null)} />
          )}
          {canEdit && (
            <Button
              size="sm"
              variant={dirty ? "primary" : "secondary"}
              label="Save"
              tooltip={dirty ? `Save this file (${MOD}S)` : "Nothing to save"}
              isDisabled={!dirty}
              isLoading={busy}
              onClick={save}
            />
          )}
          <IconButton size="sm" variant="ghost" label="Close the helper" tooltip="Close and go back to the graph" icon={<IconClose />} onClick={props.onClose} />
        </div>
        <div {...stylex.props(styles.usedRow)}>
          {file?.used_by.length ? (
            <>
              <Text type="supporting" color="secondary">
                Used by
              </Text>
              {file.used_by.map((d) => (
                <Token
                  key={d}
                  size="sm"
                  label={d}
                  icon={<StateDot state={state(d) ?? "error"} />}
                  description={`Open ${d} on the graph`}
                  isDisabled={!state(d)}
                  onClick={() => props.onOpenNode(d)}
                />
              ))}
            </>
          ) : (
            <Text type="supporting" color="secondary">
              {file ? "No node imports it" : "…"}
            </Text>
          )}
        </div>
        <TabList value={tab} onChange={(t) => setTab(t as "code" | "history")} aria-label={`${path}: its code and its history`}>
          <Tab value="code" label="Code" endContent={dirty ? <StatusDot variant="accent" label="Unsaved changes" /> : undefined} />
          <Tab value="history" label="History" />
        </TabList>
      </div>
      {tab === "code" ? (
        <div
          {...stylex.props(styles.code)}
          onKeyDown={(e) => {
            if ((e.ctrlKey || e.metaKey) && e.key === "s") {
              e.preventDefault();
              save();
            }
          }}
        >
          {err && <Banner status="error" container="section" title={err} />}
          {canEdit && conflict && (
            <Banner
              status="warning"
              container="section"
              title={`${savedBy(conflict.revision)} saved ${path} while you were editing it`}
              description="Your edits are not saved. Take their version, or save yours over it."
              collapsible={false}
              endContent={
                <HStack gap={1.5}>
                  <Button size="sm" label="Load theirs" tooltip="Drop your edits for the version they saved" onClick={takeTheirs} />
                  <Button size="sm" label="Keep mine" tooltip="Save your version over theirs (theirs stays in History)" onClick={keepMine} />
                </HStack>
              }
            />
          )}
          {warn && <Banner status="warning" container="section" title={`Saved, but ${warn}`} />}
          {saved === null && !err ? (
            <div {...stylex.props(styles.placeholder)}>
              <Text color="secondary">Loading…</Text>
            </div>
          ) : (
            <CodeEditor
              value={text}
              onChange={(t) => setDraft(t === saved ? null : t)}
              editable={canEdit}
              readOnly={!canEdit}
              dark={props.dark}
              extensions={language(path)}
            />
          )}
          <div {...stylex.props(styles.status)}>
            <Text type="supporting" color="secondary" hasTabularNumbers>
              {text.split("\n").length} lines
            </Text>
            <span {...stylex.props(styles.grow)} />
            <Text type="supporting" color="secondary">
              {!canEdit ? "read-only" : dirty ? `unsaved · ${MOD}S save` : "saved"}
            </Text>
          </div>
        </div>
      ) : (
        <HistoryBrowser filter={{}} tick={project} dark={props.dark} layout="side" path={path} />
      )}
    </div>
  );
}

// A level of the tree is one step in, `--spacing-4`: a folder's files start under its icon.

const styles = stylex.create({
  grow: { flexGrow: 1, minWidth: 0 },
  // A file's or a folder's sign: an icon, or the state's dot of a node or a view.
  sign: {
    display: "inline-flex",
    alignItems: "center",
    justifyContent: "center",
    flexShrink: 0,
    width: spacingVars["--spacing-4"],
    color: colorVars["--color-icon-secondary"],
  },
  // A helper in the main area: its head, then the editor or the history filling the rest.
  helper: { display: "flex", flexDirection: "column", flexGrow: 1, minWidth: 0, minHeight: 0 },
  head: {
    display: "flex",
    flexDirection: "column",
    gap: spacingVars["--spacing-1"],
    flexShrink: 0,
    paddingTop: spacingVars["--spacing-2"],
    paddingInline: spacingVars["--spacing-4"],
    borderBottomWidth: "1px",
    borderBottomStyle: "solid",
    borderBottomColor: colorVars["--color-border"],
  },
  titleRow: { display: "flex", alignItems: "center", gap: spacingVars["--spacing-2"], minWidth: 0 },
  title: { minWidth: 0 },
  kind: { flexShrink: 0 },
  usedRow: {
    display: "flex",
    flexWrap: "wrap",
    alignItems: "center",
    gap: spacingVars["--spacing-1-5"],
    minHeight: sizeVars["--size-element-sm"],
  },
  code: { display: "flex", flexDirection: "column", flexGrow: 1, minWidth: 0, minHeight: 0 },
  placeholder: { display: "grid", placeItems: "center", flexGrow: 1, minHeight: 0, padding: spacingVars["--spacing-6"] },
  status: {
    display: "flex",
    alignItems: "center",
    gap: spacingVars["--spacing-2"],
    flexShrink: 0,
    paddingBlock: spacingVars["--spacing-1"],
    paddingInline: spacingVars["--spacing-4"],
    borderTopWidth: "1px",
    borderTopStyle: "solid",
    borderTopColor: colorVars["--color-border"],
  },
});
