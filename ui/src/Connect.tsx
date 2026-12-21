import { useCallback, useEffect, useId, useState, type ReactNode } from "react";
import * as stylex from "@stylexjs/stylex";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Center } from "@astryxdesign/core/Center";
import { Code as InlineCode } from "@astryxdesign/core/Code";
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
import { Code } from "./Code";
import { AppDialog } from "./ui/AppDialog";
import { useCopy } from "./ui/useCopy";
import {
  CONNECT_CLIENTS,
  mcpSetup,
  type AntigravitySetup,
  type ClaudeCloudSetup,
  type CodexHelperSetup,
  type ConnectClient,
} from "./mcp";
import { useMe } from "./useMe";
import { ago } from "./util";

/** A hint under a step's title or beside a block to copy. */
function Note({ children }: { children: ReactNode }) {
  return (
    <Text type="supporting" color="secondary">
      {children}
    </Text>
  );
}

/** One step of the setup: its title, then what to read, type or copy. */
function Step({ title, children }: { title: string; children: ReactNode }) {
  return (
    <VStack gap={2}>
      <Heading level={3}>{title}</Heading>
      {children}
    </VStack>
  );
}

/** One Network secret row with an inline Copy button. */
function SecretField(props: { label: string; value: string; copyable?: boolean }) {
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

/** Antigravity tab: switch between Local (App / CLI / IDE) and Remote Agents (cloud). */
function AntigravityPanel(props: { setup: AntigravitySetup; hasToken: boolean; personal: boolean }) {
  const [mode, setMode] = useState<"local" | "cloud">("local");
  const { setup } = props;
  return (
    <VStack gap={3}>
      <SegmentedControl
        size="sm"
        layout="fill"
        label="Antigravity environment"
        value={mode}
        onChange={(v) => setMode(v === "cloud" ? "cloud" : "local")}
      >
        <SegmentedControlItem value="local" label="Local (App / CLI / IDE)" />
        <SegmentedControlItem value="cloud" label="Remote Agents (cloud)" />
      </SegmentedControl>
      {mode === "local" ? (
        <VStack gap={2}>
          <Note>
            Run this to merge <InlineCode>exuvia</InlineCode> into{" "}
            <InlineCode>~/.gemini/config/mcp_config.json</InlineCode>:
          </Note>
          <Code text={setup.localCommand} />
          <Note>
            Or add it to <InlineCode>mcp_config.json</InlineCode> directly:
          </Note>
          <Code text={setup.localConfig} />
        </VStack>
      ) : (
        <VStack gap={2}>
          <Note>
            Remote Agents ignore repo-scoped <InlineCode>.agents/mcp_config.json</InlineCode> and auto-load skills from{" "}
            <InlineCode>.agents/skills/</InlineCode> instead.
          </Note>
          {setup.cloudSecret && (
            <>
              <Note>
                Add a Network secret in{" "}
                <Text type="inherit" weight="semibold" color="primary">
                  Project Settings → Environment
                </Text>
                :
              </Note>
              <List hasDividers edge="flush">
                <SecretField label="Env var" value={setup.cloudSecret.envVar} />
                <SecretField label="Allowed host" value={setup.cloudSecret.allowedHost} />
                <SecretField label="Auth" value={setup.cloudSecret.auth} />
                <SecretField label="Value" value={setup.cloudSecret.value} copyable={props.hasToken} />
              </List>
            </>
          )}
          <Note>
            Scaffold <InlineCode>.agents/skills/exuvia/SKILL.md</InlineCode> in your repo so Remote Agents
            auto-discover this hub:
          </Note>
          <Code text={setup.cloudCommand} />
          <Note>Remote Agents call hub tools over HTTPS with the CLI:</Note>
          <Code text={setup.cloudTool} />
        </VStack>
      )}
      {props.personal && (
        <Note>Your token is in these snippets: keep it to yourself, and don&apos;t commit it.</Note>
      )}
    </VStack>
  );
}

/**
 * Claude Code tab: switch between Local (a terminal on your computer) and
 * Cloud (claude.ai/code). Cloud sessions read a project's committed
 * `.mcp.json`, never a user-scope server from someone's own machine, so the
 * token goes in the cloud environment's variables, not the file.
 */
function ClaudePanel(props: { local: string; cloud: ClaudeCloudSetup; hasToken: boolean; personal: boolean }) {
  const [mode, setMode] = useState<"local" | "cloud">("local");
  const setup = props.cloud;
  return (
    <VStack gap={3}>
      <SegmentedControl
        size="sm"
        layout="fill"
        label="Claude Code environment"
        value={mode}
        onChange={(v) => setMode(v === "cloud" ? "cloud" : "local")}
      >
        <SegmentedControlItem value="local" label="Local (terminal)" />
        <SegmentedControlItem value="cloud" label="Cloud (claude.ai/code)" />
      </SegmentedControl>
      {mode === "local" ? (
        <VStack gap={2}>
          <Code text={props.local} />
          <Note>
            Run this in a terminal. The tools are there from your next session.
            {props.personal && " Your token is in it: keep it to yourself, and don't commit it."}
          </Note>
        </VStack>
      ) : (
        <VStack gap={2}>
          <Note>
            Cloud sessions don&apos;t see servers added with <InlineCode>claude mcp add</InlineCode> on your computer. Commit this as{" "}
            <InlineCode>.mcp.json</InlineCode> at the top of the repo:
          </Note>
          <Code text={setup.mcpJson} />
          <Note>Or run this in the repo to write or merge it:</Note>
          <Code text={setup.command} />
          {setup.envVar && (
            <>
              <Note>
                In claude.ai/code, open the environment menu, choose{" "}
                <Text type="inherit" weight="semibold" color="primary">
                  Edit
                </Text>
                , and add this environment variable:
              </Note>
              <List hasDividers edge="flush">
                <SecretField label="Name" value={setup.envVar.name} />
                <SecretField label="Value" value={setup.envVar.value} copyable={props.hasToken} />
              </List>
              <Note>
                {props.personal
                  ? "Anyone who uses the environment, and commands run in its sessions, can read it: best with a token just for cloud sessions (name it e.g. Claude Code cloud), so you can revoke it on its own."
                  : "Anyone who uses the environment, and commands run in its sessions, can read it."}
              </Note>
            </>
          )}
          <Note>
            To use it without being asked, add this to <InlineCode>.claude/settings.json</InlineCode> and commit that too:
          </Note>
          <Code text={setup.settings} />
          <Note>Then start a new session: Claude Code reads MCP servers when a session starts.</Note>
        </VStack>
      )}
    </VStack>
  );
}

/**
 * Codex tab (remote HTTP with a personal token): defaults to the OS credential
 * store + `http_headers_helper` so rotating a token works without restarting a
 * running Codex app, while keeping the environment-variable fallback available
 * for automation and older Codex builds.
 */
function CodexPanel(props: { setup: CodexHelperSetup }) {
  const [mode, setMode] = useState<"helper" | "env">("helper");
  const { setup } = props;
  return (
    <VStack gap={3}>
      <SegmentedControl
        size="sm"
        layout="fill"
        label="Codex credential mode"
        value={mode}
        onChange={(v) => setMode(v === "env" ? "env" : "helper")}
      >
        <SegmentedControlItem value="helper" label="Credential store (recommended)" />
        <SegmentedControlItem value="env" label="Environment variable (fallback)" />
      </SegmentedControl>
      {mode === "helper" ? (
        <VStack gap={2}>
          <Note>
            Copy your agent token, then run the setup command and paste it at the hidden prompt. It saves the token in
            your OS credential store (Windows Credential Manager, macOS Keychain, or Linux keyring) keyed to this hub —
            never in config files or command arguments — and removes any legacy{" "}
            <InlineCode>bearer_token_env_var</InlineCode>:
          </Note>
          <List hasDividers edge="flush">
            <SecretField label="Agent token" value={setup.token} />
          </List>
          <Code text={setup.command} />
          <Note>
            This writes a non-secret <InlineCode>http_headers_helper</InlineCode> entry to{" "}
            <InlineCode>~/.codex/config.toml</InlineCode>:
          </Note>
          <Code text={setup.configToml} />
          <Note>
            To rotate the token later while Codex is running, run the same command again. Codex re-runs{" "}
            <InlineCode>http_headers_helper</InlineCode> after a 401/403 and retries without restarting.
          </Note>
        </VStack>
      ) : (
        <VStack gap={2}>
          <Note>
            For automation or older Codex builds without <InlineCode>http_headers_helper</InlineCode>. On macOS or
            Linux, add this to your shell profile (<InlineCode>~/.zshrc</InlineCode>, <InlineCode>~/.bashrc</InlineCode>
            ):
          </Note>
          <Code text={setup.envFallback.posix} />
          <Note>On Windows:</Note>
          <Code text={setup.envFallback.windows} />
          <Note>Then add the server:</Note>
          <Code text={setup.envFallback.command} />
          <Note>
            A running Codex desktop app or terminal keeps its startup environment. Whenever you set or rotate{" "}
            <InlineCode>EXUVIA_API_TOKEN</InlineCode>, fully quit and relaunch Codex from an updated environment so it
            picks up the new token. Keep your token to yourself, and don&apos;t commit it.
          </Note>
        </VStack>
      )}
    </VStack>
  );
}

/**
 * The MCP setup for the hub. Someone signed in through the sign-in proxy
 * makes an agent token of their own, and every command has it in place, so
 * they copy one and paste it with nothing else to do. Otherwise the hub's
 * shared API token goes in a file first, then one client's command.
 */
export function ConnectDialog(props: { auth?: boolean; onClose: () => void }) {
  const [client, setClient] = useState<ConnectClient>("prompt");
  const who = useMe();
  const [made, setMade] = useState<(AgentToken & { token: string }) | null>(null);
  // A request signed in with an agent token can't make another one.
  const personal = !!(who?.tokens && who.user && who.user.method !== "token");
  const setup = mcpSetup({ origin: location.origin, host: location.host, auth: !!props.auth, token: made?.token });
  const current = CONNECT_CLIENTS.find((c) => c.id === client)!;
  const showCommands = who !== undefined && (!personal || made);
  const panel = useId();

  return (
    <AppDialog title="Connect an agent to this hub" width={620} onClose={props.onClose} footer={<Button label="Done" onClick={props.onClose} />}>
      <VStack gap={5}>
        <Text color="secondary">
          Over MCP, your coding agent works in every project here: it lists and creates projects, and reads, writes and
          runs their nodes, and you see each change in the workbench as it happens. One connection covers the whole
          hub.{" "}
          {setup.endpoint ? (
            <>
              The hub is the MCP server, at <InlineCode>{setup.endpoint}</InlineCode>: nothing to install.
            </>
          ) : (
            <>
              It needs{" "}
              <Link href="https://docs.astral.sh/uv/" isExternalLink>
                uv
              </Link>{" "}
              (or pipx) on its machine.
            </>
          )}
        </Text>
        {who === undefined ? (
          <Center padding={4}>
            <Spinner label="Loading…" />
          </Center>
        ) : personal ? (
          <NewToken made={made} onMade={setMade} />
        ) : (
          setup.saveToken && (
            <Step title="1. Save the hub's API token in a file only you can read">
              <Code text={setup.saveToken} />
              <Note>Run it, paste the token, press Enter, then Ctrl-D. Agents read the token from this file; it never goes into their config.</Note>
            </Step>
          )
        )}
        {showCommands && (
          <Step title={`${personal || setup.saveToken ? "2. " : ""}${personal ? "Copy it into your agent" : "Add the MCP server"}`}>
            <TabList role="tablist" size="sm" hasDivider value={client} onChange={(c) => setClient(c as ConnectClient)}>
              {CONNECT_CLIENTS.map((c) => (
                <Tab key={c.id} value={c.id} label={c.label} panelId={panel} />
              ))}
            </TabList>
            <VStack gap={2} id={panel} role="tabpanel" aria-label={current.label}>
              {client === "antigravity" ? (
                <AntigravityPanel setup={setup.antigravity} hasToken={!!made} personal={personal} />
              ) : client === "claude" ? (
                <ClaudePanel local={setup.claude} cloud={setup.claudeCloud} hasToken={!!made} personal={personal} />
              ) : client === "codex" && setup.codexHelper ? (
                <CodexPanel setup={setup.codexHelper} />
              ) : (
                <>
                  <Code text={setup[client]} wrap={client === "prompt"} />
                  <Note>
                    {current.hint}
                    {personal && " Your token is in it: keep it to yourself, and don't commit it."}
                  </Note>
                </>
              )}
            </VStack>
          </Step>
        )}
        {personal && <TokenList fresh={made?.id} />}
      </VStack>
    </AppDialog>
  );
}

/** Step 1 for someone signed in: make an agent token, named for where it goes. */
function NewToken(props: { made: (AgentToken & { token: string }) | null; onMade: (t: AgentToken & { token: string }) => void }) {
  const [name, setName] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const create = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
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
  if (props.made)
    return (
      <Step title="1. Your agent token">
        <Note>
          <InlineCode>{props.made.name}</InlineCode> (…{props.made.hint}) is ready, and already in the commands below. It signs the agent in as
          you, and this is the only time it is shown: if you lose it, make another.
        </Note>
      </Step>
    );
  return (
    <Step title="1. Make an agent token">
      <Note>
        A token of your own: the agent signs in as you, and what it changes and runs is recorded as yours. Revoke it here whenever you
        like.
      </Note>
      <form onSubmit={create}>
        <HStack gap={2} vAlign="start">
          <TextInput
            label="What the token is for"
            isLabelHidden
            hasAutoFocus
            containerXstyle={styles.grow}
            placeholder="What it's for, e.g. Claude Code on my laptop"
            value={name}
            onChange={(v) => setName(v.slice(0, 80))}
            status={err ? { type: "error", message: err } : undefined}
            statusVariant="detached"
          />
          <Button type="submit" variant="primary" label="Create token" isDisabled={busy} />
        </HStack>
      </form>
    </Step>
  );
}

/** The signed-in person's agent tokens, each with a Revoke button. */
function TokenList(props: { fresh?: string }) {
  const [tokens, setTokens] = useState<AgentToken[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(() => tokensApi.list().then(setTokens).catch((e: Error) => setErr(e.message)), []);
  useEffect(() => {
    load();
  }, [load, props.fresh]);
  const revoke = async (t: AgentToken) => {
    setErr(null);
    try {
      await tokensApi.revoke(t.id);
      await load();
    } catch (e) {
      setErr((e as Error).message);
    }
  };
  if (!tokens?.length && !err) return null;
  return (
    <Step title="Your tokens">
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
              endContent={
                <Button
                  variant="ghost"
                  size="sm"
                  label="Revoke"
                  tooltip={`Revoke ${t.name}: agents using it are turned away`}
                  onClick={() => revoke(t)}
                />
              }
            />
          ))}
        </List>
      )}
    </Step>
  );
}

const styles = stylex.create({
  grow: { flexGrow: 1, flexShrink: 1, flexBasis: 0, minWidth: 0 },
});
