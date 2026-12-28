import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { AlertDialog } from "@astryxdesign/core/AlertDialog";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { IconButton } from "@astryxdesign/core/IconButton";
import { Link } from "@astryxdesign/core/Link";
import { List, ListItem } from "@astryxdesign/core/List";
import { MoreMenu } from "@astryxdesign/core/MoreMenu";
import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
import { Spinner } from "@astryxdesign/core/Spinner";
import { pixel, proportional, Table, type TableColumn } from "@astryxdesign/core/Table";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { useToast } from "@astryxdesign/core/Toast";
import { VStack } from "@astryxdesign/core/VStack";
import { api, type Folder, type FolderFile, type GraphNode } from "./api";
import { TableDialog, useMakeText } from "./AddFiles";
import { saveUrl } from "./download";
import { fieldsPrompt, fileKey, filesText, isDocument, isSpreadsheet, pagesText, pickFiles } from "./folders";
import { IconChevronLeft, IconDownload, IconFile, IconFolder, IconSearch, IconUpload, IconWindow } from "./icons";
import { DataTable } from "./NodeOutput";
import { notifyError } from "./toast";
import { ago, fmtBytes } from "./util";
import type { SourceFilePreview } from "./views/protocol";

/** Under this width what is beside a file goes under it. */
const NARROW = "@media (max-width: 1100px)";
/** A list longer than this has a box to find a file in it. */
const FIND_FROM = 12;

/** Show a PDF as its pages, by the browser's own viewer in a new tab. Only ever as a PDF, whatever is in it. */
async function openPdf(id: string, name: string) {
  const tab = window.open("", "_blank"); // now, while the click counts: after the file has come it would be a pop-up
  try {
    const url = URL.createObjectURL(new Blob([await api.fileBytes(id)], { type: "application/pdf" }));
    if (tab) tab.location.replace(url);
    else saveUrl(api.fileUrl(id));
    setTimeout(() => URL.revokeObjectURL(url), 60_000);
  } catch (e) {
    tab?.close();
    notifyError(`Couldn't open ${name}`, e);
  }
}

/** A folder as it is now: read again each time its node has run. */
function useFolder(node: GraphNode): { folder: Folder | null; error: string | null; reload: () => void } {
  const [folder, setFolder] = useState<Folder | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [asked, setAsked] = useState(0);
  const ran = node.artifact_id ?? node.finished_at;
  useEffect(() => {
    let live = true;
    api.folder(node.name).then(
      (f) => {
        if (!live) return;
        setFolder(f);
        setError(null);
      },
      (e: Error) => live && setError(e.message),
    );
    return () => {
      live = false;
    };
  }, [node.name, node.code_hash, ran, asked]);
  return { folder, error, reload: useCallback(() => setAsked((n) => n + 1), []) };
}

/** Take a file out of its folder, or delete it for good: each asks first, and says what it does to what was made of it. */
function useRemoving(folder: Folder | null, onDone: (name: string) => void) {
  const showToast = useToast();
  const [asked, setAsked] = useState<{ name: string; versions: number; how: "remove" | "erase" } | null>(null);
  const [busy, setBusy] = useState(false);
  const act = async () => {
    if (!asked || !folder) return;
    setBusy(true);
    try {
      let said = `${asked.name} was taken out of ${folder.name}.`;
      if (asked.how === "remove") await api.changeFolder(folder.name, { remove: [asked.name], cascade: true });
      else {
        const r = await api.eraseFile(folder.name, asked.name);
        said = `${asked.name} was deleted for good.`;
        if (r.also_in.length) said += ` The same contents are still in ${r.also_in.map((a) => `${a.folder} as ${a.name}`).join(", ")}.`;
      }
      setAsked(null);
      onDone(asked.name);
      void showToast({ body: said, type: "info", isAutoHide: true, autoHideDuration: 6000 });
    } catch (e) {
      setAsked(null);
      notifyError(asked.how === "remove" ? `Couldn't take out ${asked.name}` : `Couldn't delete ${asked.name}`, e);
    } finally {
      setBusy(false);
    }
  };
  // One already taken out is not read any more.
  const readers = folder?.read_by.length && folder.files.some((f) => f.name === asked?.name) ? ` What reads the folder runs again without it: ${folder.read_by.join(", ")}.` : "";
  const dialog = asked && (
    <AlertDialog
      isOpen
      onOpenChange={(open) => !open && !busy && setAsked(null)}
      title={asked.how === "remove" ? `Take ${asked.name} out of ${folder?.name}?` : `Delete ${asked.name} for good?`}
      description={
        asked.how === "remove"
          ? `Earlier runs keep it, and it can be opened from them until they are cleaned up.${readers}`
          : `${asked.versions > 1 ? `All ${asked.versions} versions are` : "It is"} deleted from storage now, for earlier runs too. This can't be undone.${readers} Tables made from it earlier keep their old versions until they are cleaned up.`
      }
      actionLabel={asked.how === "remove" ? "Take it out" : "Delete for good"}
      isActionLoading={busy}
      onAction={act}
    />
  );
  return { ask: setAsked, dialog };
}

