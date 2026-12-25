import { useCallback, useEffect, useRef, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { AlertDialog } from "@astryxdesign/core/AlertDialog";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Center } from "@astryxdesign/core/Center";
import { Code } from "@astryxdesign/core/Code";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Link } from "@astryxdesign/core/Link";
import { List, ListItem } from "@astryxdesign/core/List";
import { MetadataListItem } from "@astryxdesign/core/MetadataList";
import { Spinner } from "@astryxdesign/core/Spinner";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { useToast } from "@astryxdesign/core/Toast";
import { VStack } from "@astryxdesign/core/VStack";
import { integrationApi, type AdminIntegration, type IntegrationPlugin } from "./api";
import { workbenchUrl } from "./hubUrls";
import { IconCode, IconKey, IconPencil, IconPlug, IconPlus } from "./icons";
import { available, setupOf, type Setup } from "./integrationCatalog";
import {
  CallbackUrl,
  EMPTY_DRAFT,
  Facts,
  InstallDialog,
  IntegrationForm,
  LoadManifestDialog,
  PluginNotes,
  Problem,
  type ManifestDraft,
  type PluginSource,
} from "./IntegrationSetup";
import { useCopyToast } from "./toast";
import { AppDialog } from "./ui/AppDialog";
import { StateDot } from "./ui/state";
import { ago } from "./util";

/** The one dialog that is open. `from` is where Back goes. */
type Open =
  | { is: "manage"; id: string }
  | { is: "edit"; id: string }
  | { is: "new" }
  | { is: "load" }
  | { is: "install"; plugin: IntegrationPlugin; source: PluginSource; from?: Open };

/** How many plugins fit on the page before a field to find one is worth its place. */
const MANY = 8;

const SETUP: Record<Setup, { action: string; needs: string }> = {
  automatic: { action: "Install", needs: "Nothing to set up" },
  ready: { action: "Install", needs: "Nothing to set up" },
  client: { action: "Set up", needs: "Needs a client ID from the provider" },
};

const projects = (n: number) => `${n} ${n === 1 ? "project" : "projects"}`;
const connected = (it: AdminIntegration) => (it.connected_projects ? `Connected in ${projects(it.connected_projects)}` : "Not connected in any project");

/**
 * The integrations of the hub: the ones installed, the ones it can install, and the two ways to add a provider
 * that is in neither. Everything about one of them is in its dialog.
 */
