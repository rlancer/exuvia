/**
 * The host page's side of a view: builds the sandboxed iframe document and
 * answers its requests (protocol.ts). The host is the gatekeeper: it answers
 * `table`/`json` only for nodes in the view's `reads`, and sends every data
 * request to the view-scoped routes (`/api/views/{name}/data/{node}`,
 * `/api/views/{name}/query`), which refuse other nodes on the server too.
 * It reads a document only when the view lists it in `docs`, and opens what
 * a view links to through the page's own `open` (frame.tsx `ViewOpenContext`).
 * An action (`copyLink`, `share`, `run`) it passes to the page only when the
 * view lists it in `actions` and a click in the view asked for it; the page
 * then does it in its own UI, for someone allowed to (frame.tsx).
 */
import { api, apiUrl, type ProjectView, type ViewData } from "../api";
import { noteInput } from "../awake";
import { docNameOf, docPathOf } from "../docLinks";
import { saveQuery, saveUrl, viewExportUrl } from "../download";
import { SNAPSHOT, snapshotRoot } from "../snapshot";
import {
  CHANNEL,
  isToHost,
  type ActionKind,
  type AgentContext,
  type AgentNews,
  type CompiledBundle,
  type ConsoleMessage,
  type ErrorPhase,
  type Method,
  type OpenKind,
  type Params,
  type ParamsState,
  type RequestArgs,
  type ResultOf,
  type RunRequest,
  type RunResult,
  type ScriptOutcome,
  type ToFrameBody,
  type ToHost,
  type ViewSession,
  type ViewStep,
} from "./protocol";
import type { ViewTables } from "./tables";

declare const __EXUVIA_BUILD__: string;

/** The theme variables a view's CSS can use (`var(--text)`), light and dark. */
const BASE_CSS = `
:root{--bg:#f6f5f1;--panel:#fff;--panel-2:#f0eee8;--line:#e2dfd6;--text:#1b1c1f;--muted:#6c6a63;--faint:#9a978d;
--accent:#3b6fd8;--fresh:#2f8f5b;--stale:#c98a12;--failed:#c4413a;--running:#3b6fd8;
--mono:"JetBrains Mono","Cascadia Code",ui-monospace,SFMono-Regular,Consolas,monospace;
--sans:"Inter",ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif;color-scheme:light}
:root[data-theme=dark]{--bg:#111214;--panel:#17181b;--panel-2:#1d1f23;--line:#2a2c31;--text:#e9e7e1;--muted:#9b998f;
--faint:#6d6b64;--accent:#6f9bff;--fresh:#4cc38a;--stale:#f2b84b;--failed:#ef6b62;--running:#6f9bff;color-scheme:dark}
*{box-sizing:border-box}html,body{margin:0}
body{background:var(--bg);color:var(--text);font:13px/1.45 var(--sans);-webkit-font-smoothing:antialiased}
body .vega-embed{display:block}
a{color:var(--accent)}:where(a.exv-link){text-underline-offset:2px;cursor:pointer}
.exv-error{margin:16px;padding:10px 12px;border:1px solid var(--failed);border-radius:6px;color:var(--text)}
.exv-error pre{margin:6px 0 0;font:12px/1.45 var(--mono);white-space:pre-wrap}`;

/** Where the page fetches the runtime script (built into exuvia/static/view-runtime/, served under the API). */
export function runtimeUrl(): string {
  const build = typeof __EXUVIA_BUILD__ === "string" ? __EXUVIA_BUILD__ : "dev";
  return SNAPSHOT ? `${snapshotRoot()}view-runtime/runtime.js?b=${build}` : apiUrl(`/api/view-runtime/runtime.js?b=${build}`);
}

let runtimeSource: Promise<string> | null = null;

/** The runtime's source, fetched once per page (same origin, so the API token cookie rides along if set). */
function loadRuntime(): Promise<string> {
  runtimeSource ??= fetch(runtimeUrl()).then((r) => {
    if (!r.ok) throw new Error(`views runtime: ${r.status} ${r.statusText} (run \`npm run build\` in ui/)`);
    return r.text();
  });
  runtimeSource.catch(() => (runtimeSource = null));
  return runtimeSource;
}

