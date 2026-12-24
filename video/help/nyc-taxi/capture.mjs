/**
 * What the film shows of the real thing, taken from the real thing: the
 * workbench while it runs the graph, and a turn of the published page's
 * "Pick a corner". Writes shots/ (not in git), which film/film.ts reads.
 *
 *   # in the repo root: a clean copy of the project, served, and its published page
 *   cp -r examples/nyc_taxi /tmp/nyc && uv run exuvia serve /tmp/nyc --port 7441
 *   # in video/
 *   node help/nyc-taxi/capture.mjs run http://127.0.0.1:7441      # the graph must not have run yet
 *   uv run exuvia publish-view /tmp/nyc drawn_by_cabs --chrome none --no-precompress --out /tmp/nyc-page
 *   node help/nyc-taxi/capture.mjs page /tmp/nyc-page             # the tables, and "Pick a corner"
 */
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { launch } from "../../tools/browser.mjs";

const SHOTS = path.join(path.dirname(fileURLToPath(import.meta.url)), "shots");
const [part, source, only] = process.argv.slice(2);
if (!["run", "page"].includes(part) || !source) {
  console.error("usage: node help/nyc-taxi/capture.mjs run <exuvia url> | page <published folder> [frame, to look at one]");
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
  await page.locator('.react-flow__node[data-id="gps_rides"]').waitFor();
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
  while (!(await page.getByText("17 fresh").isVisible()) && Date.now() - begun < 400000) {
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
  for (const [name, table] of Object.entries(manifest.paramSets[manifest.defaultKey].tables)) {
    const { f, c } = table.inline ?? JSON.parse(fs.readFileSync(path.join(source, table.path), "utf8"));
    const rows = c[0].map((_, i) => Object.fromEntries(f.map(([field], k) => [field, c[k][i]])));
    fs.writeFileSync(path.join(data, `${name}.json`), JSON.stringify(rows));
  }

  const server = http.createServer((request, response) => {
    const name = new URL(request.url, "http://x").pathname;
    const file = path.join(source, name.endsWith("/") ? "index.html" : name);
    if (!file.startsWith(path.resolve(source)) || !fs.existsSync(file)) return response.writeHead(404).end();
    response.writeHead(200, { "content-type": { ".html": "text/html", ".js": "text/javascript", ".css": "text/css" }[path.extname(file)] ?? "application/json" });
    fs.createReadStream(file).pipe(response);
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const context = await browser.newContext({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 2, locale: "en-US" });
  // The page's clock is ours: it moves only when `step` is called, so every frame is a thirtieth of a second.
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
  const dir = clean("corner");
  // Times Square, then two clicks elsewhere, then the day plays.
  await page.goto(`http://127.0.0.1:${server.address().port}/#at=40.7580,-73.9855`);
  await page.locator(".cabs.exploring .many").waitFor();
  // The print of the city is decoded beside the page's clock, so real time has to pass too.
  for (let n = 0; n < 10; n++) {
    await page.evaluate(() => {
      for (let i = 0; i < 26; i++) step(33, i < 25); // a longer step would count as a slow machine, and cost pixels
    });
    await page.waitForTimeout(150);
  }
  // At rest the page draws nothing new, and its last frame was one of the skipped ones: a change of size draws it.
  await page.evaluate(() => {
    const canvas = document.querySelector("canvas");
    canvas.style.width = "1919px";
    step(33);
    canvas.style.width = "";
    step(33);
  });
  const FPS = 30;
  const clicks = { 80: [815, 735], 165: [858, 262] }; // by Washington Square, and the Upper East Side
  const moves = [[0, 1180, 860], [30, 1180, 860], [77, 815, 735], [90, 815, 735], [161, 858, 262], [174, 858, 262], [215, 1230, 480], [9999, 1230, 480]];
  const pointer = [];
  const last = only ? +only : 9 * FPS;
  for (let f = 0; f <= last; f++) {
    const k = moves.findIndex((m) => m[0] > f);
    const [[a, ax, ay], [b, bx, by]] = [moves[k - 1], moves[k]];
    const u = (f - a) / (b - a);
    const e = u * u * (3 - 2 * u);
    const [x, y] = [ax + (bx - ax) * e, ay + (by - ay) * e];
    await page.mouse.move(x, y);
    if (clicks[f]) await page.mouse.click(x, y);
    pointer.push([Math.round(x), Math.round(y), clicks[f] ? 1 : 0]);
    await page.evaluate(() => step(1000 / 30));
    if (!only || f === last) await page.screenshot({ path: path.join(dir, `${number(f)}.jpg`), type: "jpeg", quality: 92 });
  }
  fs.writeFileSync(path.join(dir, "pointer.json"), JSON.stringify(pointer));
  console.log(`page: ${pointer.length} frames of a corner`);
  server.close();
}
await browser.close();
