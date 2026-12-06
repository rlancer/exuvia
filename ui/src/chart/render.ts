// Draws one Vega-Lite chart as a PNG, for the email renderer (exuvia/render.py):
// the renderer's headless browser loads this script into a blank page and calls
// `exuviaChart(spec, scale)`, which answers with the picture as a data: URL.
// The same Vega the views draw with, so a chart in an email looks like one in
// a view. Built by `bun run build` into exuvia/static/chart/chart.js.
import * as vega from "vega";
import * as vegaLite from "vega-lite";
import { inlineOnly } from "./inlineOnly";

async function exuviaChart(spec: vegaLite.TopLevelSpec, scale = 2): Promise<string> {
  const compiled = vegaLite.compile(spec).spec;
  const view = new vega.View(vega.parse(compiled), { renderer: "none", loader: inlineOnly(vega.loader()) });
  try {
    return await view.toImageURL("png", scale);
  } finally {
    view.finalize();
  }
}

(window as unknown as { exuviaChart: typeof exuviaChart }).exuviaChart = exuviaChart;
