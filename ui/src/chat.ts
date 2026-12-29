/**
 * The agent's chat as the side panel draws it, and the saved transcript
 * (`GET /api/agent/{id}`) turned back into it, so a reload or a past chat
 * shows what was said.
 */

interface ShownAs {
  id: string;
  title: string;
  /** When it was shown, in seconds. */
  at: number;
}

/** A chart (with `chart`, a Vega-Lite spec without data) or a table the agent showed: how it was made. Its rows are read when it is drawn. */
export interface ShownData extends ShownAs {
  sql: string;
  chart: Record<string, unknown> | null;
  view?: undefined;
}

/** A view the agent showed, at the files and the runs it had then. */
export interface ShownView extends ShownAs {
  view: { name: string };
  /** The run parameters it was asked for with, if any. */
  asked: Record<string, unknown> | null;
}

/** What the agent put in its answer (exuvia/shown.py). */
export type Shown = ShownData | ShownView;

interface AskedAs {
  id: string;
  /** Which request it is, with its kind: the same one asked for twice is one. */
  name: string;
  /** When it was asked, in seconds. */
  at: number;
  reason: string;
}

/** A new value for a plain variable, for a person to approve. */
export interface AskedEnv extends AskedAs {
  kind: "env";
  value: string;
  /** Its value when it was asked; null when it was not set. */
  current: string | null;
}

/** A secret for a person to set. `integration`: the hub's connection that would set it too. */
export interface AskedSecret extends AskedAs {
  kind: "secret";
  integration?: string;
}

/** Packages for a person to install; `request` is its number (`/api/packages/requests`). */
export interface AskedPackages extends AskedAs {
  kind: "packages";
  packages: string[];
  request: number;
}

/** A question with answers to click: a click sends it as the next message. */
export interface AskedChoice {
  id: string;
  kind: "choice";
  question: string;
  options: string[];
}

/** A request that waits for a person wherever they answer it: here, or in Settings. */
export type AskedRequest = AskedEnv | AskedSecret | AskedPackages;

/** What the agent asked in its chat (exuvia/asked.py). */
export type Asked = AskedRequest | AskedChoice;

/** Where a request stands (`GET /api/agent/{id}/asked`). */
export interface AskedState {
  status: "waiting" | "approved" | "set" | "declined" | "replaced" | "gone";
  /** Who answered it, and when, in seconds: not when the variable was set some other way. */
  by?: string | null;
  at?: number;
  /** A waiting change's variable as it is now. */
  current?: string | null;
  source?: "group" | "hub";
}

export type Item =
  | { kind: "user"; text: string }
  | { kind: "ai"; text: string }
  | { kind: "tool"; id: string; name: string; input?: Record<string, unknown>; ok?: boolean; summary?: string; node?: string; shown?: Shown; asked?: Asked }
  | { kind: "error"; text: string }
  /** Where a person stopped a turn: what is above it was cut short. */
  | { kind: "stopped" };

/** What the model read and wrote for a conversation so far, as the provider counted it. */
export interface Usage {
  /** Every token sent, those read from the prompt cache among them. */
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  /** US dollars: only where the provider reports it (OpenRouter). */
  cost?: number;
}

/** One saved event, as `agent.py` records it. */
export type SavedEvent =
  | { type: "user"; text: string; at?: number }
  | { type: "text"; text: string }
  | { type: "tool"; id: string; name: string; input?: Record<string, unknown> }
  | { type: "tool_result"; id: string; name: string; ok: boolean; summary?: string; node?: string; shown?: Shown; asked?: Asked }
  | ({ type: "usage" } & Usage)
  | { type: "error"; error: string }
  | { type: "stopped" };

