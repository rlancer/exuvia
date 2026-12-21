/**
 * NYC Taxi Geo Explorer: public data catalogs (`public_s3`), `-- store: view`,
 * automatic DuckDB spatial SQL (`ST_Union_Agg`, `ST_SimplifyPreserveTopology`,
 * `ST_Centroid`, `ST_MakeLine`), the built-in offline `NYC Taxi Map` view,
 * the `Accept: application/geo+json` HTTP API, and the standalone MapLibre GL
 * 3D map with live `ST_Intersects(..., ST_MakeEnvelope(...))` viewport queries.
 *
 * Everything on screen is real: `exuvia serve` on a fresh copy of
 * `examples/nyc_taxi` (with CORS enabled for the static MapLibre server),
 * querying live NYC TLC Parquet on CloudFront and NYC Open Data GeoJSON.
 *
 * `EXUVIA` names the command that runs exuvia (`uvx exuvia` by default); a take
 * of an unreleased package change runs the checkout:
 *   EXUVIA="uv run --project /path/to/exuvia exuvia" node help/tools/record.mjs nyc-taxi-geo
 */
import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const DOCS = "exuvia.run/docs/data-sources";
const APP = "http://127.0.0.1:7420/";
const MAP_URL = "http://127.0.0.1:8080/";
const EXUVIA = (process.env.EXUVIA ?? "uvx exuvia").split(" ").filter(Boolean);
const EXAMPLE = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../../examples/nyc_taxi");

