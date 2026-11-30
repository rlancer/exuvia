import { describe, expect, it } from "vitest";
import { ident, placeOf, scopeOf, sqlCompletions, tokenize, type SqlCatalog } from "./sqlComplete";

const catalog: SqlCatalog = {
  tables: [
    { schema: null, name: "prices", columns: [{ name: "ticker", type: "VARCHAR" }, { name: "close", type: "DOUBLE" }] },
    { schema: null, name: "universe", columns: [{ name: "ticker", type: "VARCHAR" }, { name: "sector", type: "VARCHAR" }] },
    { schema: "fit", name: "coefs", columns: [{ name: "k", type: "BIGINT" }, { name: "Order", type: "BIGINT" }] },
  ],
  dictionary: {
    functions: [
      { name: "sum", kind: "aggregate", signatures: ["sum(arg DECIMAL) → DECIMAL"], description: "Sum.", example: "sum(A)" },
      { name: "strftime", kind: "scalar", signatures: ["strftime(data DATE, format VARCHAR) → VARCHAR"], description: null, example: null },
      { name: "range", kind: "table", signatures: ["range(start BIGINT, stop BIGINT)"], description: null, example: null },
      { name: "row_number", kind: "window", signatures: ["row_number() → BIGINT"], description: null, example: null },
    ],
    keywords: ["and", "from", "group", "select", "summarize", "where"],
    reserved: ["and", "from", "group", "order", "select", "where"],
    types: ["bigint", "date", "varchar"],
  },
};

/** The labels offered with the cursor at `|`, best first as the boosts rank them (ties by label). */
function labels(sql: string, explicit = false): string[] | null {
  const pos = sql.indexOf("|");
  const r = sqlCompletions(sql.replace("|", ""), pos, explicit, catalog);
  if (!r) return null;
  return [...r.options]
    .sort((a, b) => (b.boost ?? 0) - (a.boost ?? 0) || a.label.localeCompare(b.label))
    .map((o) => o.label);
}

describe("tokenize", () => {
  it("reads words, quoted names, strings, comments and casts", () => {
    const t = tokenize(`select "Big ""x""", 'it''s' -- note\nfrom t::int /* c */`);
    expect(t.map((x) => [x.kind, x.text])).toEqual([
      ["word", "select"], ["quoted", 'Big "x"'], ["punct", ","], ["string", ""], ["comment", ""],
      ["word", "from"], ["word", "t"], ["punct", "::"], ["word", "int"], ["comment", ""],
    ]);
  });
});

describe("scopeOf", () => {
  it("finds the tables a statement reads, their aliases and its CTEs", () => {
    const s = scopeOf(tokenize("with w as (select 1) select * from prices p, universe as u join fit.coefs c on true where x"));
    expect(s.tables).toEqual(["prices", "universe", "fit.coefs"]);
    expect(s.names.get("p")).toBe("prices");
    expect(s.names.get("u")).toBe("universe");
    expect(s.names.get("c")).toBe("fit.coefs");
    expect(s.names.get("coefs")).toBe("fit.coefs");
    expect(s.names.has("where")).toBe(false);
    expect(s.ctes).toEqual(["w"]);
  });
});

describe("placeOf", () => {
  const at = (sql: string) => placeOf(tokenize(sql));
  it("tells a table's place from an expression's, a type's and a table's end", () => {
    expect(at("select * from ")).toBe("table");
    expect(at("select * from a join ")).toBe("table");
    expect(at("select * from a, ")).toBe("table");
    expect(at("select a, ")).toBe("expr");
    expect(at("select * from a ")).toBe("afterTable");
    expect(at("select * from (select 1) ")).toBe("afterTable");
    expect(at("select * from a where ")).toBe("expr");
    expect(at("select x::")).toBe("type");
    expect(at("select cast(x as ")).toBe("type");
    expect(at("select count(x) as ")).toBe("expr");
    expect(at("select * from a where b in (select c from d) and ")).toBe("expr");
  });
});

