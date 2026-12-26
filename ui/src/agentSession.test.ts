import { describe, expect, it, vi } from "vitest";
import type { AgentEvent, AgentMessage } from "./api";
import { createChatSession, mergeDraft, type ChatSessionDeps, type PendingPrompt } from "./agentSession";
import type { Item, SavedEvent, Usage } from "./chat";
import type { OnScreen } from "./onScreen";
import type { PageEvent } from "./pageEvents";

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function harness(opts: { savedChat?: string | null; enabled?: boolean; agent?: boolean; selected?: string | null; view?: OnScreen | null } = {}) {
  let kept: string | null = opts.savedChat ?? null;
  let enabled = opts.enabled ?? true;
  let agent = opts.agent ?? true;
  let selected = opts.selected ?? null;
  const view = opts.view ?? null;
  let items: Item[] = [];
  let usage: Usage | null = null;
  let busy = false;
  let thinking = false;
  let ready = false;
  let opening = false;
  let draft = "";
  let seen = 0;
  const touched: string[] = [];
  const listeners = new Set<(e: PageEvent) => void>();

  const loadChat = vi.fn<(id: string) => Promise<{ session_id: string; running: boolean; events: SavedEvent[] }>>();
  const stream = vi.fn<
    (
      body: AgentMessage,
      onEvent: (e: AgentEvent) => void,
      signal: AbortSignal,
    ) => Promise<void>
  >();
  const cancel = vi.fn<(id: string) => Promise<unknown>>().mockResolvedValue({ ok: true });

  const deps = (): ChatSessionDeps => ({
    loadChat,
    stream,
    cancel,
    keepChat: (id) => {
      kept = id;
    },
    keptChat: () => kept,
    onPageEvent: (fn) => {
      listeners.add(fn);
      return () => listeners.delete(fn);
    },
    getSelected: () => selected,
    getView: () => view,
    isEnabled: () => enabled,
    isAgent: () => agent,
    onItems: (u) => {
      items = typeof u === "function" ? u(items) : u;
    },
    onUsage: (u) => {
      usage = typeof u === "function" ? u(usage) : u;
    },
    onBusy: (b) => {
      busy = b;
    },
    onThinking: (t) => {
      thinking = t;
    },
    onDraft: (text, mode) => {
      draft = mode === "replace" ? text : mergeDraft(draft, text);
    },
    onTouch: (n) => touched.push(n),
    onSeen: (n) => {
      seen = n;
    },
    onReadyChange: (r) => {
      ready = r;
    },
    onOpeningChange: (o) => {
      opening = o;
    },
  });

  const session = createChatSession(deps);
  session.mount();

  return {
    session,
    loadChat,
    stream,
    cancel,
    get kept() {
      return kept;
    },
    get items() {
      return items;
    },
    get usage() {
      return usage;
    },
    get busy() {
      return busy;
    },
    get thinking() {
      return thinking;
    },
    get ready() {
      return ready;
    },
    get opening() {
      return opening;
    },
    get draft() {
      return draft;
    },
    set draft(v: string) {
      draft = v;
    },
    get seen() {
      return seen;
    },
    get listenerCount() {
      return listeners.size;
    },
    setEnabled(v: boolean) {
      enabled = v;
    },
    setSelected(v: string | null) {
      selected = v;
    },
    emitPageEvent(e: PageEvent) {
      for (const fn of [...listeners]) fn(e);
    },
  };
}

