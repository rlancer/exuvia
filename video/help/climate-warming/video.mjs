/**
 * Global Climate Warming Explorer: bundled NOAA public S3 & Natural Earth
 * catalogs (`public_s3`), `-- store: view`, decade-partitioned Python ingestion
 * (`ghcn_monthly`), vectorized NumPy OLS trends (`station_trends`), DuckDB
 * spatial SQL (`ST_Within` / `ST_DWithin`), built-in Vega-Lite node charts,
 * the offline `Global Warming Explorer` React app (Ed Hawkins Warming Stripes),
 * the `Accept: application/geo+json` HTTP API, and the standalone MapLibre GL
 * v5 3D Globe with live `ST_Intersects` viewport queries.
 *
 * Everything on screen is real: `exuvia serve` on a fresh copy of
 * `examples/climate_warming` (with CORS enabled for the standalone 3D Globe).
 *
 * `EXUVIA` names the command that runs exuvia (`uvx exuvia` by default); a take
 * of an unreleased package change runs the checkout:
 *   EXUVIA="uv run --project /path/to/exuvia exuvia" node help/tools/record.mjs climate-warming
 */
import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const DOCS = "exuvia.run/docs/data-sources";
const APP = "http://127.0.0.1:7420/";
const GLOBE_URL = "http://127.0.0.1:8080/";
const EXUVIA = (process.env.EXUVIA ?? "uvx exuvia").split(" ").filter(Boolean);
const EXAMPLE = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../../examples/climate_warming");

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
  const project = path.join(home, "climate_warming");
  fs.cpSync(EXAMPLE, project, { recursive: true });
  fs.rmSync(path.join(project, ".exuvia"), { recursive: true, force: true });
  // Silence Ubuntu's first-run sudo hint in the fresh home directory.
  fs.writeFileSync(path.join(home, ".sudo_as_admin_successful"), "");

  // Serve the fresh climate_warming project with CORS enabled for the standalone 3D Globe.
  const server = spawn(EXUVIA[0], [...EXUVIA.slice(1), "serve", "climate_warming", "--port", "7420"], {
    cwd: home,
    env: { ...process.env, EXUVIA_CORS_ORIGINS: "http://127.0.0.1:8080" },
    stdio: "ignore",
  });
  const globeServer = spawn("python3", ["-m", "http.server", "8080", "--directory", path.join(project, "globe")], {
    cwd: home,
    stdio: "ignore",
  });
  s.children.push(server, globeServer);

  const shell = await s.terminal({ port: 7431, home, title: "~ — bash" });
  const card = await s.card({ kicker: "exuvia demo", title: "Global Climate Warming Explorer", url: DOCS });

  await s.show(card);
  s.start();

  const app = await s.newPage();
  await s.beat("intro", async () => {
    await waitUp(APP);
    await waitUp(GLOBE_URL);
    await app.goto(APP);
    await app.locator('.react-flow__node[data-id="ghcn_monthly"]').waitFor({ timeout: 30000 });
    // Collapse the right side panel before cutting to the workbench so previews and charts have full width.
    const collapse = app.getByRole("button", { name: "Collapse the side panel" });
    if (await collapse.isVisible().catch(() => false)) {
      await collapse.click();
      await app.waitForTimeout(200);
    }
  });

  const top = (name) => app.getByRole("tab", { name: new RegExp(`^${name}`) }).first();
  const node = (name) => app.locator(`.react-flow__node[data-id="${name}"]`);
  const nodeTab = (name) =>
    app.getByRole("tablist", { name: /code, data, runs/ }).getByRole("tab", { name: new RegExp(`^${name}`) });

  // ---- 1. Public S3 climate & geo data --------------------------------------------
  await s.show(app);
  await s.beat("publicdata", async () => {
    await s.click(top("Data"));
    await app.getByText("Public S3 & Open Data").first().waitFor({ timeout: 15000 });
    await s.click(app.getByText("Public S3 & Open Data").first());
    await app.getByText("climate", { exact: true }).first().waitFor({ timeout: 15000 });
    await s.said("climate schema");
    await s.click(app.getByText("climate", { exact: true }).first());
    await app.getByText("open.climate.noaa_tmax_2025").first().waitFor({ timeout: 15000 });
    await s.click(app.getByText("open.climate.noaa_tmax_2025").first());
    await app.getByText(/Showing \d+ sample/).waitFor({ timeout: 45000 });
    await s.hover(app.getByText("DATA_VALUE").first(), 0.9);
  });

  await s.beat("storeview", async () => {
    const toggle = app.getByLabel("Bypass storage (-- store: view)");
    await s.hover(toggle, 0.7);
    await s.hover(app.getByRole("button", { name: "Create view node" }), 0.7);
    await s.said("geo schema");
    await s.click(app.getByRole("button", { name: "Back" }));
    await app.getByText("open.climate.noaa_tmax_2025").first().waitFor({ timeout: 15000 });
    await s.click(app.getByRole("button", { name: "Back" }));
    await app.getByText("geo", { exact: true }).first().waitFor({ timeout: 15000 });
    await s.click(app.getByText("geo", { exact: true }).first());
    await app.getByText("open.geo.world_countries").first().waitFor({ timeout: 15000 });
    await s.click(app.getByText("open.geo.world_countries").first());
    await app.getByText(/Showing \d+ sample/).waitFor({ timeout: 45000 });
    await s.wait(0.8);
  });

  // ---- 2. Polyglot SQL + Python graph ---------------------------------------------
  await s.beat("graph", async () => {
    await s.click(top("Graph"));
    await node("ghcn_monthly").waitFor({ timeout: 15000 });
    await s.wait(0.4);
    await s.said("ghcn_monthly");
    await s.click(node("ghcn_monthly"), { dx: 0.4, dy: 0.5 });
    await app.getByText(/partitioned by decade/).first().waitFor({ timeout: 15000 });
    await s.hover(app.getByText(/partitioned by decade/).first(), 0.9);
    await s.hover(app.locator(".cm-editor").getByText(/exuvia\.partitions/).first(), 0.8);
  });

  await s.beat("polyglot", async () => {
    await s.click(node("station_trends"), { dx: 0.4, dy: 0.5 });
    await app.locator(".cm-editor").first().waitFor({ timeout: 15000 });
    await s.wait(0.8);
    await s.said("country_warming");
    await s.click(node("country_warming"), { dx: 0.4, dy: 0.5 });
    await app.locator(".cm-editor").getByText(/ST_Within/).first().waitFor({ timeout: 15000 });
    await s.hover(app.locator(".cm-editor").getByText(/ST_Within/).first(), 1.0);
  });

  // ---- 3. Run pipeline & built-in Vega-Lite node charts ---------------------------
  await s.beat("rungraph", async () => {
    await s.click(app.getByRole("button", { name: /Run stale/ }).first());
    await app.getByText("7 fresh").waitFor({ timeout: 180000 });
    await s.wait(0.8);
  });

  await s.beat("nodecharts", async () => {
    await s.click(node("station_trends"), { dx: 0.4, dy: 0.5 });
    await s.click(nodeTab("Data"));
    await app.locator(".vega-embed svg").first().waitFor({ timeout: 20000 });
    await s.wait(1.0);
    await s.said("latitude_profile");
    await s.click(node("latitude_profile"), { dx: 0.4, dy: 0.5 });
    await s.click(nodeTab("Data"));
    await app.locator(".vega-embed svg").first().waitFor({ timeout: 20000 });
    await s.wait(1.2);
    await s.said("warming_stripes");
    await s.click(node("warming_stripes"), { dx: 0.4, dy: 0.5 });
    await s.click(nodeTab("Data"));
    await app.locator(".vega-embed svg").first().waitFor({ timeout: 20000 });
    await s.wait(1.2);
  });

  // ---- 4. Global Warming Explorer app ---------------------------------------------
  let viewApp;
  let frame;
  await s.beat("viewopen", async () => {
    await s.click(top("Views"));
    await app.getByRole("button", { name: "Open as an app" }).waitFor({ timeout: 15000 });
    await s.wait(0.4);
    await s.said("launch Global Warming Explorer");
    const popupPromise = app.context().waitForEvent("page");
    await s.click(app.getByRole("button", { name: "Open as an app" }));
    viewApp = await popupPromise;
    await viewApp.waitForLoadState();
    frame = viewApp.frameLocator("iframe").first();
    await frame.getByText(/continuous NOAA stations/).waitFor({ timeout: 30000 });
    await s.show(viewApp);
    await s.wait(0.7);
    await s.hover(frame.locator('path[data-iso="NOR"]').first(), 0.9);
  });

  await s.beat("viewmetrics", async () => {
    await s.click(frame.getByRole("button", { name: "Winter rate", exact: true }));
    await s.wait(0.6);
    await s.said("summer rate");
    await s.click(frame.getByRole("button", { name: "Summer rate", exact: true }));
    await s.wait(0.6);
    await s.said("Hot days");
    await s.click(frame.getByRole("button", { name: "Hot days ≥35°C", exact: true }));
    await s.wait(1.2);
    await s.click(frame.getByRole("button", { name: "Warming (°C/dec)", exact: true }));
    await s.wait(0.4);
  });

  await s.beat("vieweurope", async () => {
    await s.click(frame.getByRole("button", { name: "Europe", exact: true }));
    await s.wait(0.5);
    await s.click(frame.getByRole("button", { name: "Show stations", exact: true }));
    await s.wait(0.6);
    await s.said("Finland");
    await s.click(frame.locator('path[data-iso="FIN"]').first());
    await frame.getByText("Warming stripes (1950–").waitFor({ timeout: 10000 });
    await s.hover(frame.locator(".stripes-bar").first(), 0.8);
    await s.said("Ukraine");
    await s.click(frame.locator('path[data-iso="UKR"]').first());
    await s.wait(1.0);
  });

  await s.beat("viewworld", async () => {
    await s.click(frame.getByRole("button", { name: "Stations: ON", exact: true }));
    await s.click(frame.getByRole("button", { name: "World", exact: true }));
    await s.wait(0.5);
    await s.said("United States");
    await s.click(frame.locator('path[data-iso="USA"]').first());
    await s.hover(frame.locator(".stripes-bar").first(), 0.9);
    await s.said("Australia");
    await s.click(frame.getByRole("button", { name: "Oceania", exact: true }));
    await s.wait(0.4);
    await s.click(frame.locator('path[data-iso="AUS"]').first());
    await s.hover(frame.locator(".stripes-bar").first(), 1.0);
  });

  // ---- 5. GeoJSON HTTP API (curl) -------------------------------------------------
  await s.show(shell.page);
  await s.beat("geoapi", async () => {
    await shell.run(
      `curl -s -H "Accept: application/geo+json" http://127.0.0.1:7420/api/nodes/country_warming/data | jq '{type, countries: (.features | length), top: (.features | map(select(.properties.station_count >= 3))[0].properties.country), geom: .features[0].geometry.type}'`,
      { cps: 52 },
    );
    await s.wait(0.4);
    await shell.paste(
      `curl -s -H "Accept: application/geo+json" http://127.0.0.1:7420/api/nodes/station_trends/data | jq '{type, stations: (.features | length), top_station: .features[0].properties.station_name, geom: .features[0].geometry.type}'\n`,
    );
    await shell.waitFor(/Point/, { timeout: 20000 });
    await s.wait(1.0);
  });

  // ---- 6. Standalone MapLibre GL v5 3D Globe --------------------------------------
  const globePage = await s.newPage(GLOBE_URL);
  await globePage.getByText(/Loaded \d+ countries/).waitFor({ timeout: 30000 });
  await globePage.waitForTimeout(1800); // let dark-matter tiles & WebGL globe settle

  await s.show(globePage);
  await s.beat("globeload", async () => {
    await s.wait(0.5);
    // Hover Ukraine on the 3D globe to show the crisp country warming popup.
    await s.move(760, 340);
    await s.wait(1.0);
    await s.said("hot days");
    await s.point(globePage.locator("#metric"));
    await globePage.locator("#metric").selectOption("avg_hot_days_35c");
    await s.wait(0.9);
    await globePage.locator("#metric").selectOption("warming_c_decade");
    await s.said("Mercator");
    await s.click(globePage.locator("#globeToggle"));
    await s.wait(0.8);
    await s.click(globePage.locator("#globeToggle"));
    await s.wait(0.6);
  });

  await s.beat("globebbox", async () => {
    // Zoom into Europe & the Arctic and run a live DuckDB ST_Intersects viewport query.
    await globePage.evaluate(() => {
      map.flyTo({ center: [16, 56], zoom: 3.6, pitch: 14, duration: 900 });
    });
    await s.wait(1.2);
    await s.click(globePage.locator("#bboxBtn"));
    await globePage.getByText(/ST_Intersects matched/).waitFor({ timeout: 20000 });
    await s.wait(0.6);
    await s.hover(globePage.locator("#status"), 1.2);
  });

  const end = await s.card({ kicker: "exuvia docs", title: "Global Climate Warming Explorer", url: DOCS });
  await s.show(end);
  await s.beat("outro");
}
