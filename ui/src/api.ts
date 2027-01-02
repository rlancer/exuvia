import type { SqlDictionary, SqlTable } from "./sqlComplete";
import type { Asked, AskedState, SavedEvent, Shown, Usage } from "./chat";
import type { OnScreen } from "./onScreen";
import type { CompiledBundle, RequestSeen, SearchResult, SourceFilePreviewResponse, StepResult, ViewActionEntry, ViewStep } from "./views/protocol";
import { noteAnswer } from "./session";
import { APP_HOST } from "./appHost";
import { runAllowed } from "./runGate";
import { apiFetch, needsServer, SNAPSHOT } from "./snapshot";

export type State = "fresh" | "stale" | "new" | "failed" | "error" | "queued" | "running";

/** What the query and data routes answer with when asked: an Arrow IPC stream (decoded by arrow.ts). */
export const ARROW_STREAM = "application/vnd.apache.arrow.stream";

function isArrow(res: Response): boolean {
  return (res.headers.get("Content-Type") ?? "").toLowerCase().startsWith(ARROW_STREAM);
}

/** Arrow's decoder (apache-arrow, 400 kB) is fetched with the first table read, not with the page. */
const arrow = () => import("./arrow");

export interface Column {
  name: string;
  type: string;
  /** In a node's schema, for an output of a node with several: the rows a table output has. */
  rows?: number | null;
}

/** Live application progress reported by a running Python node (`exuvia.progress(...)`). */
export interface RunProgressSnapshot {
  completed: number;
  total: number | null;
  unit: string | null;
  phase: string | null;
  attempt: number;
  seq: number;
  updated_at: number;
}

export interface RunRow {
  id: string;
  node: string;
  /** Where its last attempt ran: `server`, `executor`, `pool:<name>`, `runner:<label>`, `database` (exuvia/workspace.py). */
  boundary?: string | null;
  batch_id?: string;
  trigger: string;
  status: string;
  queued_at: number;
  started_at?: number | null;
  finished_at?: number | null;
  rows?: number | null;
  error?: string | null;
  log?: string;
  artifact_id?: string | null;
  /** Current or latest attempt number (1-indexed) while running or retrying. */
  attempt?: number | null;
  /** Live application progress while running (`exuvia.progress(...)`), null otherwise. */
  progress?: RunProgressSnapshot | null;
  /** The signed-in person who started it, or whose run cascaded into it. */
  started_by?: string | null;
  /** Delegated schedule: the person who authorized the scheduled run (separate from trigger). */
  authorized_by?: string | null;
  /** Delegated schedule: the authorizing user's stable hub ID. */
  authorized_by_user?: string | null;
}

/** `POST /api/run`: the targets asked for, the batch created (null when nothing needed running), and its queued run IDs. */
export interface RunBatchResponse {
  ok: boolean;
  targets: string[];
  params: Record<string, unknown>;
  batch_id: string | null;
  run_ids: Record<string, string>;
  started: string[];
}

/** Who can view a project's saved outputs, for delegated schedule warnings (#576). */
export type ScheduleVisibility = {
  shared: boolean;
  general: string;
  owner: { id: string; name: string; email: string | null } | null;
  members: { principal: string; id: string | null; name: string; email: string | null; role: string }[];
  active_links: number;
  group: { id: string; name: string; shared: boolean } | null;
  policy?: "off" | "private";
  enforceable?: boolean;
  policy_error?: string | null;
  admin_access?: string;
  summary: string;
  warning: string | null;
};

/** Optional delegated schedule authorization for one scheduled node (#576). */
export type ScheduleAuthorization = {
  node: string;
  status: "none" | "active" | "paused";
  reason: "revoked" | "user_disabled" | "access_lost" | "policy_violation" | null;
  message: string | null;
  reauthorize_hint: string | null;
  authorized_by: { id: string; name: string; email: string | null } | null;
  authorized_at: number | null;
  revoked_at: number | null;
  revoked_by: string | null;
  approved_code_hash: string | null;
  current_code_hash: string;
  covered_files: string[];
  changed_files: string[];
  visibility: ScheduleVisibility;
};

/** One scheduled node in `GET /api/schedule`; times are Unix seconds. */
export type ScheduleRow = {
  name: string;
  cron: string;
  /** `code` (the node's file) or `config` (exuvia.json `schedules`). */
  source: string | null;
  paused: boolean;
  overlap: string;
  /** Null while paused or while its code is broken. */
  next: number | null;
  upcoming: number[];
  /** Its latest run started by the clock. */
  last: RunRow | null;
  /** What a new output from it re-runs. */
  cascades: string[];
  state: State | null;
  parse_error: string | null;
  /** Optional delegated identity authorization for this scheduled node. */
  authorization?: ScheduleAuthorization;
};

/** A live node in `GET /api/schedule`: it runs when a view that depends on it opens. */
export type LiveRow = {
  name: string;
  /** 0: every open; else the seconds an output stays recent enough. */
  live: number;
  views: string[];
  last: RunRow | null;
  state: State | null;
};

/** `GET /api/schedule`: when the graph runs by itself. */
export interface ScheduleState {
  /** The clock crons are read on; null is the server's local time. */
  timezone: string | null;
  scheduler: "internal" | "external";
  /** True when the server identifies signed-in users and supports delegated schedules. */
  can_authorize?: boolean;
  /** True when external-service run identity assertions are enabled on the hub. */
  run_identity_enabled?: boolean;
  /** Delegated output visibility policy (`off` or `private`). */
  output_policy?: "off" | "private";
  /** Summary of saved restricted delegated outputs (blocks wider sharing until cleared). */
  restricted_outputs?: {
    has_data: boolean;
    runs: number;
    state_nodes: string[];
    posts: number;
  };
  nodes: ScheduleRow[];
  live: LiveRow[];
}

/** One part of a project's `.exuvia/` folder in `GET /api/storage`. */
export type StoragePart = { key: string; label: string; bytes: number; files: number };

/** One node's stored outputs in `GET /api/storage`; sizes are bytes. */
export type StorageNode = {
  name: string;
  /** False for a node that was deleted but whose outputs are still kept. */
  exists: boolean;
  partitioned: boolean;
  runs: number;
  /** Every local output file on disk, current or from an earlier run. */
  files: number;
  bytes: number;
  /** The local files its latest output (for each parameter set) reads. */
  current_files: number;
  current_bytes: number;
  local_files: number;
  local_bytes: number;
  /** What S3 has of its outputs (survives local cache eviction): not a failed or pending upload. With no S3, every recorded output. */
  durable_files: number;
  durable_bytes: number | null;
  durable_bytes_complete: boolean;
  unknown_size_files: number;
  durable_current_files: number;
  durable_current_bytes: number | null;
  durable_current_complete: boolean;
  durable_earlier_files: number;
  durable_earlier_bytes: number | null;
  durable_earlier_complete: boolean;
  uploaded_files: number;
  pending_files: number;
  failed_files: number;
  local_only_files: number;
  unaccounted_files: number;
  evictable_files: number;
  evictable_bytes: number;
  /** Copyable S3 prefix for this node when permitted, else null. */
  prefix_uri: string | null;
  parquet_bytes: number;
  /** The Parquet files' column data before compression, and after. */
  uncompressed_bytes: number;
  compressed_bytes: number;
  /** Rows in its current Parquet output(s). */
  rows: number;
  /** Files by kind: parquet, json, multi (a zip of several), other. */
  kinds: Record<string, number>;
  objects: StorageObject[];
  objects_total: number;
};

export type StorageObject = {
  path: string;
  file: string;
  kind: string;
  current: boolean;
  status: "uploaded" | "failed" | "pending" | "local_only" | "unaccounted";
  bytes: number | null;
  cached: boolean;
  cached_bytes: number;
  evictable: boolean;
  uri: string | null;
  parts: { name: string; kind: string; bytes: number | null; uri: string }[] | null;
  partitions: string[] | null;
  /** When the run that wrote it finished; null for a partition's file. */
  finished_at: number | null;
  error: string | null;
  attempted_at: number | null;
};

export type StorageAttention = {
  node: string;
  exists: boolean;
  failed: number;
  pending: number;
  unaccounted: number;
  local_only: number;
  errors: { path: string; file: string; error: string; attempted_at: number; cached: boolean }[];
};

/** A partitioned output's files against its compaction limit, in `GET /api/storage`. */
export type StoragePartitioned = {
  node: string;
  params_key: string;
  version: number;
  partitions: number;
  files: number;
  /** Files holding more than one partition: what compaction made. */
  merged_files: number;
  /** Years (or one group for values that aren't dates): one file each once compacted. */
  periods: number;
  /** It compacts once it has more files than this. */
  limit: number;
  /** Chunks earlier versions read and this one does not: kept, never deleted. */
  superseded_files: number;
  chunk_files: {
    file: string;
    path: string;
    artifact_id: string;
    partitions: string[];
    bytes: number | null;
    cached: boolean;
    status: string;
    uri: string | null;
  }[];
};

export interface StorageVerifyResult {
  checked_at: number;
  scope: "metadata";
  description: string;
  status: "ok" | "missing" | "mismatch" | "permission_denied" | "unavailable" | "not_configured" | "error";
  checked: number;
  total_expected: number;
  present: number;
  missing: number;
  permission_errors: number;
  unavailable_errors: number;
  size_mismatches: number;
  bytes: number;
  error: string | null;
  items: {
    node: string;
    path: string;
    file: string;
    uri: string | null;
    status: string;
    expected_bytes: number | null;
    remote_bytes: number | null;
    error: string;
  }[];
}

/** `GET /api/storage`: durable S3 storage, upload status, local output cache and other local files. */
export interface StorageState {
  generated_at: number;
  primary_store: "s3" | "local";
  total_bytes: number;
  code: { bytes: number; files: number };
  state: StoragePart[];
  other_local: (StoragePart & { rebuildable: boolean })[];
  local_cache: {
    files: number;
    bytes: number;
    evictable_files: number;
    evictable_bytes: number;
    pinned_files: number;
    pinned_bytes: number;
    grace_seconds: number | null;
  };
  uploads: {
    uploaded: number;
    pending: number;
    failed: number;
    local_only: number;
    unaccounted: number;
    untracked_local: number;
    attention: StorageAttention[];
  };
  memory_cache: {
    direct_s3: boolean;
    duckdb: {
      connections: number;
      bytes: number;
      files: number;
      remote_bytes: number;
      remote_files: number;
      local_bytes: number;
      local_files: number;
    };
    objects: {
      entries: number;
      bytes: number;
      budget: number;
      total_bytes: number;
      hits: number;
      misses: number;
      evictions: number;
    };
  };
  outputs: {
    files: number;
    bytes: number;
    current_files: number;
    current_bytes: number;
    by_kind: Record<"parquet" | "json" | "multi" | "other", { files: number; bytes: number }>;
  };
  parquet: {
    files: number;
    bytes: number;
    uncompressed_bytes: number;
    compressed_bytes: number;
    rows: number;
    row_groups: number;
    codecs: { codec: string; bytes: number }[];
  };
  nodes: StorageNode[];
  partitioned: StoragePartitioned[];
  compact_after: number;
  remote: {
    configured: boolean;
    uploaded: number;
    missing: number;
    show_uris: boolean;
    can_verify: boolean;
    prefix_uri: string | null;
    direct_read: boolean;
    durable: {
      files: number;
      bytes: number | null;
      bytes_complete: boolean;
      unknown_files: number;
      current_files: number;
      current_bytes: number | null;
      current_bytes_complete: boolean;
      earlier_files: number;
      earlier_bytes: number | null;
      earlier_bytes_complete: boolean;
    };
  };
  database: { kind: string; in_project: boolean; bytes: number | null; rows: Record<string, number> };
}

export interface GraphNode {
  name: string;
  kind: "python" | "sql";
  store?: "parquet" | "view";
  path: string;
  deps: string[];
  description: string;
  cascade: boolean;
  chart: Record<string, unknown> | null;
  tags: string[];
  /** The stage (stage) it is in on the canvas: exuvia.json `stages`. */
  stage?: string | null;
  parse_error: string | null;
  line: number;
  state: State;
  reason: string | null;
  rows: number | null;
  /** A table's columns; for `multi`, one entry per part (`type` is `table` or `json`). */
  schema: Column[] | null;
  output_kind: "table" | "json" | "multi" | "pickle" | "none" | null;
  artifact_id: string | null;
  code_hash: string;
  finished_at: number | null;
  last_run: RunRow | null;
  /** Live application progress while the node is running (`exuvia.progress(...)`). */
  progress?: RunProgressSnapshot | null;
  schedule: { cron: string; paused: boolean; next: number | null } | null;
  /** Re-run when a view that depends on it is opened: null when not live, else the seconds an output stays recent enough. */
  live?: number | null;
  /** The column a partitioned node's output is split by: each run replaces the partitions it returns. */
  partition_by?: string | null;
  /** The columns that identify a row: every output is checked to hold no null in them and no key twice. */
  key?: string[];
  /** What a run whose rows repeat a key does: fail ("error") or keep the last row per key. */
  on_duplicate?: "error" | "last";
  /** A partitioned node's runs update or insert rows by key instead of replacing the partitions they return. */
  merge?: boolean;
  /** The last run failed importing something not installed: the package that likely provides it. */
  missing_package?: { module: string; package: string } | null;
  /** Its output is uploaded with `exuvia push`, never computed here. */
  push?: boolean;
  /** A folder of files people upload (folders.ts): its rows are the files. */
  files?: boolean;
  /** A table people fill in (tables.ts): its rows are what they entered. */
  editable?: { rows_from: string | null; apply: "auto" | "manual" } | null;
  /** Its newest post to the timeline from a run exuvia started (`at`, epoch seconds) and how many it has; null: none. */
  posted?: { at: number; count: number } | null;
}

export interface HelperFile {
  path: string;
  used_by: string[];
}

/** A project document (`GET /api/docs`): README.md or Markdown under docs/ (exuvia/workspace.py `docs`). */
export interface ProjectDoc {
  path: string;
  /** As `[[doc:…]]` names it: `README`, `plan`, `research/notes`. */
  name: string;
  /** Its first `#` heading, else its name. */
  title: string;
  bytes: number;
}

/** The files a project lists its packages in: Python's for nodes, npm's for views. */
export type ManifestPath = "pyproject.toml" | "package.json";

/** One requirement in the project's pyproject.toml, and what is installed for it. */
export interface PackageRow {
  requirement: string;
  name: string;
  version: string | null;
  /** `project`: installed for this project; `exuvia`: comes with exuvia itself. */
  source: "project" | "exuvia" | null;
}

/** Packages the agent asked for, waiting for a person to approve them. */
export interface PackageRequest {
  id: number;
  packages: string[];
  reason: string;
  origin: string;
  at: number;
}

/** `GET /api/packages`: the project's packages (exuvia/packages.py Packages.state). */
export interface PackagesState {
  status: "none" | "pending" | "installing" | "ready" | "failed" | "remote";
  error: string | null;
  packages: PackageRow[];
  installed: number;
  log: string;
  requests: PackageRequest[];
  agent: "ask" | "install" | "off";
  manifest: string | null;
}

/** One npm package the project's views may import, from its package.json. */
export interface NpmPackage {
  name: string;
  /** As package.json has it: an exact version, or a range such as `^4.1.0`. */
  version: string;
  exact: boolean;
}

/** `GET /api/npm`: the npm packages for views (exuvia/npm.py Npm.state). */
export interface NpmState {
  packages: NpmPackage[];
  /** Why package.json could not be read. */
  error: string | null;
  /** What every view has without adding it. */
  builtins: string[];
  /** Where the modules are fetched from. */
  cdn: string;
  /** The text of package.json; null when the project has none. */
  manifest: string | null;
}

/** One of the project's environment variables (`GET /api/env`; exuvia/envvars.py).
 * A secret's `value` is always null: it is never sent back once saved. */
export type EnvVar = {
  name: string;
  secret: boolean;
  value: string | null;
  /** False for a secret this server cannot decrypt (its key is gone): it has to be entered again. */
  readable: boolean;
  /** True when agents may not propose changes to this plain variable via request_env (#609). */
  locked?: boolean;
  updated_at: number | null;
  updated_by: string | null;
};

/** A request to set a secret, from the agent or an MCP client (`request_secret`): its name and why, never a value. */
export type EnvRequest = { name: string; reason: string; origin: string; at: number };

/** A proposed new value for a plain variable, from the agent or an MCP client (`request_env`),
 * waiting for a person to approve it: nothing changes until they do. */
