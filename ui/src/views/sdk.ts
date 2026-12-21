/**
 * `import { useTable, useQuery, useParams } from "exuvia"` — the API a view's
 * code uses, inside its iframe. Every call is a message to the host page
 * (see protocol.ts); the host answers only for nodes in the view's `reads`
 * and documents in its `docs`, and does only the actions in its `actions`.
 */
import { createElement, useCallback, useEffect, useRef, useState, useSyncExternalStore, type CSSProperties, type ReactNode } from "react";
import { DataType, tableFromIPC, type Table } from "apache-arrow";
import { decimal, integer } from "../numbers";
import {
  NO_ACTIONS,
  openTarget,
  type DocText,
  type DownloadFormat,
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
  type ViewBundle,
  type ViewSession,
} from "./protocol";

export type {
  DocText,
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
  Table,
  ViewSession,
};

type Call = <M extends Method>(method: M, args: RequestArgs[M]) => Promise<ResultOf[M]>;

interface State {
  view: { name: string; title: string; reads: string[]; docs: string[]; actions: string[] };
  params: ParamsState;
  dark: boolean;
  /** Per read node, bumped when its output is replaced. */
  versions: Record<string, number>;
  /** Read nodes being re-run (a live node refreshing as the view opened, or any run). */
  refreshing: string[];
  /** Tracked `run()` requests by requestId. */
  runs: Record<string, RunRequest>;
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
};

let call: Call = () => Promise.reject(new Error("The view runtime is not connected."));
let state: State = {
  view: { name: "", title: "", reads: [], docs: [], actions: [] },
  params: { params: {}, specs: [] },
  dark: false,
  versions: {},
  refreshing: [],
  runs: {},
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
      view: { name: view.name, title: view.title, reads: view.reads, docs: view.docs ?? [], actions: view.actions ?? [] },
      params,
      dark,
      refreshing,
      runs: {},
      session,
    });
  },
  session(session: ViewSession) {
    set({ session });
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
  theme(dark: boolean) {
    set({ dark });
  },
};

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
 * Run read nodes for the parameters the view shows, once the person says
 * yes in the page's dialog: `nodes` (each one the view reads), or with
 * none, those that are missing or stale. Pass `{ refresh: true }` to re-run
 * the declared target(s) and their required upstream sources even when
 * cached outputs are fresh.
 *
 * Resolves with `{ outcome, started, requestId, params }`: `outcome` is
 * `"started"`, `"declined"`, `"already_fresh"`, or `"already_running"`;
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

/** The view's name, title, reads, docs and actions. */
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
