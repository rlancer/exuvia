/**
 * What the film shows of the real thing, taken from the real thing: the
 * workbench while it runs the graph, the published page's own controls, and a
 * turn of its explore mode. Writes shots/ (not in git), which film/film.ts reads.
 *
 *   # in the repo root: a clean copy of the project, served, and its published page
 *   cp -r examples/climate_warming /tmp/climate && uv run exuvia serve /tmp/climate --port 7431
 *   # in video/, once per name in `parts` below, or all at once
 *   node help/climate-warming/capture.mjs run http://127.0.0.1:7431      # the graph must not have run yet
 *   uv run exuvia publish-view /tmp/climate living_planet --chrome none --no-precompress --out /tmp/climate-page
 *   node help/climate-warming/capture.mjs page /tmp/climate-page          # the tables, the controls, explore mode
 */
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { launch } from "../../tools/browser.mjs";

const SHOTS = path.join(path.dirname(fileURLToPath(import.meta.url)), "shots");
const [part, source] = process.argv.slice(2);
if (!["run", "page"].includes(part) || !source) {
  console.error("usage: node help/climate-warming/capture.mjs run <exuvia url> | page <published folder>");
  process.exit(2);
}
const clean = (name) => {
  const dir = path.join(SHOTS, name);
  fs.rmSync(dir, { recursive: true, force: true });
  fs.mkdirSync(dir, { recursive: true });
  return dir;
};
const number = (i) => String(i).padStart(4, "0");
const browser = await launch({ args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"] });

if (part === "run") {
  const dir = clean("run");
  const context = await browser.newContext({ viewport: { width: 1280, height: 720 }, deviceScaleFactor: 3, colorScheme: "dark" });
  await context.addInitScript(() => localStorage.setItem("exuvia-theme", "dark"));
  const page = await context.newPage();
  await page.goto(source);
  await page.locator('.react-flow__node[data-id="planet_grid"]').waitFor();
  // The graph gets the whole window.
  for (const name of ["Collapse the side panel", "Collapse the inspector", "Fit View"]) {
    await page.getByRole("button", { name, exact: true }).click();
    await page.waitForTimeout(400);
  }
  await page.waitForTimeout(900);
  // The real run, as often as a frame this size can be taken; the film plays it faster.
  const frames = [];
  const begun = Date.now();
  const take = async () => {
    const file = `${number(frames.length)}.jpg`;
    const at = (Date.now() - begun) / 1000;
    await page.screenshot({ path: path.join(dir, file), type: "jpeg", quality: 92 });
    frames.push([+at.toFixed(2), file]);
  };
  await take();
  let open = true;
  await page.getByRole("button", { name: /Run stale/ }).first().click();
  while (!(await page.getByText("11 fresh").isVisible()) && Date.now() - begun < 180000) {
    await take();
    // Starting a run opens the activity list, which would cover the graph.
    const activity = page.getByRole("button", { name: "Close Activity" });
    if (open && (await activity.isVisible().catch(() => false))) {
      await activity.click();
      await page.mouse.move(640, 690);
      open = false;
    }
  }
  await page.waitForTimeout(500);
  await take();
  fs.writeFileSync(path.join(dir, "frames.json"), JSON.stringify(frames));
  console.log(`run: ${frames.length} frames over ${frames.at(-1)[0]} s`);
}

if (part === "page") {
  const data = clean("data");
  const manifest = JSON.parse(fs.readFileSync(path.join(source, "manifest.json"), "utf8"));
  const set = manifest.paramSets[manifest.defaultKey];
  const tables = { frames: set.tables.planet_frames, months: set.tables.planet_monthly };
  for (const [sql, table] of Object.entries(set.queries)) tables[sql.includes("country_warming") ? "countries" : "stations"] = table;
  for (const [name, { path: file }] of Object.entries(tables)) {
    const { f, c, n } = JSON.parse(fs.readFileSync(path.join(source, file), "utf8"));
    const rows = Array.from({ length: n }, (_, i) => Object.fromEntries(f.map(([field], k) => [field, c[k][i]])));
    fs.writeFileSync(path.join(data, `${name}.json`), JSON.stringify(rows));
  }

  const server = http.createServer((request, response) => {
    const name = new URL(request.url, "http://x").pathname;
    const file = path.join(source, name.endsWith("/") ? "index.html" : name);
    if (!file.startsWith(path.resolve(source)) || !fs.existsSync(file)) return response.writeHead(404).end();
    response.writeHead(200, { "content-type": { ".html": "text/html", ".js": "text/javascript" }[path.extname(file)] ?? "application/json" });
    fs.createReadStream(file).pipe(response);
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const context = await browser.newContext({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 2, locale: "en-US" });
  // The page's clock is ours: it moves only when `step` is called, so every frame is a sixtieth of a second.
  await context.addInitScript(() => {
    let queue = [];
    let now = 0;
    let quiet = false;
    window.requestAnimationFrame = (f) => queue.push(f);
    window.cancelAnimationFrame = () => {};
    for (const name of ["drawArrays", "drawArraysInstanced"]) {
      const draw = WebGL2RenderingContext.prototype[name];
      WebGL2RenderingContext.prototype[name] = function (...args) {
        if (!quiet) draw.apply(this, args);
      };
    }
    window.step = (ms, skip = false) => {
      now += ms;
      quiet = skip;
      const due = queue;
      queue = [];
      for (const f of due) f(now);
      for (const a of document.getAnimations()) {
        a.pause();
        a.currentTime = (a.currentTime ?? 0) + ms;
      }
    };
  });
  const page = await context.newPage();
  const base = `http://127.0.0.1:${server.address().port}/`;
  const settle = (steps) =>
    page.evaluate((n) => {
      for (let i = 0; i < n; i++) step(600, true); // a long step counts as a tenth of a second, and never as a slow machine
    }, steps);

  // The page's own type and controls, with nothing behind them: the film puts its live globe there.
  await page.goto(base);
  await page.locator(".planet.ready").waitFor();
  await settle(170);
  await page.addStyleTag({ content: "html, body, body * { background-color: transparent } html, body { background: none !important } canvas { visibility: hidden }" });
  await page.screenshot({ path: path.join(SHOTS, "controls.png"), omitBackground: true });

  const dir = clean("explore");
  await page.goto("about:blank");
  await page.goto(`${base}#explore`);
  await page.locator(".planet.exploring").waitFor();
  await settle(60);
  const FPS = 30;
  const clicks = { 80: [1030, 440], 165: [845, 303] };
  const moves = [[0, 1300, 900], [40, 1300, 900], [78, 1030, 440], [86, 1030, 440], [112, 1270, 560], [128, 1270, 560], [163, 845, 303], [171, 845, 303], [200, 1240, 330], [999, 1240, 330]];
  const pointer = [];
  for (let f = 0; f < 8.6 * FPS; f++) {
    const k = moves.findIndex((m) => m[0] > f);
    const [[a, ax, ay], [b, bx, by]] = [moves[k - 1], moves[k]];
    const u = (f - a) / (b - a);
    const e = u * u * (3 - 2 * u);
    const [x, y] = [ax + (bx - ax) * e, ay + (by - ay) * e];
    await page.mouse.move(x, y);
    if (clicks[f]) await page.mouse.click(x, y);
    pointer.push([Math.round(x), Math.round(y), clicks[f] ? 1 : 0]);
    await page.evaluate(() => {
      step(1000 / 60, true);
      step(1000 / 60);
    });
    await page.screenshot({ path: path.join(dir, `${number(f)}.jpg`), type: "jpeg", quality: 92 });
  }
  fs.writeFileSync(path.join(dir, "pointer.json"), JSON.stringify(pointer));
  console.log(`page: ${pointer.length} frames of explore mode`);
  server.close();
}
await browser.close();
