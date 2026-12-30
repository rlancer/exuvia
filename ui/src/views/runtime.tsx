/**
 * The views runtime: the only script a view's sandboxed iframe loads. It
 * waits for the host page to send the view's files, compiles them in the
 * browser (loader.ts) and renders the entry file's default export. React,
 * Arrow, Vega-Embed and the TSX compiler are bundled here (vite.runtime.config.ts),
 * so nothing is fetched from the internet.
 */
import * as React from "react";
import * as jsxRuntime from "react/jsx-runtime";
import * as ReactDOM from "react-dom";
import * as ReactDOMClient from "react-dom/client";
import * as Arrow from "apache-arrow";
import vegaEmbed, * as VegaEmbed from "vega-embed";
import {
  CHANNEL,
  CONSOLE_LEVELS,
  isToFrame,
  type ErrorPhase,
  type Method,
  type RequestArgs,
  type RequestSeen,
  type ResultOf,
  type ToFrame,
  type ToHostBody,
  type ViewStep,
} from "./protocol";
import { ViewError, evaluateBundle, whereOf } from "./loader";
import { consoleText } from "./console";
import { runSteps } from "./script";
import { onBundledVegaLite } from "./vegaSchema";
import { createAwaited } from "./awaited";
import * as sdk from "./sdk";

let currentLineMap: Record<string, [string, number]> | undefined;

/** A module object an `import x from` / `import * as x from` both work with. */
function esm(ns: object, def: unknown = ns): Record<string, unknown> {
  return { ...(ns as Record<string, unknown>), __esModule: true, default: def };
}

const { internal, ...sdkApi } = sdk;
void internal;

/**
 * The Vega charts on the page, for a script's `eval` (`charts[0].view.signal("brush")`):
 * a view's code keeps its chart to itself, so the runtime, whose `vega-embed`
 * the view imports, remembers each one for as long as its element is there.
 */
interface Chart {
  el: Element;
  view: unknown;
  spec: unknown;
  vgSpec: unknown;
}
let charts: Chart[] = [];

const embed = (async (el: HTMLElement | string, spec: never, opts?: never) => {
  const result = await vegaEmbed(el, onBundledVegaLite(spec), opts);
  const node = typeof el === "string" ? document.querySelector(el) : el;
  if (node) charts = [...charts.filter((c) => c.el !== node && c.el.isConnected), { el: node, view: result.view, spec: result.spec, vgSpec: result.vgSpec }];
  return result;
}) as typeof vegaEmbed;
// What the package hangs on its default export (its version, vega, vegaLite), with this embed in place of its own.
Object.assign(embed, vegaEmbed, { embed, default: embed });

/** Every package a view may import by bare name. */
export const BUILTINS: Record<string, unknown> = {
  react: esm(React, React),
  "react/jsx-runtime": esm(jsxRuntime),
  "react-dom": esm(ReactDOM, ReactDOM),
  "react-dom/client": esm(ReactDOMClient, ReactDOMClient),
  "apache-arrow": esm(Arrow),
  // `import embed from "vega-embed"` is the package's way; `import { embed }` works too.
  "vega-embed": esm({ ...VegaEmbed, embed }, embed),
  exuvia: esm(sdkApi),
};

function post(msg: ToHostBody): void {
  window.parent.postMessage({ channel: CHANNEL, ...msg }, "*");
}

function report(phase: ErrorPhase, e: unknown): void {
  const err = e instanceof Error ? e : new Error(String(e));
  // A file that would not compile or load says where itself; anything else, its stack.
  const at = err instanceof ViewError && err.file ? { file: err.file, line: err.line } : whereOf(err.stack, currentLineMap);
  post({ type: "status", phase, error: err.message, file: at?.file, line: at?.line, stack: err.stack, ms: Math.round(performance.now()) });
}

// -- the console ------------------------------------------------------------------
// How much of a console a frame passes on: a view that logs on every frame
// of an animation must not flood the page that hosts it.
const CONSOLE_MAX = 400;
let consoleSent = 0;

/**
 * Pass on what the view (and the libraries it uses: Vega warns here about a
 * field it did not find) writes to the console, with the view file and line
 * that wrote it when the stack names one. The console itself still gets it.
 * This is how someone who can't open the browser's devtools, the agent that
 * wrote the view, reads it.
 */
