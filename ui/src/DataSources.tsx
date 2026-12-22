import { useCallback, useEffect, useMemo, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars, radiusVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { AlertDialog } from "@astryxdesign/core/AlertDialog";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Code } from "@astryxdesign/core/Code";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { List, ListItem } from "@astryxdesign/core/List";
import { Spinner } from "@astryxdesign/core/Spinner";
import { Switch } from "@astryxdesign/core/Switch";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { TextInput } from "@astryxdesign/core/TextInput";
import { useToast } from "@astryxdesign/core/Toast";
import { VStack } from "@astryxdesign/core/VStack";
import {
  api,
  HUB_PROJECT,
  integrationApi,
  type CatalogBrowseResult,
  type CatalogList,
  type DataCatalog,
  type InvalidCatalog,
  type ProjectIntegration,
} from "./api";
import { IconChevronLeft, IconCopy, IconLayers, IconPlug, IconPlus } from "./icons";
import { runIntegrationConnect } from "./integrationRunner";
import { DataTable } from "./NodeOutput";
import { failed } from "./toast";
import { AppDialog } from "./ui/AppDialog";
import { StateDot } from "./ui/state";

/** A unified external data source: a public/authenticated catalog, an OAuth integration, or both paired together. */
interface DataSourceItem {
  id: string;
  name: string;
  description: string;
  group: "public" | "connected";
  catalog?: DataCatalog;
  integration?: ProjectIntegration;
  state: "ready" | "failed" | "none";
  statusLabel: string;
  broken: boolean;
}

function isIntegrationBroken(it: ProjectIntegration): boolean {
  return Boolean(it.needs_reconnect ?? (it.connected && (it.expired || it.refresh_error)));
}

/** For tests: merge project data catalogs and hub OAuth integrations into a unified list without duplicating paired entries. */
export function mergeDataSources(catalogs: DataCatalog[], integrations: ProjectIntegration[]): DataSourceItem[] {
  const byIntegrationId = new Map(integrations.map((it) => [it.id, it]));
  const claimed = new Set<string>();
  const out: DataSourceItem[] = [];

  for (const cat of catalogs) {
    const paired = cat.integration_id ? byIntegrationId.get(cat.integration_id) : undefined;
    if (paired) claimed.add(paired.id);

    const group: "public" | "connected" = cat.auth === "none" && !paired ? "public" : "connected";
    const broken = paired ? isIntegrationBroken(paired) : false;

    let state: "ready" | "failed" | "none" = "none";
    let statusLabel = "Needs setup";
    if (broken) {
      state = "failed";
      statusLabel = "Needs reconnect";
    } else if (cat.ready) {
      state = "ready";
      if (paired?.connected && paired.account) {
        statusLabel = `Connected as ${paired.account}`;
      } else if (group === "public" && cat.table_count > 0) {
        statusLabel = `${cat.table_count} ${cat.table_count === 1 ? "dataset" : "datasets"}`;
      } else {
        statusLabel = "Ready";
      }
    } else if (paired?.connected) {
      state = "none";
      statusLabel = cat.missing_env.length ? `Needs ${cat.missing_env.join(", ")}` : "Connected · needs setup";
    } else if (paired) {
      state = "none";
      statusLabel = cat.missing_env.length ? `Connect OAuth · needs ${cat.missing_env.join(", ")}` : "Not connected";
    } else if (cat.missing_env.length) {
      state = "none";
      statusLabel = `Needs ${cat.missing_env.join(", ")}`;
    }

    out.push({
      id: cat.id,
      name: cat.name,
      description: cat.description || paired?.description || "",
      group,
      catalog: cat,
      integration: paired,
      state,
      statusLabel,
      broken,
    });
  }

  for (const it of integrations) {
    if (claimed.has(it.id)) continue;
    const broken = isIntegrationBroken(it);
    const state: "ready" | "failed" | "none" = broken ? "failed" : it.connected ? "ready" : "none";
    const statusLabel = broken
      ? "Needs reconnect"
      : it.connected
        ? it.account
          ? `Connected as ${it.account}`
          : "Connected"
        : "Not connected";
    out.push({
      id: it.id,
      name: it.name,
      description: it.description || `Sets os.environ["${it.env_var}"]`,
      group: "connected",
      integration: it,
      state,
      statusLabel,
      broken,
    });
  }

  const rank = (s: DataSourceItem) => (s.broken ? 0 : s.state === "ready" ? 1 : 2);
  return out.sort((a, b) => rank(a) - rank(b) || a.name.localeCompare(b.name));
}

function useCopySnippet() {
  const showToast = useToast();
  return (text: string, label: string) => {
    void navigator.clipboard
      ?.writeText(text)
      .then(() => {
        void showToast({ body: `${label} copied`, type: "info", isAutoHide: true, autoHideDuration: 3000 });
      })
      .catch(() => {
        void showToast({ body: `Could not copy ${label.toLowerCase()}`, type: "error", isAutoHide: true, autoHideDuration: 3000 });
      });
  };
}

