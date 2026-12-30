/**
 * `import { useTable, useQuery, useParams } from "exuvia"` — the API a view's
 * code uses, inside its iframe. Every call is a message to the host page
 * (see protocol.ts); the host answers only for nodes in the view's `reads`
 * and documents in its `docs`, and does only the actions in its `actions`.
 */
import { createElement, useCallback, useEffect, useId, useRef, useState, useSyncExternalStore, type CSSProperties, type ReactNode } from "react";
import { DataType, tableFromIPC, type Table } from "apache-arrow";
import { decimal, integer } from "../numbers";
import {
  AGENT_CONTEXT_CHARS,
  NO_ACTIONS,
  openTarget,
  type AgentContext,
  type AgentFigure,
  type AgentMessage,
  type AgentNews,
  type AgentPart,
  type ActionOutcome,
  type ActionResult,
  type ConnectOutcome,
  type ConnectResult,
  type DocText,
  type DocumentLocation,
  type DocumentRenderer,
  type DownloadFormat,
  type ExternalLinkRef,
  type ExternalLinkResult,
  type Method,
  type OpenTo,
  type ParamSpec,
  type Params,
  type ParamsState,
  type RequestArgs,
  type ResultOf,
  type RunNodeProgress,
  type RunNodeStatus,
  type RunOptions,
  type RunOutcome,
  type RunProgress,
  type RunRequest,
  type RunRequestOptions,
  type RunRequestStatus,
  type RunResult,
  type SearchHit,
  type SearchOptions,
  type SearchResult,
  type SourceFileAttachmentMeta,
  type SourceFileMeta,
  type SourceFilePreview,
  type SourceFilePreviewResponse,
  type SourceFileRef,
  type ViewBundle,
  type ViewIntegration,
  type ViewSession,
} from "./protocol";
import { createDocumentViewer, registerDocumentRenderer, resolveFileId } from "./DocumentViewer";

import { createUseEditable, type Editable, type EditableOptions, type EditableRow, type RowRef } from "./editable";
import { createEditableTable, type EditableTableProps } from "./EditableTable";
import { createAgentAnswer, type DrawChart } from "./AgentAnswer";
import type { RowOutcome } from "./protocol";

export { registerDocumentRenderer };

export type {
  AgentContext,
  AgentFigure,
  AgentMessage,
  AgentPart,
  ActionOutcome,
  ActionResult,
  ConnectOutcome,
  ConnectResult,
  DocText,
  Editable,
  EditableOptions,
  EditableRow,
  EditableTableProps,
  RowOutcome,
  RowRef,
  SearchHit,
  SearchOptions,
  SearchResult,
  DocumentLocation,
  DocumentRenderer,
  ExternalLinkRef,
  ExternalLinkResult,
  OpenTo,
  RunNodeProgress,
  RunNodeStatus,
  RunOptions,
  RunOutcome,
  RunProgress,
  RunRequest,
  RunRequestOptions,
  RunRequestStatus,
  RunResult,
  SourceFileAttachmentMeta,
  SourceFileMeta,
  SourceFilePreview,
  SourceFilePreviewResponse,
  SourceFileRef,
  Table,
  ViewIntegration,
  ViewSession,
};

type Call = <M extends Method>(method: M, args: RequestArgs[M]) => Promise<ResultOf[M]>;

interface State {
  view: { name: string; title: string; reads: string[]; edits: string[]; docs: string[]; actions: string[] };
  params: ParamsState;
  dark: boolean;
  /** Per read node, bumped when its output is replaced. */
  versions: Record<string, number>;
  /** Per editable table, bumped when somebody changed it or its edits were applied. */
  tables: Record<string, number>;
  /** Bumped when an OAuth integration connect succeeds so `useIntegrations()` reloads. */
  integrationsVersion: number;
  /** Read nodes being re-run (a live node refreshing as the view opened, or any run). */
  refreshing: string[];
  /** Tracked `run()` requests by requestId. */
  runs: Record<string, RunRequest>;
  /** The view's chat with the agent (`useAgent`); `step`: what the agent is doing. */
  agent: { messages: AgentMessage[]; busy: boolean; step: string | null };
  session: ViewSession;
}

/** Until the page says otherwise: nobody, who may do nothing. */
const NO_SESSION: ViewSession = {
  user: null,
  role: "viewer",
  link: false,
  project: { id: null, name: "" },
  hub: false,
  surface: "workbench",
  address: "",
  actions: NO_ACTIONS,
  chatRequest: null,
};

