/**
 * The overview film's footage, taken from the live site: the satellites app
 * while its count climbs to today, and the workbench behind it with the node
 * that decides the count open. Writes shots/ (not in git), which src/main.js reads.
 *
 *   node tools/capture_overview.mjs            # both
 *   node tools/capture_overview.mjs app|bench  # one of them
 *   node tools/capture_overview.mjs --4k       # the app at 3840x2160, for a render at --scale 2 (the workbench always has enough)
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { launch } from "./browser.mjs";

const SHOTS = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "shots");
const SITE = "https://exuvia.run/demos/satellites/";
const big = process.argv.includes("--4k");
const only = process.argv.slice(2).find((a) => !a.startsWith("--"));
/** The title plays 1957 to today in 22 s. The film shows the end of it, 1.5 times as fast. */
const [FROM, FRAMES, STEP] = [12.6, 220, 50];

if (!only || only === "app") {
  const dir = path.join(SHOTS, "app");
  fs.rmSync(dir, { recursive: true, force: true });
  fs.mkdirSync(dir, { recursive: true });
  const browser = await launch({ args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"] });
  const page = await (await browser.newContext({ viewport: { width: 1440, height: 810 }, deviceScaleFactor: big ? 8 / 3 : 4 / 3, locale: "en-US", colorScheme: "dark" })).newPage();
  // The page's clock is ours: it moves only when `step` is called.
  await page.addInitScript(() => {
    let [queue, now, quiet] = [[], 0, false];
    window.requestAnimationFrame = (f) => queue.push(f);
    window.cancelAnimationFrame = () => {};
    for (const name of ["drawArrays", "drawArraysInstanced", "drawElements"]) {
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
    };
  });
  await page.goto(SITE);
  for (let i = 0; i < 40; i++) {
    await page.evaluate(() => window.step(1, true));
    await page.waitForTimeout(200);
  }
  await page.evaluate((n) => { for (let i = 0; i < n; i++) window.step(33.3, true); }, Math.round((FROM * 1000) / 33.3));
  for (let i = 0; i < FRAMES; i++) {
    await page.evaluate((ms) => window.step(ms), STEP);
    await page.screenshot({ path: path.join(dir, `${String(i).padStart(4, "0")}.jpg`), type: "jpeg", quality: 90 });
  }
  await browser.close();
}

if (!only || only === "bench") {
  const browser = await launch({});
  const page = await (await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 3, colorScheme: "dark" })).newPage();
  await page.goto(`${SITE}workbench/`);
  await page.locator('.react-flow__node[data-id="objects"]').click();
  await page.waitForTimeout(3500);
  // The rule itself, further down the file, near the top of the editor. rule.json says where it is, in CSS pixels.
  await page.locator(".cm-scroller").last().evaluate((el) => (el.scrollTop = 0));
  const rule = page.locator(".cm-line", { hasText: "when d.status similar to '(In Earth orbit" });
  for (let i = 0; i < 60 && !(await rule.count()); i++) {
    await page.locator(".cm-scroller").last().evaluate((el) => (el.scrollTop += 90));
    await page.waitForTimeout(120);
  }
  await page.locator(".cm-scroller").last().evaluate((el, y) => (el.scrollTop += y), (await rule.boundingBox()).y - 380);
  await page.waitForTimeout(800);
  const panel = await page.locator(".cm-editor").last().boundingBox();
  fs.writeFileSync(path.join(SHOTS, "rule.json"), JSON.stringify({ rule: await rule.boundingBox(), panel }));
  await page.screenshot({ path: path.join(SHOTS, "bench-code.png") });
  await page.getByRole("tab", { name: /^Data/ }).last().click();
  await page.waitForTimeout(3500);
  await page.screenshot({ path: path.join(SHOTS, "bench-data.png") });
  await browser.close();
}
