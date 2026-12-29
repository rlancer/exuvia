import { describe, expect, it } from "vitest";
import { agentPlaceholder, agentSuggestions, answeredText, approvedText, blocks, chatKey, itemsOf, requestsOf, usageOf, usageText, type Asked, type AskedEnv, type SavedEvent } from "./chat";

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

describe("what the agent asks", () => {
  const env: AskedEnv = { id: "a1", kind: "env", name: "LIMIT", value: "10", current: "5", reason: "more rows", at: 1 };
  const asks = (id: string, asked: Asked): SavedEvent[] => [
    { type: "tool", id, name: "ask" },
    { type: "tool_result", id, name: "ask", ok: true, asked },
  ];

  it("draws a request once: asked for again unchanged, it is a step", () => {
    const items = itemsOf([
      { type: "user", text: "raise it" },
      ...asks("c1", env),
      ...asks("c2", { ...env, id: "a2" }),
      { type: "user", text: "more" },
      ...asks("c3", { ...env, id: "a3", value: "20", at: 2 }),
    ]);
    expect(blocks(items).map((b) => b.kind)).toEqual(["user", "request", "tools", "user", "request"]);
    expect(requestsOf(items).map((a) => a.id)).toEqual(["a1", "a2", "a3"]);
    expect(requestsOf(items, true).map((a) => a.id)).toEqual(["a3"]);
  });

  it("answers a choice with the message after it", () => {
    const events = asks("c1", { id: "q1", kind: "choice", question: "Which period?", options: ["By month", "By week"] });
    expect(blocks(itemsOf(events))[0]).not.toHaveProperty("reply");
    const drawn = blocks(itemsOf([...events, { type: "user", text: "By week" }, { type: "user", text: "please" }]));
    expect(drawn[0]).toMatchObject({ kind: "choice", reply: "By week" });
    expect(requestsOf(itemsOf(events))).toEqual([]);
  });

  it("says what became of a request", () => {
    const ago = () => "2m ago";
    expect(answeredText(env, { status: "approved", by: "Ada", at: 5 }, ago)).toBe("Approved 2m ago by Ada");
    expect(answeredText(env, { status: "declined", by: null, at: 5 }, ago)).toBe("Declined 2m ago");
    expect(answeredText(env, { status: "set" }, ago)).toBe("LIMIT has this value now");
    expect(answeredText(env, { status: "gone" }, ago)).toMatch(/^No longer waiting/);
    expect(approvedText(env)).toBe("I approved the change to LIMIT.");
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

describe("agentSuggestions and agentPlaceholder", () => {
  it("offers read and run prompts on a locked project instead of code edits", () => {
    const lockedNode = agentSuggestions({ hasNodes: true, canEdit: false, canRun: true, view: null, node: "orders" });
    expect(lockedNode.some((s) => /Add a chart|Build a node/.test(s))).toBe(false);
    expect(lockedNode.some((s) => /Run orders/.test(s))).toBe(true);

    const lockedProject = agentSuggestions({ hasNodes: true, canEdit: false, canRun: true, view: null, node: null });
    expect(lockedProject.some((s) => /Add a check|Schedule/.test(s))).toBe(false);
    expect(lockedProject.some((s) => /stale/.test(s))).toBe(true);

    const unlockedNode = agentSuggestions({ hasNodes: true, canEdit: true, canRun: true, view: null, node: "orders" });
    expect(unlockedNode.some((s) => /Add a chart to orders/.test(s))).toBe(true);

    expect(agentPlaceholder({ hasNodes: true, canEdit: false, canRun: true, view: false })).toMatch(/data|run/i);
    expect(agentPlaceholder({ hasNodes: true, canEdit: false, canRun: true, view: false })).not.toMatch(/fix|build/i);
    expect(agentPlaceholder({ hasNodes: true, canEdit: true, canRun: true, view: false })).toMatch(/fix/i);
    expect(agentPlaceholder({ hasNodes: true, canEdit: false, canRun: true, view: true })).toBe("Ask about this view…");
  });

  it("offers a viewer nothing that runs or changes a node", () => {
    for (const node of ["orders", null]) {
      const viewer = agentSuggestions({ hasNodes: true, canEdit: false, canRun: false, view: null, node });
      expect(viewer).toHaveLength(3);
      expect(viewer.some((s) => /^(Run|Add|Build|Schedule)/.test(s))).toBe(false);
    }
    expect(agentPlaceholder({ hasNodes: true, canEdit: false, canRun: false, view: false })).not.toMatch(/run|fix|build/i);
  });
});