/** What each `useAgentContext` on the page says, in the order they were mounted. */
const contexts = new Map<string, AgentContext>();
let tell: (context: AgentContext | null) => void = () => {};
let telling = false;

/** Tell the page once, however many components changed theirs together. */
function tellContext(): void {
  if (telling) return;
  telling = true;
  queueMicrotask(() => {
    telling = false;
    const all: AgentContext = Object.assign({}, ...contexts.values());
    const size = JSON.stringify(all).length;
    if (size > AGENT_CONTEXT_CHARS) {
      console.warn(`useAgentContext: ${size} characters is too much to tell the agent (${AGENT_CONTEXT_CHARS} at most), so it is told nothing. Say what is chosen, not the data.`);
      tell(null);
    } else tell(size > 2 ? all : null);
  });
}

const NO_CHAT: State["agent"] = { messages: [], busy: false, step: null };
let turns = 0;
/** Who waits for the answer to a message, by its turn. */
const answers = new Map<number, (m: AgentMessage) => void>();
let drawChart: DrawChart = () => Promise.reject(new Error("The view runtime is not connected."));

let call: Call = () => Promise.reject(new Error("The view runtime is not connected."));
let state: State = {
  view: { name: "", title: "", reads: [], edits: [], docs: [], actions: [] },
  params: { params: {}, specs: [] },
  dark: false,
  versions: {},
  tables: {},
  integrationsVersion: 0,
  refreshing: [],
  runs: {},
  agent: NO_CHAT,
  session: NO_SESSION,
};
const listeners = new Set<() => void>();
const changeListeners = new Set<(nodes: string[]) => void>();
const runListeners = new Set<(run: RunRequest) => void>();

function set(next: Partial<State>): void {
  state = { ...state, ...next };
  listeners.forEach((l) => l());
}

function subscribe(l: () => void): () => void {
  listeners.add(l);
  return () => listeners.delete(l);
}

/** Wiring for runtime.tsx: not part of the API views use. */
export const internal = {
  connect(fn: Call, view: ViewBundle, params: ParamsState, dark: boolean, refreshing: string[] = [], session: ViewSession = NO_SESSION) {
    call = fn;
    set({
      view: { name: view.name, title: view.title, reads: view.reads, edits: view.edits ?? [], docs: view.docs ?? [], actions: view.actions ?? [] },
      params,
      dark,
      integrationsVersion: 0,
      refreshing,
      runs: {},
      agent: NO_CHAT,
      session,
    });
  },
  /** How a chart in the agent's answer is drawn: the runtime's `vega-embed`. */
  draws(fn: DrawChart) {
    drawChart = fn;
  },
  /** What the page says of the answer to message `turn`. */
  agentNews(turn: number, news: AgentNews) {
    const id = `a${turn}`;
    const was = state.agent.messages.find((m) => m.id === id);
    if (!was || was.status !== "working") return;
    const now = heard(was, news);
    const ended = news.type === "end";
    set({
      agent: {
        messages: state.agent.messages.map((m) => (m.id === id ? now : m)),
        busy: !ended,
        step: news.type === "step" ? news.text : null,
      },
    });
    if (ended) {
      answers.get(turn)?.(now);
      answers.delete(turn);
    }
  },
  session(session: ViewSession) {
    set({ session });
  },
  /** Where what the view tells the agent goes, and what one component says (null: nothing any more). */
  onContext(fn: (context: AgentContext | null) => void) {
    tell = fn;
  },
  context(id: string, said: AgentContext | null) {
    if (said) contexts.set(id, said);
    else contexts.delete(id);
    tellContext();
  },
  refreshing(nodes: string[]) {
    set({ refreshing: nodes });
  },
  runUpdate(run: RunRequest) {
    set({ runs: { ...state.runs, [run.id]: run } });
    runListeners.forEach((l) => l(run));
  },
  changed(nodes: string[], params: ParamsState) {
    const versions = { ...state.versions };
    nodes.forEach((n) => (versions[n] = (versions[n] ?? 0) + 1));
    set({ versions, params });
    changeListeners.forEach((l) => l(nodes));
  },
  tablesChanged(tables: string[]) {
    set({ tables: { ...state.tables, ...Object.fromEntries(tables.map((t) => [t, (state.tables[t] ?? 0) + 1])) } });
  },
  theme(dark: boolean) {
    set({ dark });
  },
};

