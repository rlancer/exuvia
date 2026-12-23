/**
 * A published workbench (`exuvia publish-workbench`, exuvia/workbench_publish.py):
 * this page with no server behind it. A meta tag says so, and every request to
 * the project's API is answered from the files beside the page. Nothing is
 * hidden: what only a server can do (run, save, query, ask the agent) is
 * refused with {@link NeedsServer}, and the page says what it is and where the
 * docs are (DemoNotice.tsx).
 *
 * On every other page `apiFetch` is `fetch` and `openEvents` an EventSource.
 */

/** What the page's meta tag says: where someone who wants the whole thing is sent. */
export interface Snapshot {
  docs: string;
}

/** The snapshot a page's meta tag names, or null on a page with a server. */
export function readSnapshot(content: string | null | undefined): Snapshot | null {
  if (!content) return null;
  try {
    const { docs } = JSON.parse(content) as Partial<Snapshot>;
    return typeof docs === "string" && /^https?:\/\//.test(docs) ? { docs } : null;
  } catch {
    return null;
  }
}

/** This page's snapshot, when it is a published workbench. */
export const SNAPSHOT: Snapshot | null =
  typeof document === "undefined" ? null : readSnapshot(document.querySelector('meta[name="exuvia-snapshot"]')?.getAttribute("content"));

/** One answer on file. */
interface Entry {
  file: string;
  /** A gzipped Arrow stream; otherwise JSON. */
  arrow?: boolean;
  /** Only this many of the table's rows, its first, are on file. */
  rows?: number;
}

/** `snapshot.json`. */
export interface Manifest {
  /** The run parameters the answers are for. */
  params: Record<string, unknown>;
  /** Each node's latest run, whose output is the one on file. */
  runs: Record<string, string>;
  entries: Record<string, Entry>;
}

/** Something that needs a server, asked of a page that has none. The person has been told (`onNeedsServer`). */
export class NeedsServer extends Error {
  constructor(readonly what: string) {
    super(`${what} needs exuvia running: this is a read-only demo.`);
    this.name = "NeedsServer";
  }
}

let tell: ((what: string) => void) | null = null;

/** Set by the page's notice (DemoNotice.tsx): called with what was tried. */
export function onNeedsServer(show: ((what: string) => void) | null): void {
  tell = show;
}

/** Say that `what` needs a server, and give the error to throw. */
export function needsServer(what: string): NeedsServer {
  tell?.(what);
  return new NeedsServer(what);
}

/** What does not change the answer on file. */
const IGNORED = ["limit", "offset", "run_id", "v", "b", "session"];

const sameValue = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

/** The run parameters asked for that are not the ones the snapshot was made at. */
function otherParams(asked: unknown, made: Record<string, unknown>): boolean {
  return !!asked && typeof asked === "object" && Object.entries(asked).some(([k, v]) => !sameValue(v, made[k]));
}

/**
 * What a request's answer is filed under (`answer_key` in
 * exuvia/workbench_publish.py): the path after `/api`, its query without what
 * does not change the answer here, and its SQL.
 */
export function answerKey(url: string, sql?: string): string {
  const u = new URL(url, "http://snapshot");
  for (const k of [...IGNORED, "params", "sql"]) u.searchParams.delete(k);
  const q = u.searchParams.toString();
  const path = u.pathname.replace(/^\/api(?=\/)/, "") + (q ? `?${q}` : "");
  return sql === undefined ? path : `${path} ${sql.replace(/\s+/g, " ").trim()}`;
}

/** What a page sends that nobody asked for: a server would note it, so here it goes nowhere. */
function unasked(path: string): unknown {
  if (path === "/presence" || /^\/views\/[^/]+\/(report|log)$/.test(path)) return { ok: true };
  if (/^\/views\/[^/]+\/refresh$/.test(path)) return { live: [], started: [], skipped: {} };
  return undefined;
}

