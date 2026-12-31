/**
 * Lightweight standalone `exuvia` edge SDK shim for statically published views.
 *
 * Pre-bundled views alias `"exuvia"` to this module instead of the ~1.5 MB
 * iframe runtime + Sucrase + Vega + apache-arrow bundle. Only React is
 * imported here; Arrow decoding, DuckDB-WASM, and origin query fallback are
 * registered optionally by the entry script only when a view needs them.
 */
import {
  createElement,
  useCallback,
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type CSSProperties,
  type ReactNode,
} from "react";

// -- Public types matching ui/src/views/sdk.ts & protocol.ts ------------------

export type Params = Record<string, unknown>;

export interface ParamSpec {
  name: string;
  type: string;
  default: unknown;
  description: string;
  value?: unknown;
  values?: unknown[];
}

export interface ParamsState {
  params: Params;
  specs: ParamSpec[];
}

export interface DocText {
  name: string;
  title: string;
  text: string;
}

export type OpenKind = "doc" | "node" | "view";
export type OpenTo = string | { doc: string } | { node: string } | { view: string };
export type DownloadFormat = "csv" | "xlsx" | "parquet" | "json";
export type Surface = "workbench" | "app" | "canvas" | "timeline";
export type ActionKind = "copyLink" | "share" | "run" | "connect";
export type ActionAccess = { allowed: boolean; reason: string | null };

export interface ViewIntegration {
  id: string;
  name: string;
  description: string;
  connected: boolean;
  expired: boolean;
  needsReconnect: boolean;
}

export type ConnectOutcome = "connected" | "declined";

export interface ConnectResult {
  outcome: ConnectOutcome;
  id: string;
  integration?: ViewIntegration;
}

export interface ViewSession {
  user: { id: string; name: string } | null;
  role: "viewer" | "editor" | "owner";
  link: boolean;
  project: { id: string | null; name: string };
  hub: boolean;
  surface: Surface;
  address: string;
  actions: Record<ActionKind, ActionAccess>;
}

export type RunOutcome = "started" | "declined" | "already_fresh" | "already_running";
export type RunRequestStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled";
export type RunNodeStatus = "queued" | "running" | "success" | "failed" | "skipped" | "cancelled";

export interface RunOptions {
  refresh?: boolean;
}

export interface RunRequestOptions {
  nodes?: string[];
  refresh?: boolean;
}

export interface RunResult {
  outcome: RunOutcome;
  started: boolean;
  requestId: string | null;
  params: Params;
}

export interface RunProgress {
  completed: number;
  total: number | null;
  unit: string | null;
  phase: string | null;
  attempt: number;
  seq: number;
  updated_at: number;
}

export interface RunNodeProgress {
  node: string;
  runId: string | null;
  status: RunNodeStatus;
  attempt: number | null;
  progress: RunProgress | null;
  error: string | null;
}

export interface RunRequest {
  id: string;
  batchId: string | null;
  nodes: string[];
  params: Params;
  status: RunRequestStatus;
  startedAt: number;
  finishedAt: number | null;
  error: string | null;
  nodeProgress: Record<string, RunNodeProgress>;
}

export interface Loaded<T> {
  data: T | undefined;
  error: string | null;
  loading: boolean;
}

// -- Compact columnar table (zero apache-arrow dependency) --------------------

export interface ColumnarPayload {
  format: "columnar";
  /** [columnName, duckType][] */
  f: [string, string][];
  /** Column value arrays aligned with `f` */
  c: unknown[][];
  /** Total row count */
  n: number;
}

export interface EdgeColumn {
  readonly length: number;
  get(index: number): unknown;
  toArray(): unknown[];
}

export interface EdgeField {
  name: string;
  type: { toString(): string };
}

export interface EdgeSchema {
  fields: EdgeField[];
  metadata: Map<string, string>;
}

export class EdgeTable {
  readonly numRows: number;
  readonly numCols: number;
  readonly schema: EdgeSchema;
  private readonly _names: string[];
  private readonly _cols: unknown[][];
  private readonly _index: Map<string, number>;
  private _cachedRows: Record<string, unknown>[] | null = null;

  constructor(payload: ColumnarPayload) {
    this._names = payload.f.map(([name]) => name);
    this._cols = payload.c;
    this.numRows = payload.n;
    this.numCols = this._names.length;
    this._index = new Map(this._names.map((name, i) => [name, i]));
    const metadata = new Map<string, string>();
    metadata.set(
      "exuvia",
      JSON.stringify({ columns: payload.f.map(([name, type]) => ({ name, type })) }),
    );
    this.schema = {
      fields: payload.f.map(([name, type]) => ({ name, type: { toString: () => type } })),
      metadata,
    };
  }

