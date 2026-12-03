import { describe, expect, it } from "vitest";
import { score, search, type Command, type Group } from "./commands";

const cmd = (id: string, label: string, group: Group, more: Partial<Command> = {}): Command => ({ id, label, group, run: () => {}, ...more });

const ALL: Command[] = [
  cmd("node:rolling_vol", "rolling_vol", "Nodes", { detail: "21-day rolling volatility", keywords: ["risk"] }),
  cmd("node:prices", "prices", "Nodes", { keywords: ["market"] }),
  cmd("go:views", "Views", "Go to"),
  cmd("new-node", "New node", "Actions"),
  cmd("view:vol_board", "Volatility board", "Views", { keywords: ["vol_board"] }),
  cmd("doc:README", "Volatility research", "Docs", { detail: "README.md" }),
];

const ids = (q: string) => search(ALL, q).map((c) => c.id);

describe("command search", () => {
  it("lists everything by section with nothing typed", () => {
    expect(ids("")).toEqual(["new-node", "go:views", "node:rolling_vol", "node:prices", "view:vol_board", "doc:README"]);
    expect(ids("   ")).toHaveLength(ALL.length);
  });

  it("puts a label that starts with the query first", () => {
    expect(ids("vol")[0]).toBe("view:vol_board");
    expect(ids("pri")).toEqual(["node:prices"]);
  });

  it("finds a word inside a label before a match anywhere", () => {
    expect(score({ label: "rolling_vol" }, "vol")).toBe(1);
    expect(score({ label: "New node" }, "node")).toBe(1);
    expect(score({ label: "prices" }, "ice")).toBe(2);
  });

  it("finds by keywords and detail, after the label", () => {
    expect(ids("risk")).toEqual(["node:rolling_vol"]);
    expect(ids("readme")).toEqual(["doc:README"]);
    expect(ids("vol")).toEqual(["view:vol_board", "doc:README", "node:rolling_vol"]);
  });

  it("needs every word typed, in any order", () => {
    expect(ids("node new")).toEqual(["new-node"]);
    expect(ids("new market")).toEqual([]);
  });

  it("ignores case", () => {
    expect(ids("VOLATILITY")).toEqual(["view:vol_board", "doc:README", "node:rolling_vol"]);
  });

  it("finds nothing for what nothing holds", () => {
    expect(ids("zzz")).toEqual([]);
  });
});

describe("command search with sections of its own", () => {
  const more: Command[] = [
    cmd("project:a", "alpha", "Projects"),
    cmd("project:b", "beta", "Projects", { isTypedOnly: true }),
    cmd("go:home", "All projects", "Go to"),
    cmd("theme", "Dark theme", "Actions"),
  ];
  const find = (q: string, order?: readonly Group[]) => search(more, q, order).map((c) => c.id);

  it("leaves out what is listed only once something is typed", () => {
    expect(find("")).toEqual(["theme", "go:home", "project:a"]);
    expect(find("beta")).toEqual(["project:b"]);
  });

  it("lists the sections in the order given, then the rest in their usual order", () => {
    expect(find("", ["Projects"])).toEqual(["project:a", "theme", "go:home"]);
  });
});
