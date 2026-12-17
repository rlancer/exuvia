import { useEffect, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { AlertDialog } from "@astryxdesign/core/AlertDialog";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Code } from "@astryxdesign/core/Code";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { HStack } from "@astryxdesign/core/HStack";
import { List, ListItem } from "@astryxdesign/core/List";
import { Selector } from "@astryxdesign/core/Selector";
import { Switch } from "@astryxdesign/core/Switch";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { TextInput } from "@astryxdesign/core/TextInput";
import { useToast } from "@astryxdesign/core/Toast";
import { VStack } from "@astryxdesign/core/VStack";
import {
  HUB_PROJECT,
  integrationApi,
  type AdminIntegration,
  type IntegrationMode,
  type ProjectIntegration,
} from "./api";
import { IconPlug } from "./icons";
import { CUSTOM_SCRIPT_EXAMPLE, runIntegrationConnect } from "./integrationRunner";
import { failed } from "./toast";
import { AppDialog } from "./ui/AppDialog";
import { StateDot } from "./ui/state";

const SHOWN = 6;

const MODE_LABELS: Record<IntegrationMode, string> = {
  oauth: "OAuth 2.0",
  custom: "Custom JS",
};

const styles = stylex.create({
  section: { paddingInline: spacingVars["--spacing-3"] },
  body: { paddingBottom: spacingVars["--spacing-3"] },
  trigger: { width: "100%" },
  grow: { flex: 1 },
  mono: { fontFamily: "var(--exuvia-font-mono, monospace)" },
});

// ---------------------------------------------------------------------------
// Admin Panel: configure hub integrations (OAuth 2.0 or custom admin JS)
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
  const showToast = useToast();
  const copyCallback = (url: string) => {
    void navigator.clipboard?.writeText(url).then(() => {
      void showToast({ body: "Callback URL copied", type: "info", isAutoHide: true, autoHideDuration: 3000 });
    });
  };
  const cfg = existing?.config ?? {};
  const [id, setId] = useState(existing?.id ?? "");
  const [name, setName] = useState(existing?.name ?? "");
  const [description, setDescription] = useState(existing?.description ?? "");
  const [mode, setMode] = useState<IntegrationMode>(existing?.mode ?? "oauth");
  const [envVar, setEnvVar] = useState(existing?.env_var ?? "");
  // OAuth fields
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
  // Custom JS field
  const [script, setScript] = useState(String(cfg.script ?? ""));

  const slug = (existing?.id ?? id.trim().toLowerCase()) || "<id>";
  const callbackUrl = `${location.origin}/api/integrations/${slug}/callback`;

  const valid =
    Boolean((existing ? existing.id : id.trim()) && name.trim() && envVar.trim()) &&
    (mode === "oauth" ? Boolean(authorizeUrl.trim() && tokenUrl.trim() && clientId.trim()) : Boolean(script.trim()));

  const submit = () => {
    const config: Record<string, unknown> =
      mode === "oauth"
        ? {
            authorize_url: authorizeUrl.trim(),
            token_url: tokenUrl.trim(),
            client_id: clientId.trim(),
            scopes: scopes.trim(),
            pkce,
            token_auth_method: tokenAuthMethod,
            account_url: accountUrl.trim(),
            account_field: accountField.trim() || "email",
          }
        : { script };
    onSave(() =>
      integrationApi.save(existing?.id, {
        id: existing ? existing.id : id.trim().toLowerCase(),
        name: name.trim(),
        description: description.trim(),
        mode,
        env_var: envVar.trim(),
        config,
        client_secret: mode === "oauth" && clientSecret.trim() ? clientSecret.trim() : undefined,
        clear_client_secret: mode === "oauth" && clearSecret,
      }),
    );
  };

  return (
    <AppDialog
      title={existing ? `Edit ${existing.name}` : "New integration"}
      subtitle="Project editors connect on the provider's web page; Exuvia stores the token encrypted per project."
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
        <Selector
          label="Connection flow"
          value={mode}
          options={[
            { value: "oauth", label: "OAuth 2.0 (Authorization Code + PKCE, auto-refresh)" },
            { value: "custom", label: "Custom JS (admin script triggered on Connect)" },
          ]}
          onChange={(v) => {
            if (v === "oauth" || v === "custom") setMode(v);
          }}
        />
        <HStack gap={3}>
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
          endContent={<Button size="sm" label="Copy" onClick={() => copyCallback(callbackUrl)} />}
        />
        {mode === "oauth" ? (
          <VStack gap={3}>
            <TextInput label="Authorize URL" value={authorizeUrl} onChange={setAuthorizeUrl} placeholder="https://provider.example.com/oauth/authorize" />
            <TextInput label="Token URL" value={tokenUrl} onChange={setTokenUrl} placeholder="https://provider.example.com/oauth/token" />
            <HStack gap={3}>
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
            <HStack gap={3}>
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
            <HStack gap={3}>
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
          </VStack>
        ) : (
          <VStack gap={2}>
            <HStack gap={2} vAlign="center">
              <Text type="supporting" color="secondary">
                Async JS body receiving <Code>exuvia</Code> (<Code>openPopup</Code>, <Code>awaitCallback</Code>, <Code>saveToken</Code>,{" "}
                <Code>callbackUrl</Code>, <Code>state</Code>).
              </Text>
              <Button size="sm" variant="ghost" label="Insert example" onClick={() => setScript(CUSTOM_SCRIPT_EXAMPLE)} />
            </HStack>
            <TextArea
              label="Connect script (JavaScript)"
              value={script}
              onChange={setScript}
              rows={12}
              hasSpellCheck={false}
              controlXstyle={styles.mono}
              placeholder={CUSTOM_SCRIPT_EXAMPLE}
            />
          </VStack>
        )}
      </VStack>
    </AppDialog>
  );
}