export type EnvChange = {
  name: string;
  /** The proposed value. */
  value: string;
  /** Its value now; null when it is not set. */
  current: string | null;
  /** Where the value now comes from, when not the project's own: approving sets the project's, which replaces it. */
  source?: "group" | "hub";
  reason: string;
  origin: string;
  at: number;
};

/** A variable a hub project gets from its group or from the hub itself (exuvia/groups.py), read-only here. */
export type InheritedVar = EnvVar &
  (
    | { source: "group"; group: GroupRef }
    | { source: "hub"; restricted?: boolean; integration?: string }
  ) & {
    /** A closer layer sets the same name and wins: the project, or for a hub variable the project's group. */
    overridden: boolean;
  };

/** A hub group, as a project or a variable names it. */
export type GroupRef = { id: string; name: string };

/** `GET /api/env`: the project's own variables, the requests to set one that
 * wait, and on a hub the group the project is in and what it and the hub give. */
export type EnvState = {
  variables: EnvVar[];
  requests: EnvRequest[];
  /** Proposed changes to plain variables waiting for approval (a project's only). */
  changes?: EnvChange[];
  group?: GroupRef | null;
  inherited?: InheritedVar[];
};

/** A view's state for one parameter set, derived from the nodes it reads. */
export type ViewState = "ready" | "missing" | "stale" | "error";

/** One named output of a node that returns several (`output_kind: "multi"`). */
export interface OutputPart {
  name: string;
  kind: "table" | "json";
  rows: number | null;
}

/** One node a view reads, and the output the view would show now. */
export interface ViewOutput {
  node: string;
  state: State;
  artifact_id: string | null;
  kind: GraphNode["output_kind"];
  /** For `kind: "multi"`: its parts, read as `node.part`. */
  parts?: OutputPart[];
}

/** A folder under views/: custom UI that only reads node outputs. */
export interface ProjectView {
  name: string;
  path: string;
  title: string;
  description: string;
  runtime: "react";
  entry: string;
  reads: string[];
  /** The editable tables whose rows people change in it (`useEditable`, `<EditableTable>`): `edits` in its view.json. */
  edits?: string[];
  /** The project documents it shows the text of (`useDoc`), by short name: `README`, `plan`. */
  docs?: string[];
  /** What it may ask the page to do (`copyLink`, `share`, `run`, `openExternal`, `connect`, `ask`, or `action:<name>`): `actions` in its view.json. */
  actions?: ViewActionEntry[];
  /** Pinned on the canvas, rendered live in a card this size; null: a small card under what it reads. */
  canvas?: { width: number; height: number } | null;
  files: string[];
  hash: string;
  parse_error: string | null;
  state: ViewState;
  reason: string | null;
  outputs: ViewOutput[];
  /** The live nodes it depends on (`live=True`): opening the view re-runs them (`api.refreshView`). */
  live: string[];
  /** What a browser saw rendering this version (`api.reportView`); null: no page has rendered it yet. */
  browser?: { phase: ViewReport["phase"]; error: string | null; file: string | null; line?: number | null; at: number } | null;
}

export interface ProjectActionParam {
  name: string;
  type: string;
  required: boolean;
  default: unknown;
}

export interface ProjectAction {
  name: string;
  path: string;
  description: string;
  params: ProjectActionParam[];
  confirm: string | null;
  human_only: boolean;
  refreshes: string[];
  timeout: number;
  parse_error: string | null;
  line: number;
}

/** A replay of the graph over one parameter's values (`GET /api/backfill`, `backfill` events). */
export interface Backfill {
  id: string;
  param: string;
  values: unknown[];
  done: number;
  failed: unknown[];
  current: unknown;
  state: "running" | "done" | "failed" | "cancelled";
  error: string | null;
  started_at: number;
  finished_at: number | null;
}

/** `POST /api/views/{name}/report`: rendered, or where it failed. */
export interface ViewReport {
  hash: string;
  phase: "rendered" | "compile" | "runtime";
  error?: string;
  file?: string;
  line?: number;
}

/** One line of a view's console, or an error it threw (`phase`), `ms` after its frame loaded. */
export interface ViewLogEntry {
  level: "debug" | "log" | "info" | "warn" | "error";
  text: string;
  file?: string;
  line?: number;
  ms: number;
  phase?: "compile" | "runtime";
}

/** `POST /api/views/{name}/log`: what one frame (`render`, an id the page makes up) of this version wrote to its console. */
export interface ViewLog {
  hash: string;
  render: string;
  entries: ViewLogEntry[];
}

/**
 * A script the server wants replayed in a view (the agent's `interact_view`),
 * as the page that takes it gets it (`POST /api/views/{name}/tasks/{id}/claim`):
 * the steps, the size of the frame to load the view in, and its theme (null:
 * the page's own).
 */
export interface ViewTask {
  id: string;
  view: string;
  steps: ViewStep[];
  width: number;
  height: number;
  dark: boolean | null;
}

/** `POST /api/views/{name}/tasks/{id}/result`: what the script did, or why it was not run (`error`), with the console of the frame it ran in. */
export interface ViewTaskResult {
  error?: string;
  steps?: StepResult[];
  requests?: RequestSeen[];
  console: ViewLogEntry[];
  dark: boolean;
}

/** `POST /api/views/{name}/refresh`: the view's live nodes, those re-run now, and why the others were not. */
export interface ViewRefresh {
  live: string[];
  started: string[];
  skipped: Record<string, string>;
}

/** A declared run parameter and its value in the requested parameter set. */
export interface ProjectParam {
  name: string;
  type: "date" | "string" | "number" | "boolean";
  default: unknown;
  description?: string;
  value: unknown;
}

/** A stage of the graph on the canvas (exuvia.json `stages`): nodes drawn in one region that collapses into a card. */
export interface NodeStage {
  name: string;
  title: string;
  description: string;
  nodes: string[];
  /** Nodes it names that do not exist. */
  missing: string[];
  problem: string | null;
}

export interface Project {
  /** Its folder, and on a hub its URL: what stays when it is renamed. What this browser keeps for the project goes by it. */
  id: string;
  name: string;
  /** What it is about, as its settings say; empty when they don't. */
  description?: string;
  tags?: string[];
  root: string;
  params: ProjectParam[];
  nodes: GraphNode[];
  views: ProjectView[];
  actions?: ProjectAction[];
  stages?: NodeStage[];
  /** The files its packages are listed in, those there are. */
  manifests?: ManifestPath[];
}

/** `GET /api/views/{name}`: a view with every file's source. */
export interface ViewSources extends ProjectView {
  manifest: Record<string, unknown> | null;
  sources: { path: string; source: string }[];
}

/** A post's view, as it was posted (`GET /api/timeline/{id}`, exuvia/timeline.py `public`). */
export interface PostViewSummary {
  name: string;
  title: string;
  /** Why it can't be shown: no such view then, or a broken manifest. */
  problem: string | null;
  /** Per node it reads, the run it shows and that node's state when it was posted. */
  outputs: Record<string, { run_id: string | null; state: State | null }>;
  /** Read nodes that were not fresh (or had no output) when it was posted. */
  not_fresh: string[];
}

/** What a node published with `exuvia.post` (exuvia/timeline.py). */
export interface Post {
  id: string;
  run_id: string;
  node: string;
  seq: number;
  trigger: string;
  params: Record<string, unknown>;
  started_by: string | null;
  /** Epoch seconds. */
  created_at: number;
  markdown: string;
  /** From a run someone asked for (by hand, the agent, the API), hidden unless asked for. */
  by_hand: boolean;
  view: PostViewSummary | null;
  /** The stage its node is in, when it is in one. */
  stage?: string | null;
}

/** `GET /api/timeline`: a page of posts, newest first. */
export interface TimelinePage {
  posts: Post[];
  more: boolean;
  /** Each node's number of posts, and how many are hidden for coming from runs someone asked for. */
  counts: { nodes: Record<string, number>; nodes_by_hand: Record<string, number>; by_hand: number; total: number } | null;
}

/** `GET /api/views/{name}/bundle`: a server-compiled view bundle (`exuvia/view_bundle.py`). */
export interface ViewBundleResponse extends CompiledBundle {
  name: string;
  title: string;
  entry: string;
  reads: string[];
  docs?: string[];
  actions?: ViewActionEntry[];
  hash: string;
}

/** A view at pinned files and runs (exuvia/timeline.py, `render_snapshot`): a post's, or one shown in the agent's chat. */
export interface ViewSnapshot {
  name: string;
  title: string;
  description: string;
  entry: string;
  reads: string[];
  docs?: string[];
  actions?: ViewActionEntry[];
  hash: string;
  outputs: (ViewOutput & { run_id: string | null })[];
  params: Record<string, unknown>;
  sources: { path: string; source: string }[];
  bundle?: CompiledBundle | null;
  problem: string | null;
}

/** `GET /api/timeline/{id}/view`. */
export interface PostView extends ViewSnapshot {
  post: string;
  created_at: number;
}

/** A node's output as a view reads it: Arrow bytes of a table, or a JSON value. */
export type ViewData = { kind: "table"; arrow: ArrayBuffer } | { kind: "json"; value: unknown } | { kind: null };

/** One saved version of a code file (`GET /api/code/revisions`; exuvia/store.py code_revisions). */
export interface CodeRevision {
  /** 32 hex characters, time-ordered (exuvia/store.py); a string, never a number. */
  id: string;
  /** Project-relative, e.g. `nodes/prices.py` or `views/board/App.tsx`. */
  path: string;
  node: string | null;
  view: string | null;
  /** The text's content hash; null when this revision deleted the file. */
  hash: string | null;
  /** What saved it: `ui`, `agent`, `api`, `file`, `template`, `restore`, `load`, `import`, … */
  origin: string;
  author: string | null;
  /** Unix seconds. */
  saved_at: number;
  /** This version is the file's text now. */
  current: boolean;
}

/** A name for the whole project's code at one save (`GET /api/code/tags`; exuvia/store.py code_tags). */
export interface CodeTag {
  name: string;
  /** The revision it was made at: every file's latest revision up to this one is the tag's. */
  revision: string;
  message: string | null;
  author: string | null;
  /** Unix seconds. */
  created_at: number;
  /** When the tagged revision was saved. */
  saved_at: number | null;
  /** How many files it holds, and how many differ from the code now (changed, deleted or added since). */
  files: number;
  changed_since: number;
}

/** One file of a tag beside the file now (`GET /api/code/tags/{name}`). */
export interface TagFile {
  path: string;
  node: string | null;
  view: string | null;
  /** Its version at the tag; null for a file `added` since. */
  hash: string | null;
  revision: string | null;
  saved_at: number | null;
  /** Its text now; null when it is `deleted` since. */
  current_hash: string | null;
  status: "same" | "changed" | "deleted" | "added";
}

export interface Preview {
  kind: "table" | "json" | "multi" | "pickle" | "none" | null;
  /** For `kind: "multi"`: the parts, each read with `part`. */
  parts?: OutputPart[];
  columns?: Column[];
  rows?: unknown[][];
  total?: number | null;
  value?: unknown;
  /** The run that made it: what later pages of the same output are asked of (`api.rows`). */
  run_id?: string;
}

/** A table output's column, with what its Parquet footers say of it (null where they don't say). */
export type ColumnStats = {
  name: string;
  type: string;
  nulls: number | null;
  min: unknown;
  max: unknown;
  /** On disk (compressed), and before compression. */
  bytes: number;
  uncompressed_bytes: number;
};

/** A table output's overview, read from its Parquet footers alone: GET /api/nodes/{name}/stats. */
export interface TableStats {
  kind: "table";
  rows: number;
  files: number;
  row_groups: number;
  bytes: number;
  uncompressed_bytes: number;
  compression: string[];
  created_by: string[];
  columns: ColumnStats[];
}

/**
 * Where this page's project API lives. `exuvia serve` serves one project at
 * `/` with its API at `/api`; a hub serves each project's workbench at
 * `/p/<id>/` with its API at `/p/<id>/api`. An app's own host (appHost.ts)
 * serves the app at `/`, says which project it is in a meta tag, and passes
 * that project's `/p/<id>/api` through.
 */
/** The hub project this page is the workbench (or an app) of, or null under `exuvia serve`. */
export const HUB_PROJECT = (() => {
  if (APP_HOST) return APP_HOST.project;
  const m = typeof location === "undefined" ? null : /^\/p\/([^/]+)\//.exec(location.pathname);
  return m ? decodeURIComponent(m[1]) : null;
})();

export const API_BASE = HUB_PROJECT ? `/p/${encodeURIComponent(HUB_PROJECT)}/api` : "/api";

/** A project API path written as `/api/...`, resolved against {@link API_BASE}. */
export const apiUrl = (path: string) => (path.startsWith("/api/") ? API_BASE + path.slice(4) : path);

/** An error answer, with the server's own message and the HTTP status. */
export class ApiError extends Error {
  /** The answer's `detail` when it is more than a message (a save's conflict: what the file is now). */
  constructor(message: string, readonly status: number, readonly detail?: unknown) {
    super(message);
  }
}

/**
 * Send one request to a project API path; an error answer is thrown as an {@link ApiError}.
 * Code it changes is recorded as saved from the `ui` (the revision's `origin`), not `api`.
 */
/** A document's path in a URL: each part escaped, the slashes kept. */
const docUrl = (path: string) => path.split("/").map(encodeURIComponent).join("/");

function send(method: string, url: string, body?: unknown, accept?: string): Promise<Response> {
  return sendTo(method, apiUrl(url), body, accept, undefined, UI_ORIGIN);
}

/** The `X-Exuvia-Origin` the workbench sends: revisions it saves say `ui`. */
export const UI_ORIGIN = "ui";

/** The hub's admin page (main.tsx): what it asks for, it asks as an admin. Everywhere else an admin has their own access, like anyone. */
export const ADMIN_PAGE = typeof document !== "undefined" && document.querySelector('meta[name="exuvia-hub"]')?.getAttribute("content") === "admin";

async function sendTo(
  method: string,
  url: string,
  body?: unknown,
  accept?: string,
  auth?: string,
  origin?: string,
  asAdmin = ADMIN_PAGE,
): Promise<Response> {
  const headers: Record<string, string> = {};
  if (accept) headers.Accept = accept;
  if (auth) headers.Authorization = `Bearer ${auth}`;
  if (origin) headers["X-Exuvia-Origin"] = origin;
  if (asAdmin) headers["X-Exuvia-Admin"] = "*";
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const res = await apiFetch(url, { method, headers, body: body !== undefined ? JSON.stringify(body) : undefined });
  // A token being checked (the hub's token form) that is turned away is a wrong token, not a lapsed sign-in.
  if (!auth || res.ok) noteAnswer(res.status);
  if (!res.ok) {
    let msg = res.statusText;
    let detail: unknown;
    try {
      detail = (await res.json()).detail;
      if (typeof detail === "string") msg = detail;
      else if (detail && typeof (detail as { message?: unknown }).message === "string") msg = (detail as { message: string }).message;
    } catch {
      /* not json */
    }
    throw new ApiError(msg, res.status, detail);
  }
  return res;
}

/** A request that starts a run: once the page's run confirmation (if any) says yes. */
async function runReq<T>(method: string, url: string, body?: unknown): Promise<T> {
  await runAllowed();
  return req<T>(method, url, body);
}

async function req<T>(method: string, url: string, body?: unknown): Promise<T> {
  return (await send(method, url, body)).json() as Promise<T>;
}

/**
 * The run parameters the workbench's graph is shown and run at (Parameters
 * in the project's bar, GraphParams.tsx): only the ones set to something
 * other than their default. A node's data, its stats, a query over outputs,
 * Run and Run stale all go at these, so the graph and what it shows agree.
 * Views keep a set of their own and pass it explicitly.
 */
let graphParams: Record<string, unknown> = {};

export function setGraphParams(params: Record<string, unknown>): void {
  graphParams = { ...params };
}

export const getGraphParams = (): Record<string, unknown> => graphParams;

/** The graph's parameters for a request body: null when every one is at its default. */
const graphParamsBody = () => (Object.keys(graphParams).length ? graphParams : null);

/** A node's output: `limit` rows of a table from row `offset` on (read as Arrow), or its JSON value.
 * `part` picks one output of a node with several; `runId` the output of that run rather than the latest. */