/** What a page of a folder can lead to. */
interface Goes {
  node: GraphNode;
  nodes: GraphNode[];
  /** The project's code can be changed: a table can be made of a file. */
  canEdit: boolean;
  /** Files can be added and taken out: on a project whose code is managed elsewhere too (exuvia/locks.py). */
  canAdd: boolean;
  /** Open a folder, a file of one (`contracts/rates.xlsx`) or a table. */
  onOpen: (key: string) => void;
  onOpenNode: (name: string) => void;
  onAdd: (files: File[]) => void;
}

/** The nodes that take a folder as an input, each opened from here. */
function ReadBy({ names, nodes, onOpen, onOpenNode }: { names: string[] } & Pick<Goes, "nodes" | "onOpen" | "onOpenNode">) {
  return names.map((name) => {
    const isTable = nodes.some((n) => n.name === name && n.output_kind === "table");
    return (
      <Button key={name} size="sm" variant="secondary" label={name} tooltip={isTable ? `Open ${name}` : `Show ${name} in the graph`} onClick={() => (isTable ? onOpen(name) : onOpenNode(name))}>
        <Text type="code" color="inherit">
          {name}
        </Text>
      </Button>
    );
  });
}

/** A folder of files: what is in it, how to add to it, and what is made of it. */
export function FolderPane(props: Goes & { onQuery: () => void; /** Ask the agent; undefined when it is off for this person. */ onAskAI?: (prompt: string) => void }) {
  const { node, nodes, canEdit, canAdd } = props;
  const { folder, error, reload } = useFolder(node);
  const [find, setFind] = useState("");
  // Words to look for inside the files, once there is a table of their text; until then, a file's name.
  const [words, setWords] = useState("");
  const [table, setTable] = useState<string[] | null>(null);
  const removing = useRemoving(folder, reload);
  const text = useMakeText({ nodes, onOpen: props.onOpen });
  const files = useMemo(() => (folder?.files ?? []).filter((f) => f.name.toLowerCase().includes(find.trim().toLowerCase())), [folder, find]);
  const pick = () => pickFiles(props.onAdd);
  const sheets = (folder?.files ?? []).filter((f) => isSpreadsheet(f.name)).map((f) => f.name);
  const documents = (folder?.files ?? []).some((f) => isDocument({ filename: f.name, has_text: f.has_text }));
  const facts = folder && [filesText(folder.files.length), folder.files.length ? fmtBytes(folder.bytes) : null, folder.updated_at ? `changed ${ago(folder.updated_at)}` : null].filter(Boolean).join(" · ");

  const columns: TableColumn<FolderFile & Record<string, unknown>>[] = [
    {
      key: "name",
      header: "Name",
      width: proportional(3, { minWidth: 160 }),
      renderCell: (f) => (
        <HStack gap={2} vAlign="center">
          <IconFile />
          <Link onClick={() => props.onOpen(fileKey(node.name, f.name))} maxLines={1}>
            {f.name}
          </Link>
        </HStack>
      ),
    },
    {
      key: "pages",
      header: "Length",
      width: pixel(120),
      renderCell: (f) => (
        <Text type="supporting" color="secondary" maxLines={1}>
          {pagesText(f)}
        </Text>
      ),
    },
    {
      key: "size",
      header: "Size",
      width: pixel(76),
      align: "end",
      renderCell: (f) => (
        <Text type="supporting" color="secondary" hasTabularNumbers maxLines={1}>
          {fmtBytes(f.size)}
        </Text>
      ),
    },
    {
      key: "added_at",
      header: "Added",
      width: proportional(2, { minWidth: 120 }),
      renderCell: (f) => (
        <Text type="supporting" color="secondary" maxLines={1}>
          {[f.version > 1 ? `version ${f.version},` : null, ago(f.added_at), f.added_by ? `by ${f.added_by}` : null].filter(Boolean).join(" ")}
        </Text>
      ),
    },
    {
      key: "more",
      header: "",
      width: pixel(56),
      align: "end",
      renderCell: (f) => (
        <MoreMenu
          size="sm"
          label={`More for ${f.name}`}
          alignment="end"
          items={[
            { id: "open", label: "Open", onClick: () => props.onOpen(fileKey(node.name, f.name)) },
            { id: "download", label: "Download", onClick: () => saveUrl(api.fileUrl(f.file_id)) },
            ...(canAdd
              ? [
                  ...(canEdit && isSpreadsheet(f.name) ? [{ id: "table", label: "Use as a table", onClick: () => setTable([f.name]) }] : []),
                  { type: "divider" as const },
                  { id: "remove", label: "Take out of the folder", onClick: () => removing.ask({ name: f.name, versions: f.versions.length, how: "remove" }) },
                  { id: "erase", label: "Delete for good", onClick: () => removing.ask({ name: f.name, versions: f.versions.length, how: "erase" }) },
                ]
              : []),
          ]}
        />
      ),
    },
  ];

  return (
    <div {...stylex.props(styles.pane)}>
      <div {...stylex.props(styles.head)}>
        <div {...stylex.props(styles.titleRow)}>
          <IconFolder />
          <Heading level={4} accessibilityLevel={2} xstyle={styles.title}>
            <Text type="code" color="inherit" maxLines={1}>
              {node.name}
            </Text>
          </Heading>
          <span {...stylex.props(styles.grow)} />
          {canAdd && <Button size="sm" variant="primary" label="Add files" icon={<IconUpload />} onClick={pick} />}
          <Button size="sm" label="Show in graph" onClick={() => props.onOpenNode(node.name)} />
          <MoreMenu
            size="sm"
            label="More for this folder"
            alignment="end"
            items={[
              ...(canEdit && sheets.length ? [{ id: "table", label: "Use a spreadsheet as a table", onClick: () => setTable(sheets) }] : []),
              ...(canEdit && documents && !folder?.searched_by ? [{ id: "text", label: "Make the files searchable", onClick: () => void text.make(node.name) }] : []),
              ...(canEdit && documents && props.onAskAI ? [{ id: "fields", label: "Pull out key fields", onClick: () => props.onAskAI?.(fieldsPrompt(node.name)) }] : []),
              { id: "query", label: "Query the list of files", onClick: props.onQuery },
            ]}
          />
        </div>
        <Text type="supporting" color="secondary" maxLines={2}>
          {[node.description, facts].filter(Boolean).join(" · ")}
        </Text>
        {!!folder?.read_by.length && (
          <HStack gap={2} vAlign="center" wrap="wrap">
            <Text type="supporting" color="secondary">
              Read by
            </Text>
            <ReadBy names={folder.read_by} nodes={nodes} onOpen={props.onOpen} onOpenNode={props.onOpenNode} />
          </HStack>
        )}
      </div>
      <div {...stylex.props(styles.scroll)}>
        {error ? (
          <Banner status="error" title={`Couldn't read ${node.name}`} description={error} endContent={<Button size="sm" label="Try again" onClick={reload} />} />
        ) : !folder ? (
          <div {...stylex.props(styles.center)}>
            <Spinner aria-label="Reading the folder" />
          </div>
        ) : folder.files.length === 0 && !folder.removed.length ? (
          <div {...stylex.props(styles.center)}>
            <EmptyState
              icon={<IconUpload size={32} />}
              title="No files yet"
              description={canAdd ? "Drop files or a folder anywhere on this page, or choose them." : "Nobody has added a file to this folder."}
              actions={canAdd ? <Button label="Choose files" onClick={pick} /> : undefined}
            />
          </div>
        ) : (
          <VStack gap={4} padding={4}>
            {folder.searched_by && <TextInput size="sm" label="Search in the files" isLabelHidden placeholder="Search in the files" startIcon={<IconSearch />} hasClear value={words} onChange={setWords} containerXstyle={styles.find} />}
            {folder.searched_by && words.trim() ? (
              <Hits node={folder.searched_by} words={words.trim()} asOf={folder.updated_at} onOpen={(name) => props.onOpen(fileKey(node.name, name))} />
            ) : (
              <>
            {folder.files.length > FIND_FROM && <TextInput size="sm" label="Find a file" isLabelHidden placeholder="Find a file" value={find} onChange={setFind} containerXstyle={styles.find} />}
            <Table<FolderFile & Record<string, unknown>>
              data={files as (FolderFile & Record<string, unknown>)[]}
              columns={columns}
              idKey="name"
              density="compact"
              hasHover
              textOverflow="truncate"
              emptyState={<EmptyState isCompact title={find ? `No file called ${find}` : "Every file was taken out"} />}
            />
            {folder.removed.length > 0 && (
              <VStack gap={1}>
                <Heading level={5} accessibilityLevel={3} color="secondary">
                  Taken out
                </Heading>
                <Text type="supporting" color="secondary">
                  Kept for the earlier runs that read them.
                </Text>
                <List density="compact" hasDividers>
                  {folder.removed.map((r) => (
                    <ListItem
                      key={r.name}
                      startContent={<IconFile />}
                      label={
                        <Text color="secondary" maxLines={1}>
                          {r.name}
                        </Text>
                      }
                      endContent={
                        <>
                          {r.versions[0].available && <IconButton size="sm" variant="ghost" label={`Download ${r.name}`} tooltip="Download" icon={<IconDownload />} onClick={() => saveUrl(api.fileUrl(r.versions[0].file_id))} />}
                          {canAdd && <Button size="sm" variant="ghost" label="Delete for good" onClick={() => removing.ask({ name: r.name, versions: r.versions.length, how: "erase" })} />}
                        </>
                      }
                    />
                  ))}
                </List>
              </VStack>
            )}
              </>
            )}
          </VStack>
        )}
      </div>
      {removing.dialog}
      {table && <TableDialog nodes={nodes} folder={node.name} files={table} onOpen={props.onOpen} onClose={() => setTable(null)} />}
    </div>
  );
}