function watchConsole(): void {
  for (const level of CONSOLE_LEVELS) {
    const real = console[level].bind(console);
    console[level] = (...args: unknown[]) => {
      real(...args);
      if (consoleSent >= CONSOLE_MAX) return;
      try {
        const last = ++consoleSent === CONSOLE_MAX;
        const at = whereOf(new Error().stack, currentLineMap);
        const text = consoleText(args) + (last ? "\n(the view's console is not passed on after this: it has written too much)" : "");
        post({ type: "console", level, text, file: at?.file, line: at?.line, ms: Math.round(performance.now()) });
      } catch {
        /* what can't be told is left to the console */
      }
    };
  }
}

// -- requests to the host ---------------------------------------------------------
let seq = 0;
const pending = new Map<number, { resolve: (v: unknown) => void; reject: (e: Error) => void; seen: RequestSeen }>();
// What the view asked the page for, lately: a script's result says which requests its steps set off.
const REQUESTS_KEPT = 200;
let requests: RequestSeen[] = [];

/**
 * Whether the view has what it asked for and has had its time to draw it:
 * what the renderer of its picture asks this frame (exuvia/render.py), since
 * the page's network is quiet both before a request leaves and while its
 * answer is on its way here, read and drawn.
 */
const awaited = createAwaited();
(window as unknown as { exuviaDrawn: () => boolean }).exuviaDrawn = awaited.drawn;

/** What a request is for, in a few words: the node, the SQL, the parameters. */
function brief(method: Method, args: unknown): string {
  const a = (args ?? {}) as Record<string, unknown>;
  const cut = (s: string) => (s.length > 300 ? `${s.slice(0, 300)}…` : s);
  if (method === "query") return cut(String(a.sql).replace(/\s+/g, " ").trim());
  if (method === "table" || method === "json") return String(a.node);
  if (method === "download") return cut(`${a.node ?? String(a.sql).replace(/\s+/g, " ").trim()} as ${a.format}`);
  if (method === "doc") return String(a.name);
  if (typeof a.table === "string") return method === "saveRows" ? cut(`${a.table}: ${JSON.stringify(a.edits)}`) : a.table;
  if (method === "open") return `${a.kind}:${a.target}`;
  if (method === "openExternal") return cut(String(a.url ?? ""));
  if (method === "ask") return cut(String(a.text ?? ""));
  if (method === "connect") return String(a.id ?? "");
  if (method === "fileMeta" || method === "filePreview" || method === "fileBytes" || method === "fileDownload")
    return a.attachment ? `${a.id}/${a.attachment}` : String(a.id ?? "");
  if (method === "setParams") return cut(JSON.stringify(a.params));
  if (method === "run") {
    const list = Array.isArray(a.nodes) ? a.nodes.join(", ") : "";
    return a.refresh ? (list ? `${list} (refresh)` : "(refresh)") : list;
  }
  return "";
}

function request<M extends Method>(method: M, args: RequestArgs[M]): Promise<ResultOf[M]> {
  const id = ++seq;
  const seen: RequestSeen = { method, what: brief(method, args), ms: Math.round(performance.now()) };
  requests = [...requests.slice(-(REQUESTS_KEPT - 1)), seen];
  awaited.asked(id, method, args);
  return new Promise<ResultOf[M]>((resolve, reject) => {
    pending.set(id, { resolve: resolve as (v: unknown) => void, reject, seen });
    window.parent.postMessage({ channel: CHANNEL, type: "request", id, method, args }, "*");
  });
}

// -- a script, replayed (script.ts) ---------------------------------------------------
/** Resolves once the view has waited on no request for a moment (its data has loaded, what a step set off has landed), or after `max`. */
async function settled(max: number): Promise<void> {
  const started = performance.now();
  let busy = started;
  // By the clock, not by the count of waits: a tab in the background gets its timers a second apart.
  for (let now = started; now - started < max && now - busy < 250; now = performance.now()) {
    await new Promise((r) => setTimeout(r, 50));
    if (pending.size) busy = performance.now();
  }
}

async function script(id: number, steps: ViewStep[]): Promise<void> {
  await settled(5000);
  const first = requests.length ? requests[requests.length - 1] : null;
  const results = await runSteps(steps, () => ({ charts: charts.filter((c) => c.el.isConnected) }));
  await settled(3000);
  const since = first ? requests.slice(requests.indexOf(first) + 1) : requests;
  post({ type: "scripted", id, steps: results, requests: since });
}

// -- rendering --------------------------------------------------------------------
class Boundary extends React.Component<{ children: React.ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) {
    return { error };
  }
  componentDidCatch(error: Error, info: React.ErrorInfo) {
    report("runtime", Object.assign(new Error(error.message), { stack: `${error.stack ?? ""}\n${info.componentStack ?? ""}` }));
  }
  render() {
    if (this.state.error) {
      return (
        <div className="exv-error">
          <b>This view crashed.</b>
          <pre>{this.state.error.message}</pre>
        </div>
      );
    }
    return this.props.children;
  }
}