/** The chat a saved transcript draws. Events of a kind it does not know are skipped. */
export function itemsOf(events: SavedEvent[]): Item[] {
  const out: Item[] = [];
  for (const e of events) {
    const last = out[out.length - 1];
    switch (e.type) {
      case "user":
        out.push({ kind: "user", text: e.text });
        break;
      case "text":
        if (last?.kind === "ai") out[out.length - 1] = { ...last, text: last.text + e.text };
        else out.push({ kind: "ai", text: e.text });
        break;
      case "tool":
        out.push({ kind: "tool", id: e.id, name: e.name, input: e.input });
        break;
      case "tool_result": {
        let i = out.length - 1;
        while (i >= 0 && !(out[i].kind === "tool" && (out[i] as { id: string }).id === e.id)) i--;
        const result = { ok: e.ok, summary: e.summary, node: e.node, shown: e.shown, asked: e.asked };
        if (i >= 0) out[i] = { ...(out[i] as Extract<Item, { kind: "tool" }>), ...result };
        else out.push({ kind: "tool", id: e.id, name: e.name, ...result });
        break;
      }
      case "error":
        out.push({ kind: "error", text: e.error });
        break;
      case "stopped":
        out.push({ kind: "stopped" });
        break;
    }
  }
  return out;
}

type Step = Extract<Item, { kind: "tool" }>;

/**
 * A run of the agent's steps, one after the other, drawn as one list; what a
 * step showed or asked stands on its own, a choice with the message that
 * answered it.
 */
export type Block =
  | Exclude<Item, Step>
  | { kind: "tools"; tools: Step[] }
  | { kind: "shown"; shown: Shown }
  | { kind: "request"; asked: AskedRequest }
  | { kind: "choice"; asked: AskedChoice; reply?: string };

const requestKey = (a: AskedRequest) => JSON.stringify([a.kind, a.name, a.at]);

export function blocks(items: Item[]): Block[] {
  const out: Block[] = [];
  const requests = new Set<string>();
  let choice: Extract<Block, { kind: "choice" }> | null = null;
  for (const it of items) {
    const last = out[out.length - 1];
    const asked = it.kind === "tool" ? it.asked : undefined;
    if (it.kind === "user" && choice) {
      choice.reply = it.text;
      choice = null;
    }
    if (it.kind !== "tool") out.push(it);
    else if (it.shown) out.push({ kind: "shown", shown: it.shown });
    else if (asked?.kind === "choice") out.push((choice = { kind: "choice", asked }));
    // The agent looking whether a request was answered is a step like another.
    else if (asked && !requests.has(requestKey(asked))) {
      requests.add(requestKey(asked));
      out.push({ kind: "request", asked });
    }
    else if (last?.kind === "tools") last.tools.push(it);
    else out.push({ kind: "tools", tools: [it] });
  }
  return out;
}

/** The requests in a chat. `latest`: only those since the last message, which the agent may be held up by. */
export function requestsOf(items: Item[], latest = false): AskedRequest[] {
  const from = latest ? items.map((it) => it.kind).lastIndexOf("user") + 1 : 0;
  return items.slice(from).flatMap((it) => (it.kind === "tool" && it.asked && it.asked.kind !== "choice" ? [it.asked] : []));
}

/** What a person's yes to a request says as their message, for the agent to go on from. */
export function approvedText(a: AskedRequest): string {
  if (a.kind === "secret") return `I set ${a.name}.`;
  return a.kind === "env" ? `I approved the change to ${a.name}.` : `I approved installing ${a.name}.`;
}

/** Where a request stands, once it no longer waits for an answer. */
export function answeredText(a: AskedRequest, s: AskedState, ago: (at: number) => string): string {
  const when = s.at ? ` ${ago(s.at)}${s.by ? ` by ${s.by}` : ""}` : "";
  switch (s.status) {
    case "approved":
      return `Approved${when}`;
    case "set":
      return when ? `Set${when}` : a.kind === "env" ? `${a.name} has this value now` : `${a.name} is set`;
    case "declined":
      return `${a.kind === "env" ? "Declined" : "Dismissed"}${when}`;
    case "replaced":
      return "Asked again since";
    default:
      return "No longer waiting. Ask the agent again if you still want it.";
  }
}