/** An answer with one more thing in it. Words that follow a step or a figure begin a paragraph of their own. */
function heard(m: AgentMessage, news: AgentNews): AgentMessage {
  switch (news.type) {
    case "text": {
      const last = m.parts[m.parts.length - 1];
      const parts: AgentPart[] =
        last?.type === "text" ? [...m.parts.slice(0, -1), { type: "text", text: last.text + news.text }] : [...m.parts, { type: "text", text: news.text }];
      return { ...m, parts, text: wordsOf(parts) };
    }
    case "figure":
      return { ...m, parts: [...m.parts, { type: "figure", figure: news.figure }] };
    case "end":
      return { ...m, parts: m.parts.filter((p) => p.type !== "text" || p.text.trim()), status: news.status, error: news.error };
    case "step":
      return news.text && m.parts[m.parts.length - 1]?.type === "text" && m.text ? { ...m, parts: [...m.parts, { type: "text", text: "" }] } : m;
  }
}

const wordsOf = (parts: AgentPart[]) => parts.flatMap((p) => (p.type === "text" ? [p.text.trim()] : [])).filter(Boolean).join("\n\n");

// -- plain calls ------------------------------------------------------------------

/** The node an output name belongs to: `fit` for `fit.coefs` (one output of a node with several). */
const nodeOf = (name: string) => name.split(".")[0];

/** The current output of a node the view reads, as an Arrow table
 * (`table("fit.coefs")` for one output of a node with several). */
export async function table(node: string): Promise<Table> {
  return tableFromIPC(new Uint8Array(await call("table", { node })));
}

/** The current output of a node whose output is JSON (`json("fit.metrics")` for one of several). */
export async function json<T = unknown>(node: string): Promise<T> {
  return (await call("json", { node })) as T;
}

/** DuckDB SQL over the outputs of the nodes the view reads (each is a table
 * named after its node; `<node>__runs` has every parameter set it ran with; a node
 * with several outputs is a schema: `<node>.<part>` and `<node>.<part>__runs`). */
export async function query(sql: string): Promise<Table> {
  return tableFromIPC(new Uint8Array(await call("query", { sql })));
}

/** Search a read node that declares `search=...` (BM25, quoted phrases, pre-ranking filters). */
export async function search<T = Record<string, unknown>>(node: string, opts: SearchOptions): Promise<SearchResult<T>> {
  return (await call("search", { node, ...opts })) as SearchResult<T>;
}

/** Save data as a file: a read node's whole output (`download("prices", "xlsx")`,
 * `"fit.coefs"` for one output of a node with several) or a query's whole result
 * (`download({ sql: "select …" }, "csv")`), for the parameters the view shows.
 * `format` is csv (the default), xlsx, parquet or json; `filename` leaves out the extension. */
export async function download(source: string | { sql: string }, format: DownloadFormat = "csv", filename?: string): Promise<void> {
  const what = typeof source === "string" ? { node: source } : { sql: source.sql };
  await call("download", { ...what, format, ...(filename ? { filename } : {}) });
}

/** A project document's Markdown (`doc("backtest")`), for one the view lists in `docs` in its view.json. */
export function doc(name: string): Promise<DocText> {
  return call("doc", { name });
}

/**
 * Open a project document, a node or another view, as a `[[doc:…]]` link in
 * a document does: `open("doc:backtest")`, `open({node: "risk_model"})`.
 * The page does it (the view's frame cannot leave itself); in a view shown
 * as an app, it opens the workbench there. Rejects when there is no such thing.
 */
export async function open(to: OpenTo): Promise<void> {
  await call("open", openTarget(to));
}

/**
 * A link out of the view: `<Link to="doc:backtest">how this is computed</Link>`,
 * also `node:<name>` and `view:<name>`. Shows the name when it has no children.
 * A plain `<a href>` can't do this: the view's sandbox may not navigate the page.
 */
export function Link(props: { to: OpenTo; children?: ReactNode; title?: string; className?: string; style?: CSSProperties }) {
  const { kind, target } = openTarget(props.to);
  const what = kind === "doc" ? "document" : kind;
  return createElement(
    "a",
    {
      href: `#${kind}/${encodeURIComponent(target)}`,
      className: props.className ? `exv-link ${props.className}` : "exv-link",
      style: props.style,
      title: props.title ?? `Open the ${what} ${target}`,
      onClick: (e: { preventDefault(): void }) => {
        e.preventDefault();
        void open({ [kind]: target } as OpenTo);
      },
    },
    props.children ?? target,
  );
}

/**
 * Who is looking at the view and where: the person signed in (`user`, null
 * for nobody), their `role` (viewer, editor or owner), whether a share link
 * let them in, the `project`, whether it is on a `hub`, the `surface` the
 * view is shown on (workbench, app, canvas or timeline), its `address` as
 * an app, and which `actions` would be done here now. Never an email.
 */