export function AdminIntegrations() {
  const showToast = useToast();
  const [items, setItems] = useState<AdminIntegration[] | null>(null);
  const [plugins, setPlugins] = useState<IntegrationPlugin[] | null>(null);
  const [problems, setProblems] = useState<{ items?: string; plugins?: string }>({});
  const [loading, setLoading] = useState(false);
  const [open, setOpen] = useState<Open | null>(null);
  const [draft, setDraft] = useState<ManifestDraft>(EMPTY_DRAFT);
  const [typed, setTyped] = useState("");
  // Where the focus goes once the dialogs are closed, when what opened them may be gone from the page.
  const [focus, setFocus] = useState<string | null>(null);
  const page = useRef<HTMLDivElement>(null);

  const load = useCallback(async () => {
    setLoading(true);
    const [its, plugs] = await Promise.allSettled([integrationApi.admin(), integrationApi.plugins()]);
    if (its.status === "fulfilled") setItems(its.value);
    if (plugs.status === "fulfilled") setPlugins(plugs.value);
    const why = (r: PromiseSettledResult<unknown>) => (r.status === "rejected" ? (r.reason as Error).message : undefined);
    setProblems({ items: why(its), plugins: why(plugs) });
    setLoading(false);
  }, []);
  useEffect(() => {
    void load();
  }, [load]);

  // `&install=<id>`: a project's Data sources page sends an admin here to set that plugin up. Once, not again on a reload.
  useEffect(() => {
    if (!items || !plugins) return;
    const url = new URL(location.href);
    const id = url.searchParams.get("install");
    if (!id) return;
    url.searchParams.delete("install");
    history.replaceState(history.state, "", url);
    const plugin = available(plugins, items).find((p) => p.id === id);
    if (plugin) setOpen({ is: "install", plugin, source: { plugin: id } });
  }, [items, plugins]);

  useEffect(() => {
    if (!focus || open) return;
    page.current?.querySelector<HTMLElement>(`[data-focus="${CSS.escape(focus)}"]`)?.focus();
    setFocus(null);
  }, [focus, open]);

  const say = (body: string) => void showToast({ body, type: "info", isAutoHide: true, autoHideDuration: 6000 });
  const taken = items?.map((it) => it.id) ?? [];
  const like = items?.[0]?.callback_url ?? plugins?.[0]?.callback_url;
  const active = open?.is === "manage" || open?.is === "edit" ? items?.find((it) => it.id === open.id) : undefined;
  const offered = available(plugins ?? [], items ?? []);
  const found = available(plugins ?? [], items ?? [], typed);
  const close = () => setOpen(null);

  if (!items && !plugins && !problems.items && !problems.plugins)
    return (
      <Center padding={10}>
        <Spinner label="Loading…" />
      </Center>
    );
  return (
    <VStack gap={8} ref={page}>
      <VStack gap={3}>
        <HStack gap={2} hAlign="between" vAlign="center">
          <Heading level={2}>Installed</Heading>
          <Button size="sm" variant="ghost" label="Refresh" data-focus="refresh" isLoading={loading && items !== null} onClick={() => void load()} />
        </HStack>
        {problems.items && <NotLoaded what="the installed integrations" why={problems.items} again={load} />}
        {items?.length === 0 && (
          <Text color="secondary">
            None yet. Once one is installed, project editors connect their own accounts to it under Data → Connections &amp; OAuth.
          </Text>
        )}
        {!!items?.length && (
          <List hasDividers edge="flush" xstyle={styles.list}>
            {items.map((it) => (
              <ListItem
                key={it.id}
                align="first-line"
                startContent={<StateDot state={it.connected_projects ? "ready" : "none"} label={connected(it)} />}
                label={<Text weight="semibold">{it.name}</Text>}
                description={
                  <VStack gap={0.5}>
                    <Text type="supporting" color="secondary">
                      {connected(it)}
                      {it.managed && " · Managed by the host"}
                    </Text>
                    {it.description && (
                      <Text type="supporting" color="secondary" maxLines={2}>
                        {it.description}
                      </Text>
                    )}
                  </VStack>
                }
                endContent={
                  <Button size="sm" label={`${it.managed ? "View" : "Manage"} ${it.name}`} data-focus={it.id} onClick={() => setOpen({ is: "manage", id: it.id })}>
                    {it.managed ? "View" : "Manage"}
                  </Button>
                }
              />
            ))}
          </List>
        )}
      </VStack>

      <VStack gap={3}>
        <Heading level={2}>Available to install</Heading>
        {problems.plugins && <NotLoaded what="the plugins" why={problems.plugins} again={load} />}
        {plugins && items && offered.length === 0 && (
          <Text color="secondary">{plugins.length ? "Every plugin this hub offers is installed." : "This hub offers no plugins."}</Text>
        )}
        {offered.length > MANY && (
          <TextInput label="Find a plugin" isLabelHidden placeholder="Find a plugin" value={typed} onChange={setTyped} hasSpellCheck={false} hasClear width="100%" />
        )}
        {offered.length > 0 && found.length === 0 && <Text color="secondary">No plugin matches “{typed.trim()}”.</Text>}
        {items && found.length > 0 && (
          <List hasDividers edge="flush" xstyle={styles.list}>
            {found.map((p) => {
              const setup = setupOf(p);
              return (
                <ListItem
                  key={p.id}
                  align="first-line"
                  label={<Text weight="semibold">{p.name}</Text>}
                  description={
                    <VStack gap={1}>
                      {p.description && (
                        <Text type="supporting" color="secondary" maxLines={2}>
                          {p.description}
                        </Text>
                      )}
                      <HStack gap={1} vAlign="center">
                        {setup === "client" ? <IconKey /> : <IconPlug />}
                        <Text type="supporting" color="primary" weight="normal">
                          {SETUP[setup].needs}
                        </Text>
                      </HStack>
                    </VStack>
                  }
                  endContent={
                    <Button
                      size="sm"
                      label={`${SETUP[setup].action} ${p.name}`}
                      onClick={() => setOpen({ is: "install", plugin: p, source: { plugin: p.id } })}
                    >
                      {SETUP[setup].action}
                    </Button>
                  }
                />
              );
            })}
          </List>
        )}
      </VStack>

      <VStack gap={3}>
        <Heading level={2}>Not in the list?</Heading>
        <List hasDividers edge="flush" xstyle={styles.list}>
          <ListItem
            startContent={<IconCode />}
            label={<Text weight="semibold">Load a manifest</Text>}
            description={
              <Text type="supporting" color="secondary">
                From a URL or as JSON: a plugin someone shared, or an integration copied from another hub.
              </Text>
            }
            endContent={
              <Button
                size="sm"
                label="Load a manifest"
                onClick={() => {
                  setDraft(EMPTY_DRAFT);
                  setOpen({ is: "load" });
                }}
              >
                Load
              </Button>
            }
          />
          <ListItem
            startContent={<IconPencil />}
            label={<Text weight="semibold">Enter a provider by hand</Text>}
            description={
              <Text type="supporting" color="secondary">
                Anything that signs people in with OAuth 2.0. For another kind of sign-in, use <Code>EXUVIA_ACTIONS</Code> with run identity.
              </Text>
            }
            endContent={
              <Button size="sm" icon={<IconPlus />} label="New integration" isDisabled={!items} onClick={() => setOpen({ is: "new" })}>
                New
              </Button>
            }
          />
        </List>
      </VStack>

      {open?.is === "manage" && active && (
        <ManageDialog
          it={active}
          plugin={plugins?.find((p) => p.id === active.id)}
          onEdit={() => setOpen({ is: "edit", id: active.id })}
          onCopy={(plugin) => setOpen({ is: "install", plugin, source: { plugin: plugin.id }, from: open })}
          onRemoved={(next) => {
            setItems(next);
            setFocus("refresh");
            close();
            say(`${active.name} is deleted.`);
          }}
          onClose={() => {
            setFocus(active.id);
            close();
          }}
        />
      )}
      {open?.is === "load" && (
        <LoadManifestDialog
          draft={draft}
          onDraft={setDraft}
          onLoaded={(plugin, source) => setOpen({ is: "install", plugin, source, from: open })}
          onClose={close}
        />
      )}
      {open?.is === "install" && (
        <InstallDialog
          plugin={open.plugin}
          source={open.source}
          taken={taken}
          isCopy={taken.includes(open.plugin.id)}
          onInstalled={(id, next, message) => {
            setItems(next);
            setTyped("");
            setFocus(id);
            close();
            say(message);
          }}
          onBack={open.from && (() => setOpen(open.from ?? null))}
          onClose={close}
        />
      )}
      {(open?.is === "new" || (open?.is === "edit" && active)) && (
        <IntegrationForm
          existing={active}
          like={like}
          taken={taken}
          onSaved={(id, next) => {
            setItems(next);
            setFocus(id);
            if (active) setOpen({ is: "manage", id });
            else close();
            say(active ? "Changes saved." : "The integration is created. Editors connect it under Data → Connections & OAuth.");
          }}
          onBack={active && (() => setOpen({ is: "manage", id: active.id }))}
          onClose={() => {
            if (active) setFocus(active.id);
            close();
          }}
        />
      )}
    </VStack>
  );
}