function suggestNodeName(schema: string | undefined, table: string | undefined): string {
  const raw = `${schema ?? ""}_${table ?? ""}`
    .toLowerCase()
    .replace(/[^a-z0-9_]+/g, "_")
    .replace(/^_+|_+$/g, "");
  const clean = raw.replace(/^[^a-z]+/, "");
  return (clean || "catalog_table").slice(0, 48);
}

function integrationDetail(it: ProjectIntegration, connectingId: string | null, statusMsg: string): string {
  if (connectingId === it.id && statusMsg) return statusMsg;
  if (it.connected && it.expired && it.refresh_error) {
    return `Expired · automatic refresh failed (${it.refresh_error}) · reconnect to restore os.environ["${it.env_var}"]`;
  }
  if (it.connected && it.expired) {
    return `Token expired · withheld from runs · reconnect to restore os.environ["${it.env_var}"]`;
  }
  if (it.connected && it.refresh_error) {
    return `Automatic refresh failed (${it.refresh_error}) · reconnect to renew os.environ["${it.env_var}"]`;
  }
  if (it.connected) {
    return `${it.account ? `Connected as ${it.account} · ` : "Connected · "}os.environ["${it.env_var}"]`;
  }
  return it.description || `Sets os.environ["${it.env_var}"]`;
}

const NO_CATALOGS: CatalogList = { catalogs: [], invalid: [] };

/** Shared hook loading both project data catalogs and hub OAuth integrations. */
export function useDataSources(refreshKey?: unknown, onEnvChanged?: () => void) {
  const showToast = useToast();
  const [{ catalogs, invalid }, setCatalogs] = useState<CatalogList>(NO_CATALOGS);
  const [integrations, setIntegrations] = useState<ProjectIntegration[]>([]);
  const [loading, setLoading] = useState(true);
  const [connecting, setConnecting] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState("");

  const reload = useCallback(() => {
    let alive = true;
    setLoading(true);
    const catReq = api.catalogs().catch(() => NO_CATALOGS);
    const intReq = HUB_PROJECT
      ? integrationApi.project().then(
          (list) => list,
          () => [] as ProjectIntegration[],
        )
      : Promise.resolve([] as ProjectIntegration[]);
    Promise.all([catReq, intReq]).then(([cats, ints]) => {
      if (!alive) return;
      setCatalogs(cats);
      setIntegrations(ints);
      setLoading(false);
    });
    return () => {
      alive = false;
    };
  }, []);

  useEffect(() => reload(), [reload, refreshKey]);

  const sources = useMemo(() => mergeDataSources(catalogs, integrations), [catalogs, integrations]);
  const publicSources = useMemo(() => sources.filter((s) => s.group === "public"), [sources]);
  const connectedSources = useMemo(() => sources.filter((s) => s.group === "connected"), [sources]);

  const connectIntegration = async (item: ProjectIntegration) => {
    setConnecting(item.id);
    setStatusMsg("Starting sign-in…");
    try {
      const updated = await runIntegrationConnect(item, setStatusMsg);
      setIntegrations(updated);
      onEnvChanged?.();
      api
        .catalogs()
        .then(setCatalogs)
        .catch(() => {});
      void showToast({ body: `Connected ${item.name}`, type: "info", isAutoHide: true, autoHideDuration: 4000 });
    } catch (e) {
      failed(`Couldn't connect ${item.name}`)(e);
    } finally {
      setConnecting(null);
      setStatusMsg("");
    }
  };

  const disconnectIntegration = async (item: ProjectIntegration) => {
    setConnecting(item.id);
    try {
      const updated = await integrationApi.disconnect(item.id);
      setIntegrations(updated);
      onEnvChanged?.();
      api
        .catalogs()
        .then(setCatalogs)
        .catch(() => {});
      void showToast({ body: `Disconnected ${item.name}`, type: "info", isAutoHide: true, autoHideDuration: 4000 });
    } catch (e) {
      failed(`Couldn't disconnect ${item.name}`)(e);
    } finally {
      setConnecting(null);
    }
  };

  const removeCatalog = async (cat: DataCatalog) => {
    try {
      const res = await api.removeCatalog(cat.id);
      setCatalogs(res);
      void showToast({ body: `Removed catalog ${cat.name}`, type: "info", isAutoHide: true, autoHideDuration: 3000 });
      return true;
    } catch (e) {
      failed(`Could not remove ${cat.name}`)(e);
      return false;
    }
  };

  return {
    sources,
    publicSources,
    connectedSources,
    invalid,
    loading,
    connecting,
    statusMsg,
    setCatalogs,
    connectIntegration,
    disconnectIntegration,
    removeCatalog,
  };
}