async function nodeData(name: string, limit: number, part?: string, offset = 0, runId?: string): Promise<Preview> {
  const q = new URLSearchParams({ limit: String(limit) });
  if (offset) q.set("offset", String(offset));
  if (part) q.set("part", part);
  if (runId) q.set("run_id", runId);
  else if (Object.keys(graphParams).length) q.set("params", JSON.stringify(graphParams));
  const res = await send("GET", `/api/nodes/${name}/data?${q}`, undefined, `${ARROW_STREAM}, application/json`);
  if (!isArrow(res)) return res.json() as Promise<Preview>;
  const { arrowMeta, readArrow, toGrid } = await arrow();
  const read = await readArrow(res);
  // A published workbench's file has more rows than were asked for (snapshot.ts).
  const table = SNAPSHOT ? read.slice(offset, offset + limit) : read;
  const meta = arrowMeta(table);
  return { kind: "table", total: meta.total ?? table.numRows, run_id: meta.run_id, ...toGrid(table) };
}

/** DuckDB SQL over every output; `limit` rows of the result from row `offset` on (read as Arrow). */
async function queryRows(sql: string, limit = 500, offset = 0): Promise<{ columns: Column[]; rows: unknown[][] }> {
  const res = await send("POST", "/api/query", { sql, limit, offset, params: graphParamsBody() }, ARROW_STREAM);
  const { readArrow, toGrid } = await arrow();
  return toGrid(await readArrow(res));
}

const paramsQuery = (params?: Record<string, unknown>) =>
  params && Object.keys(params).length ? `?params=${encodeURIComponent(JSON.stringify(params))}` : "";

/** A node's output through the view-scoped route (403 unless the view reads it);
 * `part` picks one output of a node with several; `version` (artifact id) lets
 * the server mark the answer immutable when it matches the current output. */
async function viewData(
  view: string,
  node: string,
  params?: Record<string, unknown>,
  part?: string,
  version?: string,
): Promise<ViewData> {
  const q = new URLSearchParams();
  if (params && Object.keys(params).length) q.set("params", JSON.stringify(params));
  if (part) q.set("part", part);
  if (version) q.set("v", version);
  const qs = q.toString();
  const url = `/api/views/${view}/data/${encodeURIComponent(node)}${qs ? `?${qs}` : ""}`;
  const res = await send("GET", url, undefined, `${ARROW_STREAM}, application/json`);
  if (isArrow(res)) return { kind: "table", arrow: await res.arrayBuffer() };
  const body = (await res.json()) as Preview;
  if (body.kind === "json") return { kind: "json", value: body.value };
  if (body.kind === "table") throw new Error("expected an Arrow answer");
  return { kind: null };
}

/** Short view SQL queries go over GET so browsers can revalidate with ETag / 304;
 * longer ones fall back to POST to stay well below proxy URL length limits. */
const VIEW_QUERY_GET_MAX = 2048;

async function viewQuery(view: string, sql: string, params?: Record<string, unknown>): Promise<ArrayBuffer> {
  const q = new URLSearchParams({ sql });
  if (params && Object.keys(params).length) q.set("params", JSON.stringify(params));
  const qs = q.toString();
  if (qs.length <= VIEW_QUERY_GET_MAX) {
    return (await send("GET", `/api/views/${view}/query?${qs}`, undefined, ARROW_STREAM)).arrayBuffer();
  }
  return (await send("POST", `/api/views/${view}/query`, { sql, params: params ?? null }, ARROW_STREAM)).arrayBuffer();
}

async function viewSearch(
  view: string,
  node: string,
  opts: { q: string; filters?: Record<string, unknown>; phrase?: boolean; limit?: number; snippets?: boolean },
  params?: Record<string, unknown>,
): Promise<unknown> {
  return req("POST", `/api/views/${encodeURIComponent(view)}/search/${encodeURIComponent(node)}`, {
    q: opts.q,
    filters: opts.filters ?? null,
    phrase: Boolean(opts.phrase),
    limit: opts.limit ?? 20,
    snippets: opts.snippets ?? true,
    params: params && Object.keys(params).length ? params : null,
  });
}

/** The path of what was shown in a conversation. */
const shownPath = (chat: string, id: string) => `/api/agent/${encodeURIComponent(chat)}/shown/${encodeURIComponent(id)}`;

/** A node's output at the run a pinned view shows; `at` is the path of the post, or of what a chat showed. */
async function pinnedData(at: string, node: string, part?: string): Promise<ViewData> {
  const q = part ? `?part=${encodeURIComponent(part)}` : "";
  const res = await send("GET", `${at}/data/${encodeURIComponent(node)}${q}`, undefined, `${ARROW_STREAM}, application/json`);
  if (isArrow(res)) return { kind: "table", arrow: await res.arrayBuffer() };
  const body = (await res.json()) as Preview;
  if (body.kind === "json") return { kind: "json", value: body.value };
  if (body.kind === "table") throw new Error("expected an Arrow answer");
  return { kind: null };
}

/** Conditional GET /api/project using ETag / 304 so polling skips unchanged payloads. */
async function projectPoll(
  params?: Record<string, unknown>,
  etag?: string | null,
  appView?: string | null,
): Promise<{ changed: true; project: Project; etag: string | null } | { changed: false; etag: string | null }> {
  const headers: Record<string, string> = { "X-Exuvia-Origin": UI_ORIGIN };
  if (etag) headers["If-None-Match"] = etag;
  const q = new URLSearchParams();
  if (params && Object.keys(params).length) q.set("params", JSON.stringify(params));
  if (appView) q.set("app", appView);
  const qs = q.toString();
  const res = await apiFetch(apiUrl(`/api/project${qs ? `?${qs}` : ""}`), { method: "GET", headers });
  if (res.status === 304) {
    noteAnswer(200);
    return { changed: false, etag: res.headers.get("ETag") ?? etag ?? null };
  }
  noteAnswer(res.status);
  if (!res.ok) {
    let msg = res.statusText;
    let detail: unknown;
    try {
      detail = (await res.json()).detail;
      if (typeof detail === "string") msg = detail;
      else if (detail && typeof (detail as { message?: unknown }).message === "string") msg = (detail as { message: string }).message;
    } catch {
      /* not json */
    }
    throw new ApiError(msg, res.status, detail);
  }
  return { changed: true, project: (await res.json()) as Project, etag: res.headers.get("ETag") };
}

export interface ExternalLinksPolicy {
  can_manage: boolean;
  hub_enabled: boolean;
  hub_domains: string[];
  domains: string[];
  allow_direct_urls: boolean;
}

export interface RetentionRule {
  keep_versions: number | null;
  max_age_days: number | null;
}

export interface RetentionPolicy {
  default: RetentionRule | null;
  nodes: Record<string, RetentionRule>;
}

export interface RetentionPreview {
  scope_node: string | null;
  policy: RetentionPolicy;
  can_apply: boolean;
  expiring_runs: { run_id: string; node: string; params_key: string; finished_at: number | null; artifact_id: string | null; reason: string }[];
  summary: {
    expiring_runs: number;
    reclaimable_files: number;
    reclaimable_local_files: number;
    reclaimable_remote_files: number;
    reclaimable_bytes: number;
    protected_current: number;
    protected_pinned_posts: number;
    protected_shared_artifacts: number;
    protected_shared_partitions: number;
  };
  retained_references: {
    in_flight_nodes: string[];
  };
  limits: string;
}

export interface RetentionAudit {
  id: string;
  applied_at: number;
  applied_by: string | null;
  expired_runs: number;
  reclaimed_bytes: number;
  reclaimed_local: number;
  reclaimed_remote: number;
  policy: RetentionPolicy;
}

export interface RetentionResponse {
  can_manage: boolean;
  policy: RetentionPolicy;
  audits: RetentionAudit[];
  limits: string;
}

/** One version of a folder's file. `available`: its bytes are still kept. */
export interface FileVersion {
  file_id: string;
  version: number;
  size: number;
  added_at: number;
  added_by: string | null;
  available: boolean;
}

export interface FolderFile {
  name: string;
  type: string;
  media_type: string;
  size: number;
  version: number;
  pages: number | null;
  has_text: boolean | null;
  sha256: string;
  file_id: string;
  added_at: number;
  added_by: string | null;
  /** Newest first, with those taken out in between. */
  versions: FileVersion[];
}

/** A folder of files: GET /api/folders/{name} (exuvia/folders.py). */
export interface Folder {
  name: string;
  description: string;
  files: FolderFile[];
  /** Files no longer in it that earlier runs still have. */
  removed: { name: string; versions: FileVersion[] }[];
  bytes: number;
  updated_at: number | null;
  read_by: string[];
  /** The node with the text of its files, a row a page, to search them in; null: none yet. */
  searched_by: string | null;
  max_bytes: number;
}

/** What adding a file would do: `same` means the folder has its contents, as the file `as`; `unknown`, that the browser could not tell. */
export interface FileCheck {
  status: "new" | "changed" | "same" | "unknown";
  as?: string;
  version?: number;
  added_at?: number;
}

/** An uploaded file waiting to be added. */
export interface SourceFileInfo extends FileCheck {
  id: string;
  filename: string;
  size: number;
  pages: number | null;
  has_text: boolean | null;
}

export interface FolderChange {
  files: { file_id: string | null; name: string; status: "new" | "changed" | "same"; as?: string; version?: number }[];
  removed: string[];
  run: { id: string } | null;
  /** The nodes that run again because of it. */
  cascade: string[];
}

/** A spreadsheet of a folder as the table it reads as. */
export interface SheetPreview {
  sheets: string[];
  sheet: string | null;
  columns: Column[];
  rows: unknown[][];
  more: boolean;
}

/** A value entered in an editable table. A date is `2027-01-31`, a time `2027-01-31T09:30:00` in UTC. */
export type Entered = string | number | boolean | null;
export type EnteredRow = Record<string, Entered>;

/** One column of an editable table, as its node declares it (exuvia/tablespec.py). */
export interface EditColumn {
  name: string;
  type: "text" | "integer" | "number" | "boolean" | "date" | "datetime";
  choices: string[] | null;
  default: Entered;
  key: boolean;
  required: boolean;
  /** Entered in place of the source's value, which counts where nothing is: a row without it is not the same as one with none. */
  override: boolean;
  help: string;
}

/** What was entered for a row, and when it last changed: `revision` is the save that did. */
export interface SavedRow {
  values: EnteredRow;
  revision: number;
  updated_at: number;
  updated_by: string | null;
  /** Saved by an agent (which kind), for `updated_by`; null: by hand. */
  by_agent?: string | null;
}

/** Where a table's last save is: `applied` once SQL, Python and views read it. */
export interface TableState {
  status: "applied" | "publishing" | "waiting" | "failed";
  revision: number;
  published: number | null;
  published_at: number | null;
  error: string | null;
  /** The rows don't fit the table's declaration: trying again won't help. */
  refused: boolean;
  /** What follows from the table is being run. */
  updating?: boolean;
  /** Some of what follows from it failed, and shows older rows. */
  behind?: boolean;
}

export type RowsShown = "all" | "missing" | "entered" | "unmatched";

/** An editable table for its editor (`GET /api/tables/{name}`): a page of rows, beside those of the node it is about. */
export interface EditTable {
  columns: EditColumn[];
  key: string[];
  apply: "auto" | "manual";
  /** Agents may change its rows too (`agents=True` in its code). */
  agents?: boolean;
  /** The node the rows are about, and the columns shown of it. */
  source: { node: string; columns: Column[]; error: string | null; made_at?: number | null } | null;
  state: TableState;
  rows: { key: EnteredRow; source: Record<string, unknown> | null; row: (SavedRow & { problems: { column: string | null; message: string }[] }) | null }[];
  total: number;
  offset: number;
  counts: Partial<Record<RowsShown, number>>;
  /** The nodes that read it; none are named to somebody who may only fill it in. */
  read_by: string[];
  description?: string;
  /** Why the source's rows are not shown to somebody who may only fill it in, if so. */
  notice?: string | null;
  limits: { rows: number; edits: number };
}

/** One row of a save. `base` is the row's revision as it was read, 0 when there was none. */
export interface RowEdit {
  key: EnteredRow;
  base: number;
  set?: EnteredRow;
  unset?: string[];
  delete?: boolean;
}

export interface RowsSaved {
  revision: number;
  rows: { key: EnteredRow; row: SavedRow | null }[];
}

/** What a pasted row would do (`POST /api/tables/{name}/check`). */
export interface CheckedRow {
  key: EnteredRow;
  status: "new" | "changed" | "same" | "wrong";
  errors: { column: string | null; message: string }[];
  edit: RowEdit | null;
}

/** One save of an editable table, with the rows it changed (the first hundred; `total` counts all). */
export interface TableSave {
  revision: number;
  saved_at: number;
  saved_by: string | null;
  by_agent?: string | null;
  /** The save this one undid. */
  reverts: number | null;
  reverted: boolean;
  total: number;
  rows: { key: EnteredRow; before: EnteredRow | null; after: EnteredRow | null }[];
}

const tableUrl = (name: string, rest = "", view?: string) => `/api${view ? `/views/${encodeURIComponent(view)}` : ""}/tables/${encodeURIComponent(name)}${rest}`;
const folderUrl = (name: string, rest = "") => `/api/folders/${encodeURIComponent(name)}${rest}`;

/** Send one file's bytes, saying how many have gone. A request of its own kind: fetch can't tell. */
function stageFile(folder: string, file: File, onSent: (bytes: number) => void, signal: AbortSignal): Promise<SourceFileInfo> {
  if (SNAPSHOT) return Promise.reject(needsServer("Adding files"));
  return new Promise((ok, no) => {
    signal.throwIfAborted();
    const x = new XMLHttpRequest();
    x.open("POST", apiUrl(folderUrl(folder, `/files?filename=${encodeURIComponent(file.name)}`)));
    x.setRequestHeader("Content-Type", file.type || "application/octet-stream");
    x.setRequestHeader("X-Exuvia-Origin", UI_ORIGIN);
    x.responseType = "json";
    x.upload.onprogress = (e) => onSent(e.loaded);
    x.onload = () => {
      noteAnswer(x.status);
      const said = x.response as (SourceFileInfo & { detail?: unknown }) | null;
      if (x.status < 300 && said) return ok(said);
      no(new ApiError(typeof said?.detail === "string" ? said.detail : x.statusText || `The server answered ${x.status}`, x.status));
    };
    x.onerror = () => no(new ApiError("The connection was lost", 0));
    x.onabort = () => no(new DOMException("Stopped", "AbortError"));
    signal.addEventListener("abort", () => x.abort(), { once: true });
    x.send(file);
  });
}

