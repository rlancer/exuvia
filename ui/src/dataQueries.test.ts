import { describe, expect, it } from "vitest";
import { acceptQueries, firstRows, isTableNode, newQuery, nextName, shownValue, withQuery, type SavedQuery } from "./dataQueries";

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
    expect(shownValue("2025-01-02T00:00:00")).toBe("2025-01-02");
    expect(shownValue("2025-01-02T13:45:10.000Z")).toBe("2025-01-02 13:45:10");
    expect(shownValue("2025-01-02T13:45:10+02:00")).toBe("2025-01-02T13:45:10+02:00");
    expect(shownValue("AAPL")).toBe("AAPL");
    expect(shownValue("x".repeat(50))).toBe(`${"x".repeat(39)}…`);
  });
});
