/**
 * The agent chat's session lifecycle: restoring the saved chat, switching
 * chats, following a turn running elsewhere, and delivering a prompt queued
 * from outside the panel (Ctrl+K, StartPanel, Inspector) without racing
 * panel mount or saved-chat restore (#735).
 */
import type { AgentEvent, AgentMessage } from "./api";
import { addUsage, itemsOf, usageOf, type Item, type SavedEvent, type Usage } from "./chat";
import type { OnScreen } from "./onScreen";
import type { PageEvent } from "./pageEvents";

/** A prompt handed to the side panel from elsewhere in the workbench (Ctrl+K, StartPanel, Inspector). */
export interface PendingPrompt {
  id: number;
  text: string;
}

export interface ChatSessionDeps {
  loadChat: (id: string) => Promise<{ session_id: string; running: boolean; events: SavedEvent[] }>;
  stream: (
    body: AgentMessage,
    onEvent: (e: AgentEvent) => void,
    signal: AbortSignal,
  ) => Promise<void>;
  cancel: (id: string) => Promise<unknown>;
  keepChat: (id: string | null) => void;
  keptChat: () => string | null;
  onPageEvent: (fn: (e: PageEvent) => void) => () => void;
  getSelected: () => string | null;
  /** The view on screen, when the question is about it. */
  getView: () => OnScreen | null;
  isEnabled: () => boolean;
  isAgent: () => boolean;
  onItems: (update: Item[] | ((prev: Item[]) => Item[])) => void;
  onUsage: (update: Usage | null | ((prev: Usage | null) => Usage | null)) => void;
  onBusy: (busy: boolean) => void;
  onThinking: (thinking: boolean) => void;
  onDraft: (text: string, mode: "replace" | "preserve") => void;
  onTouch: (node: string) => void;
  onSeen?: (count: number) => void;
  onReadyChange?: (ready: boolean) => void;
  onOpeningChange?: (opening: boolean) => void;
}

export interface ChatSession {
  mount: () => void;
  dispose: () => void;
  restoreIfNeeded: () => Promise<void>;
  open: (id: string) => Promise<void>;
  /** Send a message. `keepDraft`: it was clicked, not typed, so what is in the box stays there. */
  send: (text: string, keepDraft?: boolean) => Promise<void>;
  deliver: (pending: PendingPrompt | null | undefined, onTaken?: (id: number) => void) => Promise<void> | null;
  stop: () => void;
  reset: () => void;
  /** The conversation on screen; null for a new one. */
  id: () => string | null;
}

/** Merge a queued prompt into the composer input without losing or duplicating an existing draft. */
export function mergeDraft(current: string, text: string): string {
  const trimmed = current.trim();
  if (!trimmed) return text;
  if (trimmed === text) return current;
  return `${current}\n${text}`;
}

