/**
 * The postMessage protocol between a view's sandboxed iframe and the exuvia
 * page that hosts it. Both sides import this module; nothing else crosses
 * the frame boundary.
 *
 * The iframe is `sandbox="allow-scripts allow-forms"` (an opaque origin: no
 * cookies, no token, no same-origin access) with a CSP that forbids every
 * network request and form navigation (`form-action 'none'`), so React
 * `<form onSubmit>` handlers work while actual form submissions cannot leave
 * the frame; every byte it gets, the runtime code included, comes through these
 * messages, and the host only answers for the nodes the view lists in `reads`.
 *
 *   iframe → host   boot                        the frame's bootstrap is listening
 *   host → iframe   runtime {source}            the runtime script; the bootstrap evaluates it
 *   iframe → host   ready                       runtime loaded, send the view
 *   host → iframe   load {view, params, dark, refreshing, session}   compile `view.entry` and render it
 *   iframe → host   request {id, method, args}  table | json | query | params | setParams | download | doc | open
 *                                               | copyLink | share | run | ask (the view's actions)
 *                                               | editable | editableChanges | saveRows | undoRows | applyRows (the tables in `edits`)
 *   host → iframe   response {id, ok, ...}      the answer (Arrow bytes are transferred)
 *   host → iframe   changed {nodes, params}     outputs the view reads were replaced
 *   host → iframe   refreshing {nodes}          read nodes being re-run (live nodes, as the view opens)
 *   host → iframe   runUpdate {run}             status and progress of a tracked `run()` request
 *   host → iframe   agent {turn, news}          the agent's answer to an `ask`, as it comes
 *   host → iframe   tables {tables}             somebody changed these editable tables, or an edit was applied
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

import type { Column, EditColumn, EnteredRow, RowEdit, RowsShown, SavedRow, TableSave, TableState } from "../api";

export const CHANNEL = "exuvia-view/1";

/** One extracted stylesheet in a compiled view bundle (`exuvia/view_bundle.py`). */
export interface CompiledCss {
  path: string;
  source: string;
}

/** Structured compile error returned by Python-side Rolldown. */
export interface CompiledError {
  message: string;
  file?: string | null;
  line?: number | null;
}

/** A view compiled on the server with Rolldown (`GET /api/views/{name}/bundle`). */
export interface CompiledBundle {
  ok: boolean;
  code: string;
  css: CompiledCss[];
  css_warnings?: string[];
  /** 1-based bundle line -> [view source file, 1-based original line]. */
  line_map: Record<string, [string, number]>;
  /** Bare npm specifier -> Tier-1 pre-compiled CJS source. */
  npm: Record<string, string>;
  error?: CompiledError | null;
}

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

/** What the iframe gets to run: the server-compiled bundle and view metadata, nothing else. */
export interface ViewBundle {
  name: string;
  title: string;
  entry: string;
  reads: string[];
  /** The editable tables it may show the editor of; absent: none. */
  edits?: string[];
  /** The project documents it may read (`useDoc`), by short name; absent: none. */
  docs?: string[];
  /** What it may ask the page to do (`actions` in view.json); absent: nothing. */
  actions?: ViewActionEntry[];
  /** Pre-compiled CJS bundle, CSS, line map and Tier-1 npm modules. */
  bundle: CompiledBundle;
}

export type Method =
  | "table"
  | "json"
  | "query"
  | "search"
  | "params"
  | "setParams"
  | "download"
  | "doc"
  | "open"
  | "fileMeta"
  | "filePreview"
  | "fileBytes"
  | "fileDownload"
  | "integrations"
  | "action"
  | "askStop"
  | "askReset"
  | "askRequest"
  | EditMethod
  | ActionKind;

/** What a view asks of the editable tables its view.json names in `edits`. */
const EDIT_METHODS = ["editable", "editableChanges", "saveRows", "undoRows", "applyRows"] as const;
type EditMethod = (typeof EDIT_METHODS)[number];

/** Which of a table's rows: a page of them, those that have `find` in them, `show` as the editor's filter. */
export interface EditableAsk {
  offset: number;
  limit: number;
  find: string;
  show: RowsShown;
}