export function session(): ViewSession {
  return state.session;
}

/**
 * Copy this view's address as an app, with the parameters it shows, to the
 * clipboard; resolves with the address. Needs `"copyLink"` in `actions` in
 * the view.json, and a click: call it from an event handler.
 */
export function copyLink(): Promise<string> {
  return call("copyLink", {});
}

/**
 * Open the project's Share dialog, where the person picks who can open it.
 * The view shares nothing itself. Needs `"share"` in `actions` in the
 * view.json and a click; on a hub, for someone signed in
 * (`session().actions.share` says whether it would open here).
 */
export async function share(): Promise<void> {
  await call("share", {});
}

/**
 * Run read nodes for the parameters the view shows, at once: `nodes` (each
 * one the view reads), or with none, those that are missing or stale. Pass `{ refresh: true }` to re-run
 * the declared target(s) and their required upstream sources even when
 * cached outputs are fresh.
 *
 * Resolves with `{ outcome, started, requestId, params }`: `outcome` is
 * `"started"`, `"already_fresh"`, `"already_running"` (also for the same
 * request made again before it ends), or `"declined"` (only on a project
 * that asks before each run);
 * `started` is kept for compatibility; `requestId` is non-null when work
 * started and can be followed with `useRun(requestId)`, `runStatus(requestId)`,
 * `onRun(fn)`, or `waitForRun(requestId)`. Needs `"run"` in `actions` in
 * view.json, a click, and an editor (`session().actions.run`).
 */
export async function run(nodes?: string[], options?: RunOptions): Promise<RunResult>;
export async function run(options: RunRequestOptions): Promise<RunResult>;
export async function run(nodesOrOptions?: string[] | RunRequestOptions, options?: RunOptions): Promise<RunResult> {
  const args: RequestArgs["run"] = {};
  if (Array.isArray(nodesOrOptions)) {
    args.nodes = nodesOrOptions;
    if (options?.refresh) args.refresh = true;
  } else if (nodesOrOptions && typeof nodesOrOptions === "object") {
    if (nodesOrOptions.nodes !== undefined) args.nodes = nodesOrOptions.nodes;
    if (nodesOrOptions.refresh) args.refresh = true;
  } else if (options?.refresh) {
    args.refresh = true;
  }
  return call("run", args);
}

/** Current status and progress of a `run()` request by its `requestId`, or null if unknown. */
export function runStatus(requestId: string): RunRequest | null {
  return state.runs[requestId] ?? null;
}

/** Called whenever a tracked `run()` request changes status or progress. Returns an unsubscribe function. */
export function onRun(fn: (run: RunRequest) => void): () => void {
  runListeners.add(fn);
  return () => runListeners.delete(fn);
}

/** Resolves with the terminal `RunRequest` (`succeeded`, `failed`, or `cancelled`) for `requestId`. */
export function waitForRun(requestId: string): Promise<RunRequest> {
  const cur = state.runs[requestId];
  if (!cur) return Promise.reject(new Error(`Unknown run request ${requestId}.`));
  if (cur.status === "succeeded" || cur.status === "failed" || cur.status === "cancelled") {
    return Promise.resolve(cur);
  }
  return new Promise((resolve) => {
    const stop = onRun((r) => {
      if (r.id !== requestId) return;
      if (r.status === "succeeded" || r.status === "failed" || r.status === "cancelled") {
        stop();
        resolve(r);
      }
    });
  });
}

/**
 * Ask the agent about the view, in a chat of the view's own: it answers for
 * the parameters the view shows and what `useAgentContext` says, and
 * remembers what was asked here before (until `resetAgent()`). Resolves with
 * the whole answer; `useAgent()` has it as it comes. One that fails or can't
 * be asked is a message too, with `status` "failed" and why in `error`.
 *
 * It only reads, whoever is looking: it can change nothing and run nothing.
 * Needs `"ask"` in `actions` in the view.json, a click (or Enter in a form),
 * and someone who may chat with the project's agent (`session().actions.ask`).
 */
