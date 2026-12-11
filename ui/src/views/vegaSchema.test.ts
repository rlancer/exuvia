import { describe, expect, it } from "vitest";
import { VEGA_LITE_SCHEMA, onBundledVegaLite } from "./vegaSchema";

describe("onBundledVegaLite", () => {
  it("names the bundled Vega-Lite in place of 5", () => {
    for (const v5 of ["https://vega.github.io/schema/vega-lite/v5.json", "https://vega.github.io/schema/vega-lite/v5.20.1.json"]) {
      const spec = { $schema: v5, mark: "bar" };
      expect(onBundledVegaLite(spec)).toEqual({ $schema: VEGA_LITE_SCHEMA, mark: "bar" });
      expect(spec.$schema).toBe(v5); // the view's own object is left alone
    }
  });

  it("leaves other specs as they are", () => {
    const vega = { $schema: "https://vega.github.io/schema/vega/v5.json" };
    expect(onBundledVegaLite(vega)).toBe(vega);
    const none = { mark: "line" };
    expect(onBundledVegaLite(none)).toBe(none);
    expect(onBundledVegaLite("chart.json")).toBe("chart.json");
  });
});
