import { useEffect, useMemo, useRef, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { AlertDialog } from "@astryxdesign/core/AlertDialog";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { List, ListItem } from "@astryxdesign/core/List";
import { IconButton } from "@astryxdesign/core/IconButton";
import { Link } from "@astryxdesign/core/Link";
import type { MarkdownComponents } from "@astryxdesign/core/Markdown";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Tab, TabList } from "@astryxdesign/core/TabList";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { Tooltip } from "@astryxdesign/core/Tooltip";
import { ApiError, api, type Project, type ProjectDoc } from "./api";
import { useAccess } from "./Access";
import { docLinkOf, docNameOf, docPathOf, withDocLinks, type DocLink } from "./docLinks";
import { HistoryBrowser } from "./History";
import { IconClose, IconDoc, IconPlus, IconTrash, MOD } from "./icons";
import { useMediaQuery } from "@astryxdesign/core/hooks";
import { AppDialog } from "./ui/AppDialog";
import { CodeEditor } from "./ui/CodeEditor";
import { Markdown } from "./ui/Markdown";
import { isSaveConflict, savedBy, type SaveConflict } from "./presence";

// Unsaved edits, kept when the page closes or another document opens.
const docDrafts: Record<string, string> = {};
// The hash of the version each draft started from (`""`: a document that was not there): its save's `base`.
const docBases: Record<string, string> = {};

/** Where a document's `[[kind:target]]` link goes in the workbench. */
export interface DocLinkHandlers {
  onOpenNode: (name: string) => void;
  onOpenView: (name: string) => void;
  onOpenDoc: (path: string) => void;
}

/** The documents as read for one snapshot of the project: the app bar, Files, the notebook and the timeline ask for them at once. */
const docsOf = new WeakMap<Project, Promise<ProjectDoc[]>>();

function readDocs(project: Project | null): Promise<ProjectDoc[]> {
  const kept = project && docsOf.get(project);
  if (kept) return kept;
  const read = api.docs().then(
    (r) => r.docs,
    () => [],
  );
  if (project) docsOf.set(project, read);
  return read;
}

/** The project's documents, read again whenever the project changes (a save here, the agent, an editor on disk), once for every user of that snapshot. */
export function useDocs(project: Project | null): ProjectDoc[] | null {
  const [docs, setDocs] = useState<ProjectDoc[] | null>(null);
  useEffect(() => {
    let live = true;
    readDocs(project).then((d) => live && setDocs(d));
    return () => {
      live = false;
    };
  }, [project]);
  return docs;
}

/**
 * A project document rendered: exuvia's Markdown (maths typeset, images not
 * fetched) with each `[[node:…]]`, `[[view:…]]` and `[[doc:…]]` a link that
 * opens what it names. One that names nothing reads as plain text, and says
 * so on hover.
 */