/** Runs in the frame: wait for the runtime's source from the page and evaluate it. */
const BOOTSTRAP = `(function(){var C=${JSON.stringify(CHANNEL)};
function boot(e){var d=e.data;if(e.source!==parent||!d||d.channel!==C||d.type!=="runtime")return;
removeEventListener("message",boot);(0,eval)(d.source+"\\n//# sourceURL=exuvia-view-runtime.js");}
addEventListener("message",boot);parent.postMessage({channel:C,type:"boot"},"*");})();`;

function nonce(): string {
  const b = new Uint8Array(16);
  crypto.getRandomValues(b);
  return btoa(String.fromCharCode(...b));
}

/**
 * The iframe document: theme variables and a bootstrap script, nothing else.
 * The frame fetches nothing (a sandboxed frame's opaque origin would not be
 * allowed to reach a local server anyway): its CSP names no address, only
 * bytes the frame already holds (data: and blob:, the view's own pictures,
 * fonts, sounds and models), so a view cannot reach the API, the internet or anything else, and lets only
 * the bootstrap (by nonce) and code it evaluates (the runtime, then the
 * view's compiled files) run. `dark`: the page's theme, written on the root
 * so the frame's first paint is already in it (the runtime keeps it in step
 * from then on); a frame that waited for the runtime would paint light first.
 */
export function frameDocument(dark = false, n = nonce()): string {
  const csp = [
    "default-src 'none'",
    `script-src 'nonce-${n}' 'unsafe-eval'`,
    "style-src 'unsafe-inline'",
    "img-src data: blob:",
    "font-src data: blob:",
    "media-src data: blob:",
    "connect-src data: blob:",
    "form-action 'none'",
    "base-uri 'none'",
  ].join("; ");
  const theme = dark ? "dark" : "light";
  return `<!doctype html><html data-theme="${theme}" style="color-scheme:${theme}"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="${csp}">
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>${BASE_CSS}</style></head><body><div id="root"></div>
<script nonce="${n}">${BOOTSTRAP}</script></body></html>`;
}

export type FrameStatus =
  | { phase: "loading" | "compiled" | "rendered" }
  | { phase: ErrorPhase; error: string; file?: string; line?: number; stack?: string; ms?: number };

/** A frame's status when something went wrong: what the view's error list shows. */
export type FrameError = Extract<FrameStatus, { error: string }>;

export interface BridgeOptions {
  /** Change the parameter set the view shows; resolves with the new state. */
  setParams: (params: Params) => Promise<ParamsState>;
  onStatus: (s: FrameStatus) => void;
  /** What the view wrote to its console. */
  onConsole?: (m: ConsoleMessage) => void;
  /** Where the view's files and data come from instead of the view as it is now: a timeline post's view, pinned. */
  source?: ViewSource;
  /** What the view tells the agent of itself (`useAgentContext`). */
  onContext?: (context: AgentContext | null) => void;
  /** Open what the view links to (`open`, `<Link>`); rejects with why when there is no such thing. */
  open: (kind: OpenKind, target: string) => Promise<void>;
  /** Who is looking and where (`useSession`), as the frame is loaded. */
  session: ViewSession;
  /** Do an action the view declares and a click asked for; rejects with why when this person or page can't. */
  act: PageActions;
  /** Whether a person just clicked or typed in the view; by default `userActivated(frame)`. */
  activated?: () => boolean;
}

/** Arguments handed to the page's `run` action once the bridge has checked manifest, click, and reads. */
export interface PageRunRequest {
  nodes: string[];
  params: Params;
  refresh: boolean;
  /** Why `nodes` is empty when `refresh` is false (still passed to the page so authorization is checked first). */
  emptyReason?: "already_fresh" | "already_running";
}

