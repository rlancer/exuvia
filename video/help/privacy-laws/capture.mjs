/**
 * The project behind the film, filmed: the workbench and the page. Each part writes shots/<part> (not in git),
 * pictures and a states.json with where things were, which film/film.ts reads. README.md says how to make the projects.
 *
 *   node help/privacy-laws/capture.mjs intro <url> <folder>   a copy of examples/quakes that has not run: what a box is
 *   node help/privacy-laws/capture.mjs build <url> <folder>   a folder with no nodes yet: the request typed, and boxes that appear
 *   node help/privacy-laws/capture.mjs research <url>   the first copy below, after its run: the list, the researcher's code and its answers
 *   node help/privacy-laws/capture.mjs run <url>        a copy that has not run yet: its graph, running
 *   node help/privacy-laws/capture.mjs quotes <url>     the first copy again: the code that checks a quote, and the quotes it checked
 *   node help/privacy-laws/capture.mjs verdicts <url>   the copy with the planted rule: what the reviewer said
 *   node help/privacy-laws/capture.mjs correct <url>    the same copy: somebody corrects the planted rule (it can be done once)
 *   node help/privacy-laws/capture.mjs post <url>       a copy whose answer for Oregon changed: the post on its timeline
 *   node help/privacy-laws/capture.mjs stop <url>       a copy with ten states and a key: the review, stopped and run again. IT PAYS FOR MODEL CALLS
 *   node help/privacy-laws/capture.mjs log <url>        the same copy after it: the end of the stopped run's log. Free
 *   node help/privacy-laws/capture.mjs page <address>   the published page
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { launch } from "../../tools/browser.mjs";

const PARTS = ["intro", "build", "research", "run", "quotes", "answers", "verdicts", "correct", "post", "stop", "log", "page"];
const [part, address, folder] = process.argv.slice(2);
if (!PARTS.includes(part) || !address) {
  console.error(`usage: node help/privacy-laws/capture.mjs ${PARTS.join("|")} <address>`);
  process.exit(2);
}
const source = address.replace(/\/$/, "");
const dir = path.join(path.dirname(fileURLToPath(import.meta.url)), "shots", part);
fs.rmSync(dir, { recursive: true, force: true });
fs.mkdirSync(dir, { recursive: true });
// The whole browser is told the scale: the page is in a frame, which otherwise lays itself out at a third of the width.
const SCALE = part === "run" ? 6 : 3;
const browser = await launch({ args: [`--force-device-scale-factor=${SCALE}`] });
const context = await browser.newContext({ viewport: { width: 1280, height: 720 }, deviceScaleFactor: SCALE, colorScheme: "light", locale: "en-US" });
await context.addInitScript(() => localStorage.setItem("exuvia-theme", "light"));
const page = await context.newPage();
const states = {};
const press = (name) => page.getByRole("button", { name, exact: true }).first().click();
const node = (id) => page.locator(`.react-flow__node[data-id="${id}"]`);
/** A picture each time what `text` returns has changed, until `done`. */
async function watch(name, clip, text, done, limit = 600000) {
  const frames = [], begun = Date.now();
  let last = null;
  for (;;) {
    const end = await done(), now = await text();
    if (now !== last || end) {
      last = now;
      const file = `${name}-${String(frames.length).padStart(3, "0")}.jpg`;
      await page.screenshot({ path: path.join(dir, file), type: "jpeg", quality: 93, clip });
      frames.push([+((Date.now() - begun) / 1000).toFixed(2), file, now.slice(0, 200)]);
    }
    if (end) return frames;
    if (Date.now() - begun > limit) throw new Error(`${name} took too long`);
    await page.waitForTimeout(60);
  }
}
const tab = (name) => page.getByRole("tablist", { name: /code, data, runs/ }).getByRole("tab", { name: new RegExp(`^${name}`) });
/** The panel at the right, where a node's code and runs are. */
const PANEL = { x: 757, y: 84, width: 483, height: 300 };

