import { lazy, Suspense, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars, radiusVars, shadowVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { ChatComposer, ChatComposerDrawer, ChatComposerInput, ChatLayout, ChatMessage, ChatMessageBubble, ChatMessageList, ChatSystemMessage, ChatToolCalls, type ChatToolCallItem } from "@astryxdesign/core/Chat";
import { Code } from "@astryxdesign/core/Code";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { IconButton } from "@astryxdesign/core/IconButton";
import { List, ListItem } from "@astryxdesign/core/List";
import { Spinner } from "@astryxdesign/core/Spinner";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Tab, TabList } from "@astryxdesign/core/TabList";
import { Text } from "@astryxdesign/core/Text";
import { Token } from "@astryxdesign/core/Token";
import { VStack } from "@astryxdesign/core/VStack";
import { about, API_BASE, api, HUB_PROJECT, streamAgent, type AgentChat, type GraphNode } from "./api";
import { useAccess } from "./Access";
import { onPageEvent } from "./pageEvents";
import { pickFiles } from "./folders";
import { createChatSession, mergeDraft, type ChatSessionDeps, type PendingPrompt } from "./agentSession";
import { agentPlaceholder, agentSuggestions, approvedText, blocks, chatKey, requestsOf, usageText, type Item, type Usage } from "./chat";
import { useAsked } from "./asked";
import { AgentMcpDialog } from "./AgentMcp";
import type { OnScreen } from "./onScreen";
import { IconChevronRight, IconClock, IconCode, IconPlug, IconPlus, IconUpload, IconSpark, IconWindow } from "./icons";
import { stepDetail, toolLabel, type ToolStep } from "./toolWords";
import { ago } from "./util";
import { Markdown } from "./ui/Markdown";

// A question or a request in the chat: fetched when the first one is asked.
const ChoiceCard = lazy(() => import("./AskedCard").then((m) => ({ default: m.ChoiceCard })));
const RequestCard = lazy(() => import("./AskedCard").then((m) => ({ default: m.RequestCard })));
// A chart or table in the chat: fetched when the first one is shown.
const ShownBlock = lazy(() => import("./ShownBlock"));

/**
 * What the Agent tab says while no model is set up, and who can set one up.
 * On someone's own `exuvia serve` that is them; on a hub (`exuvia hub`, or a
 * deployed image) it is whoever runs the server, since the agent reads its
 * key from the server's environment and nobody else can restart it.
 */
function AgentOff() {
  // The image sets EXUVIA_DEPLOYED: GET /api/about says so (exuvia/about.py).
  const [deployed, setDeployed] = useState(false);
  useEffect(() => {
    let live = true;
    about()
      .then((a) => live && setDeployed(a.deployed))
      .catch(() => {}); // an older server without /api/about
    return () => {
      live = false;
    };
  }, []);
  const keys = (
    <>
      <Code>ANTHROPIC_API_KEY</Code> (Claude) or <Code>OPENROUTER_API_KEY</Code> (DeepSeek and other models via OpenRouter)
    </>
  );
  return (
    <VStack gap={3} padding={4}>
      {deployed || HUB_PROJECT ? (
        <Text>
          The agent builds, runs, and fixes nodes for you. It is off on this {deployed ? "server" : "hub"}: whoever runs it turns it
          on by setting {keys} in the server's environment
          {deployed ? (
            <>
              {" "}
              (with Docker Compose, in the <Code>.env</Code> beside <Code>compose.yaml</Code>)
            </>
          ) : null}{" "}
          and restarting it. <Code>EXUVIA_MODEL</Code> picks the model.
        </Text>
      ) : (
        <Text>
          The agent builds, runs, and fixes nodes for you. To turn it on, set {keys} in your environment or the project's{" "}
          <Code>.env</Code>, then restart <Code>exuvia serve</Code>. <Code>EXUVIA_MODEL</Code> picks the model. Through a Portkey
          gateway, set <Code>PORTKEY_API_KEY</Code> and <Code>EXUVIA_MODEL</Code>.
        </Text>
      )}
      <Text color="secondary">Everything else (editing, running, scheduling, querying) works without it.</Text>
    </VStack>
  );
}

// How many saved chats a new chat lists.
const RECENT = 8;

// The chat this browser had open in this project, so a reload brings it back.
const CHAT_KEY = chatKey(API_BASE);