  getChild(name: string): EdgeColumn | null {
    const idx = this._index.get(name);
    return idx === undefined ? null : this.getChildAt(idx);
  }

  getChildAt(idx: number): EdgeColumn | null {
    const col = this._cols[idx];
    if (!col) return null;
    return {
      length: this.numRows,
      get: (i: number) => col[i],
      toArray: () => col.slice(),
    };
  }

  get(index: number): Record<string, unknown> | null {
    if (index < 0 || index >= this.numRows) return null;
    const obj: Record<string, unknown> = {};
    for (let j = 0; j < this._names.length; j++) obj[this._names[j]] = this._cols[j][index];
    return obj;
  }

  toRows<T = Record<string, unknown>>(): T[] {
    if (this._cachedRows) return this._cachedRows as T[];
    const n = this.numRows;
    const m = this._names.length;
    const names = this._names;
    const cols = this._cols;
    const out = new Array<Record<string, unknown>>(n);
    for (let i = 0; i < n; i++) {
      const o: Record<string, unknown> = {};
      for (let j = 0; j < m; j++) o[names[j]] = cols[j][i];
      out[i] = o;
    }
    this._cachedRows = out;
    return out as T[];
  }

  toArray(): Record<string, unknown>[] {
    return this.toRows();
  }

  toJSON(): Record<string, unknown>[] {
    return this.toRows();
  }

  *[Symbol.iterator](): Iterator<Record<string, unknown> & { toJSON(): Record<string, unknown> }> {
    const list = this.toRows();
    for (let i = 0; i < list.length; i++) {
      const r = list[i];
      yield Object.assign({ toJSON: () => ({ ...r }) }, r);
    }
  }
}

export type Table = EdgeTable | {
  readonly numRows: number;
  readonly schema: {
    fields: { name: string; type: { typeId?: number; scale?: number; timezone?: string | null; toString(): string } }[];
    metadata?: Map<string, string>;
  };
  [Symbol.iterator](): Iterator<unknown>;
};

// -- Manifest contract --------------------------------------------------------

export interface EdgeArtifactRef {
  format: "columnar" | "arrow" | "json";
  path?: string;
  inline?: unknown;
  inlineBase64?: string;
  rows?: number;
  bytes?: number;
}

export interface EdgeParamSet {
  key: string;
  params: Params;
  fingerprint: string;
  tables: Record<string, EdgeArtifactRef>;
  json: Record<string, EdgeArtifactRef>;
  queries: Record<string, EdgeArtifactRef>;
  queryNorm?: Record<string, string>;
  parquet?: Record<string, string>;
}

export interface EdgeManifest {
  version: 1;
  project: string;
  view: {
    name: string;
    title: string;
    description: string;
    reads: string[];
    docs: string[];
    actions: string[];
    hash: string;
  };
  specs: ParamSpec[];
  defaultKey: string;
  paramSets: Record<string, EdgeParamSet>;
  docs: Record<string, DocText | { path: string }>;
  queryMode: "static" | "duckdb-wasm" | "origin" | "hybrid";
  origin?: {
    url: string;
    view: string;
  };
  duckdb?: {
    bundleUrl?: string;
  };
  /** The address it was published for (`--public-url`), kept for a data-only refresh. */
  publicUrl?: string;
  generatedAt: string;
  chrome?: "minimal" | "none";
}

export type ArrowDecoder = (buf: Uint8Array) => Table;
export type DynamicQueryHandler = (sql: string, paramSet: EdgeParamSet, manifest: EdgeManifest) => Promise<Table>;

// -- Internal runtime state ---------------------------------------------------

interface State {
  view: { name: string; title: string; reads: string[]; docs: string[]; actions: string[] };
  params: ParamsState;
  paramKey: string;
  dark: boolean;
  versions: Record<string, number>;
  refreshing: string[];
  runs: Record<string, RunRequest>;
  session: ViewSession;
}

const NO_ACTIONS: Record<ActionKind, ActionAccess> = {
  copyLink: { allowed: false, reason: "This published view does not declare copyLink." },
  share: { allowed: false, reason: "Sharing is unavailable in a static published view." },
  run: { allowed: false, reason: "Published static views are read-only." },
  connect: { allowed: false, reason: "Integrations are unavailable in a static published view." },
};

let manifest: EdgeManifest | null = null;
let arrowDecoder: ArrowDecoder | null = null;
let dynamicQueryHandler: DynamicQueryHandler | null = null;
const artifactCache = new Map<string, Promise<unknown>>();
const docCache = new Map<string, Promise<DocText>>();
const listeners = new Set<() => void>();
const changeListeners = new Set<(nodes: string[]) => void>();
const runListeners = new Set<(run: RunRequest) => void>();