export const api = {
  /** With `view`, as that view's (its view.json names the table in `edits`), at the parameters it shows. */
  editTable: (name: string, q: { offset: number; limit: number; find: string; show: RowsShown }, view?: string, viewParams?: Record<string, unknown>) => {
    const params = view ? viewParams : graphParamsBody();
    return req<EditTable>("GET", tableUrl(name, `?${new URLSearchParams({ offset: String(q.offset), limit: String(q.limit), find: q.find, show: q.show, ...(params && { params: JSON.stringify(params) }) })}`, view));
  },
  /** Save rows of an editable table, all or none: a 409's `detail.conflicts` says which were changed since, a 422's `detail.errors` what is wrong. */
  saveRows: (name: string, request_id: string, edits: RowEdit[], view?: string) => req<RowsSaved>("POST", tableUrl(name, "/rows", view), { request_id, edits }),
  checkRows: (name: string, rows: Record<string, string>[]) => req<{ rows: CheckedRow[] }>("POST", tableUrl(name, "/check"), { rows }),
  tableChanges: (name: string, q: { before?: number; key?: EnteredRow }, view?: string) =>
    req<{ saves: TableSave[]; more: boolean }>("GET", tableUrl(name, `/changes?${new URLSearchParams({ ...(q.before != null && { before: String(q.before) }), ...(q.key && { key: JSON.stringify(q.key) }) })}`, view)),
  revertRows: (name: string, request_id: string, revision: number, view?: string) => runReq<RowsSaved>("POST", tableUrl(name, "/revert", view), { request_id, revision }),
  publishTable: (name: string, view?: string) => runReq<TableState>("POST", tableUrl(name, "/publish", view)),
  folder: (name: string) => req<Folder>("GET", folderUrl(name)),
  createFolder: (name: string, description = "") => req<Folder>("POST", "/api/folders", { name, description }),
  /** Take back a folder nothing was ever added to; refused for any other. */
  removeUnusedFolder: (name: string) => req<{ ok: boolean }>("DELETE", folderUrl(name)),
  checkFiles: (folder: string, files: { name: string; size: number; sha256: string | null }[]) =>
    req<{ files: FileCheck[]; read_by: string[]; max_bytes: number }>("POST", folderUrl(folder, "/check"), { files }),
  stageFile,
  /** Add uploaded files and take others out, in one step. `cascade` runs what reads the folder. */
  changeFolder: (folder: string, change: { add?: { id: string; keep_both: boolean }[]; remove?: string[]; cascade: boolean }) =>
    (change.cascade ? runReq : req)<FolderChange>("POST", folderUrl(folder, "/change"), change),
  discardFiles: (folder: string, ids: string[]) => req<{ ok: boolean }>("POST", folderUrl(folder, "/discard"), { ids }),
  /** Delete a file for good: every version, for earlier runs too. */
  eraseFile: (folder: string, name: string) =>
    runReq<{ versions: number; also_in: { folder: string; name: string }[] }>("POST", folderUrl(folder, "/erase"), { name }),
  sheet: (folder: string, file: string, sheet: string | null) =>
    req<SheetPreview>("GET", folderUrl(folder, `/table?${new URLSearchParams({ file, ...(sheet && { sheet }) })}`)),
  folderTable: (folder: string, file: string, sheet: string | null, name: string) =>
    req<{ node: string }>("POST", folderUrl(folder, "/table"), { file, sheet, name }),
  /** Search the text of a folder's files, in the node made for it (`searched_by`). */
  searchFiles: (node: string, q: string) =>
    req<SearchResult<{ name: string; page: number; file_id: string }>>("POST", `/api/nodes/${encodeURIComponent(node)}/search`, { q, limit: 50 }),
  folderText: (folder: string, name: string) => req<{ node: string }>("POST", folderUrl(folder, "/text"), { name }),
  filePreview: (id: string) => req<SourceFilePreviewResponse>("GET", `/api/source-files/${encodeURIComponent(id)}/preview`),
  fileBytes: async (id: string) => (await send("GET", `/api/source-files/${encodeURIComponent(id)}/download`)).arrayBuffer(),
  fileUrl: (id: string) => apiUrl(`/api/source-files/${encodeURIComponent(id)}/download`),
  config: () => req<{ ai_enabled: boolean; model: string; project: string; file_max_bytes?: number }>("GET", "/api/config"),
  project: (params?: Record<string, unknown>, appView?: string | null) => {
    const q = new URLSearchParams();
    if (params && Object.keys(params).length) q.set("params", JSON.stringify(params));
    if (appView) q.set("app", appView);
    const qs = q.toString();
    return req<Project>("GET", `/api/project${qs ? `?${qs}` : ""}`);
  },
  projectPoll,
  /** Rename the project (its display name; empty: its id). */
  rename: (name: string) => req<Project>("PATCH", "/api/project", { name }),
  /** Change its name, its description or its tags (the whole list): only what is given. */
  describe: (change: { name?: string; description?: string; tags?: string[] }) => req<Project>("PATCH", "/api/project", change),
  externalLinks: () => req<ExternalLinksPolicy>("GET", "/api/project/external-links"),
  setExternalLinks: (body: { domains: string[]; allow_direct_urls?: boolean }) =>
    req<ExternalLinksPolicy>("PUT", "/api/project/external-links", body),
  retention: () => req<RetentionResponse>("GET", "/api/storage/retention"),
  setRetention: (policy: RetentionPolicy) => req<RetentionResponse>("PUT", "/api/storage/retention", policy),
  previewRetention: (policy?: RetentionPolicy) =>
    req<RetentionPreview>("POST", "/api/storage/retention/preview", policy ? { policy } : {}),
  applyRetention: (policy?: RetentionPolicy) =>
    req<{ ok: boolean; expired_runs: number; reclaimed_bytes: number; reclaimed_local: number; reclaimed_remote: number; audit: RetentionAudit }>(
      "POST",
      "/api/storage/retention/apply",
      policy ? { policy } : {},
    ),
  view: (name: string) => req<ViewSources>("GET", `/api/views/${name}`),
  /** Write one file of a view (`App.tsx`, `components/Chart.tsx`, `view.json`; a picture or font from its data: URL); answers the view as listed. */
  saveViewFile: (name: string, path: string, source: string) =>
    req<ProjectView>("PUT", `/api/views/${name}/files/${path.split("/").map(encodeURIComponent).join("/")}`, { source }),
  /** Delete one file of a view; its saved versions stay in the history. */
  deleteViewFile: (name: string, path: string) =>
    req<ProjectView>("DELETE", `/api/views/${name}/files/${path.split("/").map(encodeURIComponent).join("/")}`),
  /** The text of one file of a view (a picture's or font's data: URL); `path` is relative to the view's folder. */
  viewFile: async (name: string, path: string) =>
    (await req<{ source: string }>("GET", `/api/views/${name}/files/${path.split("/").map(encodeURIComponent).join("/")}`)).source,
  viewDoc: (view: string, path: string) =>
    req<Omit<ProjectDoc, "bytes"> & { source: string; source_hash: string }>(
      "GET",
      `/api/views/${encodeURIComponent(view)}/docs/${docUrl(path)}`,
    ),
  verifyExternalLink: (
    view: string,
    body: { url: string; node?: string; column?: string; params?: Record<string, unknown> },
  ) =>
    req<{ allowed: boolean; url: string; origin: string; host: string; verified_from_output: boolean; node?: string | null; column?: string | null }>(
      "POST",
      `/api/views/${encodeURIComponent(view)}/external-link`,
      body,
    ),
  viewSourceFileMeta: (view: string, id: string) =>
    req<Record<string, unknown>>("GET", `/api/views/${encodeURIComponent(view)}/source-files/${encodeURIComponent(id)}`),
  viewSourceFilePreview: (view: string, id: string, attachment?: string) =>
    req<Record<string, unknown>>(
      "GET",
      attachment
        ? `/api/views/${encodeURIComponent(view)}/source-files/${encodeURIComponent(id)}/attachments/${encodeURIComponent(attachment)}/preview`
        : `/api/views/${encodeURIComponent(view)}/source-files/${encodeURIComponent(id)}/preview`,
    ),
  viewSourceFileBytes: async (view: string, id: string, attachment?: string) => {
    const path = attachment
      ? `/api/views/${encodeURIComponent(view)}/source-files/${encodeURIComponent(id)}/attachments/${encodeURIComponent(attachment)}/download`
      : `/api/views/${encodeURIComponent(view)}/source-files/${encodeURIComponent(id)}/download`;
    const res = await send("GET", path);
    const bytes = await res.arrayBuffer();
    const media_type = (res.headers.get("content-type") ?? "application/octet-stream").split(";")[0].trim();
    return { bytes, media_type };
  },
  viewSourceFileDownloadUrl: (view: string, id: string, attachment?: string) =>
    apiUrl(
      attachment
        ? `/api/views/${encodeURIComponent(view)}/source-files/${encodeURIComponent(id)}/attachments/${encodeURIComponent(attachment)}/download`
        : `/api/views/${encodeURIComponent(view)}/source-files/${encodeURIComponent(id)}/download`,
    ),
  viewData,
  /** The npm modules a view imports, for its frame (see views/loader.ts). */
  viewBundle: (name: string, version?: string) =>
    req<ViewBundleResponse>("GET", `/api/views/${name}/bundle${version ? `?v=${encodeURIComponent(version)}` : ""}`),
  /** What this page saw rendering a version (`hash`) of a view: how its errors reach the server and the agent. */
  reportView: (name: string, report: ViewReport) => req<{ ok: boolean }>("POST", `/api/views/${name}/report`, report),
  logView: (name: string, log: ViewLog) => req<{ ok: boolean }>("POST", `/api/views/${name}/log`, log),
  /** Take a script to replay: one page gets it, the others a 409. */
  claimViewTask: (name: string, id: string) => req<ViewTask>("POST", `/api/views/${name}/tasks/${id}/claim`),
  finishViewTask: (name: string, id: string, result: ViewTaskResult) => req<{ ok: boolean }>("POST", `/api/views/${name}/tasks/${id}/result`, result),
  /** Re-run the live nodes a view depends on, for one parameter set; returns once they are queued. */
  refreshView: (name: string, params: Record<string, unknown>) =>
    req<ViewRefresh>("POST", `/api/views/${name}/refresh`, { params: Object.keys(params).length ? params : null }),
  /** DuckDB SQL that sees only the view's `reads`; the whole result as Arrow bytes. */
  viewQuery,
  /** Full-text document search over one of the view's `reads` that declares `search=...`. */
  viewSearch,
  /** The timeline: posts newest first, filtered by node or stage; `by_hand` adds posts from runs someone asked for. */
  timeline: (f: { nodes?: string[]; stage?: string | null; run?: string; byHand?: boolean; before?: number; limit?: number } = {}) => {
    const q = new URLSearchParams();
    for (const n of f.nodes ?? []) q.append("node", n);
    if (f.stage) q.set("stage", f.stage);
    if (f.run) q.set("run", f.run);
    if (f.byHand) q.set("by_hand", "true");
    if (f.before !== undefined) q.set("before", String(f.before));
    if (f.limit) q.set("limit", String(f.limit));
    const qs = q.toString();
    return req<TimelinePage>("GET", `/api/timeline${qs ? `?${qs}` : ""}`);
  },
  postView: (id: string) => req<PostView>("GET", `/api/timeline/${id}/view`),
  postData: (id: string, node: string, part?: string) => pinnedData(`/api/timeline/${id}`, node, part),
  /** DuckDB SQL over a post's view's reads, at the runs it pinned; the whole result as Arrow bytes. */
  postQuery: async (id: string, sql: string) =>
    (await send("POST", `/api/timeline/${id}/query`, { sql }, ARROW_STREAM)).arrayBuffer(),
  /** A node's file, and its hash: what a save says it started from (`save`'s `base`). */
  node: (name: string) => req<{ name: string; source: string; source_hash: string }>("GET", `/api/nodes/${name}`),
  helpers: () => req<{ files: HelperFile[] }>("GET", "/api/files"),
  /** A helper's text, and its hash: what a save says it started from (`saveHelper`'s `base`). */
  helper: (path: string) =>
    req<HelperFile & { source: string; source_hash: string }>("GET", `/api/files/${path.split("/").map(encodeURIComponent).join("/")}`),
  /**
   * Write a helper (`lib/stats.py`); `parse_error` is set when it is not valid Python (it is written all the same).
   * With `base`, as for {@link api.save}: a file someone changed meanwhile is a 409 whose `detail` is a {@link SaveConflict}.
   */
  saveHelper: (path: string, source: string, base?: string) =>
    req<HelperFile & { parse_error: string | null; source_hash: string }>(
      "PUT",
      `/api/files/${path.split("/").map(encodeURIComponent).join("/")}`,
      base === undefined ? { source } : { source, base },
    ),
  docs: () => req<{ docs: ProjectDoc[] }>("GET", "/api/docs"),
  /** A document's text, and its hash: what a save says it started from (`saveDoc`'s `base`). */
  doc: (path: string) => req<Omit<ProjectDoc, "bytes"> & { source: string; source_hash: string }>("GET", `/api/docs/${docUrl(path)}`),
  /**
   * Write a document; `broken_links` are its `[[kind:name]]` links that name nothing (it is written all the same).
   * With `base`, as for {@link api.save}: a document someone changed meanwhile is a 409 whose `detail` is a {@link SaveConflict}.
   */
  saveDoc: (path: string, source: string, base?: string) =>
    req<{ path: string; name: string; bytes: number; broken_links: string[]; source_hash: string }>(
      "PUT",
      `/api/docs/${docUrl(path)}`,
      base === undefined ? { source } : { source, base },
    ),
  deleteDoc: (path: string) => req<{ deleted: string }>("DELETE", `/api/docs/${docUrl(path)}`),
  restoreDoc: (path: string, hash: string) => req<{ path: string }>("POST", `/api/docs-restore/${docUrl(path)}`, { hash }),
  /**
   * Save a node's file. With `base` (the `source_hash` the edit started from)
   * a file someone changed meanwhile is not overwritten: it throws an
   * {@link ApiError} 409 whose `detail` is a {@link SaveConflict}.
   */
  save: (name: string, source: string, base?: string) =>
    req<Project & { source_hash: string }>("PUT", `/api/nodes/${name}`, base === undefined ? { source } : { source, base }),
  /** Say what this tab is on (presence.ts): the node it has selected, and whether it has unsaved edits to it. */
  presence: (session: string, node: string | null, editing: boolean) =>
    req<{ ok: boolean }>("POST", "/api/presence", { session, node, editing }),
  /** A new node: its file from a template, or `source` as given. */
  create: (b: { name: string; kind: string; deps: string[]; description: string; source?: string }) =>
    req<Project>("POST", "/api/nodes", b),
  remove: (name: string) => req<Project>("DELETE", `/api/nodes/${name}`),
  // Runs wait for the page's confirmation when the project asks for one (runGate.ts).
  run: (name: string, force = true, fullRefresh = false) =>
    runReq("POST", `/api/nodes/${name}/run`, { force, ...(fullRefresh && { full_refresh: true }), params: graphParamsBody() }),
  /** Bring `targets` up to date (stale ancestors included) for one parameter set; with `forceUpstream`, re-run fresh targets and their required upstream sources too. */
  runWith: (targets: string[], params: Record<string, unknown>, opts?: { force?: boolean; forceUpstream?: boolean }) =>
    runReq<RunBatchResponse>("POST", "/api/run", {
      targets,
      force: Boolean(opts?.force || opts?.forceUpstream),
      ...(opts?.forceUpstream ? { force_upstream: true } : {}),
      params: Object.keys(params).length ? params : null,
    }),
  /** Bring nodes a view reads up to date, as the view offers it (`run` in its `actions`): the run a viewer may start where the owner lets them. */
  runView: (view: string, nodes: string[], params: Record<string, unknown>) =>
    runReq<RunBatchResponse>("POST", `/api/views/${encodeURIComponent(view)}/run`, { nodes, params: Object.keys(params).length ? params : null }),
  /** Run a declared project action (`POST /api/actions/{name}`). */
  runAction: (name: string, args: Record<string, unknown> = {}) =>
    req<{ ok: boolean; action: string; result: unknown; refreshed: string[] }>(
      "POST",
      `/api/actions/${encodeURIComponent(name)}`,
      { args },
    ),
  /** Run every stale, new or failed node, at the graph's parameters. */
  runStale: () => runReq<RunBatchResponse>("POST", "/api/run", { force: false, params: graphParamsBody() }),
  /** Run every node, fresh ones too, at the graph's parameters. */
  runAll: () => runReq<RunBatchResponse>("POST", "/api/run", { force: true, params: graphParamsBody() }),
  /** Replay the graph for a list (or date range) of one parameter's values (`POST /api/backfill`). */
  backfill: (b: { param: string; values?: unknown[]; start?: string; end?: string; weekdays?: boolean; targets?: string[] | null; force?: boolean }) =>
    runReq<Backfill>("POST", "/api/backfill", { ...b, params: graphParamsBody() }),
  backfillStatus: async () => (await req<{ backfill: Backfill | null }>("GET", "/api/backfill")).backfill,
  cancelBackfill: () => req<{ ok: boolean }>("DELETE", "/api/backfill"),
  schedule: () => req<ScheduleState>("GET", "/api/schedule"),
  storage: () => req<StorageState>("GET", "/api/storage"),
  verifyStorage: () => req<StorageVerifyResult>("POST", "/api/storage/verify"),
  pause: (name: string, paused: boolean) => req("POST", `/api/nodes/${name}/schedule`, { paused }),
  scheduleAuth: (name: string) => req<ScheduleAuthorization>("GET", `/api/nodes/${encodeURIComponent(name)}/schedule/authorization`),
  authorizeSchedule: (name: string, codeHash?: string) =>
    req<ScheduleAuthorization>("POST", `/api/nodes/${encodeURIComponent(name)}/schedule/authorization`, codeHash ? { code_hash: codeHash } : {}),
  revokeScheduleAuth: (name: string, clear = false) =>
    req<ScheduleAuthorization>("DELETE", `/api/nodes/${encodeURIComponent(name)}/schedule/authorization${clear ? "?clear=true" : ""}`),
  clearDelegatedOutputs: () =>
    req<{ ok: boolean; runs: number; state_nodes: number; posts: number }>("POST", "/api/delegation/clear-outputs"),
  data: (name: string, limit = 200, part?: string) => nodeData(name, limit, part),
  /** `limit` rows of a table output from row `offset` on, of the run `runId` made (so pages of one output agree). */
  rows: async (name: string, o: { offset: number; limit: number; part?: string; runId?: string }) =>
    (await nodeData(name, o.limit, o.part, o.offset, o.runId)).rows ?? [],
  /** A table output's overview from its Parquet footers (no row is read). */
  stats: (name: string, part?: string) => {
    const q = new URLSearchParams();
    if (part) q.set("part", part);
    if (Object.keys(graphParams).length) q.set("params", JSON.stringify(graphParams));
    return req<TableStats>("GET", `/api/nodes/${name}/stats${q.size ? `?${q}` : ""}`);
  },
  /** The SQL condition that keeps the rows `prompt` describes of a table output (`part` of a node with several), as the model writes it. */
  filterFromWords: async (name: string, prompt: string, part?: string | null) =>
    (await req<{ where: string }>("POST", `/api/nodes/${name}/filter`, { prompt, part: part ?? null, params: graphParamsBody() })).where,
  runs: (name: string) => req<RunRow[]>("GET", `/api/nodes/${name}/runs`),
  recentRuns: () => req<RunRow[]>("GET", "/api/runs"),
  batchRuns: (batchId: string) => req<RunRow[]>("GET", `/api/runs?batch=${encodeURIComponent(batchId)}`),
  runDetail: (id: string) => req<RunRow>("GET", `/api/runs/${id}`),
  cancel: (id: string) => req("POST", `/api/runs/${id}/cancel`),
  /** `limit` rows of a query's result (500 unless given), from row `offset` on. */
  query: (sql: string, limit?: number, offset?: number) => queryRows(sql, limit, offset),
  /** The tables `query` reads for the graph's parameters, with their columns: what the SQL editors complete. */
  sqlTables: () =>
    req<{ tables: SqlTable[] }>("GET", `/api/sql/tables${paramsQuery(graphParamsBody() ?? undefined)}`).then((r) => r.tables),
  /** DuckDB's functions (signatures and documentation), keywords and types: the same for every project. */
  sqlDictionary: () => req<SqlDictionary>("GET", "/api/sql/dictionary"),
  resetAgent: (id: string) => req("DELETE", `/api/agent/${id}`),
  /** The saved conversations, the latest first (a signed-in person's own). */
  agentChats: (limit = 50) => req<{ sessions: AgentChat[] }>("GET", `/api/agent?limit=${limit}`).then((r) => r.sessions),
  /** One saved conversation's transcript, and whether a turn is running in it. */
  agentChat: (id: string) =>
    req<{ session_id: string; running: boolean; events: SavedEvent[] }>("GET", `/api/agent/${encodeURIComponent(id)}`),
  /** Where each request made in a conversation stands, by its `asked.id`. */
  asked: (chat: string) => req<Record<string, AskedState>>("GET", `/api/agent/${encodeURIComponent(chat)}/asked`),
  /** The rows of a chart or table shown in a conversation: as they were then, or the `current` ones. */
  shownRows: (chat: string, id: string, current: boolean) =>
    req<ShownRows>("GET", `${shownPath(chat, id)}${current ? "?current=true" : ""}`),
  /** A view shown in a conversation: as it was then, or the `current` one. */
  shownView: (chat: string, id: string, current: boolean) =>
    req<ShownViewAnswer>("GET", `${shownPath(chat, id)}${current ? "?current=true" : ""}`),
  shownData: (chat: string, id: string, node: string, part?: string) => pinnedData(shownPath(chat, id), node, part),
  shownQuery: async (chat: string, id: string, sql: string) =>
    (await send("POST", `${shownPath(chat, id)}/query`, { sql }, ARROW_STREAM)).arrayBuffer(),
  /** Stop the turn running in a conversation. */
  cancelAgent: (id: string) => req<{ ok: boolean }>("POST", `/api/agent/${encodeURIComponent(id)}/cancel`),
  /** Saved versions newest first: one node's, one view's files (deleted ones too), or every file's. */
  codeRevisions: (f: { node?: string; view?: string; limit?: number } = {}) => {
    const q = new URLSearchParams();
    if (f.node) q.set("node", f.node);
    if (f.view) q.set("view", f.view);
    if (f.limit) q.set("limit", String(f.limit));
    const qs = q.toString();
    return req<CodeRevision[]>("GET", `/api/code/revisions${qs ? `?${qs}` : ""}`);
  },
  /** The text of one saved version. */
  codeBlob: async (hash: string) => (await req<{ hash: string; source: string }>("GET", `/api/code/blobs/${hash}`)).source,
  /** Make a saved version of a node current again (a deleted node comes back). */
  restoreNode: (name: string, hash: string) => req<Project>("POST", `/api/nodes/${name}/restore`, { hash }),
  /** The same for one file of a view; `path` is relative to the view's folder. */
  restoreViewFile: (name: string, path: string, hash: string) =>
    req<ProjectView>("POST", `/api/views/${name}/restore`, { path, hash }),
  /** Every tag, newest first. */
  codeTags: () => req<CodeTag[]>("GET", "/api/code/tags"),
  /** One tag and every file it holds beside the file now. */
  codeTag: (name: string) =>
    req<Omit<CodeTag, "files" | "changed_since"> & { files: TagFile[] }>("GET", `/api/code/tags/${encodeURIComponent(name)}`),
  /** Tag the code as it is now (or as of `revision`). */
  createTag: (name: string, message?: string, revision?: string) =>
    req<CodeTag>("POST", "/api/code/tags", { name, message: message || null, revision: revision ?? null }),
  deleteTag: (name: string) => req<{ ok: boolean }>("DELETE", `/api/code/tags/${encodeURIComponent(name)}`),
  packages: () => req<PackagesState>("GET", "/api/packages"),
  /** Add requirements and/or remove packages; a list that does not resolve is an error and changes nothing. */
  packagesEdit: (b: { add?: string[]; remove?: string[] }) => req<PackagesState>("POST", "/api/packages", b),
  packagesManifest: (text: string) => req<PackagesState>("PUT", "/api/packages/manifest", { text }),
  packagesRetry: () => req<PackagesState>("POST", "/api/packages/retry"),
  packagesApprove: (id: number) => req<PackagesState>("POST", `/api/packages/requests/${id}/approve`),
  packagesDismiss: (id: number) => req<PackagesState>("DELETE", `/api/packages/requests/${id}`),
  npm: () => req<NpmState>("GET", "/api/npm"),
  /** Add packages (each checked on the CDN; one without a version is pinned) and/or remove them. */
  npmEdit: (b: { add?: string[]; remove?: string[] }) => req<NpmState>("POST", "/api/npm", b),
  env: () => req<EnvState>("GET", "/api/env"),
  /** Add or change a variable; without `value` the saved one is kept (to make a plain variable secret or toggle locked). */
  setEnv: (name: string, b: { value?: string; secret: boolean; locked?: boolean }) =>
    req<EnvState>("PUT", `/api/env/${encodeURIComponent(name)}`, b),
  removeEnv: (name: string) => req<EnvState>("DELETE", `/api/env/${encodeURIComponent(name)}`),
  /** Turn down a request to set a secret (the agent's request_secret). */
  dismissEnvRequest: (name: string) => req<EnvState>("DELETE", `/api/env/requests/${encodeURIComponent(name)}`),
  /** Approve a proposed change (the agent's request_env); `value` is the one shown, so a proposal changed since is refused. */
  approveEnvChange: (name: string, value: string) =>
    req<EnvState>("POST", `/api/env/changes/${encodeURIComponent(name)}`, { value }),
  /** Turn down a proposed change (the agent's request_env). */
  declineEnvChange: (name: string) => req<EnvState>("DELETE", `/api/env/changes/${encodeURIComponent(name)}`),
  catalogs: () => req<CatalogList>("GET", "/api/catalogs"),
  browseCatalog: (id: string, opts?: { schema?: string; table?: string; limit?: number }) => {
    const q = new URLSearchParams();
    if (opts?.schema) q.set("schema", opts.schema);
    if (opts?.table) q.set("table", opts.table);
    if (opts?.limit) q.set("limit", String(opts.limit));
    const qs = q.toString();
    return req<CatalogBrowseResult>("GET", `/api/catalogs/${encodeURIComponent(id)}/browse${qs ? `?${qs}` : ""}`);
  },
  installCatalog: (body: { manifest: Record<string, unknown> }) =>
    req<CatalogList & { installed: DataCatalog }>("POST", "/api/catalogs/install", body),
  removeCatalog: (id: string) => req<CatalogList>("DELETE", `/api/catalogs/${encodeURIComponent(id)}`),
};