export async function ask(text: string): Promise<AgentMessage> {
  if (state.agent.busy) throw new Error("The agent is still answering: wait for it, or call stop().");
  const words = String(text ?? "").trim();
  if (!words) throw new TypeError("ask(text) needs something to ask.");
  const turn = ++turns;
  const mine: AgentMessage = { id: `u${turn}`, role: "user", text: words, parts: [{ type: "text", text: words }], status: "done", error: null };
  const theirs: AgentMessage = { id: `a${turn}`, role: "agent", text: "", parts: [], status: "working", error: null };
  set({ agent: { messages: [...state.agent.messages, mine, theirs], busy: true, step: null } });
  const answer = new Promise<AgentMessage>((resolve) => answers.set(turn, resolve));
  call("ask", { text: words, turn }).catch((e: unknown) =>
    internal.agentNews(turn, { type: "end", status: "failed", error: e instanceof Error ? e.message : String(e) }),
  );
  return answer;
}

/** Stop the answer the agent is writing: it keeps what came so far, with `status` "stopped". */
export async function stopAgent(): Promise<void> {
  if (state.agent.busy) await call("askStop", {});
}

/** Forget the view's chat and begin a new one. */
export async function resetAgent(): Promise<void> {
  const left = [...answers.keys()];
  await call("askReset", {});
  for (const turn of left) internal.agentNews(turn, { type: "end", status: "stopped", error: null });
  set({ agent: NO_CHAT });
}

/** The run parameters the view is showing, and the declared ones. */
export function getParams(): ParamsState {
  return state.params;
}

/** Show the outputs for other parameter values (`{as_of: "2026-03-02"}`).
 * This never runs anything: outputs that do not exist for those values
 * are reported as missing. */
export function setParams(params: Params): Promise<ParamsState> {
  return call("setParams", { params });
}

/** Called with the nodes whose output was replaced (a run finished, or the
 * parameters changed). Returns an unsubscribe function. */
export function onChange(fn: (nodes: string[]) => void): () => void {
  changeListeners.add(fn);
  return () => changeListeners.delete(fn);
}

/** A date or timestamp from Arrow (milliseconds since 1970) as the string a person would write. */
function when(ms: unknown, kind: "date" | "naive" | "utc"): unknown {
  if (typeof ms !== "number" || !Number.isFinite(ms)) return ms;
  const iso = new Date(ms).toISOString(); // 2024-09-25T13:05:07.123Z
  // A date is its day; a timestamp without a time zone is a wall-clock time, so no "Z".
  return kind === "date" ? iso.slice(0, 10) : kind === "naive" ? iso.slice(0, -1) : iso;
}

/** The DuckDB type of each column, from the `exuvia` metadata the server's Arrow stream carries. */
function duckTypes(t: Table): (string | undefined)[] {
  try {
    const columns = JSON.parse(t.schema.metadata.get("exuvia") ?? "{}").columns as { name: string; type: string }[] | undefined;
    if (Array.isArray(columns) && columns.length === t.schema.fields.length && columns.every((c, i) => c?.name === t.schema.fields[i].name)) {
      return columns.map((c) => c.type);
    }
  } catch {
    // no metadata, or not ours: Arrow's types alone
  }
  return [];
}

/**
 * Arrow rows as plain objects. A number that is wider than a JS number in
 * Arrow (a 64-bit integer, a 128-bit HUGEINT such as a SUM over a BIGINT
 * column, a DECIMAL) is a number when it is one exactly (an integer within
 * ±2^53, a decimal a double gives back), else a string of its digits
 * (`"18446744073709551615"`, `"12345678901234567890.12"`); a date column
 * gives `"YYYY-MM-DD"` strings, a timestamp ISO strings
 * (`"2024-09-25T13:05:07.123"`, with a `Z` when the column has a time zone).
 * Both sort as strings and are what Vega-Lite's `"temporal"` reads.
 */
export function rows<T = Record<string, unknown>>(t: Table | null | undefined): T[] {
  if (!t) return [];
  const times: [string, "date" | "naive" | "utc"][] = [];
  const decimals: [string, number, boolean][] = [];
  const types = duckTypes(t);
  t.schema.fields.forEach((f, i) => {
    if (DataType.isDate(f.type)) times.push([f.name, "date"]);
    else if (DataType.isTimestamp(f.type)) times.push([f.name, (f.type as { timezone?: string | null }).timezone ? "utc" : "naive"]);
    // DuckDB sends a UHUGEINT as a signed 128-bit decimal: read it unsigned.
    else if (DataType.isDecimal(f.type)) decimals.push([f.name, f.type.scale, types[i] === "UHUGEINT"]);
  });
  const out: T[] = [];
  for (const row of t) {
    const o = (row as unknown as { toJSON(): Record<string, unknown> }).toJSON();
    for (const k in o) {
      const v = o[k];
      if (typeof v === "bigint") o[k] = integer(v);
    }
    for (const [k, scale, unsigned] of decimals) o[k] = decimal(o[k], scale, unsigned);
    for (const [k, kind] of times) o[k] = when(o[k], kind);
    out.push(o as T);
  }
  return out;
}

