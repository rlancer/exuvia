import { afterEach, beforeEach, describe, expect, it } from "vitest";
import * as vega from "vega";
import * as vegaLite from "vega-lite";
import { dayFormat } from "./localDates";

const values = [
  { month: "2026-01-01", revenue: 3 },
  { month: "2026-02-01", revenue: 5 },
];
const bars = { mark: "bar", encoding: { x: { field: "month", type: "temporal", timeUnit: "yearmonth" }, y: { field: "revenue", type: "quantitative" } } };

/** What the x axis starts at, as local year and month, drawn with the format or without it. */
async function firstMonth(format: ReturnType<typeof dayFormat>) {
  const spec = { ...bars, data: { values, ...(format && { format }) } } as vegaLite.TopLevelSpec;
  const view = new vega.View(vega.parse(vegaLite.compile(spec).spec), { renderer: "none" });
  try {
    await view.runAsync();
    const at = new Date((view.scale("x") as unknown as { domain(): number[] }).domain()[0]);
    return `${at.getFullYear()}-${at.getMonth() + 1}`;
  } finally {
    view.finalize();
  }
}

describe("dayFormat", () => {
  const zone = process.env.TZ;
  beforeEach(() => void (process.env.TZ = "America/New_York"));
  afterEach(() => {
    if (zone === undefined) delete process.env.TZ;
    else process.env.TZ = zone;
  });

  it("keeps a month's bar in its month west of Greenwich", async () => {
    expect(await firstMonth(undefined)).toBe("2025-12"); // what Vega does by itself
    expect(await firstMonth(dayFormat(bars, values))).toBe("2026-1");
  });

  it("reads dates in a layer and in a transform", () => {
    const parse = { month: "date:'%Y-%m-%d'" };
    expect(dayFormat({ layer: [bars] }, values)).toEqual({ parse });
    expect(dayFormat({ transform: [{ timeUnit: "year", field: "month", as: "y" }], mark: "bar" }, values)).toEqual({ parse });
  });

  it("leaves alone what is no date on a time axis", () => {
    const x = (def: object) => ({ mark: "bar", encoding: { x: { field: "month", ...def } } });
    expect(dayFormat(x({ type: "ordinal" }), values)).toBeUndefined();
    expect(dayFormat(x({ type: "temporal" }), [{ month: "2026-01-01T09:30:00" }])).toBeUndefined();
    expect(dayFormat(x({ type: "temporal", timeUnit: "utcyearmonth" }), values)).toBeUndefined();
    expect(dayFormat({ ...x({ type: "temporal" }), transform: [{ calculate: "substring(datum.month, 0, 7)", as: "m" }] }, values)).toBeUndefined();
  });
});
