import { useEffect, useRef, useState, type ReactNode } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars, radiusVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Code } from "@astryxdesign/core/Code";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Link } from "@astryxdesign/core/Link";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
import { Selector } from "@astryxdesign/core/Selector";
import { Switch } from "@astryxdesign/core/Switch";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";
import { integrationApi, type AdminIntegration, type IntegrationPlugin } from "./api";
import { Code as CodeBlock } from "./Code";
import { IconCopy } from "./icons";
import { agentSetupPrompt, callbackUrl, copyOf, hostsOf, idProblem, linked, setupOf, sourceOf, variablesOf } from "./integrationCatalog";
import { useCopyToast } from "./toast";
import { AppDialog } from "./ui/AppDialog";

/** Where an install reads the manifest from: a plugin the hub offers, or one loaded by URL or as JSON. */
export type PluginSource = { plugin: string } | { url: string } | { manifest: Record<string, unknown> };

const COLUMNS = { minWidth: 220 };
const wrong = (message: string | undefined) => (message ? { type: "error" as const, message } : undefined);

/** The form's content, and `refuse`: takes the focus to the first field that is wrong, once the form shows it, with why
 * in view: that is below the field, which can be taller than what a phone shows of the dialog. */
function useRefusal() {
  const ref = useRef<HTMLDivElement>(null);
  const [refused, setRefused] = useState(0);
  useEffect(() => {
    const field = refused ? ref.current?.querySelector<HTMLElement>('[aria-invalid="true"]') : null;
    if (!field) return;
    field.focus();
    const why = document.getElementById(field.getAttribute("aria-describedby")?.split(" ").at(-1) ?? "");
    // The field with it first: it slides in, so for a moment it is higher than where it ends.
    for (const e of [why?.parentElement, why]) e?.scrollIntoView({ block: "nearest" });
  }, [refused]);
  return { ref, refuse: () => setRefused((n) => n + 1) };
}

/** What went wrong, in the dialog it went wrong in until it is tried again. It comes into view: the dialog may be scrolled. */
export function Problem({ title, message }: { title: string; message: string }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // In braces: some browsers answer with a promise, which React would call as the effect's cleanup.
    ref.current?.scrollIntoView({ block: "nearest" });
  }, [message]);
  return (
    <div ref={ref}>
      <Banner role="alert" status="error" title={title} description={message} />
    </div>
  );
}

/** A plugin's text, with its web addresses as links. */
export function Notes({ text }: { text: string }) {
  return (
    <Text xstyle={styles.breaks}>
      {linked(text).map((part, i) =>
        part.href ? (
          <Link key={i} href={part.href} isExternalLink>
            {part.text}
          </Link>
        ) : (
          part.text
        ),
      )}
    </Text>
  );
}

/** The callback URL, to paste into the provider's form. */
export function CallbackUrl({ url }: { url: string }) {
  const copyText = useCopyToast();
  return (
    <VStack gap={1}>
      <Text weight="medium">Callback URL</Text>
      <div {...stylex.props(styles.copied)}>
        <Text type="code" xstyle={[styles.breaks, styles.address]}>
          {url}
        </Text>
        <Button size="sm" icon={<IconCopy />} label="Copy callback URL" xstyle={styles.whole} onClick={() => copyText(url, "Callback URL")}>
          Copy
        </Button>
      </div>
      <Text type="supporting" color="secondary">
        The provider may call it a redirect URI.
      </Text>
    </VStack>
  );
}

function Part({ title, about, children }: { title: string; about?: ReactNode; children: ReactNode }) {
  return (
    <VStack gap={3}>
      <VStack gap={1}>
        <Heading level={3}>{title}</Heading>
        {about}
      </VStack>
      {children}
    </VStack>
  );
}

/** What seldom needs a change, closed until asked for or until something in it is wrong. */
function More({ label, isOpen, onOpenChange, children }: { label: string; isOpen: boolean; onOpenChange: (open: boolean) => void; children: ReactNode }) {
  return (
    <Collapsible isOpen={isOpen} onOpenChange={onOpenChange} chevronPosition="start" trigger={<Text weight="medium">{label}</Text>}>
      <VStack gap={3} paddingBlock={2}>
        {children}
      </VStack>
    </Collapsible>
  );
}