/** Arguments handed to the page's `openExternal` action once the bridge checked manifest and click. */
export interface PageExternalLinkRequest {
  url: string;
  node?: string;
  column?: string;
  params: Params;
}

/** Arguments handed to the page's `action` handler once the bridge has checked manifest and click. */
export interface PageActionRequest {
  name: string;
  args: Record<string, unknown>;
}

/** The page's side of a view's actions, once the bridge has let one through. */
export interface PageActions {
  /** Copy the view's address; resolves with it. */
  copyLink: () => Promise<string>;
  share: () => Promise<void>;
  /** Run `nodes` at `params`, at once (a project locked with `run_confirm` asks first); resolves with a distinct outcome and optional requestId. Rejects when this person may not run. */
  run: (req: PageRunRequest) => Promise<RunResult>;
  /** Verify and confirm an external HTTPS citation in trusted UI before opening in a new tab (#738). */
  openExternal?: (req: PageExternalLinkRequest) => Promise<ResultOf["openExternal"]>;
  /** Return safe metadata for hub OAuth integrations installed on this hub. */
  integrations?: () => Promise<ResultOf["integrations"]>;
  /** Ask the person to confirm and complete an OAuth integration connect/reconnect flow in trusted host UI. */
  connect?: (id: string) => Promise<ResultOf["connect"]>;
  /** Ask the person to confirm and run a declared project action (`actions/<name>.py`) in trusted host UI. */
  action?: (req: PageActionRequest) => Promise<ResultOf["action"]>;
  /** Open the page's request to the project's owner to let viewers chat with the agent. */
  requestChat?: () => void;
  /** The view's own chat with the agent (agentChat.ts). */
  agent?: { ask: (turn: number, text: string) => Promise<void>; stop: () => void; reset: () => void };
  /** The editable tables of the view, read and saved as the person looking (tables.ts). */
  tables?: Pick<ViewTables, "read" | "changes" | "save" | "undo" | "apply">;
}

/**
 * Whether a person just clicked or typed in `frame`. A click in a frame
 * gives the page transient user activation too, but so does a click
 * anywhere on the page, such as the one that opened the view: the frame
 * must also hold the focus, which a click in it gives it and a sandboxed
 * frame can't take by itself. (Without `navigator.userActivation`, the
 * focus alone.)
 */
export function userActivated(frame: HTMLIFrameElement): boolean {
  const ua = (navigator as Navigator & { userActivation?: { isActive: boolean } }).userActivation;
  return (ua ? ua.isActive : true) && document.activeElement === frame;
}

/** Why the view may not ask for `kind`, or null when its view.json lists it in `actions`. */
export function actionRefusal(view: Pick<ProjectView, "name" | "actions">, kind: ActionKind): string | null {
  return (view.actions ?? []).includes(kind) ? null : `View ${view.name} does not declare the action ${kind}: add it to "actions" in view.json.`;
}

/** Why the view may not invoke declared project action `actionName`, or null when its view.json lists `"action:<name>"`. */
function projectActionRefusal(view: Pick<ProjectView, "name" | "actions">, actionName: string): string | null {
  const entry = `action:${actionName}` as const;
  return (view.actions ?? []).includes(entry)
    ? null
    : `View ${view.name} does not declare "${entry}": add it to "actions" in view.json.`;
}

/**
 * Pick which read nodes to run for a `run()` call: with `refresh`, every
 * target (or every read node) runs even when fresh; otherwise only targets
 * that are missing or stale and not already queued or running.
 */
export function selectNodesToRun(
  view: Pick<ProjectView, "outputs">,
  asked?: string[],
  refresh = false,
): { nodes: string[]; emptyReason?: "already_fresh" | "already_running" } {
  const targets = asked !== undefined ? [...new Set(asked.map((n) => splitOutput(n).node))] : view.outputs.map((o) => o.node);
  if (refresh) {
    return targets.length ? { nodes: targets } : { nodes: [], emptyReason: "already_fresh" };
  }
  const byNode = new Map(view.outputs.map((o) => [o.node, o]));
  const nodes = targets.filter((n) => {
    const o = byNode.get(n);
    return !o || ((o.state !== "fresh" || !o.artifact_id) && o.state !== "running" && o.state !== "queued");
  });
  if (nodes.length) return { nodes };
  const anyBusy = targets.some((n) => {
    const o = byNode.get(n);
    return o?.state === "running" || o?.state === "queued";
  });
  return { nodes: [], emptyReason: anyBusy ? "already_running" : "already_fresh" };
}