export function keptChat(): string | null {
  try {
    return localStorage.getItem(CHAT_KEY);
  } catch {
    return null;
  }
}

function keepChat(id: string | null) {
  try {
    if (id) localStorage.setItem(CHAT_KEY, id);
    else localStorage.removeItem(CHAT_KEY);
  } catch {
    /* storage may be blocked: the chat just isn't brought back */
  }
}

/** What the side panel shows: the agent's chat, the project's code (`files`) or its history. */
export type SideTab = "agent" | "files" | "history";

/** What the conversation has used, in one quiet line that opens to the figures. */
function UsageLine({ usage }: { usage: Usage }) {
  const { line, rows } = usageText(usage);
  return (
    <VStack paddingInline={4}>
      <Collapsible
        defaultIsOpen={false}
        trigger={
          <Text type="supporting" color="secondary">
            {line}
          </Text>
        }
      >
        <VStack gap={1} paddingBlock={1}>
          {rows.map(([label, value]) => (
            <HStack key={label} gap={2} hAlign="between">
              <Text type="supporting" color="secondary">
                {label}
              </Text>
              <Text type="supporting" color="secondary" hasTabularNumbers>
                {value}
              </Text>
            </HStack>
          ))}
        </VStack>
      </Collapsible>
    </VStack>
  );
}

/**
 * The side panel: the agent's chat, the project's code and its
 * history, one tab each. On a narrow window (`sheet`) it is a sheet over
 * the main area.
 */
