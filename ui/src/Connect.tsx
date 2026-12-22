import { useCallback, useEffect, useId, useState, type FormEvent, type ReactNode } from "react";
import * as stylex from "@stylexjs/stylex";
import { AlertDialog } from "@astryxdesign/core/AlertDialog";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Center } from "@astryxdesign/core/Center";
import { Code as InlineCode } from "@astryxdesign/core/Code";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Link } from "@astryxdesign/core/Link";
import { List, ListItem } from "@astryxdesign/core/List";
import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
import { Spinner } from "@astryxdesign/core/Spinner";
import { Tab, TabList } from "@astryxdesign/core/TabList";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";
import { tokensApi, type AgentToken } from "./api";
import { useAwake } from "./awake";
import { Code } from "./Code";
import { AppDialog } from "./ui/AppDialog";
import { useCopy } from "./ui/useCopy";
import { CONNECT_CLIENTS, INSTALL_UV, mcpSetup, needsUv, type ConnectClient, type McpSetup, type ShellCommand } from "./mcp";
import { useMe } from "./useMe";
import { ago } from "./util";

type MadeToken = AgentToken & { token: string };

/** One step of the setup: its title, then what to read, type or copy. */
interface StepDef {
  title: string;
  body: ReactNode;
}

/** The two ways to set up a client that has two: where it runs, or where its token is kept. The first is the default. */
type Variant = "local" | "cloud" | "helper" | "env";

function variantsOf(client: ConnectClient, setup: McpSetup): { label: string; options: { id: Variant; label: string }[] } | null {
  if (client === "claude")
    return {
      label: "Where Claude Code runs",
      options: [
        { id: "local", label: "On your computer" },
        { id: "cloud", label: "Cloud (claude.ai/code)" },
      ],
    };
  if (client === "antigravity")
    return {
      label: "Where Antigravity runs",
      options: [
        { id: "local", label: "On your computer" },
        { id: "cloud", label: "Remote Agents (cloud)" },
      ],
    };
  if (client === "codex" && setup.codexHelper)
    return {
      label: "Where Codex reads the token",
      options: [
        { id: "helper", label: "Credential store" },
        { id: "env", label: "Environment variable" },
      ],
    };
  return null;
}

/** A hint under a step's title or beside a block to copy. */
function Note({ children }: { children: ReactNode }) {
  return (
    <Text type="supporting" color="secondary">
      {children}
    </Text>
  );
}

/** A step under its number. One whose turn has not come yet is its title alone. */
function Step({ title, isNext, children }: { title: string; isNext?: boolean; children?: ReactNode }) {
  if (isNext) return <Text color="secondary">{title}</Text>;
  return (
    <VStack gap={2}>
      <Heading level={3}>{title}</Heading>
      {children}
    </VStack>
  );
}

/** A second way to do a step, or what it does in detail: closed until asked for. */
function More({ label, children }: { label: string; children: ReactNode }) {
  return (
    <Collapsible
      defaultIsOpen={false}
      chevronPosition="start"
      trigger={
        <Text type="supporting" color="secondary">
          {label}
        </Text>
      }
    >
      <VStack gap={2}>{children}</VStack>
    </Collapsible>
  );
}

/** One value to paste into a form elsewhere, with its own Copy button. */
function Field(props: { label: string; value: string; copyable?: boolean }) {
  const [copied, copy] = useCopy();
  return (
    <ListItem
      label={props.label}
      endContent={
        <HStack gap={2} vAlign="center">
          <InlineCode>{props.value}</InlineCode>
          {props.copyable !== false && (
            <Button size="sm" variant="ghost" label={copied ? "Copied" : "Copy"} onClick={() => copy(props.value)} />
          )}
        </HStack>
      }
    />
  );
}

type Shell = keyof ShellCommand;

/** A command that differs between shells, with the switch between them. */
function ShellCode(props: { command: ShellCommand; shell: Shell; onShell: (s: Shell) => void }) {
  return (
    <VStack gap={2} hAlign="stretch">
      <SegmentedControl size="sm" label="Your terminal" value={props.shell} onChange={(v) => props.onShell(v as Shell)} xstyle={styles.start}>
        <SegmentedControlItem value="posix" label="macOS / Linux" />
        <SegmentedControlItem value="windows" label="Windows (PowerShell)" />
      </SegmentedControl>
      <Code text={props.command[props.shell]} />
    </VStack>
  );
}