const QUESTION = "Research the privacy law of every US state: when does it start, whom does it cover, and how long does a business get to fix a violation? Show the sentence each answer rests on.";
const EXAMPLE = path.join(path.dirname(fileURLToPath(import.meta.url)), "../../../examples/privacy_laws");
/** Whether each box is new, running, stale or fresh. */
const boxes = () => page.locator(".react-flow__node").evaluateAll((all) => all.map((n) => `${n.dataset.id} ${/running|queued|fresh|new|stale|missing|ready/.exec(n.innerText.toLowerCase().split("\n").slice(-3).join(" "))?.[0]}`).join("|"));
const CANVAS = { x: 0, y: 84, width: 1240, height: 636 };
const where = async (clip) => {
  for (const n of await page.locator(".react-flow__node").all()) {
    const b = await n.boundingBox();
    states[await n.getAttribute("data-id")] = [b.x - clip.x, b.y - clip.y, b.width, b.height];
  }
};

if (part === "intro") {
  await page.goto(source);
  await node("strong_quakes").waitFor();
  for (const name of ["Collapse the side panel", "Collapse the inspector", "Fit View"]) {
    await press(name);
    await page.waitForTimeout(500);
  }
  await page.waitForTimeout(700);
  await where(CANVAS);
  await page.screenshot({ path: path.join(dir, "new.png"), clip: CANVAS });
  const activity = page.getByRole("button", { name: "Close Activity" });
  const quiet = async () => { if (await activity.isVisible().catch(() => false)) await activity.click(); };
  await page.getByRole("button", { name: /Run stale/ }).first().click();
  states.first = await watch("first", CANVAS, boxes, async () => { await quiet(); return page.getByText("3 fresh").isVisible(); });
  // One file is changed: only that box, and what is after it, is out of date.
  const file = path.join(folder, "nodes", "strong_quakes.sql");
  fs.writeFileSync(file, fs.readFileSync(file, "utf8").replace("mag >= 5.0", "mag >= 4.5"));
  await node("strong_quakes").filter({ hasText: "stale" }).waitFor({ timeout: 20000 });
  await page.waitForTimeout(500);
  await page.screenshot({ path: path.join(dir, "stale.png"), clip: CANVAS });
  await page.getByRole("button", { name: /Run stale/ }).first().click();
  states.second = await watch("second", CANVAS, boxes, async () => { await quiet(); return page.getByText("3 fresh").isVisible(); });
  await press("Open the inspector");
  await page.waitForTimeout(600);
  await node("weekly_earthquakes").click();
  await page.waitForTimeout(1200);
  await page.screenshot({ path: path.join(dir, "code.png") });
  await tab("Data").click();
  await page.waitForTimeout(2000);
  await page.screenshot({ path: path.join(dir, "data.png") });
}

if (part === "build") {
  await page.goto(source);
  await page.getByRole("heading", { name: "What do you want to build?" }).waitFor();
  const box = page.getByRole("textbox").first();
  await page.waitForTimeout(800);
  await page.screenshot({ path: path.join(dir, "ask-000.jpg"), type: "jpeg", quality: 93 });
  await box.click();
  const words = QUESTION.split(" ");
  states.ask = ["ask-000.jpg"];
  for (let i = 0; i < words.length; i += 2) {
    await page.keyboard.insertText(`${words.slice(i, i + 2).join(" ")} `);
    const file = `ask-${String(states.ask.length).padStart(3, "0")}.jpg`;
    await page.screenshot({ path: path.join(dir, file), type: "jpeg", quality: 93 });
    states.ask.push(file);
  }
  // A stand-in for the agent at work: the example's files, put there one after the other.
  states.boxes = [];
  for (const item of ["exuvia.json", "lib", "data", "nodes/states.py", "nodes/findings.py", "nodes/judged.py", "nodes/corrections.py", "nodes/matrix.sql", "nodes/changes.py", "views/state_privacy_laws"]) {
    fs.cpSync(path.join(EXAMPLE, item), path.join(folder, item), { recursive: true });
    if (!/nodes|views/.test(item)) continue;
    const id = path.basename(item).replace(/\.\w+$/, "");
    await page.locator(".react-flow__node").filter({ hasText: item.startsWith("views") ? "State privacy laws" : id }).first().waitFor({ timeout: 30000 });
    if (!states.boxes.length) for (const name of ["Collapse the side panel", "Collapse the inspector"]) await press(name).catch(() => {});
    await page.waitForTimeout(500);
    await press("Fit View").catch(() => {});
    await page.waitForTimeout(900);
    const file = `box-${states.boxes.length}.png`;
    await page.screenshot({ path: path.join(dir, file), clip: CANVAS });
    states.boxes.push(file);
  }
}

