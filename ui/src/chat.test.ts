import { describe, expect, it } from "vitest";
import { blocks, chatKey, itemsOf, usageOf, usageText } from "./chat";

describe("itemsOf", () => {
  it("redraws a saved conversation", () => {
    expect(
      itemsOf([
        { type: "user", text: "make a node", at: 1 },
        { type: "text", text: "On " },
        { type: "text", text: "it." },
        { type: "tool", id: "c1", name: "write_node", input: { name: "nums" } },
        { type: "tool_result", id: "c1", name: "write_node", ok: true, summary: "{}", node: "nums" },
        { type: "tool", id: "c2", name: "run_node", input: { name: "nums" } },
        { type: "error", error: "Overloaded" },
        { type: "stopped" },
        { type: "user", text: "again" },
      ]),
    ).toEqual([
      { kind: "user", text: "make a node" },
      { kind: "ai", text: "On it." },
      { kind: "tool", id: "c1", name: "write_node", input: { name: "nums" }, ok: true, summary: "{}", node: "nums" },
      { kind: "tool", id: "c2", name: "run_node", input: { name: "nums" } },
      { kind: "error", text: "Overloaded" },
      { kind: "stopped" },
      { kind: "user", text: "again" },
    ]);
  });

  it("keeps a result whose call it never saw, and skips unknown events", () => {
    expect(
      itemsOf([
        { type: "tool_result", id: "x", name: "read_node", ok: false, summary: "not found" },
        { type: "thinking" } as never,
      ]),
    ).toEqual([{ kind: "tool", id: "x", name: "read_node", ok: false, summary: "not found", node: undefined }]);
  });
});

describe("blocks", () => {
  const shown = { id: "b1", title: "Sales", sql: "select 1", chart: null, at: 1 };
  const result = (id: string, name: string, over = {}) => ({ type: "tool_result" as const, id, name, ok: true, summary: "{}", ...over });

  it("lists the steps together, and puts what one showed where it was shown", () => {
    const items = itemsOf([
      { type: "tool", id: "c1", name: "list_nodes" },
      result("c1", "list_nodes"),
      { type: "tool", id: "c2", name: "query_data" },
      result("c2", "query_data"),
      { type: "tool", id: "c3", name: "show", input: { title: "Sales" } },
      result("c3", "show", { shown }),
      { type: "text", text: "They rose." },
    ]);
    const drawn = blocks(items);
    expect(drawn.map((b) => b.kind)).toEqual(["tools", "shown", "ai"]);
    expect(drawn[0]).toMatchObject({ tools: [{ id: "c1" }, { id: "c2" }] });
    expect(drawn[1]).toEqual({ kind: "shown", shown });
  });

  it("keeps one that could not be shown among the steps", () => {
    const items = itemsOf([{ type: "tool", id: "c1", name: "show" }, result("c1", "show", { ok: false })]);
    expect(blocks(items).map((b) => b.kind)).toEqual(["tools"]);
  });
});

it("keeps one chat per project", () => {
  expect(chatKey("/api")).not.toEqual(chatKey("/p/a/api"));
});

describe("usage", () => {
  const one = { input_tokens: 12000, output_tokens: 300, cache_read_tokens: 9000, cache_write_tokens: 100 };

  it("adds up a saved conversation, and says nothing for one without any", () => {
    expect(usageOf([{ type: "user", text: "hi" }])).toBeNull();
    const sum = usageOf([{ type: "usage", ...one }, { type: "user", text: "again" }, { type: "usage", ...one, cost: 0.02 }]);
    expect(sum).toEqual({ input_tokens: 24000, output_tokens: 600, cache_read_tokens: 18000, cache_write_tokens: 200, cost: 0.02 });
  });

  it("reads as one line, with the cost only where there is one", () => {
    expect(usageText(one).line).toBe("12.3K tokens");
    expect(usageText({ ...one, cost: 0 }).rows).toHaveLength(3);
    expect(usageText({ ...one, cost: 0.004 }).line).toBe("12.3K tokens · under $0.01");
    expect(usageText({ ...one, cost: 0.126 }).rows).toContainEqual(["Cost", "$0.13"]);
    expect(usageText(one).rows[1]).toEqual(["Of that, from its cache", "9,000 (75%)"]);
  });
});