export function AdminIntegrations() {
  const showToast = useToast();
  const [items, setItems] = useState<AdminIntegration[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<AdminIntegration | "new" | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<AdminIntegration | null>(null);

  const copyCallback = (url: string) => {
    void navigator.clipboard?.writeText(url).then(() => {
      void showToast({ body: "Callback URL copied", type: "info", isAutoHide: true, autoHideDuration: 3000 });
    });
  };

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

  useEffect(() => {
    void run(integrationApi.admin);
  }, []);

  return (
    <VStack gap={4}>
      <HStack gap={2} wrap="wrap">
        <Button label="New integration" variant="primary" onClick={() => setEditing("new")} />
        <Button label="Refresh" isDisabled={busy} onClick={() => void run(integrationApi.admin)} />
      </HStack>
      {items?.length === 0 && (
        <Text color="secondary">
          No integrations yet. Add an OAuth 2.0 provider or custom JS login flow so project editors can connect external accounts under Project
          Settings.
        </Text>
      )}
      {!!items?.length && (
        <List hasDividers>
          {items.map((it) => (
            <ListItem
              key={it.id}
              label={
                <HStack gap={2} vAlign="center">
                  <Text weight="medium">{it.name}</Text>
                  <Code>{it.env_var}</Code>
                  <Badge variant="neutral" label={MODE_LABELS[it.mode]} />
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
                  <Button size="sm" label="Copy callback" variant="ghost" onClick={() => copyCallback(it.callback_url)} />
                  <Button size="sm" label="Edit" isDisabled={busy} onClick={() => setEditing(it)} />
                  <Button size="sm" label="Delete" variant="destructive" isDisabled={busy} onClick={() => setConfirmDelete(it)} />
                </HStack>
              }
            />
          ))}
        </List>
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
export function ProjectIntegrationsSection({ onChanged }: { onChanged?: () => void }) {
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
  }, []);

  if (!HUB_PROJECT || !items || items.length === 0) return null;

  const needsReconnect = (it: ProjectIntegration) => Boolean(it.connected && (it.expired || it.refresh_error || it.needs_reconnect));
  const connectedCount = items.filter((i) => i.connected && !needsReconnect(i)).length;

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
          <HStack gap={2} vAlign="center" xstyle={styles.trigger}>
            <IconPlug />
            <Text weight="medium">Integrations</Text>
            <span {...stylex.props(styles.grow)} />
            {connectedCount > 0 && <Badge variant="success" label={connectedCount} />}
          </HStack>
        }
      >
        <VStack gap={3} xstyle={styles.body}>
          <List density="compact" hasDividers>
            {items.slice(0, SHOWN).map((it) => {
              const broken = needsReconnect(it);
              return (
                <ListItem
                  key={it.id}
                  label={
                    <HStack gap={2} vAlign="center">
                      <StateDot
                        state={it.connected ? (broken ? "failed" : "ready") : "none"}
                        label={
                          it.connected
                            ? it.expired
                              ? "Expired"
                              : it.refresh_error
                                ? "Refresh failed"
                                : "Connected"
                            : "Not connected"
                        }
                      />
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
          subtitle="Connect external services configured by your hub admin. Tokens are stored encrypted for this project and exposed to its nodes in os.environ."
          width={580}
          onClose={() => setOpenDialog(false)}
          footer={<Button label="Done" onClick={() => setOpenDialog(false)} />}
        >
          <VStack gap={4}>
            <Banner
              status="info"
              title="Project-level credentials"
              description="Tokens saved here are encrypted at rest, redacted from logs, and available to every node and schedule in this project. Expired credentials are withheld from runs until reconnected."
            />
            <List hasDividers>
              {items.map((it) => {
                const broken = needsReconnect(it);
                return (
                  <ListItem
                    key={it.id}
                    label={
                      <HStack gap={2} vAlign="center">
                        <StateDot
                          state={it.connected ? (broken ? "failed" : "ready") : "none"}
                          label={
                            it.connected
                              ? it.expired
                                ? "Expired"
                                : it.refresh_error
                                  ? "Refresh failed"
                                  : "Connected"
                              : "Not connected"
                          }
                        />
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
                          variant={it.connected && !broken ? "secondary" : "primary"}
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