/** What an integration gives a project and asks of the person who connects: the same facts before the install and after. */
export function Facts({ it, children }: { it: { env_var: string; config: Record<string, unknown> }; children?: ReactNode }) {
  const scopes = String(it.config.scopes ?? "").split(" ").filter(Boolean);
  const hosts = hostsOf(it.config);
  return (
    <MetadataList>
      <MetadataListItem label="Variables">
        <VStack gap={1} hAlign="start">
          {variablesOf(it).map((v) => (
            <Code key={v.name} xstyle={styles.breaks}>
              {v.value === undefined ? v.name : `${v.name}=${v.value}`}
            </Code>
          ))}
        </VStack>
      </MetadataListItem>
      <MetadataListItem label="Asks for">
        {scopes.length ? (
          <HStack gap={1} wrap="wrap">
            {scopes.map((s) => (
              <Code key={s} xstyle={styles.breaks}>
                {s}
              </Code>
            ))}
          </HStack>
        ) : (
          <Text>The provider&apos;s default access</Text>
        )}
      </MetadataListItem>
      {hosts.length > 0 && (
        <MetadataListItem label="Provider at">
          <Text xstyle={styles.breaks}>{hosts.join(", ")}</Text>
        </MetadataListItem>
      )}
      {children}
    </MetadataList>
  );
}

/** What was typed to load a manifest: kept by the page, so Back finds it. */
export type ManifestDraft = { from: "url" | "json"; url: string; json: string };
export const EMPTY_DRAFT: ManifestDraft = { from: "url", url: "", json: "" };