function NotLoaded({ what, why, again }: { what: string; why: string; again: () => Promise<void> }) {
  return (
    <Banner
      role="alert"
      status="error"
      title={`Could not load ${what}`}
      description={why}
      endContent={<Button size="sm" label="Try again" onClick={() => void again()} />}
    />
  );
}

/** Everything about one that is installed: who uses it, how it is set up, and what to do with it. */
function ManageDialog({
  it,
  plugin,
  onEdit,
  onCopy,
  onRemoved,
  onClose,
}: {
  it: AdminIntegration;
  /** The plugin of the same ID, when the hub offers one: what a copy is made from. */
  plugin?: IntegrationPlugin;
  onEdit: () => void;
  onCopy: (plugin: IntegrationPlugin) => void;
  onRemoved: (items: AdminIntegration[]) => void;
  onClose: () => void;
}) {
  const copyText = useCopyToast();
  const [busy, setBusy] = useState<"manifest" | "delete" | null>(null);
  const [asking, setAsking] = useState(false);
  const [problem, setProblem] = useState<{ title: string; message: string } | null>(null);
  const act = async (what: "manifest" | "delete", title: string, action: () => Promise<void>) => {
    setProblem(null);
    setBusy(what);
    try {
      await action();
    } catch (e) {
      setProblem({ title, message: (e as Error).message });
    }
    setBusy(null);
  };
  const notes = typeof it.config.setup_notes === "string" ? it.config.setup_notes : "";

  return (
    <AppDialog title={it.name} subtitle={it.description || undefined} width={620} onClose={onClose} footer={<Button label="Done" onClick={onClose} />}>
      <VStack gap={6}>
        {problem && <Problem {...problem} />}
        {it.managed && (
          <Banner
            status="info"
            title="Managed by the host"
            description="It is set in EXUVIA_INTEGRATIONS, so it can't be changed or deleted here. Projects connect it like any other."
          />
        )}
        <VStack gap={2}>
          <Heading level={3}>Projects</Heading>
          {it.connections.length === 0 ? (
            <Text color="secondary">Not connected in any project. Editors connect it under Data → Connections &amp; OAuth.</Text>
          ) : (
            <List hasDividers edge="flush" density="compact">
              {it.connections.map((c) => (
                <ListItem
                  key={c.project}
                  label={<Link href={workbenchUrl(c.project)}>{c.project}</Link>}
                  description={
                    <Text type="supporting" color="secondary" xstyle={styles.breaks}>
                      {[c.account ? `Connected as ${c.account}` : "Connected", c.connected_by && `by ${c.connected_by}`, ago(c.connected_at)].filter(Boolean).join(" · ")}
                    </Text>
                  }
                />
              ))}
            </List>
          )}
        </VStack>
        <VStack gap={3}>
          <Heading level={3}>Setup</Heading>
          <Facts it={it}>
            <MetadataListItem label="Client ID">
              <Text xstyle={styles.breaks}>{String(it.config.client_id ?? "")}</Text>
            </MetadataListItem>
            <MetadataListItem label="Client secret">
              <Text>{it.has_client_secret ? "Saved" : "None"}</Text>
            </MetadataListItem>
          </Facts>
          <CallbackUrl url={it.callback_url} />
          {notes && <PluginNotes text={notes} />}
        </VStack>
        <HStack gap={2} wrap="wrap">
          {!it.managed && <Button label="Edit" isDisabled={!!busy} onClick={onEdit} />}
          <Button
            label="Copy manifest"
            tooltip="Its setup without the client ID and secret, to load on another hub"
            isLoading={busy === "manifest"}
            onClick={() =>
              void act("manifest", `Could not export ${it.name}`, async () => {
                await copyText(JSON.stringify(await integrationApi.manifest(it.id), null, 2), `${it.name} manifest`);
              })
            }
          />
          {plugin && <Button label="Install a copy" isDisabled={!!busy} onClick={() => onCopy(plugin)} />}
          {!it.managed && <Button label="Delete" variant="destructive" isLoading={busy === "delete"} onClick={() => setAsking(true)} />}
        </HStack>
      </VStack>
      {asking && (
        <AlertDialog
          isOpen
          title={`Delete ${it.name}?`}
          description={
            it.connected_projects
              ? `This disconnects ${projects(it.connected_projects)} and deletes the tokens. Their nodes no longer get ${it.env_var}.`
              : "No project is connected to it."
          }
          actionLabel="Delete"
          actionVariant="destructive"
          onOpenChange={setAsking}
          onAction={() => {
            setAsking(false);
            void act("delete", `Could not delete ${it.name}`, async () => onRemoved(await integrationApi.remove(it.id)));
          }}
        />
      )}
    </AppDialog>
  );
}

const styles = stylex.create({
  breaks: { overflowWrap: "anywhere" },
  // Not clipped at its edge, where the focus ring of a row's button is.
  list: { overflow: "visible" },
});