export function createChatSession(getDeps: () => ChatSessionDeps): ChatSession {
  let sessionId: string | null = null;
  let abort: AbortController | null = null;
  let busy = false;
  let restored = false;
  let ready = false;
  let opening = false;
  let openingPromise: Promise<void> | null = null;
  let openGen = 0;
  let disposed = false;
  let takenPromptId: number | null = null;

  const setBusy = (next: boolean) => {
    busy = next;
    if (!disposed) getDeps().onBusy(next);
  };

  const setThinking = (next: boolean) => {
    if (!disposed) getDeps().onThinking(next);
  };

  const setReady = (next: boolean) => {
    if (ready === next) return;
    ready = next;
    if (!disposed) getDeps().onReadyChange?.(next);
  };

  const setOpening = (next: boolean) => {
    if (opening === next) return;
    opening = next;
    if (!disposed) getDeps().onOpeningChange?.(next);
  };

  /** Show a saved transcript. */
  const draw = (events: SavedEvent[]) => {
    const drawn = itemsOf(events);
    const d = getDeps();
    d.onItems(drawn);
    d.onUsage(usageOf(events));
    return drawn;
  };

  const onEvent = (e: AgentEvent) => {
    if (disposed) return;
    const d = getDeps();
    switch (e.type) {
      case "session":
        sessionId = e.session_id;
        d.keepChat(e.session_id);
        break;
      case "thinking":
        setThinking(true);
        break;
      case "text":
        setThinking(false);
        d.onItems((xs) => {
          const last = xs[xs.length - 1];
          if (last?.kind === "ai") return [...xs.slice(0, -1), { ...last, text: last.text + e.text }];
          return [...xs, { kind: "ai", text: e.text }];
        });
        break;
      case "tool_start":
        setThinking(false);
        d.onItems((xs) => [...xs, { kind: "tool", id: e.id, name: e.name }]);
        break;
      case "tool":
        d.onItems((xs) => xs.map((x) => (x.kind === "tool" && x.id === e.id ? { ...x, name: e.name, input: e.input } : x)));
        break;
      case "tool_result":
        if (e.node) d.onTouch(e.node);
        d.onItems((xs) =>
          xs.map((x) => (x.kind === "tool" && x.id === e.id ? { ...x, ok: e.ok, summary: e.summary, node: e.node, shown: e.shown, asked: e.asked } : x)),
        );
        setThinking(true); // it reads the answer, or runs the round's next step
        break;
      case "usage":
        d.onUsage((u) => addUsage(u, e));
        break;
      case "error":
        d.onItems((xs) => [...xs, { kind: "error", text: e.error }]);
        break;
      case "stopped": // from another tab: this one has said so itself (stop)
        d.onItems((xs) => (xs.at(-1)?.kind === "stopped" ? xs : [...xs, { kind: "stopped" }]));
        break;
      case "done":
        break;
    }
  };

  /**
   * Follow a turn that is already running in conversation `id` (started
   * before a reload, or in another tab) through the page's event stream
   * (pageEvents.ts: the one App.tsx holds, not one of its own), then redraw
   * the conversation from what was saved once it ends.
   */
  const follow = (id: string) => {
    const ctrl = new AbortController();
    abort = ctrl;
    setBusy(true);
    setThinking(true);
    const redraw = () =>
      getDeps()
        .loadChat(id)
        .then((t) => !disposed && sessionId === id && draw(t.events))
        .catch(() => {});
    const end = () => {
      off();
      if (abort === ctrl) abort = null;
      setBusy(false);
      setThinking(false);
    };
    const off = getDeps().onPageEvent((e) => {
      if (ctrl.signal.aborted || disposed) return;
      // The stream (re)opened: the turn may have ended while it was closed (an idle tab lets it go).
      if (e.type === "hello") {
        getDeps()
          .loadChat(id)
          .then((t) => {
            if (t.running || ctrl.signal.aborted || disposed) return;
            end();
            if (sessionId === id) draw(t.events);
          })
          .catch(() => {});
        return;
      }
      if (e.type !== "agent_event" || e.session_id !== id) return;
      const ev = e.event as AgentEvent;
      if (ev.type === "done") {
        end();
        redraw();
      } else onEvent(ev);
    });
    ctrl.signal.addEventListener("abort", end);
  };

  /** Open a saved conversation: its transcript, and its turn if one is running. */
  const open = (id: string): Promise<void> => {
    const gen = ++openGen;
    abort?.abort();
    sessionId = id;
    getDeps().keepChat(id);
    setOpening(true);
    const task = (async () => {
      try {
        const t = await getDeps().loadChat(id);
        if (disposed || openGen !== gen || sessionId !== id) return;
        if (!t.events.length && !t.running) {
          // Deleted, or never saved: start afresh.
          sessionId = null;
          getDeps().keepChat(null);
          draw([]);
          return;
        }
        const drawn = draw(t.events);
        // What was said before is not news on the Agent tab.
        getDeps().onSeen?.(drawn.length);
        if (t.running) follow(id);
      } catch {
        if (!disposed && openGen === gen && sessionId === id) draw([]);
      } finally {
        if (openGen === gen) {
          openingPromise = null;
          setOpening(false);
        }
      }
    })();
    openingPromise = task;
    return task;
  };

  const restoreIfNeeded = (): Promise<void> => {
    const d = getDeps();
    if (!d.isEnabled() || !d.isAgent() || restored) return openingPromise ?? Promise.resolve();
    restored = true;
    const id = d.keptChat();
    if (!id) {
      setReady(true);
      return Promise.resolve();
    }
    return open(id).finally(() => {
      if (!disposed) setReady(true);
    });
  };

  const send = async (text: string, keepDraft = false): Promise<void> => {
    const msg = text.trim();
    if (!msg || !getDeps().isEnabled() || disposed) return;
    // Wait for any in-flight saved-chat restore/open so it cannot overwrite this message.
    while (openingPromise) {
      await openingPromise;
      if (disposed || !getDeps().isEnabled()) return;
    }
    if (busy) {
      getDeps().onDraft(msg, "preserve");
      return;
    }
    openGen++;
    if (!keepDraft) getDeps().onDraft("", "replace");
    setBusy(true);
    setThinking(true);
    getDeps().onItems((xs) => [...xs, { kind: "user", text: msg }]);
    const ctrl = new AbortController();
    abort = ctrl;
    try {
      await getDeps().stream(
        { message: msg, session_id: sessionId, selected: getDeps().getSelected(), view: getDeps().getView() },
        onEvent,
        ctrl.signal,
      );
    } catch (e) {
      if ((e as Error).name !== "AbortError") onEvent({ type: "error", error: (e as Error).message });
    } finally {
      // Unless another chat has been opened since, and is being followed.
      if (abort === ctrl) {
        abort = null;
        setBusy(false);
        setThinking(false);
      }
    }
  };

  const deliver = (pending: PendingPrompt | null | undefined, onTaken?: (id: number) => void): Promise<void> | null => {
    const d = getDeps();
    if (!pending || !d.isEnabled() || !d.isAgent() || !ready || opening || disposed) return null;
    if (takenPromptId === pending.id) return null;
    takenPromptId = pending.id;
    onTaken?.(pending.id);
    return send(pending.text);
  };

  /** Stop the turn: on the server too, not only this tab's stream of it. */
  const stop = () => {
    if (sessionId) getDeps().cancel(sessionId).catch(() => {});
    // This tab stops listening at once, so it says here what the server saves (agent.py, chat).
    if (busy) onEvent({ type: "stopped" });
    abort?.abort();
  };

  /** A new chat. The one before stays saved, under Recent chats. */
  const reset = () => {
    openGen++;
    openingPromise = null;
    setOpening(false);
    abort?.abort();
    sessionId = null;
    getDeps().keepChat(null);
    draw([]);
  };

  const mount = () => {
    disposed = false;
    if (restored && !ready && !openingPromise) restored = false;
  };

  const dispose = () => {
    disposed = true;
    abort?.abort();
    abort = null;
  };

  return { mount, dispose, restoreIfNeeded, open, send, deliver, stop, reset, id: () => sessionId };
}