// -- hooks ------------------------------------------------------------------------

export interface Loaded<T> {
  data: T | undefined;
  error: string | null;
  loading: boolean;
}

/** Load `fetcher()` whenever `key` changes; keep the last data while reloading. */
function useLoad<T>(key: string, fetcher: () => Promise<T>): Loaded<T> {
  const [out, setOut] = useState<Loaded<T>>({ data: undefined, error: null, loading: true });
  const latest = useRef(fetcher);
  latest.current = fetcher;
  useEffect(() => {
    let live = true;
    setOut((o) => ({ ...o, loading: true }));
    latest.current().then(
      (data) => live && setOut({ data, error: null, loading: false }),
      (e: unknown) => live && setOut((o) => ({ data: o.data, error: e instanceof Error ? e.message : String(e), loading: false })),
    );
    return () => {
      live = false;
    };
  }, [key]);
  return out;
}

function useStore(): State {
  return useSyncExternalStore(subscribe, () => state);
}

/** A node's current table (`"fit.coefs"`: one output of a node with several); reloads when the node's output is replaced. */
export function useTable(node: string): Loaded<Table> {
  const s = useStore();
  return useLoad(`${node}|${s.versions[nodeOf(node)] ?? 0}`, () => table(node));
}

/** A node's current JSON output (`"fit.metrics"`: one of several); reloads when it is replaced. */
export function useJson<T = unknown>(node: string): Loaded<T> {
  const s = useStore();
  return useLoad(`${node}|${s.versions[nodeOf(node)] ?? 0}`, () => json<T>(node));
}

/** A query over the view's reads; reloads when the SQL or any read output changes. */
export function useQuery(sql: string): Loaded<Table> {
  const s = useStore();
  const v = s.view.reads.map((n) => s.versions[n] ?? 0).join(",");
  return useLoad(`${sql}|${v}`, () => query(sql));
}

/** Full-text search over a read node declaring `search=...`; reloads when query, options, or the node's output change. */
export function useSearch<T = Record<string, unknown>>(node: string, opts: SearchOptions): Loaded<SearchResult<T>> {
  const s = useStore();
  const key = JSON.stringify([node, opts.q, opts.filters ?? null, Boolean(opts.phrase), opts.limit ?? 20, opts.snippets ?? true]);
  return useLoad(`${key}|${s.versions[nodeOf(node)] ?? 0}`, () => search<T>(node, opts));
}

/** A project document's Markdown, `{name, title, text}`, for one listed in `docs` in the view.json; read when the view opens. */
export function useDoc(name: string): Loaded<DocText> {
  return useLoad(`doc|${name}`, () => doc(name));
}

/** `[values, setParams, declared]` for the run parameters the view shows. */
export function useParams(): [Params, (p: Params) => Promise<ParamsState>, ParamSpec[]] {
  const s = useStore();
  const update = useCallback((p: Params) => setParams(p), []);
  return [s.params.params, update, s.params.specs];
}

/** Who is looking at the view and where, and the actions it may ask for here (see `session`); updates when that changes. */
export function useSession(): ViewSession {
  return useStore().session;
}

/** What is chosen or shown in the view right now, for the agent: `useAgentContext({ region, selected })`. The
 * page passes it on with a question someone asks about the view, and with nothing else; without it the agent
 * knows only the view and its run parameters. JSON values, a few choices rather than data; several components
 * may each say theirs. */
export function useAgentContext(context: AgentContext | null): void {
  const id = useId();
  const said = JSON.stringify(context, (_, v: unknown) => (typeof v === "bigint" ? String(v) : v)) ?? "null";
  useEffect(() => {
    internal.context(id, JSON.parse(said) as AgentContext | null);
    return () => internal.context(id, null);
  }, [id, said]);
}

/** The view's own chat with the agent, for it to draw as it likes. */
export interface Agent {
  /** Whether this person can ask here now: the view declares `"ask"`, they may chat, and there is a model. */
  available: boolean;
  /** What was asked and answered, oldest first; the last one grows while the agent answers. */
  messages: AgentMessage[];
  /** The agent is answering. */
  busy: boolean;
  /** What it is doing ("querying the data"); null while it thinks or writes. */
  step: string | null;
  ask: (text: string) => Promise<AgentMessage>;
  stop: () => Promise<void>;
  reset: () => Promise<void>;
  /**
   * For someone the project's owner has not let chat: opens the page's own dialog, where they can ask the owner for it.
   * Call it from a click. Null when there is nothing to ask for (they can chat, asked already, or can't ask).
   */
  request: (() => Promise<void>) | null;
  /** They asked the owner, who has not answered. */
  requested: boolean;
}

