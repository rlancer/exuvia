/**
 * The postMessage protocol between a view's sandboxed iframe and the exuvia
 * page that hosts it. Both sides import this module; nothing else crosses
 * the frame boundary.
 *
 * The iframe is `sandbox="allow-scripts"` (an opaque origin: no cookies, no
 * token, no same-origin access) with a CSP that forbids every network request,
 * so every byte it gets, the runtime code included, comes through these
 * messages, and the host only answers for the nodes the view lists in `reads`.
 *
 *   iframe → host   boot                        the frame's bootstrap is listening
 *   host → iframe   runtime {source}            the runtime script; the bootstrap evaluates it
 *   iframe → host   ready                       runtime loaded, send the view
 *   host → iframe   load {view, params, dark, refreshing, session}   compile `view.entry` and render it
 *   iframe → host   request {id, method, args}  table | json | query | params | setParams | download | doc | open
 *                                               | copyLink | share | run (the view's actions)
 *   host → iframe   response {id, ok, ...}      the answer (Arrow bytes are transferred)
 *   host → iframe   changed {nodes, params}     outputs the view reads were replaced
 *   host → iframe   refreshing {nodes}          read nodes being re-run (live nodes, as the view opens)
 *   host → iframe   theme {dark}
 *   host → iframe   session {session}           who is looking, where, and what the view may ask for
 *   iframe → host   status {phase, ...}         compiled / rendered / an error with its file and line
 *   iframe → host   console {level, text, ...}  what the view wrote to its console, with the file and line when known
 *   host → iframe   script {id, steps}          replay a person's actions in the view (script.ts)
 *   iframe → host   scripted {id, steps, requests}   what each step did, and what the view asked the page for meanwhile
 *
 * Every message carries `channel: CHANNEL`; each side also checks the
 * sender (`event.source`), since the iframe's origin is the string "null".
 */

export const CHANNEL = "exuvia-view/1";

/** The npm modules a view imports, as the page sends them (exuvia/npm.py `Npm.modules`). */
export interface PackageModules {
  /** The packages the project's package.json lists. */
  declared: string[];
  /** Bare import (`recharts`, `lodash-es/debounce`) → the id of its module. */
  entries: Record<string, string>;
  /** Module id (its path on the CDN) → source. */
  modules: Record<string, string>;
  /** Bare import → why its modules could not be fetched. */
  errors: Record<string, string>;
  /** Why none could be fetched (the request failed). */
  error?: string;
}

export const NO_PACKAGES: PackageModules = { declared: [], entries: {}, modules: {}, errors: {} };

/** Run-parameter values by name, as `GET /api/project` resolves them. */
export type Params = Record<string, unknown>;

/** A declared run parameter as the host knows it. */
export interface ParamSpec {
  name: string;
  type?: string;
  description?: string;
  default?: unknown;
  value: unknown;
}

/** What the iframe gets to run: the view's own files and the npm modules it imports, nothing else. */
export interface ViewBundle {
  name: string;
  title: string;
  entry: string;
  reads: string[];
  /** The project documents it may read (`useDoc`), by short name; absent: none. */
  docs?: string[];
  /** What it may ask the page to do (`actions` in view.json); absent: nothing. */
  actions?: ActionKind[];
  /** Relative path (inside the view folder) → source text. */
  files: Record<string, string>;
  /** The project's npm packages the view imports (loader.ts). */
  packages?: PackageModules;
}

export type Method = "table" | "json" | "query" | "params" | "setParams" | "download" | "doc" | "open" | ActionKind;

/**
 * What a view may ask the page to do, when its view.json lists it in
 * `actions`. The page does each in its own UI (a dialog the person
 * confirms, the clipboard), only after a click in the view, and only for
 * someone allowed to: the view itself changes nothing.
 */
export type ActionKind = "copyLink" | "share" | "run";
export const ACTION_KINDS: readonly ActionKind[] = ["copyLink", "share", "run"];

/** Where a view is shown: Views mode, as an app (`?app=`), pinned on the canvas or in the notebook, or in a timeline post. */
export type Surface = "workbench" | "app" | "canvas" | "timeline";

/**
 * Who is looking at the view and where, as the page knows it (`useSession`).
 * Never an email address or a token: what a view is told can reach node code
 * (through its parameters and live nodes), so it gets only what it shows.
 */
export interface ViewSession {
  /** The person signed in: their user id and a name to show; null when nobody signed in (a share link, a server without sign-in). */
  user: { id: string | null; name: string } | null;
  /** What they may do in the project: a viewer reads, an editor also changes and runs, an owner also shares. */
  role: "viewer" | "editor" | "owner";
  /** A share link let this page in. */
  link: boolean;
  /** The project: its id on a hub (null on `exuvia serve`) and its name. */
  project: { id: string | null; name: string };
  /** The project is on a hub. */
  hub: boolean;
  surface: Surface;
  /** The whole address of this view as an app, with the parameters it shows: what `copyLink()` copies. */
  address: string;
  /** Whether each action would be done here now: the view declares it, this person may, and this surface offers it. */
  actions: Record<ActionKind, boolean>;
}