/**
 * The steps between the token and the first call, for one client. A step that
 * installs uv comes before whatever runs exuvia's CLI, and only then:
 * `needsUv` reads it off the very text the next step says to copy.
 */
function clientSteps(o: {
  client: ConnectClient;
  variant: Variant | undefined;
  setup: McpSetup;
  /** The values are this person's own token, not a placeholder for the hub's. */
  hasToken: boolean;
  shellCode: (command: ShellCommand) => ReactNode;
}): StepDef[] {
  const { client, variant, setup, hasToken, shellCode } = o;
  /** `without`: how to get by on a machine where uv can't be installed. */
  const uvFor = (text: string, without?: ReactNode): StepDef[] =>
    needsUv(text)
      ? [
          {
            title: "Install uv, if you don't have it",
            body: (
              <>
                <Note>
                  This setup uses exuvia&apos;s command line. You don&apos;t install that yourself: <InlineCode>uvx</InlineCode>, which comes with{" "}
                  <Link type="inherit" href="https://docs.astral.sh/uv/getting-started/installation/" isExternalLink>
                    uv
                  </Link>
                  , fetches the latest one each time. If <InlineCode>uv --version</InlineCode> already prints a version, skip this step.
                </Note>
                {shellCode(INSTALL_UV)}
                <Note>
                  Then open a new terminal, so it finds <InlineCode>uvx</InlineCode>. {without}
                </Note>
              </>
            ),
          },
        ]
      : [];

  if (client === "prompt")
    return [
      {
        title: "Paste this to your agent",
        body: (
          <>
            <Note>Claude Code, Cursor, Codex, Grok or any coding agent with a terminal: it adds the server itself.</Note>
            <Code text={setup.prompt} wrap />
          </>
        ),
      },
    ];

  if (client === "json")
    return [
      ...uvFor(setup.json),
      {
        title: "Add this to your client's MCP config",
        body: (
          <>
            <Note>
              Under <InlineCode>mcpServers</InlineCode>: for Cursor, in <InlineCode>~/.cursor/mcp.json</InlineCode>.
            </Note>
            <Code text={setup.json} />
          </>
        ),
      },
    ];

  if (client === "claude" && variant === "cloud") {
    const cloud = setup.claudeCloud;
    return [
      {
        title: "Commit this as .mcp.json at the top of your repo",
        body: (
          <>
            <Note>
              Cloud sessions read the repo&apos;s own file: they don&apos;t see servers added with <InlineCode>claude mcp add</InlineCode> on your
              computer.
            </Note>
            <Code text={cloud.mcpJson} />
            <More label="The repo already has one? Merge it with a command">
              <Note>
                Run this in the repo. It needs{" "}
                <Link type="inherit" href="https://docs.astral.sh/uv/getting-started/installation/" isExternalLink>
                  uv
                </Link>
                .
              </Note>
              <Code text={cloud.command} />
            </More>
            <More label="Use it without being asked in each session">
              <Note>
                Add this to <InlineCode>.claude/settings.json</InlineCode> and commit that too:
              </Note>
              <Code text={cloud.settings} />
            </More>
          </>
        ),
      },
      ...(cloud.envVar
        ? [
            {
              title: "Add the token to the cloud environment",
              body: (
                <>
                  <Note>
                    In claude.ai/code, open the environment menu, choose{" "}
                    <Text type="inherit" weight="semibold" color="primary">
                      Edit
                    </Text>
                    , and add this environment variable. Anyone who uses the environment, and commands run in its sessions, can read it
                    {hasToken ? ": best with a token just for cloud sessions, so you can revoke it on its own." : "."}
                  </Note>
                  <List hasDividers edge="flush">
                    <Field label="Name" value={cloud.envVar.name} />
                    <Field label="Value" value={cloud.envVar.value} copyable={hasToken} />
                  </List>
                </>
              ),
            },
          ]
        : []),
    ];
  }

  if (client === "claude") return [...uvFor(setup.claude), { title: "Run this in a terminal", body: <Code text={setup.claude} /> }];

  if (client === "antigravity" && variant === "cloud") {
    const { cloudSecret, cloudCommand, cloudTool } = setup.antigravity;
    return [
      ...(cloudSecret
        ? [
            {
              title: "Add a Network secret",
              body: (
                <>
                  <Note>
                    In Antigravity, under{" "}
                    <Text type="inherit" weight="semibold" color="primary">
                      Project Settings → Environment
                    </Text>
                    :
                  </Note>
                  <List hasDividers edge="flush">
                    <Field label="Env var" value={cloudSecret.envVar} />
                    <Field label="Allowed host" value={cloudSecret.allowedHost} />
                    <Field label="Auth" value={cloudSecret.auth} />
                    <Field label="Value" value={cloudSecret.value} copyable={hasToken} />
                  </List>
                </>
              ),
            },
          ]
        : []),
      ...uvFor(cloudCommand),
      {
        title: "Run this in your repo, and commit what it writes",
        body: (
          <>
            <Note>
              Remote Agents don&apos;t read the repo&apos;s MCP config. They load skills, so this writes one,{" "}
              <InlineCode>.agents/skills/exuvia/SKILL.md</InlineCode>, that tells them how to use this hub.
            </Note>
            <Code text={cloudCommand} />
            <More label="How Remote Agents call the hub">
              <Note>With exuvia&apos;s command line, over HTTPS:</Note>
              <Code text={cloudTool} />
            </More>
          </>
        ),
      },
    ];
  }

  if (client === "antigravity") {
    const { localCommand, localConfig } = setup.antigravity;
    return [
      ...uvFor(localCommand, !needsUv(localConfig) && "Can't install it? Edit the config by hand in the next step instead."),
      {
        title: "Run this in a terminal",
        body: (
          <>
            <Code text={localCommand} />
            <More label="Edit the config by hand instead">
              <Note>
                Add this to <InlineCode>~/.gemini/config/mcp_config.json</InlineCode>, which is what the command does:
              </Note>
              <Code text={localConfig} />
            </More>
          </>
        ),
      },
    ];
  }

  const helper = setup.codexHelper;
  if (helper && variant === "env")
    return [
      {
        title: "Set the token in your environment",
        body: (
          <>
            {shellCode(helper.envFallback)}
            <Note>
              On macOS or Linux, put it in your shell profile (<InlineCode>~/.zshrc</InlineCode>, <InlineCode>~/.bashrc</InlineCode>) to keep it.
              This is for automation, older Codex versions, or a machine without uv.
            </Note>
          </>
        ),
      },
      {
        title: "Run this in a new terminal",
        body: (
          <>
            <Code text={helper.envFallback.command} />
            <Note>Codex reads the variable when it starts: quit it fully and open it again now, and whenever the token changes.</Note>
          </>
        ),
      },
    ];
  if (helper)
    return [
      ...uvFor(helper.command, "Can't install it? Choose Environment variable above."),
      {
        title: "Run this in a terminal, and paste your token when it asks",
        body: (
          <>
            <Code text={helper.command} />
            <List hasDividers edge="flush">
              <Field label="Agent token" value={helper.token} />
            </List>
            <Note>
              The token goes into your system&apos;s credential store (a file only you can read where there is none), never into Codex&apos;s config
              or your shell history.
            </Note>
            <More label="What it writes, and changing the token later">
              <Note>
                This entry in <InlineCode>~/.codex/config.toml</InlineCode>, with no secret in it:
              </Note>
              <Code text={helper.configToml} />
              <Note>To change the token, run the same command again. Codex picks the new one up without a restart.</Note>
            </More>
          </>
        ),
      },
    ];
  return [...uvFor(setup.codex), { title: "Run this in a terminal", body: <Code text={setup.codex} /> }];
}

