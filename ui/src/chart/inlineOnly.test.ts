import { describe, expect, it, vi } from "vitest";
import * as vega from "vega";
import * as vegaLite from "vega-lite";
import { inlineOnly, REFUSED } from "./inlineOnly";

type Loader = ReturnType<typeof vega.loader>;

async function draw(spec: vegaLite.TopLevelSpec, loader: Loader = inlineOnly(vega.loader())) {
  const view = new vega.View(vega.parse(vegaLite.compile(spec).spec), { renderer: "none", loader });
  try {
    await view.runAsync();
    return view.data("source_0") as { x: number }[];
  } finally {
    view.finalize();
  }
}

// A loader whose network answers with one row, so a load that happens shows.
const answering = () => Object.assign(vega.loader(), { http: vi.fn(async () => '[{"x": 5}]') });

describe("inlineOnly", () => {
  it("draws a chart's inline rows", async () => {
    const rows = await draw({ data: { values: [{ x: 1 }, { x: 2 }] }, mark: "point", encoding: { x: { field: "x", type: "quantitative" } } });
    expect(rows.map((r) => r.x)).toEqual([1, 2]);
  });

  it("loads nothing a spec names", async () => {
    const spec: vegaLite.TopLevelSpec = {
      data: { url: "https://elsewhere.test/rows.json" },
      mark: "point",
      encoding: { x: { field: "x", type: "quantitative" } },
    };
    // Vega's own loader would fetch it; this one draws nothing instead.
    expect((await draw(spec, answering())).map((r) => r.x)).toEqual([5]);
    expect(await draw(spec, inlineOnly(answering()))).toEqual([]);
    const loader = inlineOnly(answering());
    await expect(loader.load("https://elsewhere.test/rows.json")).rejects.toThrow(REFUSED);
    await expect(loader.load("/api/project")).rejects.toThrow(REFUSED);
    await expect(loader.sanitize("https://elsewhere.test/a.png", { context: "image" })).rejects.toThrow(REFUSED);
  });

  it("still opens links and draws data: images", async () => {
    const loader = inlineOnly(vega.loader());
    await expect(loader.sanitize("https://example.com/", { context: "href" })).resolves.toMatchObject({ href: "https://example.com/" });
    await expect(loader.sanitize("data:image/png;base64,AAAA", { context: "image" })).resolves.toMatchObject({ href: "data:image/png;base64,AAAA" });
  });
});