/** A view's compiled bundle and data from somewhere other than the live view routes (a timeline post, pinned). */
export interface ViewSource {
  bundle: () => Promise<{ name: string; title: string; entry: string; reads: string[]; bundle: CompiledBundle }>;
  data: (node: string, part: string | null) => Promise<ViewData>;
  query: (sql: string) => Promise<ArrayBuffer>;
  /** What the view is told when it asks to change its parameters or download: it shows one fixed moment. */
  fixed: string;
}

/** `fit.coefs` names the `coefs` output of a node `fit` that returns several; `fit` names the node's only output. */
export function splitOutput(name: string): { node: string; part: string | null } {
  const dot = name.indexOf(".");
  return dot < 0 ? { node: name, part: null } : { node: name.slice(0, dot), part: name.slice(dot + 1) };
}

/** Why the host refuses a node (or `node.part`), or null when the view may read it. */
export function refusal(view: Pick<ProjectView, "name" | "reads">, name: string): string | null {
  const { node } = splitOutput(name);
  return view.reads.includes(node) ? null : `View ${view.name} does not read ${node}: add it to "reads" in view.json.`;
}

/** Why the view may not show a table's editor, or null when its view.json names it in `edits`. */
export function editRefusal(view: Pick<ProjectView, "name" | "edits">, table: string): string | null {
  return (view.edits ?? []).includes(table) ? null : `View ${view.name} does not edit ${table}: add it to "edits" in view.json.`;
}

/** The path of a document the view may read (`docs` in view.json), or why it may not. */
export function docOf(view: Pick<ProjectView, "name" | "docs">, name: string): string {
  const path = docPathOf(name);
  if (!path) throw new Error(`${name} is not a document name: README, plan or research/notes.`);
  if (!(view.docs ?? []).includes(docNameOf(path)))
    throw new Error(`View ${view.name} does not read the document ${docNameOf(path)}: add it to "docs" in view.json.`);
  return path;
}

/** What a `table`/`json` request for `name` reads, or why it cannot. */
export function resolveOutput(
  outputs: ProjectView["outputs"],
  name: string,
  method: "table" | "json",
): { node: string; part: string | null; artifact_id: string } {
  const { node, part } = splitOutput(name);
  const other = method === "table" ? "json" : "table";
  const out = outputs.find((o) => o.node === node);
  if (!out?.artifact_id) throw new Error(`${node} has no output yet for these parameters (views never run nodes).`);
  if (out.kind === "multi") {
    const parts = out.parts ?? [];
    const names = parts.map((p) => `${node}.${p.name}`).join(", ");
    if (part === null) throw new Error(`${node} has several outputs: read one of ${names}.`);
    const found = parts.find((p) => p.name === part);
    if (!found) throw new Error(`${node} has no output ${part}: it has ${names}.`);
    if (found.kind !== method) throw new Error(`${name} is ${found.kind}, not ${method === "table" ? "a table" : "JSON"}: use ${other}().`);
    return { node, part, artifact_id: out.artifact_id };
  }
  if (part !== null) throw new Error(`${node} has a single output: read it as ${node}.`);
  if (method === "table" && out.kind !== "table") throw new Error(`${node}'s output is ${out.kind}, not a table: use json().`);
  if (method === "json" && out.kind !== "json") throw new Error(`${node}'s output is ${out.kind}, not JSON: use table().`);
  return { node, part, artifact_id: out.artifact_id };
}

