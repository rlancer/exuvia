import { describe, expect, it } from "vitest";
import { acceptQueries, dataTables, findTable, firstRows, isTableNode, jsonParts, newQuery, nextName, shownValue, withQuery, type SavedQuery } from "./dataQueries";
import type { GraphNode } from "./api";

const q = (id: string, name: string, sql = "select 1", ran: string | null = null): SavedQuery => ({ id, name, sql, ran });

describe("dataQueries", () => {
  it("keeps only what is a query", () => {
    expect(acceptQueries("nope")).toBeUndefined();
    expect(acceptQueries([q("a", "A"), { id: "b" }, null, q("c", "C", "x", "x")])).toEqual([q("a", "A"), q("c", "C", "x", "x")]);
  });

  it("names a new query after the highest number taken", () => {
    expect(nextName([])).toBe("Query 1");
    expect(nextName([q("a", "Query 1"), q("b", "returns"), q("c", "Query 4")])).toBe("Query 5");
    expect(nextName([q("a", "Query one")])).toBe("Query 1");
  });

  it("makes a query not run yet, with an id of its own", () => {
    const a = newQuery([], "select 1");
    const b = newQuery([a], "select 2", "returns");
    expect(a).toMatchObject({ name: "Query 1", sql: "select 1", ran: null });
    expect(b.name).toBe("returns");
    expect(a.id).not.toBe(b.id);
  });

  it("changes one query", () => {
    const all = [q("a", "A"), q("b", "B")];
    expect(withQuery(all, "b", { ran: "select 1" })).toEqual([q("a", "A"), q("b", "B", "select 1", "select 1")]);
    expect(firstRows("returns")).toBe("select * from returns limit 100");
  });

  it("lists the nodes whose output is a table, or holds one", () => {
    expect(isTableNode({ output_kind: "table", schema: null })).toBe(true);
    expect(isTableNode({ output_kind: "json", schema: null })).toBe(false);
    expect(isTableNode({ output_kind: null, schema: null })).toBe(false);
    expect(isTableNode({ output_kind: "multi", schema: [{ name: "a", type: "json" }] })).toBe(false);
    expect(isTableNode({ output_kind: "multi", schema: [{ name: "a", type: "json" }, { name: "b", type: "table" }] })).toBe(true);
  });

  it("shows a column's least and greatest as a person reads them", () => {
    expect(shownValue(null)).toBe("–");
    expect(shownValue(2026)).toBe("2026");
    expect(shownValue("2025-01-02T00:00:00")).toBe("2025-01-02");
    expect(shownValue("2025-01-02T13:45:10.000Z")).toBe("2025-01-02 13:45:10");
    expect(shownValue("2025-01-02T13:45:10+02:00")).toBe("2025-01-02T13:45:10+02:00");
    expect(shownValue("AAPL")).toBe("AAPL");
    expect(shownValue("x".repeat(50))).toBe(`${"x".repeat(39)}…`);
  });
});

describe("dataTables", () => {
  const node = (name: string, output_kind: GraphNode["output_kind"], schema: GraphNode["schema"] = null, rows: number | null = null) =>
    ({ name, output_kind, schema, rows }) as GraphNode;
  const returns = node("returns", "table", [{ name: "r", type: "double" }], 30);
  const fit = node("fit", "multi", [
    { name: "metrics", type: "json", rows: null },
    { name: "coefs", type: "table", rows: 50 },
    { name: "preds", type: "table", rows: 1000 },
  ]);
  const nodes = [returns, node("info", "json"), fit, node("later", null)];
  const tables = dataTables(nodes);

  it("lists each table by its name in SQL: a node's, and each table output of a node with several", () => {
    expect(tables.map((t) => [t.key, t.part, t.rows])).toEqual([
      ["returns", null, 30],
      ["fit.coefs", "coefs", 50],
      ["fit.preds", "preds", 1000],
    ]);
  });

  it("finds a table by its key, or a node's first table by the node's name", () => {
    expect(findTable(tables, "fit.preds")?.key).toBe("fit.preds");
    expect(findTable(tables, "fit")?.key).toBe("fit.coefs");
    expect(findTable(tables, "returns")?.key).toBe("returns");
    expect(findTable(tables, "info")).toBeNull();
    expect(findTable(tables, "fit.metrics")).toBeNull();
  });

  it("names a node's JSON outputs", () => {
    expect(jsonParts(fit)).toEqual(["metrics"]);
    expect(jsonParts(returns)).toEqual([]);
  });
});