/** An editable table as a view gets it: how it is declared, where its last save is, and a page of rows. */
export interface EditableData {
  table: string;
  description: string;
  columns: EditColumn[];
  key: string[];
  apply: "auto" | "manual";
  /** The node its rows are about, and the columns shown of it. */
  source: { node: string; columns: Column[]; error: string | null; made_at?: number | null } | null;
  state: TableState;
  rows: { key: EnteredRow; source: Record<string, unknown> | null; row: (SavedRow & { problems?: { column: string | null; message: string }[] }) | null }[];
  total: number;
  counts: Partial<Record<RowsShown, number>>;
  /** Why some of it is not shown to this person, if so. */
  notice: string | null;
  /** Whether this person may change its rows. */
  canEdit: boolean;
}

export interface EditableChanges {
  saves: TableSave[];
  more: boolean;
}

/** A row a view asks to save; `isNew`: refused (`conflict`) when there is one, whoever entered it. */
export type ViewEdit = RowEdit & { isNew?: boolean };

/** What became of a row a view asked to save. */
export interface RowOutcome {
  ok: boolean;
  /** The row as it is now: as saved, or with `conflict` as somebody else left it; null when there is none. */
  row: SavedRow | null;
  /** Why the table doesn't take it, by column; `""` is the row as a whole. */
  errors?: Record<string, string>;
  /** Somebody else changed the row since it was read, so nothing was saved: save again to put this in place of theirs. */
  conflict?: boolean;
  /** The save that changed it, which `undo` takes back; absent: nothing was to change. */
  revision?: number;
  /** The person was asked whether to delete that many rows, and said no. */
  declined?: boolean;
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

/**
 * What a view may ask the page to do, when its view.json lists it in
 * `actions`. The page does each itself (starts the run, writes the
 * clipboard, opens its own dialog), only after a click in the view, and
 * only for someone allowed to: the view itself changes nothing.
 */
export type ActionKind = "copyLink" | "share" | "run" | "openExternal" | "connect" | "ask";
export const ACTION_KINDS: readonly ActionKind[] = ["copyLink", "share", "run", "openExternal", "connect", "ask"];
/** An entry in `view.json`'s `actions` list: a built-in page action or `"action:<name>"` for a declared project action. */
export type ViewActionEntry = ActionKind | `action:${string}`;

/** Outcome of invoking a declared project action (`@exuvia.action`) from a view. */
export type ActionOutcome = "ran" | "declined";

/** Result of `action(name, args)` once the person confirms (or declines) in trusted host UI. */
export interface ActionResult<T = unknown> {
  outcome: ActionOutcome;
  action: string;
  result?: T;
  refreshed?: string[];
}

/** Safe hub OAuth integration status exposed to views that declare the `connect` action (never tokens or emails). */
export interface ViewIntegration {
  id: string;
  name: string;
  description: string;
  connected: boolean;
  expired: boolean;
  needsReconnect: boolean;
}

/** Outcome of a view-initiated `connect(id)` OAuth flow. */
export type ConnectOutcome = "connected" | "declined";

/** Result of `connect(id)` once the person confirms and completes (or declines) OAuth sign-in. */
export interface ConnectResult {
  outcome: ConnectOutcome;
  id: string;
  integration?: ViewIntegration;
}

/** Where a view is shown: Views mode, as an app (`?app=`), pinned on the canvas or in the notebook, or in a timeline post. */
export type Surface = "workbench" | "app" | "canvas" | "timeline" | "chat";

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
  /** For a view with a chat (`ask`), someone who may not use it: they can ask the project's owner for it (`open`), or have (`sent`). Else null. */
  chatRequest: "open" | "sent" | null;
}

export const NO_ACTIONS: Record<ActionKind, boolean> = {
  copyLink: false,
  share: false,
  run: false,
  openExternal: false,
  connect: false,
  ask: false,
};

