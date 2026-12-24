/**
 * Exploring a node's data: the Data tab and its full screen, on one node of
 * made-up taxi rides (rides.py, from a fixed seed, so every take has the same
 * rows and the same chart, and the numbers the narration says stay true).
 * Everything on screen is real: the project is made with `uvx exuvia init`
 * and served off camera, and the filter in words asks exuvia's own default
 * Claude model. Its key comes from the recording's environment
 * (ANTHROPIC_API_KEY), never from the project's .env.
 */
import { execFileSync, spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const DOCS = "exuvia.run/docs/canvas";
const APP = "http://127.0.0.1:7420/";
const QUERY = `select zone, count(*) as rides, round(avg(fare), 2) as avg_fare
from rides
group by zone
order by avg_fare desc`;
const PROMPT = "paid in cash, with prices up by more than half";

export default async function film(s, { stage }) {
  const project = path.join(stage, "taxi");
  execFileSync("uvx", ["exuvia", "init", "taxi"], { cwd: stage, stdio: "ignore" });
  fs.rmSync(path.join(project, "nodes", "hello.py"));
  fs.copyFileSync(path.join(HERE, "rides.py"), path.join(project, "nodes", "rides.py"));
  const card = await s.card({ kicker: "Tutorial", title: "Exploring your data", url: DOCS, art: "earth" });
  const serve = spawn("uvx", ["exuvia", "serve", "taxi", "--port", "7420"], { cwd: stage, stdio: "ignore", detached: true });
  try {
    await take(s, { card });
  } finally {
    process.kill(-serve.pid, "SIGINT");
  }
}

async function take(s, { card }) {
  const app = await s.newPage(APP);
  const node = app.locator('.react-flow__node[data-id="rides"]');
  const tab = (name) => app.getByRole("tablist", { name: /code, data, runs/ }).getByRole("tab", { name: new RegExp(`^${name}`) });
  await node.waitFor();
  await app.getByRole("button", { name: "Collapse the side panel" }).click(); // the agent's: the data gets its room

  await s.show(card);
  s.start();
  await s.beat("intro");

  // ---- run a node and open its data ----------------------------------------------
  await s.show(app);
  await s.beat("run", async () => {
    await s.click(node, { dx: 0.3, on: "makes the rides" });
    await s.click(app.getByRole("button", { name: "Run", exact: true }), { on: "Run it" });
    await tab("Data").and(app.locator('[aria-selected="true"]')).waitFor({ timeout: 120000 });
  });
  const table = app.getByRole("tabpanel").last();
  await s.beat("shape", async () => {
    await s.hover(table.locator(".vega-embed").first(), 0.4, { dx: 0.6, dy: 0.4 });
    await s.said("the rows");
    await s.move(1000, 640);
    for (let i = 0; i < 9; i++) {
      await app.mouse.wheel(0, 260);
      await s.wait(0.3);
    }
  });
  const dlg = app.getByRole("dialog", { name: "rides" });
  await s.beat("full", async () => {
    await s.click(app.getByRole("button", { name: "Full screen" }).first(), { on: "some room" });
    await s.click(dlg.getByRole("button", { name: "The rows" }));
  });

  // ---- quick insights, sort, filters ---------------------------------------------------
  const header = (name) => dlg.getByRole("button", { name, exact: true });
  await s.beat("insights", async () => {
    await s.hover(header("rating"), 1, { dy: 3, on: "no rating" });
    await s.hover(header("fare"), 1, { dy: 3.8, on: "the fares" });
  });
  await s.beat("sort", async () => {
    await s.click(header("fare"), { on: "Click the name" });
    await s.click(header("fare"), { on: "click again" });
    await s.hover(dlg.getByText("Airport", { exact: true }).first(), 0.6, { on: "The airport" });
  });
  await s.beat("funnel", async () => {
    await s.click(dlg.getByRole("button", { name: "Filter zone" }), { on: "The funnel" });
    const pop = app.getByRole("dialog", { name: "Filter zone" });
    await s.click(pop.getByRole("combobox"));
    await s.click(app.getByRole("option", { name: "is", exact: true }));
    await s.click(pop.getByRole("textbox", { name: "Value" }));
    await s.type("Airport");
    await s.press("Enter", 600);
    await s.press("Escape", 300);
    await s.wait(1);
  });
  const box = (kind) => {
    const name = `Filter the rows with a ${kind}`;
    return dlg.getByRole("searchbox", { name }).or(dlg.getByRole("textbox", { name }));
  };
  const sqlBox = box("SQL condition");
  await s.beat("sql", async () => {
    await s.click(dlg.getByRole("button", { name: /^Remove/ }).first());
    await s.click(sqlBox);
    await s.type("tip = 0 and payment <> 'cash'", { cps: 14 });
    await s.press("Enter", 800);
    await s.wait(0.6);
  });

  // ---- the chart, linked to the rows ----------------------------------------------------
  await s.beat("chart", async () => {
    // The filter off first: it narrows the chart too.
    await s.click(sqlBox);
    await s.shortcut("Control+a", 150);
    await s.press("Backspace", 600);
    // Short rides that cost the most: 3 to 10 km, for 41 to 75, just over the band where most rides are.
    const area = await dlg.locator(".vega-embed canvas, .vega-embed svg").first().boundingBox();
    await s.move(area.x + 144, area.y + 97, { on: "Drag across" });
    await app.mouse.down();
    await s.move(area.x + 370, area.y + 134, { duration: 900 });
    await app.mouse.up();
    await s.wait(1.5);
  });
  await s.beat("download", async () => {
    await s.click(dlg.getByRole("button", { name: /^Download/ }).last(), { on: "Download" });
    const saved = app.waitForEvent("download");
    await s.click(app.getByRole("menuitem", { name: /^Excel/ }), { on: "Excel" });
    await saved;
  });

  // ---- a query of one's own ----------------------------------------------------------------
  await s.beat("query", async () => {
    await s.click(dlg.getByRole("button", { name: "Clear" }).first());
    await s.click(dlg.getByRole("button", { name: "Write a SQL query" }), { on: "write a whole" });
    await s.click(dlg.locator(".cm-editor").first());
    await s.shortcut("Control+a", 150);
    // A line at a time, with the editor's completions closed before each Enter: an open list
    // takes the Enter as its pick (it did in a slow 4K take).
    for (const [i, line] of QUERY.split("\n").entries()) {
      if (i) await s.press("Enter");
      await s.type(line, { cps: 30 });
      await s.pause(300);
      // Escape only with the list open: otherwise it closes the full screen.
      if (await app.locator(".cm-tooltip-autocomplete").isVisible()) await s.press("Escape", 200);
    }
    await s.click(dlg.getByRole("button", { name: "Run", exact: true }));
    await dlg.getByRole("button", { name: "avg_fare" }).waitFor({ timeout: 30000 });
  });
  await s.beat("answer", () => s.hover(dlg.getByText("Airport", { exact: true }).first(), 1, { on: "An airport" }));

  // ---- a filter in words -----------------------------------------------------------------------
  await s.beat("prompt", async () => {
    await s.click(dlg.getByRole("button", { name: "Back to the rows" }));
    await s.click(dlg.getByRole("radio", { name: "Prompt" }), { on: "just say" });
    await s.click(box("prompt"));
    await s.type(PROMPT, { cps: 20 });
    await s.press("Enter");
    await dlg.getByText(/^Filtered where/).waitFor({ timeout: 90000 });
  });
  await s.beat("words", () => s.hover(dlg.getByText(/^Filtered where/), 1, { dx: 0.6, on: "shows it to you" }));

  const end = await s.card({ kicker: "Build and ship data apps with AI", title: "What's hiding in yours?", url: "exuvia.run" });
  await s.show(end);
  await s.beat("outro");
}