/** Where words are in a folder's files: the file, the page and the lines around them, best first. */
function Hits({ node, words, asOf, onOpen }: { node: string; words: string; asOf: number | null; onOpen: (name: string) => void }) {
  const [found, setFound] = useState<{ words: string; result: Awaited<ReturnType<typeof api.searchFiles>> } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    // Once the typing stops.
    const t = setTimeout(() => {
      api.searchFiles(node, words).then(
        (result) => {
          if (!live) return;
          setErr(null);
          setFound({ words, result });
        },
        (e: Error) => live && setErr(e.message),
      );
    }, 200);
    return () => {
      live = false;
      clearTimeout(t);
    };
  }, [node, words, asOf]);
  if (err) return <Banner status="error" title="Couldn't search the files" description={err} />;
  if (!found) return <Spinner aria-label="Searching" />;
  const { hits, total_hits } = found.result;
  if (!hits.length) return <EmptyState isCompact title={`Nothing found for ${found.words}`} description="Scans have no text to search in." />;
  return (
    <VStack gap={2}>
      <Text type="supporting" color="secondary">
        {total_hits.toLocaleString()} page{total_hits === 1 ? "" : "s"}
        {total_hits > hits.length ? `, the best ${hits.length} shown` : ""}
      </Text>
      <List density="compact" hasDividers>
        {hits.map((h, i) => (
          <ListItem
            key={i}
            align="first-line"
            startContent={<IconFile />}
            label={h.row.name}
            description={
              <Text type="supporting" color="secondary" maxLines={3}>
                {h.snippet}
              </Text>
            }
            endContent={
              <Text type="supporting" color="secondary">
                Page {h.row.page}
              </Text>
            }
            onClick={() => onOpen(h.row.name)}
          />
        ))}
      </List>
    </VStack>
  );
}