let state: State = {
  view: { name: "", title: "", reads: [], docs: [], actions: [] },
  params: { params: {}, specs: [] },
  paramKey: "",
  dark: typeof document !== "undefined" && document.documentElement.dataset.theme === "dark",
  versions: {},
  refreshing: [],
  runs: {},
  session: {
    user: null,
    role: "viewer",
    link: true,
    project: { id: null, name: "" },
    hub: false,
    surface: "app",
    address: typeof location !== "undefined" ? location.href : "",
    actions: NO_ACTIONS,
  },
};

function emit(next: Partial<State>): void {
  state = { ...state, ...next };
  listeners.forEach((l) => l());
}

function subscribe(l: () => void): () => void {
  listeners.add(l);
  return () => listeners.delete(l);
}

function normalizeSql(sql: string): string {
  return sql.replace(/\s+/g, " ").trim();
}

function nodeOf(name: string): string {
  const dot = name.indexOf(".");
  return dot < 0 ? name : name.slice(0, dot);
}

function coerceUrlParam(raw: string, type: string): unknown {
  if (type === "number") {
    const n = Number(raw);
    return Number.isFinite(n) ? n : raw;
  }
  if (type === "boolean") {
    if (raw === "true" || raw === "1") return true;
    if (raw === "false" || raw === "0") return false;
  }
  return raw;
}

function paramsMatch(candidate: Params, target: Params): boolean {
  const keys = new Set([...Object.keys(candidate), ...Object.keys(target)]);
  for (const k of keys) {
    if (JSON.stringify(candidate[k] ?? null) !== JSON.stringify(target[k] ?? null)) return false;
  }
  return true;
}

function findParamSetKey(m: EdgeManifest, desired: Params): string | null {
  for (const [key, ps] of Object.entries(m.paramSets)) {
    if (paramsMatch(ps.params, desired)) return key;
  }
  return null;
}

function initialParamKey(m: EdgeManifest): string {
  if (typeof location === "undefined" || !location.search) return m.defaultKey;
  const sp = new URLSearchParams(location.search);
  const base = { ...(m.paramSets[m.defaultKey]?.params ?? {}) };
  let touched = false;
  const specByName = new Map(m.specs.map((s) => [s.name, s]));
  for (const [k, v] of sp.entries()) {
    const name = k.startsWith("p_") ? k.slice(2) : k;
    const spec = specByName.get(name);
    if (spec) {
      base[name] = coerceUrlParam(v, spec.type);
      touched = true;
    }
  }
  if (!touched) return m.defaultKey;
  return findParamSetKey(m, base) ?? m.defaultKey;
}

function buildSession(m: EdgeManifest): ViewSession {
  const declared = new Set(m.view.actions ?? []);
  return {
    user: null,
    role: "viewer",
    link: true,
    project: { id: null, name: m.project },
    hub: false,
    surface: "app",
    address: typeof location !== "undefined" ? location.href : "",
    actions: {
      copyLink: declared.has("copyLink")
        ? { allowed: true, reason: null }
        : { allowed: false, reason: `View ${m.view.name} does not declare copyLink.` },
      share: { allowed: false, reason: "Sharing is unavailable in a static published view." },
      run: { allowed: false, reason: "Published static views are read-only." },
    },
  };
}