/** Dialog for installing a custom declarative JSON catalog into catalogs/<id>.json. */
export function InstallCatalogDialog({
  onInstalled,
  onClose,
}: {
  onInstalled: (list: CatalogList, installedId: string, message: string) => void;
  onClose: () => void;
}) {
  const [manifestJson, setManifestJson] = useState("");
  const [busy, setBusy] = useState(false);

  const installJson = async () => {
    const raw = manifestJson.trim();
    if (!raw) return;
    let parsed: unknown;
    try {
      parsed = JSON.parse(raw);
    } catch (e) {
      failed("Catalog JSON is not valid")(e);
      return;
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      failed("Catalog JSON must be an object")(new Error("Expected a JSON object."));
      return;
    }
    setBusy(true);
    try {
      const res = await api.installCatalog({ manifest: parsed as Record<string, unknown> });
      onInstalled(res, res.installed.id, `Installed catalog ${res.installed.name}`);
    } catch (e) {
      failed("Could not install catalog manifest")(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <AppDialog
      title="Install data catalog plugin"
      subtitle="Save a declarative catalog manifest into catalogs/<id>.json so SQL nodes can attach it by name."
      purpose="form"
      width={600}
      onClose={onClose}
      footer={
        <HStack gap={2}>
          <Button label="Cancel" isDisabled={busy} onClick={onClose} />
          <Button
            label="Install catalog"
            variant="primary"
            isDisabled={busy || !manifestJson.trim()}
            isLoading={busy}
            onClick={() => void installJson()}
          />
        </HStack>
      }
    >
      <VStack gap={3}>
        <TextArea
          label="Declarative catalog JSON"
          value={manifestJson}
          onChange={setManifestJson}
          placeholder='{"schema_version": 1, "id": "my_s3", "name": "My S3 Data", "kind": "declarative", "tables": [{"name": "events", "uri": "s3://my-bucket/events.parquet"}]}'
          rows={8}
        />
      </VStack>
    </AppDialog>
  );
}

/** The files in the project's `catalogs/` that are not valid manifests, each with why. */
function InvalidCatalogs({ files }: { files: InvalidCatalog[] }) {
  return (
    <Banner
      status="warning"
      title={files.length === 1 ? "A catalog file is not valid" : `${files.length} catalog files are not valid`}
      description="Until a file is fixed, a SQL node that attaches its catalog fails."
      collapsible={false}
    >
      <List hasDividers density="compact">
        {files.map((f) => (
          <ListItem
            key={f.file}
            label={<Code xstyle={styles.wrap}>{f.file}</Code>}
            description={
              <Text type="supporting" color="secondary" xstyle={styles.wrap}>
                {f.error}
              </Text>
            }
          />
        ))}
      </List>
    </Banner>
  );
}

/** Full-width overview of Public data catalogs and Connected / OAuth sources inside the Data tab. */
export function SourcesOverviewPane({
  publicSources,
  connectedSources,
  invalid,
  loading,
  canEdit,
  connecting,
  onSelect,
  onConnect,
  onInstall,
}: {
  publicSources: DataSourceItem[];
  connectedSources: DataSourceItem[];
  invalid: InvalidCatalog[];
  loading: boolean;
  canEdit: boolean;
  connecting: string | null;
  onSelect: (id: string) => void;
  onConnect: (item: ProjectIntegration) => void;
  onInstall: () => void;
}) {
  return (
    <div {...stylex.props(styles.pane)}>
      <div {...stylex.props(styles.head)}>
        <VStack gap={1} xstyle={styles.grow}>
          <Heading level={3} accessibilityLevel={1}>
            Data sources
          </Heading>
          <Text type="supporting" color="secondary">
            Browse public datasets, connect OAuth accounts, or install custom JSON catalogs — then pull tables into your graph as live views (<Code>-- store: view</Code>) or stored Parquet.
          </Text>
        </VStack>
        {canEdit && <Button size="sm" variant="secondary" icon={<IconPlus />} label="Install catalog" onClick={onInstall} />}
      </div>
      <div {...stylex.props(styles.scroll)}>
        {loading && publicSources.length === 0 && connectedSources.length === 0 ? (
          <HStack gap={2} vAlign="center">
            <Spinner aria-label="Loading data sources…" />
            <Text type="supporting" color="secondary">
              Loading data sources…
            </Text>
          </HStack>
        ) : (
          <VStack gap={6} xstyle={styles.maxWidth}>
            <VStack gap={2}>
              <VStack gap={1}>
                <Heading level={4} accessibilityLevel={2}>
                  Public data
                </Heading>
                <Text type="supporting" color="secondary">
                  Open S3, Hugging Face, and custom declarative catalogs ready to browse and attach with zero credentials.
                </Text>
              </VStack>
              {invalid.length > 0 && <InvalidCatalogs files={invalid} />}
              {publicSources.length > 0 ? (
                <List hasDividers>
                  {publicSources.map((s) => (
                    <ListItem
                      key={s.id}
                      onClick={() => onSelect(s.id)}
                      startContent={<StateDot state={s.state} label={s.statusLabel} />}
                      label={
                        <HStack gap={2} vAlign="center" wrap="wrap">
                          <Text weight="medium">{s.name}</Text>
                          {s.catalog && <Code>{s.catalog.attach_line}</Code>}
                        </HStack>
                      }
                      description={
                        <Text type="supporting" color="secondary">
                          {s.description}
                        </Text>
                      }
                      endContent={
                        <Button
                          size="sm"
                          variant="secondary"
                          label="Browse"
                          onClick={() => onSelect(s.id)}
                        />
                      }
                    />
                  ))}
                </List>
              ) : (
                <Text type="supporting" color="secondary">
                  No public catalogs installed yet.
                </Text>
              )}
            </VStack>

            <VStack gap={2}>
              <VStack gap={1}>
                <Heading level={4} accessibilityLevel={2}>
                  Connections &amp; OAuth
                </Heading>
                <Text type="supporting" color="secondary">
                  Authenticated cloud warehouses, REST catalogs, and OAuth 2.0 accounts shared across this project&apos;s runs.
                </Text>
              </VStack>
              {connectedSources.length > 0 ? (
                <List hasDividers>
                  {connectedSources.map((s) => (
                    <ListItem
                      key={s.id}
                      onClick={() => onSelect(s.id)}
                      startContent={<StateDot state={s.state} label={s.statusLabel} />}
                      label={
                        <HStack gap={2} vAlign="center" wrap="wrap">
                          <Text weight="medium">{s.name}</Text>
                          <Text type="supporting" color="secondary">
                            {s.statusLabel}
                          </Text>
                        </HStack>
                      }
                      description={
                        <Text type="supporting" color="secondary">
                          {s.description}
                        </Text>
                      }
                      endContent={
                        <HStack gap={1}>
                          {canEdit && s.integration && (!s.integration.connected || s.broken) && (
                            <Button
                              size="sm"
                              variant="primary"
                              label={s.broken ? "Reconnect" : "Connect"}
                              isDisabled={connecting !== null}
                              isLoading={connecting === s.integration.id}
                              onClick={() => onConnect(s.integration!)}
                            />
                          )}
                          <Button
                            size="sm"
                            variant="secondary"
                            label={s.catalog ? "Browse" : "Open"}
                            onClick={() => onSelect(s.id)}
                          />
                        </HStack>
                      }
                    />
                  ))}
                </List>
              ) : (
                <Text type="supporting" color="secondary">
                  No authenticated catalogs or OAuth integrations configured.
                </Text>
              )}
            </VStack>
          </VStack>
        )}
      </div>
    </div>
  );
}

/** Full-width interactive explorer for a single Data Source (catalog browsing, OAuth connect, env setup, and one-click view node creation). */
export function SourceExplorerPane({
  source,
  canEdit,
  connecting,
  statusMsg,
  onBack,
  onEnvironment,
  onConnect,
  onDisconnect,
  onRemoveCatalog,
  onNodeMade,
}: {
  source: DataSourceItem;
  canEdit: boolean;
  connecting: string | null;
  statusMsg: string;
  onBack: () => void;
  onEnvironment: (name?: string) => void;
  onConnect: (item: ProjectIntegration) => void;
  onDisconnect: (item: ProjectIntegration) => void;
  onRemoveCatalog: (cat: DataCatalog) => Promise<boolean>;
  onNodeMade: (name: string) => void;
}) {
  const copy = useCopySnippet();
  const showToast = useToast();
  const catalog = source.catalog;
  const integration = source.integration;

  const [schema, setSchema] = useState<string | undefined>(undefined);
  const [table, setTable] = useState<string | undefined>(undefined);
  const [browse, setBrowse] = useState<CatalogBrowseResult | null>(null);
  const [loading, setLoading] = useState(Boolean(catalog));
  const [error, setError] = useState<string | null>(null);
  const [bypassStorage, setBypassStorage] = useState(true);
  const [nodeName, setNodeName] = useState("");
  const [creating, setCreating] = useState(false);
  const [confirmDisconnect, setConfirmDisconnect] = useState(false);
  const [confirmRemove, setConfirmRemove] = useState(false);

  // Reset navigation when switching sources.
  useEffect(() => {
    setSchema(undefined);
    setTable(undefined);
    setBrowse(null);
    setError(null);
  }, [source.id]);

  // Load live catalog schemas / tables / preview rows.
  useEffect(() => {
    if (!catalog) {
      setLoading(false);
      return;
    }
    let alive = true;
    setLoading(true);
    setError(null);
    api
      .browseCatalog(catalog.id, { schema, table, limit: 20 })
      .then((res) => {
        if (!alive) return;
        setBrowse(res);
        if (res.level === "preview") {
          setNodeName(suggestNodeName(res.schema, res.table));
        }
      })
      .catch((e: Error) => {
        if (!alive) return;
        setError(e.message || "Could not browse catalog.");
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [catalog, catalog?.id, catalog?.ready, schema, table]);

  const activeSql = browse?.level === "preview" ? (bypassStorage ? browse.sql : browse.materialized_sql) ?? "" : "";

  const createNode = async () => {
    const cleanName = nodeName.trim();
    if (!cleanName || !activeSql || !catalog) return;
    setCreating(true);
    try {
      const desc = browse?.description || `Query ${browse?.qualified ?? catalog.name} via ${catalog.name}.`;
      const sourceText = `-- ${desc}\n${activeSql}`;
      await api.create({ name: cleanName, kind: "sql", deps: [], description: desc, source: sourceText });
      void showToast({
        body: `Created SQL node ${cleanName}${bypassStorage ? " (-- store: view)" : ""}`,
        type: "info",
        isAutoHide: true,
        autoHideDuration: 4000,
      });
      onNodeMade(cleanName);
    } catch (e) {
      failed(`Could not create node ${cleanName}`)(e);
    } finally {
      setCreating(false);
    }
  };

  const envStatus = catalog?.env_status ?? [];
  const templates = catalog?.templates ?? [];
  const broken = integration ? isIntegrationBroken(integration) : false;

  const envList = envStatus.length > 0 && (
    <List density="compact" hasDividers>
      {envStatus.map((v) => (
        <ListItem
          key={v.name}
          label={
            <HStack gap={2} vAlign="center" wrap="wrap">
              <StateDot state={v.is_set ? "ready" : v.required ? "failed" : "none"} label={v.is_set ? "Set" : "Not set"} />
              <Code>{v.name}</Code>
              <Text type="supporting" color="secondary">
                {v.required ? "Required" : "Optional"}
              </Text>
            </HStack>
          }
          description={
            v.description ? (
              <Text type="supporting" color="secondary">
                {v.description}
              </Text>
            ) : undefined
          }
          endContent={
            canEdit && !v.is_set ? (
              <Button size="sm" variant="secondary" label="Set" onClick={() => onEnvironment(v.name)} />
            ) : undefined
          }
        />
      ))}
    </List>
  );

  return (
    <div {...stylex.props(styles.pane)}>
      <div {...stylex.props(styles.head)}>
        <VStack gap={1} xstyle={styles.grow}>
          <HStack gap={2} vAlign="center" wrap="wrap">
            <Button size="sm" variant="ghost" icon={<IconChevronLeft />} label="All sources" onClick={onBack} />
            <StateDot state={source.state} label={source.statusLabel} />
            <Heading level={3} accessibilityLevel={1}>
              {source.name}
            </Heading>
            {catalog && <Code>{catalog.attach_line}</Code>}
            {!catalog && integration && <Code>{`os.environ["${integration.env_var}"]`}</Code>}
          </HStack>
          {source.description && (
            <Text type="supporting" color="secondary">
              {source.description}
            </Text>
          )}
        </VStack>
        <HStack gap={2} vAlign="center" wrap="wrap">
          {canEdit && integration && (
            <Button
              size="sm"
              variant={!integration.connected || broken ? "primary" : "secondary"}
              label={integration.connected ? "Reconnect" : `Connect ${integration.name}`}
              isDisabled={connecting !== null}
              isLoading={connecting === integration.id}
              onClick={() => onConnect(integration)}
            />
          )}
          {canEdit && integration?.connected && (
            <Button
              size="sm"
              variant="destructive"
              label="Disconnect"
              isDisabled={connecting !== null}
              onClick={() => setConfirmDisconnect(true)}
            />
          )}
          {catalog && (
            <Button
              size="sm"
              variant="secondary"
              icon={<IconCopy />}
              label="Copy attach"
              onClick={() => copy(catalog.attach_line, "Attach header")}
            />
          )}
          {canEdit && catalog?.removable && (
            <Button size="sm" variant="destructive" label="Remove" onClick={() => setConfirmRemove(true)} />
          )}
        </HStack>
      </div>

      <div {...stylex.props(styles.scroll)}>
        <VStack gap={4} xstyle={styles.maxWidth}>
          {integration && (
            <Banner
              status={broken ? "error" : integration.connected ? "success" : "info"}
              title={
                broken
                  ? `${integration.name} needs to be reconnected`
                  : integration.connected
                    ? `${integration.name} connected`
                    : `Connect ${integration.name} via OAuth 2.0`
              }
              description={integrationDetail(integration, connecting, statusMsg)}
              endContent={
                canEdit && (!integration.connected || broken) ? (
                  <Button
                    size="sm"
                    variant="secondary"
                    label={broken ? "Reconnect" : "Connect"}
                    isDisabled={connecting !== null}
                    isLoading={connecting === integration.id}
                    onClick={() => onConnect(integration)}
                  />
                ) : undefined
              }
            />
          )}

          {catalog && !catalog.ready && envStatus.length > 0 && (
            <VStack gap={2}>
              <Heading level={5} accessibilityLevel={2} color="secondary">
                Setup required
              </Heading>
              {catalog.setup_notes && (
                <Text type="supporting" color="secondary">
                  {catalog.setup_notes}
                </Text>
              )}
              {envList}
            </VStack>
          )}

          {catalog && (
            <VStack gap={3}>
              <HStack gap={2} vAlign="center" hAlign="between" wrap="wrap">
                <HStack gap={1} vAlign="center" wrap="wrap">
                  <Button
                    size="sm"
                    variant={!schema ? "secondary" : "ghost"}
                    label="Schemas"
                    isDisabled={!schema}
                    onClick={() => {
                      setSchema(undefined);
                      setTable(undefined);
                    }}
                  />
                  {schema && (
                    <>
                      <Text type="supporting" color="secondary">
                        /
                      </Text>
                      <Button
                        size="sm"
                        variant={!table ? "secondary" : "ghost"}
                        label={schema}
                        isDisabled={!table}
                        onClick={() => setTable(undefined)}
                      />
                    </>
                  )}
                  {table && (
                    <>
                      <Text type="supporting" color="secondary">
                        /
                      </Text>
                      <Code>{table}</Code>
                    </>
                  )}
                </HStack>
                {(schema || table) && (
                  <Button
                    size="sm"
                    variant="ghost"
                    icon={<IconChevronLeft />}
                    label="Back"
                    isDisabled={loading || creating}
                    onClick={() => {
                      if (table) setTable(undefined);
                      else if (schema) setSchema(undefined);
                    }}
                  />
                )}
              </HStack>

              {browse?.note && (
                <Banner
                  status="info"
                  title={browse.needs_config ? "Configuration needed for live preview" : "Tip"}
                  description={browse.note}
                  endContent={
                    canEdit && browse.needs_config && browse.missing_env?.[0] ? (
                      <Button
                        size="sm"
                        variant="secondary"
                        label={`Set ${browse.missing_env[0]}`}
                        onClick={() => onEnvironment(browse.missing_env![0])}
                      />
                    ) : undefined
                  }
                />
              )}

              {error && <Banner status="error" title="Could not load catalog" description={<span {...stylex.props(styles.wrap)}>{error}</span>} />}

              {loading && (
                <HStack gap={2} vAlign="center">
                  <Spinner aria-label="Loading catalog…" />
                  <Text type="supporting" color="secondary">
                    {table ? `Previewing ${schema}.${table}…` : schema ? `Loading tables in ${schema}…` : "Loading schemas…"}
                  </Text>
                </HStack>
              )}

              {!loading && !error && browse?.level === "schemas" && (
                <VStack gap={4}>
                  {browse.schemas?.length ? (
                    <List hasDividers>
                      {browse.schemas.map((s) => (
                        <ListItem
                          key={s.name}
                          onClick={() => setSchema(s.name)}
                          label={<Code>{s.name}</Code>}
                          description={
                            s.description || s.table_count !== undefined ? (
                              <Text type="supporting" color="secondary">
                                {s.description ?? `${s.table_count} ${s.table_count === 1 ? "dataset" : "datasets"}`}
                              </Text>
                            ) : undefined
                          }
                          endContent={<Button size="sm" variant="secondary" label="Open" onClick={() => setSchema(s.name)} />}
                        />
                      ))}
                    </List>
                  ) : (
                    <EmptyState isCompact title="No schemas found" description="This catalog did not return any schemas." />
                  )}

                  {templates.length > 0 && (
                    <VStack gap={2}>
                      <Heading level={5} accessibilityLevel={2} color="secondary">
                        Parameterized datasets
                      </Heading>
                      <List density="compact" hasDividers>
                        {templates.map((tm) => {
                          const args = Object.values(tm.params)
                            .map((v) => `'${v}'`)
                            .join(", ");
                          const call =
                            tm.schema === "main"
                              ? `${catalog.default_alias}.${tm.name}(${args})`
                              : `${catalog.default_alias}.${tm.schema}.${tm.name}(${args})`;
                          return (
                            <ListItem
                              key={`${tm.schema}.${tm.name}`}
                              label={<Code>{call}</Code>}
                              description={
                                tm.description ? (
                                  <Text type="supporting" color="secondary">
                                    {tm.description}
                                  </Text>
                                ) : undefined
                              }
                              endContent={
                                <Button
                                  size="sm"
                                  variant="ghost"
                                  label="Copy SQL"
                                  onClick={() => copy(`${catalog.attach_line}\n-- store: view\nselect * from ${call} limit 20`, `${tm.name} query`)}
                                />
                              }
                            />
                          );
                        })}
                      </List>
                    </VStack>
                  )}
                </VStack>
              )}

              {!loading && !error && browse?.level === "tables" && (
                browse.tables?.length ? (
                  <List hasDividers>
                    {browse.tables.map((t) => (
                      <ListItem
                        key={t.name}
                        onClick={!browse.needs_config ? () => setTable(t.name) : undefined}
                        label={<Code>{t.qualified}</Code>}
                        description={
                          <Text type="supporting" color="secondary">
                            {t.description ? `${t.description} · ` : ""}
                            {t.format}
                          </Text>
                        }
                        endContent={
                          <HStack gap={1}>
                            {!browse.needs_config && (
                              <Button size="sm" variant="primary" label="Preview" onClick={() => setTable(t.name)} />
                            )}
                            <Button
                              size="sm"
                              variant="ghost"
                              label="Copy SQL"
                              onClick={() => copy(`${catalog.attach_line}\n-- store: view\nselect * from ${t.qualified}\n`, `${t.name} SQL`)}
                            />
                          </HStack>
                        }
                      />
                    ))}
                  </List>
                ) : (
                  <EmptyState isCompact title={`No tables in ${browse.schema}`} description="Try another schema or attach this catalog directly in SQL." />
                )
              )}

              {!loading && !error && browse?.level === "preview" && browse.columns && browse.rows && (
                <VStack gap={4}>
                  <HStack gap={2} vAlign="center" hAlign="between" wrap="wrap">
                    <Text type="supporting" color="secondary" hasTabularNumbers>
                      Showing {browse.rows.length} sample {browse.rows.length === 1 ? "row" : "rows"} · {browse.columns.length}{" "}
                      {browse.columns.length === 1 ? "column" : "columns"}
                    </Text>
                    <Code>{browse.qualified}</Code>
                  </HStack>

                  <div {...stylex.props(styles.previewWrap)}>
                    <DataTable columns={browse.columns} rows={browse.rows} />
                  </div>

                  <div {...stylex.props(styles.actionBox)}>
                    <VStack gap={3}>
                      <HStack gap={3} vAlign="end" hAlign="between" wrap="wrap">
                        {canEdit && (
                          <HStack gap={3} vAlign="end" wrap="wrap">
                            <TextInput
                              label="New SQL node name"
                              value={nodeName}
                              onChange={setNodeName}
                              placeholder="nyc_taxi_yellow"
                            />
                            <Switch
                              label="Bypass storage (-- store: view)"
                              value={bypassStorage}
                              onChange={setBypassStorage}
                            />
                          </HStack>
                        )}
                        <HStack gap={2} vAlign="center">
                          {activeSql && (
                            <Button
                              variant="secondary"
                              icon={<IconCopy />}
                              label="Copy SQL"
                              onClick={() => copy(activeSql, "SQL query")}
                            />
                          )}
                          {canEdit && activeSql && (
                            <Button
                              variant="primary"
                              label={bypassStorage ? "Create view node" : "Create SQL node"}
                              isDisabled={creating || !nodeName.trim()}
                              isLoading={creating}
                              onClick={() => void createNode()}
                            />
                          )}
                        </HStack>
                      </HStack>
                      {canEdit && (
                        <Text type="supporting" color="secondary">
                          {bypassStorage
                            ? "Saves only a 200-row preview sample in Exuvia; downstream SQL and Python nodes push filters and columns straight into the catalog."
                            : "Materializes the full query result as Parquet inside Exuvia storage."}
                        </Text>
                      )}
                    </VStack>
                  </div>
                </VStack>
              )}
            </VStack>
          )}

          {!catalog && integration && (
            <VStack gap={3}>
              <Banner
                status="info"
                title="Shared with all editors of this project"
                description={`Tokens saved here are encrypted at rest, redacted from logs, and exposed as os.environ["${integration.env_var}"] to every node and schedule in this project. Expired credentials are withheld from runs until reconnected.`}
              />
              <HStack gap={2} vAlign="center" hAlign="between" wrap="wrap">
                <Code>{`import os\ntoken = os.environ["${integration.env_var}"]`}</Code>
                <Button
                  size="sm"
                  variant="secondary"
                  icon={<IconCopy />}
                  label="Copy Python"
                  onClick={() => copy(`import os\ntoken = os.environ["${integration.env_var}"]\n`, "Python snippet")}
                />
              </HStack>
            </VStack>
          )}

          {catalog && catalog.ready && envStatus.length > 0 && (
            <Collapsible
              defaultIsOpen={false}
              xstyle={styles.configSection}
              trigger={
                <HStack gap={2} vAlign="center" xstyle={styles.trigger}>
                  <IconPlug />
                  <Text weight="medium">Configuration</Text>
                </HStack>
              }
            >
              <VStack gap={2} xstyle={styles.body}>
                {catalog.setup_notes && (
                  <Text type="supporting" color="secondary">
                    {catalog.setup_notes}
                  </Text>
                )}
                {envList}
              </VStack>
            </Collapsible>
          )}
        </VStack>
      </div>

      {confirmDisconnect && integration && (
        <AlertDialog
          isOpen
          title={`Disconnect ${integration.name}?`}
          description={`Removes the stored token for os.environ["${integration.env_var}"] from this project.`}
          actionLabel="Disconnect"
          actionVariant="destructive"
          onOpenChange={(open) => {
            if (!open) setConfirmDisconnect(false);
          }}
          onAction={() => {
            setConfirmDisconnect(false);
            void onDisconnect(integration);
          }}
        />
      )}

      {confirmRemove && catalog && (
        <AlertDialog
          isOpen
          title={`Remove ${catalog.name}?`}
          description={`Deletes catalogs/${catalog.id}.json from this project.`}
          actionLabel="Remove"
          actionVariant="destructive"
          onOpenChange={(open) => {
            if (!open) setConfirmRemove(false);
          }}
          onAction={() => {
            setConfirmRemove(false);
            void onRemoveCatalog(catalog).then((ok) => {
              if (ok) onBack();
            });
          }}
        />
      )}
    </div>
  );
}

const SHOWN_IN_SETTINGS = 6;

/** Compact Settings summary section (matching Schedule and Storage) linking straight to Data → Sources. */
export function SettingsDataSourcesSection({
  refreshKey,
  onOpenSources,
}: {
  refreshKey?: unknown;
  onOpenSources: (sourceId?: string) => void;
}) {
  const { sources } = useDataSources(refreshKey);
  const readyCount = sources.filter((s) => s.state === "ready").length;
  const brokenCount = sources.filter((s) => s.broken).length;

  return (
    <Collapsible
      xstyle={styles.section}
      trigger={
        <HStack gap={2} vAlign="center" hAlign="between" xstyle={styles.trigger}>
          <HStack gap={2} vAlign="center">
            <IconLayers />
            <Text weight="medium">Data sources</Text>
          </HStack>
          {brokenCount > 0 ? (
            <Badge variant="error" label={brokenCount} />
          ) : sources.length > 0 ? (
            <Text type="supporting" color="secondary" hasTabularNumbers>
              {readyCount}/{sources.length} ready
            </Text>
          ) : undefined}
        </HStack>
      }
    >
      <VStack gap={3} xstyle={styles.body}>
        {sources.length > 0 ? (
          <List density="compact" hasDividers>
            {sources.slice(0, SHOWN_IN_SETTINGS).map((s) => (
              <ListItem
                key={s.id}
                onClick={() => onOpenSources(s.id)}
                startContent={<StateDot state={s.state} label={s.statusLabel} />}
                label={<Text maxLines={1}>{s.name}</Text>}
                endContent={
                  <Text type="supporting" color="secondary" maxLines={1}>
                    {s.broken ? "Reconnect" : s.state === "ready" ? "Ready" : "Setup"}
                  </Text>
                }
              />
            ))}
          </List>
        ) : (
          <Text type="supporting" color="secondary">
            Public S3, Hugging Face, BigQuery, Iceberg, and OAuth accounts live under Data.
          </Text>
        )}
        <HStack gap={2} vAlign="center">
          <Button
            size="sm"
            label="Open Data sources"
            tooltip="Browse public catalogs, connect OAuth accounts, and install custom catalogs in the Data tab"
            onClick={() => onOpenSources()}
          />
          {sources.length > SHOWN_IN_SETTINGS && (
            <Text type="supporting" color="secondary">
              {sources.length - SHOWN_IN_SETTINGS} more
            </Text>
          )}
        </HStack>
      </VStack>
    </Collapsible>
  );
}

const rule = {
  borderBottomWidth: "1px",
  borderBottomStyle: "solid",
  borderBottomColor: colorVars["--color-border"],
} as const;

const styles = stylex.create({
  pane: { display: "flex", flexDirection: "column", flexGrow: 1, minWidth: 0, minHeight: 0 },
  head: {
    display: "flex",
    flexWrap: "wrap",
    alignItems: "flex-start",
    justifyContent: "space-between",
    gap: spacingVars["--spacing-3"],
    flexShrink: 0,
    paddingBlock: spacingVars["--spacing-3"],
    paddingInline: spacingVars["--spacing-4"],
    backgroundColor: colorVars["--color-background-surface"],
    ...rule,
  },
  grow: { flexGrow: 1, flexBasis: "240px", minWidth: 0 },
  scroll: {
    flexGrow: 1,
    minHeight: 0,
    overflow: "auto",
    paddingBlock: spacingVars["--spacing-4"],
    paddingInline: spacingVars["--spacing-4"],
  },
  maxWidth: { maxWidth: "1080px" },
  wrap: { overflowWrap: "anywhere" }, // a file name or a message holds words longer than a phone is wide
  previewWrap: {
    maxHeight: "260px",
    overflow: "auto",
    borderWidth: "1px",
    borderStyle: "solid",
    borderColor: colorVars["--color-border"],
    borderRadius: radiusVars["--radius-element"],
  },
  actionBox: {
    padding: spacingVars["--spacing-3"],
    backgroundColor: colorVars["--color-background-surface"],
    borderWidth: "1px",
    borderStyle: "solid",
    borderColor: colorVars["--color-border"],
    borderRadius: radiusVars["--radius-element"],
  },
  section: { ...rule },
  configSection: {
    borderWidth: "1px",
    borderStyle: "solid",
    borderColor: colorVars["--color-border"],
    borderRadius: radiusVars["--radius-element"],
  },
  trigger: { width: "100%", paddingInline: spacingVars["--spacing-2"] },
  body: { paddingInline: spacingVars["--spacing-3"], paddingBottom: spacingVars["--spacing-3"] },
});
