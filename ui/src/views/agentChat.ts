/**
 * The page's side of a chat that is part of a view (`useAgent` in sdk.ts):
 * it sends what the view asks to the agent, as the person looking, and gives
 * the view the answer as it comes. The view gets the words, the charts and
 * tables in them with their rows, and what the agent is doing; never the
 * conversation's id, the tools' answers or another conversation. The server
 * lets such a turn only read (`in_view`, exuvia/agent.py), an editor's too.
 */
import type { AgentEvent, AgentMessage as Asking, ShownRows } from "../api";
import type { ShownData } from "../chat";
import type { OnScreen } from "../onScreen";
import { toolLabel } from "../toolWords";
import type { AgentFigure, AgentNews } from "./protocol";

export interface ViewAgentDeps {
  stream: (body: Asking, onEvent: (e: AgentEvent) => void, signal: AbortSignal) => Promise<void>;
  cancel: (session: string) => Promise<unknown>;
  rows: (session: string, figure: string) => Promise<ShownRows>;
  /** The view as it is now, for the agent to answer about. */
  view: () => OnScreen;
  /** Tell the view what came of its message `turn`. */
  tell: (turn: number, news: AgentNews) => void;
}

/** What a step is, in words for whoever uses the view: not the SQL it runs. */
const stepText = (e: { id: string; name: string; input?: Record<string, unknown> }) =>
  toolLabel({ kind: "tool", id: e.id, name: e.name, input: e.name === "query_data" ? undefined : e.input });

async function figureOf(shown: ShownData, read: Promise<ShownRows>): Promise<AgentFigure> {
  const base = { id: shown.id, title: shown.title, sql: shown.sql, chart: shown.chart };
  try {
    const { columns, rows, truncated } = await read;
    return { ...base, columns, rows: rows.map((r) => Object.fromEntries(columns.map((c, i) => [c.name, r[i]]))), truncated, error: null };
  } catch (e) {
    return { ...base, columns: [], rows: [], truncated: false, error: (e as Error).message };
  }
}

/** One conversation at a time, for as long as the view's frame is there. */
export class ViewAgent {
  private session: string | null = null;
  /** The message being answered; null when none is, or it was stopped. */
  private current: number | null = null;
  /** The last request to the server, until its stream has ended. */
  private last: Promise<void> = Promise.resolve();
  /** Counts the conversations: an answer still on its way when a new one began is not part of it. */
  private begun = 0;

  constructor(private readonly deps: ViewAgentDeps) {}

  /** Send `text`; resolves once the agent has it, and rejects with why it does not. The answer is told as it comes. */
  async ask(turn: number, text: string): Promise<void> {
    if (this.current !== null) throw new Error("The agent is still answering: wait for it, or stop it.");
    if (!text.trim()) throw new Error("There is nothing to ask.");
    this.current = turn;
    await this.last; // a turn stopped a moment ago ends on the server first
    if (this.current !== turn) return; // stopped before it was sent
    return new Promise<void>((accepted, refused) => {
      this.last = this.run(turn, text, accepted, refused);
    });
  }

  private async run(turn: number, text: string, accepted: () => void, refused: (e: Error) => void): Promise<void> {
    const conversation = this.begun;
    let session: string | null = null;
    let failed: string | null = null;
    // Told in order: what comes after a figure waits for its rows.
    let told = Promise.resolve();
    const tell = (news: AgentNews | Promise<AgentNews>) => {
      told = told.then(async () => {
        const what = await news;
        if (this.current === turn) this.deps.tell(turn, what);
      });
    };
    const onEvent = (e: AgentEvent) => {
      switch (e.type) {
        case "session":
          session = e.session_id;
          accepted();
          if (conversation === this.begun) this.session = session;
          if (this.current !== turn) this.deps.cancel(session).catch(() => {}); // stopped while it was on its way
          break;
        case "text":
          tell({ type: "text", text: e.text });
          break;
        case "tool_start":
        case "tool":
          tell({ type: "step", text: stepText(e) });
          break;
        case "tool_result":
          if (e.ok && e.shown && !e.shown.view && session) tell(figureOf(e.shown, this.deps.rows(session, e.shown.id)).then((figure) => ({ type: "figure" as const, figure })));
          tell({ type: "step", text: null });
          break;
        case "error":
          failed = e.error;
          break;
        case "stopped": // from another tab
          if (this.current === turn) this.stop();
          break;
      }
    };
    try {
      await this.deps.stream(
        { message: text, session_id: this.session, selected: null, view: this.deps.view(), in_view: true },
        onEvent,
        new AbortController().signal,
      );
    } catch (e) {
      failed = (e as Error).message;
    }
    if (!session) {
      // It never began: the server's reason is the answer to asking.
      if (this.current === turn) this.current = null;
      refused(new Error(failed ?? "The agent did not answer."));
      return;
    }
    await told;
    if (this.current !== turn) return;
    this.current = null;
    this.deps.tell(turn, failed === null ? { type: "end", status: "done", error: null } : { type: "end", status: "failed", error: failed });
  }

  /** Stop the answer being written, on the server too. */
  stop(): void {
    const turn = this.current;
    if (turn === null) return;
    this.current = null;
    if (this.session) this.deps.cancel(this.session).catch(() => {});
    this.deps.tell(turn, { type: "end", status: "stopped", error: null });
  }

  /** Begin a new conversation. The one before stays among the person's recent chats, in the workbench. */
  reset(): void {
    this.stop();
    this.begun++;
    this.session = null;
  }
}