/** One file: what is in it, its versions, and what reads its folder. */
export function FilePane(props: Goes & { file: string }) {
  const { node, nodes, file, canEdit, canAdd, onOpen } = props;
  const { folder, error, reload } = useFolder(node);
  const [table, setTable] = useState(false);
  const [shown, setShown] = useState<string | null>(null);
  const removing = useRemoving(folder, () => onOpen(node.name));
  const f = folder?.files.find((x) => x.name === file) ?? null;
  const at = f?.versions.find((v) => v.file_id === shown) ?? f?.versions.find((v) => v.file_id === f.file_id) ?? null;
  const isPdf = f?.media_type === "application/pdf";
  const facts = f && [fmtBytes(at?.size ?? f.size), pagesText(f), `added ${ago(at?.added_at ?? f.added_at)}${at?.added_by ? ` by ${at.added_by}` : ""}`].filter(Boolean).join(" · ");
  return (
    <div {...stylex.props(styles.pane)}>
      <div {...stylex.props(styles.head)}>
        <div {...stylex.props(styles.titleRow)}>
          <IconButton size="sm" variant="ghost" label={`Back to ${node.name}`} tooltip={`Back to ${node.name}`} icon={<IconChevronLeft />} onClick={() => onOpen(node.name)} />
          <Heading level={4} accessibilityLevel={2} maxLines={1} xstyle={styles.title}>
            {file}
          </Heading>
          <span {...stylex.props(styles.grow)} />
          {f && at && (
            <>
              {canEdit && isSpreadsheet(file) && <Button size="sm" variant="primary" label="Use as a table" onClick={() => setTable(true)} />}
              {isPdf && navigator.pdfViewerEnabled && at.available && <Button size="sm" variant="primary" label="Open the pages" tooltip="Open the PDF in a new tab" icon={<IconWindow />} onClick={() => void openPdf(at.file_id, file)} />}
              <Button size="sm" label="Download" icon={<IconDownload />} isDisabled={!at.available} onClick={() => saveUrl(api.fileUrl(at.file_id))} />
              {canAdd && (
                <MoreMenu
                  size="sm"
                  label="More for this file"
                  alignment="end"
                  items={[
                    { id: "remove", label: "Take out of the folder", onClick: () => removing.ask({ name: f.name, versions: f.versions.length, how: "remove" }) },
                    { id: "erase", label: "Delete for good", onClick: () => removing.ask({ name: f.name, versions: f.versions.length, how: "erase" }) },
                  ]}
                />
              )}
            </>
          )}
        </div>
        {facts && (
          <Text type="supporting" color="secondary" maxLines={1}>
            {facts}
          </Text>
        )}
      </div>
      {!folder ? (
        <div {...stylex.props(styles.center)}>{error ? <EmptyState isCompact title={`Couldn't read ${node.name}`} description={error} actions={<Button label="Try again" onClick={reload} />} /> : <Spinner aria-label="Reading the file" />}</div>
      ) : !f || !at ? (
        <div {...stylex.props(styles.center)}>
          <EmptyState isCompact title={`${file} is not in ${node.name}`} description="It was taken out, or its name has changed." actions={<Button label={`Open ${node.name}`} onClick={() => onOpen(node.name)} />} />
        </div>
      ) : (
        <div {...stylex.props(styles.body)}>
          <div {...stylex.props(styles.document)}>
            {at.available ? (
              <FilePreview key={at.file_id} id={at.file_id} name={f.name} />
            ) : (
              <div {...stylex.props(styles.center)}>
                <EmptyState isCompact title={`Version ${at.version} is not kept any more`} description="It was cleaned up with the runs that read it." />
              </div>
            )}
          </div>
          <aside {...stylex.props(styles.side)} aria-label="About this file">
            <VStack gap={1}>
              <Heading level={5} accessibilityLevel={3} color="secondary">
                Versions
              </Heading>
              <List density="compact">
                {f.versions.map((v) => (
                  <ListItem
                    key={v.file_id}
                    isSelected={v.file_id === at.file_id}
                    onClick={() => setShown(v.file_id)}
                    label={v.file_id === f.file_id ? `Version ${v.version}, the current one` : `Version ${v.version}`}
                    description={[ago(v.added_at), v.added_by ? `by ${v.added_by}` : null, fmtBytes(v.size)].filter(Boolean).join(" · ")}
                  />
                ))}
              </List>
              {canAdd && (
                <Text type="supporting" color="secondary">
                  Drop a file with the same name to add the next one.
                </Text>
              )}
            </VStack>
            <VStack gap={2}>
              <Heading level={5} accessibilityLevel={3} color="secondary">
                Read by
              </Heading>
              {folder.read_by.length ? (
                <HStack gap={2} wrap="wrap">
                  <ReadBy names={folder.read_by} nodes={nodes} onOpen={onOpen} onOpenNode={props.onOpenNode} />
                </HStack>
              ) : (
                <Text type="supporting" color="secondary">
                  Nothing reads {node.name} yet.
                </Text>
              )}
            </VStack>
          </aside>
        </div>
      )}
      {removing.dialog}
      {table && <TableDialog nodes={nodes} folder={node.name} files={[file]} onOpen={onOpen} onClose={() => setTable(false)} />}
    </div>
  );
}