/** A chart or a table in the agent's answer, with its rows. */
export interface AgentFigure {
  id: string;
  title: string;
  /** The query it was made with. */
  sql: string;
  /** A Vega-Lite spec without its data, which is `rows`; null for a table. */
  chart: Record<string, unknown> | null;
  columns: { name: string; type: string }[];
  rows: Record<string, unknown>[];
  /** There are more rows than these. */
  truncated: boolean;
  /** Why its rows could not be read, if so. */
  error: string | null;
}

/** One thing in the agent's answer: words (Markdown), or a figure. */
export type AgentPart = { type: "text"; text: string } | { type: "figure"; figure: AgentFigure };

/** A message of a view's chat with the agent (`useAgent`). */
export interface AgentMessage {
  id: string;
  role: "user" | "agent";
  /** All its words, as Markdown. */
  text: string;
  /** Its words and figures, in order. */
  parts: AgentPart[];
  /** `working` until the answer is whole; `stopped` and `failed` keep what came before. */
  status: "working" | "done" | "stopped" | "failed";
  /** Why it failed, or could not be asked. */
  error: string | null;
}

/** What the page tells a view of the answer to a message. `step`: what the agent is doing, null when it is thinking or writing. */
export type AgentNews =
  | { type: "text"; text: string }
  | { type: "step"; text: string | null }
  | { type: "figure"; figure: AgentFigure }
  | { type: "end"; status: "done" | "stopped" | "failed"; error: string | null };

/** What a view says is chosen or shown in it, for the agent (`useAgentContext`): JSON values by name. */
export type AgentContext = Record<string, unknown>;

/** The longest a view's agent context may be, as JSON: the choices made in it, not its data. */
export const AGENT_CONTEXT_CHARS = 4000;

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

/** Why `run()` returned: work started, the person declined (only where the project asks before each run), everything was already fresh, or a target is already running. */
export type RunOutcome = "started" | "declined" | "already_fresh" | "already_running";

/** Options for a view's `run()` action. */
export interface RunOptions {
  /** Re-run the target(s) and their required upstream sources even when cached outputs are fresh. */
  refresh?: boolean;
}

/** Object form for calling `run({ nodes?, refresh? })`. */
export interface RunRequestOptions extends RunOptions {
  nodes?: string[];
}

/** What `run()` resolves with: `started` is kept for compatibility; `outcome` distinguishes declined from already_fresh/already_running. */
export interface RunResult {
  outcome: RunOutcome;
  started: string[];
  /** Identifier for tracking this request through queueing, execution, and completion; null when nothing started. */
  requestId: string | null;
  /** The run parameters this request was submitted for (bound to the request even if the view switches parameters mid-run). */
  params: Params;
  /** Whether the request asked to refresh fresh cached outputs and upstream sources. */
  refresh?: boolean;
}

/** Overall lifecycle state of a tracked `run()` request. */
export type RunRequestStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled";

/** Per-node state inside a tracked `run()` request (for nodes the view reads). */
export type RunNodeStatus = "queued" | "running" | "succeeded" | "cached" | "failed" | "skipped" | "cancelled";

/** Progress of a tracked `run()` request across all scheduled runs (including required upstream sources). */
export interface RunProgress {
  completed: number;
  total: number;
  queued: number;
  running: number;
  succeeded: number;
  failed: number;
  cancelled: number;
}

/** Latest application-reported progress for one running authorized node (`exuvia.progress(...)`). */
export interface RunNodeProgress {
  completed: number;
  total: number | null;
  unit: string | null;
  phase: string | null;
  attempt: number;
  updatedAt: number;
}

/** Live state of a tracked `run()` request, bound to the parameters it was submitted with. */
export interface RunRequest {
  id: string;
  status: RunRequestStatus;
  started: string[];
  params: Params;
  refresh: boolean;
  progress: RunProgress;
  nodes: Record<string, RunNodeStatus>;
  /** Latest application progress per authorized read node currently running (`exuvia.progress(...)`). */
  nodeProgress: Record<string, RunNodeProgress>;
  error: string | null;
  startedAt: number;
  finishedAt: number | null;
}