export function DocMarkdown(props: {
  text: string;
  project: Project;
  docs: ProjectDoc[] | null;
  headingLevelStart?: 1 | 2 | 3 | 4 | 5 | 6;
} & DocLinkHandlers) {
  const { project, docs, onOpenNode, onOpenView, onOpenDoc } = props;
  const text = useMemo(() => withDocLinks(props.text), [props.text]);
  const link = useMemo<NonNullable<MarkdownComponents["link"]>>(() => {
    const nodes = new Set(project.nodes.map((n) => n.name));
    const views = new Set((project.views ?? []).map((v) => v.name));
    const paths = docs ? new Set(docs.map((d) => d.path)) : null;
    const where = (l: DocLink): { ok: boolean; open: () => void; what: string } => {
      if (l.kind === "node") return { ok: nodes.has(l.target), open: () => onOpenNode(l.target), what: `node ${l.target}` };
      if (l.kind === "view") return { ok: views.has(l.target), open: () => onOpenView(l.target), what: `view ${l.target}` };
      const path = docPathOf(l.target);
      // Until the list has loaded, a document link is taken at its word.
      return { ok: !!path && (paths === null || paths.has(path)), open: () => path && onOpenDoc(path), what: `document ${l.target}` };
    };
    return function DocLinkOut({ href, children }) {
      const l = docLinkOf(href);
      if (!l)
        return (
          <Link href={href} isExternalLink={/^https?:\/\//i.test(href)}>
            {children}
          </Link>
        );
      const to = where(l);
      if (!to.ok)
        return (
          <Tooltip content={`No ${to.what} in this project`}>
            <Text type="inherit" color="secondary">
              {children}
            </Text>
          </Tooltip>
        );
      return (
        <Link
          href={href}
          tooltip={`Open the ${to.what}`}
          onClick={(e) => {
            e.preventDefault();
            to.open();
          }}
        >
          {children}
        </Link>
      );
    };
  }, [project, docs, onOpenNode, onOpenView, onOpenDoc]);
  return (
    <Markdown headingLevelStart={props.headingLevelStart ?? 1} contentWidth="75ch" components={{ link }}>
      {text}
    </Markdown>
  );
}

type DocTab = "read" | "edit" | "history";

/**
 * A project document open in the main area (`#files/docs/plan.md`): Read
 * renders it, Edit is its Markdown in an editor, History its saved versions.
 * A document that is not there yet opens on Edit with a title in it, and
 * the first Save creates it.
 */
export function DocPage(props: {
  path: string;
  project: Project;
  dark: boolean;
  /** Where the page has a close button (not under Docs, whose list is beside it). */
  onClose?: () => void;
  /** After the document is deleted. */
  onDeleted?: () => void;
} & DocLinkHandlers) {
  const { path, project } = props;
  const { canEdit } = useAccess();
  const docs = useDocs(project);
  const [saved, setSaved] = useState<string | null>(null);
  const [missing, setMissing] = useState(false);
  const [draft, setDraftState] = useState<string | undefined>(docDrafts[path]);
  // The hash of the document as last read; a draft started now starts from it.
  const loaded = useRef<string | undefined>(undefined);
  const [conflict, setConflict] = useState<SaveConflict | null>(null);
  const [tab, setTab] = useState<DocTab>("read");
  const [err, setErr] = useState<string | null>(null);
  const [warn, setWarn] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const setDraft = (text: string | null) => {
    if (text === null) {
      delete docDrafts[path];
      delete docBases[path];
      setConflict(null);
    } else {
      if (docDrafts[path] === undefined && loaded.current !== undefined) docBases[path] = loaded.current;
      docDrafts[path] = text;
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

  // Another document: nothing read of it yet.
  useEffect(() => {
    loaded.current = undefined;
    setConflict(null);
  }, [path]);

  // Read it again on every project change: a save here, the agent, an editor on disk.
  useEffect(() => {
    let live = true;
    api.doc(path).then(
      (d) => {
        if (!live) return;
        loaded.current = d.source_hash;
        setSaved(d.source);
        setMissing(false);
        setErr(null);
      },
      (e: Error & { status?: number }) => {
        if (!live) return;
        if (e.status === 404) {
          loaded.current = "";
          setMissing(true);
          setSaved("");
          setErr(null);
        } else setErr(e.message);
      },
    );
    return () => {
      live = false;
    };
  }, [path, project]);

  // A new document opens on Edit, with its title written.
  useEffect(() => {
    if (!missing || !canEdit) return;
    setTab("edit");
    if (docDrafts[path] === undefined) setDraft(`# ${path === "README.md" ? project.name : docNameOf(path).split("/").pop()}\n\n`);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [missing, canEdit, path]);

  // An edit that now matches the saved document is no longer unsaved.
  useEffect(() => {
    if (saved !== null && !missing && draft === saved) setDraft(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [saved]);

  const text = draft ?? saved ?? "";
  const dirty = draft !== undefined;
  const title = useMemo(() => /^\s{0,3}#\s+(.+?)\s*#*\s*$/m.exec(text)?.[1] ?? docNameOf(path), [text, path]);

  const save = async () => {
    if (!canEdit || !dirty || busy || draft === undefined) return;
    setBusy(true);
    setErr(null);
    setWarn(null);
    try {
      const r = await api.saveDoc(path, draft, docBases[path]);
      loaded.current = r.source_hash;
      if (r.broken_links.length) setWarn(`these links name nothing in the project: ${r.broken_links.join(", ")}`);
      setSaved(draft);
      setMissing(false);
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
    setSaved(conflict.source ?? "");
    setMissing(conflict.source === null);
    setDraft(null);
  };
  /** Save the draft over the version someone else saved (still refused if it moves again). */
  const keepMine = () => {
    if (!conflict) return;
    docBases[path] = conflict.source_hash ?? "";
    setConflict(null);
    void save();
  };

  const remove = async () => {
    setBusy(true);
    try {
      await api.deleteDoc(path);
      setDraft(null);
      setDeleting(false);
      (props.onDeleted ?? props.onClose)?.();
    } catch (e) {
      setDeleting(false);
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const kind = path === "README.md" ? "the project's README" : "document";
  return (
    <div {...stylex.props(styles.page)}>
      <div {...stylex.props(styles.head)}>
        <div {...stylex.props(styles.titleRow)}>
          <span {...stylex.props(styles.sign)}>
            <IconDoc />
          </span>
          <Heading level={4} accessibilityLevel={2} maxLines={1} xstyle={styles.title}>
            {title}
          </Heading>
          <Text type="supporting" color="secondary" maxLines={1} xstyle={styles.kind}>
            {path} · {missing ? "new" : kind}
          </Text>
          <span {...stylex.props(styles.grow)} />
          {dirty && !missing && (
            <Button size="sm" variant="ghost" label="Discard" tooltip="Throw away the unsaved edits to this document" isDisabled={busy} onClick={() => setDraft(null)} />
          )}
          {canEdit && (
            <Button
              size="sm"
              variant={dirty ? "primary" : "secondary"}
              label={missing ? "Create" : "Save"}
              tooltip={dirty ? `Save this document (${MOD}S)` : "Nothing to save"}
              isDisabled={!dirty}
              isLoading={busy}
              onClick={save}
            />
          )}
          {canEdit && !missing && (
            <IconButton size="sm" variant="ghost" label="Delete the document" tooltip="Delete this document (its versions stay in the history)" icon={<IconTrash />} onClick={() => setDeleting(true)} />
          )}
          {props.onClose && (
            <IconButton size="sm" variant="ghost" label="Close the document" tooltip="Close and go back to the graph" icon={<IconClose />} onClick={props.onClose} />
          )}
        </div>
        <TabList value={tab} onChange={(t) => setTab(t as DocTab)} aria-label={`${path}: read it, edit it, or its history`}>
          <Tab value="read" label="Read" />
          <Tab value="edit" label={canEdit ? "Edit" : "Markdown"} endContent={dirty ? <StatusDot variant="accent" label="Unsaved changes" /> : undefined} />
          {!missing && <Tab value="history" label="History" />}
        </TabList>
      </div>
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
      {tab === "read" ? (
        <div {...stylex.props(styles.scroll)}>
          {saved === null && !err ? (
            <Text color="secondary">Loading…</Text>
          ) : !text.trim() ? (
            <EmptyState
              isCompact
              title={missing ? "No such document yet" : "An empty document"}
              description={canEdit ? "Write it in Markdown under Edit." : "Nothing has been written in it yet."}
              actions={canEdit ? <Button size="sm" variant="secondary" label="Edit" onClick={() => setTab("edit")} /> : undefined}
            />
          ) : (
            <DocMarkdown text={text} project={project} docs={docs} onOpenNode={props.onOpenNode} onOpenView={props.onOpenView} onOpenDoc={props.onOpenDoc} />
          )}
        </div>
      ) : tab === "edit" ? (
        <div
          {...stylex.props(styles.code)}
          onKeyDown={(e) => {
            if ((e.ctrlKey || e.metaKey) && e.key === "s") {
              e.preventDefault();
              save();
            }
          }}
        >
          <CodeEditor
            value={text}
            onChange={(t) => setDraft(!missing && t === saved ? null : t)}
            editable={canEdit}
            readOnly={!canEdit}
            dark={props.dark}
            extensions={[]}
          />
          <div {...stylex.props(styles.status)}>
            <Text type="supporting" color="secondary">
              Markdown, $maths$, and [[node:name]] [[view:name]] [[doc:name]] to link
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
      {deleting && (
        <AlertDialog
          isOpen
          onOpenChange={setDeleting}
          title={`Delete ${path}?`}
          description="The document goes for everyone. Its saved versions stay in the history, where it can be restored."
          actionLabel="Delete"
          isActionLoading={busy}
          onAction={remove}
        />
      )}
    </div>
  );
}

/**
 * Docs, the project's documents as a mode beside Graph and Views (`#docs`,
 * `#docs/plan`): the list (README first, then docs/ by path), and the one
 * picked beside it. With none picked, the README, else the first. A
 * document that is not there yet (just named in New document) shows too,
 * on Edit, until it is saved.
 */
export function DocsPage(props: {
  project: Project;
  dark: boolean;
  /** The document picked (its path), or null for the README or the first. */
  open: string | null;
  onPick: (path: string | null) => void;
} & DocLinkHandlers) {
  const { project, open, onPick } = props;
  const { canEdit } = useAccess();
  const docs = useDocs(project);
  const [newDoc, setNewDoc] = useState(false);
  const narrow = useMediaQuery("(max-width: 1100px)");
  const current = open ?? docs?.[0]?.path ?? null;
  // A document named but not saved yet is listed too, so the list says where you are.
  const listed: ProjectDoc[] = docs && current && !docs.some((d) => d.path === current)
    ? [...docs, { path: current, name: docNameOf(current), title: docNameOf(current).split("/").pop() ?? current, bytes: 0 }]
    : (docs ?? []);
  const unsaved = (path: string) => (path in docDrafts ? <StatusDot variant="accent" label="Unsaved changes" tooltip="Unsaved changes" /> : undefined);
  const add = canEdit ? (
    <IconButton size="sm" variant="ghost" label="New document" tooltip="New document: a plan, a decision log or the README, in Markdown" icon={<IconPlus />} onClick={() => setNewDoc(true)} />
  ) : null;

  return (
    <div {...stylex.props(styles.docs, !listed.length && styles.docsAlone)}>
      {!listed.length ? null : narrow ? (
        <HStack gap={1} vAlign="center" xstyle={styles.strip}>
          <TabList value={current ?? ""} onChange={(p) => onPick(p)} aria-label="Documents" hasDivider xstyle={styles.grow}>
            {listed.map((d) => (
              <Tab key={d.path} value={d.path} label={d.title} icon={<IconDoc />} endContent={unsaved(d.path)} />
            ))}
          </TabList>
          {add}
        </HStack>
      ) : (
        <aside {...stylex.props(styles.list)} aria-label="Documents">
          <List
            density="compact"
            header={
              <HStack gap={1} vAlign="center" xstyle={styles.listTitle}>
                <Heading level={5} accessibilityLevel={2} color="secondary">
                  Docs
                </Heading>
                <span {...stylex.props(styles.grow)} />
                {add}
              </HStack>
            }
          >
            {listed.map((d) => (
              <ListItem
                key={d.path}
                isSelected={d.path === current}
                onClick={() => onPick(d.path)}
                align="first-line"
                startContent={<IconDoc />}
                label={
                  <HStack gap={1.5} vAlign="center">
                    <Text weight="medium" maxLines={1}>
                      {d.title}
                    </Text>
                    {unsaved(d.path)}
                  </HStack>
                }
                description={
                  <Text type="supporting" color="secondary" maxLines={1}>
                    {docs?.some((x) => x.path === d.path) ? d.path : `${d.path} · not saved yet`}
                  </Text>
                }
              />
            ))}
          </List>
        </aside>
      )}
      <section {...stylex.props(styles.main)}>
        {current ? (
          <DocPage
            key={current}
            path={current}
            project={project}
            dark={props.dark}
            onDeleted={() => onPick(null)}
            onOpenNode={props.onOpenNode}
            onOpenView={props.onOpenView}
            onOpenDoc={props.onOpenDoc}
          />
        ) : docs === null ? null : (
          <div {...stylex.props(styles.placeholder)}>
            <EmptyState
              icon={<IconDoc />}
              title="No documents yet"
              description={
                canEdit
                  ? "Keep the project's README (what it is for, where to start) and its plan, decisions and notes here, in Markdown. Teammates and the agent read them."
                  : "This project has no README or documents yet."
              }
              actions={
                canEdit ? (
                  <>
                    <Button variant="primary" label="Write a README" onClick={() => onPick("README.md")} />
                    <Button variant="secondary" label="New document" icon={<IconPlus />} onClick={() => setNewDoc(true)} />
                  </>
                ) : undefined
              }
            />
          </div>
        )}
      </section>
      {newDoc && (
        <NewDocDialog
          docs={docs}
          onClose={() => setNewDoc(false)}
          onCreate={(path) => {
            setNewDoc(false);
            onPick(path);
          }}
        />
      )}
    </div>
  );
}

/** New document: a name under docs/ (or README), opened on its page to be written and saved. */
export function NewDocDialog(props: { docs: ProjectDoc[] | null; onClose: () => void; onCreate: (path: string) => void }) {
  const [name, setName] = useState("");
  const path = docPathOf(name);
  const taken = !!path && !!props.docs?.some((d) => d.path === path);
  const hasReadme = !!props.docs?.some((d) => d.path === "README.md");
  const problem = !name.trim() ? null : !path ? "Use letters, digits, - and _, and / for a folder" : taken ? `${path} is already there` : null;
  return (
    <AppDialog
      title="New document"
      subtitle="Markdown kept with the project: a plan, a decision log, notes. Teammates and the agent read it."
      onClose={props.onClose}
      onSubmit={() => path && !taken && props.onCreate(path)}
      footer={(form) => <Button type="submit" form={form} variant="primary" label="Create" isDisabled={!path || taken} />}
    >
      <TextInput
        label="Name"
        placeholder={hasReadme ? "plan" : "plan, or README"}
        value={name}
        onChange={setName}
        description={path && !problem ? `Saved as ${path}` : hasReadme ? "Saved under docs/, e.g. plan or research/notes" : "Saved under docs/; README is the project's README.md"}
        status={problem ? { type: "error", message: problem } : undefined}
        hasAutoFocus
      />
    </AppDialog>
  );
}

const NARROW = "@media (max-width: 1100px)";

const styles = stylex.create({
  docs: {
    display: "grid",
    gridTemplateColumns: { default: "240px minmax(0, 1fr)", [NARROW]: "minmax(0, 1fr)" },
    gridTemplateRows: { default: "minmax(0, 1fr)", [NARROW]: "auto minmax(0, 1fr)" },
    flexGrow: 1,
    minWidth: 0,
    minHeight: 0,
  },
  docsAlone: { gridTemplateColumns: "minmax(0, 1fr)", gridTemplateRows: "minmax(0, 1fr)" },
  list: {
    borderInlineEndWidth: "1px",
    borderInlineEndStyle: "solid",
    borderInlineEndColor: colorVars["--color-border"],
    minHeight: 0,
    overflow: "auto",
    padding: spacingVars["--spacing-2"],
    backgroundColor: colorVars["--color-background-surface"],
  },
  listTitle: { paddingInlineStart: spacingVars["--spacing-2"], paddingBlock: spacingVars["--spacing-0-5"] },
  strip: { minWidth: 0, paddingInline: spacingVars["--spacing-1"], backgroundColor: colorVars["--color-background-surface"] },
  main: { display: "flex", flexDirection: "column", minWidth: 0, minHeight: 0 },
  placeholder: { display: "grid", placeItems: "center", flexGrow: 1, minHeight: 0, padding: spacingVars["--spacing-6"] },
  page: { display: "flex", flexDirection: "column", flexGrow: 1, minWidth: 0, minHeight: 0 },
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
  sign: { display: "inline-flex", alignItems: "center", flexShrink: 0, color: colorVars["--color-icon-secondary"] },
  title: { minWidth: 0 },
  kind: { flexShrink: 1, minWidth: 0 },
  grow: { flexGrow: 1, minWidth: 0 },
  scroll: {
    flexGrow: 1,
    minHeight: 0,
    overflowY: "auto",
    paddingBlock: spacingVars["--spacing-4"],
    paddingInline: spacingVars["--spacing-6"],
  },
  code: { display: "flex", flexDirection: "column", flexGrow: 1, minWidth: 0, minHeight: 0 },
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