export class ViewBridge {
  private view: ProjectView;
  private params: ParamsState;
  private dark: boolean;
  private cache = new Map<string, Promise<ResultOf["table"] | ResultOf["json"]>>();
  private refreshing: string[] = [];
  private session: ViewSession;
  private scripts = new Map<number, (o: ScriptOutcome) => void>();
  private scriptSeq = 0;
  /** Whether a person has clicked or typed in this frame since it loaded. */
  private used = false;

  constructor(
    private frame: HTMLIFrameElement,
    view: ProjectView,
    params: ParamsState,
    dark: boolean,
    private opts: BridgeOptions,
  ) {
    this.view = view;
    this.params = params;
    this.dark = dark;
    this.session = opts.session;
  }

  /** Start answering the frame; returns the function that stops it. */
  start(): () => void {
    const on = (e: MessageEvent) => {
      if (e.source !== this.frame.contentWindow || !isToHost(e.data)) return;
      void this.handle(e.data);
    };
    window.addEventListener("message", on);
    return () => window.removeEventListener("message", on);
  }

  private post(msg: ToFrameBody, transfer: Transferable[] = []): void {
    this.frame.contentWindow?.postMessage({ channel: CHANNEL, ...msg }, "*", transfer);
  }

  /** New view info or parameter set: tell the frame which outputs changed. */
  update(view: ProjectView, params: ParamsState): void {
    const before = new Map(this.view.outputs.map((o) => [o.node, o.artifact_id]));
    const changed = view.outputs.filter((o) => before.get(o.node) !== o.artifact_id).map((o) => o.node);
    const paramsChanged = JSON.stringify(params.params) !== JSON.stringify(this.params.params);
    this.view = view;
    this.params = params;
    if (changed.length || paramsChanged) this.post({ type: "changed", nodes: changed, params });
  }

  /** The read nodes being re-run, for the view's `useRefreshing()`. */
  setRefreshing(nodes: string[]): void {
    if (nodes.join() === this.refreshing.join()) return;
    this.refreshing = nodes;
    this.post({ type: "refreshing", nodes });
  }

  /** Push the latest status and progress of a tracked `run()` request to the frame (`useRun`, `onRun`, `waitForRun`). */
  postRunUpdate(run: RunRequest): void {
    this.post({ type: "runUpdate", run });
  }

  /** What came of a message the view sent the agent (`useAgent`). */
  tellAgent(turn: number, news: AgentNews): void {
    this.post({ type: "agent", turn, news });
  }

  /** Who is looking, or what the view may ask for, changed (`useSession`). */
  setSession(session: ViewSession): void {
    if (JSON.stringify(session) === JSON.stringify(this.session)) return;
    this.session = session;
    this.post({ type: "session", session });
  }

  /** Editable tables somebody changed, or whose edits were applied (`useEditable`). */
  tablesChanged(tables: string[]): void {
    this.post({ type: "tables", tables });
  }

  private activated(): boolean {
    return this.opts.activated ? this.opts.activated() : userActivated(this.frame);
  }

  setTheme(dark: boolean): void {
    if (dark === this.dark) return;
    this.dark = dark;
    this.post({ type: "theme", dark });
  }

  /**
   * Replay `steps` in the frame (script.ts), once it has rendered: resolves
   * with what each step did. Nothing a step does counts as a click of the
   * person's, so it sets off none of the view's actions.
   */
  runScript(steps: ViewStep[]): Promise<ScriptOutcome> {
    const id = ++this.scriptSeq;
    return new Promise((resolve) => {
      this.scripts.set(id, resolve);
      this.post({ type: "script", id, steps });
    });
  }

