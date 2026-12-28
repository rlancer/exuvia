import { describe, expect, it } from "vitest";
import { format, landing, parse, routeOf, type Route } from "./route";

const ROUTES: Route[] = [
  { page: "graph" },
  { page: "notebook", node: null },
  { page: "notebook", node: "rolling_vol" },
  { page: "views", view: null },
  { page: "views", view: "vol_board" },
  { page: "data", table: null },
  { page: "data", table: "returns" },
  { page: "data", table: "contracts/Q1 rates (2).xlsx" },
  { page: "data", table: "contracts/50% & more#1.pdf" },
  { page: "sources", source: null },
  { page: "sources", source: "public_s3" },
  { page: "sources", source: "acme-oauth" },
  { page: "docs", doc: null },
  { page: "docs", doc: "plan" },
  { page: "docs", doc: "README" },
  { page: "docs", doc: "research/notes" },
  { page: "timeline", node: null },
  { page: "timeline", node: "vol_alerts" },
  { page: "history" },
  { page: "settings" },
  { page: "schedule" },
  { page: "storage" },
  { page: "file", path: "nodes/prices.py" },
  { page: "file", path: "views/board/App.tsx" },
  { page: "file", path: "lib/my helpers/données.py" },
  { page: "env", name: null },
  { page: "env", name: "OPENAI_API_KEY" },
];

describe("route", () => {
  it("reads back every address it writes", () => {
    for (const r of ROUTES) expect(parse(format(r)), format(r)).toEqual(r);
  });

  it("writes back every address it reads, as written", () => {
    for (const h of ["#notebook", "#notebook/prices", "#views", "#views/board", "#data", "#data/returns", "#data/fit.coefs", "#data/contracts/a%20b.pdf", "#sources", "#sources/public_s3", "#sources/acme-oauth", "#docs", "#docs/plan", "#docs/research/notes", "#timeline", "#timeline/vol_alerts", "#history", "#settings", "#schedule", "#storage", "#files/nodes/a.sql", "#files/lib/x%20y.py", "#env", "#env=TOKEN"])
      expect(format(parse(h))).toBe(h);
  });

  it("takes anything else as the graph", () => {
    for (const h of ["", "#", "#nope", "#notebook/Bad-Name", "#views/a/b", "#files/%E0%A4%A", "#env=1X", "#files/", "#docs/../x", "#docs/a b", "#timeline/Bad-Name", "#data/Bad-Name", "#data/a.b/c", "#data/a.b.c", "#data/a.", "#data/a.B", "#sources/Bad", "#sources/a/b"]) expect(parse(h)).toEqual({ page: "graph" });
    expect(format({ page: "graph" })).toBe("");
  });

  it("accepts an address with or without its #", () => {
    expect(parse("notebook/a")).toEqual({ page: "notebook", node: "a" });
  });
});

describe("landing", () => {
  it("opens a file where it lives", () => {
    expect(landing(parse("#files/nodes/prices.py"))).toEqual({ mode: "graph", node: "prices" });
    expect(landing(parse("#files/nodes/sector_summary.sql"))).toEqual({ mode: "graph", node: "sector_summary" });
    expect(landing(parse("#files/views/board/App.tsx"))).toEqual({ mode: "views", view: { view: "board", file: "App.tsx" } });
    expect(landing(parse("#files/lib/util.py"))).toEqual({ mode: "helper", helper: "lib/util.py" });
    expect(landing(parse("#files/README.md"))).toEqual({ mode: "doc", doc: "README.md" });
    expect(landing(parse("#files/docs/research/notes.md"))).toEqual({ mode: "doc", doc: "docs/research/notes.md" });
    expect(landing(parse("#docs/plan"))).toEqual({ mode: "doc", doc: "docs/plan.md" });
    expect(landing(parse("#docs/README"))).toEqual({ mode: "doc", doc: "README.md" });
    expect(landing(parse("#docs"))).toEqual({ mode: "doc" });
    expect(landing(parse("#timeline"))).toEqual({ mode: "timeline" });
    expect(landing(parse("#timeline/vol_alerts"))).toEqual({ mode: "timeline", timelineNode: "vol_alerts" });
    expect(routeOf("timeline", null, null, "vol_alerts")).toEqual({ page: "timeline", node: "vol_alerts" });
    expect(landing(parse("#data"))).toEqual({ mode: "data" });
    expect(landing(parse("#data/returns"))).toEqual({ mode: "data", table: "returns" });
    expect(landing(parse("#sources"))).toEqual({ mode: "data", source: "" });
    expect(landing(parse("#sources/public_s3"))).toEqual({ mode: "data", source: "public_s3" });
    expect(routeOf("data", null, null, null, "returns")).toEqual({ page: "data", table: "returns" });
    expect(routeOf("data", null)).toEqual({ page: "data", table: null });
    expect(routeOf("data", null, null, null, null, "")).toEqual({ page: "sources", source: null });
    expect(routeOf("data", null, null, null, null, "public_s3")).toEqual({ page: "sources", source: "public_s3" });
    expect(landing(parse("#files/AGENTS.md"))).toEqual({ mode: "graph" });
    expect(landing(parse("#files/docs/../x.md"))).toEqual({ mode: "graph" });
  });

  it("opens the notebook on a cell, a view rendered, and the other pages", () => {
    expect(landing(parse("#notebook/vol"))).toEqual({ mode: "graph", layout: "notebook", node: "vol" });
    expect(landing(parse("#notebook"))).toEqual({ mode: "graph", layout: "notebook" });
    expect(landing(parse("#views/board"))).toEqual({ mode: "views", view: { view: "board" } });
    expect(landing(parse("#views"))).toEqual({ mode: "views" });
    expect(landing(parse("#history"))).toEqual({ mode: "history" });
    expect(landing(parse("#settings"))).toEqual({ mode: "settings" });
    expect(landing(parse("#schedule"))).toEqual({ mode: "schedule" });
    expect(landing(parse("#storage"))).toEqual({ mode: "storage" });
    expect(landing(parse("#env=X"))).toEqual({ mode: "graph" });
    expect(landing(parse(""))).toEqual({ mode: "graph" });
  });

  it("leaves each mode at its address", () => {
    expect(format(routeOf("views", null))).toBe("#views");
    expect(format(routeOf("history", null))).toBe("#history");
    expect(format(routeOf("settings", null))).toBe("#settings");
    expect(format(routeOf("schedule", null))).toBe("#schedule");
    expect(format(routeOf("storage", null))).toBe("#storage");
    expect(format(routeOf("helper", "lib/a b.py"))).toBe("#files/lib/a%20b.py");
    expect(format(routeOf("helper", null))).toBe("");
    expect(format(routeOf("doc", "lib/x.py", "docs/plan.md"))).toBe("#docs/plan");
    expect(format(routeOf("doc", null, "README.md"))).toBe("#docs/README");
    expect(format(routeOf("doc", null))).toBe("#docs");
    expect(format(routeOf("graph", "lib/x.py"))).toBe("");
  });
});