describe("sqlCompletions", () => {
  it("offers the statement's columns first in an expression", () => {
    const got = labels("select cl| from prices")!;
    expect(got.slice(0, 2)).toEqual(["close", "ticker"]);
    expect(got).not.toContain("sector"); // universe is not read
    expect(got).toContain("sum");
  });

  it("offers every table's columns while the statement reads none", () => {
    expect(labels("select s|")).toContain("sector");
  });

  it("names each table a column is in once", () => {
    const r = sqlCompletions("select t from prices join prices q using (ticker)", 8, false, catalog)!;
    expect(r.options.find((o) => o.label === "ticker")!.detail).toBe("VARCHAR · prices");
  });

  it("offers tables after from and join, and the parts of a node with several as its schema", () => {
    const got = labels("select * from p|")!;
    expect(got.slice(0, 3)).toEqual(["fit", "prices", "universe"]);
    expect(got).toContain("range");
    expect(got).not.toContain("sum");
    expect(labels("select * from fit.|")).toEqual(["coefs"]);
  });

  it("offers a table's or an alias's columns after a dot", () => {
    expect(labels("select p.| from prices p")).toEqual(["ticker", "close"]);
    expect(labels("select u.s| from prices p join universe u using (ticker)")).toEqual(["ticker", "sector"]);
    expect(labels("select prices.| from prices")).toEqual(["ticker", "close"]);
    expect(labels("select c.| from fit.coefs c")).toEqual(["k", "Order"]);
  });

  it("offers clause keywords after a table, each once", () => {
    const got = labels("select * from prices w|")!;
    expect(got.slice(0, 3)).toEqual(["as", "asof join", "cross join"]);
    expect(got.filter((l) => l === "where")).toHaveLength(1);
  });

  it("offers what a statement starts with at its start, after a semicolon too", () => {
    expect(labels("sel|")![0]).toBe("create");
    expect(labels("select 1; sel|")).toContain("select");
  });

  it("offers types after :: and cast(… as", () => {
    expect(labels("select x::v|")).toEqual(["bigint", "date", "varchar"]);
    expect(labels("select cast(x as |", true)).toEqual(["bigint", "date", "varchar"]);
  });

  it("writes keywords in the case being typed", () => {
    expect(labels("SELECT * FROM prices WH|")).toContain("WHERE");
    expect(labels("select * from prices wh|")).toContain("where");
  });

  it("quotes a name that needs it", () => {
    const r = sqlCompletions("select c.O from fit.coefs c", 10, false, catalog)!;
    expect(r.options.find((o) => o.label === "Order")!.apply).toBe('"Order"');
    expect(ident("close", new Set(["select"]))).toBe("close");
    expect(ident("select", new Set(["select"]))).toBe('"select"');
    expect(ident("a b", new Set())).toBe('"a b"');
  });

  it("completes a name begun in double quotes with its closing quote, and names only", () => {
    const sql = 'select "cl from prices';
    const r = sqlCompletions(sql, 10, false, catalog)!;
    expect(r.from).toBe(8);
    expect(r.options.every((o) => o.type === "property" || o.type === "class" || o.type === "namespace")).toBe(true);
    expect(r.options.find((o) => o.label === "close")!.apply).toBe('close"');
  });

  it("stays shut in strings and comments, and with nothing typed unless asked", () => {
    expect(labels("select 'pr|")).toBeNull();
    expect(labels("select 'a''|")).toBeNull();
    expect(labels("-- from pr|")).toBeNull();
    expect(labels("/* pr| */ select")).toBeNull();
    expect(labels("select 'a' |")).toBeNull();
    expect(labels("select 'a' |", true)).not.toBeNull();
    expect(labels("select 'a'|", true)).not.toBeNull();
    expect(labels("-- note\nsel|")).toContain("select");
    expect(labels("select 12|")).toBeNull();
  });
});