/** A file in the project's `catalogs/` that is not a valid manifest, and why. */
export interface InvalidCatalog {
  file: string;
  /** The catalog it means to define; the file's name when that cannot be read. */
  id: string;
  error: string;
}

export interface CatalogList {
  catalogs: DataCatalog[];
  invalid: InvalidCatalog[];
}

export interface CatalogBrowseResult {
  catalog: string;
  name: string;
  level: "schemas" | "tables" | "preview";
  schema?: string;
  table?: string;
  description?: string;
  qualified?: string;
  note?: string;
  needs_config?: boolean;
  missing_env?: string[];
  schemas?: { name: string; table_count?: number; description?: string }[];
  /** What to call the schema, where its name is an ID. */
  schema_title?: string;
  /** A catalog that can't list what it holds: the label and hint of the box a person names a schema in. */
  open_label?: string;
  open_hint?: string;
  /** Every read asks the provider's API again, so a node stores its rows unless told otherwise. */
  stored?: boolean;
  tables?: { schema: string; name: string; kind: string; format: string; description?: string; qualified: string }[];
  columns?: { name: string; type: string }[];
  rows?: unknown[][];
  limit?: number;
  sql?: string;
  materialized_sql?: string;
}

export interface DataCatalog {
  id: string;
  name: string;
  description: string;
  kind: "declarative" | "connector";
  auth: "none" | "oauth" | "env";
  default_alias: string;
  source?: string;
  ready: boolean;
  missing_env: string[];
  table_count: number;
  attach_line: string;
  example_sql: string;
  removable: boolean;
  setup_notes?: string;
  integration_id?: string;
  integration_connected?: boolean;
  tables?: { schema: string; name: string; uri: string; format: string; description?: string; topic?: string }[];
  templates?: { schema: string; name: string; uri_template: string; params: Record<string, string>; format: string; description?: string; topic?: string }[];
  sample_tables?: { name: string; description?: string; topic?: string; schema?: string; table?: string }[];
  env_status?: { name: string; required: boolean; secret: boolean; default?: string; description?: string; is_set: boolean }[];
}

/** Who this page is signed in as (`GET /api/me`, on the server itself, not under a project). */
export interface Me {
  /** How the server identifies people: a sign-in proxy's `headers`, its own OIDC sign-in (`oidc`), a shared `token`, or `none`. */
  auth: "headers" | "oidc" | "token" | "none";
  user: {
    /** The name records show: the user name, else the email. */
    id: string;
    user: string | null;
    email: string | null;
    method: string;
    /** The stable user id in the user list. */
    uid: string | null;
    role: "admin" | "member" | null;
  } | null;
  /** Whether people can make agent tokens and data keys here (a user list, and EXUVIA_TOKENS not off). */
  tokens?: boolean;
  /** Whether each person can mirror their own code here (`/api/mirror`: a hub with a user list, EXUVIA_MIRRORS not off). */
  mirrors?: boolean;
  /** Whether the built-in agent takes people's own MCP servers here (`/api/me/mcp`; EXUVIA_AGENT_MCP not off). */
  agent_mcp?: boolean;
  /** What an app hosting this server adds (exuvia/hosting.py); absent on an older server. */
  host?: HostInfo;
}

/** A link the hosting app gives: its home, or one of its project actions. */
export interface HostLink {
  label: string;
  /** For an action, a template: `{project}` and `{params}` are filled in (hostActionUrl). */
  url: string;
  description: string | null;
  /** When set, clicking asks for explicit user confirmation and mints a single-use handoff (#587). */
  handoff?: {
    origin: string;
    callback: string;
    audience: string;
    action: string;
  };
}

export interface HostBrand {
  name?: string | null;
  mark_url?: string | null;
  footer_notice?: string | null;
}

export interface HostNavItem {
  id: string;
  label: string;
  href: string;
  icon?: string | null;
  description?: string | null;
  admin_only?: boolean;
  match_prefix?: string | null;
}

export interface HostAdminLink {
  id: string;
  label: string;
  href: string;
  icon?: string | null;
  description?: string | null;
  group?: string | null;
}

/** `GET /api/me`'s `host`: set by EXUVIA_HOST_CONFIG, EXUVIA_HOME_URL, EXUVIA_ACTIONS, EXUVIA_ACCOUNT_LINKS and EXUVIA_PROJECT_IDS. */
export interface HostInfo {
  home: HostLink | null;
  actions: HostLink[];
  account_links?: HostLink[];
  brand?: HostBrand | null;
  nav?: HostNavItem[];
  admin_links?: HostAdminLink[];
  /** `generated`: the server picks a new project's id, so the dialogs ask for a name only. */
  project_ids: "chosen" | "generated";
}

export const me = async () => (await sendTo("GET", "/api/me")).json() as Promise<Me>;

/** Confirm and start a short-lived single-use project identity handoff (#587). */
export async function hostActionHandoff(project: string, label: string, tx?: string): Promise<{
  redirect_url: string;
  tx: string;
  expires_at: number;
  destination_origin: string;
  callback: string;
  audience: string;
  action: string;
  project: string;
  project_instance: string;
}> {
  const res = await sendTo("POST", `/api/projects/${encodeURIComponent(project)}/actions/handoff`, {
    label,
    tx,
    confirmed: true,
  });
  return res.json();
}

/** One of the signed-in person's agent tokens: never the token itself. */
export interface AgentToken {
  id: string;
  name: string;
  /** Its last 4 characters. */
  hint: string;
  created_at: number;
  last_used: number | null;
}

/** The signed-in person's agent tokens (`/api/me/tokens`, not under a project). */
export const tokensApi = {
  list: async () => ((await sendTo("GET", "/api/me/tokens")).json() as Promise<{ tokens: AgentToken[] }>).then((r) => r.tokens),
  /** A new token; `token` is in this answer only. */
  create: async (name: string) =>
    (await sendTo("POST", "/api/me/tokens", { name })).json() as Promise<AgentToken & { token: string }>,
  revoke: async (id: string) => {
    await sendTo("DELETE", `/api/me/tokens/${encodeURIComponent(id)}`);
  },
};

/** A read-only key for the data API (`/api/data/`): never the key itself. */
export interface DataKey {
  id: string;
  name: string;
  /** Its last 4 characters. */
  hint: string;
  /** The projects it reads, sorted. */
  projects: string[];
  /** Who made it (a user id); null for the operator. */
  owner_id: string | null;
  created_at: number;
  last_used: number | null;
}

export const dataKeysApi = {
  list: async () => ((await sendTo("GET", "/api/data-keys")).json() as Promise<{ keys: DataKey[] }>).then((r) => r.keys),
  /** A new key; `key` is in this answer only. */
  create: async (name: string, projects: string[]) =>
    (await sendTo("POST", "/api/data-keys", { name, projects })).json() as Promise<DataKey & { key: string }>,
  update: async (id: string, change: { name?: string; projects?: string[] }) =>
    (await sendTo("PATCH", `/api/data-keys/${encodeURIComponent(id)}`, change)).json() as Promise<DataKey>,
  revoke: async (id: string) => {
    await sendTo("DELETE", `/api/data-keys/${encodeURIComponent(id)}`);
  },
  /** Every key on the hub with how much it was used (admins only). */
  usage: (days = 30) => json<DataKeysUsage>(sendTo("GET", `/api/data-keys/usage?days=${days}`)),
};

/** Requests counted over a span of days (exuvia/datakeys.py, usage): `today` and `week` are requests too. */
export interface KeyUsage {
  today: number;
  week: number;
  requests: number;
  queries: number;
  errors: number;
}

/** `GET /api/data-keys/usage`: every data key on the hub, how much each was used, and the hub's use by day. */
export interface DataKeysUsage {
  days: number;
  keys: (DataKey & {
    owner: { id: string; name: string; disabled: boolean } | null;
    usage: KeyUsage;
    daily: { day: string; requests: number }[];
  })[];
  daily: { day: string; requests: number; queries: number; errors: number }[];
  /** Requests with a key that is unknown or revoked. */
  turned_away: KeyUsage;
}

/** One of the MCP servers the built-in agent connects to for you: never the header values. */
export interface AgentMcpServer {
  name: string;
  url: string;
  enabled: boolean;
  /** Each header's name and its value's last 4 characters (empty for a short value). */
  headers: { name: string; hint: string }[];
  /** Whether you have signed in to it with OAuth (the tokens stay on the server). */
  signed_in: boolean;
  created_at: number;
  updated_at: number;
}

/** `GET /api/me/mcp`. `shared`: nobody signs in here, so everyone shares one list. */
export interface AgentMcpList {
  servers: AgentMcpServer[];
  shared: boolean;
  /** Whether a server may be on a private address (this machine, the local network). */
  private: boolean;
  /** The servers an admin offers everyone: on nobody's list until they connect. */
  presets: AgentMcpPreset[];
  /** Whether you (an admin) can change what is on offer. */
  can_edit_presets: boolean;
}