/**
 * How to connect a coding agent to the hub, as numbered steps: which agent,
 * then only what that one needs. Someone signed in makes an agent token of
 * their own first, and every command has it in place; the last step says when
 * the agent has reached the hub with it. Otherwise the hub's shared API token
 * goes in a file first.
 */
export function ConnectDialog(props: { auth?: boolean; onClose: () => void }) {
  const [client, setClient] = useState<ConnectClient>("prompt");
  const [variants, setVariants] = useState<Partial<Record<ConnectClient, Variant>>>({});
  const [shell, setShell] = useState<Shell>(() => (/^Win/.test(navigator.platform) ? "windows" : "posix"));
  const who = useMe();
  const [made, setMade] = useState<MadeToken | null>(null);
  // A request signed in with an agent token can't make another one.
  const personal = !!(who?.tokens && who.user && who.user.method !== "token");
  const list = useTokens(personal, made);
  // Before there is a token the steps show as titles only, so what stands in for it is never seen.
  const token = made?.token ?? (personal ? "exv_token" : undefined);
  const setup = mcpSetup({ origin: location.origin, host: location.host, auth: !!props.auth, token });
  const current = CONNECT_CLIENTS.find((c) => c.id === client)!;
  const choice = variantsOf(client, setup);
  const variant = choice ? (variants[client] ?? choice.options[0].id) : undefined;
  const panel = useId();
  const shellCode = (command: ShellCommand) => <ShellCode command={command} shell={shell} onShell={setShell} />;

  const steps: StepDef[] = [
    ...(personal
      ? [
          {
            title: made ? "Your agent token" : "Make an agent token",
            body: made ? (
              <TokenMade made={made} onAnother={() => setMade(null)} />
            ) : (
              <NewToken suggested={current.tokenName + (variant === "cloud" ? " cloud" : "")} onMade={setMade} />
            ),
          },
        ]
      : setup.saveToken
        ? [
            {
              title: "Save the hub's API token in a file only you can read",
              body: (
                <>
                  {shellCode(setup.saveToken)}
                  <Note>
                    {shell === "posix" ? "Run it, paste the token, press Enter, then Ctrl-D." : "Run it, paste the token and press Enter."} Ask whoever
                    runs this hub if you don&apos;t have the token. Agents read it from this file; it never goes into their config.
                  </Note>
                </>
              ),
            },
          ]
        : []),
    ...clientSteps({ client, variant, setup, hasToken: !!made, shellCode }),
    {
      title: "Try it",
      body: (
        <>
          <Note>
            {client === "antigravity" && variant === "local" ? "Reload Antigravity" : `Start a new ${current.agent} session`} (agents look for MCP servers when
            they start) and ask it to list your exuvia projects.
          </Note>
          {made && <FirstCall name={made.name} used={list.used} />}
        </>
      ),
    },
  ];
  // Everything after the token waits for it.
  const reached = personal && !made ? 1 : steps.length;

  return (
    <AppDialog
      title="Connect an agent to this hub"
      subtitle="Your coding agent works in every project here over MCP, and you see each change as it happens."
      width={620}
      onClose={props.onClose}
      footer={<Button label="Done" onClick={props.onClose} />}
    >
      {who === undefined ? (
        <Center padding={4}>
          <Spinner label="Loading…" />
        </Center>
      ) : (
        <VStack gap={5}>
          <VStack gap={3}>
            <TabList role="tablist" size="sm" hasDivider value={client} onChange={(c) => setClient(c as ConnectClient)}>
              {CONNECT_CLIENTS.map((c) => (
                <Tab key={c.id} value={c.id} label={c.label} panelId={panel} />
              ))}
            </TabList>
            {choice && (
              <SegmentedControl
                size="sm"
                layout="fill"
                label={choice.label}
                value={variant!}
                onChange={(v) => setVariants((all) => ({ ...all, [client]: v as Variant }))}
              >
                {choice.options.map((v) => (
                  <SegmentedControlItem key={v.id} value={v.id} label={v.label} />
                ))}
              </SegmentedControl>
            )}
          </VStack>
          <VStack gap={5} id={panel} role="tabpanel" aria-label={current.label}>
            {steps.map((s, i) => (
              <Step key={`${client}-${variant}-${i}`} title={`${i + 1}. ${s.title}`} isNext={i >= reached}>
                {s.body}
              </Step>
            ))}
          </VStack>
          {personal && (
            <TokenList
              tokens={list.tokens}
              err={list.err}
              onRevoke={async (t) => {
                if ((await list.revoke(t)) && t.id === made?.id) setMade(null);
              }}
            />
          )}
        </VStack>
      )}
    </AppDialog>
  );
}

