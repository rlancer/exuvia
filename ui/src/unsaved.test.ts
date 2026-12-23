import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { holdNodeDrafts, keepNodeDraft, nodeDraft, nodeSaved, type NodeDraft } from "./nodeDrafts";
import { holdUnsaved } from "./unsaved";

const draft = (source: string): NodeDraft => ({ source, saved: "a = 1", base: "h1", seen: "vol:c1", conflict: null });

/** Whether the browser would ask before the page goes away. */
let asks: () => boolean;

beforeEach(() => {
  const on = new Set<unknown>();
  vi.stubGlobal("window", {
    addEventListener: (_: string, f: unknown) => on.add(f),
    removeEventListener: (_: string, f: unknown) => on.delete(f),
  });
  asks = () => on.size > 0;
});
afterEach(() => vi.unstubAllGlobals());

describe("unsaved edits", () => {
  it("hold the page until every file with some is saved or discarded", () => {
    holdUnsaved("lib/a.py", true);
    holdUnsaved("docs/plan.md", true);
    holdUnsaved("lib/a.py", false);
    expect(asks()).toBe(true);
    holdUnsaved("docs/plan.md", false);
    expect(asks()).toBe(false);
  });

  it("of a node are kept while its editor is closed, with what they started from (#698)", () => {
    keepNodeDraft("vol", draft("a = 2"));
    expect(nodeDraft("vol")).toEqual(draft("a = 2"));
    expect(asks()).toBe(true);
    // A save of an earlier text, answered late, doesn't drop what was typed since.
    nodeSaved("vol", "a = 3", "h3");
    expect(nodeDraft("vol")).toMatchObject({ source: "a = 2", saved: "a = 3", base: "h3" });
    nodeSaved("vol", "a = 2", "h2");
    expect(nodeDraft("vol")).toBeUndefined();
    expect(asks()).toBe(false);
  });

  it("of a node that is gone don't hold the page, and are there when it comes back", () => {
    keepNodeDraft("vol", draft("a = 2"));
    holdNodeDrafts(new Set(["returns"]));
    expect(asks()).toBe(false);
    holdNodeDrafts(new Set(["returns", "vol"]));
    expect(asks()).toBe(true);
    expect(nodeDraft("vol")?.source).toBe("a = 2");
    keepNodeDraft("vol", null);
    expect(asks()).toBe(false);
  });
});
