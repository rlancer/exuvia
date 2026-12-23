import { afterEach, describe, expect, it, vi } from "vitest";
import { CONSOLE_TEXT_MAX, consoleText } from "./console";
import { ViewError, evaluateBundle, whereOf } from "./loader";
import { CHANNEL, isToHost } from "./protocol";
import { ViewBridge, type BridgeOptions, type FrameStatus } from "./host";
import { LOG_BATCH, LOG_MAX, LOG_WAIT_MS, logSender, renderId } from "./viewLog";
import type { ViewLogEntry } from "../api";

describe("consoleText", () => {
  it("writes a console call as the console would", () => {
    expect(consoleText(["rows", 3, true, null, undefined])).toBe("rows 3 true null undefined");
    expect(consoleText([{ a: 1, b: ["x"] }])).toBe('{"a":1,"b":["x"]}');
    expect(consoleText([new TypeError("x is not a function")])).toBe("TypeError: x is not a function");
    expect(consoleText(["WARN", "Infinite extent for field", "close"])).toBe("WARN Infinite extent for field close");
    expect(consoleText([10n, () => 1, Symbol.for("s")])).toBe("10n [function anonymous] Symbol(s)");
  });

  it("fills in a format string, and leaves one with nothing to fill in alone", () => {
    expect(consoleText(["%s has %d rows (%f%%)", "prices", 12.7, 0.5, "extra"])).toBe("prices has 12 rows (0.5%) extra");
    expect(consoleText(["%cbold%c plain %o", "font-weight: bold", "", { a: 1 }])).toBe('bold plain {"a":1}');
    expect(consoleText(["100% done"])).toBe("100% done");
    expect(consoleText(["%s and %s", "one"])).toBe("one and %s");
  });

  it("survives what JSON can't write, and cuts what is too long", () => {
    const loop: Record<string, unknown> = { name: "a" };
    loop.self = loop;
    expect(consoleText([loop])).toBe('{"name":"a","self":"[circular]"}');
    expect(consoleText([{ n: 1n, f: function named() {}, e: new Error("no") }])).toBe('{"n":"1n","f":"[function named]","e":"Error: no"}');
    const long = consoleText(["x".repeat(CONSOLE_TEXT_MAX + 50)]);
    expect(long).toHaveLength(CONSOLE_TEXT_MAX + 1);
    expect(long.endsWith("…")).toBe(true);
  });
});

describe("where an error came from", () => {
  it("reads the innermost frame in a file of the view, as each browser writes it", () => {
    const chrome = "TypeError: x is not a function\n    at Chart (view:///components/Chart.tsx:42:11)\n    at App (view:///App.tsx:7:3)\n    at https://cdn/x.js:1:1";
    expect(whereOf(chrome, undefined, 2)).toEqual({ file: "components/Chart.tsx", line: 40 });
    const firefox = "Chart@view:///components/Chart.tsx:42:11\nApp@view:///App.tsx:7:3\n";
    expect(whereOf(firefox, undefined, 0)).toEqual({ file: "components/Chart.tsx", line: 42 });
    expect(whereOf("Error: x\n    at view:///App.tsx:3:1", undefined, 2)).toEqual({ file: "App.tsx", line: 1 });
    // A library the view called: the view's line that called it.
    expect(whereOf("Error\n    at warn (npm:///vega@5/build/vega.js:10:2)\n    at draw (view:///App.tsx:12:5)", undefined, 2)).toEqual({ file: "App.tsx", line: 10 });
    expect(whereOf("Error: x\n    at https://example.com/a.js:3:1", undefined, 2)).toBeNull();
    expect(whereOf(undefined)).toBeNull();
  });

  it("maps bundled frames through Rolldown's line_map and skips unmapped library frames", () => {
    const lineMap: Record<string, [string, number]> = {
      "9": ["App.tsx", 3],
      "14": ["lib/rate.ts", 7],
    };
    // Line 4 in __bundle__.js is an inlined helper/npm line (not in lineMap); line 9 is App.tsx:3.
    const stack = "Error: boom\n    at helper (view:///__bundle__.js:6:5)\n    at draw (view:///__bundle__.js:11:3)";
    expect(whereOf(stack, lineMap, 2)).toEqual({ file: "App.tsx", line: 3 });
    const firefox = "rate@view:///__bundle__.js:14:9\nApp@view:///__bundle__.js:9:3\n";
    expect(whereOf(firefox, lineMap, 0)).toEqual({ file: "lib/rate.ts", line: 7 });
  });

  it("surfaces a server-side compile error with its file and line", () => {
    try {
      evaluateBundle({
        bundle: { ok: false, code: "", css: [], line_map: {}, npm: {}, error: { message: "Unexpected token", file: "App.tsx", line: 4 } },
        builtins: {},
        onCss: () => {},
      });
      expect.unreachable();
    } catch (e) {
      expect(e).toBeInstanceOf(ViewError);
      expect((e as ViewError).file).toBe("App.tsx");
      expect((e as ViewError).line).toBe(4);
    }
  });

  it("maps a runtime throw during load or later back through line_map", () => {
    const lineMap: Record<string, [string, number]> = {
      "2": ["bad.ts", 4],
    };
    try {
      evaluateBundle({
        bundle: { ok: true, code: "const a = 1;\nthrow new Error('boom ' + a);\n", css: [], line_map: lineMap, npm: {} },
        builtins: {},
        onCss: () => {},
      });
      expect.unreachable();
    } catch (e) {
      expect((e as ViewError).file).toBe("bad.ts");
      expect((e as ViewError).line).toBe(4);
    }

    const helperMap: Record<string, [string, number]> = {
      "2": ["lib/rate.ts", 3],
      "5": ["App.tsx", 7],
    };
    const app = evaluateBundle({
      bundle: {
        ok: true,
        code: "function rate(n) {\n  return (void 0).k * n;\n}\nexports.later = function(r) {\n  return rate(r.n);\n};\n",
        css: [],
        line_map: helperMap,
        npm: {},
      },
      builtins: {},
      onCss: () => {},
    }) as { later: (r: { n: number }) => number };
    try {
      app.later({ n: 2 });
      expect.unreachable();
    } catch (e) {
      expect(whereOf((e as Error).stack, helperMap)).toEqual({ file: "lib/rate.ts", line: 3 });
    }
  });
});