export const NO_ACTIONS: Record<ActionKind, boolean> = { copyLink: false, share: false, run: false };

/** What a view can link to: what `[[node:…]]`, `[[view:…]]` and `[[doc:…]]` name in a document. */
export type OpenKind = "node" | "view" | "doc";
export const OPEN_KINDS: readonly OpenKind[] = ["node", "view", "doc"];

/** What a view can open: `"doc:backtest"`, `"node:risk_model"`, `"view:status_board"`, or `{doc: "backtest"}` and the like. */
export type OpenTo = string | { doc: string } | { node: string } | { view: string };

/** What `to` names, or a TypeError saying how to write it. */
export function openTarget(to: OpenTo): { kind: OpenKind; target: string } {
  if (typeof to === "string") {
    const m = /^(node|view|doc):(.+)$/.exec(to.trim());
    if (m && m[2].trim()) return { kind: m[1] as OpenKind, target: m[2].trim() };
  } else if (typeof to === "object" && to !== null) {
    const o = to as Record<string, unknown>;
    const kinds = OPEN_KINDS.filter((k) => typeof o[k] === "string" && (o[k] as string).trim());
    if (kinds.length === 1) return { kind: kinds[0], target: (o[kinds[0]] as string).trim() };
  }
  throw new TypeError(`Can't open ${JSON.stringify(to)}: write "doc:<name>", "node:<name>" or "view:<name>" (or {doc: "<name>"}).`);
}

/** A project document as a view reads it (`useDoc`). */
export interface DocText {
  /** As `[[doc:…]]` names it: `README`, `plan`, `research/notes`. */
  name: string;
  /** Its first `#` heading, else its name. */
  title: string;
  /** Its Markdown. */
  text: string;
}

/** The file formats a view can save a table in. */
export type DownloadFormat = "csv" | "xlsx" | "parquet" | "json";
export const DOWNLOAD_FORMATS: readonly DownloadFormat[] = ["csv", "xlsx", "parquet", "json"];

export interface RequestArgs {
  table: { node: string };
  json: { node: string };
  query: { sql: string };
  params: Record<string, never>;
  setParams: { params: Params };
  /** Save a read node's output (`node`) or a query's whole result (`sql`) as a file. */
  download: { node?: string; sql?: string; format: DownloadFormat; filename?: string };
  /** A project document's Markdown, for a document listed in the view's `docs`. */
  doc: { name: string };
  /** Ask the page to open a node, a view or a document, as a link in a document would. */
  open: { kind: OpenKind; target: string };
  /** Copy the view's address as an app (with its parameters) to the clipboard. */
  copyLink: Record<string, never>;
  /** Open the project's Share dialog. */
  share: Record<string, never>;
  /** Run read nodes, after the person confirms: these, or (none given) those missing or stale for the parameters shown. */
  run: { nodes?: string[] };
}

export interface ParamsState {
  params: Params;
  specs: ParamSpec[];
}

export interface ResultOf {
  /** Arrow IPC stream bytes of the node's current table. */
  table: ArrayBuffer;
  /** The node's current JSON output. */
  json: unknown;
  /** Arrow IPC stream bytes of the query result. */
  query: ArrayBuffer;
  params: ParamsState;
  setParams: ParamsState;
  download: null;
  doc: DocText;
  open: null;
  /** The address copied. */
  copyLink: string;
  share: null;
  /** The nodes started; empty when the person said no or there was nothing to run. */
  run: { started: string[] };
}

/** Where a view failed: compiling its files, or while running. */
export type ErrorPhase = "compile" | "runtime";

/** The console methods a frame passes on to the page. */
export type ConsoleLevel = "debug" | "log" | "info" | "warn" | "error";
export const CONSOLE_LEVELS: readonly ConsoleLevel[] = ["debug", "log", "info", "warn", "error"];

/** A place along an element's width or height: pixels from its left or top edge, or a share of it (`"25%"`). */
export type Coord = number | string;

/**
 * One step of a script replayed in a view's frame (script.ts): what a person
 * would do there, or a look at what the view then shows. A selector is CSS,
 * or `text=Run` for the innermost element that says so.
 */
export type ViewStep =
  | { click: string; at?: [Coord, Coord] }
  | { hover: string; at?: [Coord, Coord] }
  | { fill: string; value: string }
  | { press: string; on?: string }
  | { drag: string; from: [Coord, Coord]; to: [Coord, Coord]; moves?: number }
  | { wait_for: string; timeout?: number }
  | { wait_ms: number }
  | { eval: string }
  | { read: string };

/** What one step did: `said` in words, `value` for an `eval` or a `read` (as text), `error` when it could not be done. `ms` is when it started, since the frame loaded. */
export interface StepResult {
  ok: boolean;
  ms: number;
  said?: string;
  value?: string;
  error?: string;
}