const requestChat = async (): Promise<void> => void (await call("askRequest", {}));

/**
 * A chat with the project's agent that is part of the view: `const chat =
 * useAgent()`, then `chat.ask("Why did costs rise?")` from a click and
 * `chat.messages` drawn your way (`<AgentAnswer message={m} />` draws one:
 * its Markdown, charts and tables). See `ask` for what it can do and who for.
 */
export function useAgent(): Agent {
  const s = useStore();
  const { actions, chatRequest } = s.session;
  return {
    available: actions.ask, ...s.agent, ask, stop: stopAgent, reset: resetAgent,
    request: chatRequest === "open" ? requestChat : null, requested: chatRequest === "sent",
  };
}

/** The view's name, title, reads, edits, docs and actions. */
export function useView(): State["view"] {
  return useStore().view;
}

/** Whether newer data is on its way: true while a node the view reads is
 * being re-run (a live node refreshing because the view was opened, or any
 * other run), or only for `node` when given. The view keeps showing what it
 * has; the hooks reload when the new output lands. */
export function useRefreshing(node?: string): boolean {
  const s = useStore();
  return node === undefined ? s.refreshing.length > 0 : s.refreshing.includes(nodeOf(node));
}

/**
 * Live status and progress of a `run()` request by its `requestId` (null when
 * `requestId` is null/undefined or unknown). Bound to the parameters submitted
 * when `run()` was called, so switching parameters mid-run never misattributes
 * completion.
 */
export function useRun(requestId: string | null | undefined): RunRequest | null {
  const s = useStore();
  return requestId ? (s.runs[requestId] ?? null) : null;
}

/** True when the exuvia page is in dark mode (the CSS variables follow it too). */
export function useDark(): boolean {
  return useStore().dark;
}

/**
 * Ask the host to open an approved external HTTPS citation in a new tab after
 * showing the destination in trusted UI (#738). Prefer passing `{node, column, url}`
 * referencing a URL field in a declared read output. Needs `"openExternal"` in
 * `actions` in `view.json` and a deliberate user click.
 */
export function openExternal(ref: ExternalLinkRef): Promise<ExternalLinkResult> {
  return call("openExternal", ref);
}

/**
 * Safe metadata of hub OAuth integrations installed on this hub (no tokens or emails).
 * Needs `"connect"` in `actions` in `view.json`; returns `[]` for viewers or standalone servers.
 */
export function integrations(): Promise<ViewIntegration[]> {
  return call("integrations", {});
}

/**
 * Ask the host to open an OAuth 2.0 integration connect/reconnect sign-in popup
 * after trusted host confirmation. Needs `"connect"` in `actions` in `view.json`
 * and a deliberate user click.
 */
export async function connect(id: string): Promise<ConnectResult> {
  const clean = id.trim();
  if (!clean) throw new TypeError("connect(id) requires a non-empty integration id.");
  const res = await call("connect", { id: clean });
  if (res.outcome === "connected") {
    set({ integrationsVersion: state.integrationsVersion + 1 });
  }
  return res;
}

/** Hub OAuth integrations installed on this hub; reloads after `connect()` succeeds. */
export function useIntegrations(): Loaded<ViewIntegration[]> {
  const s = useStore();
  return useLoad(`integrations|${s.integrationsVersion}|${s.session.actions.connect ? 1 : 0}`, () => integrations());
}

/**
 * Run a declared project action (`actions/<name>.py`) after trusted host
 * confirmation. Needs `"action:<name>"` in `actions` in `view.json`, a
 * deliberate user click, and edit access (plus an interactive browser session
 * when the action is `human_only=True`).
 */
export async function action<T = unknown>(
  name: string,
  args?: Record<string, unknown>,
): Promise<ActionResult<T>> {
  const clean = name.trim();
  if (!clean) throw new TypeError("action(name, args) requires a non-empty action name.");
  return (await call("action", { name: clean, args: args ?? {} })) as ActionResult<T>;
}

/**
 * An approved external HTTPS citation link (`<ExternalLink source={{ node: "articles", column: "url", url }}>Read source</ExternalLink>`).
 * Shows the destination in trusted host UI on click and opens with `noopener,noreferrer`.
 */
