/**
 * The project behind the film, filmed: its graph, and its page while somebody corrects an answer.
 * Writes shots/app (not in git), which film/film.ts reads.
 *
 *   node help/privacy-laws/capture.mjs http://127.0.0.1:7471
 *
 * Serve a copy of examples/privacy_laws in which the reviewer has disputed a rule planted for Oregon (README.md).
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { launch } from "../../tools/browser.mjs";

const dir = path.join(path.dirname(fileURLToPath(import.meta.url)), "shots", "app");
const [source] = process.argv.slice(2);
if (!source) {
  console.error("usage: node help/privacy-laws/capture.mjs <exuvia url>");
  process.exit(2);
}
fs.rmSync(dir, { recursive: true, force: true });
fs.mkdirSync(dir, { recursive: true });
// The whole browser is told the scale: the page is in a frame, which otherwise lays itself out at a third of the width.
const browser = await launch({ args: ["--force-device-scale-factor=3"] });
const context = await browser.newContext({ viewport: { width: 1280, height: 720 }, deviceScaleFactor: 3, colorScheme: "light", locale: "en-US" });
await context.addInitScript(() => localStorage.setItem("exuvia-theme", "light"));
const page = await context.newPage();
const states = {};

// The graph, as large as the window lets it be.
await page.goto(source);
await page.locator('.react-flow__node[data-id="matrix"]').waitFor();
for (const name of ["Collapse the side panel", "Collapse the inspector", "Fit View"]) {
  await page.getByRole("button", { name, exact: true }).click().catch(() => {});
  await page.waitForTimeout(500);
}
await page.waitForTimeout(900);
await page.screenshot({ path: path.join(dir, "graph.png") });
for (const node of await page.locator(".react-flow__node").all()) {
  const box = await node.boundingBox(), id = await node.getAttribute("data-id");
  if (box) states[`node:${id}`] = [box.x, box.y, box.width, box.height];
}

// The page, in a window of its own.
await page.goto(`${source}/?app=state_privacy_laws`.replace("//?", "/?"));
const frame = () => page.frames().find((f) => f !== page.mainFrame() && f.url().startsWith("about:")) ?? page.mainFrame();
await page.waitForTimeout(4000);
const view = frame();
await view.locator(".map button").first().waitFor();
const keep = async (name, target) => {
  const box = target && (await target.boundingBox());
  await page.screenshot({ path: path.join(dir, `${name}.png`) });
  states[name] = box ? [box.x, box.y, box.width, box.height] : null;
};
await keep("map", view.locator('.map button[title="Oregon"]'));
await view.locator('.map button[title="Oregon"]').click();
const cure = view.locator(".state article").nth(2);
const why = cure.getByRole("button", { name: /Reasoning/ });
await why.evaluate((e) => e.closest(".state").scrollIntoView());
await page.waitForTimeout(400);
await keep("oregon", why);
await why.click();
await cure.evaluate((e) => e.scrollIntoView());
await page.waitForTimeout(400);
const value = cure.locator("form input").nth(0), from = cure.locator("form input").nth(1), save = cure.getByRole("button", { name: "Save" });
await keep("form", value);
await value.fill("none");
await from.fill("https://www.doj.state.or.us/consumer-protection/for-businesses/privacy-law-faqs-for-businesses/");
await keep("filled", save);
await save.click();
await cure.locator(".status", { hasText: "corrected" }).waitFor({ timeout: 60000 });
await cure.getByText("It stands over").waitFor({ timeout: 60000 });
await page.waitForTimeout(800);
await cure.evaluate((e) => e.scrollIntoView());
await keep("corrected", cure.locator(".value"));
fs.writeFileSync(path.join(dir, "states.json"), JSON.stringify(states));
console.log(JSON.stringify(states));
await browser.close();