/** Something the view asked the page for (`useQuery`, `useTable`, `setParams`…): the method, what for, when, and why it was refused. */
export interface RequestSeen {
  method: string;
  what: string;
  ms: number;
  error?: string;
}

/** A script's outcome: a result for each step that ran (the first that fails is the last), and the requests made from when it started. */
export interface ScriptOutcome {
  steps: StepResult[];
  requests: RequestSeen[];
}

/** One thing a view wrote to its console: the text as the console would print it, and the view file and line that wrote it when the stack names one. */
export interface ConsoleMessage {
  level: ConsoleLevel;
  text: string;
  file?: string;
  line?: number;
  /** When, by the frame's clock: milliseconds since it loaded (the clock a script's steps are timed by). */
  ms?: number;
}

export type ToHost =
  | { channel: typeof CHANNEL; type: "boot" }
  | { channel: typeof CHANNEL; type: "ready" }
  | { [M in Method]: { channel: typeof CHANNEL; type: "request"; id: number; method: M; args: RequestArgs[M] } }[Method]
  | { channel: typeof CHANNEL; type: "status"; phase: "compiled" | "rendered" }
  | { channel: typeof CHANNEL; type: "status"; phase: ErrorPhase; error: string; file?: string; line?: number; stack?: string; ms?: number }
  | ({ channel: typeof CHANNEL; type: "console" } & ConsoleMessage)
  | ({ channel: typeof CHANNEL; type: "scripted"; id: number } & ScriptOutcome)
  // Someone clicked, typed or scrolled in the view: the page can't see input in a frame (awake.ts).
  | { channel: typeof CHANNEL; type: "input" };

export type ToFrame =
  | { channel: typeof CHANNEL; type: "runtime"; source: string }
  | { channel: typeof CHANNEL; type: "load"; view: ViewBundle; params: ParamsState; dark: boolean; refreshing?: string[]; session?: ViewSession }
  | { channel: typeof CHANNEL; type: "response"; id: number; ok: true; result: unknown }
  | { channel: typeof CHANNEL; type: "response"; id: number; ok: false; error: string }
  | { channel: typeof CHANNEL; type: "changed"; nodes: string[]; params: ParamsState }
  | { channel: typeof CHANNEL; type: "refreshing"; nodes: string[] }
  | { channel: typeof CHANNEL; type: "theme"; dark: boolean }
  | { channel: typeof CHANNEL; type: "session"; session: ViewSession }
  | { channel: typeof CHANNEL; type: "script"; id: number; steps: ViewStep[] };

/** Distributes `Omit` over a union, so each member keeps its own fields. */
type Bare<T> = T extends unknown ? Omit<T, "channel"> : never;
export type ToHostBody = Bare<ToHost>;
export type ToFrameBody = Bare<ToFrame>;

const METHODS: ReadonlySet<string> = new Set<Method>(["table", "json", "query", "params", "setParams", "download", "doc", "open", ...ACTION_KINDS]);

function tagged(data: unknown): data is { channel: string; type: string } {
  return typeof data === "object" && data !== null && (data as { channel?: unknown }).channel === CHANNEL;
}

/** A well-formed message from a view frame (the host still checks the sender). */
export function isToHost(data: unknown): data is ToHost {
  if (!tagged(data)) return false;
  const d = data as Record<string, unknown>;
  switch (d.type) {
    case "boot":
    case "ready":
    case "input":
      return true;
    case "status":
      return typeof d.phase === "string";
    case "console":
      return (CONSOLE_LEVELS as readonly unknown[]).includes(d.level) && typeof d.text === "string";
    case "scripted":
      return Number.isInteger(d.id) && Array.isArray(d.steps) && Array.isArray(d.requests);
    case "request": {
      if (!Number.isInteger(d.id) || typeof d.method !== "string" || !METHODS.has(d.method)) return false;
      const a = d.args as Record<string, unknown> | null;
      if (typeof a !== "object" || a === null) return false;
      if (d.method === "table" || d.method === "json") return typeof a.node === "string";
      if (d.method === "query") return typeof a.sql === "string";
      if (d.method === "doc") return typeof a.name === "string";
      if (d.method === "open") return (OPEN_KINDS as readonly unknown[]).includes(a.kind) && typeof a.target === "string";
      if (d.method === "run") return a.nodes === undefined || (Array.isArray(a.nodes) && a.nodes.every((n) => typeof n === "string"));
      if (d.method === "setParams") return typeof a.params === "object" && a.params !== null && !Array.isArray(a.params);
      if (d.method === "download")
        return (
          (typeof a.node === "string") !== (typeof a.sql === "string") &&
          (DOWNLOAD_FORMATS as readonly unknown[]).includes(a.format) &&
          (a.filename === undefined || typeof a.filename === "string")
        );
      return true;
    }
    default:
      return false;
  }
}

export function isToFrame(data: unknown): data is ToFrame {
  return tagged(data) && ["runtime", "load", "response", "changed", "refreshing", "theme", "session", "script"].includes(data.type);
}
