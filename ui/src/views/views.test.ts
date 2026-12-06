import { readFileSync } from "node:fs";
import { describe, expect, it, vi } from "vitest";
import { ViewError, compile, createLoader, packageOf, resolveImport, resolvePackageImport } from "./loader";
import { CHANNEL, NO_ACTIONS, NO_PACKAGES, isToFrame, isToHost, openTarget, type ViewSession } from "./protocol";
import { ViewBridge, actionRefusal, docOf, frameDocument, nodesToRun, refusal, resolveOutput, splitOutput, type BridgeOptions } from "./host";
import { actionUnavailable, displayName, overridesOf, viewSession } from "./frame";
import { accessState, FULL_ACCESS } from "../Access";
import { api } from "../api";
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
  act: { copyLink: async () => SESSION.address, share: async () => {}, run: async (nodes) => nodes },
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
    expect(csp).toContain("connect-src 'none'");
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
    expect(req("run", { nodes: "prices" })).toBe(false);
    expect(req("run", { nodes: [1] })).toBe(false);
    expect(req("deleteProject", {})).toBe(false);
    expect(isToFrame({ channel: CHANNEL, type: "session", session: SESSION })).toBe(true);
  });

  it("lets through only the actions a view declares", () => {
    expect(actionRefusal({ name: "board", actions: ["share"] }, "share")).toBeNull();
    expect(actionRefusal({ name: "board", actions: ["share"] }, "run")).toMatch(/does not declare the action run: add it to "actions"/);
    expect(actionRefusal({ name: "board" }, "copyLink")).toMatch(/add it to "actions"/);
  });

  it("runs, by default, the read nodes that are missing or stale and not on their way", () => {
    expect(nodesToRun({ outputs })).toEqual(["returns", "vol"]);
  });

  it("answers actions only when declared, clicked for, and about nodes the view reads", async () => {
    const sent: { type: string; id?: number; ok?: boolean; result?: unknown; error?: string }[] = [];
    const frameWindow = { postMessage: (m: never) => sent.push(m) };
    const frame = { contentWindow: frameWindow } as unknown as HTMLIFrameElement;
    const view = { name: "board", reads: ["prices", "returns", "vol", "sectors"], actions: ["copyLink", "run"], outputs } as never;
    const ran: string[][] = [];
    let clicked = true;
    const b = new ViewBridge(
      frame,
      view,
      { params: { as_of: "2026-11-06" }, specs: [] },
      false,
      opts({
        act: {
          copyLink: async () => "http://h/?app=board",
          share: async () => {},
          run: async (nodes, params) => {
            expect(params).toEqual({ as_of: "2026-11-06" });
            ran.push(nodes);
            return nodes;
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
    ask(4, "run", { nodes: ["prices", "prices"] });
    ask(5, "run", { nodes: ["universe"] });
    await vi.waitFor(() => expect(sent).toHaveLength(5));
    clicked = false;
    ask(6, "copyLink", {});
    await vi.waitFor(() => expect(sent).toHaveLength(6));
    stop();
    vi.unstubAllGlobals();
    const by = Object.fromEntries(sent.map((m) => [m.id, m]));
    expect(by[1]).toMatchObject({ ok: true, result: "http://h/?app=board" });
    expect(by[2]).toMatchObject({ ok: false, error: expect.stringMatching(/does not declare the action share/) });
    expect(by[3]).toMatchObject({ ok: true, result: { started: ["returns", "vol"] } });
    expect(by[4]).toMatchObject({ ok: true, result: { started: ["prices"] } });
    expect(by[5]).toMatchObject({ ok: false, error: expect.stringMatching(/does not read universe/) });
    expect(by[6]).toMatchObject({ ok: false, error: expect.stringMatching(/copyLink\(\) needs a click in the view/) });
    expect(ran).toEqual([["returns", "vol"], ["prices"]]);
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