describe("the console on its way to the server", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("is a message the page accepts only when well formed", () => {
    expect(isToHost({ channel: CHANNEL, type: "console", level: "warn", text: "Infinite extent" })).toBe(true);
    expect(isToHost({ channel: CHANNEL, type: "console", level: "warn", text: "x", file: "App.tsx", line: 3 })).toBe(true);
    expect(isToHost({ channel: CHANNEL, type: "console", level: "trace", text: "x" })).toBe(false);
    expect(isToHost({ channel: CHANNEL, type: "console", level: "warn" })).toBe(false);
  });

  it("reaches the page through the bridge, as an error's line does", () => {
    const frameWindow = { postMessage: () => {} };
    const frame = { contentWindow: frameWindow } as unknown as HTMLIFrameElement;
    const said: unknown[] = [];
    const statuses: FrameStatus[] = [];
    const options: BridgeOptions = {
      setParams: async () => ({ params: {}, specs: [] }),
      onStatus: (s) => statuses.push(s),
      onConsole: (m) => said.push(m),
      open: async () => {},
      session: null as never,
      act: { copyLink: async () => "", share: async () => {}, run: async ({ nodes, params }) => ({ outcome: "started", started: nodes, requestId: "b1", params }) },
    };
    const b = new ViewBridge(frame, { name: "board", reads: [], outputs: [] } as never, { params: {}, specs: [] }, false, options);
    const page = new EventTarget();
    vi.stubGlobal("window", page);
    const stop = b.start();
    const from = (source: unknown, data: object) => page.dispatchEvent(Object.assign(new Event("message"), { source, data: { channel: CHANNEL, ...data } }));
    from(frameWindow, { type: "console", level: "warn", text: "Infinite extent for field x", file: "App.tsx", line: 31 });
    from({}, { type: "console", level: "error", text: "from another frame" });
    from(frameWindow, { type: "status", phase: "runtime", error: "o is undefined", file: "lib/rate.ts", line: 3, stack: "s" });
    stop();
    expect(said).toEqual([{ level: "warn", text: "Infinite extent for field x", file: "App.tsx", line: 31 }]);
    expect(statuses).toEqual([{ phase: "runtime", error: "o is undefined", file: "lib/rate.ts", line: 3, stack: "s" }]);
  });

  it("is sent in batches, a little after the first entry, with each entry's time", async () => {
    vi.useFakeTimers();
    const sent: ViewLogEntry[][] = [];
    let clock = 1000;
    const log = logSender(async (entries) => void sent.push(entries), () => clock);
    clock = 1250;
    log.add({ level: "warn", text: "a", file: "App.tsx", line: 3 });
    clock = 1300.4;
    log.add({ level: "error", text: "b", phase: "runtime" });
    expect(sent).toEqual([]);
    await vi.advanceTimersByTimeAsync(LOG_WAIT_MS);
    expect(sent).toEqual([
      [
        { level: "warn", text: "a", file: "App.tsx", line: 3, ms: 250 },
        { level: "error", text: "b", phase: "runtime", ms: 300 },
      ],
    ]);
    // A full batch goes at once; what waits goes when the frame does.
    for (let i = 0; i < LOG_BATCH + 1; i++) log.add({ level: "log", text: `n${i}` });
    expect(sent).toHaveLength(2);
    expect(sent[1]).toHaveLength(LOG_BATCH);
    log.flush();
    expect(sent).toHaveLength(3);
    expect(sent[2]).toEqual([{ level: "log", text: `n${LOG_BATCH}`, ms: 300 }]);
  });

  it("stops after a frame's share, and a failed request loses only its batch", async () => {
    vi.useFakeTimers();
    let calls = 0;
    let got = 0;
    const log = logSender(async (entries) => {
      if (++calls === 1) throw new Error("offline");
      got += entries.length;
    });
    for (let i = 0; i < LOG_MAX + 50; i++) log.add({ level: "log", text: "x" });
    log.flush();
    await vi.runAllTimersAsync();
    expect(calls).toBe(LOG_MAX / LOG_BATCH);
    expect(got).toBe(LOG_MAX - LOG_BATCH);
  });

  it("names each frame apart", () => {
    expect(renderId()).not.toBe(renderId());
    expect(renderId()).toMatch(/^[a-z0-9]+-[a-z0-9]+$/);
  });
});
