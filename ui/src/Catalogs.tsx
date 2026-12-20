import { useEffect, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars, radiusVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { AlertDialog } from "@astryxdesign/core/AlertDialog";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Code } from "@astryxdesign/core/Code";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { HStack } from "@astryxdesign/core/HStack";
import { List, ListItem } from "@astryxdesign/core/List";
import { Spinner } from "@astryxdesign/core/Spinner";
import { Switch } from "@astryxdesign/core/Switch";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { TextInput } from "@astryxdesign/core/TextInput";
import { useToast } from "@astryxdesign/core/Toast";
import { VStack } from "@astryxdesign/core/VStack";
import { api, type CatalogBrowseResult, type DataCatalog } from "./api";
import { IconLayers } from "./icons";
import { DataTable } from "./NodeOutput";
import { failed } from "./toast";
import { AppDialog } from "./ui/AppDialog";
import { StateDot } from "./ui/state";

const SHOWN = 6;

const styles = stylex.create({
  section: {
    borderBottomWidth: "1px",
    borderBottomStyle: "solid",
    borderBottomColor: colorVars["--color-border"],
  },
  trigger: { width: "100%", paddingInline: spacingVars["--spacing-2"] },
  body: { paddingInline: spacingVars["--spacing-3"], paddingBottom: spacingVars["--spacing-3"] },
  previewWrap: {
    maxHeight: "300px",
    overflow: "auto",
    borderWidth: "1px",
    borderStyle: "solid",
    borderColor: colorVars["--color-border"],
    borderRadius: radiusVars["--radius-element"],
  },
});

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
  const raw = `${schema ?? ""}_${table ?? ""}`.toLowerCase().replace(/[^a-z0-9_]+/g, "_").replace(/^_+|_+$/g, "");
  const clean = raw.replace(/^[^a-z]+/, "");
  return (clean || "catalog_table").slice(0, 48);
}

