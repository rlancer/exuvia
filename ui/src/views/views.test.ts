import { readFileSync } from "node:fs";
import { describe, expect, it, vi } from "vitest";
import { ViewError, evaluateBundle } from "./loader";
import { CHANNEL, NO_ACTIONS, isToFrame, isToHost, openTarget, type RunRequest, type ViewSession } from "./protocol";
import { ViewBridge, actionRefusal, docOf, frameDocument, refusal, resolveOutput, selectNodesToRun, splitOutput, type BridgeOptions, type PageRunRequest } from "./host";
import { ViewRunTracker, runNotice } from "./runTracker";
import { actionUnavailable, displayName, formatActionConfirm, overridesOf, viewSession } from "./frame";
import { accessState, FULL_ACCESS } from "../Access";
import { api } from "../api";
import type { PageEvent } from "../pageEvents";
import { fileOrder, missingNpmPackage } from "./files";
import { createDocumentViewer, registerDocumentRenderer } from "./DocumentViewer";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

const SESSION: ViewSession = {
  user: null,
  role: "owner",
  link: false,
  project: { id: null, name: "markets" },
  hub: false,
  surface: "workbench",
  address: "http://127.0.0.1:7420/?app=board",
  actions: NO_ACTIONS,
  chatRequest: null,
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

describe("evaluateBundle", () => {
  const jsx = { jsx: (t: unknown, p: unknown) => ({ t, p }), jsxs: () => null, Fragment: "frag", __esModule: true };
  const builtins = { "react/jsx-runtime": jsx, react: { __esModule: true, default: {} } };

  it("evaluates a server-compiled CJS bundle, injects CSS, and logs CSS warnings", () => {
    const css = vi.fn();
    const errSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    const mod = evaluateBundle({
      bundle: {
        ok: true,
        code: 'const rt = require("react/jsx-runtime");\nexports.default = function App() { return rt.jsx("b", { children: "#1" }); };\n',
        css: [{ path: "style.css", source: "b { color: red; }" }],
        css_warnings: ['url("gone.png") in style.css names no picture or font of this view.'],
        line_map: { "2": ["App.tsx", 2] },
        npm: {},
      },
      builtins,
      onCss: css,
    }) as { default: () => { p: { children: string } } };
    expect(mod.default().p.children).toBe("#1");
    expect(css).toHaveBeenCalledWith("style.css", "b { color: red; }");
    expect(errSpy.mock.calls).toEqual([['url("gone.png") in style.css names no picture or font of this view.']]);
    errSpy.mockRestore();
  });

  it("throws ViewError with file and line for server-side compile errors", () => {
    try {
      evaluateBundle({
        bundle: {
          ok: false,
          code: "",
          css: [],
          line_map: {},
          npm: {},
          error: { message: 'Cannot find "./missing" from B.tsx.', file: "B.tsx", line: 1 },
        },
        builtins,
        onCss: () => {},
      });
      expect.unreachable();
    } catch (e) {
      expect(e).toBeInstanceOf(ViewError);
      expect((e as ViewError).file).toBe("B.tsx");
      expect((e as ViewError).line).toBe(1);
      expect((e as ViewError).message).toContain("./missing");
    }
  });

  it("reports a runtime error with the mapped view file and line", () => {
    try {
      evaluateBundle({
        bundle: {
          ok: true,
          code: 'throw new Error("boom");\n',
          css: [],
          line_map: { "1": ["x.ts", 4] },
          npm: {},
        },
        builtins,
        onCss: () => {},
      });
      expect.unreachable();
    } catch (e) {
      expect(e).toBeInstanceOf(ViewError);
      expect((e as ViewError).message).toBe("boom");
      expect((e as ViewError).file).toBe("x.ts");
      expect((e as ViewError).line).toBe(4);
    }
  });
});

describe("protocol", () => {
  it("accepts only well-formed messages on its channel", () => {
    expect(isToHost({ channel: CHANNEL, type: "ready" })).toBe(true);
    expect(isToHost({ channel: CHANNEL, type: "context", context: { region: "South" } })).toBe(true);
    expect(isToHost({ channel: CHANNEL, type: "context", context: null })).toBe(true);
    expect(isToHost({ channel: CHANNEL, type: "context", context: ["South"] })).toBe(false);
    expect(isToHost({ channel: CHANNEL, type: "context", context: { rows: "x".repeat(5000) } })).toBe(false);
    expect(isToHost({ channel: CHANNEL, type: "context", context: { n: 1n } })).toBe(false); // not JSON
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
    expect(csp).toContain("form-action 'none'");
    expect(csp).toContain("base-uri 'none'");
    expect(csp).not.toMatch(/https?:|'self'|\*|script-src[^;]*'unsafe-inline'/);
    expect(doc).not.toMatch(/<script[^>]* src=/);
    expect(doc.match(/<script/g)).toHaveLength(1);
    expect(doc).toContain('<script nonce="abc123">');
    expect(doc).toContain(`"${CHANNEL}"`);
  });

  it("allows React form onSubmit in the sandbox while CSP still blocks actual form navigation (#857)", () => {
    const frameSrc = readFileSync(new URL("./frame.tsx", import.meta.url), "utf8");
    expect(frameSrc).toContain('sandbox="allow-scripts allow-forms"');
    expect(frameSrc).not.toContain('sandbox="allow-scripts"');
    const csp = /Content-Security-Policy" content="([^"]+)"/.exec(frameDocument(false, "n"))?.[1] ?? "";
    expect(csp).toContain("form-action 'none'");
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
    const doc = vi.spyOn(api, "viewDoc").mockResolvedValue({ path: "docs/backtest.md", name: "backtest", title: "Backtest", source: "# Backtest\n", source_hash: "0" });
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
    expect(doc).toHaveBeenCalledWith("board", "docs/backtest.md");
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
    ask(7, "run", {}); // missing/stale but the person declines where the project asks before each run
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
    // Empty-list case 2: the person declined (distinct from already_fresh).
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

  it("says what a view's run() started", () => {
    expect(runNotice(["rolling_vol"], true)).toBe("Refreshing rolling_vol");
    expect(runNotice(["prices", "rolling_vol"], false)).toBe("Running prices, rolling_vol");
    expect(runNotice(["a", "b", "c", "d"], true)).toBe("Refreshing 4 nodes");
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
    expect(owner.actions).toEqual({ copyLink: true, share: true, run: true, openExternal: false, connect: false, ask: false });
    const withConnect = viewSession({
      ...base,
      view: { name: "board", actions: ["connect"] },
      access: FULL_ACCESS,
      page: { project: "Markets", share },
      params,
      pinned: false,
      hubProject: "markets",
    });
    expect(withConnect.actions.connect).toBe(true);
    const withExternal = viewSession({
      ...base,
      view: { name: "board", actions: ["openExternal"] },
      access: viewer,
      page: { project: "Markets", share: null },
      params,
      pinned: false,
      hubProject: "markets",
    });
    expect(withExternal.actions.openExternal).toBe(true);
    expect(owner).toMatchObject({ role: "owner", hub: true, project: { id: "markets", name: "Markets" }, surface: "app" });
    expect(owner.address).toBe("https://hub/p/markets/?app=board&p.as_of=2026-11-06");
    const byLink = viewSession({ ...base, access: viewer, page: { project: "Markets", share: null }, params, pinned: false, hubProject: "markets" });
    expect(byLink).toMatchObject({ role: "viewer", link: true, user: null, actions: { copyLink: true, share: false, run: false, connect: false } });
    const undeclared = viewSession({ ...base, view: { name: "board" }, access: FULL_ACCESS, page: null, params, pinned: false, hubProject: null });
    expect(undeclared.actions).toEqual(NO_ACTIONS);
    expect(actionUnavailable("run", { access: FULL_ACCESS, page: null, pinned: true, hub: false })).toMatch(/one moment/);
    expect(actionUnavailable("run", { access: viewer, page: null, pinned: false, hub: true })).toMatch(/Only an editor/);
    // Signed in, a viewer can ask for it; let run by the owner, they can.
    const signedIn = { ...viewer, access: { ...viewer.access!, can_request: true } };
    expect(actionUnavailable("run", { access: signedIn, page: null, pinned: false, hub: true })).toMatch(/Request access/);
    expect(actionUnavailable("run", { access: { ...signedIn, canRunViews: true }, page: null, pinned: false, hub: true })).toBeNull();
    expect(actionUnavailable("share", { access: FULL_ACCESS, page: null, pinned: false, hub: false })).toMatch(/on a hub/);
    const here = { page: null, pinned: false, hub: true, ai: true };
    expect(actionUnavailable("ask", { ...here, access: FULL_ACCESS })).toBeNull();
    expect(actionUnavailable("ask", { ...here, access: { ...viewer, canChat: true } })).toBeNull();
    expect(actionUnavailable("ask", { ...here, access: signedIn })).toMatch(/Request access/);
    expect(actionUnavailable("ask", { ...here, access: viewer })).toMatch(/ask its owner/);
    expect(actionUnavailable("ask", { ...here, access: FULL_ACCESS, ai: false })).toMatch(/No model/);
    expect(actionUnavailable("ask", { ...here, access: FULL_ACCESS, pinned: true })).toMatch(/one moment/);
    expect(actionUnavailable("connect", { access: FULL_ACCESS, page: null, pinned: true, hub: true })).toMatch(/one moment/);
    expect(actionUnavailable("connect", { access: FULL_ACCESS, page: null, pinned: false, hub: false })).toMatch(/on a hub/);
    expect(actionUnavailable("connect", { access: viewer, page: null, pinned: false, hub: true })).toMatch(/Only an editor/);
  });

  it("tells a view with a chat whether its viewer can ask the owner for it", () => {
    const viewer = accessState({ role: "viewer", sharing: true, people: true, user: null, can_request: true });
    const of = (over: object) =>
      viewSession({ view: { name: "desk", actions: ["ask"] }, access: viewer, page: null, surface: "app", params: { params: {}, specs: [] }, pinned: false, hubProject: "m", origin: "https://hub", ai: true, chatRequest: "open", ...over }).chatRequest;
    expect(of({})).toBe("open");
    expect(of({ chatRequest: "sent" })).toBe("sent");
    expect(of({ access: { ...viewer, canChat: true } })).toBeNull();
    expect(of({ view: { name: "desk" } })).toBeNull();
    expect(of({ pinned: true })).toBeNull();
  });

  it("opens the request for the chat only for a view that has one, from a click", async () => {
    const answer = async (actions: string[], clicked: boolean) => {
      const sent: { ok?: boolean; error?: string }[] = [];
      let opened = 0;
      const frameWindow = { postMessage: (m: never) => sent.push(m) };
      const b = new ViewBridge({ contentWindow: frameWindow } as unknown as HTMLIFrameElement, { name: "desk", reads: [], actions } as never, { params: {}, specs: [] }, false, opts({
        act: { copyLink: async () => "", share: async () => {}, run: async () => null as never, requestChat: () => void opened++ },
        activated: () => clicked,
      }));
      const page = new EventTarget();
      vi.stubGlobal("window", page);
      const stop = b.start();
      page.dispatchEvent(Object.assign(new Event("message"), { source: frameWindow, data: { channel: CHANNEL, type: "request", id: 1, method: "askRequest", args: {} } }));
      await vi.waitFor(() => expect(sent).toHaveLength(1));
      stop();
      vi.unstubAllGlobals();
      return { opened, ...sent[0] };
    };
    expect(await answer(["ask"], true)).toMatchObject({ opened: 1, ok: true });
    expect(await answer(["ask"], false)).toMatchObject({ opened: 0, ok: false, error: expect.stringMatching(/needs a click/) });
    expect(await answer(["share"], true)).toMatchObject({ opened: 0, ok: false, error: expect.stringMatching(/does not declare/) });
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

  it("loads Tier-1 pre-compiled npm modules lazily, sharing the runtime's react", () => {
    const css = vi.fn();
    let evalCount = 0;
    const mod = evaluateBundle({
      bundle: {
        ok: true,
        code:
          'const chart = require("chartlib");\n' +
          'const chartAgain = require("chartlib");\n' +
          'exports.out = [chart.default, chart.Chart(), chart === chartAgain];\n',
        css: [{ path: "chartlib/style.css", source: ".chart{color:red}" }],
        line_map: { "1": ["App.tsx", 1], "2": ["App.tsx", 2], "3": ["App.tsx", 3] },
        npm: {
          chartlib:
            'const React = require("react");\n' +
            "require('__count__').bump();\n" +
            "exports.Chart = function Chart() { return React.useState(4)[0]; };\n" +
            "exports.default = 7;\n",
          unused: 'throw new Error("should not evaluate unused package");',
        },
      },
      builtins: { ...builtins, __count__: { bump: () => { evalCount += 1; } } },
      onCss: css,
    }) as { out: [number, number, boolean] };
    expect(mod.out).toEqual([7, 4, true]);
    expect(evalCount).toBe(1);
    expect(css).toHaveBeenCalledWith("chartlib/style.css", ".chart{color:red}");
  });

  it("an error inside a package names no file of the view", () => {
    try {
      evaluateBundle({
        bundle: {
          ok: true,
          code: 'require("bad");\n',
          css: [],
          line_map: { "1": ["App.tsx", 1] },
          npm: { bad: 'throw new Error("kaput");' },
        },
        builtins,
        onCss: () => {},
      });
      expect.unreachable();
    } catch (e) {
      expect(e).toBeInstanceOf(ViewError);
      expect((e as ViewError).message).toBe("kaput");
      expect((e as ViewError).file).toBeUndefined();
    }
  });

  it("extracts a missing npm package name from server bundle errors and ignores non-npm errors", () => {
    expect(
      missingNpmPackage(
        'Cannot import "@scope/thing/sub" from App.tsx: @scope/thing is not in the project\'s package.json.',
      ),
    ).toBe("@scope/thing");
    expect(
      missingNpmPackage(
        'Cannot import "lodash-es/debounce": lodash-es is not in the project\'s package.json. Add it under Packages.',
      ),
    ).toBe("lodash-es");
    expect(missingNpmPackage('Cannot import "react/jsx-dev-runtime" from App.tsx.')).toBeNull();
    expect(missingNpmPackage('Cannot import "node:fs" from App.tsx.')).toBeNull();
    expect(missingNpmPackage("Cannot find ./x from App.tsx.")).toBeNull();
  });
});

describe("external citations (#738)", () => {
  it("validates openExternal protocol messages", () => {
    const req = (args: unknown) => isToHost({ channel: CHANNEL, type: "request", id: 1, method: "openExternal", args });
    expect(req({ url: "https://docs.example.com/a" })).toBe(true);
    expect(req({ url: "https://docs.example.com/a", node: "filings", column: "url" })).toBe(true);
    expect(req({ url: "" })).toBe(false);
    expect(req({})).toBe(false);
    expect(req({ url: "https://docs.example.com/a", node: 123 })).toBe(false);
  });

  it("requires declared openExternal action, user activation, and a read node", async () => {
    const sent: { id?: number; ok?: boolean; result?: unknown; error?: string }[] = [];
    const frameWindow = { postMessage: (m: never) => sent.push(m) };
    const frame = { contentWindow: frameWindow } as unknown as HTMLIFrameElement;
    const opened: unknown[] = [];
    let isActive = true;
    const view = { name: "board", reads: ["filings"], actions: ["openExternal"], outputs: [] } as never;
    const b = new ViewBridge(
      frame,
      view,
      { params: {}, specs: [] },
      false,
      opts({
        activated: () => isActive,
        act: {
          copyLink: async () => SESSION.address,
          share: async () => {},
          run: async () => ({ outcome: "already_fresh", started: [], requestId: null, params: {} }),
          openExternal: async (req) => {
            opened.push(req);
            return { outcome: "opened", url: req.url, origin: "https://docs.example.com", verified_from_output: true };
          },
        },
      }),
    );
    const page = new EventTarget();
    vi.stubGlobal("window", page);
    const stop = b.start();
    const ask = (id: number, args: unknown) =>
      page.dispatchEvent(Object.assign(new Event("message"), { source: frameWindow, data: { channel: CHANNEL, type: "request", id, method: "openExternal", args } }));

    // Valid user-activated click against declared read node
    ask(1, { url: "https://docs.example.com/10k", node: "filings", column: "source_url" });
    // Undeclared node rejected before host callback
    ask(2, { url: "https://docs.example.com/10k", node: "secret_node" });
    // Unactivated (e.g. auto-open on render) rejected
    isActive = false;
    ask(3, { url: "https://docs.example.com/10k", node: "filings" });

    await vi.waitFor(() => expect(sent).toHaveLength(3));
    stop();
    vi.unstubAllGlobals();

    const by = Object.fromEntries(sent.map((m) => [m.id, m]));
    expect(by[1]).toMatchObject({ ok: true, result: { outcome: "opened", url: "https://docs.example.com/10k", origin: "https://docs.example.com", verified_from_output: true } });
    expect(by[2]).toMatchObject({ ok: false, error: expect.stringMatching(/does not read secret_node/) });
    expect(by[3]).toMatchObject({ ok: false, error: expect.stringMatching(/click/i) });
    expect(opened).toHaveLength(1);
  });

  it("refuses openExternal when not declared in view.actions", async () => {
    const sent: { id?: number; ok?: boolean; error?: string }[] = [];
    const frameWindow = { postMessage: (m: never) => sent.push(m) };
    const frame = { contentWindow: frameWindow } as unknown as HTMLIFrameElement;
    const view = { name: "board", reads: ["filings"], actions: [], outputs: [] } as never;
    const b = new ViewBridge(frame, view, { params: {}, specs: [] }, false, opts());
    const page = new EventTarget();
    vi.stubGlobal("window", page);
    const stop = b.start();
    page.dispatchEvent(
      Object.assign(new Event("message"), {
        source: frameWindow,
        data: { channel: CHANNEL, type: "request", id: 1, method: "openExternal", args: { url: "https://docs.example.com/10k" } },
      }),
    );
    await vi.waitFor(() => expect(sent).toHaveLength(1));
    stop();
    vi.unstubAllGlobals();
    expect(sent[0]).toMatchObject({ ok: false, error: expect.stringMatching(/openExternal/) });
  });
});

describe("versioned source files and DocumentViewer (#737)", () => {
  it("validates source file protocol messages", () => {
    const req = (method: string, args: unknown) => isToHost({ channel: CHANNEL, type: "request", id: 1, method, args });
    expect(req("fileMeta", { id: "exf_0123456789abcdef" })).toBe(true);
    expect(req("filePreview", { id: "exf_0123456789abcdef", attachment: "att_0" })).toBe(true);
    expect(req("fileBytes", { id: "exf_0123456789abcdef" })).toBe(true);
    expect(req("fileDownload", { id: "exf_0123456789abcdef", attachment: "att_0" })).toBe(true);
    expect(req("fileMeta", { id: "" })).toBe(false);
    expect(req("filePreview", {})).toBe(false);
    expect(req("fileBytes", { id: 42 })).toBe(false);
    expect(req("fileDownload", { id: "exf_0123456789abcdef", attachment: 1 })).toBe(false);
  });

  it("bridges fileMeta and filePreview through view-scoped API endpoints", async () => {
    const sent: { id?: number; ok?: boolean; result?: unknown; error?: string }[] = [];
    const frameWindow = { postMessage: (m: never) => sent.push(m) };
    const frame = { contentWindow: frameWindow } as unknown as HTMLIFrameElement;
    const view = { name: "board", reads: ["docs_node"], outputs: [] } as never;
    const b = new ViewBridge(frame, view, { params: {}, specs: [] }, false, opts());
    const metaSpy = vi.spyOn(api, "viewSourceFileMeta").mockResolvedValue({
      id: "exf_1111111111111111",
      node: "docs_node",
      filename: "report.pdf",
      media_type: "application/pdf",
      size: 1024,
      sha256: "abc",
      kind: "pdf",
      is_current: true,
    });
    const prevSpy = vi.spyOn(api, "viewSourceFilePreview").mockResolvedValue({
      kind: "pdf",
      page_count: 1,
      pages: [{ page: 1, text: "Hello Q4" }],
    });
    const page = new EventTarget();
    vi.stubGlobal("window", page);
    const stop = b.start();
    const ask = (id: number, method: string, args: unknown) =>
      page.dispatchEvent(Object.assign(new Event("message"), { source: frameWindow, data: { channel: CHANNEL, type: "request", id, method, args } }));
    ask(1, "fileMeta", { id: "exf_1111111111111111" });
    ask(2, "filePreview", { id: "exf_1111111111111111" });
    await vi.waitFor(() => expect(sent).toHaveLength(2));
    stop();
    vi.unstubAllGlobals();
    expect(metaSpy).toHaveBeenCalledWith("board", "exf_1111111111111111");
    expect(prevSpy).toHaveBeenCalledWith("board", "exf_1111111111111111", undefined);
    metaSpy.mockRestore();
    prevSpy.mockRestore();
    const by = Object.fromEntries(sent.map((m) => [m.id, m]));
    expect(by[1]).toMatchObject({ ok: true, result: { filename: "report.pdf", kind: "pdf" } });
    expect(by[2]).toMatchObject({ ok: true, result: { kind: "pdf", page_count: 1 } });
  });

  it("renders DocumentViewer states and supports custom renderer registration", () => {
    const Viewer = createDocumentViewer({
      preview: async () => ({
        file: {
          id: "exf_aabbccddeeff0011",
          node: "n",
          filename: "sample.cad",
          media_type: "application/x-cad",
          size: 512,
          sha256: "00",
          kind: "fallback",
          is_current: true,
        },
        preview: { kind: "fallback", message: "unsupported" },
      }),
      bytes: async () => ({ bytes: new ArrayBuffer(0), media_type: "application/x-cad" }),
      download: async () => {},
    });
    expect(renderToStaticMarkup(createElement(Viewer, { file: null }))).toContain("Select a source file to inspect");
    expect(renderToStaticMarkup(createElement(Viewer, { file: "exf_aabbccddeeff0011" }))).toContain("Loading");
    const unregister = registerDocumentRenderer({
      name: "cad-renderer",
      matches: (f) => f.filename.endsWith(".cad"),
      render: ({ file }) => createElement("div", null, `CAD:${file.filename}`),
    });
    expect(typeof unregister).toBe("function");
    unregister();
  });
});

describe("view integrations & connect", () => {
  it("validates integrations and connect protocol messages", () => {
    expect(isToHost({ channel: CHANNEL, type: "request", id: 1, method: "integrations", args: {} })).toBe(true);
    expect(isToHost({ channel: CHANNEL, type: "request", id: 2, method: "connect", args: { id: "schwab" } })).toBe(true);
    expect(isToHost({ channel: CHANNEL, type: "request", id: 3, method: "connect", args: { id: "  " } })).toBe(false);
    expect(isToHost({ channel: CHANNEL, type: "request", id: 4, method: "connect", args: {} })).toBe(false);
  });

  it("gates integrations and connect by view manifest and requires user click for connect", async () => {
    const sent: { id?: number; ok?: boolean; result?: unknown; error?: string }[] = [];
    const frameWindow = { postMessage: (m: never) => sent.push(m) };
    const frame = { contentWindow: frameWindow } as unknown as HTMLIFrameElement;
    const connected: string[] = [];
    let isActive = true;
    const sample = { id: "schwab", name: "Charles Schwab", description: "Brokerage", connected: false, expired: false, needsReconnect: false };
    const view = { name: "portfolio", reads: [], actions: ["connect"], outputs: [] } as never;
    const b = new ViewBridge(
      frame,
      view,
      { params: {}, specs: [] },
      false,
      opts({
        activated: () => isActive,
        act: {
          copyLink: async () => SESSION.address,
          share: async () => {},
          run: async () => ({ outcome: "already_fresh", started: [], requestId: null, params: {} }),
          integrations: async () => [sample],
          connect: async (id) => {
            connected.push(id);
            return { outcome: "connected", id, integration: { ...sample, connected: true } };
          },
        },
      }),
    );
    const page = new EventTarget();
    vi.stubGlobal("window", page);
    const stop = b.start();
    const ask = (id: number, method: string, args: unknown) =>
      page.dispatchEvent(Object.assign(new Event("message"), { source: frameWindow, data: { channel: CHANNEL, type: "request", id, method, args } }));

    // integrations() does not require user click, only declared connect action.
    isActive = false;
    ask(1, "integrations", {});
    // connect() without click is refused.
    ask(2, "connect", { id: "schwab" });
    await vi.waitFor(() => expect(sent).toHaveLength(2));

    // connect() with click succeeds.
    isActive = true;
    ask(3, "connect", { id: "schwab" });
    await vi.waitFor(() => expect(sent).toHaveLength(3));
    stop();
    vi.unstubAllGlobals();

    const by = Object.fromEntries(sent.map((m) => [m.id, m]));
    expect(by[1]).toMatchObject({ ok: true, result: [sample] });
    expect(by[2]).toMatchObject({ ok: false, error: expect.stringMatching(/needs a click/) });
    expect(by[3]).toMatchObject({ ok: true, result: { outcome: "connected", id: "schwab" } });
    expect(connected).toEqual(["schwab"]);
  });

  it("gates declared project actions behind manifest entry and user click, and formats confirm text", async () => {
    expect(formatActionConfirm("start_combo", "Start {contracts} contracts (${max_risk_usd} max)?", { contracts: 5, max_risk_usd: 25 }))
      .toContain("Start 5 contracts ($25 max)?");
    expect(formatActionConfirm("start_combo", null, { contracts: 5 })).toContain("Run action start_combo");
    expect(formatActionConfirm("stop_combo", null, {})).toBe("Run project action stop_combo?");

    const sent: { id: number; ok: boolean; result?: unknown; error?: string }[] = [];
    const frameWindow = { postMessage: (m: never) => sent.push(m) };
    const frame = { contentWindow: frameWindow } as unknown as HTMLIFrameElement;
    const calls: { name: string; args: Record<string, unknown> }[] = [];
    let isActive = true;
    const view = { name: "control", reads: [], actions: ["action:start_combo"], outputs: [] } as never;
    const b = new ViewBridge(
      frame,
      view,
      { params: {}, specs: [] },
      false,
      opts({
        activated: () => isActive,
        act: {
          copyLink: async () => SESSION.address,
          share: async () => {},
          run: async () => ({ outcome: "already_fresh", started: [], requestId: null, params: {} }),
          action: async (req) => {
            calls.push(req);
            return { outcome: "ran", action: req.name, result: { queued: true }, refreshed: ["status"] };
          },
        },
      }),
    );
    const page = new EventTarget();
    vi.stubGlobal("window", page);
    const stop = b.start();
    const ask = (id: number, method: string, args: unknown) =>
      page.dispatchEvent(Object.assign(new Event("message"), { source: frameWindow, data: { channel: CHANNEL, type: "request", id, method, args } }));

    // Undeclared action is refused.
    ask(1, "action", { name: "other_action", args: {} });
    // Declared action without click is refused.
    isActive = false;
    ask(2, "action", { name: "start_combo", args: { contracts: 5 } });
    // Declared action with click succeeds.
    isActive = true;
    ask(3, "action", { name: "start_combo", args: { contracts: 5 } });
    await vi.waitFor(() => expect(sent).toHaveLength(3));
    stop();
    vi.unstubAllGlobals();

    const by = Object.fromEntries(sent.map((m) => [m.id, m]));
    expect(by[1]).toMatchObject({ ok: false, error: expect.stringMatching(/does not declare "action:other_action"/) });
    expect(by[2]).toMatchObject({ ok: false, error: expect.stringMatching(/needs a click/) });
    expect(by[3]).toMatchObject({ ok: true, result: { outcome: "ran", action: "start_combo", result: { queued: true }, refreshed: ["status"] } });
    expect(calls).toEqual([{ name: "start_combo", args: { contracts: 5 } }]);
  });
});

describe("view search protocol", () => {
  it("validates search requests including nullable filters and limit bounds", () => {
    const req = (args: unknown) => isToHost({ channel: CHANNEL, type: "request", id: 1, method: "search", args });
    expect(req({ node: "docs", q: "wafer" })).toBe(true);
    expect(req({ node: "docs", q: "wafer", filters: null, limit: 20, snippets: true })).toBe(true);
    expect(req({ node: "docs", q: "wafer", filters: { tenant: "alice" }, limit: 200 })).toBe(true);
    expect(req({ node: "docs", q: "wafer", limit: 0 })).toBe(false);
    expect(req({ node: "docs", q: "wafer", limit: 201 })).toBe(false);
    expect(req({ node: "docs", q: "wafer", limit: 1.5 })).toBe(false);
    expect(req({ node: "docs", q: "wafer", filters: ["bad"] })).toBe(false);
    expect(req({ q: "wafer" })).toBe(false);
  });
});