/** A plugin that is not in the list: its manifest, from a URL or pasted. */
export function LoadManifestDialog({
  draft,
  onDraft,
  onLoaded,
  onClose,
}: {
  draft: ManifestDraft;
  onDraft: (d: ManifestDraft) => void;
  onLoaded: (plugin: IntegrationPlugin, source: PluginSource) => void;
  onClose: () => void;
}) {
  const { ref, refuse } = useRefusal();
  const [busy, setBusy] = useState(false);
  // Why the last load failed, by the field with the text it was about: it stays until that is changed or loaded again.
  const [problem, setProblem] = useState<{ field: "url" | "json"; text: string; message: string } | null>(null);
  const problemOf = (field: "url" | "json") =>
    problem?.field === field && problem.text === draft[field] ? wrong(problem.message) : undefined;

  const load = async () => {
    const field = draft.from;
    const text = draft[field].trim();
    const fail = (message: string) => {
      setProblem({ field, text: draft[field], message });
      refuse();
    };
    if (busy) return;
    if (!text) return fail(field === "url" ? "Enter the address of a manifest." : "Paste a manifest.");
    setProblem(null);
    let source: { url: string } | { manifest: Record<string, unknown> } = { url: text };
    if (field === "json") {
      let parsed: unknown;
      try {
        parsed = JSON.parse(text);
      } catch (e) {
        return fail(`This is not valid JSON: ${(e as Error).message}`);
      }
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return fail("The manifest must be a JSON object.");
      source = { manifest: parsed as Record<string, unknown> };
    }
    setBusy(true);
    try {
      onLoaded(await integrationApi.preview(source), source);
    } catch (e) {
      fail((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <AppDialog
      title="Load a manifest"
      subtitle="A manifest is a JSON file that describes a provider. You see what it does before anything is installed."
      width={560}
      onClose={onClose}
      onSubmit={() => void load()}
      footer={(form) => (
        <>
          <Button label="Cancel" onClick={onClose} />
          <Button type="submit" form={form} variant="primary" label="Load manifest" isLoading={busy} />
        </>
      )}
    >
      <VStack gap={4} ref={ref}>
        <SegmentedControl label="Load from" value={draft.from} onChange={(v) => onDraft({ ...draft, from: v as ManifestDraft["from"] })}>
          <SegmentedControlItem value="url" label="From a URL" />
          <SegmentedControlItem value="json" label="Paste JSON" />
        </SegmentedControl>
        {draft.from === "url" ? (
          <TextInput
            label="Manifest URL"
            value={draft.url}
            onChange={(url) => onDraft({ ...draft, url })}
            status={problemOf("url")}
            description="The address of the raw JSON file, not of a page about it."
            placeholder="https://raw.githubusercontent.com/acme/exuvia-plugin/main/plugin.json"
            hasSpellCheck={false}
            width="100%"
          />
        ) : (
          <TextArea
            label="Manifest JSON"
            value={draft.json}
            onChange={(json) => onDraft({ ...draft, json })}
            status={problemOf("json")}
            description="Copy manifest, on an integration of another hub, gives one without its client ID and secret."
            placeholder='{"schema_version": 1, "id": "example", "name": "Example", "env_var": "EXAMPLE_TOKEN", "config": { … }}'
            hasSpellCheck={false}
            rows={10}
            width="100%"
          />
        )}
      </VStack>
    </AppDialog>
  );
}

/** Install a plugin: what the provider needs first, in the order to do it, and what projects will get. */
export function InstallDialog({
  plugin,
  source,
  taken,
  isCopy,
  onInstalled,
  onBack,
  onClose,
}: {
  plugin: IntegrationPlugin;
  source: PluginSource;
  /** The IDs in use on the hub. */
  taken: string[];
  /** One more of a plugin that is installed: it gets a name and an ID of its own. */
  isCopy: boolean;
  onInstalled: (id: string, items: AdminIntegration[], message: string) => void;
  /** Where it was opened from, when that was another dialog. */
  onBack?: () => void;
  onClose: () => void;
}) {
  const setup = setupOf(plugin);
  const [copy] = useState(() => copyOf(plugin.id, taken));
  const [name, setName] = useState(isCopy ? `${plugin.name} ${copy.n}` : plugin.name);
  const [id, setId] = useState(isCopy ? copy.id : plugin.id);
  const [envVar, setEnvVar] = useState(plugin.env_var);
  const [scopes, setScopes] = useState(String(plugin.config.scopes ?? ""));
  const [clientId, setClientId] = useState(String(plugin.config.client_id ?? ""));
  const [clientSecret, setClientSecret] = useState("");
  const [how, setHow] = useState<"manual" | "agent">("manual");
  const [more, setMore] = useState(false);
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const { ref, refuse } = useRefusal();

  const slug = id.trim().toLowerCase();
  const badId = idProblem(slug, taken);
  const noClient = setup === "client" && !clientId.trim() ? "Enter the client ID the provider gave you." : undefined;
  const noName = name.trim() ? undefined : "Enter a name.";
  const noVariable = envVar.trim() ? undefined : "Enter a variable.";
  const registers = plugin.supports_dcr && !clientId.trim();
  const url = callbackUrl(slug || plugin.id, location.origin, plugin.callback_url);
  const notes = typeof plugin.config.setup_notes === "string" ? plugin.config.setup_notes : "";
  const prompt = setup === "client" ? agentSetupPrompt({ name: name.trim() || plugin.name, callbackUrl: url, scopes, config: plugin.config }) : "";

  const install = async () => {
    if (busy) return;
    setTried(true);
    if (badId || noClient || noName || noVariable) {
      if (!isCopy && (badId || noName || noVariable)) setMore(true);
      return refuse();
    }
    setProblem(null);
    setBusy(true);
    try {
      const res = await integrationApi.install({
        ...source,
        id: slug,
        name: name.trim(),
        env_var: envVar.trim(),
        scopes: scopes.trim(),
        client_id: clientId.trim() || undefined,
        client_secret: clientSecret.trim() || undefined,
      });
      onInstalled(
        res.installed.id,
        res.integrations,
        `${res.installed.name} is installed${res.installed.registered ? " and this hub is registered with it" : ""}. Editors connect it under Data → Connections & OAuth.`,
      );
    } catch (e) {
      setProblem((e as Error).message);
      setBusy(false);
    }
  };

  const client = (
    <Grid columns={COLUMNS} gap={3}>
      <TextInput
        label="Client ID"
        value={clientId}
        onChange={setClientId}
        status={wrong(tried ? noClient : undefined)}
        isRequired={setup === "client"}
        isOptional={setup === "automatic"}
        hasSpellCheck={false}
        autoComplete="off"
        width="100%"
      />
      <TextInput
        label="Client secret"
        type="password"
        value={clientSecret}
        onChange={setClientSecret}
        autoComplete="new-password"
        width="100%"
      />
    </Grid>
  );
  const naming = (
    <Grid columns={COLUMNS} gap={3}>
      <TextInput label="Name" value={name} onChange={setName} status={wrong(tried ? noName : undefined)} description="What project editors see." width="100%" />
      <TextInput
        label="Integration ID"
        value={id}
        onChange={setId}
        status={wrong(id !== plugin.id || tried ? badId : undefined)}
        description="Part of the callback URL."
        hasSpellCheck={false}
        width="100%"
      />
      <TextInput
        label="Environment variable"
        value={envVar}
        onChange={setEnvVar}
        status={wrong(tried ? noVariable : undefined)}
        description="Where nodes read the token."
        hasSpellCheck={false}
        width="100%"
      />
    </Grid>
  );

  return (
    <AppDialog
      title={isCopy ? `Install a copy of ${plugin.name}` : setup === "client" ? `Set up ${plugin.name}` : `Install ${plugin.name}`}
      subtitle={plugin.description || undefined}
      width={620}
      onClose={onClose}
      onSubmit={() => void install()}
      footer={(form) => (
        <>
          {onBack ? <Button label="Back" isDisabled={busy} onClick={onBack} /> : <Button label="Cancel" onClick={onClose} />}
          <Button type="submit" form={form} variant="primary" label={registers ? "Register and install" : "Install"} isLoading={busy} />
        </>
      )}
    >
      <VStack gap={6} ref={ref}>
        {problem && <Problem title={`Could not install ${plugin.name}`} message={problem} />}
        {isCopy && (
          <Part
            title="Tell it apart"
            about={
              <Text color="secondary">
                For another account or other access. A project that connects two integrations with the same variable gets only one of the tokens.
              </Text>
            }
          >
            {naming}
          </Part>
        )}
        {setup === "client" && (
          <>
            <Part title="1. Register an app with the provider">
              <SegmentedControl
                size="sm"
                label="How to register the app"
                value={how}
                onChange={(v) => setHow(v === "agent" ? "agent" : "manual")}
                xstyle={styles.start}
              >
                <SegmentedControlItem value="manual" label="By hand" />
                <SegmentedControlItem value="agent" label="Hand it to an agent" />
              </SegmentedControl>
              {how === "manual" ? (
                <>
                  {notes ? <Notes text={notes} /> : <Text>Create an OAuth 2.0 app on the provider&apos;s site, with this callback URL.</Text>}
                  <CallbackUrl url={url} />
                </>
              ) : (
                <VStack gap={2}>
                  <Text color="secondary">
                    Paste this into an agent that can control a browser. It sets up the app on the provider&apos;s site and brings back the client ID and secret for step 2.
                  </Text>
                  <CodeBlock text={prompt} wrap />
                </VStack>
              )}
            </Part>
            <Part title="2. Enter what it gave you" about={<Text>The secret is kept encrypted. Leave it empty if there is none.</Text>}>
              {client}
            </Part>
          </>
        )}
        {setup === "automatic" && (
          <Text>
            Nothing to set up. exuvia registers this hub with {plugin.name} as you install it, and project editors then sign in with their own
            accounts.
          </Text>
        )}
        {setup === "ready" && <Text>The manifest names its client, so there is nothing to register. Check below where it signs people in.</Text>}
        <Part title="What connected projects get">
          <Facts it={{ env_var: envVar.trim() || plugin.env_var, config: { ...plugin.config, scopes } }}>
            <MetadataListItem label="From">
              <Text xstyle={styles.breaks}>{sourceOf(plugin.source)}</Text>
            </MetadataListItem>
          </Facts>
        </Part>
        <VStack gap={2}>
          <More label="More options" isOpen={more} onOpenChange={setMore}>
            {!isCopy && naming}
            <TextInput
              label="Scopes"
              value={scopes}
              onChange={setScopes}
              description="The access to ask for, separated by spaces."
              isOptional
              hasSpellCheck={false}
              width="100%"
            />
            {setup !== "client" && (
              <>
                <Text color="secondary">
                  {setup === "automatic" ? "To use an app you registered yourself, enter its client here." : "The client this hub signs people in with."} Its
                  provider must have this callback URL.
                </Text>
                <CallbackUrl url={url} />
                {client}
              </>
            )}
          </More>
          {setup !== "client" && notes && <PluginNotes text={notes} />}
        </VStack>
      </VStack>
    </AppDialog>
  );
}

/** Notes for whoever uses the integration, closed: nothing in them is needed to install it. */
export function PluginNotes({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  return (
    <More label="Notes from the plugin" isOpen={open} onOpenChange={setOpen}>
      <Notes text={text} />
    </More>
  );
}

const text = (v: unknown, otherwise = "") => String(v ?? otherwise);

/** A provider entered by hand, or a change to one that is installed. */
export function IntegrationForm({
  existing,
  like,
  taken,
  onSaved,
  onBack,
  onClose,
}: {
  existing?: AdminIntegration;
  /** A callback URL of this hub, for the address of a new one. */
  like?: string;
  taken: string[];
  onSaved: (id: string, items: AdminIntegration[]) => void;
  onBack?: () => void;
  onClose: () => void;
}) {
  const cfg = existing?.config ?? {};
  const [id, setId] = useState("");
  const [name, setName] = useState(existing?.name ?? "");
  const [description, setDescription] = useState(existing?.description ?? "");
  const [envVar, setEnvVar] = useState(existing?.env_var ?? "");
  const [authorizeUrl, setAuthorizeUrl] = useState(text(cfg.authorize_url));
  const [tokenUrl, setTokenUrl] = useState(text(cfg.token_url));
  const [clientId, setClientId] = useState(text(cfg.client_id));
  const [clientSecret, setClientSecret] = useState("");
  const [clearSecret, setClearSecret] = useState(false);
  const [scopes, setScopes] = useState(text(cfg.scopes));
  const [pkce, setPkce] = useState(cfg.pkce !== false);
  const [tokenAuthMethod, setTokenAuthMethod] = useState(text(cfg.token_auth_method, "basic"));
  const [accountUrl, setAccountUrl] = useState(text(cfg.account_url));
  const [accountField, setAccountField] = useState(text(cfg.account_field, "email"));
  const [specUrl, setSpecUrl] = useState(text(cfg.spec_url));
  const [more, setMore] = useState(false);
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const { ref, refuse } = useRefusal();

  const slug = existing?.id ?? id.trim().toLowerCase();
  const badId = existing ? undefined : idProblem(slug, taken);
  const need = (value: string, what: string) => (value.trim() ? undefined : `Enter ${what}.`);
  const missing = {
    name: need(name, "a name"),
    envVar: need(envVar, "a variable"),
    clientId: need(clientId, "the client ID the provider gave you"),
    authorizeUrl: need(authorizeUrl, "the authorize URL"),
    tokenUrl: need(tokenUrl, "the token URL"),
  };

  const save = async () => {
    if (busy) return;
    setTried(true);
    if (badId || Object.values(missing).some(Boolean)) return refuse();
    // What the form has no field for (a plugin's variables, notes and packages, token_field, refresh_skew…) stays as it is.
    const config: Record<string, unknown> = {
      ...cfg,
      authorize_url: authorizeUrl.trim(),
      token_url: tokenUrl.trim(),
      client_id: clientId.trim(),
      scopes: scopes.trim(),
      pkce,
      token_auth_method: tokenAuthMethod,
      account_url: accountUrl.trim(),
      account_field: accountField.trim() || "email",
      spec_url: specUrl.trim(),
    };
    setProblem(null);
    setBusy(true);
    try {
      const items = await integrationApi.save(existing?.id, {
        id: slug,
        name: name.trim(),
        description: description.trim(),
        mode: "oauth",
        env_var: envVar.trim(),
        config,
        client_secret: clientSecret.trim() || undefined,
        clear_client_secret: clearSecret,
      });
      onSaved(slug, items);
    } catch (e) {
      setProblem((e as Error).message);
      setBusy(false);
    }
  };

  const field = { hasSpellCheck: false, width: "100%" } as const;
  return (
    <AppDialog
      title={existing ? `Edit ${existing.name}` : "New integration"}
      subtitle={existing ? undefined : "Any provider that signs people in with OAuth 2.0. Its documentation has the addresses to enter."}
      width={620}
      onClose={onClose}
      onSubmit={() => void save()}
      footer={(form) => (
        <>
          {onBack ? <Button label="Back" isDisabled={busy} onClick={onBack} /> : <Button label="Cancel" onClick={onClose} />}
          <Button type="submit" form={form} variant="primary" label={existing ? "Save changes" : "Create integration"} isLoading={busy} />
        </>
      )}
    >
      <VStack gap={6} ref={ref}>
        {problem && <Problem title={existing ? `Could not save ${existing.name}` : "Could not create the integration"} message={problem} />}
        <Part title="What projects see">
          <TextInput label="Name" value={name} onChange={setName} status={wrong(tried ? missing.name : undefined)} placeholder="GitHub" width="100%" />
          <TextInput
            label="Description"
            value={description}
            onChange={setDescription}
            placeholder="Issues and pull requests, for the engineering dashboards"
            isOptional
            width="100%"
          />
          <Grid columns={COLUMNS} gap={3}>
            {!existing && (
              <TextInput
                label="Integration ID"
                value={id}
                onChange={setId}
                status={wrong(tried || (id && badId) ? badId : undefined)}
                placeholder="github"
                description="Part of the callback URL, and permanent."
                {...field}
              />
            )}
            <TextInput
              label="Environment variable"
              value={envVar}
              onChange={setEnvVar}
              status={wrong(tried ? missing.envVar : undefined)}
              placeholder="GITHUB_TOKEN"
              description="Where nodes read the token."
              {...field}
            />
          </Grid>
        </Part>
        <Part title="The app at the provider" about={<Text color="secondary">Register an OAuth 2.0 app on the provider&apos;s site with this callback URL, then enter what it gives you. The secret is kept encrypted; leave it empty if there is none.</Text>}>
          <CallbackUrl url={existing?.callback_url || callbackUrl(slug || "<id>", location.origin, like)} />
          <Grid columns={COLUMNS} gap={3}>
            <TextInput label="Client ID" value={clientId} onChange={setClientId} status={wrong(tried ? missing.clientId : undefined)} autoComplete="off" {...field} />
            <TextInput
              label="Client secret"
              type="password"
              value={clientSecret}
              onChange={(v) => {
                setClientSecret(v);
                if (v) setClearSecret(false);
              }}
              placeholder={existing?.has_client_secret ? "Saved. Type to replace it" : undefined}
              autoComplete="new-password"
              width="100%"
            />
          </Grid>
          {existing?.has_client_secret && (
            <Switch label="Remove the saved client secret (a public client with PKCE needs none)" value={clearSecret} onChange={setClearSecret} />
          )}
        </Part>
        <Part title="The provider's addresses">
          <TextInput
            label="Authorize URL"
            value={authorizeUrl}
            onChange={setAuthorizeUrl}
            status={wrong(tried ? missing.authorizeUrl : undefined)}
            placeholder="https://provider.example.com/oauth/authorize"
            description="Where people sign in."
            {...field}
          />
          <TextInput
            label="Token URL"
            value={tokenUrl}
            onChange={setTokenUrl}
            status={wrong(tried ? missing.tokenUrl : undefined)}
            placeholder="https://provider.example.com/oauth/token"
            description="Where the hub gets their token."
            {...field}
          />
          <TextInput
            label="Scopes"
            value={scopes}
            onChange={setScopes}
            placeholder="read:user repo"
            description="The access to ask for, separated by spaces."
            isOptional
            {...field}
          />
        </Part>
        <More label="Advanced" isOpen={more} onOpenChange={setMore}>
          <Selector
            label="How the hub sends the client secret"
            value={tokenAuthMethod}
            options={[
              { value: "basic", label: "HTTP Basic header" },
              { value: "post", label: "Form body (client_secret)" },
            ]}
            onChange={(v) => {
              if (v) setTokenAuthMethod(v);
            }}
          />
          <Switch label="Use PKCE (S256)" value={pkce} onChange={setPkce} />
          <TextInput
            label="Account info URL"
            value={accountUrl}
            onChange={setAccountUrl}
            placeholder="https://provider.example.com/oauth/userinfo"
            description="Asked with the token, to show whose account is connected."
            isOptional
            {...field}
          />
          <TextInput
            label="Account field"
            value={accountField}
            onChange={setAccountField}
            placeholder="email"
            description="The field of that answer to show."
            isOptional
            {...field}
          />
          <TextInput
            label="API spec URL"
            value={specUrl}
            onChange={setSpecUrl}
            placeholder="https://provider.example.com/openapi.json"
            description="An OpenAPI JSON file or a Markdown index, for agents to read with describe_integration."
            isOptional
            {...field}
          />
        </More>
      </VStack>
    </AppDialog>
  );
}

const styles = stylex.create({
  start: { alignSelf: "flex-start" },
  // An address or a variable has no spaces to wrap at.
  breaks: { overflowWrap: "anywhere" },
  whole: { flexShrink: 0 },
  // Too narrow for a line of it beside Copy, the button goes under it.
  address: { flexGrow: 1, flexBasis: "240px" },
  copied: {
    display: "flex",
    flexWrap: "wrap",
    alignItems: "center",
    justifyContent: "space-between",
    gap: spacingVars["--spacing-2"],
    paddingBlock: spacingVars["--spacing-2"],
    paddingInline: spacingVars["--spacing-3"],
    backgroundColor: colorVars["--color-background-muted"],
    borderRadius: radiusVars["--radius-element"],
  },
});