export function addUsage(a: Usage | null, b: Usage): Usage {
  const cost = a?.cost === undefined && b.cost === undefined ? {} : { cost: (a?.cost ?? 0) + (b.cost ?? 0) };
  return {
    input_tokens: (a?.input_tokens ?? 0) + b.input_tokens,
    output_tokens: (a?.output_tokens ?? 0) + b.output_tokens,
    cache_read_tokens: (a?.cache_read_tokens ?? 0) + b.cache_read_tokens,
    cache_write_tokens: (a?.cache_write_tokens ?? 0) + b.cache_write_tokens,
    ...cost,
  };
}

/** A saved conversation's usage in all; null when none was recorded (an older exuvia, or a provider that says nothing). */
export function usageOf(events: SavedEvent[]): Usage | null {
  return events.reduce<Usage | null>((sum, e) => (e.type === "usage" ? addUsage(sum, e) : sum), null);
}

const compact = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 });

/** How `u` reads: in one line, and a row for each figure. A cost of 0 is not shown: it is what a key billed elsewhere reports. */
export function usageText(u: Usage): { line: string; rows: [string, string][] } {
  const share = u.input_tokens ? `${Math.round((100 * u.cache_read_tokens) / u.input_tokens)}%` : "0%";
  const cost = u.cost ? (u.cost < 0.01 ? "under $0.01" : `$${u.cost.toFixed(2)}`) : null;
  return {
    line: [`${compact.format(u.input_tokens + u.output_tokens)} tokens`, cost].filter(Boolean).join(" · "),
    rows: [
      ["Read by the model", u.input_tokens.toLocaleString("en")],
      ["Of that, from its cache", `${u.cache_read_tokens.toLocaleString("en")} (${share})`],
      ["Written by the model", u.output_tokens.toLocaleString("en")],
      ...(cost ? [["Cost", cost] as [string, string]] : []),
    ],
  };
}

/** What to ask for in a project with nothing in it: each works with no key, no file and nothing set up. */
export const STARTERS = [
  "Chart this week's earthquakes around the world",
  "Track daily currency exchange rates",
  "Compare the weather in three cities",
];

/** Suggestions in a new chat: read and run prompts when the project's code is locked (`!canEdit`), and read ones alone for a viewer (`!canRun`). */
export function agentSuggestions(opts: { hasNodes: boolean; canEdit: boolean; canRun: boolean; view: string | null; node: string | null }): string[] {
  const { hasNodes, canEdit, canRun, view, node } = opts;
  if (!hasNodes) return canEdit ? STARTERS : ["What's in this project?"];
  if (view) {
    return [
      `What stands out in ${view}?`,
      `Explain how the figures in ${view} are made`,
      "What changed since the runs before?",
    ];
  }
  if (node) {
    return canEdit
      ? [
          `Explain what ${node} does and what its output looks like`,
          `Add a chart to ${node}`,
          `Build a node downstream of ${node} that flags outliers`,
        ]
      : [
          `Explain what ${node} does and what its output looks like`,
          canRun ? `Run ${node} and summarize what it produced` : `Summarize what ${node} last produced`,
          `What changed in ${node}'s latest runs?`,
        ];
  }
  // Any project's, not one example's: nothing here assumes what the data is.
  return canEdit
    ? [
        "Summarize this pipeline and what the latest data shows",
        "Add a check that the latest data is complete and flag what's missing",
        "Schedule the source nodes to refresh every weekday morning",
      ]
    : [
        "Summarize this pipeline and what the latest data shows",
        "Which nodes are stale or failing, and why?",
        canRun ? "Run the stale nodes and report what changed" : "What changed since the runs before?",
      ];
}

/** Composer placeholder for the agent chat, matching whether code edits are allowed. */
export function agentPlaceholder(opts: { hasNodes: boolean; canEdit: boolean; canRun: boolean; view: boolean }): string {
  if (opts.view) return "Ask about this view…";
  if (!opts.canRun) return "Ask about the data or the code…";
  if (!opts.canEdit) return "Ask about the data, the code, or to run a node…";
  return opts.hasNodes ? "Ask for a node, a fix, a chart, an analysis…" : "Describe what you want to build…";
}

/** The project's chat this browser had open last, kept per project. */
export function chatKey(apiBase: string): string {
  return `exuvia-chat:${apiBase}`;
}