/** How often the dialog asks whether the new token has been used. */
const CHECK_MS = 3_000;

/** The signed-in person's agent tokens, asked for again until the one just made has been used. */
function useTokens(enabled: boolean, made: MadeToken | null) {
  const [tokens, setTokens] = useState<AgentToken[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const awake = useAwake();
  const load = useCallback(
    () =>
      tokensApi.list().then(
        (t) => {
          setTokens(t);
          setErr(null);
        },
        (e: Error) => setErr(e.message),
      ),
    [],
  );
  const used = tokens?.find((t) => t.id === made?.id)?.last_used ?? null;
  const waiting = enabled && awake && !!made && !used;
  useEffect(() => {
    if (enabled) void load();
  }, [enabled, load, made?.id, awake]);
  useEffect(() => {
    if (!waiting) return;
    const timer = setInterval(() => void load(), CHECK_MS);
    return () => clearInterval(timer);
  }, [waiting, load]);
  /** Whether it is gone. */
  const revoke = async (t: AgentToken) => {
    try {
      await tokensApi.revoke(t.id);
    } catch (e) {
      setErr((e as Error).message);
      return false;
    }
    await load();
    return true;
  };
  return { tokens, err, used, revoke };
}

/** Whether the agent has reached the hub with its new token yet. */
function FirstCall(props: { name: string; used: number | null }) {
  return (
    <VStack role="status">
      {props.used ? (
        <Banner status="success" title="Connected" description={`An agent has reached this hub with the token ${props.name}.`} />
      ) : (
        <HStack gap={2} vAlign="center">
          <Spinner size="sm" />
          <Note>Waiting for its first call. This says so when it arrives; you can also close it and carry on.</Note>
        </HStack>
      )}
    </VStack>
  );
}

/** Step 1 for someone signed in, done: which token the commands have in them. */
function TokenMade(props: { made: MadeToken; onAnother: () => void }) {
  return (
    <HStack gap={3} vAlign="start">
      <VStack xstyle={styles.grow}>
        <Note>
          <InlineCode>{props.made.name}</InlineCode> (…{props.made.hint}) is ready, and already in place below. Keep it to yourself, and don&apos;t
          commit it: it signs the agent in as you. It is shown only this once.
        </Note>
      </VStack>
      <Button size="sm" variant="ghost" label="Make another" tooltip="One for each agent, so you can revoke them one by one" onClick={props.onAnother} />
    </HStack>
  );
}

/** Step 1 for someone signed in: make an agent token, named for where it goes. */
function NewToken(props: { suggested: string; onMade: (t: MadeToken) => void }) {
  // Named for the agent picked above until the person types a name of their own.
  const [typed, setTyped] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const name = typed ?? props.suggested;
  const create = async (e: FormEvent) => {
    e.preventDefault();
    if (busy || !name.trim()) return;
    setErr(null);
    setBusy(true);
    try {
      props.onMade(await tokensApi.create(name.trim()));
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <Note>The agent signs in as you with it, and what it changes and runs is recorded as yours. Revoke it here whenever you like.</Note>
      <form onSubmit={create}>
        <HStack gap={2} vAlign="end">
          <TextInput
            label="Name"
            containerXstyle={styles.grow}
            placeholder="e.g. Claude Code on my laptop"
            value={name}
            onChange={(v) => setTyped(v.slice(0, 80))}
            status={err ? { type: "error", message: err } : undefined}
            statusVariant="detached"
          />
          <Button type="submit" variant="primary" label="Create token" isDisabled={busy || !name.trim()} />
        </HStack>
      </form>
    </>
  );
}

/** The signed-in person's agent tokens, each with a Revoke button that asks first. */
function TokenList(props: { tokens: AgentToken[] | null; err: string | null; onRevoke: (t: AgentToken) => Promise<void> }) {
  const { tokens, err } = props;
  const [revoking, setRevoking] = useState<AgentToken | null>(null);
  if (!tokens?.length && !err) return null;
  return (
    <VStack gap={2}>
      <Heading level={3}>Your tokens</Heading>
      {err && <Banner role="alert" status="error" title={err} />}
      {tokens && (
        <List hasDividers edge="flush">
          {tokens.map((t) => (
            <ListItem
              key={t.id}
              label={
                <HStack gap={2} vAlign="center">
                  <Text maxLines={1}>{t.name}</Text>
                  <Text type="code" color="secondary">
                    …{t.hint}
                  </Text>
                </HStack>
              }
              description={t.last_used ? `used ${ago(t.last_used)}` : "never used"}
              endContent={<Button variant="ghost" size="sm" label="Revoke" aria-label={`Revoke ${t.name}`} onClick={() => setRevoking(t)} />}
            />
          ))}
        </List>
      )}
      <AlertDialog
        isOpen={!!revoking}
        onOpenChange={(open) => {
          if (!open) setRevoking(null);
        }}
        title={`Revoke ${revoking?.name ?? "this token"}?`}
        description="Agents using it are turned away, within a minute at most. To connect them again, make a new token."
        actionLabel="Revoke"
        actionVariant="destructive"
        onAction={async () => {
          const t = revoking;
          setRevoking(null);
          if (t) await props.onRevoke(t);
        }}
      />
    </VStack>
  );
}

const styles = stylex.create({
  grow: { flexGrow: 1, flexShrink: 1, flexBasis: 0, minWidth: 0 },
  start: { alignSelf: "flex-start" },
});
