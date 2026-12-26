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

export type Item =
  | { kind: "user"; text: string }
  | { kind: "ai"; text: string }
  | { kind: "tool"; id: string; name: string; input?: Record<string, unknown>; ok?: boolean; summary?: string; node?: string; shown?: Shown }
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
  | { type: "tool_result"; id: string; name: string; ok: boolean; summary?: string; node?: string; shown?: Shown }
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
        const result = { ok: e.ok, summary: e.summary, node: e.node, shown: e.shown };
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

/** A run of the agent's steps, one after the other, drawn as one list; what a step showed stands on its own. */
export type Block = Exclude<Item, Step> | { kind: "tools"; tools: Step[] } | { kind: "shown"; shown: Shown };

export function blocks(items: Item[]): Block[] {
  const out: Block[] = [];
  for (const it of items) {
    const last = out[out.length - 1];
    if (it.kind !== "tool") out.push(it);
    else if (it.shown) out.push({ kind: "shown", shown: it.shown });
    else if (last?.kind === "tools") last.tools.push(it);
    else out.push({ kind: "tools", tools: [it] });
  }
  return out;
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

/** The project's chat this browser had open last, kept per project. */
export function chatKey(apiBase: string): string {
  return `exuvia-chat:${apiBase}`;
}
