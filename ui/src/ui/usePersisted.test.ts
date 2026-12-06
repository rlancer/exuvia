import { afterEach, describe, expect, it, vi } from "vitest";
import { decode, encode, movedFrom, oneOf } from "./usePersisted";

const layout = oneOf("canvas", "notebook");

describe("stored values", () => {
  it("keeps a string as itself, and anything else as JSON", () => {
    expect(encode("open")).toBe("open");
    expect(encode({ collapsed: ["a"], views: true })).toBe('{"collapsed":["a"],"views":true}');
    expect(encode(false)).toBe("false");
  });

  it("reads back what it writes", () => {
    for (const v of ["notebook", { collapsed: ["ingest"], views: false, activity: null }, true, 3]) expect(decode(encode(v), (x) => x)).toEqual(v);
  });

  it("reads what earlier versions stored", () => {
    // exuvia-agent, exuvia-side and exuvia-graph-layout were plain strings; exuvia-canvas:<project> JSON.
    expect(decode("open", oneOf("open", "closed"))).toBe("open");
    expect(decode("files", oneOf("files", "history"))).toBe("files");
    expect(decode('{"collapsed":[],"views":true}', (v) => v as object)).toEqual({ collapsed: [], views: true });
  });

  it("reads nothing it does not accept", () => {
    expect(decode(null, layout)).toBeUndefined();
    expect(decode("graph", layout)).toBeUndefined();
    expect(decode("{broken", (v) => (typeof v === "object" ? v : undefined))).toBeUndefined();
  });

  it("takes a string that happens to parse as JSON as the string", () => {
    const yes = oneOf("true", "false");
    expect(decode("true", yes)).toBe("true");
  });
});

describe("a key that moved", () => {
  const store = new Map<string, string>();
  vi.stubGlobal("localStorage", {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => void store.set(k, v),
    removeItem: (k: string) => void store.delete(k),
  });
  afterEach(() => store.clear());

  it("takes what was kept under a project's name over to its id", () => {
    store.set("exuvia-canvas:Put selling", '{"views":false}');
    expect(movedFrom("exuvia-canvas:wf", "exuvia-canvas:Put selling")).toBe("exuvia-canvas:wf");
    expect(store.get("exuvia-canvas:wf")).toBe('{"views":false}');
  });

  it("never takes away what another project keeps under its id, when this one is named that", () => {
    // Project `sales` keeps its canvas under its id; project `q4` was renamed "sales".
    store.set("exuvia-canvas:sales", '{"views":false}');
    movedFrom("exuvia-canvas:q4", "exuvia-canvas:sales");
    movedFrom("exuvia-canvas:q4", "exuvia-canvas:sales"); // every render asks again
    expect(store.get("exuvia-canvas:sales")).toBe('{"views":false}');
  });

  it("reads the store once per key, not on every render", () => {
    const reads = vi.spyOn(localStorage, "getItem");
    for (let i = 0; i < 5; i++) movedFrom("exuvia-readme:once", "exuvia-readme:Once");
    expect(reads.mock.calls.length).toBeLessThanOrEqual(2);
    reads.mockRestore();
  });

  it("keeps what the id already has", () => {
    store.set("exuvia-canvas:wf", "new");
    store.set("exuvia-canvas:Old", "old");
    movedFrom("exuvia-canvas:wf", "exuvia-canvas:Old");
    expect(store.get("exuvia-canvas:wf")).toBe("new");
  });

  it("leaves a key alone when the name is the id", () => {
    store.set("exuvia-canvas:wf", "kept");
    movedFrom("exuvia-canvas:wf", "exuvia-canvas:wf");
    expect(store.get("exuvia-canvas:wf")).toBe("kept");
  });
});