function Rendered({ children }: { children: React.ReactNode }) {
  React.useEffect(() => {
    awaited.rendered();
    post({ type: "status", phase: "rendered" });
  }, []);
  return <>{children}</>;
}

function setTheme(dark: boolean): void {
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  document.documentElement.style.colorScheme = dark ? "dark" : "light";
}

function load(msg: Extract<ToFrame, { type: "load" }>): void {
  setTheme(msg.dark);
  document.title = msg.view.title || msg.view.name;
  currentLineMap = msg.view.bundle.line_map;
  sdk.internal.onContext((context) => post({ type: "context", context }));
  sdk.internal.draws((el, spec) => embed(el, spec as never, { actions: false }));
  sdk.internal.connect(request, msg.view, msg.params, msg.dark, msg.refreshing ?? [], msg.session);
  let Entry: unknown;
  try {
    const exportsObj = evaluateBundle({
      bundle: msg.view.bundle,
      builtins: BUILTINS,
      onCss: (path, css) => {
        const style = document.createElement("style");
        style.dataset.file = path;
        style.textContent = css;
        document.head.appendChild(style);
      },
    });
    Entry = exportsObj.default;
    if (typeof Entry !== "function" && !(typeof Entry === "object" && Entry !== null && "$$typeof" in Entry)) {
      throw new ViewError(`${msg.view.entry} must \`export default\` a React component.`, msg.view.entry);
    }
  } catch (e) {
    report("compile", e);
    return;
  }
  post({ type: "status", phase: "compiled" });
  const Component = Entry as React.ComponentType;
  ReactDOMClient.createRoot(document.getElementById("root")!).render(
    <Boundary>
      <Rendered>
        <Component />
      </Rendered>
    </Boundary>,
  );
}

let loaded = false;
window.addEventListener("message", (e: MessageEvent) => {
  if (e.source !== window.parent || !isToFrame(e.data)) return;
  const msg = e.data;
  switch (msg.type) {
    case "load":
      if (!loaded) {
        loaded = true;
        load(msg);
      }
      break;
    case "response": {
      const p = pending.get(msg.id);
      if (!p) return;
      pending.delete(msg.id);
      awaited.answered(msg.id, msg.ok);
      if (msg.ok) p.resolve(msg.result);
      else {
        p.seen.error = msg.error;
        p.reject(new Error(msg.error));
      }
      break;
    }
    case "script":
      void script(msg.id, msg.steps);
      break;
    case "changed":
      awaited.changed();
      sdk.internal.changed(msg.nodes, msg.params);
      break;
    case "refreshing":
      sdk.internal.refreshing(msg.nodes);
      break;
    case "runUpdate":
      sdk.internal.runUpdate(msg.run);
      break;
    case "agent":
      sdk.internal.agentNews(msg.turn, msg.news);
      break;
    case "tables":
      sdk.internal.tablesChanged(msg.tables);
      break;
    case "theme":
      setTheme(msg.dark);
      sdk.internal.theme(msg.dark);
      break;
    case "session":
      sdk.internal.session(msg.session);
      break;
  }
});

// Input here never reaches the page that hosts the frame, which stops
// refreshing when nobody has used it for a while (awake.ts): say that the
// view is in use, at most once every few seconds.
const INPUT_EVERY_MS = 5000;
const inputSaid = { move: -INPUT_EVERY_MS, press: -INPUT_EVERY_MS };
function sayInput(e: Event): void {
  // A click or a key is said whatever moved just before: the page saves rows only for someone who has used the view.
  const kind = e.type === "pointerdown" || e.type === "keydown" ? "press" : "move";
  // Only a person's: a script's steps (clicks the page itself dispatches) are not use.
  if (!e.isTrusted || performance.now() - inputSaid[kind] < INPUT_EVERY_MS) return;
  inputSaid[kind] = performance.now();
  post({ type: "input" });
}
for (const name of ["pointerdown", "pointermove", "keydown", "wheel", "touchstart"]) {
  window.addEventListener(name, sayInput, { capture: true, passive: true });
}

watchConsole();
window.addEventListener("error", (e) => report("runtime", e.error ?? e.message));
window.addEventListener("unhandledrejection", (e) => report("runtime", e.reason));

post({ type: "ready" });