async function waitUp(url, tries = 120) {
  for (let i = 0; i < tries; i++) {
    try {
      const res = await fetch(url);
      if (res.ok) return;
    } catch {
      /* server starting */
    }
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error(`timed out waiting for ${url}`);
}

export default async function film(s, { stage }) {
  const home = stage;
  const project = path.join(home, "nyc_taxi");
  fs.cpSync(EXAMPLE, project, { recursive: true });
  fs.rmSync(path.join(project, ".exuvia"), { recursive: true, force: true });
  // Silence Ubuntu's first-run sudo hint in the fresh home directory.
  fs.writeFileSync(path.join(home, ".sudo_as_admin_successful"), "");

  // Serve the fresh nyc_taxi project with CORS enabled for the standalone MapLibre map.
  const server = spawn(EXUVIA[0], [...EXUVIA.slice(1), "serve", "nyc_taxi", "--port", "7420"], {
    cwd: home,
    env: { ...process.env, EXUVIA_CORS_ORIGINS: "http://127.0.0.1:8080" },
    stdio: "ignore",
  });
  const mapServer = spawn("python3", ["-m", "http.server", "8080", "--directory", path.join(project, "map")], {
    cwd: home,
    stdio: "ignore",
  });
  s.children.push(server, mapServer);

  const shell = await s.terminal({ port: 7431, home, title: "~ — bash" });
  const card = await s.card({ kicker: "exuvia demo", title: "NYC Taxi Geo Explorer", url: DOCS });

  await s.show(card);
  s.start();

  const app = await s.newPage();
  await s.beat("intro", async () => {
    await waitUp(APP);
    await waitUp(MAP_URL);
    await app.goto(APP);
    await app.locator('.react-flow__node[data-id="yellow_trips"]').waitFor({ timeout: 30000 });
    // Collapse the right side panel before cutting to the workbench so previews and tables have full width.
    const collapse = app.getByRole("button", { name: "Collapse the side panel" });
    if (await collapse.isVisible().catch(() => false)) {
      await collapse.click();
      await app.waitForTimeout(200);
    }
  });

  const top = (name) => app.getByRole("tab", { name: new RegExp(`^${name}`) }).first();
  const node = (name) => app.locator(`.react-flow__node[data-id="${name}"]`);
  const nodeTab = (name) => app.getByRole("tablist", { name: /code, data, runs/ }).getByRole("tab", { name: new RegExp(`^${name}`) });

  // ---- 1. Public data catalogs & -- store: view ------------------------------------
  await s.show(app);
  await s.beat("publicdata", async () => {
    await s.click(top("Data"));
    await app.getByText("Public S3 & Open Data").first().waitFor({ timeout: 15000 });
    await s.said("Public S3");
    await s.click(app.getByText("Public S3 & Open Data").first());
    await app.getByText("nyc_taxi", { exact: true }).first().waitFor({ timeout: 15000 });
    await s.wait(0.6);
  });

  await s.beat("previewtrips", async () => {
    await s.click(app.getByText("nyc_taxi", { exact: true }).first());
    await app.getByText("open.nyc_taxi.yellow_2024_01").first().waitFor({ timeout: 15000 });
    await s.said("preview yellow");
    await s.click(app.getByText("open.nyc_taxi.yellow_2024_01").first());
    await app.getByText(/Showing \d+ sample/).waitFor({ timeout: 45000 });
    await s.hover(app.getByText("tpep_pickup_datetime").first(), 0.8);
  });

  await s.beat("storeview", async () => {
    const toggle = app.getByLabel("Bypass storage (-- store: view)");
    await s.hover(toggle, 0.7);
    await s.said("view node");
    await s.hover(app.getByRole("button", { name: "Create view node" }), 1.0);
  });

  await s.beat("previewgeoms", async () => {
    await s.click(app.getByRole("button", { name: "Back" }));
    await app.getByText("open.nyc_taxi.zone_geometries").first().waitFor({ timeout: 15000 });
    await s.click(app.getByText("open.nyc_taxi.zone_geometries").first());
    await app.getByText(/Showing \d+ sample/).waitFor({ timeout: 45000 });
    // Scroll the preview table right so borough and geom columns come clearly into view.
    const tableCell = app.getByText("Newark Airport").first();
    await s.hover(tableCell, 0.5);
    await app.mouse.wheel(380, 0);
    await s.wait(2.2);
  });

  // ---- 2. Spatial SQL pipeline & live run -----------------------------------------
  await s.beat("graph", async () => {
    await s.click(top("Graph"));
    await node("yellow_trips").waitFor({ timeout: 15000 });
    await s.wait(0.5);
    await s.said("Yellow trips");
    await s.click(node("yellow_trips"), { dx: 0.4, dy: 0.5 });
    await app.locator(".cm-editor").first().waitFor({ timeout: 15000 });
    await s.hover(app.locator(".cm-editor").getByText("-- store: view").first(), 0.9);
  });

  await s.beat("spatialsql", async () => {
    await s.click(node("taxi_zones"), { dx: 0.4, dy: 0.5 });
    await app.locator(".cm-editor").getByText(/ST_SimplifyPreserveTopology/).first().waitFor({ timeout: 15000 });
    await s.hover(app.locator(".cm-editor").getByText(/ST_Union_Agg/).first(), 0.9);
    await s.said("ST_Centroid");
    await s.hover(app.locator(".cm-editor").getByText(/ST_Centroid/).first(), 0.8);
    await s.said("top_corridors");
    await s.click(node("top_corridors"), { dx: 0.4, dy: 0.5 });
    await app.locator(".cm-editor").getByText(/ST_MakeLine/).first().waitFor({ timeout: 15000 });
    await s.hover(app.locator(".cm-editor").getByText(/ST_MakeLine/).first(), 1.0);
  });

  await s.beat("rungraph", async () => {
    await s.click(app.getByRole("button", { name: /Run stale/ }).first());
    await app.getByText("5 fresh").waitFor({ timeout: 120000 });
    await s.wait(0.8);
  });

  await s.beat("zonestats", async () => {
    await s.click(node("zone_stats"), { dx: 0.4, dy: 0.5 });
    await s.click(nodeTab("Data"));
    await app.getByText(/260 rows/).first().waitFor({ timeout: 15000 });
    await s.hover(app.getByText("Midtown Center").first(), 0.8);
    await app.mouse.wheel(540, 0);
    await s.wait(0.8);
  });

  // ---- 3. Built-in offline NYC Taxi Map view --------------------------------------
  let viewApp;
  let frame;
  await s.beat("viewopen", async () => {
    await s.click(top("Views"));
    await app.getByRole("button", { name: "Open as an app" }).waitFor({ timeout: 15000 });
    await s.wait(0.5);
    await s.said("launch NYC Taxi Map");
    const popupPromise = app.context().waitForEvent("page");
    await s.click(app.getByRole("button", { name: "Open as an app" }));
    viewApp = await popupPromise;
    await viewApp.waitForLoadState();
    frame = viewApp.frameLocator("iframe").first();
    await frame.getByText(/260 WGS84 taxi zones/).waitFor({ timeout: 30000 });
    await s.show(viewApp);
    await s.wait(0.6);
    await s.hover(frame.locator('path[data-zone="JFK Airport"]').first(), 0.9);
  });

  await s.beat("viewmetrics", async () => {
    await s.click(frame.getByRole("button", { name: "Revenue", exact: true }));
    await s.wait(0.6);
    await s.said("average fare");
    await s.click(frame.getByRole("button", { name: "Avg fare", exact: true }));
    await s.wait(0.6);
    await s.said("average tip");
    await s.click(frame.getByRole("button", { name: "Avg tip %", exact: true }));
    await s.wait(0.7);
    await s.click(frame.getByRole("button", { name: "Revenue", exact: true }));
    await s.wait(0.5);
  });

  await s.beat("viewborough", async () => {
    await s.click(frame.getByRole("button", { name: "Manhattan", exact: true }));
    await s.wait(0.7);
    await s.said("Midtown Center");
    await s.click(frame.locator('path[data-zone="Midtown Center"]').first());
    await frame.getByText("Selected: Midtown Center").waitFor({ timeout: 10000 });
    await s.hover(frame.getByText("Top corridors touching Midtown Center"), 0.8);
    await s.hover(frame.getByText("Hourly pickup rhythm (Manhattan)"), 0.9);
  });

  // ---- 4. GeoJSON HTTP API (curl) -------------------------------------------------
  await s.show(shell.page);
  await s.beat("apicurl", async () => {
    await shell.run(
      `curl -s -H "Accept: application/geo+json" http://127.0.0.1:7420/api/nodes/zone_stats/data | jq '{type, features: (.features | length), top_zone: .features[0].properties.zone, geometry: .features[0].geometry.type}'`,
      { cps: 42 },
    );
    await s.wait(0.8);
  });

  await s.beat("apibbox", async () => {
    await shell.run("clear", { cps: 16 });
    await shell.paste(
      `curl -s -X POST http://127.0.0.1:7420/api/query \\\n` +
        `  -H "Content-Type: application/json" \\\n` +
        `  -H "Accept: application/geo+json" \\\n` +
        `  -d '{"sql": "SELECT location_id, zone, pickups, geom FROM zone_stats WHERE ST_Intersects(geom, ST_MakeEnvelope(-74.01, 40.74, -73.96, 40.78)) ORDER BY pickups DESC"}' \\\n` +
        `  | jq '{type, matched: (.features | length), top_3: [.features[:3][].properties.zone]}'\n`,
    );
    await shell.waitFor(/Midtown Center/, { timeout: 30000 });
    await s.wait(1.0);
  });

  // ---- 5. Standalone MapLibre GL 3D Explorer --------------------------------------
  const mapPage = await s.newPage(MAP_URL);
  await mapPage.getByText(/Loaded 260 zone polygons/).waitFor({ timeout: 30000 });
  await mapPage.waitForTimeout(1500); // let dark-matter tiles & WebGL extrusions finish settling

  await s.show(mapPage);
  await s.beat("mapload", async () => {
    await s.wait(0.5);
    // Hover over extruded Midtown towers to reveal the interactive popup.
    await s.move(680, 320);
    await s.wait(1.2);
  });

  await s.beat("map3d", async () => {
    await s.click(mapPage.locator("#mode3d"));
    await s.wait(0.8);
    await s.said("revenue");
    await s.point(mapPage.locator("#metric"));
    await mapPage.locator("#metric").selectOption("revenue");
    await s.wait(0.6);
    await s.said("lift the extrusions");
    await s.click(mapPage.locator("#mode3d"));
    await s.wait(0.8);
    await s.move(680, 315);
    await s.wait(0.6);
  });

  await s.beat("mapbbox", async () => {
    const zoomIn = mapPage.locator(".maplibregl-ctrl-zoom-in");
    await s.click(zoomIn, { after: 300 });
    await s.click(zoomIn, { after: 450 });
    await s.click(mapPage.locator("#bboxBtn"));
    await mapPage.getByText(/ST_Intersects matched/).waitFor({ timeout: 20000 });
    await s.wait(0.6);
    await s.hover(mapPage.locator("#status"), 1.2);
  });

  const end = await s.card({ kicker: "exuvia docs", title: "NYC Taxi Geo Explorer", url: DOCS });
  await s.show(end);
  await s.beat("outro");
}