if (part === "research") {
  await page.goto(source);
  await node("findings").waitFor();
  await press("Collapse the side panel");
  await node("states").click();
  await page.waitForTimeout(700);
  await tab("Data").click();
  await page.waitForTimeout(1800);
  await page.screenshot({ path: path.join(dir, "list.png") });
  await node("findings").click();
  await tab("Code").click();
  await page.waitForTimeout(900);
  const line = page.getByText("run = llm.run_tools(", { exact: false }).first();
  await page.mouse.move(980, 480);
  for (let i = 0; i < 120; i++) {
    const b = (await line.count()) ? await line.boundingBox({ timeout: 500 }).catch(() => null) : null;
    if (b && b.y < 330) break;
    await page.mouse.wheel(0, 60);
    await page.waitForTimeout(40);
  }
  await page.waitForTimeout(500);
  await page.screenshot({ path: path.join(dir, "code-llm.png") });
  const at = await line.boundingBox();
  states.model = [at.x, at.y, at.width, at.height];
}

if (part === "run") {
  await page.goto(source);
  await node("matrix").waitFor();
  for (const name of ["Collapse the side panel", "Collapse the inspector", "Fit View"]) {
    await press(name);
    await page.waitForTimeout(500);
  }
  await page.waitForTimeout(800);
  const clip = { x: 400, y: 85, width: 400, height: 610 };
  await page.getByRole("button", { name: /Run stale/ }).first().click();
  const activity = page.getByRole("button", { name: "Close Activity" });
  states.frames = await watch("run", clip, () => page.locator(".react-flow__node").evaluateAll((all) => all.map((n) => `${n.dataset.id} ${/running|queued|fresh|new|stale/.exec(n.innerText.toLowerCase().split("\n").slice(-3).join(" "))?.[0]}`).join("|")),
    async () => {
      if (await activity.isVisible().catch(() => false)) await activity.click();
      return page.getByText("6 fresh").isVisible();
    });
  for (const n of await page.locator(".react-flow__node").all()) {
    const b = await n.boundingBox();
    states[await n.getAttribute("data-id")] = [b.x - clip.x, b.y - clip.y, b.width, b.height];
  }
}

if (part === "quotes") {
  await page.goto(source);
  await node("findings").waitFor();
  await press("Collapse the side panel");
  await node("findings").click();
  await page.waitForTimeout(1200);
  await page.screenshot({ path: path.join(dir, "code-top.png") });
  // On to where a quote is checked.
  const line = page.getByText("reader.check(x.url", { exact: false }).first();
  await page.mouse.move(980, 480);
  for (let i = 0; i < 80; i++) {
    const b = (await line.count()) ? await line.boundingBox({ timeout: 500 }).catch(() => null) : null;
    if (b && b.y < 430) break;
    await page.mouse.wheel(0, 60);
    await page.waitForTimeout(40);
  }
  await page.waitForTimeout(600);
  await page.screenshot({ path: path.join(dir, "code-check.png") });
  const at = await line.boundingBox();
  states.check = at && [at.x, at.y, at.width, at.height];
}

const QUERIES = {
  answers: "select state, value as starts, quote\nfrom findings\nwhere field = 'effective_date' and value <> 'no law'\norder by value",
  quotes: "select state, value, quote, quote_check\nfrom findings\nwhere field = 'cure_days' and value not in ('none', 'no law')\norder by state",
  verdicts: "select state, value, verdict, better_value, why\nfrom judged\nwhere field = 'cure_days' and value <> 'no law' and verdict <> 'cannot tell'\norder by verdict = 'wrong' desc, state",
};
if (QUERIES[part]) {
  await page.goto(`${source}/#data/findings`);
  await page.reload();
  await page.waitForTimeout(1500);
  await press("Collapse the side panel").catch(() => {});
  await page.getByRole("button", { name: "Query this table" }).click();
  await page.waitForTimeout(700);
  await page.locator(".cm-content, .monaco-editor textarea, [role=textbox]").last().click();
  await page.keyboard.press("Control+a");
  await page.keyboard.insertText(QUERIES[part]);
  await page.keyboard.press("Escape");
  await press("Run query");
  await page.waitForTimeout(1800);
  await page.mouse.move(640, 700);
  await page.screenshot({ path: path.join(dir, "table.png") });
}