export function ExternalLink(props: {
  source: ExternalLinkRef;
  children?: ReactNode;
  title?: string;
  className?: string;
  style?: CSSProperties;
  onError?: (err: Error) => void;
}) {
  const [err, setErr] = useState<string | null>(null);
  return createElement(
    "span",
    null,
    createElement(
      "a",
      {
        href: "#external",
        className: props.className ? `exv-link ${props.className}` : "exv-link",
        style: props.style,
        title: props.title ?? `Open external citation: ${props.source.url}`,
        onClick: (e: { preventDefault(): void }) => {
          e.preventDefault();
          setErr(null);
          void openExternal(props.source).catch((error: unknown) => {
            const msg = error instanceof Error ? error.message : String(error);
            setErr(msg);
            props.onError?.(error instanceof Error ? error : new Error(msg));
          });
        },
      },
      props.children ?? props.source.url,
    ),
    err ? createElement("span", { role: "alert", style: { marginLeft: 6, color: "var(--failed)", fontSize: 12 } }, err) : null,
  );
}

/**
 * An editable table, to show and change your own way: `const notes =
 * useEditable("theme_notes")`, then `notes.rows` and
 * `notes.save(row, { status: "reviewed" })`. The table is named in `edits` in
 * the view.json; rows are saved as the person looking, who has to have
 * clicked or typed in the view, by the page and only if `notes.canEdit`.
 * Each save says what became of it (`ok`, `errors`, `conflict`).
 */
export const useEditable = createUseEditable({
  call: (method, args) => call(method, args),
  useVersion: (table) => useStore().tables[table] ?? 0,
});

/** The ready-made editor of an editable table: `<EditableTable table="theme_notes" />`. */
export const EditableTable = createEditableTable(useEditable);

/** An answer of the agent's (`useAgent`) in the view's own colours: its Markdown, charts and tables. `<AgentAnswer message={m} />` */
export const AgentAnswer = createAgentAnswer({ draw: (el, spec) => drawChart(el, spec), useDark });

/** Metadata for a versioned source file produced by a declared read node (#737). */
export function fileMeta(file: SourceFileRef): Promise<SourceFileMeta> {
  const id = resolveFileId(file);
  if (!id) return Promise.reject(new Error("Missing source file reference."));
  return call("fileMeta", { id });
}

/** Safe structured preview for a versioned source file or nested email attachment (#737). */
export function filePreview(file: SourceFileRef, attachment?: string): Promise<SourceFilePreviewResponse> {
  const id = resolveFileId(file);
  if (!id) return Promise.reject(new Error("Missing source file reference."));
  return call("filePreview", attachment ? { id, attachment } : { id });
}

/** Authorized raw bytes for a versioned source file or nested attachment (#737). */
export function fileBytes(file: SourceFileRef, attachment?: string): Promise<{ bytes: ArrayBuffer; media_type: string }> {
  const id = resolveFileId(file);
  if (!id) return Promise.reject(new Error("Missing source file reference."));
  return call("fileBytes", attachment ? { id, attachment } : { id });
}

/** Trigger an authorized download of the exact original bytes and filename via the host (#737). */
export async function fileDownload(file: SourceFileRef, attachment?: string): Promise<void> {
  const id = resolveFileId(file);
  if (!id) throw new Error("Missing source file reference.");
  await call("fileDownload", attachment ? { id, attachment } : { id });
}

/** Load metadata for a versioned source file (`exf_...` or `SourceFile` ref). */
export function useFile(file: SourceFileRef | null | undefined): Loaded<SourceFileMeta> {
  const id = resolveFileId(file);
  return useLoad(`file|${id ?? ""}`, () => (id ? fileMeta(id) : Promise.reject(new Error("No file selected"))));
}

/**
 * Common extensible React viewer for versioned source files of any type (#737):
 * `<DocumentViewer file={source} location={{ page: 3, highlight: "finding 42" }} />`.
 * Selects a custom renderer registered via `registerDocumentRenderer` first, then
 * built-in renderers (PDF, Word, Excel/CSV, PowerPoint, EML/MSG with nested attachments,
 * images with zoom/pan, Markdown/plain text/JSON), falling back to metadata and an
 * authorized original download for unknown formats or failed previews.
 */
export const DocumentViewer = createDocumentViewer({
  preview: (id, attachment) => filePreview(id, attachment),
  bytes: (id, attachment) => fileBytes(id, attachment),
  download: (id, attachment) => fileDownload(id, attachment),
});
