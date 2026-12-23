import { afterEach, describe, expect, it, vi } from "vitest";
import { CHANNEL, isToFrame, isToHost } from "./protocol";
import { ViewBridge, type BridgeOptions } from "./host";
import type { ViewStep } from "./protocol";
import { VALUE_MAX, along, evaluate, keyOf, runSteps, valueText } from "./script";

describe("a script's steps", () => {
  it("reads a place as pixels or a share of the element, the middle when not said", () => {
    expect(along(undefined, 300)).toBe(150);
    expect(along(40, 300)).toBe(40);
    expect(along("25%", 300)).toBe(75);
    expect(along(" 12.5 % ", 200)).toBe(25);
    expect(along("40px", 300)).toBe(40);
    expect(along("-10", 300)).toBe(-10);
    expect(() => along("left", 300)).toThrow(/not a place/);
  });

  it("reads a key, with what is held down", () => {
    expect(keyOf("Enter")).toEqual({ key: "Enter", shiftKey: false, ctrlKey: false, altKey: false, metaKey: false });
    expect(keyOf("Shift+Tab")).toMatchObject({ key: "Tab", shiftKey: true });
    expect(keyOf("Control+Shift+a")).toMatchObject({ key: "a", ctrlKey: true, shiftKey: true });
    expect(keyOf("+")).toMatchObject({ key: "+", shiftKey: false });
    expect(keyOf("Control++")).toMatchObject({ key: "+", ctrlKey: true });
  });

  it("answers a value as JSON, a string in quotes, cut when long", () => {
    expect(valueText({ day: [8, 23] })).toBe('{"day":[8,23]}');
    expect(valueText("days 8 to 23")).toBe('"days 8 to 23"');
    expect(valueText(3)).toBe("3");
    expect(valueText(undefined)).toBe("undefined");
    expect(valueText(null)).toBe("null");
    const long = valueText("x".repeat(VALUE_MAX * 2));
    expect(long.length).toBeLessThan(VALUE_MAX + 60);
    expect(long).toMatch(/… \(cut: \d+ characters\)$/);
  });

  it("evaluates an expression, awaited, or statements that return", async () => {
    const charts = [{ view: { signal: (name: string) => ({ [name]: [1, 2] }) } }];
    expect(await evaluate("1 + 1", { charts })).toBe(2);
    expect(await evaluate("charts[0].view.signal('brush')", { charts })).toEqual({ brush: [1, 2] });
    expect(await evaluate("await Promise.resolve(charts.length)", { charts })).toBe(1);
    expect(await evaluate("const n = charts.length; return n * 10", { charts })).toBe(10);
    expect(await evaluate("const n = 1;", { charts })).toBeUndefined();
    await expect(evaluate("charts[3].view", { charts })).rejects.toThrow(/undefined/);
    await expect(evaluate("return (", { charts })).rejects.toThrow(SyntaxError);
  });

  it("refuses a step that names two actions, rather than doing the first", async () => {
    const step = { click: ".a", read: ".b" } as unknown as ViewStep;
    expect(await runSteps([step, { read: ".c" }], () => ({ charts: [] }), () => 7)).toEqual([
      { ok: false, ms: 7, error: "a step does one thing, and this one names click and read: make each its own step" },
    ]);
  });
});

describe("a script on its way to the frame and back", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("is a message each side accepts only when well formed", () => {
    expect(isToFrame({ channel: CHANNEL, type: "script", id: 1, steps: [{ click: ".run" }] })).toBe(true);
    expect(isToHost({ channel: CHANNEL, type: "scripted", id: 1, steps: [], requests: [] })).toBe(true);
    expect(isToHost({ channel: CHANNEL, type: "scripted", id: "1", steps: [], requests: [] })).toBe(false);
    expect(isToHost({ channel: CHANNEL, type: "scripted", id: 1, steps: [] })).toBe(false);
  });

  it("is sent by the bridge, which resolves with what the frame answers for that script", async () => {
    const sent: { type: string; id?: number; steps?: unknown }[] = [];
    const frameWindow = { postMessage: (m: never) => sent.push(m) };
    const frame = { contentWindow: frameWindow } as unknown as HTMLIFrameElement;
    const options: BridgeOptions = {
      setParams: async () => ({ params: {}, specs: [] }),
      onStatus: () => {},
      open: async () => {},
      session: null as never,
      act: { copyLink: async () => "", share: async () => {}, run: async ({ nodes, params }) => ({ outcome: "started", started: nodes, requestId: "b1", params }) },
    };
    const b = new ViewBridge(frame, { name: "board", reads: [], outputs: [] } as never, { params: {}, specs: [] }, false, options);
    const page = new EventTarget();
    vi.stubGlobal("window", page);
    const stop = b.start();
    const answer = (source: unknown, data: object) => page.dispatchEvent(Object.assign(new Event("message"), { source, data: { channel: CHANNEL, type: "scripted", ...data } }));

    const first = b.runScript([{ click: ".run" }]);
    const second = b.runScript([{ read: ".out" }]);
    expect(sent).toEqual([
      { channel: CHANNEL, type: "script", id: 1, steps: [{ click: ".run" }] },
      { channel: CHANNEL, type: "script", id: 2, steps: [{ read: ".out" }] },
    ]);
    // Another frame's answer is not this one's; the answers come back by id, in any order.
    answer({}, { id: 1, steps: [{ ok: false, ms: 1, error: "forged" }], requests: [] });
    answer(frameWindow, { id: 2, steps: [{ ok: true, ms: 9, value: '"3 rows"' }], requests: [] });
    answer(frameWindow, { id: 1, steps: [{ ok: true, ms: 5, said: "clicked <button>" }], requests: [{ method: "query", what: "select 1", ms: 6 }] });
    expect(await first).toEqual({ steps: [{ ok: true, ms: 5, said: "clicked <button>" }], requests: [{ method: "query", what: "select 1", ms: 6 }] });
    expect(await second).toEqual({ steps: [{ ok: true, ms: 9, value: '"3 rows"' }], requests: [] });
    stop();
  });
});