/** A file's bytes as an address of this page's own, for as long as they are shown. */
function useBlob(id: string, type: string | null) {
  const [url, setUrl] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!type) return;
    let made: string | null = null;
    let live = true;
    api.fileBytes(id).then(
      (bytes) => {
        if (!live) return;
        made = URL.createObjectURL(new Blob([bytes], { type }));
        setUrl(made);
      },
      () => live && setFailed(true),
    );
    return () => {
      live = false;
      if (made) URL.revokeObjectURL(made);
    };
  }, [id, type]);
  return { url, failed };
}

/** Pictures the browser draws as they are. An SVG can hold a script, so it is shown by its text. */
const PICTURES = /^image\/(png|jpeg|gif|webp|bmp|avif)$/;

/**
 * What is in a file: a picture as itself, anything else by what the server
 * reads in it (exuvia/source_files.py). Nothing in a file is run. A PDF's own
 * pages open in a tab of theirs (`openPdf`): this page frames nothing by
 * address (index.html), which is what keeps a view from leaving its frame.
 */
function FilePreview({ id, name }: { id: string; name: string }) {
  const [preview, setPreview] = useState<SourceFilePreview | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    api.filePreview(id).then(
      (r) => live && setPreview(r.preview),
      (e: Error) => live && setErr(e.message),
    );
    return () => {
      live = false;
    };
  }, [id]);
  const drawn = preview?.kind === "image" && PICTURES.test(preview.media_type) ? preview.media_type : null;
  const { url, failed } = useBlob(id, drawn);
  const middle = (body: ReactNode) => <div {...stylex.props(styles.center)}>{body}</div>;
  if (err) return middle(<EmptyState isCompact title="It can't be shown here" description={err} />);
  if (!preview || (drawn && !url && !failed)) return middle(<Spinner aria-label="Reading the file" />);
  if (url && preview.kind === "image") return <div {...stylex.props(styles.picture)}><img src={url} alt={name} {...stylex.props(styles.img)} /></div>;
  if (preview.kind === "fallback" || preview.kind === "image")
    return middle(<EmptyState isCompact title="It can't be shown here" description="Download it to open it on your computer." actions={<Button label="Download" onClick={() => saveUrl(api.fileUrl(id))} />} />);
  return <Words preview={preview} />;
}