/** What someone tried, as the start of a sentence: "… needs exuvia running". */
export function whatNeedsServer(method: string, path: string): string {
  if (/\/export$|^\/code\/archive/.test(path)) return "Downloading";
  if (/^\/(query|views\/[^/]+\/query|timeline\/[^/]+\/query)$/.test(path) || /\/filter$/.test(path)) return "Querying, filtering or sorting data";
  if (path.startsWith("/agent")) return "The agent";
  if (/^\/(run|run-stale|backfill)$|\/run$|^\/runs\//.test(path)) return "Running nodes";
  if (/^\/(packages|npm)/.test(path)) return "Changing packages";
  if (path.startsWith("/env")) return "Setting variables";
  if (/\/schedule/.test(path)) return "Changing a schedule";
  if (path.startsWith("/catalogs")) return "Connecting data sources";
  if (/\/data$|\/data\//.test(path)) return "Reading that output";
  if (method === "GET") return "That";
  return "Changing the project";
}

let manifest: Promise<Manifest> | null = null;

async function file(path: string): Promise<Response> {
  const res = await fetch(new URL(path, document.baseURI));
  if (!res.ok) throw new Error(`This demo's ${path} could not be read (${res.status}).`);
  return res;
}

function readManifest(): Promise<Manifest> {
  manifest ??= file("snapshot.json").then((r) => r.json() as Promise<Manifest>);
  manifest.catch(() => (manifest = null));
  return manifest;
}

const answered = (body: BodyInit | null, type: string, status = 200) =>
  new Response(body, { status, headers: { "Content-Type": type, ETag: 'W/"snapshot"' } });
const json = (value: unknown) => answered(JSON.stringify(value), "application/json");

/** A gzipped file's bytes, whether the host sent them as they are or had the browser unpack them. */
async function unpacked(res: Response): Promise<ArrayBuffer> {
  const bytes = await res.arrayBuffer();
  const [a, b] = new Uint8Array(bytes, 0, Math.min(2, bytes.byteLength));
  if (a !== 0x1f || b !== 0x8b) return bytes;
  return new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream("gzip"))).arrayBuffer();
}

/** Tables whose missing rows the person has been told about: once each, however far they scroll. */
const toldRows = new Set<string>();

/** The answer on file to a request, or {@link NeedsServer}. `read` gets a file beside the page. */
export async function answer(made: Manifest, url: string, init: RequestInit = {}, read = file): Promise<Response> {
  const method = init.method ?? "GET";
  const u = new URL(url, "http://snapshot");
  const path = answerKey(u.pathname);
  const body = typeof init.body === "string" ? (JSON.parse(init.body) as Record<string, unknown>) : {};
  const quiet = method === "POST" ? unasked(path) : undefined;
  if (quiet !== undefined) return json(quiet);
  const params = u.searchParams.has("params") ? JSON.parse(u.searchParams.get("params")!) : body.params;
  if (otherParams(params, made.params)) throw needsServer("Changing a parameter");
  const sql = u.searchParams.get("sql") ?? body.sql;
  const entry = method === "GET" || typeof sql === "string" ? made.entries[answerKey(url, typeof sql === "string" ? sql : undefined)] : undefined;
  if (!entry) {
    // Reads the page makes by itself fail quietly, where they are shown; what a person asked for is answered with the notice.
    const what = whatNeedsServer(method, path);
    if (method !== "GET" || typeof sql === "string" || /\/browse$/.test(path) || u.searchParams.has("refresh")) throw needsServer(what);
    throw new NeedsServer(what);
  }
  const run = u.searchParams.get("run_id");
  const node = /^\/nodes\/([^/]+)\/(?:data|stats)$/.exec(path)?.[1];
  if (run && node && made.runs[decodeURIComponent(node)] !== run) throw new NeedsServer("An earlier run's output");
  if (entry.rows !== undefined && Number(u.searchParams.get("offset") ?? 0) >= entry.rows) {
    const what = `This demo has the first ${entry.rows.toLocaleString("en-US")} rows of the table. Reading the rest`;
    if (toldRows.has(entry.file)) throw new NeedsServer(what);
    toldRows.add(entry.file);
    throw needsServer(what);
  }
  if (new Headers(init.headers).get("If-None-Match")) return answered(null, "application/json", 304);
  const res = await read(entry.file);
  return entry.arrow ? answered(await unpacked(res), "application/vnd.apache.arrow.stream") : json(await res.json());
}

/** `fetch` for the project's API: from the server, or from the files of a published workbench. */
export async function apiFetch(url: string, init?: RequestInit): Promise<Response> {
  if (!SNAPSHOT) return fetch(url, init);
  return answer(await readManifest(), url, init);
}

/** What the page uses of an EventSource. */
export type Events = Pick<EventSource, "onopen" | "onerror" | "onmessage" | "close">;

/** The project's live updates. A published workbench has none: it says hello, once, and is quiet. */
export function openEvents(url: string): Events {
  if (!SNAPSHOT) return new EventSource(url);
  const events: Events = { onopen: null, onerror: null, onmessage: null, close: () => clearTimeout(hello) };
  const hello = setTimeout(() => {
    const es = events as EventSource;
    es.onopen?.(new Event("open"));
    es.onmessage?.(new MessageEvent("message", { data: '{"type":"hello"}' }));
  });
  return events;
}

/** The page's own folder, where a published workbench is: `/demos/climate/workbench/`. */
export const snapshotRoot = (): string => new URL("./", document.baseURI).pathname;