function resolveAssetUrl(relPath: string): string {
  if (/^https?:\/\//i.test(relPath)) return relPath;
  if (typeof document !== "undefined") return new URL(relPath, document.baseURI).href;
  return relPath;
}

/** Milliseconds to wait before a file that did not come is asked for again. */
const WAITS = [0, 2_000, 5_000, 10_000, 20_000];

/** A file of the published view. Right after a deploy the page can be there before its files are, so one that
 * is missing is asked for again, past the browser's cache: that may hold the "not found" of an earlier visit. */
async function fetchFile(path: string): Promise<Response> {
  for (let n = 0; ; n++) {
    const last = n === WAITS.length;
    try {
      const res = await fetch(resolveAssetUrl(path), n ? { cache: "reload" } : undefined);
      if (last || res.ok || (res.status < 500 && res.status !== 404 && res.status !== 429)) return res;
    } catch (e) {
      if (last) throw e;
    }
    await new Promise((resolve) => setTimeout(resolve, WAITS[n]));
  }
}

function decodeBase64(b64: string): Uint8Array {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

async function loadTableRef(cacheKey: string, ref: EdgeArtifactRef): Promise<Table> {
  const existing = artifactCache.get(cacheKey);
  if (existing) return existing as Promise<Table>;
  const promise = (async (): Promise<Table> => {
    if (ref.format === "columnar") {
      if (ref.inline !== undefined) {
        return new EdgeTable(ref.inline as ColumnarPayload);
      }
      if (!ref.path) throw new Error(`Missing artifact path for ${cacheKey}`);
      const res = await fetchFile(ref.path);
      if (!res.ok) throw new Error(`Failed to fetch ${ref.path}: ${res.status} ${res.statusText}`);
      return new EdgeTable((await res.json()) as ColumnarPayload);
    }
    if (ref.format === "arrow") {
      if (!arrowDecoder) {
        throw new Error("Arrow decoder is not bundled for this view. Re-publish with --format columnar or --format arrow.");
      }
      if (ref.inlineBase64) return arrowDecoder(decodeBase64(ref.inlineBase64));
      if (!ref.path) throw new Error(`Missing artifact path for ${cacheKey}`);
      const res = await fetchFile(ref.path);
      if (!res.ok) throw new Error(`Failed to fetch ${ref.path}: ${res.status} ${res.statusText}`);
      return arrowDecoder(new Uint8Array(await res.arrayBuffer()));
    }
    throw new Error(`Unsupported table artifact format: ${ref.format}`);
  })();
  promise.catch(() => artifactCache.delete(cacheKey));
  artifactCache.set(cacheKey, promise);
  return promise;
}

async function loadJsonRef<T>(cacheKey: string, ref: EdgeArtifactRef): Promise<T> {
  const existing = artifactCache.get(cacheKey);
  if (existing) return existing as Promise<T>;
  const promise = (async (): Promise<T> => {
    if (ref.inline !== undefined) return ref.inline as T;
    if (!ref.path) throw new Error(`Missing artifact path for ${cacheKey}`);
    const res = await fetchFile(ref.path);
    if (!res.ok) throw new Error(`Failed to fetch ${ref.path}: ${res.status} ${res.statusText}`);
    return (await res.json()) as T;
  })();
  promise.catch(() => artifactCache.delete(cacheKey));
  artifactCache.set(cacheKey, promise);
  return promise;
}

function activeParamSet(): EdgeParamSet {
  if (!manifest) throw new Error("Published view manifest is not loaded.");
  const ps = manifest.paramSets[state.paramKey] ?? manifest.paramSets[manifest.defaultKey];
  if (!ps) throw new Error("Published view manifest has no parameter set.");
  return ps;
}

// -- Boot & wiring (internal, used by entry.tsx) ------------------------------

export const internal = {
  init(
    m: EdgeManifest,
    opts?: { arrowDecoder?: ArrowDecoder; dynamicQuery?: DynamicQueryHandler; dark?: boolean },
  ) {
    manifest = m;
    if (opts?.arrowDecoder) arrowDecoder = opts.arrowDecoder;
    if (opts?.dynamicQuery) dynamicQueryHandler = opts.dynamicQuery;
    const key = initialParamKey(m);
    const ps = m.paramSets[key] ?? m.paramSets[m.defaultKey];
    const dark = opts?.dark ?? (typeof document !== "undefined" && document.documentElement.dataset.theme === "dark");
    emit({
      view: {
        name: m.view.name,
        title: m.view.title || m.view.name,
        reads: m.view.reads ?? [],
        docs: m.view.docs ?? [],
        actions: m.view.actions ?? [],
      },
      params: { params: ps?.params ?? {}, specs: m.specs ?? [] },
      paramKey: ps?.key ?? m.defaultKey,
      dark,
      session: buildSession(m),
    });
  },
  setTheme(dark: boolean) {
    if (typeof document !== "undefined") {
      document.documentElement.dataset.theme = dark ? "dark" : "light";
      document.documentElement.style.colorScheme = dark ? "dark" : "light";
    }
    emit({ dark });
  },
  getManifest(): EdgeManifest | null {
    return manifest;
  },
};

// -- Plain API functions ------------------------------------------------------

export async function table(node: string): Promise<Table> {
  const ps = activeParamSet();
  const ref = ps.tables[node];
  if (!ref) {
    throw new Error(`Table "${node}" was not exported in this published view.`);
  }
  return loadTableRef(`table:${ps.key}:${node}:${ref.path ?? "inline"}`, ref);
}

export async function json<T = unknown>(node: string): Promise<T> {
  const ps = activeParamSet();
  const ref = ps.json[node];
  if (!ref) {
    throw new Error(`JSON output "${node}" was not exported in this published view.`);
  }
  return loadJsonRef<T>(`json:${ps.key}:${node}:${ref.path ?? "inline"}`, ref);
}

export async function query(sql: string): Promise<Table> {
  if (!manifest) throw new Error("Published view manifest is not loaded.");
  const ps = activeParamSet();
  let ref = ps.queries[sql];
  if (!ref && ps.queryNorm) {
    const exact = ps.queryNorm[normalizeSql(sql)];
    if (exact) ref = ps.queries[exact];
  }
  if (ref) {
    return loadTableRef(`query:${ps.key}:${ref.path ?? normalizeSql(sql)}`, ref);
  }
  if (dynamicQueryHandler) {
    return dynamicQueryHandler(sql, ps, manifest);
  }
  throw new Error(
    "This SQL query was not pre-materialized at publish time. Re-publish with --query-mode duckdb-wasm or --origin-url to run dynamic SQL.",
  );
}

export async function doc(name: string): Promise<DocText> {
  if (!manifest) throw new Error("Published view manifest is not loaded.");
  const entry = manifest.docs[name];
  if (!entry) throw new Error(`Document "${name}" was not exported in this published view.`);
  if ("text" in entry) return entry;
  const existing = docCache.get(name);
  if (existing) return existing;
  const p = fetchFile(entry.path).then(async (r) => {
    if (!r.ok) throw new Error(`Failed to fetch document ${name}: ${r.status}`);
    return (await r.json()) as DocText;
  });
  p.catch(() => docCache.delete(name));
  docCache.set(name, p);
  return p;
}

function csvCell(v: unknown): string {
  if (v === null || v === undefined) return "";
  const s = typeof v === "object" ? JSON.stringify(v) : String(v);
  return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

export async function download(
  source: string | { sql: string },
  format: DownloadFormat = "csv",
  filename?: string,
): Promise<void> {
  const base = filename || (typeof source === "string" ? source : state.view.name || "query");
  let blob: Blob;
  let ext: string = format;
  if (typeof source === "string" && activeParamSet().json[source]) {
    const data = await json(source);
    blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
    ext = "json";
  } else {
    const t = typeof source === "string" ? await table(source) : await query(source.sql);
    const list = rows(t);
    if (format === "json") {
      blob = new Blob([JSON.stringify(list, null, 2)], { type: "application/json" });
      ext = "json";
    } else {
      const cols = t.schema.fields.map((f) => f.name);
      const lines = [cols.map(csvCell).join(",")];
      for (const r of list) lines.push(cols.map((c) => csvCell(r[c])).join(","));
      blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8" });
      ext = "csv";
    }
  }
  const url = URL.createObjectURL(blob);
  try {
    const a = document.createElement("a");
    a.href = url;
    a.download = `${base}.${ext}`;
    document.body.appendChild(a);
    a.click();
    a.remove();
  } finally {
    URL.revokeObjectURL(url);
  }
}

export async function open(_to: OpenTo): Promise<void> {
  throw new Error("Navigation to other project items is unavailable in a standalone published view.");
}

export function Link(props: {
  to: OpenTo;
  children?: ReactNode;
  title?: string;
  className?: string;
  style?: CSSProperties;
}) {
  const label = typeof props.to === "string" ? props.to : Object.values(props.to)[0];
  return createElement(
    "span",
    {
      className: props.className ? `exv-link ${props.className}` : "exv-link",
      style: props.style,
      title: props.title ?? label,
    },
    props.children ?? label,
  );
}

export function session(): ViewSession {
  return state.session;
}

export async function copyLink(): Promise<string> {
  const href = typeof location !== "undefined" ? location.href : "";
  if (typeof navigator !== "undefined" && navigator.clipboard) {
    await navigator.clipboard.writeText(href);
  }
  return href;
}

export async function share(): Promise<void> {
  throw new Error("Sharing is unavailable in a static published view.");
}

export async function run(_nodesOrOptions?: string[] | RunRequestOptions, _options?: RunOptions): Promise<RunResult> {
  throw new Error("Published static views are read-only.");
}

export function runStatus(requestId: string): RunRequest | null {
  return state.runs[requestId] ?? null;
}

export function onRun(fn: (run: RunRequest) => void): () => void {
  runListeners.add(fn);
  return () => runListeners.delete(fn);
}

export function waitForRun(requestId: string): Promise<RunRequest> {
  return Promise.reject(new Error(`Unknown run request ${requestId}.`));
}

export function getParams(): ParamsState {
  return state.params;
}

export async function setParams(next: Params): Promise<ParamsState> {
  if (!manifest) throw new Error("Published view manifest is not loaded.");
  const merged = { ...state.params.params, ...next };
  const key = findParamSetKey(manifest, merged);
  if (!key) {
    throw new Error(`Parameter combination ${JSON.stringify(merged)} was not exported in this published view.`);
  }
  const ps = manifest.paramSets[key];
  const versions = { ...state.versions };
  for (const r of state.view.reads) versions[r] = (versions[r] ?? 0) + 1;
  const nextParams: ParamsState = { params: ps.params, specs: state.params.specs };
  if (typeof history !== "undefined" && typeof location !== "undefined") {
    const sp = new URLSearchParams(location.search);
    const defaults = manifest.paramSets[manifest.defaultKey]?.params ?? {};
    for (const spec of manifest.specs) {
      sp.delete(spec.name);
      sp.delete(`p_${spec.name}`);
      if (JSON.stringify(ps.params[spec.name] ?? null) !== JSON.stringify(defaults[spec.name] ?? null)) {
        sp.set(spec.name, String(ps.params[spec.name] ?? ""));
      }
    }
    const qs = sp.toString();
    history.replaceState(null, "", location.pathname + (qs ? `?${qs}` : "") + location.hash);
  }
  emit({
    params: nextParams,
    paramKey: key,
    versions,
    session: { ...state.session, address: typeof location !== "undefined" ? location.href : state.session.address },
  });
  changeListeners.forEach((l) => l(state.view.reads));
  return nextParams;
}

export function onChange(fn: (nodes: string[]) => void): () => void {
  changeListeners.add(fn);
  return () => changeListeners.delete(fn);
}

// -- Arrow-compatible rows() helper -------------------------------------------

const SAFE_MAX = BigInt(Number.MAX_SAFE_INTEGER);
const SAFE_MIN = BigInt(Number.MIN_SAFE_INTEGER);

function integer(v: bigint): number | string {
  return v <= SAFE_MAX && v >= SAFE_MIN ? Number(v) : `${v}`;
}

function decimal(words: unknown, scale: number, unsigned = false): unknown {
  if (!(words instanceof Uint32Array)) return words;
  let v = 0n;
  for (let i = words.length - 1; i >= 0; i--) v = (v << 32n) | BigInt(words[i]);
  const bits = BigInt(32 * words.length);
  if (!unsigned && v >> (bits - 1n)) v -= 1n << bits;
  if (scale <= 0) return integer(scale < 0 ? v * 10n ** BigInt(-scale) : v);
  const digits = `${v < 0n ? -v : v}`.padStart(scale + 1, "0");
  const text = `${v < 0n ? "-" : ""}${digits.slice(0, -scale)}.${digits.slice(-scale)}`;
  const n = Number(text);
  return n.toFixed(scale) === text ? n : text;
}

function when(ms: unknown, kind: "date" | "naive" | "utc"): unknown {
  if (typeof ms !== "number" || !Number.isFinite(ms)) return ms;
  const iso = new Date(ms).toISOString();
  return kind === "date" ? iso.slice(0, 10) : kind === "naive" ? iso.slice(0, -1) : iso;
}

function duckTypes(t: Table): (string | undefined)[] {
  try {
    const raw = t.schema.metadata?.get("exuvia");
    if (!raw) return [];
    const columns = JSON.parse(raw).columns as { name: string; type: string }[] | undefined;
    if (
      Array.isArray(columns) &&
      columns.length === t.schema.fields.length &&
      columns.every((c, i) => c?.name === t.schema.fields[i].name)
    ) {
      return columns.map((c) => c.type);
    }
  } catch {
    // ignore metadata parse errors
  }
  return [];
}

/** Convert an EdgeTable or Arrow Table into plain JS row objects. */
export function rows<T = Record<string, unknown>>(t: Table | null | undefined): T[] {
  if (!t) return [];
  if (t instanceof EdgeTable) return t.toRows<T>();
  const times: [string, "date" | "naive" | "utc"][] = [];
  const decimals: [string, number, boolean][] = [];
  const types = duckTypes(t);
  t.schema.fields.forEach((f, i) => {
    const ft = f.type as { typeId?: number; scale?: number; timezone?: string | null; toString(): string };
    const ts = String(ft);
    // Arrow Type enum ids: Date=8, Timestamp=10, Decimal=7 (also match by string for cross-version safety).
    if (ft.typeId === 8 || ts.startsWith("Date")) times.push([f.name, "date"]);
    else if (ft.typeId === 10 || ts.startsWith("Timestamp")) times.push([f.name, ft.timezone ? "utc" : "naive"]);
    else if (ft.typeId === 7 || ts.startsWith("Decimal")) {
      decimals.push([f.name, ft.scale ?? 0, types[i] === "UHUGEINT"]);
    }
  });
  const out: T[] = [];
  for (const row of t) {
    const o =
      row && typeof (row as { toJSON?: unknown }).toJSON === "function"
        ? (row as { toJSON(): Record<string, unknown> }).toJSON()
        : { ...(row as Record<string, unknown>) };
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

// -- React hooks --------------------------------------------------------------

function useLoad<T>(key: string, fetcher: () => Promise<T>): Loaded<T> {
  const [out, setOut] = useState<Loaded<T>>({ data: undefined, error: null, loading: true });
  const latest = useRef(fetcher);
  latest.current = fetcher;
  useEffect(() => {
    let live = true;
    setOut((o) => ({ ...o, loading: true }));
    latest.current().then(
      (data) => live && setOut({ data, error: null, loading: false }),
      (e: unknown) =>
        live && setOut((o) => ({ data: o.data, error: e instanceof Error ? e.message : String(e), loading: false })),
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

export function useTable(node: string): Loaded<Table> {
  const s = useStore();
  return useLoad(`${s.paramKey}|${node}|${s.versions[nodeOf(node)] ?? 0}`, () => table(node));
}

export function useJson<T = unknown>(node: string): Loaded<T> {
  const s = useStore();
  return useLoad(`${s.paramKey}|${node}|${s.versions[nodeOf(node)] ?? 0}`, () => json<T>(node));
}

export function useQuery(sql: string): Loaded<Table> {
  const s = useStore();
  const v = s.view.reads.map((n) => s.versions[n] ?? 0).join(",");
  return useLoad(`${s.paramKey}|${sql}|${v}`, () => query(sql));
}

export interface SearchOptions {
  q: string;
  filters?: Record<string, unknown>;
  phrase?: boolean;
  limit?: number;
  snippets?: boolean;
}

export interface SearchHit<T = Record<string, unknown>> {
  score: number;
  snippet?: string;
  row: T;
}

export interface SearchResult<T = Record<string, unknown>> {
  node: string;
  run_id: string;
  backend: "scan" | "parquet" | "split";
  query: string;
  total_hits: number;
  hits: SearchHit<T>[];
}

function _cmpFilterVal(v: unknown, target: unknown): number | null {
  if (v == null || target == null) return null;
  if (typeof v === "boolean" || typeof target === "boolean") {
    return typeof v === "boolean" && typeof target === "boolean" ? (v === target ? 0 : v ? 1 : -1) : null;
  }
  if (typeof v === "number" && typeof target === "number") {
    return v < target ? -1 : v > target ? 1 : 0;
  }
  const sv = v instanceof Date ? v.toISOString() : String(v);
  const st = target instanceof Date ? target.toISOString() : String(target);
  return sv < st ? -1 : sv > st ? 1 : 0;
}

export async function search<T = Record<string, unknown>>(node: string, opts: SearchOptions): Promise<SearchResult<T>> {
  const q = (opts.q || "").trim();
  const limit = Math.max(1, Math.min(200, opts.limit ?? 20));
  if (!q) return { node, run_id: "", backend: "scan", query: opts.q, total_hits: 0, hits: [] };
  const tbl = await table(node);
  const all = rows<Record<string, unknown>>(tbl);

  const phrases: string[] = [];
  const terms: string[] = [];
  if (opts.phrase) {
    const p = q.toLowerCase();
    phrases.push(p);
    terms.push(...p.split(/\s+/).filter(Boolean));
  } else {
    const rest = q.replace(/"([^"]+)"/g, (_, inner: string) => {
      const cleaned = inner.trim().toLowerCase();
      if (cleaned) {
        const parts = cleaned.split(/\s+/).filter(Boolean);
        if (parts.length >= 2) phrases.push(parts.join(" "));
        for (const t of parts) if (!terms.includes(t)) terms.push(t);
      }
      return " ";
    });
    for (const t of rest.toLowerCase().split(/\s+/).filter(Boolean)) {
      if (!terms.includes(t)) terms.push(t);
    }
  }
  if (!terms.length) return { node, run_id: "", backend: "scan", query: opts.q, total_hits: 0, hits: [] };

  const scored: SearchHit<T>[] = [];
  for (const r of all) {
    if (opts.filters) {
      let ok = true;
      for (const [col, spec] of Object.entries(opts.filters)) {
        const v = r[col];
        if (v == null) {
          ok = false;
        } else if (Array.isArray(spec)) {
          if (!spec.some((x) => _cmpFilterVal(v, x) === 0)) ok = false;
        } else if (spec && typeof spec === "object") {
          const ops = spec as Record<string, unknown>;
          if ("eq" in ops && _cmpFilterVal(v, ops.eq) !== 0) ok = false;
          if ("ne" in ops) {
            const c = _cmpFilterVal(v, ops.ne);
            if (c === null || c === 0) ok = false;
          }
          if ("gte" in ops) {
            const c = _cmpFilterVal(v, ops.gte);
            if (c === null || c < 0) ok = false;
          }
          if ("gt" in ops) {
            const c = _cmpFilterVal(v, ops.gt);
            if (c === null || c <= 0) ok = false;
          }
          if ("lte" in ops) {
            const c = _cmpFilterVal(v, ops.lte);
            if (c === null || c > 0) ok = false;
          }
          if ("lt" in ops) {
            const c = _cmpFilterVal(v, ops.lt);
            if (c === null || c >= 0) ok = false;
          }
          if ("in" in ops && Array.isArray(ops.in) && !ops.in.some((x) => _cmpFilterVal(v, x) === 0)) ok = false;
        } else if (_cmpFilterVal(v, spec) !== 0) {
          ok = false;
        }
        if (!ok) break;
      }
      if (!ok) continue;
    }
    const hay = Object.values(r)
      .filter((v) => typeof v === "string")
      .join(" · ");
    const low = hay.toLowerCase();
    if (phrases.length && !phrases.every((p) => low.includes(p))) continue;
    let score = 0;
    let bestPos = -1;
    for (const t of terms) {
      const pos = low.indexOf(t);
      if (pos >= 0) {
        score += 1;
        if (bestPos < 0 || pos < bestPos) bestPos = pos;
      }
    }
    if (score > 0) {
      let snippet: string | undefined;
      if (opts.snippets !== false) {
        if (bestPos < 0 || hay.length <= 240) {
          snippet = hay.length > 240 ? `${hay.slice(0, 240)}…` : hay;
        } else {
          const start = Math.max(0, bestPos - 80);
          const end = Math.min(hay.length, start + 240);
          snippet = `${start > 0 ? "…" : ""}${hay.slice(start, end).trim()}${end < hay.length ? "…" : ""}`;
        }
      }
      scored.push({
        score,
        snippet,
        row: r as T,
      });
    }
  }
  scored.sort((a, b) => b.score - a.score);
  return { node, run_id: "", backend: "scan", query: opts.q, total_hits: scored.length, hits: scored.slice(0, limit) };
}

export function useSearch<T = Record<string, unknown>>(node: string, opts: SearchOptions): Loaded<SearchResult<T>> {
  const s = useStore();
  const key = JSON.stringify([s.paramKey, node, opts.q, opts.filters ?? null, Boolean(opts.phrase), opts.limit ?? 20, opts.snippets ?? true]);
  return useLoad(`${key}|${s.versions[nodeOf(node)] ?? 0}`, () => search<T>(node, opts));
}

export function useDoc(name: string): Loaded<DocText> {
  return useLoad(`doc|${name}`, () => doc(name));
}

export function useParams(): [Params, (p: Params) => Promise<ParamsState>, ParamSpec[]] {
  const s = useStore();
  const update = useCallback((p: Params) => setParams(p), []);
  return [s.params.params, update, s.params.specs];
}

export function useSession(): ViewSession {
  return useStore().session;
}

export function useView(): State["view"] {
  return useStore().view;
}

export function useRefreshing(_node?: string): boolean {
  return false;
}

export function useRun(requestId: string | null | undefined): RunRequest | null {
  const s = useStore();
  return requestId ? (s.runs[requestId] ?? null) : null;
}

export function useDark(): boolean {
  return useStore().dark;
}

export async function integrations(): Promise<ViewIntegration[]> {
  return [];
}

export async function connect(_id: string): Promise<ConnectResult> {
  throw new Error("Integrations are unavailable in a static published view.");
}

export function useIntegrations(): Loaded<ViewIntegration[]> {
  return { data: [], error: null, loading: false };
}

export type ActionOutcome = "ran" | "declined";

export interface ActionResult<T = unknown> {
  outcome: ActionOutcome;
  action: string;
  result?: T;
  refreshed?: string[];
}

export async function action<T = unknown>(
  _name: string,
  _args?: Record<string, unknown>,
): Promise<ActionResult<T>> {
  throw new Error("Project actions are unavailable in a static published view.");
}

const NO_EDITS = "Editable tables can't be read or changed in a static published view.";

/** Nothing to edit here: `canEdit` is false, by which a view hides its controls, and a change is refused. */
export function useEditable(_table: string, _options?: Record<string, unknown>) {
  const refuse = async (..._args: unknown[]): Promise<never> => {
    throw new Error(NO_EDITS);
  };
  return {
    rows: [] as never[], canEdit: false, loading: false, error: NO_EDITS, saving: 0, updating: false, lastChange: null,
    save: refuse, add: refuse, saveAll: refuse, clear: refuse, remove: refuse, history: refuse, undo: refuse,
    undoLast: refuse, applyNow: refuse, reload: () => {},
  };
}

export function EditableTable(_props: Record<string, unknown>) {
  return createElement("p", { role: "note" }, NO_EDITS);
}