/** A server an admin offers everyone (exuvia/agent_mcp.py): no secrets, only the header names each person fills in. */
export interface AgentMcpPreset {
  name: string;
  url: string;
  description: string;
  /** The headers you type a value for when you connect, such as Authorization. */
  headers: string[];
  created_at: number;
  updated_at: number;
}

/** A connection's outcome. `signin`: the server wants or offers an OAuth sign-in (`agentMcpApi.signIn`). */
export type AgentMcpTest =
  | { ok: true; tools: { name: string; description: string }[]; signin?: boolean }
  | { ok: false; error: string; signin?: boolean };

/** What the OAuth callback page posts to the window that opened it (exuvia/routes_agent_mcp.py). */
export type AgentMcpSignedIn = AgentMcpTest & { type: "exuvia-mcp-oauth"; name: string };

/** Your MCP servers for the built-in agent (`/api/me/mcp`, not under a project; exuvia/agent_mcp.py). */
export const agentMcpApi = {
  list: async () => (await sendTo("GET", "/api/me/mcp")).json() as Promise<AgentMcpList>,
  /** Add or change one. `headers` is merged: a value sets a header, null removes it, one left out keeps its value. */
  put: async (name: string, body: { url?: string; headers?: Record<string, string | null>; enabled?: boolean }) =>
    (await sendTo("PUT", `/api/me/mcp/${encodeURIComponent(name)}`, body)).json() as Promise<AgentMcpServer>,
  remove: async (name: string) => {
    await sendTo("DELETE", `/api/me/mcp/${encodeURIComponent(name)}`);
  },
  test: async (name: string) => (await sendTo("POST", `/api/me/mcp/${encodeURIComponent(name)}/test`)).json() as Promise<AgentMcpTest>,
  /**
   * Start an OAuth sign-in: `{url}`, the authorization server's page to open, which comes back to
   * `<origin>/api/me/mcp/oauth/callback`; or the connection's outcome when no sign-in was needed.
   * `back`: the page that callback returns to when the sign-in runs in this tab (no popup).
   */
  signIn: async (name: string, origin: string, back: string) =>
    (await sendTo("POST", `/api/me/mcp/${encodeURIComponent(name)}/oauth`, { origin, back })).json() as Promise<
      { url: string } | AgentMcpTest
    >,
  signOut: async (name: string) => {
    await sendTo("DELETE", `/api/me/mcp/${encodeURIComponent(name)}/oauth`);
  },
  /** Put a server on offer on your list, with a value for each header it asks for. */
  connect: async (name: string, headers: Record<string, string>) =>
    (await sendTo("POST", `/api/me/mcp/presets/${encodeURIComponent(name)}/connect`, { headers })).json() as Promise<AgentMcpServer>,
};

/** A bundled or package-contributed MCP server ready for an admin to offer (`GET /api/mcp/presets`). */
export interface AgentMcpCatalogItem {
  name: string;
  title: string;
  url: string;
  description: string;
  headers: string[];
  oauth?: string;
  note?: string;
  source?: string;
}

/** The MCP servers on offer to everyone (`/api/mcp/presets`): everyone reads them, admins change them. */
export const mcpPresetsApi = {
  list: async () =>
    (await sendTo("GET", "/api/mcp/presets")).json() as Promise<{
      presets: AgentMcpPreset[];
      catalog?: AgentMcpCatalogItem[];
      can_edit: boolean;
    }>,
  put: async (name: string, body: { url: string; description: string; headers: string[] }) =>
    (await sendTo("PUT", `/api/mcp/presets/${encodeURIComponent(name)}`, body)).json() as Promise<AgentMcpPreset>,
  remove: async (name: string) => {
    await sendTo("DELETE", `/api/mcp/presets/${encodeURIComponent(name)}`);
  },
};

/** `GET /api/about`: the running version, how it was installed and whether a newer release is out (exuvia/about.py). */
export interface About {
  version: string;
  install: "deployed" | "source" | "uvx" | "uv-tool" | "pipx" | "pip";
  deployed: boolean;
  /** The command that updates this install; null on a deployed server. */
  upgrade: string | null;
  image: string;
  latest: string | null;
  update: "off" | "dev" | "error" | "available" | "current";
  error: string | null;
  /** Unix seconds. */
  checked_at: number | null;
  changes_url: string | null;
  repo_url: string;
  docs_url: string;
  /** The README on GitHub at this version's tag: the docs where a web filter blocks the docs site. */
  readme_url: string;
  issues_url: string;
}

// The help menu and the agent panel both ask as the page opens: one request answers both.
let aboutAsked: Promise<About> | null = null;

export const about = async (refresh = false): Promise<About> => {
  if (refresh) return (await sendTo("GET", "/api/about?refresh=true")).json() as Promise<About>;
  if (!aboutAsked) {
    aboutAsked = sendTo("GET", "/api/about").then((r) => r.json() as Promise<About>);
    aboutAsked.then(() => (aboutAsked = null), () => (aboutAsked = null));
  }
  return aboutAsked;
};

/** Someone in the user list (`GET /api/users`, admins only). */
export interface UserRow {
  id: string;
  name: string;
  email: string | null;
  role: "admin" | "member";
  disabled: boolean;
  /** Named in EXUVIA_ADMINS: always an admin, never disabled. */
  pinned_admin: boolean;
  created_at: number;
  last_seen: number;
  identities: { method: string; subject: string; email: string | null; created_at: number; last_seen: number }[];
}

/** The server's user list (served at `/api/users` in both shapes, not under a project). */
export const usersApi = {
  list: async () => ((await sendTo("GET", "/api/users")).json() as Promise<{ users: UserRow[] }>).then((r) => r.users),
  update: async (id: string, change: { role?: "admin" | "member"; disabled?: boolean }) =>
    (await sendTo("PATCH", `/api/users/${encodeURIComponent(id)}`, change)).json() as Promise<UserRow>,
};

/** A project role on a hub with sharing (exuvia/sharing.py): viewers read, editors change, owners share. */
export type Role = "viewer" | "editor" | "owner";
/** What a project's owner can let its viewers do besides look: run what a view offers, chat with the agent (which then only reads). */
export type ViewerOption = "run" | "chat";
/** What everyone else signed in on the hub gets on a project. */
export type GeneralAccess = "private" | "view" | "edit";

/** Someone in the user list, as sharing shows them. */
export interface Person {
  id: string | null;
  name: string;
  email: string | null;
  disabled?: boolean;
}

/** A project on a hub, as `GET /api/projects` lists it. */
export interface HubProject {
  id: string;
  name: string;
  nodes: number;
  loaded: boolean;
  /** What its settings say it is about, else the first paragraph of its README.md, as plain text; empty without either. */
  description?: string;
  tags?: string[];
  /** With sharing on: the caller's role, the owner, general access, and whether it is shared by name or link. */
  access?: Role;
  /** Whether it is the caller's own or shared with them (by name, through its group or by a link); false: only open to everyone signed in. */
  named?: boolean;
  owner?: Person | null;
  general?: GeneralAccess;
  shared?: boolean;
  /** Access requests waiting for the owner (counted for the owner only). */
  requests?: number;
  /** The group it is in (exuvia/groups.py). */
  group?: GroupRef | null;
  /** When the caller last opened it and last changed it (creating it counts), and when anyone last changed it (exuvia/activity.py); null: not known. */
  opened_at?: number | null;
  edited_at?: number | null;
  changed_at?: number | null;
  /** An outside agent (MCP) working in it now (exuvia/agentwork.py); null: none. */
  working?: HubWorking | null;
}

/** What an outside agent is doing in a hub project now: its latest call, who it signed in as, how many calls go on. */
export interface HubWorking {
  tool: string;
  node: string | null;
  by: string | null;
  at: number | null;
  calls: number;
}

/** `GET /api/projects`. `sharing` is null on a hub nobody has to get in to. */
export interface HubListing {
  projects: HubProject[];
  templates: string[];
  auth: boolean;
  sharing: { people: boolean; default_access: GeneralAccess } | null;
  /** The groups the caller has a role on. */
  groups?: HubGroup[];
  /** Editable tables they were given to fill in, in projects they don't edit (exuvia/table_grants.py). */
  tables?: { project: string; project_name: string; table: string }[];
  /** The hub's own variables, which every project gets: how many, and whether the caller (an admin) can change them. */
  hub_env?: { variables: number; can_edit: boolean };
  /** The MCP servers on offer for the agent: how many, and whether the caller (an admin) can change them. Absent when that is off. */
  agent_mcp?: { presets: number; can_edit: boolean };
}

/** A group of hub projects (exuvia/groups.py), as `GET /api/groups` lists it. */
export interface HubGroup {
  id: string;
  name: string;
  owner: Person | null;
  /** The caller's role on it. */
  access: Role;
  projects: number;
  variables: number;
}

/** `GET /api/groups/<id>`: everything about one group the caller may see. */
export interface Group {
  id: string;
  name: string;
  owner: Person | null;
  you: Role;
  /** Sets variables, adds and removes projects. */
  can_edit: boolean;
  /** Manages people, renames, hands over, deletes. */
  can_manage: boolean;
  people_enabled: boolean;
  people: Member[];
  projects: { id: string; name: string; access: Role | null }[];
  variables: EnvVar[];
}

/** `GET <project>/api/access`: what this page may do in its project. */
export interface Access {
  role: Role | "app_reader" | null;
  /** App-scoped reader metadata when role === "app_reader" (#739, #778). */
  app_access?: {
    views: string[];
    approved_outputs: Record<string, string[]>;
    approved_docs: Record<string, string[]>;
    has_policy?: Record<string, boolean>;
    grant_roles?: Record<string, string[]>;
  };
  /** Editable tables this person was given to fill in, whatever their role (exuvia/table_grants.py). */
  tables?: string[];
  /** The project's name, for whoever has a role on it or `tables`. */
  name?: string;
  /** For somebody with no role but `tables`: what to confirm before an edit starts the runs that follow. */
  run_confirm?: string;
  /** The hub shares projects (else everyone who gets in can do everything). */
  sharing: boolean;
  /** People can be named (the hub signs people in); else it shares by link only. */
  people: boolean;
  user: Me["user"];
  /** A share link let this page in. */
  link?: boolean;
  owner?: Person | null;
  general?: GeneralAccess;
  /** For an admin who doesn't own it: whether they are in it with their admin access, or only with the role they'd have anyway. */
  admin?: "on" | "off";
  can_request?: boolean;
  requested?: { role: Role; message: string; created_at: number } | null;
  /** What they may do of what viewers can be let do: both, for an editor. */
  may?: Record<ViewerOption, boolean>;
  /** Which of those they asked the owner for. */
  requested_options?: ViewerOption[];
  /** The group the project is in, and the caller's role on it (null: none). */
  group?: (GroupRef & { access: Role | null }) | null;
  /** Its code is managed outside the hub (exuvia/locks.py): it can be run here, not changed. */
  locked?: ProjectLock | null;
  /** Opaque hub-managed project instance ID (#585; omitted for share-link-only callers). */
  project_instance?: string;
}

/** Where a locked project's code comes from, and what to confirm before each run (null: nothing). */
export interface ProjectLock {
  source: string;
  run_confirm: string | null;
}

/** One person a project is shared with by name. */
export interface Member {
  principal: string;
  kind: "user" | "email";
  role: Role;
  user: Person;
  /** Named by an email nobody has signed in with yet. */
  pending: boolean;
  created_at: number;
}

/** A read-only share link: never the token, except in the answer that creates it. */
export interface ShareLink {
  id: string;
  name: string;
  hint: string;
  role: "viewer";
  created_at: number;
  expires_at: number | null;
  last_used: number | null;
  expired?: boolean;
}

export interface AccessRequest {
  user_id: string;
  user: Person;
  role: Role;
  message: string;
  created_at: number;
}

/** A viewer asking to run what views offer, or to chat with the agent. */
export interface OptionRequest {
  user_id: string;
  user: Person;
  option: ViewerOption;
  message: string;
  created_at: number;
}

/** `GET /api/projects/<id>/sharing`. `links`, `requests` and `option_requests` come to whoever can manage it. */
export interface Sharing {
  project: string;
  you: Role;
  can_manage: boolean;
  people_enabled: boolean;
  default_access: GeneralAccess;
  owner: Person | null;
  general: GeneralAccess;
  /** The project has no settings of its own: it follows the hub's default. */
  default: boolean;
  /** What its viewers can do besides look. */
  viewers: Record<ViewerOption, boolean>;
  people: Member[];
  links?: ShareLink[];
  requests?: AccessRequest[];
  option_requests?: OptionRequest[];
}

export interface PublisherGrant {
  id: string;
  project: string;
  kind: "token" | "user";
  name: string;
  nodes: string[];
  token_hint?: string | null;
  user_id?: string | null;
  user_name?: string | null;
  user_email?: string | null;
  created_at: number;
  last_used?: number | null;
  active: boolean;
}

export interface PublishersSummary {
  project: string;
  can_manage: boolean;
  push_nodes: string[];
  publishers: PublisherGrant[];
}

/** `GET /api/projects/<id>/table-editors`: who may fill in which editable tables without editing the project. */
export interface TableEditors {
  project: string;
  editors: {
    id: string;
    user: { id: string; name: string; email: string | null };
    created_at: number;
    last_used: number | null;
    /** `source`: it is about other rows than when it was given, which stay hidden until it is given again. `gone`: there is no such table now. */
    tables: { name: string; problem: "source" | "gone" | null }[];
  }[];
  /** The project's editable tables: the node each is about, the columns shown of it, and why it can't be given. */
  tables: { name: string; source: string | null; shows: string[]; refused: string | null }[];
}

export interface AppAccessGrant {
  id: string;
  project: string;
  view: string;
  principal_kind: "user" | "group";
  principal_id: string;
  role: string | null;
  label: string;
  email: string | null;
  created_at: number;
  created_by: string | null;
}

export interface AppBroaderAccess {
  has_broader_access: boolean;
  general: GeneralAccess;
  active_links: number;
  group: { id: string; name: string } | null;
  project_members: {
    principal: string;
    name: string;
    email: string | null;
    role: Role;
    also_app_reader: boolean;
  }[];
  warnings: string[];
}

export interface AppAccessSummary {
  project: string;
  view: string;
  can_manage: boolean;
  live_reads: string[];
  live_docs: string[];
  approved_reads: string[];
  approved_docs: string[];
  unapproved_reads: string[];
  unapproved_docs: string[];
  approved_at: number | null;
  approved_by: string | null;
  browser_payload: {
    node: string;
    approved: boolean;
    private_policy_node?: boolean;
    kind: string | null;
    rows: number | null;
    columns: string[];
    finished_at: number | null;
  }[];
  grants: AppAccessGrant[];
  policy: Record<string, unknown> | null;
  policy_version: number;
  policy_updated_at: number | null;
  policy_updated_by: string | null;
  policy_private_nodes: string[];
  policy_roles: string[];
  available_nodes: {
    node: string;
    approved: boolean;
    private_policy_node?: boolean;
    kind: string | null;
    rows: number | null;
    columns: string[];
    finished_at: number | null;
  }[];
  broader_access: AppBroaderAccess | null;
}

/** The page's own project's access (not on `exuvia serve`, whose answer is always full access). */
export const access = async () => (await sendTo("GET", apiUrl("/api/access"))).json() as Promise<Access>;

const sharingUrl = (project: string, rest = "") => `/api/projects/${encodeURIComponent(project)}/sharing${rest}`;
const tableEditorsUrl = (project: string, id?: string) => `/api/projects/${encodeURIComponent(project)}/table-editors${id ? `/${encodeURIComponent(id)}` : ""}`;
const json = async <T,>(r: Promise<Response>) => (await r).json() as Promise<T>;