export interface ExternalLinkRef {
  url: string;
  /** Preferred: name of a declared read node containing this URL. */
  node?: string;
  /** Optional column name within `node` containing this URL. */
  column?: string;
}

export interface ExternalLinkResult {
  outcome: "opened" | "cancelled";
  url: string;
  origin: string;
  verified_from_output: boolean;
}

export interface SourceFileMeta {
  $exuvia_file?: string;
  id: string;
  node?: string;
  run_id?: string;
  source_key?: string | null;
  filename: string;
  media_type: string;
  size: number;
  sha256?: string;
  created_at?: number;
}

export interface SourceFileAttachmentMeta {
  id: string;
  filename: string;
  media_type: string;
  size: number;
  sha256?: string;
}

export type SourceFileRef = string | { id?: string; $exuvia_file?: string };

export type SourceFilePreview =
  | { kind: "pdf"; page_count: number; pages: { page: number; text: string }[] }
  | { kind: "word"; blocks: { id: string; type: "heading" | "paragraph" | "table"; level?: number; text?: string; rows?: string[][] }[]; headings: { id: string; level: number; text: string }[] }
  | { kind: "spreadsheet"; format: string; sheets: { name: string; columns: string[]; rows: string[][]; row_count: number; col_count: number; truncated?: boolean }[] }
  | { kind: "presentation"; slide_count: number; slides: { slide: number; title: string; blocks: string[] }[] }
  | { kind: "email"; format: string; headers: { from: string; to: string; cc?: string; date: string; subject: string }; body: string; attachments: SourceFileAttachmentMeta[] }
  | { kind: "image"; media_type: string; width: number | null; height: number | null }
  | { kind: "text"; format: string; encoding?: string; text: string; lines: string[]; line_count: number; headings: { line: number; level: number; text: string }[]; truncated?: boolean }
  | { kind: "fallback"; reason?: string | null };

export interface SourceFilePreviewResponse {
  file?: SourceFileMeta;
  attachment?: SourceFileAttachmentMeta;
  preview: SourceFilePreview;
}

export interface DocumentLocation {
  page?: number;
  sheet?: string;
  cell?: string;
  range?: string;
  slide?: number;
  line?: number;
  section?: string;
  highlight?: string;
  query?: string;
  attachment?: string;
}

export interface DocumentRenderer {
  name: string;
  matches: (file: { id: string; filename: string; media_type: string; size: number }, preview: SourceFilePreview) => boolean;
  render: (ctx: {
    file: { id: string; filename: string; media_type: string; size: number };
    preview: SourceFilePreview;
    location?: DocumentLocation;
    download: () => Promise<void>;
  }) => unknown;
}

