import { describe, expect, it } from "vitest";
import { share, shareProject } from "./share";

const node = (name: string, state = "fresh", extra: Record<string, unknown> = {}) => ({
  name,
  state,
  deps: [] as string[],
  last_run: { id: `${name}-1`, status: "success" },
  schema: [{ name: "x", type: "INT" }],
  ...extra,
});
const project = (nodes: ReturnType<typeof node>[]) => ({ id: "p", name: "P", params: [], nodes, views: [], stages: [] });
// What the server sends again: equal, but every object new.
const again = <T>(x: T): T => JSON.parse(JSON.stringify(x));

describe("share", () => {
  it("keeps the old snapshot when nothing changed", () => {
    const a = project([node("a"), node("b")]);
    expect(share(a, again(a))).toBe(a);
  });

  it("keeps each node that did not change, and the new one that did", () => {
    const a = project([node("a"), node("b"), node("c")]);
    const next = again(a);
    next.nodes[1].state = "running";
    const s = share(a, next);
    expect(s).not.toBe(a);
    expect(s.nodes).not.toBe(a.nodes);
    expect(s.nodes[0]).toBe(a.nodes[0]);
    expect(s.nodes[2]).toBe(a.nodes[2]);
    expect(s.nodes[1]).toEqual(next.nodes[1]);
    expect(s.nodes[1]).not.toBe(a.nodes[1]);
    // Inside the changed node too, what did not change is kept.
    expect(s.nodes[1].schema).toBe(a.nodes[1].schema);
    expect(s.views).toBe(a.views);
  });

  it("matches nodes by name, so one added before them keeps the rest", () => {
    const a = project([node("b"), node("c")]);
    const next = project([node("a"), ...again(a.nodes)]);
    const s = share(a, next);
    expect(s.nodes[1]).toBe(a.nodes[0]);
    expect(s.nodes[2]).toBe(a.nodes[1]);
    expect(s.nodes.map((n) => n.name)).toEqual(["a", "b", "c"]);
  });

  it("sees a node gone, a key gone and a key added", () => {
    const a = project([node("a"), node("b")]);
    const gone = share(a, project(again([a.nodes[0]])));
    expect(gone.nodes).toHaveLength(1);
    expect(gone.nodes[0]).toBe(a.nodes[0]);
    const withKey = again(a);
    (withKey.nodes[0] as Record<string, unknown>).reason = "upstream changed";
    expect(share(a, withKey).nodes[0]).not.toBe(a.nodes[0]);
    const withoutKey = again(a);
    delete (withoutKey.nodes[0] as Partial<ReturnType<typeof node>>).schema;
    expect(share(a, withoutKey).nodes[0]).toEqual(withoutKey.nodes[0]);
  });

  it("tells a value from null, an array from an object, and order where items have no names", () => {
    expect(share({ a: null }, { a: 0 })).toEqual({ a: 0 });
    expect(share({ a: [] }, { a: {} })).toEqual({ a: {} });
    const prev = { deps: ["x", "y"] };
    expect(share(prev, { deps: ["y", "x"] }).deps).toEqual(["y", "x"]);
    expect(share(prev, { deps: ["x", "y"] })).toBe(prev);
  });
});

describe("shareProject", () => {
  it("is always a new project, with the nodes it had when none changed", () => {
    const a = project([node("a")]);
    const s = shareProject(a, again(a));
    expect(s).not.toBe(a);
    expect(s.nodes).toBe(a.nodes);
    expect(shareProject(null, a)).toBe(a);
  });
});