  private async handle(msg: ToHost): Promise<void> {
    if (msg.type === "boot") {
      this.opts.onStatus({ phase: "loading" });
      try {
        this.post({ type: "runtime", source: await loadRuntime() });
      } catch (e) {
        this.opts.onStatus({ phase: "compile", error: (e as Error).message });
      }
      return;
    }
    if (msg.type === "ready") {
      this.opts.onStatus({ phase: "loading" });
      try {
        // The pre-compiled Rolldown bundle and Tier-1 npm modules come in one request: the frame fetches nothing itself.
        const source = this.opts.source;
        const got = source
          ? await source.bundle()
          : await api.viewBundle(this.view.name, this.view.hash).then((b) => ({
              name: b.name,
              title: b.title,
              entry: b.entry,
              reads: b.reads,
              bundle: {
                ok: b.ok,
                code: b.code,
                css: b.css,
                css_warnings: b.css_warnings,
                line_map: b.line_map,
                npm: b.npm,
                error: b.error,
              },
            }));
        this.post({
          type: "load",
          view: { ...got, edits: this.view.edits ?? [], docs: this.view.docs ?? [], actions: this.view.actions ?? [] },
          params: this.params,
          dark: this.dark,
          refreshing: this.refreshing,
          session: this.session,
        });
      } catch (e) {
        this.opts.onStatus({ phase: "compile", error: `Could not load the view: ${(e as Error).message}` });
      }
      return;
    }
    if (msg.type === "status") {
      this.opts.onStatus(
        "error" in msg ? { phase: msg.phase, error: msg.error, file: msg.file, line: msg.line, stack: msg.stack, ms: msg.ms } : { phase: msg.phase },
      );
      return;
    }
    if (msg.type === "console") {
      this.opts.onConsole?.({ level: msg.level, text: msg.text, file: msg.file, line: msg.line, ms: msg.ms });
      return;
    }
    if (msg.type === "context") {
      this.opts.onContext?.(msg.context);
      return;
    }
    if (msg.type === "input") {
      noteInput();
      // The frame's word is not enough: the browser says whether it was a person. It may hear of the click after we do.
      this.used ||= this.activated();
      if (!this.used) setTimeout(() => (this.used ||= this.activated()), 100);
      return;
    }
    if (msg.type === "scripted") {
      this.scripts.get(msg.id)?.({ steps: msg.steps, requests: msg.requests });
      this.scripts.delete(msg.id);
      return;
    }
    try {
      const result = await this.answer(msg.method, msg.args);
      if (result instanceof ArrayBuffer) {
        const copy = result.slice(0); // the cached buffer stays usable
        this.post({ type: "response", id: msg.id, ok: true, result: copy }, [copy]);
      } else if (
        msg.method === "fileBytes" &&
        result &&
        typeof result === "object" &&
        "bytes" in result &&
        (result as { bytes: unknown }).bytes instanceof ArrayBuffer
      ) {
        const r = result as { bytes: ArrayBuffer; media_type: string };
        const copy = r.bytes.slice(0);
        this.post({ type: "response", id: msg.id, ok: true, result: { bytes: copy, media_type: r.media_type } }, [copy]);
      } else this.post({ type: "response", id: msg.id, ok: true, result });
    } catch (e) {
      this.post({ type: "response", id: msg.id, ok: false, error: e instanceof Error ? e.message : String(e) });
    }
  }