/** One page, slide or part of a document, with its name over it. */
const Part = ({ title, children }: { title: string; children: ReactNode }) => (
  <VStack gap={1}>
    <Heading level={5} accessibilityLevel={3} color="secondary">
      {title}
    </Heading>
    {children}
  </VStack>
);
const Lines = ({ children }: { children: ReactNode }) => <Text xstyle={styles.words}>{children}</Text>;
const grid = (rows: string[][], columns?: string[]) => {
  const width = Math.max(columns?.length ?? 0, ...rows.map((r) => r.length));
  return <DataTable columns={Array.from({ length: width }, (_, i) => ({ name: columns?.[i] ?? "", type: "text" }))} rows={rows.map((r) => Array.from({ length: width }, (_, i) => r[i] ?? ""))} />;
};

function Words({ preview }: { preview: SourceFilePreview }) {
  const [sheet, setSheet] = useState(0);
  if (preview.kind === "spreadsheet") {
    const s = preview.sheets[sheet];
    return (
      <>
        {preview.sheets.length > 1 && (
          <div {...stylex.props(styles.strip)}>
            <SegmentedControl size="sm" label="Sheet" value={String(sheet)} onChange={(v) => setSheet(Number(v))}>
              {preview.sheets.map((x, i) => (
                <SegmentedControlItem key={i} value={String(i)} label={x.name} />
              ))}
            </SegmentedControl>
          </div>
        )}
        <div {...stylex.props(styles.sheet)}>{s ? grid(s.rows, s.columns) : null}</div>
        {s?.truncated && (
          <div {...stylex.props(styles.strip)}>
            <Text type="supporting" color="secondary">
              {s.row_count > s.rows.length
                ? `Its first ${s.rows.length} of ${s.row_count.toLocaleString()} rows.`
                : `Its first ${s.rows.length} rows.`}{" "}
              Use it as a table to see them all.
            </Text>
          </div>
        )}
      </>
    );
  }
  return (
    <div {...stylex.props(styles.reading)}>
      <VStack gap={4} xstyle={styles.column}>
        {preview.kind === "pdf" &&
          (preview.pages.some((p) => p.text.trim()) ? (
            preview.pages.map((p) => (
              <Part key={p.page} title={`Page ${p.page}`}>
                <Lines>{p.text}</Lines>
              </Part>
            ))
          ) : (
            <EmptyState isCompact title="No text to read" description="It is most likely scanned: a picture of each page. Open the pages to see them." />
          ))}
        {preview.kind === "word" &&
          preview.blocks.map((b) =>
            b.type === "heading" ? (
              <Heading key={b.id} level={b.level === 1 ? 3 : 4}>
                {b.text}
              </Heading>
            ) : b.type === "table" ? (
              <div key={b.id} {...stylex.props(styles.inset)}>{grid(b.rows?.slice(1) ?? [], b.rows?.[0])}</div>
            ) : (
              <Lines key={b.id}>{b.text}</Lines>
            ),
          )}
        {preview.kind === "presentation" &&
          preview.slides.map((s) => (
            <Part key={s.slide} title={`Slide ${s.slide}`}>
              {s.title && <Heading level={4}>{s.title}</Heading>}
              {s.blocks.map((b, i) => (
                <Lines key={i}>{b}</Lines>
              ))}
            </Part>
          ))}
        {preview.kind === "email" && (
          <>
            <VStack gap={0.5}>
              <Heading level={4}>{preview.headers.subject}</Heading>
              <Text type="supporting" color="secondary">
                From {preview.headers.from} to {preview.headers.to}, {preview.headers.date}
              </Text>
            </VStack>
            <Lines>{preview.body}</Lines>
            {preview.attachments.length > 0 && (
              <Text type="supporting" color="secondary">
                Attached: {preview.attachments.map((a) => a.filename).join(", ")}
              </Text>
            )}
          </>
        )}
        {preview.kind === "text" && <Lines>{preview.text}</Lines>}
      </VStack>
    </div>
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
  grow: { flexGrow: 1 },
  scroll: { display: "flex", flexDirection: "column", flexGrow: 1, minHeight: 0, overflow: "auto" },
  find: { maxWidth: "320px" },
  center: { display: "grid", placeItems: "center", flexGrow: 1, padding: spacingVars["--spacing-6"] },
  // A file, and what is known of it beside it (under it on a narrow window).
  body: {
    display: "grid",
    gridTemplateColumns: { default: "minmax(0, 1fr) 280px", [NARROW]: "minmax(0, 1fr)" },
    gridTemplateRows: { default: "minmax(0, 1fr)", [NARROW]: "minmax(420px, 1fr) auto" },
    flexGrow: 1,
    minHeight: 0,
    overflow: { default: "hidden", [NARROW]: "auto" },
  },
  document: { display: "flex", flexDirection: "column", minWidth: 0, minHeight: 0 },
  side: {
    display: "flex",
    flexDirection: "column",
    gap: spacingVars["--spacing-6"],
    minHeight: 0,
    overflow: "auto",
    padding: spacingVars["--spacing-4"],
    backgroundColor: colorVars["--color-background-surface"],
    borderInlineStartWidth: { default: "1px", [NARROW]: 0 },
    borderInlineStartStyle: "solid",
    borderInlineStartColor: colorVars["--color-border"],
    borderTopWidth: { default: 0, [NARROW]: "1px" },
    borderTopStyle: "solid",
    borderTopColor: colorVars["--color-border"],
  },
  strip: {
    display: "flex",
    alignItems: "center",
    gap: spacingVars["--spacing-3"],
    flexShrink: 0,
    overflowX: "auto",
    paddingBlock: spacingVars["--spacing-2"],
    paddingInline: spacingVars["--spacing-4"],
    ...rule,
  },
  picture: { display: "grid", placeItems: "center", flexGrow: 1, minHeight: 0, overflow: "auto", padding: spacingVars["--spacing-4"] },
  img: { maxWidth: "100%", maxHeight: "100%", objectFit: "contain" },
  sheet: { flexGrow: 1, minHeight: 0, overflow: "auto" },
  inset: { overflowX: "auto" },
  reading: { flexGrow: 1, minHeight: 0, overflow: "auto", padding: spacingVars["--spacing-6"] },
  column: { maxWidth: "72ch", marginInline: "auto" },
  words: { whiteSpace: "pre-wrap", overflowWrap: "anywhere" },
});
