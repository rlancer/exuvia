import { readFileSync } from "node:fs";
import { describe, expect, it, vi } from "vitest";
import { ViewError, compile, createLoader, packageOf, resolveImport, resolvePackageImport } from "./loader";
import { CHANNEL, NO_ACTIONS, NO_PACKAGES, isToFrame, isToHost, openTarget, type RunRequest, type ViewSession } from "./protocol";
import { ViewBridge, actionRefusal, docOf, frameDocument, refusal, resolveOutput, selectNodesToRun, splitOutput, type BridgeOptions, type PageRunRequest } from "./host";
import { ViewRunTracker, refreshScope, runConfirmCopy } from "./runTracker";
import { actionUnavailable, displayName, overridesOf, viewSession } from "./frame";
import { accessState, FULL_ACCESS } from "../Access";
import { api } from "../api";
import type { PageEvent } from "../pageEvents";
import { fileOrder, missingNpmPackage } from "./files";

const SESSION: ViewSession = {
  user: null,
  role: "owner",
  link: false,
  project: { id: null, name: "markets" },
  hub: false,
  surface: "workbench",
  address: "http://127.0.0.1:7420/?app=board",
  actions: NO_ACTIONS,
};

/** Bridge options for a page that does nothing; a test overrides what it looks at. */
const opts = (over: Partial<BridgeOptions> = {}): BridgeOptions => ({
  setParams: async () => ({ params: {}, specs: [] }),
  onStatus: () => {},
  open: async () => {},
  session: SESSION,
  act: {
    copyLink: async () => SESSION.address,
    share: async () => {},
    run: async ({ nodes, params, emptyReason }) =>
      nodes.length ? { outcome: "started", started: nodes, requestId: "req-1", params } : { outcome: emptyReason ?? "already_fresh", started: [], requestId: null, params },
  },
  activated: () => true,
  ...over,
});

const files = {
  "App.tsx": 'import { label } from "./lib/format";\nexport default function App() { return <b>{label(1)}</b>; }\n',
  "lib/format.ts": "export const label = (n: number): string => `#${n}`;\n",
  "lib/index.ts": 'export * from "./format";\n',
  "style.css": "b { color: red; }",
  "data.json": '{"a": 1}',
  "icon.svg": "<svg/>",
};

describe("resolveImport", () => {
  it("finds files with or without an extension, and index files", () => {
    expect(resolveImport("App.tsx", "./lib/format", files)).toBe("lib/format.ts");
    expect(resolveImport("App.tsx", "./lib/format.ts", files)).toBe("lib/format.ts");
    expect(resolveImport("App.tsx", "./lib", files)).toBe("lib/index.ts");
    expect(resolveImport("lib/format.ts", "../style.css", files)).toBe("style.css");
    expect(resolveImport("lib/format.ts", "./../data.json", files)).toBe("data.json");
  });

  it("never leaves the view folder", () => {
    expect(resolveImport("App.tsx", "../App.tsx", files)).toBeNull();
    expect(resolveImport("lib/format.ts", "../../App.tsx", files)).toBeNull();
    expect(resolveImport("App.tsx", "/App.tsx", files)).toBeNull();
    expect(resolveImport("App.tsx", "./nope", files)).toBeNull();
    expect(resolveImport("App.tsx", "./constructor", files)).toBeNull(); // not an inherited key
  });
});

describe("compile", () => {
  it("turns TSX into CommonJS with the automatic JSX runtime", () => {
    const out = compile("App.tsx", files["App.tsx"]);
    expect(out).toContain('require("react/jsx-runtime")');
    expect(out).toContain("require('./lib/format')");
    expect(out).toContain("exports.default = App");
  });

  it("reports syntax errors with the file", () => {
    expect(() => compile("Broken.tsx", "export default () => <div>")).toThrow(ViewError);
    try {
      compile("Broken.tsx", "export default () => <div>");
    } catch (e) {
      expect((e as ViewError).file).toBe("Broken.tsx");
    }
  });
});

describe("createLoader", () => {
  const jsx = { jsx: (t: unknown, p: unknown) => ({ t, p }), jsxs: () => null, Fragment: "frag", __esModule: true };
  const builtins = { "react/jsx-runtime": jsx, react: { __esModule: true, default: {} } };

  it("loads a module graph with css, json and svg imports", () => {
    const css = vi.fn();
    const require = createLoader({
      files: {
        ...files,
        "App.tsx":
          'import "./style.css";\nimport data from "./data.json";\nimport icon from "./icon.svg";\nimport { label } from "./lib";\n' +
          "export default function App() { return <b>{label(data.a)}</b>; }\nexport const src = icon;\n",
      },
      builtins,
      onCss: css,
    });
    const mod = require("App.tsx") as { default: () => { p: { children: string } }; src: string };
    expect(mod.default().p.children).toBe("#1");
    expect(mod.src.startsWith("data:image/svg+xml")).toBe(true);
    expect(css).toHaveBeenCalledWith("style.css", "b { color: red; }");
  });

  it("gives a picture's data: URL, and puts fonts and pictures into the CSS that names them", () => {
    const css = vi.fn();
    const missing = vi.spyOn(console, "error").mockImplementation(() => {});
    const png = "data:image/png;base64,AAAA";
    const font = "data:font/woff2;base64,BBBB";
    const require = createLoader({
      files: {
        "App.tsx": 'import earth from "./img/earth.png";\nimport "./css/main.css";\nexport { earth };',
        "img/earth.png": png,
        "jost.woff2": font,
        "icon.svg": "<svg/>",
        "css/main.css":
          '@font-face { src: url("../jost.woff2") format("woff2"); }\n' +
          "a { background: url( ../img/earth.png?v=1 ), url('../icon.svg'); }\n" +
          'b { background: url(data:image/png;base64,CC==), url("https://x.test/a.png"), url(#id); }\n' +
          "/* url(./old.png) */ i { background: url(gone.png) }",
      },
      builtins,
      onCss: css,
    });
    expect(require("App.tsx").earth).toBe(png);
    expect(css).toHaveBeenCalledWith(
      "css/main.css",
      `@font-face { src: url("${font}") format("woff2"); }\n` +
        `a { background: url("${png}"), url("data:image/svg+xml;charset=utf-8,%3Csvg%2F%3E"); }\n` +
        'b { background: url(data:image/png;base64,CC==), url("https://x.test/a.png"), url(#id); }\n' +
        "/* url(./old.png) */ i { background: url(gone.png) }",
    );
    expect(missing.mock.calls).toEqual([['url("gone.png") in css/main.css names no picture or font of this view.']]);
    missing.mockRestore();
  });

  it("evaluates each file once and allows cycles", () => {
    const require = createLoader({
      files: {
        "a.ts": 'import { b } from "./b";\nexport const a = 1;\nexport const fromB = () => b;\n',
        "b.ts": 'import { a } from "./a";\nexport const b = 2;\nexport const fromA = () => a;\n',
      },
      builtins,
      onCss: () => {},
    });
    const a = require("a.ts") as { fromB: () => number };
    const b = require("b.ts") as { fromA: () => number };
    expect(a.fromB()).toBe(2);
    expect(b.fromA()).toBe(1);
  });

  it("refuses packages it does not ship and missing files, naming the importer", () => {
    const require = createLoader({
      files: { "App.tsx": 'import x from "lodash";\nexport default x;', "B.tsx": 'import "./missing";' },
      builtins,
      onCss: () => {},
    });
    expect(() => require("App.tsx")).toThrow(/Cannot import "lodash".*react/);
    try {
      require("B.tsx");
    } catch (e) {
      expect(e).toBeInstanceOf(ViewError);
      expect((e as ViewError).file).toBe("B.tsx");
      expect((e as ViewError).message).toContain("./missing");
    }
  });

  it("reports a runtime error with the file that threw", () => {
    const require = createLoader({ files: { "x.ts": 'throw new Error("boom");' }, builtins, onCss: () => {} });
    expect(() => require("x.ts")).toThrow("boom");
    try {
      require("x.ts");
    } catch (e) {
      expect((e as ViewError).file).toBe("x.ts");
    }
  });
});