function CatalogBrowserDialog({
  catalog,
  canEdit,
  onEnvironment,
  onClose,
}: {
  catalog: DataCatalog;
  canEdit: boolean;
  onEnvironment: (name?: string) => void;
  onClose: () => void;
}) {
  const copy = useCopySnippet();
  const showToast = useToast();
  const [schema, setSchema] = useState<string | undefined>(undefined);
  const [table, setTable] = useState<string | undefined>(undefined);
  const [data, setData] = useState<CatalogBrowseResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [bypassStorage, setBypassStorage] = useState(true);
  const [nodeName, setNodeName] = useState("");
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    setError(null);
    api
      .browseCatalog(catalog.id, { schema, table, limit: 20 })
      .then((res) => {
        if (!alive) return;
        setData(res);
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
  }, [catalog.id, schema, table]);

  const activeSql = data?.level === "preview" ? (bypassStorage ? data.sql : data.materialized_sql) ?? "" : "";

  const createNode = async () => {
    const cleanName = nodeName.trim();
    if (!cleanName || !activeSql) return;
    setCreating(true);
    try {
      const desc = data?.description || `Query ${data?.qualified ?? catalog.name} via ${catalog.name}.`;
      const source = `-- ${desc}\n${activeSql}`;
      await api.create({ name: cleanName, kind: "sql", deps: [], description: desc, source });
      void showToast({
        body: `Created SQL node ${cleanName}${bypassStorage ? " (-- store: view)" : ""}`,
        type: "info",
        isAutoHide: true,
        autoHideDuration: 4000,
      });
      onClose();
    } catch (e) {
      failed(`Could not create node ${cleanName}`)(e);
    } finally {
      setCreating(false);
    }
  };

  const goBack = () => {
    if (table) {
      setTable(undefined);
    } else if (schema) {
      setSchema(undefined);
    }
  };

  return (
    <AppDialog
      title={`Browse ${catalog.name}`}
      subtitle={
        table && schema
          ? `${schema}.${table}`
          : schema
            ? `Schema ${schema}`
            : catalog.description || "Inspect schemas, tables, columns, and sample rows live."
      }
      width={760}
      onClose={onClose}
      footer={
        <HStack gap={2}>
          {(schema || table) && <Button label="Back" isDisabled={loading || creating} onClick={goBack} />}
          {data?.level === "preview" && activeSql && (
            <Button label="Copy SQL" onClick={() => copy(activeSql, "SQL query")} />
          )}
          {canEdit && data?.level === "preview" && activeSql && (
            <Button
              variant="primary"
              label={bypassStorage ? "Create view node" : "Create SQL node"}
              isDisabled={creating || !nodeName.trim()}
              isLoading={creating}
              onClick={() => void createNode()}
            />
          )}
          <Button label="Close" onClick={onClose} />
        </HStack>
      }
    >
      <VStack gap={4}>
        {data?.note && (
          <Banner
            status="info"
            title={data.needs_config ? "Configuration needed for live preview" : "Tip"}
            description={data.note}
            endContent={
              canEdit && data.needs_config && data.missing_env?.[0] ? (
                <Button
                  size="sm"
                  variant="secondary"
                  label={`Set ${data.missing_env[0]}`}
                  onClick={() => {
                    onClose();
                    onEnvironment(data.missing_env![0]);
                  }}
                />
              ) : undefined
            }
          />
        )}
        {error && <Banner status="error" title="Could not load catalog" description={error} />}
        {loading && (
          <HStack gap={2} vAlign="center">
            <Spinner aria-label="Loading catalog…" />
            <Text type="supporting" color="secondary">
              {table ? `Previewing ${schema}.${table}…` : schema ? `Loading tables in ${schema}…` : "Loading schemas…"}
            </Text>
          </HStack>
        )}
        {!loading && !error && data?.level === "schemas" && (
          <VStack gap={2}>
            <Text weight="medium">Schemas</Text>
            {data.schemas?.length ? (
              <List density="compact" hasDividers>
                {data.schemas.map((s) => (
                  <ListItem
                    key={s.name}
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
              <Text type="supporting" color="secondary">
                No schemas found.
              </Text>
            )}
          </VStack>
        )}
        {!loading && !error && data?.level === "tables" && (
          <VStack gap={2}>
            <Text weight="medium">Tables in {data.schema}</Text>
            {data.tables?.length ? (
              <List density="compact" hasDividers>
                {data.tables.map((t) => (
                  <ListItem
                    key={t.name}
                    label={<Code>{t.qualified}</Code>}
                    description={
                      <Text type="supporting" color="secondary">
                        {t.description ? `${t.description} · ` : ""}
                        {t.format}
                      </Text>
                    }
                    endContent={
                      <HStack gap={1}>
                        {!data.needs_config && (
                          <Button size="sm" variant="primary" label="Preview" onClick={() => setTable(t.name)} />
                        )}
                        <Button
                          size="sm"
                          variant="ghost"
                          label="Copy"
                          onClick={() => copy(`${catalog.attach_line}\n-- store: view\nselect * from ${t.qualified}\n`, `${t.name} SQL`)}
                        />
                      </HStack>
                    }
                  />
                ))}
              </List>
            ) : (
              <Text type="supporting" color="secondary">
                No tables found in {data.schema}.
              </Text>
            )}
          </VStack>
        )}
        {!loading && !error && data?.level === "preview" && data.columns && data.rows && (
          <VStack gap={3}>
            <HStack gap={2} vAlign="center" hAlign="between" wrap="wrap">
              <Text type="supporting" color="secondary" hasTabularNumbers>
                Showing {data.rows.length} sample {data.rows.length === 1 ? "row" : "rows"} · {data.columns.length}{" "}
                {data.columns.length === 1 ? "column" : "columns"}
              </Text>
              <Code>{data.qualified}</Code>
            </HStack>
            <div {...stylex.props(styles.previewWrap)}>
              <DataTable columns={data.columns} rows={data.rows} />
            </div>
            {canEdit && (
              <VStack gap={2}>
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
                <Text type="supporting" color="secondary">
                  {bypassStorage
                    ? "Saves only a 200-row preview sample in Exuvia; downstream SQL nodes push filters and columns straight into the catalog."
                    : "Materializes the node query result as Parquet inside Exuvia storage."}
                </Text>
              </VStack>
            )}
          </VStack>
        )}
      </VStack>
    </AppDialog>
  );
}

function CatalogDetailDialog({
  catalog,
  canEdit,
  onEnvironment,
  onBrowse,
  onRemove,
  onClose,
}: {
  catalog: DataCatalog;
  canEdit: boolean;
  onEnvironment: (name?: string) => void;
  onBrowse: (catalog: DataCatalog) => void;
  onRemove: (catalog: DataCatalog) => void;
  onClose: () => void;
}) {
  const copy = useCopySnippet();
  const tables = catalog.tables ?? [];
  const templates = catalog.templates ?? [];
  const sampleTables = catalog.sample_tables ?? [];
  const envStatus = catalog.env_status ?? [];

  return (
    <AppDialog
      title={catalog.name}
      subtitle={catalog.description || `Attach in SQL nodes with ${catalog.attach_line}`}
      width={620}
      onClose={onClose}
      footer={
        <HStack gap={2}>
          {canEdit && catalog.removable && (
            <Button variant="destructive" label="Remove catalog" onClick={() => onRemove(catalog)} />
          )}
          <Button
            variant="secondary"
            label="Browse live"
            onClick={() => {
              onClose();
              onBrowse(catalog);
            }}
          />
          <Button variant="primary" label="Copy SQL snippet" onClick={() => copy(catalog.example_sql, "SQL snippet")} />
          <Button label="Close" onClick={onClose} />
        </HStack>
      }
    >
      <VStack gap={4}>
        <Banner
          status="info"
          title="SQL node header"
          description={<Code>{catalog.attach_line}</Code>}
          endContent={<Button size="sm" label="Copy" onClick={() => copy(catalog.attach_line, "Attach header")} />}
        />
        {catalog.setup_notes && (
          <Text type="supporting" color="secondary">
            {catalog.setup_notes}
          </Text>
        )}
        {envStatus.length > 0 && (
          <VStack gap={2}>
            <Text weight="medium">Configuration</Text>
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
                      <Button
                        size="sm"
                        variant="secondary"
                        label="Set"
                        onClick={() => {
                          onClose();
                          onEnvironment(v.name);
                        }}
                      />
                    ) : undefined
                  }
                />
              ))}
            </List>
          </VStack>
        )}
        {tables.length > 0 && (
          <VStack gap={2}>
            <Text weight="medium">Tables</Text>
            <List density="compact" hasDividers>
              {tables.map((t) => {
                const qualified = t.schema === "main" ? `${catalog.default_alias}.${t.name}` : `${catalog.default_alias}.${t.schema}.${t.name}`;
                return (
                  <ListItem
                    key={`${t.schema}.${t.name}`}
                    label={<Code>{qualified}</Code>}
                    description={
                      <Text type="supporting" color="secondary">
                        {t.description ? `${t.description} · ` : ""}
                        {t.format}
                      </Text>
                    }
                    endContent={
                      <Button
                        size="sm"
                        variant="ghost"
                        label="Copy"
                        onClick={() => copy(`${catalog.attach_line}\nselect * from ${qualified} limit 20`, `${t.name} query`)}
                      />
                    }
                  />
                );
              })}
            </List>
          </VStack>
        )}
        {templates.length > 0 && (
          <VStack gap={2}>
            <Text weight="medium">Parameterized datasets</Text>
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
                        label="Copy"
                        onClick={() => copy(`${catalog.attach_line}\nselect * from ${call} limit 20`, `${tm.name} query`)}
                      />
                    }
                  />
                );
              })}
            </List>
          </VStack>
        )}
        {sampleTables.length > 0 && (
          <VStack gap={2}>
            <Text weight="medium">Example datasets</Text>
            <List density="compact" hasDividers>
              {sampleTables.map((st) => {
                const qualified = `${catalog.default_alias}.${st.name}`;
                return (
                  <ListItem
                    key={st.name}
                    label={<Code>{qualified}</Code>}
                    description={
                      st.description ? (
                        <Text type="supporting" color="secondary">
                          {st.description}
                        </Text>
                      ) : undefined
                    }
                    endContent={
                      <Button
                        size="sm"
                        variant="ghost"
                        label="Copy"
                        onClick={() => copy(`${catalog.attach_line}\nselect * from ${qualified} limit 20`, `${st.name} query`)}
                      />
                    }
                  />
                );
              })}
            </List>
          </VStack>
        )}
      </VStack>
    </AppDialog>
  );
}