describe("agentSession (#735)", () => {
  it("sends the view on screen with the message", async () => {
    const view = { name: "board", params: { year: 2024 }, context: { region: "South" } };
    const h = harness({ view });
    h.stream.mockResolvedValue();
    await h.session.send("why is this so high?");
    expect(h.stream.mock.calls[0][0]).toEqual({ message: "why is this so high?", session_id: null, selected: null, view });
  });

  it("waits for saved-chat restore before delivering a queued Ctrl+K prompt and preserves the transcript", async () => {
    const h = harness({ savedChat: "chat-1", selected: "prices" });
    const load = deferred<{ session_id: string; running: boolean; events: SavedEvent[] }>();
    h.loadChat.mockReturnValueOnce(load.promise);
    h.stream.mockImplementationOnce(async (_body, onEvent) => {
      onEvent({ type: "text", text: "Here is the answer." });
      onEvent({ type: "done" });
    });

    const pending: PendingPrompt = { id: 1, text: "Why did prices spike?" };
    const onTaken = vi.fn();

    // Panel mounts with a saved chat and a pending prompt queued while closed.
    const restoring = h.session.restoreIfNeeded();
    expect(h.opening).toBe(true);
    expect(h.ready).toBe(false);

    // Before the saved chat finishes loading, deliver() waits rather than racing open().
    expect(h.session.deliver(pending, onTaken)).toBeNull();
    expect(onTaken).not.toHaveBeenCalled();
    expect(h.stream).not.toHaveBeenCalled();

    // Saved transcript arrives.
    load.resolve({
      session_id: "chat-1",
      running: false,
      events: [
        { type: "user", text: "Earlier question" },
        { type: "text", text: "Earlier reply" },
      ],
    });
    await restoring;

    expect(h.opening).toBe(false);
    expect(h.ready).toBe(true);
    expect(h.items).toEqual([
      { kind: "user", text: "Earlier question" },
      { kind: "ai", text: "Earlier reply" },
    ]);

    // Once ready, deliver() sends the queued prompt onto chat-1 without losing prior messages.
    await h.session.deliver(pending, onTaken);
    expect(onTaken).toHaveBeenCalledWith(1);
    expect(h.stream).toHaveBeenCalledTimes(1);
    expect(h.stream.mock.calls[0][0]).toEqual({
      message: "Why did prices spike?",
      session_id: "chat-1",
      selected: "prices",
      view: null,
    });
    expect(h.items).toEqual([
      { kind: "user", text: "Earlier question" },
      { kind: "ai", text: "Earlier reply" },
      { kind: "user", text: "Why did prices spike?" },
      { kind: "ai", text: "Here is the answer." },
    ]);
  });

  it("starts a fresh session when the saved chat was deleted and still sends the queued prompt", async () => {
    const h = harness({ savedChat: "deleted-chat" });
    h.loadChat.mockResolvedValueOnce({ session_id: "deleted-chat", running: false, events: [] });
    h.stream.mockImplementationOnce(async (_body, onEvent) => {
      onEvent({ type: "session", session_id: "chat-new" });
      onEvent({ type: "text", text: "Fresh reply" });
    });

    await h.session.restoreIfNeeded();
    expect(h.kept).toBeNull();
    expect(h.ready).toBe(true);

    const onTaken = vi.fn();
    await h.session.deliver({ id: 1, text: "Start fresh" }, onTaken);
    expect(onTaken).toHaveBeenCalledWith(1);
    expect(h.stream.mock.calls[0][0]).toEqual({
      message: "Start fresh",
      session_id: null,
      selected: null,
      view: null,
    });
    expect(h.kept).toBe("chat-new");
  });

  it("delivers immediately when mounting with no saved chat (e.g. StartPanel or fresh project)", async () => {
    const h = harness({ savedChat: null });
    h.stream.mockImplementationOnce(async (_body, onEvent) => {
      onEvent({ type: "session", session_id: "chat-1" });
      onEvent({ type: "text", text: "On it" });
    });

    await h.session.restoreIfNeeded();
    expect(h.loadChat).not.toHaveBeenCalled();
    expect(h.ready).toBe(true);

    const onTaken = vi.fn();
    await h.session.deliver({ id: 7, text: "Build a pipeline" }, onTaken);
    expect(onTaken).toHaveBeenCalledWith(7);
    expect(h.stream).toHaveBeenCalledTimes(1);
    expect(h.stream.mock.calls[0][0].session_id).toBeNull();
    expect(h.items).toEqual([
      { kind: "user", text: "Build a pipeline" },
      { kind: "ai", text: "On it" },
    ]);
  });

  it("delivers a second prompt immediately when the panel is already open (or switching from another tab)", async () => {
    const h = harness({ savedChat: null });
    h.stream.mockImplementation(async (_body, onEvent) => {
      onEvent({ type: "session", session_id: "chat-live" });
      onEvent({ type: "text", text: "ok" });
    });

    await h.session.restoreIfNeeded();
    await h.session.deliver({ id: 1, text: "First" });
    await h.session.deliver({ id: 2, text: "Second" });

    expect(h.stream).toHaveBeenCalledTimes(2);
    expect(h.stream.mock.calls[1][0]).toEqual({
      message: "Second",
      session_id: "chat-live",
      selected: null,
      view: null,
    });
  });

  it("preserves the queued prompt in the composer instead of dropping it when the restored chat is still running", async () => {
    const h = harness({ savedChat: "running-chat" });
    h.loadChat.mockResolvedValueOnce({
      session_id: "running-chat",
      running: true,
      events: [{ type: "user", text: "Still working" }],
    });

    await h.session.restoreIfNeeded();
    expect(h.busy).toBe(true);
    expect(h.ready).toBe(true);

    const onTaken = vi.fn();
    await h.session.deliver({ id: 3, text: "Follow-up question" }, onTaken);
    expect(onTaken).toHaveBeenCalledWith(3);
    expect(h.stream).not.toHaveBeenCalled();
    expect(h.draft).toBe("Follow-up question");
    expect(h.listenerCount).toBe(1);

    h.session.dispose();
    expect(h.listenerCount).toBe(0);
  });

  it("waits for an in-flight open() when send() is called directly so the restore cannot overwrite the new message", async () => {
    const h = harness({ savedChat: "chat-1" });
    const load = deferred<{ session_id: string; running: boolean; events: SavedEvent[] }>();
    h.loadChat.mockReturnValueOnce(load.promise);
    h.stream.mockImplementationOnce(async (_body, onEvent) => {
      onEvent({ type: "text", text: "Done" });
    });

    const restoring = h.session.restoreIfNeeded();
    const sending = h.session.send("Typed right away");

    expect(h.stream).not.toHaveBeenCalled();

    load.resolve({
      session_id: "chat-1",
      running: false,
      events: [{ type: "user", text: "Old" }],
    });
    await Promise.all([restoring, sending]);

    expect(h.stream).toHaveBeenCalledTimes(1);
    expect(h.stream.mock.calls[0][0].session_id).toBe("chat-1");
    expect(h.items).toEqual([
      { kind: "user", text: "Old" },
      { kind: "user", text: "Typed right away" },
      { kind: "ai", text: "Done" },
    ]);
  });

  it("discards a stale open() response if reset() ran before it resolved", async () => {
    const h = harness({ savedChat: "chat-1" });
    const load = deferred<{ session_id: string; running: boolean; events: SavedEvent[] }>();
    h.loadChat.mockReturnValueOnce(load.promise);

    const opening = h.session.open("chat-1");
    h.session.reset();
    load.resolve({
      session_id: "chat-1",
      running: false,
      events: [{ type: "user", text: "Stale" }],
    });
    await opening;

    expect(h.items).toEqual([]);
    expect(h.kept).toBeNull();
  });

  it("survives React StrictMode double-mount and sends each pending prompt at most once", async () => {
    const h = harness({ savedChat: "chat-1" });
    const load = deferred<{ session_id: string; running: boolean; events: SavedEvent[] }>();
    h.loadChat.mockReturnValueOnce(load.promise);
    h.stream.mockResolvedValue(undefined);

    // StrictMode mount -> effect -> simulated unmount -> remount -> effect
    const restoring = h.session.restoreIfNeeded();
    h.session.dispose();
    h.session.mount();
    void h.session.restoreIfNeeded();

    expect(h.loadChat).toHaveBeenCalledTimes(1);

    load.resolve({ session_id: "chat-1", running: false, events: [{ type: "user", text: "Prev" }] });
    await restoring;
    expect(h.ready).toBe(true);

    const pending: PendingPrompt = { id: 9, text: "Ask once" };
    const onTaken = vi.fn();
    await h.session.deliver(pending, onTaken);
    await h.session.deliver(pending, onTaken);

    expect(onTaken).toHaveBeenCalledTimes(1);
    expect(h.stream).toHaveBeenCalledTimes(1);
  });

  it("says where a turn was stopped, once, and only when one was running", async () => {
    const h = harness();
    h.session.mount();
    await h.session.restoreIfNeeded();
    h.session.stop();
    expect(h.items).toEqual([]);

    const over = deferred<void>();
    h.stream.mockImplementation(async (_body, onEvent) => {
      onEvent({ type: "session", session_id: "s1" });
      onEvent({ type: "text", text: "The away team's" });
      await over.promise;
    });
    const turn = h.session.send("Explain it");
    h.session.stop();
    h.session.stop();
    expect(h.cancel).toHaveBeenCalledWith("s1");
    expect(h.items).toEqual([{ kind: "user", text: "Explain it" }, { kind: "ai", text: "The away team's" }, { kind: "stopped" }]);
    over.resolve();
    await turn;
    expect(h.busy).toBe(false);
  });

  it("is thinking between a tool's answer and the next step, not while the tool runs", async () => {
    const h = harness();
    h.session.mount();
    await h.session.restoreIfNeeded();
    const states: boolean[] = [];
    h.stream.mockImplementation(async (_body, onEvent) => {
      onEvent({ type: "tool_start", id: "t1", name: "run_node" });
      onEvent({ type: "tool", id: "t1", name: "run_node", input: { name: "prices" } });
      states.push(h.thinking);
      onEvent({ type: "tool_result", id: "t1", name: "run_node", ok: true, summary: "{}" });
      states.push(h.thinking);
    });
    await h.session.send("Run it");
    expect(states).toEqual([false, true]);
  });

  it("leaves what is being typed when a message is sent by a click", async () => {
    const h = harness();
    h.draft = "half a thought";
    await h.session.send("By week", true);
    expect(h.stream.mock.calls[0][0].message).toBe("By week");
    expect(h.draft).toBe("half a thought");
    await h.session.send("typed");
    expect(h.draft).toBe("");
  });

  it("merges queued prompts into existing drafts without duplicating identical text", () => {
    expect(mergeDraft("", "hello")).toBe("hello");
    expect(mergeDraft("  ", "hello")).toBe("hello");
    expect(mergeDraft("hello", "hello")).toBe("hello");
    expect(mergeDraft("existing draft", "hello")).toBe("existing draft\nhello");
  });
});