/** A hub project's sharing (exuvia/routes_sharing.py `_sharing_routes`). */
export const sharingApi = {
  get: (p: string) => json<Sharing>(sendTo("GET", sharingUrl(p))),
  patch: (p: string, change: { general?: GeneralAccess; owner?: string; viewers?: Partial<Record<ViewerOption, boolean>> }) => json<Sharing>(sendTo("PATCH", sharingUrl(p), change)),
  share: (p: string, who: { user?: string; email?: string; role: Role }) => json<Sharing>(sendTo("PUT", sharingUrl(p, "/people"), who)),
  /** Take someone off; the answer is `{left: true}` when you took yourself off and can't open it any more. */
  unshare: (p: string, principal: string) =>
    json<Sharing | { ok: true; left: true }>(sendTo("DELETE", sharingUrl(p, `/people/${encodeURIComponent(principal)}`))),
  createLink: (p: string, b: { name?: string; expires_in_days?: number | null }) =>
    json<ShareLink & { token: string; url: string }>(sendTo("POST", sharingUrl(p, "/links"), b)),
  revokeLink: (p: string, id: string) => json<Sharing>(sendTo("DELETE", sharingUrl(p, `/links/${encodeURIComponent(id)}`))),
  request: (p: string, b: { role: Role; message?: string }) => json<{ ok: true }>(sendTo("POST", sharingUrl(p, "/requests"), b)),
  /** As a viewer, ask the owner to let viewers do `option`. */
  requestOption: (p: string, option: ViewerOption) => json<{ ok: true }>(sendTo("POST", sharingUrl(p, "/requests"), { option })),
  dismissOption: (p: string, uid: string, option: ViewerOption) =>
    json<Sharing>(sendTo("DELETE", sharingUrl(p, `/requests/${encodeURIComponent(uid)}?option=${option}`))),
  approve: (p: string, uid: string, role?: Role) =>
    json<Sharing>(sendTo("POST", sharingUrl(p, `/requests/${encodeURIComponent(uid)}/approve`), { role })),
  dismiss: (p: string, uid: string) => json<Sharing>(sendTo("DELETE", sharingUrl(p, `/requests/${encodeURIComponent(uid)}`))),
  /** People to share with: enabled users whose name or email contains `q`. */
  people: async (q: string) =>
    (await json<{ people: Person[] }>(sendTo("GET", `/api/people?q=${encodeURIComponent(q)}`))).people,
  publishers: (p: string) => json<PublishersSummary>(sendTo("GET", `/api/projects/${encodeURIComponent(p)}/publishers`)),
  createPublisher: (
    p: string,
    b: { kind: "token" | "user"; name?: string; nodes: string[]; user?: string; email?: string },
  ) => json<PublisherGrant & { token?: string }>(sendTo("POST", `/api/projects/${encodeURIComponent(p)}/publishers`, b)),
  revokePublisher: (p: string, id: string) =>
    json<{ ok: true }>(sendTo("DELETE", `/api/projects/${encodeURIComponent(p)}/publishers/${encodeURIComponent(id)}`)),
  tableEditors: (p: string) => json<TableEditors>(sendTo("GET", tableEditorsUrl(p))),
  giveTables: (p: string, who: { user: string }, tables: string[]) => json<TableEditors>(sendTo("POST", tableEditorsUrl(p), { ...who, tables })),
  setTables: (p: string, id: string, tables: string[]) => json<TableEditors>(sendTo("PATCH", tableEditorsUrl(p, id), { tables })),
  takeTables: (p: string, id: string) => json<TableEditors>(sendTo("DELETE", tableEditorsUrl(p, id))),
  appAccess: (p: string, view: string) =>
    json<AppAccessSummary>(sendTo("GET", `/api/projects/${encodeURIComponent(p)}/apps/${encodeURIComponent(view)}/access`)),
  approveAppOutputs: (p: string, view: string, b: { reads: string[]; docs?: string[] }) =>
    json<AppAccessSummary>(sendTo("PUT", `/api/projects/${encodeURIComponent(p)}/apps/${encodeURIComponent(view)}/access/outputs`, b)),
  setAppPolicy: (p: string, view: string, policy: Record<string, unknown>) =>
    json<AppAccessSummary>(sendTo("PUT", `/api/projects/${encodeURIComponent(p)}/apps/${encodeURIComponent(view)}/access/policy`, policy)),
  deleteAppPolicy: (p: string, view: string) =>
    json<AppAccessSummary>(sendTo("DELETE", `/api/projects/${encodeURIComponent(p)}/apps/${encodeURIComponent(view)}/access/policy`)),
  grantAppAccess: (
    p: string,
    view: string,
    b: { kind: "user" | "group"; user?: string; email?: string; group?: string; role?: string | null; reads?: string[]; docs?: string[] },
  ) =>
    json<AppAccessSummary & { grant: AppAccessGrant }>(
      sendTo("POST", `/api/projects/${encodeURIComponent(p)}/apps/${encodeURIComponent(view)}/access/grants`, b),
    ),
  updateAppGrantRole: (p: string, view: string, grantId: string, role: string | null) =>
    json<AppAccessSummary & { grant: AppAccessGrant }>(
      sendTo("PATCH", `/api/projects/${encodeURIComponent(p)}/apps/${encodeURIComponent(view)}/access/grants/${encodeURIComponent(grantId)}`, {
        role,
      }),
    ),
  revokeAppAccess: (p: string, view: string, grantId: string) =>
    json<AppAccessSummary>(
      sendTo("DELETE", `/api/projects/${encodeURIComponent(p)}/apps/${encodeURIComponent(view)}/access/grants/${encodeURIComponent(grantId)}`),
    ),
};

/** A name that opens one of a project's views at `https://<name>.<domain>/` (exuvia/apphosts.py). */
export interface AppAddress {
  name: string;
  view: string;
  url: string;
  created_at: number;
  created_by: string | null;
}

/** A project's app addresses; `domain` is null on a hub without EXUVIA_APPS_DOMAIN. */
export interface AppAddresses {
  project: string;
  domain: string | null;
  can_manage: boolean;
  apps: AppAddress[];
}

/** One app address as the admin page lists it (`GET /api/admin/apps`). */
export type AdminApp = {
  name: string;
  /** Null on a hub without EXUVIA_APPS_DOMAIN: a name kept from when it was set. */
  url: string | null;
  project: string;
  /** Null when the project is gone. */
  project_name: string | null;
  view: string;
  /** The view (or its project) is gone: the address shows nothing. */
  missing: boolean;
  created_at: number;
  created_by: { id: string; name: string } | null;
};

const appsUrl = (project: string, rest = "") => `/api/projects/${encodeURIComponent(project)}/apps${rest}`;

/** A hub project's app addresses (exuvia/routes_apps.py `_app_routes`): its owner sets and removes them. */
export const appsApi = {
  get: (p: string) => json<AppAddresses>(sendTo("GET", appsUrl(p))),
  put: (p: string, name: string, view: string) => json<AppAddresses>(sendTo("PUT", appsUrl(p, `/${encodeURIComponent(name)}`), { view })),
  remove: (p: string, name: string) => json<AppAddresses>(sendTo("DELETE", appsUrl(p, `/${encodeURIComponent(name)}`))),
};

const groupUrl = (gid: string, rest = "") => `/api/groups/${encodeURIComponent(gid)}${rest}`;
const envOf = (g: Group): EnvState => ({ variables: g.variables, requests: [] });

/** A hub's groups (exuvia/routes_sharing.py `_group_routes`). */
export const groupApi = {
  list: () => json<{ groups: HubGroup[]; can_create: boolean; people: boolean }>(sendTo("GET", "/api/groups")),
  create: (name: string) => json<Group>(sendTo("POST", "/api/groups", { name })),
  get: (gid: string) => json<Group>(sendTo("GET", groupUrl(gid))),
  patch: (gid: string, change: { name?: string; owner?: string }) => json<Group>(sendTo("PATCH", groupUrl(gid), change)),
  remove: (gid: string) => json<{ ok: true; projects: string[] }>(sendTo("DELETE", groupUrl(gid))),
  share: (gid: string, who: { user?: string; email?: string; role: Role }) => json<Group>(sendTo("PUT", groupUrl(gid, "/people"), who)),
  /** Take someone off; `{left: true}` when you took yourself off. */
  unshare: (gid: string, principal: string) =>
    json<Group | { ok: true; left: true }>(sendTo("DELETE", groupUrl(gid, `/people/${encodeURIComponent(principal)}`))),
  setEnv: async (gid: string, name: string, b: { value?: string; secret: boolean }) =>
    json<EnvState>(sendTo("PUT", groupUrl(gid, `/env/${encodeURIComponent(name)}`), b)),
  removeEnv: async (gid: string, name: string) => json<EnvState>(sendTo("DELETE", groupUrl(gid, `/env/${encodeURIComponent(name)}`))),
  env: async (gid: string) => envOf(await groupApi.get(gid)),
  /** Put a project in a group (out of any other), or out of its group with `null`. */
  setProjectGroup: (project: string, group: string | null) =>
    json<{ project: string; group: GroupRef | null }>(sendTo("PUT", `/api/projects/${encodeURIComponent(project)}/group`, { group })),
};

export type ResourceKind = "secret" | "postgres" | "oracle" | "clickhouse";
type Resource = { id: string; name: string; kind: ResourceKind };
type ResourceStatus = "pending" | "granted";
export type ProjectResource = Resource & { status: ResourceStatus | null };
/** `file`: the credential file it reads its login from, by the operator's name for it, and what is wrong with it now.
 *  `max_queries`: how many queries a database runs at once over all projects (null: any number). `running` and
 *  `waiting` count them now, for a database with a limit. */
export type AdminResource = Resource & {
  file: string | null; problem: string | null; access: { project: string; status: ResourceStatus }[];
  max_queries: number | null; running: number; waiting: number;
};
const adminResources = "/api/admin/resources";
const projectResources = `/api/projects/${encodeURIComponent(HUB_PROJECT ?? "")}/resources`;
export const resourceApi = {
  project: () => json<ProjectResource[]>(sendTo("GET", projectResources)),
  request: (id: string, withdraw: boolean) =>
    json<ProjectResource[]>(sendTo(withdraw ? "DELETE" : "PUT", `${projectResources}/${id}/request`)),
  admin: () => json<AdminResource[]>(sendTo("GET", adminResources)),
  /** The credential files the operator approved (EXUVIA_CONNECTION_FILES), by name. */
  files: () => json<string[]>(sendTo("GET", "/api/admin/connection-files")),
  save: (id: string | undefined, body: { name: string; kind: ResourceKind; value: string; user: string; password: string; file: string; max_queries?: number | null }) =>
    json<AdminResource[]>(sendTo(id ? "PUT" : "POST", id ? `${adminResources}/${id}` : adminResources, body)),
  limit: (id: string, max_queries: number | null) =>
    json<AdminResource[]>(sendTo("PUT", `${adminResources}/${id}/limit`, { max_queries })),
  remove: (id: string) => json<AdminResource[]>(sendTo("DELETE", `${adminResources}/${id}`)),
  access: (id: string, project: string, action: "grant" | "revoke" | "dismiss") =>
    json<AdminResource[]>(sendTo(action === "grant" ? "PUT" : "DELETE",
      `${adminResources}/${id}/${action === "dismiss" ? "requests" : "grants"}/${encodeURIComponent(project)}`)),
};

/** The isolated worker pools, what is wrong with each now, and which project must run in which (exuvia/isolation.py). */
export interface HubIsolation {
  pools: { name: string; url: string; problem: string | null }[];
  projects: Record<string, string>;
  /** Where the projects without a pool run. */
  others: "executor" | "nowhere" | "server";
}
const isolationUrl = (project: string) => `/api/admin/isolation/${encodeURIComponent(project)}`;
export const isolationApi = {
  get: () => json<HubIsolation>(sendTo("GET", "/api/admin/isolation")),
  require: (project: string, pool: string) => json<Pick<HubIsolation, "projects">>(sendTo("PUT", isolationUrl(project), { pool })),
  release: (project: string) => json<Pick<HubIsolation, "projects">>(sendTo("DELETE", isolationUrl(project))),
};

export type IntegrationMode = "oauth";
export interface AdminIntegration {
  id: string;
  name: string;
  description: string;
  mode: IntegrationMode;
  env_var: string;
  config: Record<string, unknown>;
  has_client_secret: boolean;
  has_spec?: boolean;
  managed?: boolean;
  callback_url: string;
  connected_projects: number;
  connections: { project: string; account: string | null; expires_at: number | null; connected_at: number; connected_by: string | null }[];
}
export interface IntegrationPlugin {
  schema_version: number;
  id: string;
  name: string;
  description: string;
  mode: IntegrationMode;
  env_var: string;
  config: Record<string, unknown>;
  supports_dcr: boolean;
  needs_client_id: boolean;
  source?: string;
  installed?: boolean;
  managed?: boolean;
  callback_url: string;
}
export interface ProjectIntegration {
  id: string;
  name: string;
  description: string;
  mode: IntegrationMode;
  env_var: string;
  env?: Record<string, string>;
  callback_url: string;
  connected: boolean;
  account: string | null;
  expires_at: number | null;
  expired: boolean;
  has_refresh_token: boolean;
  refresh_error?: string | null;
  refresh_failed_at?: number | null;
  needs_reconnect?: boolean;
  connected_at: number | null;
  connected_by: string | null;
}
/** A provider the hub could install and has not. */
export interface IntegrationOffer {
  id: string;
  name: string;
  description: string;
}
/** `GET /api/projects/<id>/integrations/available`. */
export interface IntegrationOffers {
  can_install: boolean;
  plugins: IntegrationOffer[];
}
interface IntegrationSaveBody {
  id?: string;
  name: string;
  description: string;
  mode: IntegrationMode;
  env_var: string;
  config: Record<string, unknown>;
  client_secret?: string;
  clear_client_secret?: boolean;
}
interface IntegrationPreviewBody {
  plugin?: string;
  url?: string;
  manifest?: Record<string, unknown>;
}
interface IntegrationInstallBody extends IntegrationPreviewBody {
  id?: string;
  name?: string;
  env_var?: string;
  scopes?: string;
  client_id?: string;
  client_secret?: string;
  auto_register?: boolean;
}
interface IntegrationInstallResult {
  installed: { id: string; name: string; registered: boolean; callback_url: string };
  integrations: AdminIntegration[];
}
interface IntegrationStartResult {
  mode: IntegrationMode;
  state: string;
  callback_url: string;
  url: string;
}
const adminIntegrations = "/api/admin/integrations";
const projectIntegrations = `/api/projects/${encodeURIComponent(HUB_PROJECT ?? "")}/integrations`;
export const integrationApi = {
  admin: () => json<AdminIntegration[]>(sendTo("GET", adminIntegrations)),
  plugins: () => json<IntegrationPlugin[]>(sendTo("GET", `${adminIntegrations}/plugins`)),
  preview: (body: IntegrationPreviewBody) => json<IntegrationPlugin>(sendTo("POST", `${adminIntegrations}/preview`, body)),
  install: (body: IntegrationInstallBody) => json<IntegrationInstallResult>(sendTo("POST", `${adminIntegrations}/install`, body)),
  manifest: (id: string) => json<Record<string, unknown>>(sendTo("GET", `${adminIntegrations}/${encodeURIComponent(id)}/manifest`)),
  save: (id: string | undefined, body: IntegrationSaveBody) =>
    json<AdminIntegration[]>(sendTo(id ? "PUT" : "POST", id ? `${adminIntegrations}/${encodeURIComponent(id)}` : adminIntegrations, body)),
  remove: (id: string) => json<AdminIntegration[]>(sendTo("DELETE", `${adminIntegrations}/${encodeURIComponent(id)}`)),
  project: () => json<ProjectIntegration[]>(sendTo("GET", projectIntegrations)),
  available: () => json<IntegrationOffers>(sendTo("GET", `${projectIntegrations}/available`)),
  start: (id: string) => json<IntegrationStartResult>(sendTo("POST", `${projectIntegrations}/${encodeURIComponent(id)}/start`, {})),
  disconnect: (id: string) => json<ProjectIntegration[]>(sendTo("DELETE", `${projectIntegrations}/${encodeURIComponent(id)}`)),
};

/** The hub's own variables (`/api/hub/env`): everyone on the hub reads them, admins change them. */
export const hubEnvApi = {
  env: () => json<EnvState & { can_edit: boolean }>(sendTo("GET", "/api/hub/env")),
  setEnv: (name: string, b: { value?: string; secret: boolean }) =>
    json<EnvState>(sendTo("PUT", `/api/hub/env/${encodeURIComponent(name)}`, b)),
  removeEnv: (name: string) => json<EnvState>(sendTo("DELETE", `/api/hub/env/${encodeURIComponent(name)}`)),
};

/** One row of the server's setup on the admin page (exuvia/admin.py): never a secret, only whether one is set. */
export interface AdminSetting {
  label: string;
  /** The environment variable that sets it, if one does. */
  env: string | null;
  value: string;
  /** Whether the variable was given, rather than left at its default. */
  set: boolean;
  note?: string;
}

/** Bytes and files, as `GET /api/admin/storage` counts both. */
export type Sized = { bytes: number; files: number };

/** The kinds of space a hub's project takes, in `GET /api/admin/storage`. */
export type HubStorageKind = "outputs" | "code" | "database" | "caches" | "other";