describe("protocol", () => {
  it("accepts only well-formed messages on its channel", () => {
    expect(isToHost({ channel: CHANNEL, type: "ready" })).toBe(true);
    expect(isToHost({ channel: CHANNEL, type: "request", id: 1, method: "table", args: { node: "prices" } })).toBe(true);
    expect(isToHost({ channel: CHANNEL, type: "request", id: 1, method: "query", args: { sql: "select 1" } })).toBe(true);
    expect(isToHost({ channel: CHANNEL, type: "request", id: 1, method: "setParams", args: { params: { as_of: "x" } } })).toBe(true);
    expect(isToHost({ channel: "other", type: "ready" })).toBe(false);
    expect(isToHost({ channel: CHANNEL, type: "request", id: "1", method: "table", args: { node: "p" } })).toBe(false);
    expect(isToHost({ channel: CHANNEL, type: "request", id: 1, method: "exec", args: {} })).toBe(false);
    expect(isToHost({ channel: CHANNEL, type: "request", id: 1, method: "table", args: {} })).toBe(false);
    expect(isToHost({ channel: CHANNEL, type: "request", id: 1, method: "setParams", args: { params: [] } })).toBe(false);
    const dl = (args: unknown) => isToHost({ channel: CHANNEL, type: "request", id: 1, method: "download", args });
    expect(dl({ node: "prices", format: "csv" })).toBe(true);
    expect(dl({ sql: "select 1", format: "xlsx", filename: "x" })).toBe(true);
    expect(dl({ node: "prices", sql: "select 1", format: "csv" })).toBe(false); // one or the other
    expect(dl({ format: "csv" })).toBe(false);
    expect(dl({ node: "prices", format: "docx" })).toBe(false);
    expect(dl({ node: "prices", format: "csv", filename: 3 })).toBe(false);
    const req = (method: string, args: unknown) => isToHost({ channel: CHANNEL, type: "request", id: 1, method, args });
    expect(req("doc", { name: "backtest" })).toBe(true);
    expect(req("doc", {})).toBe(false);
    expect(req("open", { kind: "doc", target: "backtest" })).toBe(true);
    expect(req("open", { kind: "view", target: "board" })).toBe(true);
    expect(req("open", { kind: "url", target: "https://example.com" })).toBe(false);
    expect(req("open", { kind: "node" })).toBe(false);
    expect(isToHost(null)).toBe(false);
    expect(isToFrame({ channel: CHANNEL, type: "changed", nodes: [], params: { params: {}, specs: [] } })).toBe(true);
    expect(isToFrame({ channel: CHANNEL, type: "refreshing", nodes: ["prices"] })).toBe(true);
    expect(isToFrame({ channel: CHANNEL, type: "request" })).toBe(false);
  });
});

describe("live refresh", () => {
  const view = { name: "board", title: "", reads: ["prices", "universe"], outputs: [] } as never;
  const params = { params: {}, specs: [] };

  it("tells the frame which read nodes are being re-run, once per change", () => {
    const sent: unknown[] = [];
    const frame = { contentWindow: { postMessage: (m: unknown) => sent.push(m) } } as unknown as HTMLIFrameElement;
    const b = new ViewBridge(frame, view, params, false, opts());
    b.setRefreshing(["prices"]);
    b.setRefreshing(["prices"]);
    b.setRefreshing([]);
    expect(sent).toEqual([
      { channel: CHANNEL, type: "refreshing", nodes: ["prices"] },
      { channel: CHANNEL, type: "refreshing", nodes: [] },
    ]);
  });
});