export interface RequestArgs {
  table: { node: string };
  json: { node: string };
  query: { sql: string };
  search: { node: string } & SearchOptions;
  params: Record<string, never>;
  setParams: { params: Params };
  /** Save a read node's output (`node`) or a query's whole result (`sql`) as a file. */
  download: { node?: string; sql?: string; format: DownloadFormat; filename?: string };
  /** A project document's Markdown, for a document listed in the view's `docs`. */
  doc: { name: string };
  /** Ask the page to open a node, a view or a document, as a link in a document would. */
  open: { kind: OpenKind; target: string };
  /** Metadata of a versioned source file produced by a read node (#737). */
  fileMeta: { id: string };
  /** Safe structured preview of a versioned source file or one of its nested attachments (#737). */
  filePreview: { id: string; attachment?: string };
  /** Raw bytes (transferred ArrayBuffer) of an authorized file/attachment (e.g. images, #737). */
  fileBytes: { id: string; attachment?: string };
  /** Trigger an authorized download of the original untouched file bytes via the host (#737). */
  fileDownload: { id: string; attachment?: string };
  /** Copy the view's address as an app (with its parameters) to the clipboard. */
  copyLink: Record<string, never>;
  /** Open the project's Share dialog. */
  share: Record<string, never>;
  /** Run read nodes: these, or (none given) those missing or stale for the parameters shown; with `refresh`, re-run fresh targets and required upstream sources too. */
  run: { nodes?: string[]; refresh?: boolean };
  /** Ask the host to open an approved external HTTPS citation in a new tab after trusted confirmation (#738). */
  openExternal: ExternalLinkRef;
  /** Safe status of hub OAuth integrations installed on this hub (requires `"connect"` in `actions`). */
  integrations: Record<string, never>;
  /** Start an OAuth integration connect/reconnect flow in trusted host UI after a click (requires `"connect"` in `actions`). */
  connect: { id: string };
  /** Invoke a declared project action (`actions/<name>.py`) after trusted host confirmation (requires `"action:<name>"` in `actions`). */
  action: { name: string; args?: Record<string, unknown> };
  /** Ask the agent, in the view's own chat; `turn` is the frame's number for the answer, told in `agent` messages. */
  ask: { text: string; turn: number };
  askStop: Record<string, never>;
  askReset: Record<string, never>;
  /** Open the page's request to the owner to let viewers chat. Only from a click. */
  askRequest: Record<string, never>;
  editable: { table: string } & EditableAsk;
  editableChanges: { table: string; before?: number; key?: EnteredRow };
  /** Save rows as the person looking. Only once they have clicked or typed in the view. */
  saveRows: { table: string; edits: ViewEdit[] };
  undoRows: { table: string; revision: number };
  applyRows: { table: string };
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
  /** Ranked hits from a searchable node (`search=...`). */
  search: SearchResult;
  params: ParamsState;
  setParams: ParamsState;
  download: null;
  doc: DocText;
  open: null;
  fileMeta: SourceFileMeta;
  filePreview: SourceFilePreviewResponse;
  fileBytes: { bytes: ArrayBuffer; media_type: string };
  fileDownload: null;
  /** The address copied. */
  copyLink: string;
  share: null;
  /** What became of the run request: distinct outcome, started nodes (kept for compatibility), requestId when work started, and bound params. */
  run: RunResult;
  openExternal: ExternalLinkResult;
  integrations: ViewIntegration[];
  connect: ConnectResult;
  action: ActionResult;
  ask: null;
  askStop: null;
  askReset: null;
  askRequest: null;
  editable: EditableData;
  editableChanges: EditableChanges;
  /** What became of each, in the order they came. */
  saveRows: RowOutcome[];
  /** `ok` false: some of its rows were changed again since. */
  undoRows: { ok: boolean };
  applyRows: null;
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
  // What the view tells the agent of itself (useAgentContext); null: nothing any more.
  | { channel: typeof CHANNEL; type: "context"; context: AgentContext | null }
  // Someone clicked, typed or scrolled in the view: the page can't see input in a frame (awake.ts).
  | { channel: typeof CHANNEL; type: "input" };

export type ToFrame =
  | { channel: typeof CHANNEL; type: "runtime"; source: string }
  | { channel: typeof CHANNEL; type: "load"; view: ViewBundle; params: ParamsState; dark: boolean; refreshing?: string[]; session?: ViewSession }
  | { channel: typeof CHANNEL; type: "response"; id: number; ok: true; result: unknown }
  | { channel: typeof CHANNEL; type: "response"; id: number; ok: false; error: string }
  | { channel: typeof CHANNEL; type: "changed"; nodes: string[]; params: ParamsState }
  | { channel: typeof CHANNEL; type: "refreshing"; nodes: string[] }
  | { channel: typeof CHANNEL; type: "runUpdate"; run: RunRequest }
  | { channel: typeof CHANNEL; type: "agent"; turn: number; news: AgentNews }
  | { channel: typeof CHANNEL; type: "tables"; tables: string[] }
  | { channel: typeof CHANNEL; type: "theme"; dark: boolean }
  | { channel: typeof CHANNEL; type: "session"; session: ViewSession }
  | { channel: typeof CHANNEL; type: "script"; id: number; steps: ViewStep[] };

/** Distributes `Omit` over a union, so each member keeps its own fields. */
type Bare<T> = T extends unknown ? Omit<T, "channel"> : never;
export type ToHostBody = Bare<ToHost>;
export type ToFrameBody = Bare<ToFrame>;

const METHODS: ReadonlySet<string> = new Set<Method>([
  "table",
  "json",
  "query",
  "search",
  "params",
  "setParams",
  "download",
  "doc",
  "open",
  "fileMeta",
  "filePreview",
  "fileBytes",
  "fileDownload",
  "integrations",
  "action",
  "askStop",
  "askReset",
  "askRequest",
  ...EDIT_METHODS,
  ...ACTION_KINDS,
]);

function tagged(data: unknown): data is { channel: string; type: string } {
  return typeof data === "object" && data !== null && (data as { channel?: unknown }).channel === CHANNEL;
}

/** Whether a context is JSON of the size allowed: a frame can send anything structured cloning takes. */
function fits(context: unknown): boolean {
  try {
    return JSON.stringify(context).length <= AGENT_CONTEXT_CHARS;
  } catch {
    return false;
  }
}

const isObject = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
const isCount = (v: unknown) => Number.isSafeInteger(v) && (v as number) >= 0;

/** A row to save, as `saveRows` takes it (the server checks its values). */
const isEdit = (e: unknown) =>
  isObject(e) &&
  isObject(e.key) &&
  isCount(e.base) &&
  (e.set === undefined || isObject(e.set)) &&
  (e.unset === undefined || (Array.isArray(e.unset) && e.unset.every((c) => typeof c === "string"))) &&
  (e.delete === undefined || typeof e.delete === "boolean") &&
  (e.isNew === undefined || typeof e.isNew === "boolean");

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
    case "context":
      return d.context === null || (typeof d.context === "object" && !Array.isArray(d.context) && fits(d.context));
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
      if (d.method === "search")
        return (
          typeof a.node === "string" &&
          typeof a.q === "string" &&
          (a.phrase === undefined || typeof a.phrase === "boolean") &&
          (a.limit === undefined || (typeof a.limit === "number" && Number.isInteger(a.limit) && a.limit >= 1 && a.limit <= 200)) &&
          (a.snippets === undefined || typeof a.snippets === "boolean") &&
          (a.filters === undefined || a.filters === null || (typeof a.filters === "object" && !Array.isArray(a.filters)))
        );
      if ((EDIT_METHODS as readonly string[]).includes(d.method)) {
        if (typeof a.table !== "string") return false;
        if (d.method === "editable")
          return isCount(a.offset) && isCount(a.limit) && typeof a.find === "string" && ["all", "missing", "entered", "unmatched"].includes(a.show as string);
        if (d.method === "editableChanges") return (a.before === undefined || isCount(a.before)) && (a.key === undefined || isObject(a.key));
        if (d.method === "saveRows") return Array.isArray(a.edits) && a.edits.length <= 2000 && a.edits.every(isEdit);
        return d.method === "applyRows" || isCount(a.revision);
      }
      if (d.method === "doc") return typeof a.name === "string";
      if (d.method === "open") return (OPEN_KINDS as readonly unknown[]).includes(a.kind) && typeof a.target === "string";
      if (d.method === "openExternal")
        return (
          typeof a.url === "string" &&
          a.url.trim().length > 0 &&
          (a.node === undefined || typeof a.node === "string") &&
          (a.column === undefined || typeof a.column === "string")
        );
      if (d.method === "ask") return typeof a.text === "string" && isCount(a.turn);
      if (d.method === "connect") return typeof a.id === "string" && a.id.trim().length > 0;
      if (d.method === "fileMeta") return typeof a.id === "string" && a.id.trim().length > 0;
      if (d.method === "filePreview" || d.method === "fileBytes" || d.method === "fileDownload")
        return typeof a.id === "string" && a.id.trim().length > 0 && (a.attachment === undefined || typeof a.attachment === "string");
      if (d.method === "run")
        return (
          (a.nodes === undefined || (Array.isArray(a.nodes) && a.nodes.every((n) => typeof n === "string"))) &&
          (a.refresh === undefined || typeof a.refresh === "boolean")
        );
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
  return tagged(data) && ["runtime", "load", "response", "changed", "refreshing", "runUpdate", "agent", "tables", "theme", "session", "script"].includes(data.type);
}
