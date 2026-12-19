import { useEffect, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { AlertDialog } from "@astryxdesign/core/AlertDialog";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Code } from "@astryxdesign/core/Code";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { Divider } from "@astryxdesign/core/Divider";
import { HStack } from "@astryxdesign/core/HStack";
import { List, ListItem } from "@astryxdesign/core/List";
import { Selector } from "@astryxdesign/core/Selector";
import { Switch } from "@astryxdesign/core/Switch";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { TextInput } from "@astryxdesign/core/TextInput";
import { useToast } from "@astryxdesign/core/Toast";
import { VStack } from "@astryxdesign/core/VStack";
import { HUB_PROJECT, integrationApi, type AdminIntegration, type IntegrationPlugin, type ProjectIntegration } from "./api";
import { IconPlug } from "./icons";
import { runIntegrationConnect } from "./integrationRunner";
import { failed } from "./toast";
import { AppDialog } from "./ui/AppDialog";
import { StateDot } from "./ui/state";

const SHOWN = 6;

const styles = stylex.create({
  section: { paddingInline: spacingVars["--spacing-3"] },
  body: { paddingBottom: spacingVars["--spacing-3"] },
  trigger: { width: "100%" },
});

function useCopyText() {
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

function IntegrationStateDot({ item, broken }: { item: ProjectIntegration; broken: boolean }) {
  return (
    <StateDot
      state={item.connected ? (broken ? "failed" : "ready") : "none"}
      label={
        item.connected
          ? item.expired
            ? "Expired"
            : item.refresh_error
              ? "Refresh failed"
              : "Connected"
          : "Not connected"
      }
    />
  );
}

// ---------------------------------------------------------------------------
// Admin Panel: configure hub OAuth 2.0 integrations
// ---------------------------------------------------------------------------
function IntegrationForm({
  existing,
  busy,
  onSave,
  onClose,
}: {
  existing?: AdminIntegration;
  busy: boolean;
  onSave: (action: () => Promise<AdminIntegration[]>) => void;
  onClose: () => void;
}) {
  const copyText = useCopyText();
  const cfg = existing?.config ?? {};
  const [id, setId] = useState(existing?.id ?? "");
  const [name, setName] = useState(existing?.name ?? "");
  const [description, setDescription] = useState(existing?.description ?? "");
  const [envVar, setEnvVar] = useState(existing?.env_var ?? "");
  const [authorizeUrl, setAuthorizeUrl] = useState(String(cfg.authorize_url ?? ""));
  const [tokenUrl, setTokenUrl] = useState(String(cfg.token_url ?? ""));
  const [clientId, setClientId] = useState(String(cfg.client_id ?? ""));
  const [clientSecret, setClientSecret] = useState("");
  const [clearSecret, setClearSecret] = useState(false);
  const [scopes, setScopes] = useState(String(cfg.scopes ?? ""));
  const [pkce, setPkce] = useState(cfg.pkce !== false);
  const [tokenAuthMethod, setTokenAuthMethod] = useState(String(cfg.token_auth_method ?? "basic"));
  const [accountUrl, setAccountUrl] = useState(String(cfg.account_url ?? ""));
  const [accountField, setAccountField] = useState(String(cfg.account_field ?? "email"));
  const [specUrl, setSpecUrl] = useState(String(cfg.spec_url ?? ""));

  const slug = (existing?.id ?? id.trim().toLowerCase()) || "<id>";
  const callbackUrl = existing?.callback_url || `${location.origin}/api/integrations/${slug}/callback`;

  const valid = Boolean(
    (existing ? existing.id : id.trim()) &&
      name.trim() &&
      envVar.trim() &&
      authorizeUrl.trim() &&
      tokenUrl.trim() &&
      clientId.trim(),
  );

  const submit = () => {
    const config: Record<string, unknown> = {
      authorize_url: authorizeUrl.trim(),
      token_url: tokenUrl.trim(),
      client_id: clientId.trim(),
      scopes: scopes.trim(),
      pkce,
      token_auth_method: tokenAuthMethod,
      account_url: accountUrl.trim(),
      account_field: accountField.trim() || "email",
    };
    if (specUrl.trim()) {
      config.spec_url = specUrl.trim();
    }
    // Preserve API-configured advanced OAuth & plugin fields when editing in the UI.
    if (typeof cfg.token_field === "string" && cfg.token_field.trim()) {
      config.token_field = cfg.token_field;
    }
    if (cfg.extra_auth_params && typeof cfg.extra_auth_params === "object") {
      config.extra_auth_params = cfg.extra_auth_params;
    }
    if (typeof cfg.refresh_skew === "number" && Number.isFinite(cfg.refresh_skew)) {
      config.refresh_skew = cfg.refresh_skew;
    }
    if (typeof cfg.registration_url === "string" && cfg.registration_url.trim()) {
      config.registration_url = cfg.registration_url;
    }
    if (cfg.spec !== undefined && cfg.spec !== null) {
      config.spec = cfg.spec;
    }
    if (cfg.env && typeof cfg.env === "object") {
      config.env = cfg.env;
    }
    if (typeof cfg.setup_notes === "string" && cfg.setup_notes.trim()) {
      config.setup_notes = cfg.setup_notes;
    }
    if (Array.isArray(cfg.packages) && cfg.packages.length > 0) {
      config.packages = cfg.packages;
    }
    onSave(() =>
      integrationApi.save(existing?.id, {
        id: existing ? existing.id : id.trim().toLowerCase(),
        name: name.trim(),
        description: description.trim(),
        mode: "oauth",
        env_var: envVar.trim(),
        config,
        client_secret: clientSecret.trim() ? clientSecret.trim() : undefined,
        clear_client_secret: clearSecret,
      }),
    );
  };

  return (
    <AppDialog
      title={existing ? `Edit ${existing.name}` : "New OAuth integration"}
      subtitle="Project editors connect on the OAuth 2.0 provider's web page; Exuvia stores the token encrypted per project."
      purpose="form"
      width={620}
      onClose={onClose}
      footer={
        <HStack gap={2}>
          <Button label="Cancel" onClick={onClose} />
          <Button variant="primary" label={existing ? "Save changes" : "Create integration"} isDisabled={busy || !valid} onClick={submit} />
        </HStack>
      }
    >
      <VStack gap={4}>
        <HStack gap={3} wrap="wrap">
          {!existing && (
            <TextInput
              label="Integration ID"
              value={id}
              onChange={setId}
              placeholder="github"
              description="Lowercase slug used in the callback URL."
            />
          )}
          <TextInput label="Display name" value={name} onChange={setName} placeholder="GitHub" />
          <TextInput
            label="Environment variable"
            value={envVar}
            onChange={setEnvVar}
            placeholder="GITHUB_TOKEN"
            description="Exposed to nodes in os.environ."
          />
        </HStack>
        <TextInput
          label="Description"
          value={description}
          onChange={setDescription}
          placeholder="Connect your account so project nodes can fetch data on your behalf."
          isOptional
        />
        <Banner
          status="info"
          title="Redirect / callback URL"
          description={<Code>{callbackUrl}</Code>}
          endContent={<Button size="sm" label="Copy" onClick={() => copyText(callbackUrl, "Callback URL")} />}
        />
        <VStack gap={3}>
          <TextInput label="Authorize URL" value={authorizeUrl} onChange={setAuthorizeUrl} placeholder="https://provider.example.com/oauth/authorize" />
          <TextInput label="Token URL" value={tokenUrl} onChange={setTokenUrl} placeholder="https://provider.example.com/oauth/token" />
          <HStack gap={3} wrap="wrap">
            <TextInput label="Client ID" value={clientId} onChange={setClientId} />
            <TextInput
              label={existing?.has_client_secret ? "Client secret (saved — enter to replace)" : "Client secret"}
              type="password"
              value={clientSecret}
              onChange={(v) => {
                setClientSecret(v);
                if (v) setClearSecret(false);
              }}
              isOptional
            />
          </HStack>
          {existing?.has_client_secret && (
            <Switch label="Remove saved client secret (use public PKCE client)" value={clearSecret} onChange={setClearSecret} />
          )}
          <HStack gap={3} wrap="wrap">
            <TextInput label="Scopes" value={scopes} onChange={setScopes} placeholder="read:user repo" isOptional />
            <Selector
              label="Token endpoint auth"
              value={tokenAuthMethod}
              options={[
                { value: "basic", label: "HTTP Basic header" },
                { value: "post", label: "Form body (client_secret)" },
              ]}
              onChange={(v) => {
                if (v) setTokenAuthMethod(v);
              }}
            />
          </HStack>
          <Switch label="Use PKCE (S256)" value={pkce} onChange={setPkce} />
          <HStack gap={3} wrap="wrap">
            <TextInput
              label="Account info URL"
              value={accountUrl}
              onChange={setAccountUrl}
              placeholder="https://provider.example.com/oauth/userinfo"
              description="Optional GET endpoint called with Bearer token to display who connected."
              isOptional
            />
            <TextInput label="Account field" value={accountField} onChange={setAccountField} placeholder="email" isOptional />
          </HStack>
          <TextInput
            label="API spec URL"
            value={specUrl}
            onChange={setSpecUrl}
            placeholder="https://provider.example.com/openapi.json"
            description="Optional OpenAPI JSON or Markdown index surfaced to agents via describe_integration."
            isOptional
          />
        </VStack>
      </VStack>
    </AppDialog>
  );
}

type PluginInstallSource = { plugin: string } | { url: string } | { manifest: Record<string, unknown> };

function InstallPluginDialog({
  onInstalled,
  onClose,
}: {
  onInstalled: (items: AdminIntegration[], message: string) => void;
  onClose: () => void;
}) {
  const copyText = useCopyText();
  const [plugins, setPlugins] = useState<IntegrationPlugin[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [manifestUrl, setManifestUrl] = useState("");
  const [manifestJson, setManifestJson] = useState("");
  const [selected, setSelected] = useState<{ plugin: IntegrationPlugin; source: PluginInstallSource } | null>(null);
  const [overrideId, setOverrideId] = useState("");
  const [overrideScopes, setOverrideScopes] = useState("");
  const [clientId, setClientId] = useState("");
  const [clientSecret, setClientSecret] = useState("");

  useEffect(() => {
    let alive = true;
    integrationApi
      .plugins()
      .then((list) => {
        if (alive) setPlugins(list);
      })
      .catch((e) => {
        if (alive) {
          setPlugins([]);
          failed("Could not load available plugins")(e);
        }
      });
    return () => {
      alive = false;
    };
  }, []);

  const openConfigure = (plugin: IntegrationPlugin, source: PluginInstallSource) => {
    setSelected({ plugin, source });
    setOverrideId(plugin.id);
    setOverrideScopes(String(plugin.config.scopes ?? ""));
    setClientId(String(plugin.config.client_id ?? ""));
    setClientSecret("");
  };

  const quickInstall = async (plugin: IntegrationPlugin) => {
    setBusy(true);
    try {
      const res = await integrationApi.install({ plugin: plugin.id });
      const suffix = res.installed.registered ? " (registered OAuth client)" : "";
      onInstalled(res.integrations, `Installed ${res.installed.name}${suffix}`);
    } catch (e) {
      failed(`Could not install ${plugin.name}`)(e);
    } finally {
      setBusy(false);
    }
  };

  const loadFromUrl = async () => {
    const u = manifestUrl.trim();
    if (!u) return;
    setBusy(true);
    try {
      const preview = await integrationApi.preview({ url: u });
      openConfigure(preview, { url: u });
    } catch (e) {
      failed("Could not load plugin manifest")(e);
    } finally {
      setBusy(false);
    }
  };

  const loadFromJson = async () => {
    const raw = manifestJson.trim();
    if (!raw) return;
    let parsed: unknown;
    try {
      parsed = JSON.parse(raw);
    } catch (e) {
      failed("Manifest JSON is not valid")(e);
      return;
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      failed("Manifest JSON must be an object")(new Error("Expected a JSON object."));
      return;
    }
    setBusy(true);
    try {
      const obj = parsed as Record<string, unknown>;
      const preview = await integrationApi.preview({ manifest: obj });
      openConfigure(preview, { manifest: obj });
    } catch (e) {
      failed("Could not validate plugin manifest")(e);
    } finally {
      setBusy(false);
    }
  };

  const submitInstall = async () => {
    if (!selected) return;
    setBusy(true);
    try {
      const res = await integrationApi.install({
        ...selected.source,
        id: overrideId.trim() || undefined,
        scopes: overrideScopes.trim(),
        client_id: clientId.trim() || undefined,
        client_secret: clientSecret.trim() || undefined,
      });
      const suffix = res.installed.registered ? " (registered OAuth client)" : "";
      onInstalled(res.integrations, `Installed ${res.installed.name}${suffix}`);
    } catch (e) {
      failed(`Could not install ${selected.plugin.name}`)(e);
    } finally {
      setBusy(false);
    }
  };

  if (selected) {
    const { plugin } = selected;
    const slug = overrideId.trim().toLowerCase() || plugin.id;
    const callbackUrl = `${location.origin}/api/integrations/${slug}/callback`;
    const setupNotes = typeof plugin.config.setup_notes === "string" ? plugin.config.setup_notes : "";
    const companionEnv =
      plugin.config.env && typeof plugin.config.env === "object" ? (plugin.config.env as Record<string, string>) : {};
    const companionEntries = Object.entries(companionEnv);
    const canInstall = Boolean(slug && (plugin.supports_dcr || clientId.trim()));

    return (
      <AppDialog
        title={`Install ${plugin.name}`}
        subtitle={plugin.description || `Exposes os.environ["${plugin.env_var}"] to connected projects.`}
        purpose="form"
        width={620}
        onClose={onClose}
        footer={
          <HStack gap={2}>
            <Button label="Back" isDisabled={busy} onClick={() => setSelected(null)} />
            <Button
              variant="primary"
              label={plugin.supports_dcr && !clientId.trim() ? `Register & install ${plugin.name}` : `Install ${plugin.name}`}
              isDisabled={busy || !canInstall}
              isLoading={busy}
              onClick={() => void submitInstall()}
            />
          </HStack>
        }
      >
        <VStack gap={4}>
          {setupNotes && <Banner status="info" title="Setup notes" description={setupNotes} />}
          <Banner
            status="info"
            title="Redirect / callback URL"
            description={<Code>{callbackUrl}</Code>}
            endContent={<Button size="sm" label="Copy" onClick={() => copyText(callbackUrl, "Callback URL")} />}
          />
          <HStack gap={2} wrap="wrap" vAlign="center">
            <Text type="supporting" color="secondary">
              Token var:
            </Text>
            <Code>{plugin.env_var}</Code>
            {companionEntries.map(([k, v]) => (
              <Code key={k}>{`${k}=${v}`}</Code>
            ))}
          </HStack>
          <HStack gap={3} wrap="wrap">
            <TextInput
              label="Integration ID"
              value={overrideId}
              onChange={setOverrideId}
              description="Lowercase slug used in the callback URL."
            />
            <TextInput label="Scopes" value={overrideScopes} onChange={setOverrideScopes} isOptional />
          </HStack>
          <HStack gap={3} wrap="wrap">
            <TextInput
              label="Client ID"
              value={clientId}
              onChange={setClientId}
              placeholder={plugin.supports_dcr ? "Leave blank to auto-register" : "Paste provider Client ID"}
              description={
                plugin.supports_dcr
                  ? "Optional — Exuvia will register this hub automatically via RFC 7591 if left blank."
                  : "Required — register the callback URL above with the provider."
              }
              isOptional={plugin.supports_dcr}
            />
            <TextInput
              label="Client secret"
              type="password"
              value={clientSecret}
              onChange={setClientSecret}
              isOptional
            />
          </HStack>
        </VStack>
      </AppDialog>
    );
  }

  return (
    <AppDialog
      title="Install integration plugin"
      subtitle="Install a bundled or package plugin, or load any shareable manifest JSON by URL."
      width={640}
      onClose={onClose}
      footer={<Button label="Close" onClick={onClose} />}
    >
      <VStack gap={4}>
        <VStack gap={2}>
          <Text weight="medium">Available plugins</Text>
          {plugins === null && (
            <Text type="supporting" color="secondary">
              Loading plugins…
            </Text>
          )}
          {plugins !== null && plugins.length === 0 && (
            <Text type="supporting" color="secondary">
              No bundled or entry-point plugins discovered. Paste a manifest URL or JSON below.
            </Text>
          )}
          {!!plugins?.length && (
            <List hasDividers>
              {plugins.map((p) => {
                const companionKeys =
                  p.config.env && typeof p.config.env === "object" ? Object.keys(p.config.env as Record<string, unknown>) : [];
                return (
                  <ListItem
                    key={p.id}
                    label={
                      <HStack gap={2} vAlign="center" wrap="wrap">
                        <Text weight="medium">{p.name}</Text>
                        <Code>{p.env_var}</Code>
                        {companionKeys.map((k) => (
                          <Code key={k}>{k}</Code>
                        ))}
                        <Text type="supporting" color="secondary">
                          {p.installed ? "Installed" : p.supports_dcr ? "Auto-registers OAuth 2.1" : "Requires Client ID"}
                        </Text>
                      </HStack>
                    }
                    description={
                      <Text type="supporting" color="secondary">
                        {p.description || `Sets os.environ["${p.env_var}"]`}
                      </Text>
                    }
                    endContent={
                      <HStack gap={1}>
                        {!p.installed && p.supports_dcr && (
                          <Button
                            size="sm"
                            variant="primary"
                            label="Install"
                            isDisabled={busy}
                            onClick={() => void quickInstall(p)}
                          />
                        )}
                        <Button
                          size="sm"
                          variant={p.installed || p.supports_dcr ? "ghost" : "secondary"}
                          label={p.installed ? "Install copy" : "Configure"}
                          isDisabled={busy}
                          onClick={() => openConfigure(p, { plugin: p.id })}
                        />
                      </HStack>
                    }
                  />
                );
              })}
            </List>
          )}
        </VStack>
        <Divider label="or load from URL / JSON" />
        <VStack gap={3}>
          <HStack gap={2} vAlign="end">
            <TextInput
              label="Manifest URL"
              value={manifestUrl}
              onChange={setManifestUrl}
              placeholder="https://raw.githubusercontent.com/.../plugin.json"
              width="100%"
            />
            <Button label="Load URL" isDisabled={busy || !manifestUrl.trim()} onClick={() => void loadFromUrl()} />
          </HStack>
          <TextArea
            label="Manifest JSON"
            value={manifestJson}
            onChange={setManifestJson}
            placeholder='{"schema_version": 1, "id": "example", "name": "Example", "env_var": "EXAMPLE_TOKEN", "config": { ... }}'
            rows={4}
            isOptional
          />
          <HStack gap={2}>
            <Button label="Load JSON" isDisabled={busy || !manifestJson.trim()} onClick={() => void loadFromJson()} />
          </HStack>
        </VStack>
      </VStack>
    </AppDialog>
  );
}

export function AdminIntegrations() {
  const showToast = useToast();
  const copyText = useCopyText();
  const [items, setItems] = useState<AdminIntegration[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<AdminIntegration | "new" | null>(null);
  const [installing, setInstalling] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState<AdminIntegration | null>(null);

  const run = async (action: () => Promise<AdminIntegration[]>, done?: () => void) => {
    setBusy(true);
    try {
      setItems(await action());
      done?.();
    } catch (e) {
      failed("Could not update integrations")(e);
    } finally {
      setBusy(false);
    }
  };

  const copyManifest = async (it: AdminIntegration) => {
    try {
      const manifest = await integrationApi.manifest(it.id);
      copyText(JSON.stringify(manifest, null, 2), `${it.name} manifest`);
    } catch (e) {
      failed(`Could not export ${it.name} manifest`)(e);
    }
  };

  useEffect(() => {
    void run(integrationApi.admin);
  }, []);

  return (
    <VStack gap={4}>
      <HStack gap={2} wrap="wrap">
        <Button label="Install plugin" variant="primary" isDisabled={busy} onClick={() => setInstalling(true)} />
        <Button label="New integration" isDisabled={busy} onClick={() => setEditing("new")} />
        <Button label="Refresh" isDisabled={busy} onClick={() => void run(integrationApi.admin)} />
      </HStack>
      {items?.length === 0 && (
        <Text color="secondary">
          No integrations yet. Install a plugin or add an OAuth 2.0 provider so project editors can connect external accounts under Project
          Settings. For non-OAuth host flows, use <Code>EXUVIA_ACTIONS</Code> with run identity.
        </Text>
      )}
      {!!items?.length && (
        <List hasDividers>
          {items.map((it) => (
            <ListItem
              key={it.id}
              label={
                <HStack gap={2} vAlign="center" wrap="wrap">
                  <Text weight="medium">{it.name}</Text>
                  <Code>{it.env_var}</Code>
                  <Text type="supporting" color="secondary">
                    {it.managed ? "OAuth 2.0 · Managed by host" : "OAuth 2.0"}
                  </Text>
                </HStack>
              }
              description={
                <Text type="supporting" color="secondary">
                  {it.description ? `${it.description} · ` : ""}
                  {it.connected_projects} {it.connected_projects === 1 ? "project" : "projects"} connected · callback{" "}
                  <Code>{it.callback_url}</Code>
                </Text>
              }
              endContent={
                <HStack gap={1}>
                  <Button size="sm" label="Copy callback" variant="ghost" onClick={() => copyText(it.callback_url, "Callback URL")} />
                  <Button size="sm" label="Copy manifest" variant="ghost" onClick={() => void copyManifest(it)} />
                  {!it.managed && (
                    <>
                      <Button size="sm" label="Edit" isDisabled={busy} onClick={() => setEditing(it)} />
                      <Button size="sm" label="Delete" variant="destructive" isDisabled={busy} onClick={() => setConfirmDelete(it)} />
                    </>
                  )}
                </HStack>
              }
            />
          ))}
        </List>
      )}
      {installing && (
        <InstallPluginDialog
          onInstalled={(nextItems, msg) => {
            setItems(nextItems);
            setInstalling(false);
            void showToast({ body: msg, type: "info", isAutoHide: true, autoHideDuration: 4000 });
          }}
          onClose={() => setInstalling(false)}
        />
      )}
      {editing && (
        <IntegrationForm
          existing={editing === "new" ? undefined : editing}
          busy={busy}
          onSave={(action) => void run(action, () => setEditing(null))}
          onClose={() => setEditing(null)}
        />
      )}
      {confirmDelete && (
        <AlertDialog
          isOpen
          title={`Delete ${confirmDelete.name}?`}
          description={`This removes ${confirmDelete.name} and disconnects all ${confirmDelete.connected_projects} project(s) using it.`}
          actionLabel="Delete"
          actionVariant="destructive"
          onOpenChange={(open) => {
            if (!open) setConfirmDelete(null);
          }}
          onAction={() => {
            const target = confirmDelete;
            setConfirmDelete(null);
            void run(() => integrationApi.remove(target.id));
          }}
        />
      )}
    </VStack>
  );
}

// ---------------------------------------------------------------------------
// Project Settings Sidebar: Connect / Disconnect integrations for this project
// ---------------------------------------------------------------------------
export function ProjectIntegrationsSection({ refreshKey, onChanged }: { refreshKey?: unknown; onChanged?: () => void }) {
  const showToast = useToast();
  const [items, setItems] = useState<ProjectIntegration[] | null>(null);
  const [connecting, setConnecting] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string>("");
  const [openDialog, setOpenDialog] = useState(false);
  const [confirmDisconnect, setConfirmDisconnect] = useState<ProjectIntegration | null>(null);

  useEffect(() => {
    if (!HUB_PROJECT) return;
    let alive = true;
    integrationApi
      .project()
      .then((list) => {
        if (alive) setItems(list);
      })
      .catch(() => {
        if (alive) setItems([]);
      });
    return () => {
      alive = false;
    };
  }, [refreshKey]);

  if (!HUB_PROJECT || !items || items.length === 0) return null;

  const isBroken = (it: ProjectIntegration) => Boolean(it.needs_reconnect ?? (it.connected && (it.expired || it.refresh_error)));
  const brokenCount = items.filter((i) => isBroken(i)).length;
  const connectedCount = items.filter((i) => i.connected && !isBroken(i)).length;

  const connect = async (item: ProjectIntegration) => {
    setConnecting(item.id);
    setStatusMsg("Starting sign-in…");
    try {
      const updated = await runIntegrationConnect(item, setStatusMsg);
      setItems(updated);
      onChanged?.();
      void showToast({ body: `Connected ${item.name}`, type: "info", isAutoHide: true, autoHideDuration: 4000 });
    } catch (e) {
      failed(`Couldn't connect ${item.name}`)(e);
    } finally {
      setConnecting(null);
      setStatusMsg("");
    }
  };

  const disconnect = async (item: ProjectIntegration) => {
    setConnecting(item.id);
    try {
      const updated = await integrationApi.disconnect(item.id);
      setItems(updated);
      onChanged?.();
      void showToast({ body: `Disconnected ${item.name}`, type: "info", isAutoHide: true, autoHideDuration: 4000 });
    } catch (e) {
      failed(`Couldn't disconnect ${item.name}`)(e);
    } finally {
      setConnecting(null);
    }
  };

  const rowDesc = (it: ProjectIntegration) => {
    if (connecting === it.id && statusMsg) return statusMsg;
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
  };

  return (
    <>
      <Collapsible
        xstyle={styles.section}
        trigger={
          <HStack gap={2} vAlign="center" hAlign="between" xstyle={styles.trigger}>
            <HStack gap={2} vAlign="center">
              <IconPlug />
              <Text weight="medium">Integrations</Text>
            </HStack>
            {brokenCount > 0 ? (
              <Badge variant="error" label={brokenCount} />
            ) : connectedCount > 0 ? (
              <Badge variant="success" label={connectedCount} />
            ) : undefined}
          </HStack>
        }
      >
        <VStack gap={3} xstyle={styles.body}>
          <List density="compact" hasDividers>
            {items.slice(0, SHOWN).map((it) => {
              const broken = isBroken(it);
              return (
                <ListItem
                  key={it.id}
                  label={
                    <HStack gap={2} vAlign="center">
                      <IntegrationStateDot item={it} broken={broken} />
                      <Text>{it.name}</Text>
                    </HStack>
                  }
                  description={
                    <Text type="supporting" color="secondary">
                      {rowDesc(it)}
                    </Text>
                  }
                  endContent={
                    <Button
                      size="sm"
                      variant={it.connected && !broken ? "ghost" : "secondary"}
                      label={it.connected ? "Reconnect" : "Connect"}
                      isDisabled={connecting !== null}
                      isLoading={connecting === it.id}
                      onClick={() => void connect(it)}
                    />
                  }
                />
              );
            })}
          </List>
          <HStack gap={2} vAlign="center">
            <Button size="sm" label="Manage integrations" onClick={() => setOpenDialog(true)} />
            {items.length > SHOWN && (
              <Text type="supporting" color="secondary">
                {items.length - SHOWN} more
              </Text>
            )}
          </HStack>
        </VStack>
      </Collapsible>

      {openDialog && (
        <AppDialog
          title="Integrations"
          subtitle="Connect external OAuth 2.0 services configured by your hub admin. Tokens are stored encrypted for this project and exposed to its nodes in os.environ."
          width={580}
          onClose={() => setOpenDialog(false)}
          footer={<Button label="Done" onClick={() => setOpenDialog(false)} />}
        >
          <VStack gap={4}>
            <Banner
              status="info"
              title="Shared with all editors of this project"
              description="Tokens saved here are encrypted at rest, redacted from logs, and available to every editor, node, and schedule in this project. Expired credentials are withheld from runs until reconnected. For per-user credentials without storing tokens in the project, use Run Identity."
            />
            <List hasDividers>
              {items.map((it) => {
                const broken = isBroken(it);
                return (
                  <ListItem
                    key={it.id}
                    label={
                      <HStack gap={2} vAlign="center">
                        <IntegrationStateDot item={it} broken={broken} />
                        <Text weight="medium">{it.name}</Text>
                        <Code>{it.env_var}</Code>
                      </HStack>
                    }
                    description={
                      <Text type="supporting" color="secondary">
                        {rowDesc(it)}
                      </Text>
                    }
                    endContent={
                      <HStack gap={1}>
                        <Button
                          size="sm"
                          variant="secondary"
                          label={it.connected ? "Reconnect" : `Connect ${it.name}`}
                          isDisabled={connecting !== null}
                          isLoading={connecting === it.id}
                          onClick={() => void connect(it)}
                        />
                        {it.connected && (
                          <Button
                            size="sm"
                            variant="destructive"
                            label="Disconnect"
                            isDisabled={connecting !== null}
                            onClick={() => setConfirmDisconnect(it)}
                          />
                        )}
                      </HStack>
                    }
                  />
                );
              })}
            </List>
          </VStack>
        </AppDialog>
      )}

      {confirmDisconnect && (
        <AlertDialog
          isOpen
          title={`Disconnect ${confirmDisconnect.name}?`}
          description={`Removes the stored token for os.environ["${confirmDisconnect.env_var}"] from this project.`}
          actionLabel="Disconnect"
          actionVariant="destructive"
          onOpenChange={(open) => {
            if (!open) setConfirmDisconnect(null);
          }}
          onAction={() => {
            const target = confirmDisconnect;
            setConfirmDisconnect(null);
            void disconnect(target);
          }}
        />
      )}
    </>
  );
}
