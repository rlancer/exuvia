import { describe, expect, test } from "vitest";
import { stepDetail, toolLabel, type ToolStep } from "./toolWords";

const step = (name: string, over: Partial<ToolStep> = {}): ToolStep => ({ kind: "tool", id: "1", name, ...over });

describe("the agent's steps in words", () => {
  test("a step says what it is doing, then what it did", () => {
    expect(toolLabel(step("write_node"))).toBe("writing a node");
    expect(toolLabel(step("write_node", { input: { name: "prices", lines: 24 } }))).toBe("writing prices · 24 lines");
    expect(toolLabel(step("write_node", { input: { name: "prices", lines: 24 }, ok: true }))).toBe("wrote prices · 24 lines");
    expect(toolLabel(step("read_node", { input: { name: "prices" } }))).toBe("reading prices");
    expect(toolLabel(step("list_nodes"))).toBe("looking at the graph");
    expect(toolLabel(step("read"))).toBe("looking at the project");
    expect(toolLabel(step("list_nodes", { ok: true }))).toBe("looked at the graph");
  });

  test("a run says its rows, or that it failed", () => {
    const input = { name: "prices" };
    expect(toolLabel(step("run_node", { input }))).toBe("running prices");
    expect(toolLabel(step("run_node", { input, ok: true, summary: '{"rows": 1200, "head": [{"a"' }))).toBe("ran prices · 1,200 rows");
    expect(toolLabel(step("run_node", { input, ok: false, summary: "{}" }))).toBe("ran prices · failed");
  });

  test("a tool's own name is not what a person reads", () => {
    expect(toolLabel(step("list_packages", { ok: true }))).toBe("looked at the packages");
    expect(toolLabel(step("request_secret", { input: { name: "API_KEY" }, ok: true }))).toBe("asked for the secret API_KEY");
    expect(toolLabel(step("request_packages", { input: { packages: ["scipy", "humanize"] }, ok: true }))).toBe("asked for the package scipy, humanize");
    expect(toolLabel(step("edit_view_file", { input: { name: "sales", path: "App.tsx" }, ok: true }))).toBe("edited sales/App.tsx");
    expect(toolLabel(step("show", { input: { title: "Sales by month", chart: true } }))).toBe("drawing a chart: Sales by month");
    expect(toolLabel(step("show", { ok: false, input: { title: "Sales", chart: false } }))).toBe("drew a table: Sales · failed");
    expect(toolLabel(step("show", { ok: true, input: { title: "Sales", chart: false, view: "board" } }))).toBe("showed the view board");
    expect(toolLabel(step("tracker__find_issue", { ok: true }))).toBe("tracker: find_issue");
    expect(toolLabel(step("brand_new"))).toBe("brand new");
  });

  test("a failed step shows its error, not the JSON around it", () => {
    expect(stepDetail(step("run_node", { ok: false, summary: '{"runs":{"a":"failed"},"error":"KeyError: \\"price\\"","log_tail":"Trace' }))).toBe('KeyError: "price"');
    expect(stepDetail(step("run_node", { ok: false, summary: "no such node" }))).toBe("no such node");
    expect(stepDetail(step("run_node", { ok: true, summary: '{"rows":3}' }))).toBe('{"rows":3}');
  });
});
