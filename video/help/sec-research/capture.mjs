/**
 * What the film shows of the real thing, taken from the real thing: the
 * workbench while it runs the graph, the published page while someone uses it.
 * Writes shots/ (not in git), which film/film.ts reads.
 * video/README.md ("A page of reports: `sec-research`") has the steps in order.
 *
 *   node help/sec-research/capture.mjs run http://127.0.0.1:7451      # the graph must not have run yet
 *   node help/sec-research/capture.mjs page /tmp/sec-page             # the published view: squares, then the search
 */
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { launch } from "../../tools/browser.mjs";

const SHOTS = path.join(path.dirname(fileURLToPath(import.meta.url)), "shots");
const [part, source] = process.argv.slice(2);
if (!["run", "page"].includes(part) || !source) {
  console.error("usage: node help/sec-research/capture.mjs run <exuvia url> | page <published folder>");
  process.exit(2);
}
const clean = (name) => {
  const dir = path.join(SHOTS, name);
  fs.rmSync(dir, { recursive: true, force: true });
  fs.mkdirSync(dir, { recursive: true });
  return dir;
};
const number = (i) => String(i).padStart(4, "0");
const browser = await launch();

if (part === "run") {
  const dir = clean("run");
  const context = await browser.newContext({ viewport: { width: 1280, height: 720 }, deviceScaleFactor: 3, colorScheme: "dark" });
  await context.addInitScript(() => localStorage.setItem("exuvia-theme", "dark"));
  const page = await context.newPage();
  await page.goto(source);
  await page.locator('.react-flow__node[data-id="filings"]').waitFor();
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
  while (!(await page.getByText("16 fresh").isVisible()) && Date.now() - begun < 600000) {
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
  const server = http.createServer((request, response) => {
    const name = new URL(request.url, "http://x").pathname;
    const file = path.join(source, name.endsWith("/") ? "index.html" : name);
    if (!file.startsWith(path.resolve(source)) || !fs.existsSync(file)) return response.writeHead(404).end();
    response.writeHead(200, { "content-type": { ".html": "text/html", ".js": "text/javascript", ".css": "text/css" }[path.extname(file)] ?? "application/json" });
    fs.createReadStream(file).pipe(response);
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const dir = clean("page");
  const context = await browser.newContext({ viewport: { width: 1600, height: 900 }, deviceScaleFactor: 2.4, locale: "en-US" });
  const page = await context.newPage();
  await page.goto(`http://127.0.0.1:${server.address().port}/`);
  await page.locator(".grid td button").first().waitFor();
  // The view asks for Iowan Old Style or Palatino, which Macs and Windows have; here P052 is Palatino's twin.
  await page.addStyleTag({ content: '@font-face { font-family: "Iowan Old Style"; src: local("P052 Roman"), local("P052-Roman"); } /* room to scroll to, however few results there are */ .worries footer { margin-bottom: 900px; }' });
  await page.evaluate(async () => {
    if (!(await document.fonts.load('20px "Iowan Old Style"')).length) throw new Error("install fonts-urw-base35, for P052");
    await document.fonts.ready;
  });
  // Nothing on the page moves by itself, so a picture of each state is enough: film.ts moves the pointer
  // between the places kept here (in pixels of the 1920x1080 film) and changes the picture on the click.
  const states = {};
  const keep = async (name, x = 0, y = 0) => {
    await page.screenshot({ path: path.join(dir, `${name}.png`) });
    states[name] = [Math.round(x * 1.2), Math.round(y * 1.2)];
  };
  const on = async (name, target, click = true) => {
    const box = await target.boundingBox();
    const [x, y] = [box.x + Math.min(box.width / 2, 90), box.y + box.height / 2];
    await page.mouse.move(x, y);
    if (click) await page.mouse.click(x, y);
    await page.waitForTimeout(150);
    await keep(name, x, y);
  };
  const scroll = (selector, above) => page.evaluate(([s, a]) => window.scrollTo(0, document.querySelector(s).getBoundingClientRect().top + window.scrollY - a), [selector, above]);
  await scroll(".board", 44);
  await keep("board");
  const square = (label) => page.locator(`.grid td button[aria-label^="${label}"]`);
  await on("first", square("Deere, 2024"));
  await on("second", square("American Express, 2025"));
  await on("link", page.locator(".sheet article > a"), false);
  await scroll(".search", -40);
  const box = page.getByRole("searchbox");
  await box.fill("");
  await page.mouse.move(5, 5);
  await on("typed-0", box);
  const QUERY = "hurricanes";
  for (let n = 1; n <= QUERY.length; n++) {
    await page.keyboard.type(QUERY[n - 1]);
    await page.waitForTimeout(60);
    await keep(`typed-${n}`);
  }
  await on("chip", page.getByRole("button", { name: "data center power" }));
  fs.writeFileSync(path.join(dir, "states.json"), JSON.stringify(states));
  console.log(`page: ${Object.keys(states).length} states`, await page.getByRole("status").textContent());
  server.close();
}
await browser.close();