  private async answer<M extends Method>(method: M, args: RequestArgs[M]): Promise<ResultOf[Method]> {
    const name = this.view.name;
    const source = this.opts.source;
    switch (method) {
      case "params":
        return this.params;
      case "setParams":
        if (source) throw new Error(source.fixed);
        return this.opts.setParams((args as RequestArgs["setParams"]).params);
      case "open": {
        const a = args as RequestArgs["open"];
        await this.opts.open(a.kind, a.target);
        return null;
      }
      case "integrations": {
        const refused = actionRefusal(this.view, "connect");
        if (refused) throw new Error(refused);
        if (!this.opts.act.integrations) return [];
        return this.opts.act.integrations();
      }
      case "action": {
        const req = args as RequestArgs["action"];
        const actionName = String(req?.name ?? "").trim();
        if (!actionName) throw new Error("action(name, args) requires a non-empty action name.");
        const refused = projectActionRefusal(this.view, actionName);
        if (refused) throw new Error(refused);
        if (!this.activated())
          throw new Error(`action("${actionName}") needs a click in the view: call it from an event handler, such as a button's onClick.`);
        if (source) throw new Error(source.fixed);
        if (!this.opts.act.action) throw new Error("Project actions are not enabled on this page.");
        const actionArgs = req?.args && typeof req.args === "object" && !Array.isArray(req.args) ? req.args : {};
        return this.opts.act.action({ name: actionName, args: actionArgs });
      }
      case "copyLink":
      case "share":
      case "run":
      case "openExternal":
      case "connect":
      case "ask": {
        const kind = method as ActionKind;
        const refused = actionRefusal(this.view, kind);
        if (refused) throw new Error(refused);
        // A view can't pop a dialog or start runs on its own, as it loads or on a timer: a person asks, with a click.
        if (!this.activated())
          throw new Error(`${kind}() needs a click in the view: call it from an event handler, such as a button's onClick.`);
        if (kind === "copyLink") return this.opts.act.copyLink();
        if (kind === "share") {
          await this.opts.act.share();
          return null;
        }
        if (kind === "openExternal") {
          if (!this.opts.act.openExternal) throw new Error("External links are not enabled on this page.");
          const ext = args as RequestArgs["openExternal"];
          if (ext.node) {
            const why = refusal(this.view, ext.node);
            if (why) throw new Error(why);
          }
          return this.opts.act.openExternal({ url: ext.url, node: ext.node, column: ext.column, params: this.params.params });
        }
        if (kind === "ask") {
          if (source) throw new Error(source.fixed);
          if (!this.opts.act.agent) throw new Error("The agent can't be asked on this page.");
          const { turn, text } = args as RequestArgs["ask"];
          await this.opts.act.agent.ask(turn, text);
          return null;
        }
        if (kind === "connect") {
          if (source) throw new Error(source.fixed);
          if (!this.opts.act.connect) throw new Error("Integrations are not enabled on this page.");
          const id = (args as RequestArgs["connect"]).id.trim();
          return this.opts.act.connect(id);
        }
        if (source) throw new Error(source.fixed);
        const runArgs = args as RequestArgs["run"];
        const asked = runArgs.nodes;
        const refresh = Boolean(runArgs.refresh);
        for (const n of asked ?? []) {
          const why = refusal(this.view, n);
          if (why) throw new Error(why);
        }
        // Even with nothing to run, the page says whether this person may: the answer doesn't depend on the data's state.
        const { nodes, emptyReason } = selectNodesToRun(this.view, asked, refresh);
        return this.opts.act.run({ nodes, params: this.params.params, refresh, emptyReason });
      }
      case "askRequest": {
        const refused = actionRefusal(this.view, "ask");
        if (refused) throw new Error(refused);
        if (!this.activated()) throw new Error("Asking for the chat needs a click in the view: call it from an event handler, such as a button's onClick.");
        if (source || !this.opts.act.requestChat) throw new Error("The chat can't be asked for on this page.");
        this.opts.act.requestChat();
        return null;
      }
      case "askStop":
      case "askReset": {
        const refused = actionRefusal(this.view, "ask");
        if (refused) throw new Error(refused);
        if (method === "askStop") this.opts.act.agent?.stop();
        else this.opts.act.agent?.reset();
        return null;
      }
      case "editable":
      case "editableChanges":
      case "saveRows":
      case "undoRows":
      case "applyRows": {
        const { table } = args as RequestArgs["applyRows"];
        const refused = editRefusal(this.view, table);
        if (refused) throw new Error(refused);
        if (source) throw new Error(source.fixed);
        const tables = this.opts.act.tables;
        if (!tables) throw new Error("Tables can't be filled in on this page.");
        if (method === "editable") {
          const { offset, limit, find, show } = args as RequestArgs["editable"];
          return tables.read(table, { offset, limit, find, show });
        }
        if (method === "editableChanges") {
          const { before, key } = args as RequestArgs["editableChanges"];
          return tables.changes(table, { before, key });
        }
        // What is saved is saved under the person's name. An edit is often saved a while after the last key
        // (leaving a field, a pause in typing), so it needs them to have used the view, not to have just clicked.
        this.used ||= this.activated();
        if (!this.used) throw new Error(`Rows of ${table} are saved for the person using the view: click or type in it first.`);
        if (method === "saveRows") return tables.save(table, (args as RequestArgs["saveRows"]).edits);
        if (method === "undoRows") return tables.undo(table, (args as RequestArgs["undoRows"]).revision);
        await tables.apply(table);
        return null;
      }
      case "doc": {
        // View-scoped doc route enforces view.docs AND #739 app-scoped reader approval.
        const d = await api.viewDoc(name, docOf(this.view, (args as RequestArgs["doc"]).name));
        return { name: d.name, title: d.title, text: d.source };
      }
      case "fileMeta": {
        const a = args as RequestArgs["fileMeta"];
        return (await api.viewSourceFileMeta(name, a.id)) as unknown as ResultOf["fileMeta"];
      }
      case "filePreview": {
        const a = args as RequestArgs["filePreview"];
        return (await api.viewSourceFilePreview(name, a.id, a.attachment)) as unknown as ResultOf["filePreview"];
      }
      case "fileBytes": {
        const a = args as RequestArgs["fileBytes"];
        return api.viewSourceFileBytes(name, a.id, a.attachment);
      }
      case "fileDownload": {
        const a = args as RequestArgs["fileDownload"];
        // Verify authorization first so 403/404/410 surfaces cleanly to the view.
        await api.viewSourceFileMeta(name, a.id);
        saveUrl(api.viewSourceFileDownloadUrl(name, a.id, a.attachment));
        return null;
      }
      case "query":
        if (source) return source.query((args as RequestArgs["query"]).sql);
        return api.viewQuery(name, (args as RequestArgs["query"]).sql, this.params.params);
      case "search": {
        if (source) throw new Error(source.fixed);
        const a = args as RequestArgs["search"];
        const refused = refusal(this.view, a.node);
        if (refused) throw new Error(refused);
        return (await api.viewSearch(name, a.node, a, this.params.params)) as ResultOf["search"];
      }
      case "download": {
        if (source) throw new Error(source.fixed);
        const a = args as RequestArgs["download"];
        // The frame cannot save files (its sandbox has no allow-downloads): the page does.
        if (a.sql !== undefined) {
          await saveQuery(a.sql, a.format, { view: name, params: this.params.params, filename: a.filename });
          return null;
        }
        const asked = a.node ?? "";
        const refused = refusal(this.view, asked);
        if (refused) throw new Error(refused);
        // Say what is wrong here: a link's failure never reaches the view.
        try {
          resolveOutput(this.view.outputs, asked, "table");
        } catch (e) {
          if (a.format !== "json") throw e;
          resolveOutput(this.view.outputs, asked, "json");
        }
        const { node, part } = splitOutput(asked);
        saveUrl(viewExportUrl(name, node, a.format, { part, params: this.params.params, filename: a.filename }));
        return null;
      }
      case "table":
      case "json": {
        const asked = (args as RequestArgs["table"]).node;
        const refused = refusal(this.view, asked);
        if (refused) throw new Error(refused);
        const { node, part, artifact_id } = resolveOutput(this.view.outputs, asked, method);
        // An artifact id names its content (every part of it), so an answer for it never goes stale.
        const key = `${asked}@${artifact_id}`;
        let hit = this.cache.get(key);
        if (!hit) {
          const got = source ? source.data(node, part) : api.viewData(name, node, this.params.params, part ?? undefined, artifact_id);
          hit = got.then((d) => {
            if (d.kind === "table") return d.arrow;
            if (d.kind === "json") return d.value;
            throw new Error(`${asked} has no output yet for these parameters.`);
          });
          hit.catch(() => this.cache.delete(key));
          this.cache.set(key, hit);
        }
        return hit;
      }
    }
    throw new Error(`unknown method ${method as string}`);
  }
}