/** One project's size in `GET /api/admin/storage`. */
export interface HubStorageProject {
  id: string;
  name: string;
  nodes: number;
  bytes: number;
  files: number;
  kinds: Record<HubStorageKind, Sized>;
  /** How many nodes have outputs stored. */
  outputs_nodes: number;
  /** When an output was last written, and the project's own files last changed (null: never). */
  written_at: number | null;
  code_changed_at: number | null;
}

/** `GET /api/admin/storage` (exuvia/storage.py hub_report): what the hub keeps on disk. */
export interface HubStorage {
  generated_at: number;
  total_bytes: number;
  projects_bytes: number;
  shared_bytes: number;
  /** The disk the hub is on; null when it can't be told. */
  disk: { total: number; used: number; free: number } | null;
  kinds: Record<HubStorageKind, Sized>;
  /** The hub's own folder beside the projects: shared installs and its database. */
  shared: StoragePart[];
  projects: HubStorageProject[];
  /** The hub's largest outputs: one node's, every run of it kept, in one project. */
  largest: { project: string; node: string; bytes: number; files: number }[];
  database: { shared: boolean; where: string };
  artifact_store: { configured: boolean; where: string | null };
}

/** One project in the hub's backup to git (`GET /api/admin/backup`). */
export type BackupProject = {
  id: string;
  name: string;
  /** Its folder on the branch, given once. */
  folder: string;
  /** False: left out of the backup. */
  included: boolean;
  /** The last attempt: null when there was none. */
  ok: boolean | null;
  error: string | null;
  revision: string | null;
  commit: string | null;
  attempted_at: number | null;
  /** Backed up into its folder already: the folder can't change. */
  folder_fixed: boolean;
};

/** The hub's backup to git (exuvia/backup.py): settings (never the token), run state, every project. */
export interface BackupStatus {
  enabled: boolean;
  /** The repository; null with none, or when the host sets it (`managed`). */
  remote: string | null;
  managed: boolean;
  /** The host's own page for it, when it sets the repository. */
  manage_url: string | null;
  branch: string;
  username: string | null;
  /** Where the token comes from: saved on this page, the environment, or none. */
  token: "saved" | "environment" | null;
  pending: boolean;
  due_at: number | null;
  running: boolean;
  failures: number;
  attention: boolean;
  last_run_at: number | null;
  last_ok_at: number | null;
  last_error: string | null;
  tip: string | null;
  projects: BackupProject[];
  /** git is installed on the hub's machine. */
  git: boolean;
  /** A signed-in admin: may change the settings. */
  can_edit: boolean;
}


/** One of the hub's backups in its bucket. */
export type S3BackupFile = {
  name: string;
  /** When it was made (epoch seconds). */
  at: number;
  bytes: number | null;
  /** Its storage class, as the bucket names it (STANDARD, GLACIER_IR, …). */
  class: string | null;
};

/** The hub's scheduled backups to a bucket (`GET /api/admin/s3-backup`), when it has one (EXUVIA_BACKUP_S3). */
export interface S3BackupStatus {
  configured: true;
  where: string;
  every_hours: number;
  /** Days of which the first backup is kept (0: every backup is kept). */
  keep_days: number;
  /** The storage class of the backups kept for days; null: the bucket's default. */
  storage_class: string | null;
  running: boolean;
  next_at: number | null;
  /** Backups failed in a row, and why the last one did. */
  failures: number;
  last_error: string | null;
  /** Why old backups could not be deleted; the backup itself was made. */
  prune_error: string | null;
  /** Why the bucket could not be listed: `backups` is empty then. */
  list_error: string | null;
  /** Newest first. */
  backups: S3BackupFile[];
}

/** One project in a person's own code mirror (`GET /api/mirror`). */
export type MirrorProject = BackupProject & {
  /** Their role on it: `owner` or `editor`; null when they can no longer edit it. */
  role: "owner" | "editor" | null;
  /** They own it: in the mirror from the start. */
  owned: boolean;
  /** They can still edit it: false means it is skipped, its folder kept. */
  allowed: boolean;
};

/** The signed-in person's own code mirror (exuvia/mirrors.py): settings (never the token), run state, the projects they can edit. */
export interface MirrorStatus extends Omit<BackupStatus, "projects" | "token"> {
  token: "saved" | null;
  projects: MirrorProject[];
  /** Whose mirror it is: their user id, null for the operator's. */
  user: string | null;
}

/** One person's mirror, as an admin sees every one (`GET /api/admin/mirrors`). */
export type MirrorOverview = {
  user: string | null;
  name: string;
  email: string | null;
  remote: string | null;
  managed: boolean;
  branch: string;
  enabled: boolean;
  projects: number;
  last_ok_at: number | null;
  last_run_at: number | null;
  attention: boolean;
  last_error: string | null;
};

/** The signed-in person's own code mirror (`/api/mirror`, not under a project). */
export const mirrorApi = {
  status: () => json<MirrorStatus>(sendTo("GET", "/api/mirror")),
  /** Change the settings; each left out stays (`token: ""` removes the saved one). */
  configure: (change: { remote?: string; branch?: string; username?: string; token?: string; enabled?: boolean }) =>
    json<MirrorStatus>(sendTo("PUT", "/api/mirror", change)),
  /** Forget the repository and the token. */
  disconnect: () => json<MirrorStatus>(sendTo("DELETE", "/api/mirror")),
  /** Push every project in the mirror now, and say how it went. */
  run: () =>
    json<{ ok: boolean; error: string | null; projects: { id: string; ok: boolean; error: string | null }[] }>(
      sendTo("POST", "/api/mirror/run", { wait: true }),
    ),
  /** Put a project in the mirror, or leave it out. */
  project: (id: string, change: { included?: boolean; folder?: string }) =>
    json<MirrorStatus>(sendTo("PATCH", `/api/mirror/projects/${encodeURIComponent(id)}`, change)),
  /** Where the browser downloads the history of every project you can edit, as one git bundle. */
  bundleUrl: "/api/mirror/bundle",
};

/** An entry of the hub's audit log (exuvia/audit.py). */
export type AuditEntry = {
  id: string;
  /** Unix seconds. */
  at: number;
  actor_id: string | null;
  actor: string;
  /** How the request was signed in: `oidc`, `headers`, `token` (an agent's), `operator`, … */
  via: string;
  /** Done on a project with an admin's access. */
  admin: boolean;
  action: string;
  project: string | null;
  target: string | null;
  target_name: string | null;
  outcome: "ok" | "denied";
  detail: Record<string, string | number | boolean | string[] | Record<string, boolean>>;
};

/** Which entries of the audit log: every word of `q` is in them, and only those refused with `denied`. */
export type AuditFilter = { q?: string; outcome?: "ok" | "denied" };

const auditQuery = (f: AuditFilter & { before?: string; limit?: number }) => {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(f)) if (v) q.set(k, String(v));
  return q.size ? `?${q}` : "";
};

/** What the hub's admin page reads beyond the other APIs (`/api/admin/*`, admins only). */
export const adminApi = {
  /** The audit log, newest first; `next` is the `before` of the entries after these, `days` how long entries are kept (0: for good). */
  audit: (f: AuditFilter & { before?: string; limit?: number }) =>
    json<{ entries: AuditEntry[]; next: string | null; days: number }>(sendTo("GET", `/api/admin/audit${auditQuery(f)}`)),
  /** Where the browser downloads every entry that matches, as CSV. */
  auditExportUrl: (f: AuditFilter) => `/api/admin/audit/export${auditQuery(f)}`,
  settings: () => json<{ groups: { title: string; items: AdminSetting[] }[] }>(sendTo("GET", "/api/admin/settings")),
  /** What the hub keeps on disk: every project by kind, the shared folders, the disk. */
  storage: () => json<HubStorage>(sendTo("GET", "/api/admin/storage")),
  /** Every app address on the hub, with the project and view it opens. */
  apps: () => json<{ domain: string | null; apps: AdminApp[] }>(sendTo("GET", "/api/admin/apps")),
  /** `GET /api/hub/state`: whether runs, backfills or agent turns are in flight. */
  state: () => json<{ version: number; busy: boolean }>(sendTo("GET", "/api/hub/state")),
  /** Where the browser downloads an export of every project (`GET`, admins only). */
  exportUrl: "/api/hub/export",
  /** The hub's backups in a bucket, and how the last one went. */
  s3Backup: () => json<S3BackupStatus | { configured: false }>(sendTo("GET", "/api/admin/s3-backup")),
  /** Start a backup to the bucket now; `s3Backup` says how it went. */
  runS3Backup: () => json<{ ok: boolean }>(sendTo("POST", "/api/admin/s3-backup/run", {})),
  /** Where the browser downloads one of them. */
  s3BackupUrl: (name: string) => `/api/admin/s3-backup/${encodeURIComponent(name)}`,
  /** The backup to git: settings, state and every project. */
  backup: () => json<BackupStatus>(sendTo("GET", "/api/admin/backup")),
  /** Change the backup's settings; each left out stays (`token: ""` removes the saved one). */
  configureBackup: (change: { remote?: string; branch?: string; username?: string; token?: string; enabled?: boolean }) =>
    json<BackupStatus>(sendTo("PUT", "/api/admin/backup", change)),
  /** Forget the repository and the token. */
  disconnectBackup: () => json<BackupStatus>(sendTo("DELETE", "/api/admin/backup")),
  /** Back up every project now, and say how it went. */
  runBackup: () =>
    json<{ ok: boolean; error: string | null; projects: { id: string; ok: boolean; error: string | null }[] }>(
      sendTo("POST", "/api/admin/backup/run", { wait: true }),
    ),
  /** Leave a project out of the backup, or back it up again. */
  backupProject: (id: string, change: { included?: boolean; folder?: string }) =>
    json<BackupStatus>(sendTo("PATCH", `/api/admin/backup/projects/${encodeURIComponent(id)}`, change)),
  /** Where the browser downloads every project's history as one git bundle. */
  backupBundleUrl: "/api/admin/backup/bundle",
  /** Every person's own code mirror: where it goes, how many projects, how it goes. */
  mirrors: () => json<{ available: boolean; mirrors: MirrorOverview[] }>(sendTo("GET", "/api/admin/mirrors")),
  /** Restore projects from an export: those in it replace same-named ones, the rest stay. */
  importHub: async (file: File) => {
    const res = await fetch("/api/hub/import", { method: "POST", headers: { "Content-Type": "application/gzip" }, body: file });
    noteAnswer(res.status);
    if (!res.ok) {
      let msg = res.statusText;
      try {
        msg = (await res.json()).detail ?? msg;
      } catch {
        /* not json */
      }
      throw new ApiError(msg, res.status);
    }
    return (await res.json()) as { ok: true; projects: string[] };
  },
};

/** Project ids a hub accepts (exuvia/hub.py PROJECT_ID). */
export const PROJECT_ID = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;

/** The hub's own API (`/api/projects`), for the hub's home page at `/`. */
export const hubApi = {
  /** The projects the person can open, an admin too (their own access, on every page), and the templates; `token` checks a token before the browser keeps it. */
  projects: async (token?: string) =>
    (await sendTo("GET", "/api/projects", undefined, undefined, token, undefined, false)).json() as Promise<HubListing>,
  /** Every project and group on the hub, for the admin page. */
  allProjects: async () => (await sendTo("GET", "/api/projects", undefined, undefined, undefined, undefined, true)).json() as Promise<HubListing>,
  /** The projects an outside agent is working in now, by id: cheap, for the home page to ask often. */
  working: async () => ((await sendTo("GET", "/api/working")).json() as Promise<{ working: Record<string, HubWorking> }>),
  /** `group`: a group the caller edits, to create the project in. */
  create: async (b: { id?: string; name?: string; template?: string; access?: GeneralAccess; group?: string }) =>
    (await sendTo("POST", "/api/projects", b)).json() as Promise<{ id: string; name: string; group?: GroupRef | null }>,
  /** Rename a project: its display name (empty: its id). The id stays. */
  rename: async (id: string, name: string) =>
    (await sendTo("PATCH", `/api/projects/${encodeURIComponent(id)}`, { name })).json() as Promise<{ id: string; name: string }>,
  remove: async (id: string) => {
    await sendTo("DELETE", `/api/projects/${encodeURIComponent(id)}`);
  },
  /** A copy of `source`'s code as a new project the caller owns (exuvia/hub.py Hub.fork). */
  fork: async (source: string, b: { id?: string; name?: string; access?: GeneralAccess; group?: string }) =>
    (await sendTo("POST", `/api/projects/${encodeURIComponent(source)}/fork`, b)).json() as Promise<ForkResult>,
  /** A new project from an export .zip (exuvia/transfer.py): another hub's export, or a project's code download. */
  importZip: async (file: File, b: { id?: string; name?: string; access?: GeneralAccess; group?: string }) => {
    const query = new URLSearchParams(Object.entries(b).filter((e): e is [string, string] => !!e[1]));
    const res = await fetch(`/api/projects/import?${query}`, { method: "POST", headers: { "Content-Type": "application/zip" }, body: file });
    noteAnswer(res.status);
    if (!res.ok) {
      let msg = res.statusText;
      try {
        msg = (await res.json()).detail ?? msg;
      } catch {
        /* not json */
      }
      throw new ApiError(msg, res.status);
    }
    return (await res.json()) as ImportResult;
  },
};

/** `POST /api/projects/<id>/fork`: the copy, and what it still needs. */
export interface ForkResult {
  id: string;
  name: string;
  forked_from: { project: string; name: string; revision: string | null };
  /** Variables to set again: the original's secrets and what its group gave it (asked for in the copy's Environment). */
  needs: string[];
  /** Scheduled nodes, paused in the copy. */
  paused: string[];
  /** Push and runs_on nodes: their data comes from someone's machine. */
  no_data: string[];
  group?: GroupRef | null;
}

/** `POST /api/projects/import`: the new project, what it still needs, and from a full export what did not come along. */
export interface ImportResult extends Omit<ForkResult, "forked_from"> {
  forked_from: { hub: string | null; project: string; name: string; revision: string | null; tier: "code" | "full" };
  tier: "code" | "full";
  /** Outputs the source could not include (full exports). */
  missing_outputs?: string[];
  /** Emails the project was shared with that nobody here has (full exports). */
  not_shared?: string[];
}

/** A saved conversation, as the list of past chats shows it. */
export interface AgentChat {
  id: string;
  /** The first thing asked, shortened. */
  title: string;
  created_at: number;
  updated_at: number;
  started_by: string | null;
  running: boolean;
}

/** What `api.shownRows` answers. `changed`: nodes whose output is another one since; `gone`: those whose output then is not kept any more (no rows, unless current). */
export interface ShownRows {
  columns: Column[];
  rows: unknown[][];
  truncated: boolean;
  changed: string[];
  gone: string[];
}

/** What `api.shownView` answers: as ShownRows, with the view in place of the rows (null where an output is gone). `edited`: its files are other ones since. */
export interface ShownViewAnswer {
  view: ViewSnapshot | null;
  edited: boolean;
  changed: string[];
  gone: string[];
}

export type AgentEvent =
  | { type: "session"; session_id: string }
  | { type: "thinking" }
  | { type: "text"; text: string }
  | { type: "tool_start"; id: string; name: string }
  | { type: "tool"; id: string; name: string; input: Record<string, unknown> }
  | { type: "tool_result"; id: string; name: string; ok: boolean; summary: string; node?: string; shown?: Shown; asked?: Asked }
  | ({ type: "usage" } & Usage)
  | { type: "error"; error: string }
  | { type: "stopped" }
  | { type: "done" };

/** A message to the agent, and what its writer has on screen: the node selected, the view looked at. */
export interface AgentMessage {
  message: string;
  session_id: string | null;
  selected: string | null;
  view: OnScreen | null;
  /** Asked in `view` itself, in a chat of its own (views/agentChat.ts): the turn only reads. */
  in_view?: boolean;
}

/** POST + read an SSE body (EventSource only does GET). */
export async function streamAgent(
  body: AgentMessage,
  onEvent: (e: AgentEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  const res = await apiFetch(apiUrl("/api/agent"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  noteAnswer(res.status);
  if (!res.ok || !res.body) {
    let msg = res.statusText;
    try {
      msg = (await res.json()).detail ?? msg;
    } catch {
      /* ignore */
    }
    onEvent({ type: "error", error: msg });
    return;
  }
  const reader = res.body.getReader();
  const dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let idx;
    while ((idx = buf.indexOf("\n\n")) >= 0) {
      const chunk = buf.slice(0, idx);
      buf = buf.slice(idx + 2);
      for (const line of chunk.split("\n")) {
        if (line.startsWith("data: ")) onEvent(JSON.parse(line.slice(6)));
      }
    }
  }
}