describe("host", () => {
  it("refuses nodes the view does not read", () => {
    const view = { name: "board", reads: ["prices"] };
    expect(refusal(view, "prices")).toBeNull();
    expect(refusal(view, "universe")).toMatch(/does not read universe/);
  });

  it("builds a frame document that names no URL and runs only its bootstrap", () => {
    const doc = frameDocument(false, "abc123");
    const csp = /Content-Security-Policy" content="([^"]+)"/.exec(doc)?.[1] ?? "";
    expect(csp).toContain("default-src 'none'");
    // Bytes the frame already holds (its pictures, fonts, models), never an address.
    expect(csp).toContain("connect-src data: blob:;");
    expect(csp).toContain("script-src 'nonce-abc123' 'unsafe-eval'");
    expect(csp).not.toMatch(/https?:|'self'|\*|script-src[^;]*'unsafe-inline'/);
    expect(doc).not.toMatch(/<script[^>]* src=/);
    expect(doc.match(/<script/g)).toHaveLength(1);
    expect(doc).toContain('<script nonce="abc123">');
    expect(doc).toContain(`"${CHANNEL}"`);
  });

  it("keeps the frame on its srcdoc: the page lets no frame go to an address", () => {
    // A view's code could otherwise set location.href to carry its data out in the URL.
    const page = readFileSync(new URL("../../index.html", import.meta.url), "utf8");
    expect(page).toMatch(/<meta http-equiv="Content-Security-Policy" content="frame-src 'none'"/);
  });

  it("a new nonce for every frame", () => {
    const n = (d: string) => /nonce-([^']+)'/.exec(d)?.[1];
    expect(n(frameDocument())).not.toBe(n(frameDocument()));
  });

  it("paints its first frame in the page's theme", () => {
    expect(frameDocument(true)).toMatch(/<html data-theme="dark" style="color-scheme:dark">/);
    expect(frameDocument(false)).toMatch(/<html data-theme="light" style="color-scheme:light">/);
  });
});

describe("links and documents", () => {
  it("reads what a view opens, written either way", () => {
    expect(openTarget("doc:backtest")).toEqual({ kind: "doc", target: "backtest" });
    expect(openTarget(" node: risk_model ")).toEqual({ kind: "node", target: "risk_model" });
    expect(openTarget("doc:research/notes")).toEqual({ kind: "doc", target: "research/notes" });
    expect(openTarget({ view: "status_board" })).toEqual({ kind: "view", target: "status_board" });
    for (const bad of ["backtest", "doc:", "url:https://x", { doc: "a", node: "b" }, {}, null] as never[])
      expect(() => openTarget(bad)).toThrow(/write "doc:<name>"/);
  });

  it("reads a document only when the view lists it in docs", () => {
    const view = { name: "board", docs: ["backtest", "README"] };
    expect(docOf(view, "backtest")).toBe("docs/backtest.md");
    expect(docOf(view, "docs/backtest.md")).toBe("docs/backtest.md");
    expect(docOf(view, "readme")).toBe("README.md");
    expect(() => docOf(view, "plan")).toThrow(/does not read the document plan: add it to "docs"/);
    expect(() => docOf({ name: "board" }, "backtest")).toThrow(/add it to "docs"/);
    expect(() => docOf(view, "../secrets")).toThrow(/not a document name/);
  });

  it("asks the page to open a link, and answers a document request with its text", async () => {
    const sent: { type: string; id?: number; ok?: boolean; result?: unknown; error?: string }[] = [];
    const frameWindow = { postMessage: (m: never) => sent.push(m) };
    const frame = { contentWindow: frameWindow } as unknown as HTMLIFrameElement;
    const opened: string[] = [];
    const view = { name: "board", reads: [], docs: ["backtest"], outputs: [] } as never;
    const b = new ViewBridge(
      frame,
      view,
      { params: {}, specs: [] },
      false,
      opts({
        open: async (kind, target) => {
          if (target === "nope") throw new Error("No document nope in this project.");
          opened.push(`${kind}:${target}`);
        },
      }),
    );
    const doc = vi.spyOn(api, "doc").mockResolvedValue({ path: "docs/backtest.md", name: "backtest", title: "Backtest", source: "# Backtest\n", source_hash: "0" });
    // The tests run without a DOM: the page's window is an event target that messages are dispatched on.
    const page = new EventTarget();
    vi.stubGlobal("window", page);
    const stop = b.start();
    const ask = (id: number, method: string, args: unknown) =>
      page.dispatchEvent(Object.assign(new Event("message"), { source: frameWindow, data: { channel: CHANNEL, type: "request", id, method, args } }));
    ask(1, "open", { kind: "doc", target: "backtest" });
    ask(2, "open", { kind: "doc", target: "nope" });
    ask(3, "doc", { name: "backtest" });
    ask(4, "doc", { name: "plan" });
    await vi.waitFor(() => expect(sent).toHaveLength(4));
    stop();
    vi.unstubAllGlobals();
    expect(doc).toHaveBeenCalledTimes(1);
    doc.mockRestore();
    const by = Object.fromEntries(sent.map((m) => [m.id, m]));
    expect(opened).toEqual(["doc:backtest"]);
    expect(by[1]).toMatchObject({ ok: true, result: null });
    expect(by[2]).toMatchObject({ ok: false, error: "No document nope in this project." });
    expect(by[3]).toMatchObject({ ok: true, result: { name: "backtest", title: "Backtest", text: "# Backtest\n" } });
    expect(by[4]).toMatchObject({ ok: false, error: expect.stringMatching(/does not read the document plan/) });
  });
});

describe("actions and the session", () => {
  const outputs = [
    { node: "prices", state: "fresh" as const, artifact_id: "a1", kind: "table" as const },
    { node: "returns", state: "stale" as const, artifact_id: "r1", kind: "table" as const },
    { node: "vol", state: "fresh" as const, artifact_id: null, kind: "table" as const },
    { node: "sectors", state: "running" as const, artifact_id: null, kind: "table" as const },
  ];

  it("checks the protocol's action requests", () => {
    const req = (method: string, args: unknown) => isToHost({ channel: CHANNEL, type: "request", id: 1, method, args });
    expect(req("copyLink", {})).toBe(true);
    expect(req("share", {})).toBe(true);
    expect(req("run", {})).toBe(true);
    expect(req("run", { nodes: ["prices"] })).toBe(true);
    expect(req("run", { nodes: ["prices"], refresh: true })).toBe(true);
    expect(req("run", { refresh: true })).toBe(true);
    expect(req("run", { refresh: "yes" })).toBe(false);
    expect(req("run", { nodes: "prices" })).toBe(false);
    expect(req("run", { nodes: [1] })).toBe(false);
    expect(req("deleteProject", {})).toBe(false);
    expect(isToFrame({ channel: CHANNEL, type: "session", session: SESSION })).toBe(true);
    expect(isToFrame({ channel: CHANNEL, type: "runUpdate", run: { id: "b1" } })).toBe(true);
  });

  it("lets through only the actions a view declares", () => {
    expect(actionRefusal({ name: "board", actions: ["share"] }, "share")).toBeNull();
    expect(actionRefusal({ name: "board", actions: ["share"] }, "run")).toMatch(/does not declare the action run: add it to "actions"/);
    expect(actionRefusal({ name: "board" }, "copyLink")).toMatch(/add it to "actions"/);
  });

  it("runs, by default, the read nodes that are missing or stale and not on their way", () => {
    expect(selectNodesToRun({ outputs }).nodes).toEqual(["returns", "vol"]);
    expect(selectNodesToRun({ outputs }, ["prices"], false)).toEqual({ nodes: [], emptyReason: "already_fresh" });
    expect(selectNodesToRun({ outputs }, ["sectors"], false)).toEqual({ nodes: [], emptyReason: "already_running" });
    expect(selectNodesToRun({ outputs }, ["prices", "prices"], true)).toEqual({ nodes: ["prices"] });
    expect(selectNodesToRun({ outputs }, undefined, true)).toEqual({ nodes: ["prices", "returns", "vol", "sectors"] });
  });

  it("answers actions only when declared, clicked for, and about nodes the view reads, with distinct run outcomes", async () => {
    const sent: { type: string; id?: number; ok?: boolean; result?: unknown; error?: string }[] = [];
    const frameWindow = { postMessage: (m: never) => sent.push(m) };
    const frame = { contentWindow: frameWindow } as unknown as HTMLIFrameElement;
    const view = { name: "board", reads: ["prices", "returns", "vol", "sectors"], actions: ["copyLink", "run"], outputs } as never;
    const ran: PageRunRequest[] = [];
    let clicked = true;
    let declineNext = false;
    let seq = 0;
    const b = new ViewBridge(
      frame,
      view,
      { params: { as_of: "2026-11-06" }, specs: [] },
      false,
      opts({
        act: {
          copyLink: async () => "http://h/?app=board",
          share: async () => {},
          run: async (req) => {
            expect(req.params).toEqual({ as_of: "2026-11-06" });
            ran.push(req);
            if (!req.nodes.length) {
              return { outcome: req.emptyReason ?? "already_fresh", started: [], requestId: null, params: req.params };
            }
            if (declineNext) {
              declineNext = false;
              return { outcome: "declined", started: [], requestId: null, params: req.params };
            }
            return {
              outcome: "started",
              started: req.nodes,
              requestId: `b${++seq}`,
              params: req.params,
              ...(req.refresh ? { refresh: true } : {}),
            };
          },
        },
        activated: () => clicked,
      }),
    );
    const page = new EventTarget();
    vi.stubGlobal("window", page);
    const stop = b.start();
    const ask = (id: number, method: string, args: unknown) =>
      page.dispatchEvent(Object.assign(new Event("message"), { source: frameWindow, data: { channel: CHANNEL, type: "request", id, method, args } }));
    ask(1, "copyLink", {});
    ask(2, "share", {});
    ask(3, "run", {});
    ask(4, "run", { nodes: ["prices", "prices"] }); // already fresh without refresh
    ask(5, "run", { nodes: ["prices", "prices"], refresh: true }); // explicit refresh runs even fresh
    ask(6, "run", { nodes: ["universe"] });
    await vi.waitFor(() => expect(sent).toHaveLength(6));
    declineNext = true;
    ask(7, "run", {}); // missing/stale but user declines confirmation
    ask(8, "run", { nodes: ["sectors"] }); // already running
    await vi.waitFor(() => expect(sent).toHaveLength(8));
    clicked = false;
    ask(9, "copyLink", {});
    await vi.waitFor(() => expect(sent).toHaveLength(9));
    stop();
    vi.unstubAllGlobals();
    const by = Object.fromEntries(sent.map((m) => [m.id, m]));
    expect(by[1]).toMatchObject({ ok: true, result: "http://h/?app=board" });
    expect(by[2]).toMatchObject({ ok: false, error: expect.stringMatching(/does not declare the action share/) });
    expect(by[3]).toMatchObject({ ok: true, result: { outcome: "started", started: ["returns", "vol"], requestId: "b1", params: { as_of: "2026-11-06" } } });
    // Empty-list case 1: already fresh (compatible with callers destructuring `started`).
    expect(by[4]).toMatchObject({ ok: true, result: { outcome: "already_fresh", started: [], requestId: null, params: { as_of: "2026-11-06" } } });
    expect(by[5]).toMatchObject({ ok: true, result: { outcome: "started", started: ["prices"], requestId: "b2", refresh: true } });
    expect(by[6]).toMatchObject({ ok: false, error: expect.stringMatching(/does not read universe/) });
    // Empty-list case 2: user declined confirmation (distinct from already_fresh).
    expect(by[7]).toMatchObject({ ok: true, result: { outcome: "declined", started: [], requestId: null, params: { as_of: "2026-11-06" } } });
    expect(by[8]).toMatchObject({ ok: true, result: { outcome: "already_running", started: [], requestId: null } });
    expect(by[9]).toMatchObject({ ok: false, error: expect.stringMatching(/copyLink\(\) needs a click in the view/) });
    expect(ran.map((r) => [r.nodes, r.refresh])).toEqual([
      [["returns", "vol"], false],
      [[], false],
      [["prices"], true],
      [["returns", "vol"], false],
      [[], false],
    ]);
  });

  it("computes refresh scope excluding push nodes and builds confirmation dialog copy", () => {
    const graphNodes = [
      { name: "pushed_feed", deps: [], push: true, state: "fresh" as const },
      { name: "raw", deps: ["pushed_feed"], push: false, state: "fresh" as const },
      { name: "prices", deps: ["raw"], push: false, state: "stale" as const },
      { name: "rolling_vol", deps: ["prices"], push: false, state: "fresh" as const },
    ];
    // Refresh includes all runnable upstream sources (even fresh `raw`), excludes push node `pushed_feed`.
    expect(refreshScope(["rolling_vol"], graphNodes, true)).toEqual({
      targets: ["rolling_vol"],
      upstream: ["raw", "prices"],
    });
    // Default mode includes only out-of-date upstream sources (`prices`, not fresh `raw`).
    expect(refreshScope(["rolling_vol"], graphNodes, false)).toEqual({
      targets: ["rolling_vol"],
      upstream: ["prices"],
    });
    const refreshDialog = runConfirmCopy("Volatility", ["rolling_vol"], ["raw", "prices"], [["as_of", "2026-03-02"]], true);
    expect(refreshDialog.title).toBe("Refresh rolling_vol?");
    expect(refreshDialog.actionLabel).toBe("Refresh");
    expect(refreshDialog.description).toContain("rolling_vol");
    expect(refreshDialog.description).toContain("upstream sources (raw, prices)");
    expect(refreshDialog.description).toContain("as_of = 2026-03-02");
    expect(refreshDialog.description).toContain("even fresh cached outputs");

    const defaultDialog = runConfirmCopy("Volatility", ["rolling_vol"], ["prices"], [], false);
    expect(defaultDialog.title).toBe("Run rolling_vol?");
    expect(defaultDialog.actionLabel).toBe("Run");
    expect(defaultDialog.description).toContain("out-of-date upstream source (prices)");
  });

  it("tracks a run request through queueing, execution, progress, completion, failure, cancellation, and parameter changes", async () => {
    const updates: RunRequest[] = [];
    const listeners = new Set<(e: PageEvent) => void>();
    const emit = (e: PageEvent) => listeners.forEach((l) => l(e));
    let fetchedRows: Record<string, { id: string; node: string; status: string; error?: string | null; finished_at?: number | null }[]> = {};
    let clock = 1000;
    const tracker = new ViewRunTracker({
      onUpdate: (r) => updates.push(r),
      subscribeEvents: (fn) => {
        listeners.add(fn);
        return () => listeners.delete(fn);
      },
      fetchBatch: async (batchId) => (fetchedRows[batchId] ?? []) as never,
      pollMs: 0,
      now: () => ++clock,
    });

    // 1. Track a 2-step batch (`raw` upstream not in view.reads -> `rolling_vol` in view.reads) at as_of=2026-03-01.
    const submittedParams: Record<string, unknown> = { as_of: "2026-03-01" };
    const init = tracker.track({
      requestId: "b1",
      batchId: "b1",
      runs: { raw: "r_raw_1", rolling_vol: "r_vol_1" },
      plan: ["raw", "rolling_vol"],
      readNodes: ["rolling_vol"],
      params: submittedParams,
      refresh: true,
    });
    // Mutating the caller's params object mid-run cannot affect the bound request params.
    submittedParams.as_of = "2026-03-02";
    expect(init).toMatchObject({
      id: "b1",
      status: "queued",
      started: ["rolling_vol"],
      params: { as_of: "2026-03-01" },
      refresh: true,
      progress: { completed: 0, total: 2, queued: 2, running: 0, succeeded: 0, failed: 0, cancelled: 0 },
      nodes: { rolling_vol: "queued" }, // non-read `raw` is not leaked
      error: null,
      finishedAt: null,
    });

    // Another run starts & finishes for a DIFFERENT parameter set (`2026-03-02`): must NOT affect `b1`.
    emit({ type: "run", run: { id: "r_other", node: "rolling_vol", status: "success", error: null } });
    expect(updates).toHaveLength(1);

    // `raw` starts and finishes, then `rolling_vol` starts and finishes.
    emit({ type: "run", run: { id: "r_raw_1", node: "raw", status: "running", error: null } });
    expect(updates[updates.length - 1]).toMatchObject({
      id: "b1",
      status: "running",
      progress: { completed: 0, total: 2, queued: 1, running: 1, succeeded: 0 },
      params: { as_of: "2026-03-01" },
    });
    emit({ type: "run", run: { id: "r_raw_1", node: "raw", status: "success", error: null } });
    expect(updates[updates.length - 1]).toMatchObject({
      id: "b1",
      status: "running",
      progress: { completed: 1, total: 2, queued: 1, running: 0, succeeded: 1 },
    });
    emit({ type: "run", run: { id: "r_vol_1", node: "rolling_vol", status: "running", error: null } });
    emit({ type: "run", run: { id: "r_vol_1", node: "rolling_vol", status: "success", error: null } });
    expect(updates[updates.length - 1]).toMatchObject({
      id: "b1",
      status: "succeeded",
      progress: { completed: 2, total: 2, queued: 0, running: 0, succeeded: 2, failed: 0, cancelled: 0 },
      nodes: { rolling_vol: "succeeded" },
      params: { as_of: "2026-03-01" },
      error: null,
    });
    expect(updates[updates.length - 1].finishedAt).not.toBeNull();

    // 2. Failure: upstream fails, downstream skipped -> request status is "failed" with error.
    tracker.track({
      requestId: "b2",
      batchId: "b2",
      runs: { prices: "r_p2", rolling_vol: "r_v2" },
      plan: ["prices", "rolling_vol"],
      readNodes: ["prices", "rolling_vol"],
      params: { as_of: "2026-03-02" },
      refresh: false,
    });
    emit({ type: "run", run: { id: "r_p2", node: "prices", status: "failed", error: "feed timeout" } });
    emit({ type: "run", run: { id: "r_v2", node: "rolling_vol", status: "skipped", error: "upstream failed: prices" } });
    expect(updates[updates.length - 1]).toMatchObject({
      id: "b2",
      status: "failed",
      progress: { completed: 2, total: 2, failed: 2, cancelled: 0 },
      nodes: { prices: "failed", rolling_vol: "skipped" },
      error: "feed timeout",
    });

    // 3. Cancellation: upstream cancelled (`status="failed", error="cancelled"`), downstream skipped -> overall "cancelled".
    tracker.track({
      requestId: "b3",
      batchId: "b3",
      runs: { prices: "r_p3", rolling_vol: "r_v3" },
      plan: ["prices", "rolling_vol"],
      readNodes: ["prices", "rolling_vol"],
      params: { as_of: "2026-03-03" },
      refresh: false,
    });
    emit({ type: "run", run: { id: "r_p3", node: "prices", status: "failed", error: "cancelled" } });
    emit({ type: "run", run: { id: "r_v3", node: "rolling_vol", status: "skipped", error: "upstream failed: prices" } });
    expect(updates[updates.length - 1]).toMatchObject({
      id: "b3",
      status: "cancelled",
      progress: { completed: 2, total: 2, cancelled: 1, failed: 1 },
      nodes: { prices: "cancelled", rolling_vol: "skipped" },
      error: null,
    });

    // 4. Reconnect (`hello`) reconciles a missed fast completion via fetchBatch.
    fetchedRows = { b4: [{ id: "r_p4", node: "prices", status: "success", error: null }] };
    tracker.track({
      requestId: "b4",
      batchId: "b4",
      runs: { prices: "r_p4" },
      plan: ["prices"],
      readNodes: ["prices"],
      params: { as_of: "2026-03-04" },
      refresh: false,
    });
    await vi.waitFor(() => expect(updates[updates.length - 1]).toMatchObject({ id: "b4", status: "succeeded" }));
    tracker.stop();
  });

  it("tracks per-node application progress with attempt isolation, reconnects, privacy, and authoritative terminal states", async () => {
    const updates: RunRequest[] = [];
    const listeners = new Set<(e: PageEvent) => void>();
    const emit = (e: PageEvent) => listeners.forEach((l) => l(e));
    let fetchedRows: Record<string, unknown[]> = {};
    let clock = 5000;
    const tracker = new ViewRunTracker({
      onUpdate: (r) => updates.push(r),
      subscribeEvents: (fn) => {
        listeners.add(fn);
        return () => listeners.delete(fn);
      },
      fetchBatch: async (batchId) => (fetchedRows[batchId] ?? []) as never,
      pollMs: 0,
      now: () => ++clock,
    });

    // Two concurrent requests for different parameter sets stay independent; undeclared upstream (`raw`) stays private.
    tracker.track({
      requestId: "reqA",
      batchId: "reqA",
      runs: { raw: "r_raw_A", ingest: "r_ing_A" },
      plan: ["raw", "ingest"],
      readNodes: ["ingest"],
      params: { as_of: "2026-03-01" },
      refresh: false,
    });
    tracker.track({
      requestId: "reqB",
      batchId: "reqB",
      runs: { ingest: "r_ing_B" },
      plan: ["ingest"],
      readNodes: ["ingest"],
      params: { as_of: "2026-03-02" },
      refresh: false,
    });

    // Undeclared upstream `raw` reports progress: MUST NOT leak into nodeProgress or trigger an update.
    const countBeforeRaw = updates.length;
    emit({ type: "run", run: { id: "r_raw_A", node: "raw", status: "running", attempt: 1, error: null } });
    emit({
      type: "run_progress",
      run_id: "r_raw_A",
      node: "raw",
      attempt: 1,
      progress: { completed: 50, total: 100, unit: "files", phase: "Secret", attempt: 1, seq: 1, updated_at: 100 },
    });
    expect(updates[updates.length - 1].nodeProgress).toEqual({});
    expect(updates.length).toBe(countBeforeRaw + 1); // only the status transition, not raw's progress

    // Authorized `ingest` in reqA and reqB report independent progress (known total + unknown total).
    emit({ type: "run", run: { id: "r_ing_A", node: "ingest", status: "running", attempt: 1, error: null } });
    emit({
      type: "run_progress",
      run_id: "r_ing_A",
      node: "ingest",
      attempt: 1,
      progress: { completed: 320, total: 500, unit: "files", phase: "Parsing", attempt: 1, seq: 2, updated_at: 101 },
    });
    emit({ type: "run", run: { id: "r_ing_B", node: "ingest", status: "running", attempt: 1, error: null } });
    emit({
      type: "run_progress",
      run_id: "r_ing_B",
      node: "ingest",
      attempt: 1,
      progress: { completed: 12, total: null, unit: "pages", phase: "Streaming", attempt: 1, seq: 1, updated_at: 102 },
    });

    const latestA = [...updates].reverse().find((u) => u.id === "reqA")!;
    const latestB = [...updates].reverse().find((u) => u.id === "reqB")!;
    expect(latestA.nodeProgress).toEqual({
      ingest: { completed: 320, total: 500, unit: "files", phase: "Parsing", attempt: 1, updatedAt: 101000 },
    });
    expect(latestB.nodeProgress).toEqual({
      ingest: { completed: 12, total: null, unit: "pages", phase: "Streaming", attempt: 1, updatedAt: 102000 },
    });

    // Out-of-order lower seq for same attempt is ignored.
    emit({
      type: "run_progress",
      run_id: "r_ing_A",
      node: "ingest",
      attempt: 1,
      progress: { completed: 100, total: 500, unit: "files", phase: "Parsing", attempt: 1, seq: 1, updated_at: 100 },
    });
    expect([...updates].reverse().find((u) => u.id === "reqA")!.nodeProgress.ingest.completed).toBe(320);

    // Retry on reqA: attempt 1 fails -> queued for attempt 2 clears stale 320 count; late attempt 1 event is ignored.
    emit({ type: "run", run: { id: "r_ing_A", node: "ingest", status: "queued", attempt: 2, progress: null, error: null } });
    expect([...updates].reverse().find((u) => u.id === "reqA")!.nodeProgress).toEqual({});
    emit({
      type: "run_progress",
      run_id: "r_ing_A",
      node: "ingest",
      attempt: 1,
      progress: { completed: 499, total: 500, unit: "files", phase: "Stale", attempt: 1, seq: 99, updated_at: 200 },
    });
    expect([...updates].reverse().find((u) => u.id === "reqA")!.nodeProgress).toEqual({});

    // Reconnect (`hello`): reqA is now running attempt 2 with 40/500; reqB is preserved at 25 pages.
    fetchedRows = {
      reqA: [
        { id: "r_raw_A", node: "raw", status: "success", error: null },
        {
          id: "r_ing_A",
          node: "ingest",
          status: "running",
          attempt: 2,
          progress: { completed: 40, total: 500, unit: "files", phase: "Retry", attempt: 2, seq: 1, updated_at: 150 },
          error: null,
        },
      ],
      reqB: [
        {
          id: "r_ing_B",
          node: "ingest",
          status: "running",
          attempt: 1,
          progress: { completed: 25, total: null, unit: "pages", phase: "Streaming", attempt: 1, seq: 3, updated_at: 155 },
          error: null,
        },
      ],
    };
    emit({ type: "hello" });
    await vi.waitFor(() => {
      const a = [...updates].reverse().find((u) => u.id === "reqA")!;
      const b = [...updates].reverse().find((u) => u.id === "reqB")!;
      expect(a.nodeProgress.ingest?.completed).toBe(40);
      expect(a.nodeProgress.ingest?.attempt).toBe(2);
      expect(b.nodeProgress.ingest?.completed).toBe(25);
    });

    // Cancellation on reqB clears progress and ignores any late progress events.
    emit({ type: "run", run: { id: "r_ing_B", node: "ingest", status: "failed", error: "cancelled" } });
    emit({
      type: "run_progress",
      run_id: "r_ing_B",
      node: "ingest",
      attempt: 1,
      progress: { completed: 99, total: null, unit: "pages", phase: "Late", attempt: 1, seq: 10, updated_at: 300 },
    });
    const doneB = [...updates].reverse().find((u) => u.id === "reqB")!;
    expect(doneB.status).toBe("cancelled");
    expect(doneB.nodeProgress).toEqual({});

    // Completion on reqA clears progress and ignores late events.
    emit({ type: "run", run: { id: "r_ing_A", node: "ingest", status: "success", error: null } });
    emit({
      type: "run_progress",
      run_id: "r_ing_A",
      node: "ingest",
      attempt: 2,
      progress: { completed: 500, total: 500, unit: "files", phase: "Late", attempt: 2, seq: 10, updated_at: 301 },
    });
    const doneA = [...updates].reverse().find((u) => u.id === "reqA")!;
    expect(doneA.status).toBe("succeeded");
    expect(doneA.nodeProgress).toEqual({});
    tracker.stop();
  });

  it("tells the frame when the session changes, once per change", () => {
    const sent: unknown[] = [];
    const frame = { contentWindow: { postMessage: (m: unknown) => sent.push(m) } } as unknown as HTMLIFrameElement;
    const b = new ViewBridge(frame, { name: "board", reads: [], outputs: [] } as never, { params: {}, specs: [] }, false, opts());
    b.setSession({ ...SESSION });
    const next = { ...SESSION, role: "viewer" as const };
    b.setSession(next);
    b.setSession({ ...next });
    expect(sent).toEqual([{ channel: CHANNEL, type: "session", session: next }]);
  });

  it("names people without their email", () => {
    expect(displayName({ id: "ada@example.com", user: null, email: "ada@example.com" })).toBe("ada");
    expect(displayName({ id: "ada", user: "ada", email: "ada@example.com" })).toBe("ada");
    expect(displayName({ id: "x", user: "grace@example.com", email: null })).toBe("grace");
  });

  it("puts only the parameters that differ from their defaults in the address", () => {
    const specs = [
      { name: "as_of", default: "2026-01-02", value: "2026-11-06" },
      { name: "window", default: 20, value: 20 },
    ];
    expect(overridesOf({ params: { as_of: "2026-11-06", window: 20 }, specs })).toEqual({ as_of: "2026-11-06" });
    expect(overridesOf({ params: { as_of: "2026-11-06" }, specs: [] })).toEqual({ as_of: "2026-11-06" });
  });

  it("says which actions would be done for this person, here", () => {
    const viewer = accessState({ role: "viewer", sharing: true, people: true, user: null, link: true });
    const share = () => {};
    const base = { view: { name: "board", actions: ["copyLink" as const, "share" as const, "run" as const] }, surface: "app" as const, origin: "https://hub" };
    const params = { params: { as_of: "2026-11-06" }, specs: [] };
    const owner = viewSession({ ...base, access: FULL_ACCESS, page: { project: "Markets", share }, params, pinned: false, hubProject: "markets" });
    expect(owner.actions).toEqual({ copyLink: true, share: true, run: true });
    expect(owner).toMatchObject({ role: "owner", hub: true, project: { id: "markets", name: "Markets" }, surface: "app" });
    expect(owner.address).toBe("https://hub/p/markets/?app=board&p.as_of=2026-11-06");
    const byLink = viewSession({ ...base, access: viewer, page: { project: "Markets", share: null }, params, pinned: false, hubProject: "markets" });
    expect(byLink).toMatchObject({ role: "viewer", link: true, user: null, actions: { copyLink: true, share: false, run: false } });
    const undeclared = viewSession({ ...base, view: { name: "board" }, access: FULL_ACCESS, page: null, params, pinned: false, hubProject: null });
    expect(undeclared.actions).toEqual(NO_ACTIONS);
    expect(actionUnavailable("run", { access: FULL_ACCESS, page: null, pinned: true, hub: false })).toMatch(/one moment/);
    expect(actionUnavailable("run", { access: viewer, page: null, pinned: false, hub: true })).toMatch(/Only an editor/);
    expect(actionUnavailable("share", { access: FULL_ACCESS, page: null, pinned: false, hub: false })).toMatch(/on a hub/);
  });

  it("gives a signed-in person's user id and a name, never the email", () => {
    const acc = accessState({
      role: "editor",
      sharing: true,
      people: true,
      user: { id: "ada@example.com", user: null, email: "ada@example.com", method: "headers", uid: "u_1", role: "member" },
    });
    const s = viewSession({ view: { name: "board" }, access: acc, page: null, surface: "workbench", params: { params: {}, specs: [] }, pinned: false, hubProject: "m", origin: "https://hub" });
    expect(s.user).toEqual({ id: "u_1", name: "ada" });
    expect(JSON.stringify(s)).not.toContain("example.com");
  });
});

describe("fileOrder", () => {
  it("lists the manifest, then the entry, then the rest by path, once each", () => {
    expect(fileOrder(["styles.css", "components/Chart.tsx", "App.tsx", "view.json", "App.tsx"], "App.tsx")).toEqual([
      "view.json",
      "App.tsx",
      "components/Chart.tsx",
      "styles.css",
    ]);
    expect(fileOrder(["b.ts", "a.ts"], "Main.tsx")).toEqual(["a.ts", "b.ts"]);
  });
});

describe("outputs of a node with several", () => {
  const outputs = [
    { node: "prices", state: "fresh" as const, artifact_id: "a1", kind: "table" as const },
    {
      node: "fit",
      state: "fresh" as const,
      artifact_id: "f1",
      kind: "multi" as const,
      parts: [
        { name: "coefs", kind: "table" as const, rows: 2 },
        { name: "metrics", kind: "json" as const, rows: null },
      ],
    },
  ];

  it("reads node.part and checks it against the node's reads", () => {
    expect(splitOutput("fit.coefs")).toEqual({ node: "fit", part: "coefs" });
    expect(splitOutput("prices")).toEqual({ node: "prices", part: null });
    expect(refusal({ name: "v", reads: ["fit"] }, "fit.coefs")).toBeNull();
    expect(refusal({ name: "v", reads: ["prices"] }, "fit.coefs")).toMatch(/does not read fit/);
  });

  it("resolves a part, and says what is wrong otherwise", () => {
    expect(resolveOutput(outputs, "fit.coefs", "table")).toEqual({ node: "fit", part: "coefs", artifact_id: "f1" });
    expect(resolveOutput(outputs, "fit.metrics", "json")).toEqual({ node: "fit", part: "metrics", artifact_id: "f1" });
    expect(resolveOutput(outputs, "prices", "table")).toEqual({ node: "prices", part: null, artifact_id: "a1" });
    expect(() => resolveOutput(outputs, "fit", "table")).toThrow(/several outputs: read one of fit.coefs, fit.metrics/);
    expect(() => resolveOutput(outputs, "fit.nope", "table")).toThrow(/no output nope/);
    expect(() => resolveOutput(outputs, "fit.metrics", "table")).toThrow(/is json, not a table: use json\(\)/);
    expect(() => resolveOutput(outputs, "prices.x", "table")).toThrow(/single output/);
  });
});

describe("npm packages", () => {
  const react = { __esModule: true, default: { version: "19" }, useState: (v: unknown) => [v] };
  const builtins = { react };
  // What esm.sh serves: a stub that re-exports the bundle by its absolute path,
  // a bundle that imports react bare and a helper by a relative path.
  const STUB = "/chartlib@1.2.3?bundle&external=react&target=es2022";
  const BUNDLE = "/chartlib@1.2.3/X-ZXh0/es2022/chartlib.bundle.mjs";
  const HELPER = "/chartlib@1.2.3/X-ZXh0/es2022/helper.mjs";
  const packages = {
    declared: ["chartlib", "broken"],
    entries: { chartlib: STUB, "chartlib/style.css": "/chartlib@1.2.3/style.css" },
    modules: {
      [STUB]: `/* esm.sh - chartlib@1.2.3 */\nexport * from "${BUNDLE}";\nexport { default } from "${BUNDLE}";\n`,
      [BUNDLE]:
        'import{useState as u}from"react";import{twice}from"./helper.mjs";' +
        "export function Chart(){return u(twice(2))[0]}export const where=import.meta.url;export default 7;",
      [HELPER]: "export const twice=(n)=>n*2;",
      "/chartlib@1.2.3/style.css": ".chart{color:red}",
    },
    errors: { broken: "broken could not be loaded from https://esm.sh: 404 Not Found" },
  };

  it("loads a package's modules, sharing the runtime's react", () => {
    const css = vi.fn();
    const require = createLoader({
      files: {
        "App.tsx":
          'import "chartlib/style.css";\nimport seven, { Chart, where } from "chartlib";\nexport const out = [seven, Chart(), where];\n',
      },
      builtins,
      packages,
      onCss: css,
    });
    const mod = require("App.tsx") as { out: [number, number, string] };
    expect(mod.out).toEqual([7, 4, `https://cdn.invalid${BUNDLE}`]);
    expect(css).toHaveBeenCalledWith("/chartlib@1.2.3/style.css", ".chart{color:red}");
  });

  it("says why a declared package is missing and points at the view's file", () => {
    const require = createLoader({ files: { "App.tsx": 'import "broken";' }, builtins, packages, onCss: () => {} });
    try {
      require("App.tsx");
      throw new Error("no error");
    } catch (e) {
      expect((e as ViewError).message).toContain("404 Not Found");
      expect((e as ViewError).file).toBe("App.tsx");
    }
    const failed = createLoader({
      files: { "App.tsx": 'import "chartlib";' },
      builtins,
      packages: { ...NO_PACKAGES, declared: ["chartlib"], error: "the server could not be reached" },
      onCss: () => {},
    });
    expect(() => failed("App.tsx")).toThrow(/Cannot import "chartlib": the server could not be reached/);
    // As the page sends it when GET /packages fails: nothing declared, only the error.
    const unread = createLoader({
      files: { "App.tsx": 'import "chartlib";' },
      builtins,
      packages: { ...NO_PACKAGES, error: "package.json is not valid JSON" },
      onCss: () => {},
    });
    expect(() => unread("App.tsx")).toThrow(/Cannot import "chartlib": package.json is not valid JSON/);
  });

  it("offers no package to add for a runtime package's other parts or a node: import", () => {
    for (const spec of ["react/jsx-dev-runtime", "node:fs"]) {
      const require = createLoader({ files: { "App.tsx": `import "${spec}";` }, builtins, packages, onCss: () => {} });
      try {
        require("App.tsx");
        throw new Error("no error");
      } catch (e) {
        expect((e as ViewError).message).toContain(`Cannot import "${spec}"`);
        expect(missingNpmPackage((e as ViewError).message)).toBeNull();
      }
    }
  });

  it("names a package that is not in package.json, so the page can offer to add it", () => {
    // (TypeScript drops an import nothing uses: this one is used.)
    const files = { "App.tsx": 'import { x } from "@scope/thing/sub";\nexport const y = x;' };
    const require = createLoader({ files, builtins, packages, onCss: () => {} });
    try {
      require("App.tsx");
      throw new Error("no error");
    } catch (e) {
      expect(missingNpmPackage((e as ViewError).message)).toBe("@scope/thing");
    }
    expect(missingNpmPackage("Cannot find ./x from App.tsx.")).toBeNull();
  });

  it("an error inside a package names its module, not a file of the view", () => {
    const id = "/bad@1.0.0/es2022/bad.mjs";
    const require = createLoader({
      files: { "App.tsx": 'import "bad";' },
      builtins,
      packages: { ...NO_PACKAGES, declared: ["bad"], entries: { bad: id }, modules: { [id]: 'throw new Error("kaput")' } },
      onCss: () => {},
    });
    try {
      require("App.tsx");
      throw new Error("no error");
    } catch (e) {
      expect((e as ViewError).message).toBe("kaput");
      expect((e as ViewError).file).toBeUndefined();
    }
  });

  it("resolves package names and module paths", () => {
    expect(packageOf("lodash-es/debounce")).toBe("lodash-es");
    expect(packageOf("@tanstack/react-table")).toBe("@tanstack/react-table");
    expect(resolvePackageImport("/a@1.0.0/es2022/x.mjs", "./y.mjs")).toBe("/a@1.0.0/es2022/y.mjs");
    expect(resolvePackageImport("/a@1.0.0/es2022/x.mjs", "/b@2.0.0?target=es2022")).toBe("/b@2.0.0?target=es2022");
    expect(compile(BUNDLE, "export const m = import.meta.url;")).toContain("__importMeta.url");
  });
});
