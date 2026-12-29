import { useEffect, useMemo, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { useMediaQuery } from "@astryxdesign/core/hooks";
import { colorVars, radiusVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { AlertDialog } from "@astryxdesign/core/AlertDialog";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { IconButton } from "@astryxdesign/core/IconButton";
import { List, ListItem } from "@astryxdesign/core/List";
import { Spinner } from "@astryxdesign/core/Spinner";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { useToast } from "@astryxdesign/core/Toast";
import { VStack } from "@astryxdesign/core/VStack";
import { api, type GraphNode, type Project } from "./api";
import { NO_FIND, type Dataset } from "./dataCatalog";
import { InstallCatalogDialog, SourceExplorerPane, SourcesOverviewPane, useDataSources } from "./DataSources";
import { FilePane, FolderPane } from "./FolderPage";
import { useAccess } from "./Access";
import { EditPane } from "./TablePage";
import { SNAPSHOT } from "./snapshot";
import { folderNodes, pickFiles, splitKey } from "./folders";
import { DataTab } from "./Inspector";
import { RowsTable, useAskedRows, useTableStatsRead, type OutputPart } from "./NodeOutput";
import { QUERY } from "./OutputTable";
import { DownloadMenu, tableItems } from "./Export";
import { saveQuery } from "./download";
import { nextSort, type Sort } from "./tableQuery";
import { acceptQueries, dataTables, findTable, firstRows, isTableNode, jsonParts, newQuery, shownValue, withQuery, type DataTable, type SavedQuery } from "./dataQueries";
import { CodeEditor } from "./ui/CodeEditor";
import { AppDialog } from "./ui/AppDialog";
import { CopyButton } from "./ui/CopyButton";
import { StateDot } from "./ui/state";
import { oneOf, usePersisted } from "./ui/usePersisted";
import { ago, fmtBytes, fmtNum } from "./util";
import { IconChevronLeft, IconChevronRight, IconFolder, IconPlus, MOD } from "./icons";

/** Under this width the lists go over the page rather than beside it. */
const NARROW = "@media (max-width: 1100px)";

type Kept = "open" | "closed";
const KEPT = oneOf<Kept>("open", "closed");
const acceptId = (v: unknown) => (typeof v === "string" ? v : undefined);

/**
 * The Data tab: the files people upload, the tables the graph builds,
 * external data sources (public catalogs and OAuth connections), and ad-hoc
 * queries over local tables. `table` is the table open (`#data/<node>[.<output>]`),
 * or the folder of files (`#data/<folder>[/<file>]`); `source` is the
 * external source open (`""` for `#sources` overview, `<id>` for `#sources/<id>`);
 * both null opens the query workspace.
 */
export default function DataPage(props: {
  project: Project;
  dark: boolean;
  table: string | null;
  source: string | null;
  envRefreshKey?: unknown;
  canEdit: boolean;
  canConnect?: boolean;
  canPrompt: boolean;
  onAskAI: (prompt: string) => void;
  onTable: (table: string | null) => void;
  onSource: (source: string | null) => void;
  onEnvironment: (name?: string) => void;
  onEnvChanged: () => void;
  onOpenNode: (name: string) => void;
  /** Files chosen here, to be added: to `folder`, or to the one asked for. */
  onAddFiles: (files: File[], folder: string | null) => void;
  /** Files can be added to a folder: by an editor, on a project whose code is managed elsewhere too. */
  canAddFiles: boolean;
  /** Rows can be entered in a table people fill in: by an editor, wherever the code is managed. */
  canFill: boolean;
  /** A query or catalog table saved as a node: it is shown on the graph once the project has it. */
  onNodeMade: (name: string) => void;
}) {
  const { project, dark, table, source } = props;
  const showToast = useToast();
  const tables = useMemo(() => dataTables(project.nodes), [project.nodes]);
  // A viewer fills in the tables they were given, and no others.
  const given = useAccess().access?.tables ?? [];
  const folders = useMemo(() => folderNodes(project.nodes), [project.nodes]);
  const ds = useDataSources(props.envRefreshKey, props.onEnvChanged);
  const [installing, setInstalling] = useState(false);
  // Kept here, so that Back from a dataset is to the search it was found in.
  const [find, setFind] = useState(NO_FIND);
  const [opened, setOpened] = useState<{ source: string; at: Dataset["at"] } | null>(null);

  // The queries are this browser's, for this project: each person keeps their own.
  const [queries, setQueries] = usePersisted<SavedQuery[]>(`exuvia-data-queries:${project.id}`, [], acceptQueries);
  const [openId, setOpenId] = usePersisted<string | null>(`exuvia-data-open:${project.id}`, null, acceptId);
  const open = queries.find((q) => q.id === openId) ?? queries[0] ?? null;
  // There is always a query to write in: the first rows of the first table, to start from.
  const first = tables[0]?.key;
  useEffect(() => {
    if (!queries.length) setQueries([newQuery([], first ? firstRows(first) : "select 42 as answer")]);
  }, [queries.length, first, setQueries]);
  // A node's name opens its first table: a link to the node, or an address from before it had several outputs.
  const shown = source === null && table ? findTable(tables, table) : null;
  // A folder of files, or one file of it.
  const place = source === null && table ? splitKey(table) : null;
  const folder = place ? (folders.find((n) => n.name === place.folder) ?? null) : null;
  const node = source === null && table && !shown ? (project.nodes.find((n) => n.name === table) ?? null) : null;
  const activeSource = source ? (ds.sources.find((s) => s.id === source) ?? null) : null;

  const at = opened && opened.source === activeSource?.id ? opened.at : undefined;

  const openSource = (id: string, dataset?: Dataset["at"]) => {
    setOpened(dataset ? { source: id, at: dataset } : null);
    props.onSource(id);
  };
  const openQuery = (id: string) => {
    setOpenId(id);
    props.onTable(null);
  };
  const addQuery = (sql: string, name?: string) => {
    const q = newQuery(queries, sql, name);
    setQueries((all) => [...all, q]);
    openQuery(q.id);
    return q;
  };

  return (
    <div {...stylex.props(styles.page)}>
      <aside {...stylex.props(styles.list)} aria-label="Files, tables, sources, and queries">
        {(folders.length > 0 || props.canEdit) && (
          <>
            <div {...stylex.props(styles.listHead, styles.listFirst)}>
              <Heading level={5} accessibilityLevel={2} color="secondary">
                Files
              </Heading>
              {props.canAddFiles && <IconButton size="sm" variant="ghost" label="Add files" tooltip="Add files from your computer" icon={<IconPlus />} onClick={() => pickFiles((files) => props.onAddFiles(files, null))} />}
            </div>
            <List density="compact">
              {folders.map((n) => (
                <ListItem
                  key={n.name}
                  isSelected={folder?.name === n.name}
                  onClick={() => props.onTable(n.name)}
                  startContent={<IconFolder />}
                  label={
                    <Text type="code" maxLines={1}>
                      {n.name}
                    </Text>
                  }
                  endContent={
                    <Text type="supporting" color="secondary" hasTabularNumbers>
                      {fmtNum(n.rows ?? 0)}
                    </Text>
                  }
                />
              ))}
            </List>
            {folders.length === 0 && (
              <Text type="supporting" color="secondary" xstyle={styles.listNote}>
                Drop files anywhere here to work with them.
              </Text>
            )}
          </>
        )}
        <List
          density="compact"
          header={
            <Heading level={5} accessibilityLevel={2} color="secondary" xstyle={styles.listTitle}>
              Tables
            </Heading>
          }
        >
          {tables.map((t) => (
            <ListItem
              key={t.key}
              isSelected={source === null && shown?.key === t.key}
              onClick={() => props.onTable(t.key)}
              startContent={<StateDot state={t.node.state} />}
              label={
                <Text type="code" maxLines={1}>
                  {t.key}
                </Text>
              }
              endContent={
                t.rows != null ? (
                  <Text type="supporting" color="secondary" hasTabularNumbers>
                    {fmtNum(t.rows)}
                  </Text>
                ) : undefined
              }
            />
          ))}
        </List>
        {tables.length === 0 && (
          <Text type="supporting" color="secondary" xstyle={styles.listNote}>
            No table yet: run a node that returns one.
          </Text>
        )}

        <div {...stylex.props(styles.listHead)}>
          <Heading level={5} accessibilityLevel={2} color="secondary">
            Public data
          </Heading>
          {props.canEdit && (
            <IconButton
              size="sm"
              variant="ghost"
              label="Install custom catalog"
              tooltip="Install custom JSON catalog"
              icon={<IconPlus />}
              onClick={() => setInstalling(true)}
            />
          )}
        </div>
        <List density="compact">
          {ds.publicSources.map((s) => (
            <ListItem
              key={s.id}
              isSelected={source === s.id}
              onClick={() => openSource(s.id)}
              startContent={<StateDot state={s.state} label={s.statusLabel} />}
              label={<Text maxLines={1}>{s.name}</Text>}
            />
          ))}
          {ds.invalid.length > 0 && (
            <ListItem
              onClick={() => props.onSource("")}
              startContent={<StateDot state="failed" label="Not valid" />}
              label={<Text maxLines={1}>{ds.invalid.length === 1 ? "1 invalid file" : `${ds.invalid.length} invalid files`}</Text>}
            />
          )}
        </List>

        <div {...stylex.props(styles.listHead)}>
          <Heading level={5} accessibilityLevel={2} color="secondary">
            Connections &amp; OAuth
          </Heading>
          <Button size="sm" variant="ghost" label="All" onClick={() => props.onSource("")} />
        </div>
        <List density="compact">
          {ds.connectedSources.map((s) => (
            <ListItem
              key={s.id}
              isSelected={source === s.id}
              onClick={() => openSource(s.id)}
              startContent={<StateDot state={s.state} label={s.statusLabel} />}
              label={<Text maxLines={1}>{s.name}</Text>}
            />
          ))}
        </List>

        <div {...stylex.props(styles.listHead)}>
          <Heading level={5} accessibilityLevel={2} color="secondary">
            Your queries
          </Heading>
          <IconButton size="sm" variant="ghost" label="New query" tooltip="New query" icon={<IconPlus />} onClick={() => addQuery(first ? firstRows(first) : "")} />
        </div>
        <List density="compact">
          {queries.map((q) => (
            <ListItem
              key={q.id}
              isSelected={source === null && !table && open?.id === q.id}
              onClick={() => openQuery(q.id)}
              label={<Text maxLines={1}>{q.name || "Untitled"}</Text>}
            />
          ))}
        </List>
      </aside>
      <section {...stylex.props(styles.main)}>
        {source !== null ? (
          activeSource ? (
            <SourceExplorerPane
              key={[activeSource.id, at?.schema, at?.table].join("|")}
              source={activeSource}
              at={at}
              canInstall={ds.offers.can_install}
              canEdit={props.canEdit}
              canConnect={props.canConnect ?? props.canEdit}
              connecting={ds.connecting}
              statusMsg={ds.statusMsg}
              onBack={() => props.onSource("")}
              onEnvironment={props.onEnvironment}
              onConnect={(it) => void ds.connectIntegration(it)}
              onDisconnect={(it) => void ds.disconnectIntegration(it)}
              onRemoveCatalog={ds.removeCatalog}
              onNodeMade={props.onNodeMade}
            />
          ) : source && !ds.loading ? (
            <div {...stylex.props(styles.center)}>
              <EmptyState
                isCompact
                title={`No data source ${source}`}
                description="This catalog or integration is not installed in this project."
                actions={<Button label="All data sources" onClick={() => props.onSource("")} />}
              />
            </div>
          ) : (
            <SourcesOverviewPane
              publicSources={ds.publicSources}
              connectedSources={ds.connectedSources}
              offers={ds.offers}
              find={find}
              onFind={setFind}
              invalid={ds.invalid}
              loading={ds.loading}
              canEdit={props.canEdit}
              canConnect={props.canConnect ?? props.canEdit}
              connecting={ds.connecting}
              onSelect={openSource}
              onConnect={(it) => void ds.connectIntegration(it)}
              onInstall={() => setInstalling(true)}
            />
          )
        ) : folder && place ? (
          (() => {
            const goes = { node: folder, nodes: project.nodes, canEdit: props.canEdit, canAdd: props.canAddFiles, onOpen: props.onTable, onOpenNode: props.onOpenNode, onAdd: (files: File[]) => props.onAddFiles(files, folder.name) };
            return place.file ? (
              <FilePane key={table} file={place.file} {...goes} />
            ) : (
              <FolderPane key={folder.name} {...goes} onAskAI={props.canPrompt ? props.onAskAI : undefined} onQuery={() => addQuery(firstRows(folder.name), folder.name)} />
            );
          })()
        ) : table ? (
          shown?.node.editable && !SNAPSHOT ? (
            <EditPane
              key={shown.key}
              node={shown.node}
              nodes={project.nodes}
              canEdit={props.canFill || given.includes(shown.node.name)}
              workbench={{ onOpen: props.onTable, onOpenNode: props.onOpenNode, onQuery: () => addQuery(firstRows(shown.key), shown.key) }}
            />
          ) : shown ? (
            <TablePane
              key={shown.key}
              table={shown}
              nodes={project.nodes}
              dark={dark}
              canPrompt={props.canPrompt}
              onTable={props.onTable}
              onOpenNode={props.onOpenNode}
              onQuery={() => addQuery(firstRows(shown.key), shown.key)}
            />
          ) : (
            <div {...stylex.props(styles.center)}>
              {node && (node.state === "running" || node.state === "queued") ? (
                <Spinner label={`Making ${table}`} />
              ) : (
              <EmptyState
                isCompact
                title={node ? `${table} has no table yet` : `No table ${table}`}
                description={node ? "Run the node: its rows show here once it returns a table." : "There is no node by that name."}
                actions={node ? <Button label="Show in graph" onClick={() => props.onOpenNode(node.name)} /> : undefined}
              />
              )}
            </div>
          )
        ) : open ? (
          <QueryPane
            key={open.id}
            query={open}
            dark={dark}
            canEdit={props.canEdit}
            onChange={(change) => setQueries((all) => withQuery(all, open.id, change))}
            onDelete={() => {
              const rest = queries.filter((q) => q.id !== open.id);
              setQueries(rest);
              setOpenId(rest[0]?.id ?? null);
            }}
            onNodeMade={props.onNodeMade}
          />
        ) : null}
      </section>
      {installing && (
        <InstallCatalogDialog
          onInstalled={(next, installedId, msg) => {
            ds.setCatalogs(next);
            setInstalling(false);
            props.onSource(installedId);
            void showToast({ body: msg, type: "info", isAutoHide: true, autoHideDuration: 3000 });
          }}
          onClose={() => setInstalling(false)}
        />
      )}
    </div>
  );
}

/** A query: its name, its text, and the rows it last ran to, every one of them as they scroll into view. */
function QueryPane(props: {
  query: SavedQuery;
  dark: boolean;
  canEdit: boolean;
  onChange: (change: Partial<Omit<SavedQuery, "id">>) => void;
  onDelete: () => void;
  onNodeMade: (name: string) => void;
}) {
  const { query: q, dark } = props;
  const [sort, setSort] = useState<Sort | null>(null);
  // Each press of Run reads the rows again, the same text or not.
  const [runs, setRuns] = useState(0);
  const [deleting, setDeleting] = useState(false);
  const [saving, setSaving] = useState(false);
  const asked = useAskedRows("", { sql: q.ran, where: [], sort }, runs, !!q.ran?.trim());
  const run = () => {
    setSort(null);
    setRuns((n) => n + 1);
    props.onChange({ ran: q.sql });
  };
  const answer = asked.table;
  return (
    <div {...stylex.props(styles.pane)}>
      <div {...stylex.props(styles.head)}>
        <TextInput
          size="sm"
          label="The query's name"
          isLabelHidden
          value={q.name}
          placeholder="Untitled"
          onChange={(name) => props.onChange({ name })}
          containerXstyle={styles.name}
        />
        <span {...stylex.props(styles.grow)} />
        <Button size="sm" variant="ghost" label="Delete" onClick={() => setDeleting(true)} />
      </div>
      <div {...stylex.props(styles.ask)}>
        <div
          {...stylex.props(styles.query)}
          onKeyDownCapture={(e) => {
            if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
              e.preventDefault();
              e.stopPropagation();
              run();
            }
          }}
        >
          <CodeEditor value={q.sql} onChange={(sql) => props.onChange({ sql })} dark={dark} activeLine={false} extensions={QUERY} />
        </div>
        <div {...stylex.props(styles.row)}>
          <Button size="sm" variant="primary" label="Run query" isDisabled={!q.sql.trim()} isLoading={asked.loading} onClick={run} />
          {props.canEdit && <Button size="sm" label="Save as node" isDisabled={!q.sql.trim()} tooltip="Make the query a SQL node of the graph" onClick={() => setSaving(true)} />}
          <Text type="supporting" color="secondary" maxLines={1}>
            DuckDB · every table node is a view · {MOD}Enter
          </Text>
        </div>
      </div>
      {asked.error && (
        <Banner
          status="error"
          title={
            <Text type="code" wordBreak="break-word" xstyle={styles.pre}>
              {asked.error}
            </Text>
          }
          endContent={<CopyButton text={asked.error} label="Copy error" />}
        />
      )}
      {answer ? (
        <>
          <RowsTable columns={answer.columns} source={answer.source} resetKey={answer.sql} sort={sort} onSort={(column) => setSort(nextSort(sort, column))} />
          <div {...stylex.props(styles.foot)}>
            <Text type="supporting" color="secondary" maxLines={1} hasTabularNumbers xstyle={styles.grow}>
              {`${fmtNum(answer.total)} row${answer.total === 1 ? "" : "s"} · ${answer.columns.length} columns`}
              {sort ? ` · by ${sort.column}${sort.desc ? ", largest first" : ""}` : ""}
              {q.ran !== q.sql ? " · the text has changed since it ran" : ""}
            </Text>
            <DownloadMenu
              small
              up
              label="Download"
              title="Download every row of the query's result"
              groups={[{ title: "Every row", items: tableItems((f) => saveQuery(answer.sql, f), answer.total) }]}
            />
          </div>
        </>
      ) : asked.loading ? (
        <div {...stylex.props(styles.center)}>
          <Spinner aria-label="Running the query" />
        </div>
      ) : !asked.error ? (
        <div {...stylex.props(styles.center)}>
          <EmptyState isCompact title="Not run yet" description={`Run the query (${MOD}Enter) to see its rows.`} />
        </div>
      ) : null}
      <AlertDialog
        isOpen={deleting}
        onOpenChange={setDeleting}
        title={`Delete ${q.name || "this query"}?`}
        description="The query is kept by this browser alone: once deleted it cannot be had back."
        actionLabel="Delete"
        onAction={() => {
          setDeleting(false);
          props.onDelete();
        }}
      />
      {saving && <SaveAsNode sql={q.sql} suggested={q.name} onClose={() => setSaving(false)} onSaved={props.onNodeMade} />}
    </div>
  );
}

/** A node's name from a query's: lower case, words joined by `_`, starting with a letter. */
const nodeName = (name: string) =>
  name
    .toLowerCase()
    .replace(/[^a-z0-9_]+/g, "_")
    .replace(/^[^a-z_]+|_+$/g, "");

/** A query made a SQL node: its name and a line on what it makes; the graph shows it once it is made. */
function SaveAsNode(props: { sql: string; suggested: string; onClose: () => void; onSaved: (name: string) => void }) {
  const [name, setName] = useState(() => nodeName(props.suggested));
  const [description, setDescription] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async () => {
    if (!name || busy) return;
    setErr(null);
    setBusy(true);
    try {
      const head = description.trim() ? `-- ${description.trim().replace(/\s*\n\s*/g, " ")}\n` : "";
      await api.create({ name, kind: "sql", deps: [], description, source: `${head}${props.sql.trim().replace(/;+\s*$/, "")}\n` });
      props.onSaved(name);
    } catch (e) {
      setBusy(false);
      setErr((e as Error).message);
    }
  };
  return (
    <AppDialog
      title="Save as node"
      subtitle="The query becomes a SQL node: its rows are kept, and other nodes and views can read them."
      onClose={props.onClose}
      onSubmit={submit}
      footer={(formId) => (
        <>
          <Button variant="ghost" label="Cancel" onClick={props.onClose} />
          <Button variant="primary" type="submit" form={formId} label="Save" isDisabled={!name} isLoading={busy} />
        </>
      )}
    >
      <VStack gap={4}>
        {err && <Banner status="error" title="Couldn't make the node" description={err} />}
        <TextInput
          label="Name"
          hasAutoFocus
          hasSpellCheck={false}
          autoCapitalize="none"
          autoComplete="off"
          value={name}
          placeholder="sector_returns"
          description={`The file is nodes/${name || "name"}.sql; other nodes read it by this name.`}
          onChange={(v) => setName(v.toLowerCase().replace(/[^a-z0-9_]/g, "_"))}
        />
        <TextInput label="Description" value={description} placeholder="What this node produces" onChange={setDescription} />
      </VStack>
    </AppDialog>
  );
}

/**
 * One table: what it is, what it is built from and what reads it, its rows
 * as the inspector's Data tab shows them, and beside them a panel of its
 * columns (with what its Parquet footers say: no row is read), which folds
 * away to give the rows the width. A table output of a node
 * with several names the node's outputs that are JSON, each shown on asking.
 */
function TablePane(props: {
  table: DataTable;
  nodes: GraphNode[];
  dark: boolean;
  canPrompt: boolean;
  onTable: (table: string) => void;
  onOpenNode: (name: string) => void;
  onQuery: () => void;
}) {
  const { table, nodes } = props;
  const { node, part } = table;
  // The columns' panel, kept as it was left: open beside the rows where both fit, folded at first where it would take
  // the rows' room (under them on a narrow window, or beside them on a small one). Each has its own choice.
  const roomy = useMediaQuery("(min-width: 1400px)");
  const stacked = useMediaQuery("(max-width: 1100px)");
  const [wide, setWide] = usePersisted<Kept>("exuvia-data-columns", "open", KEPT);
  const [small, setSmall] = usePersisted<Kept>("exuvia-data-columns-small", "closed", KEPT);
  const [columns, setColumns] = roomy ? [wide, setWide] : [small, setSmall];
  // The node's JSON output open over the page, if one is.
  const [json, setJson] = useState<string | null>(null);
  const from = node.deps;
  const into = nodes.filter((n) => n.deps.includes(node.name)).map((n) => n.name);
  const tables = new Set(nodes.filter(isTableNode).map((n) => n.name));
  const chip = (name: string) => (
    <Button
      key={name}
      size="sm"
      variant="secondary"
      label={name}
      tooltip={tables.has(name) ? `Open ${name}` : `Show ${name} in the graph`}
      onClick={() => (tables.has(name) ? props.onTable(name) : props.onOpenNode(name))}
    >
      <Text type="code" color="inherit">
        {name}
      </Text>
    </Button>
  );
  const facts = [
    node.kind === "sql" ? "SQL node" : "Python node",
    table.rows != null ? `${fmtNum(table.rows)} rows` : null,
    node.finished_at ? `ran ${ago(node.finished_at)}` : null,
  ].filter(Boolean);
  const others = part !== null ? jsonParts(node) : [];
  // This table alone: no picker between the node's outputs, each table being one of the list's.
  const output: OutputPart = { parts: [], shown: part, pick: () => {} };
  return (
    <div {...stylex.props(styles.pane)}>
      <div {...stylex.props(styles.head, styles.tableHead)}>
        <div {...stylex.props(styles.titleRow)}>
          <StateDot state={node.state} />
          <Heading level={4} accessibilityLevel={2} xstyle={styles.title}>
            <Text type="code" color="inherit" maxLines={1}>
              {table.key}
            </Text>
          </Heading>
          <span {...stylex.props(styles.grow)} />
          <Button size="sm" variant="primary" label="Query this table" onClick={props.onQuery} />
          <Button size="sm" label="Show in graph" onClick={() => props.onOpenNode(node.name)} />
        </div>
        <Text type="supporting" color="secondary" maxLines={2}>
          {[node.description, facts.join(" · ")].filter(Boolean).join(" · ")}
        </Text>
        {(from.length > 0 || into.length > 0) && (
          <HStack gap={2} vAlign="center" wrap="wrap">
            {from.length > 0 && (
              <>
                <Text type="supporting" color="secondary">
                  Built from
                </Text>
                {from.map(chip)}
              </>
            )}
            {into.length > 0 && (
              <>
                <Text type="supporting" color="secondary" xstyle={from.length > 0 && styles.gapBefore}>
                  Read by
                </Text>
                {into.map(chip)}
              </>
            )}
          </HStack>
        )}
        {others.length > 0 && (
          <HStack gap={2} vAlign="center" wrap="wrap">
            <Text type="supporting" color="secondary">
              {`${node.name} also returns`}
            </Text>
            {others.map((p) => (
              <Button key={p} size="sm" variant="ghost" label={`${p} (JSON)`} tooltip={`Show ${node.name}.${p}: JSON, not in SQL`} onClick={() => setJson(p)}>
                <HStack gap={1} vAlign="center">
                  <Text type="code" color="inherit">
                    {p}
                  </Text>
                  <Text type="supporting" color="secondary">
                    JSON
                  </Text>
                </HStack>
              </Button>
            ))}
          </HStack>
        )}
      </div>
      <div {...stylex.props(styles.body, !!node.chart && styles.bodyCharted)}>
        <div {...stylex.props(styles.rows)}>
          <DataTab node={node} dark={props.dark} canPrompt={props.canPrompt} output={output} />
        </div>
        {columns === "open" ? (
          <ColumnsPanel node={node} part={part} onClose={() => setColumns("closed")} />
        ) : (
          <div {...stylex.props(styles.rail)}>
            {stacked ? (
              <Button size="sm" variant="ghost" label="Columns" tooltip="Each column's type, range and missing values" icon={<span {...stylex.props(styles.turn)}><IconChevronLeft /></span>} onClick={() => setColumns("open")} />
            ) : (
              <IconButton size="sm" variant="ghost" label="Show the columns" tooltip="Show the columns" icon={<IconChevronLeft />} onClick={() => setColumns("open")} />
            )}
          </div>
        )}
      </div>
      {json !== null && (
        <AppDialog title={`${node.name}.${json}`} subtitle={`One of ${node.name}'s outputs, beside its tables`} width={720} onClose={() => setJson(null)}>
          <div {...stylex.props(styles.json)}>
            <DataTab node={node} dark={props.dark} canPrompt={false} output={{ parts: [], shown: json, pick: () => {} }} />
          </div>
        </AppDialog>
      )}
    </div>
  );
}

/**
 * A table's columns, down the right of its rows: each one's type, missing
 * values, least and greatest value and size on disk, from its Parquet footers.
 */
function ColumnsPanel({ node, part, onClose }: { node: GraphNode; part: string | null; onClose: () => void }) {
  const { stats, failed } = useTableStatsRead(node, part);
  return (
    <aside {...stylex.props(styles.panel)} aria-label="Columns">
      <div {...stylex.props(styles.panelHead)}>
        <Heading level={5} accessibilityLevel={3}>
          Columns
        </Heading>
        {stats && (
          <Text type="supporting" color="secondary" hasTabularNumbers>
            {fmtNum(stats.columns.length)}
          </Text>
        )}
        <span {...stylex.props(styles.grow)} />
        <IconButton size="sm" variant="ghost" label="Hide the columns" tooltip="Hide the columns" icon={<span {...stylex.props(styles.turn)}><IconChevronRight /></span>} onClick={onClose} />
      </div>
      <div {...stylex.props(styles.panelBody)}>
        {stats ? (
          <List density="compact">
            {stats.columns.map((c) => {
              const range = c.min == null && c.max == null ? null : `${shownValue(c.min)} to ${shownValue(c.max)}`;
              return (
                <ListItem
                  key={c.name}
                  align="first-line"
                  label={
                    <Text type="code" maxLines={1}>
                      {c.name}
                    </Text>
                  }
                  description={
                    <Text type="supporting" color="secondary" hasTabularNumbers maxLines={2}>
                      {/* Each fact wraps whole: a date is not broken at its hyphens. */}
                      {[c.type.toLowerCase(), c.nulls ? `${fmtNum(c.nulls)} missing` : null, range]
                        .filter((f): f is string => !!f)
                        .map((f, i) => (
                          <span key={i}>
                            {i > 0 && " · "}
                            <span {...stylex.props(styles.whole)}>{f}</span>
                          </span>
                        ))}
                    </Text>
                  }
                  endContent={
                    <Text type="supporting" color="secondary" hasTabularNumbers>
                      {fmtBytes(c.bytes)}
                    </Text>
                  }
                />
              );
            })}
          </List>
        ) : failed ? (
          <EmptyState isCompact title="Couldn't read the columns" description="Run the node again, or reload the page." />
        ) : (
          <div {...stylex.props(styles.center)}>
            <Spinner aria-label="Reading the columns" />
          </div>
        )}
      </div>
    </aside>
  );
}

const rule = {
  borderBottomWidth: "1px",
  borderBottomStyle: "solid",
  borderBottomColor: colorVars["--color-border"],
} as const;

const styles = stylex.create({
  page: {
    display: "grid",
    gridTemplateColumns: { default: "260px minmax(0, 1fr)", [NARROW]: "minmax(0, 1fr)" },
    gridTemplateRows: { default: "minmax(0, 1fr)", [NARROW]: "auto minmax(0, 1fr)" },
    flexGrow: 1,
    minWidth: 0,
    minHeight: 0,
  },
  list: {
    display: "flex",
    flexDirection: "column",
    gap: spacingVars["--spacing-3"],
    minHeight: 0,
    maxHeight: { default: "none", [NARROW]: "min(220px, 22dvh)" },
    overflow: "auto",
    padding: spacingVars["--spacing-2"],
    backgroundColor: colorVars["--color-background-surface"],
    borderInlineEndWidth: { default: "1px", [NARROW]: 0 },
    borderInlineEndStyle: "solid",
    borderInlineEndColor: colorVars["--color-border"],
    borderBottomWidth: { default: 0, [NARROW]: "1px" },
    borderBottomStyle: "solid",
    borderBottomColor: colorVars["--color-border"],
  },
  listTitle: { paddingInline: spacingVars["--spacing-2"], paddingBlock: spacingVars["--spacing-1"] },
  listHead: {
    display: "flex",
    alignItems: "center",
    justifyContent: "space-between",
    paddingInlineStart: spacingVars["--spacing-2"],
    paddingTop: spacingVars["--spacing-2"],
    borderTopWidth: "1px",
    borderTopStyle: "solid",
    borderTopColor: colorVars["--color-border"],
  },
  listFirst: { borderTopWidth: 0, paddingTop: 0 },
  listNote: { paddingInline: spacingVars["--spacing-2"] },
  main: { display: "flex", flexDirection: "column", minWidth: 0, minHeight: 0 },
  // On a narrow window it scrolls once its rows are down to their least height.
  pane: { display: "flex", flexDirection: "column", flexGrow: 1, minWidth: 0, minHeight: 0, overflowY: { default: "visible", [NARROW]: "auto" } },
  head: {
    display: "flex",
    alignItems: "center",
    gap: spacingVars["--spacing-2"],
    flexShrink: 0,
    paddingBlock: spacingVars["--spacing-2"],
    paddingInline: spacingVars["--spacing-4"],
    backgroundColor: colorVars["--color-background-surface"],
    ...rule,
  },
  // A table's head: its name and actions, what it is, its lineage.
  tableHead: { flexDirection: "column", alignItems: "stretch", paddingBlock: spacingVars["--spacing-3"] },
  titleRow: { display: "flex", flexWrap: "wrap", alignItems: "center", gap: spacingVars["--spacing-2"], minWidth: 0 },
  title: { minWidth: 0 },
  gapBefore: { marginInlineStart: spacingVars["--spacing-2"] },
  // A table's rows, and its columns beside them (under them on a narrow window).
  body: {
    display: "grid",
    gridTemplateColumns: { default: "minmax(0, 1fr) auto", [NARROW]: "minmax(0, 1fr)" },
    gridTemplateRows: { default: "minmax(0, 1fr)", [NARROW]: "minmax(0, 1fr) auto" },
    flexGrow: 1,
    minWidth: 0,
    // Stacked, the rows keep a height to be read at, and the pane scrolls.
    minHeight: { default: 0, [NARROW]: "420px" },
  },
  // With a chart over them.
  bodyCharted: { minHeight: { default: 0, [NARROW]: "680px" } },
  rows: { display: "flex", flexDirection: "column", minWidth: 0, minHeight: 0 },
  panel: {
    display: "flex",
    flexDirection: "column",
    width: { default: "320px", [NARROW]: "auto" },
    minHeight: 0,
    maxHeight: { default: "none", [NARROW]: "35vh" },
    backgroundColor: colorVars["--color-background-surface"],
    borderInlineStartWidth: { default: "1px", [NARROW]: 0 },
    borderInlineStartStyle: "solid",
    borderInlineStartColor: colorVars["--color-border"],
    borderTopWidth: { default: 0, [NARROW]: "1px" },
    borderTopStyle: "solid",
    borderTopColor: colorVars["--color-border"],
  },
  panelHead: {
    display: "flex",
    alignItems: "center",
    gap: spacingVars["--spacing-2"],
    flexShrink: 0,
    minHeight: "40px",
    paddingInlineStart: spacingVars["--spacing-4"],
    paddingInlineEnd: spacingVars["--spacing-2"],
    ...rule,
  },
  panelBody: { flexGrow: 1, minHeight: 0, overflow: "auto", padding: spacingVars["--spacing-2"] },
  whole: { whiteSpace: "nowrap" },
  // Under the rows, the panel's chevrons point down to fold it and up to open it.
  turn: { display: "block", transform: { default: "none", [NARROW]: "rotate(90deg)" } },
  // The folded panel: its one button, down the rows' edge (under them on a narrow window).
  rail: {
    display: "flex",
    flexDirection: "column",
    alignItems: "center",
    paddingBlock: spacingVars["--spacing-2"],
    paddingInline: spacingVars["--spacing-1"],
    backgroundColor: colorVars["--color-background-surface"],
    borderInlineStartWidth: { default: "1px", [NARROW]: 0 },
    borderInlineStartStyle: "solid",
    borderInlineStartColor: colorVars["--color-border"],
    borderTopWidth: { default: 0, [NARROW]: "1px" },
    borderTopStyle: "solid",
    borderTopColor: colorVars["--color-border"],
  },
  name: { flexGrow: 1, maxWidth: "360px" },
  grow: { flexGrow: 1, minWidth: 0 },
  ask: {
    display: "flex",
    flexDirection: "column",
    gap: spacingVars["--spacing-2"],
    flexShrink: 0,
    paddingBlock: spacingVars["--spacing-3"],
    paddingInline: spacingVars["--spacing-4"],
    ...rule,
  },
  // The query: an editor some lines tall, which its corner drags taller.
  query: {
    display: "flex",
    flexDirection: "column",
    height: { default: "180px", [NARROW]: "112px" },
    minHeight: "64px",
    maxHeight: "60vh",
    overflow: "hidden",
    resize: "vertical",
    borderWidth: "1px",
    borderStyle: "solid",
    borderColor: { default: colorVars["--color-border-emphasized"], ":focus-within": colorVars["--color-accent"] },
    borderRadius: radiusVars["--radius-element"],
  },
  row: { display: "flex", flexWrap: "wrap", alignItems: "center", gap: spacingVars["--spacing-2"] },
  pre: { whiteSpace: "pre-wrap" },
  // A JSON output in its dialog: the Data tab's view of it, some lines tall.
  json: { display: "flex", flexDirection: "column", height: "60vh" },
  center: { display: "grid", placeItems: "center", flexGrow: 1, padding: spacingVars["--spacing-6"] },
  // The bar under the rows: how many, and Download.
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
});