export function SidePanel({
  enabled,
  model,
  selected,
  view = null,
  readView,
  hasNodes,
  onTouch,
  onSelect,
  onCollapse,
  sheet,
  tab,
  onTab = () => {},
  files,
  history,
  agent = true,
  pendingPrompt,
  onPromptTaken,
  draft,
  onFiles,
  takeFocus,
}: {
  enabled: boolean;
  model: string;
  selected: GraphNode | null;
  /** The view on screen, which a question is then about, not about a node selected elsewhere. */
  view?: { name: string; title: string } | null;
  /** That view as it is when a message is sent: its parameters, and what it says of itself. */
  readView?: () => OnScreen | null;
  hasNodes: boolean;
  onTouch: (node: string) => void;
  onSelect: (node: string) => void;
  onCollapse: () => void;
  /** Drawn as a sheet along the bottom of a narrow window. */
  sheet?: boolean;
  tab: SideTab;
  onTab?: (tab: SideTab) => void;
  /** The Code and History tabs' contents; without them the panel is the chat alone (a view shown as an app). The chat stays mounted under them, so a reply keeps streaming. */
  files?: ReactNode;
  history?: ReactNode;
  /** Whether this page has the Agent tab: not for a viewer of a shared project (editors on a locked project still get its read and run tools). */
  agent?: boolean;
  /** A prompt queued from elsewhere (Ctrl+K, StartPanel, Inspector), sent once the panel is ready. */
  pendingPrompt?: PendingPrompt | null;
  onPromptTaken?: (id: number) => void;
  /** Words put in the box for the person to go on from, once per id: which files they dropped here. */
  draft?: PendingPrompt | null;
  /** Files chosen to ask about: they are added to the project, then named in the box. Not given: no such button. */
  onFiles?: (files: File[]) => void;
  /** Opened by a button that is gone now: the focus goes to the panel, not to the top of the page. */
  takeFocus?: boolean;
}) {
  const { canEdit, canRun, locked } = useAccess();
  const [items, setItems] = useState<Item[]>([]);
  const [usage, setUsage] = useState<Usage | null>(null);
  const [mcpOpen, setMcpOpen] = useState(false);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [thinking, setThinking] = useState(false);
  const [ready, setReady] = useState(false);
  const [opening, setOpening] = useState(false);
  const [useCtx, setUseCtx] = useState(true);
  // The latest saved chats, listed under the suggestions of a new chat.
  const [recent, setRecent] = useState<AgentChat[]>([]);

  useEffect(() => setUseCtx(true), [selected?.name, view?.name]);
  const context = !useCtx ? null : view ? { label: view.title, icon: <IconWindow /> } : selected ? { label: selected.name } : null;
  const panel = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!takeFocus) return;
    // The agent is opened to be asked something; on a touch screen that would bring up the keyboard over it.
    const box = window.matchMedia("(pointer: fine)").matches ? panel.current?.querySelector<HTMLElement>("[role=textbox]") : null;
    (tab === "agent" && box ? box : panel.current?.querySelector<HTMLElement>("[role=tab][aria-selected=true]"))?.focus();
    // Once, as it opens.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  // How much of the chat was on screen when another tab took over: more since then shows a dot on the Agent tab.
  const seen = useRef(0);
  if (tab === "agent") seen.current = items.length;
  const news = tab !== "agent" && (busy || items.length > seen.current);

  const depsRef = useRef<ChatSessionDeps>(null!);
  depsRef.current = {
    loadChat: api.agentChat,
    stream: streamAgent,
    cancel: api.cancelAgent,
    keepChat,
    keptChat,
    onPageEvent,
    getSelected: () => (useCtx && !view && selected ? selected.name : null),
    getView: () => (useCtx && view ? (readView?.() ?? null) : null),
    isEnabled: () => enabled,
    isAgent: () => agent,
    onItems: setItems,
    onUsage: setUsage,
    onBusy: setBusy,
    onThinking: setThinking,
    onDraft: (text, mode) => setInput((cur) => (mode === "replace" ? text : mergeDraft(cur, text))),
    onTouch,
    onSeen: (count) => {
      seen.current = count;
    },
    onReadyChange: setReady,
    onOpeningChange: setOpening,
  };

  const sessionRef = useRef<ReturnType<typeof createChatSession> | null>(null);
  if (!sessionRef.current) sessionRef.current = createChatSession(() => depsRef.current);
  const chat = sessionRef.current;

  useEffect(() => {
    chat.mount();
    return () => chat.dispose();
  }, [chat]);

  // Bring back the chat this browser had open, once the agent is known to be on.
  useEffect(() => {
    if (!enabled || !agent) return;
    void chat.restoreIfNeeded();
  }, [chat, enabled, agent]);

  // Send a prompt queued from outside the panel once mount and any saved-chat restore have settled.
  useEffect(() => {
    if (!pendingPrompt || !enabled || !agent || !ready || opening) return;
    void chat.deliver(pendingPrompt, onPromptTaken);
  }, [chat, pendingPrompt, onPromptTaken, enabled, agent, ready, opening]);

  const drafted = draft?.id;
  useEffect(() => {
    if (!draft) return;
    setInput((cur) => mergeDraft(cur, draft.text));
    panel.current?.querySelector<HTMLElement>("[role=textbox]")?.focus();
    // Once for each: what it says does not change after.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [drafted]);

  // What was just asked is in view, also when the chat was scrolled up (to look at a chart, say).
  // ChatLayout follows its newest message until someone scrolls away, and only its own button
  // makes it follow again: pressed as the message is drawn, so the answer is followed too.
  const layout = useRef<HTMLDivElement>(null);
  const asked = items.filter((it) => it.kind === "user").length;
  useLayoutEffect(() => {
    if (asked) layout.current?.querySelector<HTMLElement>(".astryx-chat-layout-scroll-button button")?.click();
  }, [asked]);

  // What was approved on this chat's cards and the agent has not been told: a click is a reply, so
  // it goes on from there. Sent once its turn is over and nothing it asked for since the last message waits.
  const requests = useAsked(chat.id(), items);
  const [approved, setApproved] = useState<string[]>([]);
  const waits = canEdit && requestsOf(items, true).some((a) => (requests.states[a.id]?.status ?? "waiting") === "waiting");
  const send = (text: string, keepDraft = false) => {
    setApproved([]);
    void chat.send(text, keepDraft);
  };
  const open = (id: string) => {
    setApproved([]);
    void chat.open(id);
  };
  const stop = () => {
    setApproved([]);
    chat.stop();
  };
  const reset = () => {
    setApproved([]);
    chat.reset();
  };
  useEffect(() => {
    if (approved.length && !busy && !waits) send(approved.join(" "), true);
    // `send` is made anew each time and closes over nothing that changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [approved, busy, waits]);

  // A new chat lists the ones before it, read again each time it is shown.
  const empty = items.length === 0;
  useEffect(() => {
    if (!enabled || !agent || tab !== "agent" || !empty) return;
    let live = true;
    api.agentChats(RECENT).then((xs) => live && setRecent(xs), () => {});
    return () => {
      live = false;
    };
  }, [enabled, agent, tab, empty]);

  const suggestions = agentSuggestions({ hasNodes, canEdit, canRun, view: view?.title ?? null, node: selected?.name ?? null });

  /** A step that touched a node opens that node, from the step's detail. */
  const call = (it: ToolStep, i: number): ChatToolCallItem => ({
    key: it.id || String(i),
    name: toolLabel(it),
    // A turn that was stopped leaves its last step without an answer: it is not running any more.
    status: it.ok !== undefined ? (it.ok ? "complete" : "error") : busy ? "running" : "pending",
    errorMessage: it.ok === false ? stepDetail(it) : undefined,
    resultDetail:
      it.node || it.summary ? (
        <VStack gap={2} hAlign="start">
          {it.summary && (
            <Text type="code" color="secondary" wordBreak="break-word" xstyle={styles.detail}>
              {stepDetail(it)}
            </Text>
          )}
          {it.node && <Button size="sm" label={`Open ${it.node}`} onClick={() => onSelect(it.node!)} />}
        </VStack>
      ) : undefined,
  });

  return (
    <aside ref={panel} {...stylex.props(styles.panel, sheet && styles.sheet)} aria-label="Side panel">
      <div {...stylex.props(styles.head)}>
        {files || history ? (
          <TabList role="tablist" value={tab} onChange={(t) => onTab(t as SideTab)} xstyle={styles.tabs}>
            {agent && (
              <Tab
                value="agent"
                label="Agent"
                icon={<IconSpark />}
                endContent={news ? <StatusDot variant="accent" isPulsing={busy} label={busy ? "The agent is working" : "New in the chat"} /> : undefined}
              />
            )}
            <Tab value="files" label="Code" icon={<IconCode />} isLabelHidden={tab !== "files"} />
            <Tab value="history" label="History" icon={<IconClock />} isLabelHidden={tab !== "history"} />
          </TabList>
        ) : (
          <HStack gap={1.5} vAlign="center" paddingInline={2}>
            <IconSpark />
            <Heading level={5} accessibilityLevel={2}>
              Agent
            </Heading>
          </HStack>
        )}
        <span {...stylex.props(styles.grow)} />
        {/* A viewer's agent has the tools that read the project, and none from outside. */}
        {tab === "agent" && agent && enabled && canRun && (
          <IconButton
            size="sm"
            variant="ghost"
            label="MCP servers"
            tooltip="MCP servers: outside tools for the agent"
            icon={<IconPlug />}
            onClick={() => setMcpOpen(true)}
          />
        )}
        {tab === "agent" && items.length > 0 && (
          <IconButton size="sm" variant="ghost" label="New chat" tooltip="New chat" icon={<IconPlus />} onClick={reset} />
        )}
        <IconButton
          size="sm"
          variant="ghost"
          label="Collapse the side panel"
          tooltip="Collapse the side panel"
          icon={<span {...stylex.props(sheet && styles.down)}><IconChevronRight /></span>}
          onClick={onCollapse}
        />
      </div>
      {mcpOpen && <AgentMcpDialog hub={!!HUB_PROJECT} onClose={() => setMcpOpen(false)} />}
      {tab === "files" && files}
      {tab === "history" && history}
      {/* The chat stays mounted under the other tabs, so a reply keeps streaming. */}
      <div data-drop="agent" {...stylex.props(styles.body, (tab !== "agent" || !agent) && styles.hidden)}>
        {!enabled ? (
          <AgentOff />
        ) : (
          <ChatLayout
            ref={layout}
            density="compact"
            composer={
              <ChatComposer
                density="compact"
                xstyle={styles.composer}
                input={<ChatComposerInput xstyle={styles.composerInput} />}
                value={input}
                onChange={setInput}
                onSubmit={(text) => send(text)}
                onStop={stop}
                isStopShown={busy}
                placeholder={agentPlaceholder({ hasNodes, canEdit, canRun, view: !!(view && useCtx) })}
                drawer={
                  context ? (
                    <ChatComposerDrawer>
                      <HStack gap={1.5} vAlign="center">
                        <Text type="supporting" color="secondary">
                          Context
                        </Text>
                        <Token size="sm" color="blue" label={context.label} icon={context.icon} onRemove={() => setUseCtx(false)} />
                      </HStack>
                    </ChatComposerDrawer>
                  ) : undefined
                }
                footerActions={
                  <>
                    {onFiles && <IconButton size="sm" variant="ghost" label="Add files" tooltip="Add files to ask about" icon={<IconUpload />} onClick={() => pickFiles(onFiles)} />}
                    {model && (
                      <Text type="code" size="sm" color="secondary" maxLines={1}>
                        {model}
                      </Text>
                    )}
                  </>
                }
              />
            }
            emptyState={
              // As wide as the panel and no wider: a long chat title is cut, it doesn't widen the stack.
              <VStack gap={4} padding={3} width="100%" xstyle={styles.fit}>
                <VStack gap={1}>
                  <Text type="supporting" color="secondary">
                    Try asking
                  </Text>
                  <List density="compact" hasDividers>
                    {suggestions.map((s) => (
                      <ListItem key={s} label={<Text color="secondary">{s}</Text>} onClick={() => send(s)} />
                    ))}
                  </List>
                </VStack>
                {recent.length > 0 && (
                  <VStack gap={1}>
                    <Text type="supporting" color="secondary">
                      Recent chats
                    </Text>
                    <List density="compact" hasDividers>
                      {recent.map((c) => (
                        <ListItem
                          key={c.id}
                          itemKey={c.id}
                          label={<Text maxLines={1}>{c.title || "Untitled chat"}</Text>}
                          description={ago(c.updated_at)}
                          endContent={c.running ? <StatusDot variant="accent" isPulsing label="The agent is working" /> : undefined}
                          onClick={() => open(c.id)}
                        />
                      ))}
                    </List>
                  </VStack>
                )}
              </VStack>
            }
          >
            {items.length > 0 && (
              <ChatMessageList density="compact" isStreaming={busy}>
                {blocks(items).map((b, i, all) => {
                  if (b.kind === "user")
                    return (
                      <ChatMessage key={i} sender="user">
                        <ChatMessageBubble>{b.text}</ChatMessageBubble>
                      </ChatMessage>
                    );
                  if (b.kind === "stopped") return <ChatSystemMessage key={i}>Stopped</ChatSystemMessage>;
                  if (b.kind === "error") return <Banner key={i} status="error" title={b.text} />;
                  if (b.kind === "ai")
                    return (
                      <ChatMessage key={i} sender="assistant">
                        <ChatMessageBubble variant="ghost" width="100%">
                          <Markdown density="compact" headingLevelStart={3} isStreaming={busy && i === all.length - 1}>
                            {b.text}
                          </Markdown>
                        </ChatMessageBubble>
                      </ChatMessage>
                    );
                  if (b.kind === "shown")
                    return (
                      <ChatMessage key={b.shown.id} sender="assistant">
                        <ChatMessageBubble variant="ghost" width="100%">
                          <Suspense fallback={<Spinner size="sm" />}>
                            <ShownBlock chat={chat.id() ?? ""} shown={b.shown} />
                          </Suspense>
                        </ChatMessageBubble>
                      </ChatMessage>
                    );
                  if (b.kind === "choice" || b.kind === "request")
                    return (
                      <ChatMessage key={b.asked.id} sender="assistant">
                        <ChatMessageBubble variant="ghost" width="100%">
                          <Suspense fallback={<Spinner size="sm" />}>
                            {b.kind === "choice" ? (
                              <ChoiceCard asked={b.asked} reply={b.reply} isDisabled={busy} onReply={(text) => send(text, true)} />
                            ) : (
                              <RequestCard
                                asked={b.asked}
                                state={requests.states[b.asked.id]}
                                error={requests.error}
                                canEdit={canEdit}
                                locked={!!locked}
                                onAnswer={async (approves) => {
                                  await requests.refresh();
                                  if (approves) setApproved((xs) => [...xs, approvedText(b.asked)]);
                                }}
                              />
                            )}
                          </Suspense>
                        </ChatMessageBubble>
                      </ChatMessage>
                    );
                  return (
                    <ChatMessage key={i} sender="assistant">
                      <ChatMessageBubble variant="ghost" width="100%">
                        <ChatToolCalls calls={b.tools.map(call)} />
                      </ChatMessageBubble>
                    </ChatMessage>
                  );
                })}
                {thinking && busy && <ChatSystemMessage icon={<Spinner size="sm" />}>Thinking…</ChatSystemMessage>}
                {usage && !busy && <UsageLine usage={usage} />}
              </ChatMessageList>
            )}
          </ChatLayout>
        )}
      </div>
    </aside>
  );
}

/**
 * The collapsed side panel: its tabs as a rail of icons beside the main area,
 * or, on a narrow window (`bar`), as a bar of buttons along the bottom.
 */
export function SideRail(props: {
  agent: boolean;
  bar?: boolean;
  onOpen: (tab: SideTab) => void;
  /** The tab of the panel that was just closed from inside: its button here takes the focus. */
  takeFocus?: SideTab | null;
}) {
  const rail = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const at = tabs.findIndex((t) => t.tab === props.takeFocus);
    if (at >= 0) rail.current?.querySelectorAll<HTMLElement>("button")[at]?.focus();
    // Once, as it takes the panel's place.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const tabs: { tab: SideTab; label: string; tip: string; icon: ReactNode }[] = [
    ...(props.agent ? [{ tab: "agent" as const, label: "Agent", tip: "Open the agent", icon: <IconSpark /> }] : []),
    { tab: "files", label: "Code", tip: "Open the code of the graph and the views", icon: <IconCode /> },
    { tab: "history", label: "History", tip: "Open the code's history", icon: <IconClock /> },
  ];
  return (
    <div ref={rail} {...stylex.props(styles.rail, props.bar && styles.railBar)} role="group" aria-label="Side panel">
      {tabs.map((t) =>
        props.bar ? (
          <Button key={t.tab} variant="ghost" label={t.label} icon={t.icon} onClick={() => props.onOpen(t.tab)} />
        ) : (
          <IconButton key={t.tab} variant="ghost" label={t.label} tooltip={t.tip} icon={t.icon} onClick={() => props.onOpen(t.tab)} />
        ),
      )}
    </div>
  );
}

const styles = stylex.create({
  panel: {
    display: "flex",
    flexDirection: "column",
    minWidth: 0,
    minHeight: 0,
    backgroundColor: colorVars["--color-background-surface"],
    borderInlineStartWidth: "1px",
    borderInlineStartStyle: "solid",
    borderInlineStartColor: colorVars["--color-border"],
  },
  sheet: {
    position: "fixed",
    insetInline: 0,
    bottom: 0,
    zIndex: 40,
    height: "min(72vh, 620px)",
    borderInlineStartWidth: 0,
    borderTopWidth: "1px",
    borderTopStyle: "solid",
    borderTopColor: colorVars["--color-border-emphasized"],
    borderStartStartRadius: radiusVars["--radius-container"],
    borderStartEndRadius: radiusVars["--radius-container"],
    boxShadow: shadowVars["--shadow-high"],
  },
  // As tall as the project's bar beside it, so the two read as one band.
  head: {
    display: "flex",
    alignItems: "center",
    gap: spacingVars["--spacing-1"],
    minHeight: "40px",
    flexShrink: 0,
    paddingInline: spacingVars["--spacing-2"],
    borderBottomWidth: "1px",
    borderBottomStyle: "solid",
    borderBottomColor: colorVars["--color-border"],
  },
  tabs: { alignSelf: "flex-end", minWidth: 0 },
  grow: { flexGrow: 1 },
  fit: { minWidth: 0, maxWidth: "100%", boxSizing: "border-box" },
  down: { display: "block", transform: "rotate(90deg)" },
  body: { display: "flex", flexDirection: "column", flexGrow: 1, minHeight: 0 },
  composer: { containerType: "inline-size" },
  // Astryx positions the placeholder absolutely. Leave it two 22px lines where it wraps,
  // including the larger type used for touch input on iOS.
  composerInput: {
    minHeight: {
      default: null,
      "@container (max-width: 18rem)": "44px",
      "@media (pointer: coarse) and (max-width: 24rem)": "44px",
    },
  },
  hidden: { display: "none" },
  // Code and logs keep their lines.
  detail: { whiteSpace: "pre-wrap" },
  rail: {
    display: "flex",
    flexDirection: "column",
    alignItems: "center",
    gap: spacingVars["--spacing-1"],
    paddingBlock: spacingVars["--spacing-2"],
    minHeight: 0,
    backgroundColor: colorVars["--color-background-surface"],
    borderInlineStartWidth: "1px",
    borderInlineStartStyle: "solid",
    borderInlineStartColor: colorVars["--color-border"],
  },
  railBar: {
    flexDirection: "row",
    justifyContent: "space-around",
    paddingBlock: 0,
    borderInlineStartWidth: 0,
    borderTopWidth: "1px",
    borderTopStyle: "solid",
    borderTopColor: colorVars["--color-border"],
  },
});
