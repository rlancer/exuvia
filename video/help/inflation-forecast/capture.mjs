/**
 * The project behind the film, filmed: its graph while it runs, and its app while someone uses it.
 * Writes shots/ (not in git), which film/film.ts reads. Serve a copy of examples/inflation_forecast first.
 *
 *   node help/inflation-forecast/capture.mjs run http://127.0.0.1:7461    # the graph must not have run yet
 *   node help/inflation-forecast/capture.mjs app /tmp/inflation-page       # after it: the published view
 */
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { launch } from "../../tools/browser.mjs";

const SHOTS = path.join(path.dirname(fileURLToPath(import.meta.url)), "shots");
const [part, source] = process.argv.slice(2);
if (!["run", "app"].includes(part) || !source) {
  console.error("usage: node help/inflation-forecast/capture.mjs run <exuvia url> | app <published folder>");
  process.exit(2);
}
const dir = path.join(SHOTS, part);
fs.rmSync(dir, { recursive: true, force: true });
fs.mkdirSync(dir, { recursive: true });
const NODES = 10;
// The part of the window with the graph in it: the film's camera moves down this strip.
const GRAPH = { x: 280, y: 100, width: 640, height: 610 };
const browser = await launch();
const context = await browser.newContext({ viewport: { width: 1280, height: 720 }, deviceScaleFactor: part === "run" ? 6 : 3, colorScheme: "dark", locale: "en-US" });
await context.addInitScript(() => localStorage.setItem("exuvia-theme", "dark"));
const page = await context.newPage();

if (part === "run") {
  await page.goto(source);
  await page.locator('.react-flow__node[data-id="ranking"]').waitFor();
  for (const name of ["Collapse the side panel", "Collapse the inspector", "Fit View"]) {
    await page.getByRole("button", { name, exact: true }).click();
    await page.waitForTimeout(400);
  }
  await page.waitForTimeout(900);
  // The real run. Kalshi's rate limit makes most of it waiting, so a picture is kept only when something changed.
  const frames = [];
  const begun = Date.now();
  let last = "";
  const take = async (force) => {
    const states = await page.locator(".react-flow__node").evaluateAll((all) => all.map((n) => n.textContent.replace(/\d+(\.\d+)?\s?(s|m|ms)\b/g, "")).join("|"));
    if (states === last && !force) return page.waitForTimeout(150);
    last = states;
    const file = `${String(frames.length).padStart(4, "0")}.jpg`;
    await page.screenshot({ path: path.join(dir, file), type: "jpeg", quality: 92, clip: GRAPH });
    frames.push([+((Date.now() - begun) / 1000).toFixed(2), file]);
  };
  await take(true);
  await page.getByRole("button", { name: /Run stale/ }).first().click();
  let open = true;
  while (!(await page.getByText(`${NODES} fresh`).isVisible()) && Date.now() - begun < 1500000) {
    await take(false);
    // Starting a run opens the activity list, which would cover the graph.
    const activity = page.getByRole("button", { name: "Close Activity" });
    if (open && (await activity.isVisible().catch(() => false))) {
      await activity.click();
      await page.mouse.move(640, 690);
      open = false;
    }
  }
  await page.waitForTimeout(500);
  await take(true);
  fs.writeFileSync(path.join(dir, "frames.json"), JSON.stringify(frames));
  console.log(`run: ${frames.length} frames over ${frames.at(-1)[0]} s`);
}

if (part === "app") {
  const server = http.createServer((request, response) => {
    const name = new URL(request.url, "http://x").pathname;
    const file = path.join(source, name.endsWith("/") ? "index.html" : name);
    if (!file.startsWith(path.resolve(source)) || !fs.existsSync(file)) return response.writeHead(404).end();
    response.writeHead(200, { "content-type": { ".html": "text/html", ".js": "text/javascript", ".css": "text/css" }[path.extname(file)] ?? "application/octet-stream" });
    fs.createReadStream(file).pipe(response);
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  await page.goto(`http://127.0.0.1:${server.address().port}/`);
  const view = page;
  await view.locator(".row").first().waitFor();
  await page.waitForTimeout(800);
  // Nothing on the page moves by itself: a picture of each state, and where the pointer was, is enough.
  const states = {};
  const keep = async (name, target) => {
    const box = target && (await target.boundingBox());
    if (target) {
      await target.click();
      await page.waitForTimeout(250);
    }
    await page.screenshot({ path: path.join(dir, `${name}.png`) });
    states[name] = box ? [box.x + Math.min(box.width / 2, 60), box.y + box.height / 2] : null;
  };
  await keep("core");
  await keep("jpmorgan", view.locator(".row", { hasText: "JPMorgan" }));
  await keep("headline", view.getByRole("button", { name: "Headline" }));
  await keep("ubs", view.locator(".row", { hasText: "UBS" }));
  fs.writeFileSync(path.join(dir, "states.json"), JSON.stringify(states));
  console.log(JSON.stringify(states));
  server.close();
}
await browser.close();