if (part === "post") {
  await page.goto(`${source}/#timeline`);
  await page.waitForTimeout(1500);
  await press("Collapse the side panel");
  await page.getByText("Include runs people started").click();
  await page.getByText("1 answer changed").waitFor();
  await page.waitForTimeout(2500);
  await page.screenshot({ path: path.join(dir, "post.png") });
}

if (part === "stop") {
  await page.goto(source);
  await node("judged").waitFor();
  await press("Collapse the side panel");
  await node("judged").click();
  await page.getByText("Runs", { exact: true }).first().click();
  await page.waitForTimeout(700);
  // The panel's own words, without the seconds that count up in it.
  const text = () => page.locator("body").evaluate((b) => b.innerText.split("\n").filter((l) => /states|kept the|cancelled|success|running ·|failed ·/.test(l)).join("|").replace(/[\d.]+m?s( ago)?|just now/g, ""));
  await press("Run");
  await page.getByText(/of 10 states/).first().waitFor({ timeout: 120000 });
  states.first = await watch("first", PANEL, text, () => page.getByText(/[4-9] of 10 states/).first().isVisible());
  const b = await page.getByRole("button", { name: "Stop", exact: true }).first().boundingBox();
  states.stop = [b.x - PANEL.x, b.y - PANEL.y, b.width, b.height];
  await press("Stop");
  await page.getByText(/kept the \d+ rows/).waitFor({ timeout: 60000 });
  await page.waitForTimeout(500);
  await page.screenshot({ path: path.join(dir, "stopped.png"), clip: PANEL });
  states.kept = await page.getByText(/kept the \d+ rows/).first().innerText();
  const r = await page.getByRole("button", { name: "Run", exact: true }).first().boundingBox();
  states.run = [r.x - PANEL.x, r.y - PANEL.y, r.width, r.height];
  await press("Run");
  await page.getByText(/of \d+ states/).first().waitFor({ timeout: 120000 });
  states.second = await watch("second", PANEL, text, () => page.getByText(/^success/).first().isVisible());
}

if (part === "log") {
  await page.goto(source);
  await node("judged").waitFor();
  await press("Collapse the side panel");
  await node("judged").click();
  await page.getByText("Runs", { exact: true }).first().click();
  await page.waitForTimeout(700);
  await page.getByText("cancelled").first().click();
  const line = page.getByText(/kept the \d+ rows/).first();
  await line.waitFor();
  await line.evaluate((e) => { for (let p = e; p; p = p.parentElement) p.scrollTop = p.scrollHeight; });
  await page.waitForTimeout(600);
  await page.screenshot({ path: path.join(dir, "log.png") });
  const range = await line.evaluate((e) => {
    const text = [...e.childNodes].find((n) => n.nodeType === 3 && n.data.includes("kept the")) ?? e.firstChild, r = document.createRange(), i = text.data?.indexOf("exuvia: kept") ?? 0;
    r.setStart(text, i); r.setEnd(text, text.data.trimEnd().length);
    const b = r.getBoundingClientRect();
    return [b.x, b.y, b.width, b.height];
  });
  states.kept = range;
}

if (part === "page") {
  await page.goto(`${source}/`);
  const at = (code) => page.locator(".map button", { hasText: code });
  await at("VA").waitFor();
  await page.waitForTimeout(1500);
  await page.screenshot({ path: path.join(dir, "top.png") });
  await page.evaluate(() => document.querySelector(".top").scrollIntoView());
  for (const code of ["MD", "VA", "TX", "CA"]) {
    const b = await at(code).boundingBox();
    states[code] = [b.x, b.y, b.width, b.height];
    await at(code).click();
    await page.mouse.move(640, 5);
    await page.waitForTimeout(400);
    await page.screenshot({ path: path.join(dir, `${code}.png`) });
  }
}

if (part === "correct") {
// The page, in a window of its own.
await page.goto(`${source}/?app=state_privacy_laws`);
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
}

fs.writeFileSync(path.join(dir, "states.json"), JSON.stringify(states));
console.log(JSON.stringify(states).slice(0, 3000));
await browser.close();