function InstallCatalogDialog({
  onInstalled,
  onClose,
}: {
  onInstalled: (items: DataCatalog[], message: string) => void;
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
      onInstalled(res.catalogs, `Installed catalog ${res.installed.name}`);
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

/** Settings sidebar section for bundled, host, and project-local data catalog plugins. */
export function ProjectCatalogsSection({
  canEdit,
  refreshKey,
  onEnvironment,
}: {
  canEdit: boolean;
  refreshKey?: unknown;
  onEnvironment: (name?: string) => void;
}) {
  const showToast = useToast();
  const [items, setItems] = useState<DataCatalog[] | null>(null);
  const [selected, setSelected] = useState<DataCatalog | null>(null);
  const [browsing, setBrowsing] = useState<DataCatalog | null>(null);
  const [installing, setInstalling] = useState(false);
  const [confirmRemove, setConfirmRemove] = useState<DataCatalog | null>(null);

  useEffect(() => {
    let alive = true;
    api
      .catalogs()
      .then((res) => {
        if (alive) setItems(res.catalogs);
      })
      .catch(() => {
        if (alive) setItems([]);
      });
    return () => {
      alive = false;
    };
  }, [refreshKey]);

  const list = items ?? [];
  const readyCount = list.filter((c) => c.ready).length;

  const remove = async (target: DataCatalog) => {
    try {
      const res = await api.removeCatalog(target.id);
      setItems(res.catalogs);
      if (selected?.id === target.id) setSelected(null);
      if (browsing?.id === target.id) setBrowsing(null);
      void showToast({ body: `Removed catalog ${target.name}`, type: "info", isAutoHide: true, autoHideDuration: 3000 });
    } catch (e) {
      failed(`Could not remove ${target.name}`)(e);
    }
  };

  return (
    <>
      <Collapsible
        xstyle={styles.section}
        trigger={
          <HStack gap={2} vAlign="center" hAlign="between" xstyle={styles.trigger}>
            <HStack gap={2} vAlign="center">
              <IconLayers />
              <Text weight="medium">Data catalogs</Text>
            </HStack>
            {list.length > 0 && (
              <Text type="supporting" color="secondary" hasTabularNumbers>
                {readyCount}/{list.length} ready
              </Text>
            )}
          </HStack>
        }
      >
        <VStack gap={3} xstyle={styles.body}>
          {list.length > 0 ? (
            <List density="compact" hasDividers>
              {list.slice(0, SHOWN).map((c) => (
                <ListItem
                  key={c.id}
                  label={
                    <HStack gap={2} vAlign="center">
                      <StateDot state={c.ready ? "ready" : "none"} label={c.ready ? "Ready" : "Needs setup"} />
                      <Text>{c.name}</Text>
                    </HStack>
                  }
                  description={
                    <Text type="supporting" color="secondary">
                      {c.ready ? c.attach_line : `Needs ${c.missing_env.join(", ")}`}
                    </Text>
                  }
                  endContent={
                    <HStack gap={1}>
                      <Button size="sm" variant="ghost" label="Browse" onClick={() => setBrowsing(c)} />
                      <Button size="sm" variant="ghost" label="Inspect" onClick={() => setSelected(c)} />
                    </HStack>
                  }
                />
              ))}
            </List>
          ) : (
            <Text type="supporting" color="secondary">
              No data catalog plugins found.
            </Text>
          )}
          <HStack gap={2} vAlign="center">
            {canEdit && <Button size="sm" label="Install catalog" onClick={() => setInstalling(true)} />}
            {list.length > SHOWN && (
              <Text type="supporting" color="secondary">
                {list.length - SHOWN} more
              </Text>
            )}
          </HStack>
        </VStack>
      </Collapsible>

      {browsing && (
        <CatalogBrowserDialog
          catalog={browsing}
          canEdit={canEdit}
          onEnvironment={onEnvironment}
          onClose={() => setBrowsing(null)}
        />
      )}

      {selected && (
        <CatalogDetailDialog
          catalog={selected}
          canEdit={canEdit}
          onEnvironment={onEnvironment}
          onBrowse={(cat) => setBrowsing(cat)}
          onRemove={(cat) => setConfirmRemove(cat)}
          onClose={() => setSelected(null)}
        />
      )}

      {installing && (
        <InstallCatalogDialog
          onInstalled={(next, msg) => {
            setItems(next);
            setInstalling(false);
            void showToast({ body: msg, type: "info", isAutoHide: true, autoHideDuration: 3000 });
          }}
          onClose={() => setInstalling(false)}
        />
      )}

      {confirmRemove && (
        <AlertDialog
          isOpen
          title={`Remove ${confirmRemove.name}?`}
          description={`Deletes catalogs/${confirmRemove.id}.json from this project.`}
          actionLabel="Remove"
          actionVariant="destructive"
          onOpenChange={(open) => {
            if (!open) setConfirmRemove(null);
          }}
          onAction={() => {
            const target = confirmRemove;
            setConfirmRemove(null);
            void remove(target);
          }}
        />
      )}
    </>
  );
}
