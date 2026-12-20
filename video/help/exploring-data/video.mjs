/**
 * Exploring a node's data: the Data tab (README "Nodes": the chart and the
 * Data tab; site/src/docs: canvas, downloads) on one node of made-up taxi
 * rides (rides.py, from a fixed seed, so every take has the same rows and
 * the same chart). Everything on screen is real: the project is made with
 * `uvx exuvia init` before filming, the workbench is `uvx exuvia serve`, and
 * the prompt filter asks the model through OpenRouter.
 */
import { execFileSync } from "node:child_process";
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
const PROMPT = "rides with surge pricing above 1.5 paid in cash";

export default async function film(s, { stage }) {
  const home = stage;
  const project = path.join(home, "taxi");
  // The project, made before filming: exuvia init, then rides.py in place of hello.py, and a
  // model key for the prompt filter (the recording machine's proxy puts the real one in).
  execFileSync("uvx", ["exuvia", "init", "taxi"], { cwd: home, stdio: "ignore" });
  fs.rmSync(path.join(project, "nodes", "hello.py"));
  fs.copyFileSync(path.join(HERE, "rides.py"), path.join(project, "nodes", "rides.py"));
  fs.appendFileSync(path.join(project, ".env"), "OPENROUTER_API_KEY=sk-or-...\n");
  const downloads = path.join(home, "Downloads");
  fs.mkdirSync(downloads, { recursive: true });

  const card = await s.card({ kicker: "exuvia tutorial", title: "Exploring a node's data", url: DOCS });
  const shell = await s.terminal({ port: 7451, home, title: "~ — exuvia serve" });
  const shell2 = await s.terminal({ port: 7452, home, title: "~" });

  await s.show(card);
  s.start();
  await s.beat("intro");

  // ---- run a node and open its data ----------------------------------------------
  await s.show(shell.page);
  await s.beat("project", async () => {
    await shell.run("ls taxi/nodes", { cps: 14 });
    await s.said("Start the workbench");
    await shell.run("uvx exuvia serve taxi", { until: /http:\/\/127\.0\.0\.1:7420/ });
  });

  const app = await s.newPage();
  for (let i = 0; ; i++) {
    try {
      await app.goto(APP);
      break;
    } catch (error) {
      if (i > 40) throw error;
      await new Promise((r) => setTimeout(r, 250));
    }
  }
  const node = app.locator('.react-flow__node[data-id="rides"]');
  const tab = (name) => app.getByRole("tablist", { name: /code, data, runs/ }).getByRole("tab", { name: new RegExp(`^${name}`) });
  await node.waitFor();
  // The agent's side panel folded away: the inspector gets its room.
  await app.getByRole("button", { name: "Collapse the side panel" }).click();
  await s.show(app);

  await s.beat("run", async () => {
    await s.click(node, { dx: 0.3 });
    await s.said("run it");
    await s.click(app.getByRole("button", { name: "Run", exact: true }));
    await tab("Data").and(app.locator('[aria-selected="true"]')).waitFor({ timeout: 120000 });
  });
  const table = app.getByRole("tabpanel").last();
  await s.beat("shape", async () => {
    await s.hover(app.getByText(/^Data shape/), 0.8, { dx: 0.3 });
    await s.said("Under the chart");
    await s.move(1000, 640);
    for (let i = 0; i < 6; i++) {
      await app.mouse.wheel(0, 260);
      await s.wait(0.35);
    }
    await s.wait(0.6);
    for (let i = 0; i < 6; i++) {
      await app.mouse.wheel(0, -400);
      await s.wait(0.1);
    }
  });

  const chart = table.locator(".vega-embed").first();
  const dlg = app.getByRole("dialog", { name: "rides" });
  await s.beat("full", async () => {
    await s.hover(chart, 0.5, { dx: 0.6, dy: 0.4 });
    await s.click(app.getByRole("button", { name: "Full screen" }).first());
    await s.said("open the rows");
    await s.click(dlg.getByRole("button", { name: "The rows" }));
  });

  // ---- quick insights, sort, filters (full screen) ------------------------------------
  const header = (name) => dlg.getByRole("button", { name, exact: true });
  await s.beat("insights", async () => {
    await s.wait(0.5);
    await s.hover(header("rating"), 1.2, { dy: 3 });
    await s.said("the smallest");
    await s.hover(header("fare"), 1.2, { dy: 3.8 });
  });
  await s.beat("sort", async () => {
    await s.click(header("fare"));
    await s.said("again");
    await s.click(header("fare"));
  });
  const columnFilter = async (column, test, value) => {
    await s.click(dlg.getByRole("button", { name: `Filter ${column}` }));
    const pop = app.getByRole("dialog", { name: `Filter ${column}` });
    await s.click(pop.getByRole("combobox"));
    await s.click(app.getByRole("option", { name: test, exact: true }));
    await s.click(pop.getByRole("textbox", { name: "Value" }));
    await s.type(value);
    await s.press("Enter", 600);
    await s.press("Escape", 300);
  };
  await s.beat("colfilter", async () => {
    await columnFilter("zone", "is", "Airport");
  });
  await s.beat("token", async () => {
    await columnFilter("payment", "is", "card");
    await s.said("The cross");
    const remove = dlg.getByRole("button", { name: /^Remove/ });
    await s.click(remove.first());
    await s.click(remove.first());
  });
  const sqlBox = dlg.getByRole("searchbox", { name: "Filter the rows with a SQL condition" }).or(dlg.getByRole("textbox", { name: "Filter the rows with a SQL condition" }));
  await s.beat("sqlfilter", async () => {
    await s.click(sqlBox);
    await s.type("tip = 0 and payment <> 'cash'", { cps: 14 });
    await s.press("Enter", 800);
  });

  // ---- the chart, linked to the rows ----------------------------------------------------
  await s.beat("chart", async () => {
    // The filter off first: it narrows the chart too.
    await s.click(sqlBox);
    await s.shortcut("Control+a", 150);
    await s.press("Backspace", 600);
    await s.said("Drag across");
    // Short rides that cost the most: from 2 to 10 km, between fares of about 38 and 80
    // (the chart is the same every take: rides.py has a fixed seed).
    const box = await dlg.locator(".vega-embed canvas, .vega-embed svg").first().boundingBox();
    const at = (x, y) => [box.x + x, box.y + y];
    const [x0, y0] = at(112, 111);
    const [x1, y1] = at(370, 165);
    await s.move(x0, y0);
    await s.pause(150);
    await app.mouse.down();
    await s.move(x1, y1, { duration: 900 });
    await app.mouse.up();
    await s.wait(1);
  });

  // ---- downloads ------------------------------------------------------------------------
  let file;
  await s.beat("download", async () => {
    await s.click(dlg.getByRole("button", { name: /^Download/ }).last());
    await s.said("The button");
    const saved = app.waitForEvent("download");
    await s.click(app.getByRole("menuitem", { name: /^CSV/ }));
    const download = await saved;
    file = download.suggestedFilename();
    await download.saveAs(path.join(downloads, file));
  });
  await s.show(shell2.page);
  await s.beat("file", async () => {
    await shell2.run("ls ~/Downloads", { cps: 14 });
    await shell2.run(`head -5 ~/Downloads/${file} | cut -c1-90`, { cps: 16 });
    await s.wait(2.5);
  });

  // ---- a SQL query of one's own -------------------------------------------------------------
  await s.show(app);
  await s.beat("sqleditor", async () => {
    await s.click(dlg.getByRole("button", { name: "Clear" }).first());
    await s.said("the code button");
    await s.click(dlg.getByRole("button", { name: "Write a SQL query" }));
    await s.said("Rides and average");
    await s.click(dlg.locator(".cm-editor").first());
    await s.shortcut("Control+a", 150);
    // A line at a time, with the editor's completions closed before each Enter: an open list
    // takes the Enter as its pick (it did in a slow 4K take).
    for (const [i, line] of QUERY.split("\n").entries()) {
      if (i) await s.press("Enter");
      await s.type(line, { cps: 26 });
      await s.pause(300);
      // Escape only with the list open: otherwise it closes the full-screen chart.
      if (await app.locator(".cm-tooltip-autocomplete").isVisible()) await s.press("Escape", 200);
    }
    await s.click(dlg.getByRole("button", { name: "Run", exact: true }));
    await dlg.getByRole("button", { name: "avg_fare" }).waitFor({ timeout: 30000 });
    await s.wait(1.5);
  });

  // ---- a filter in words (the Data tab) ------------------------------------------------------
  const promptBox = table.getByRole("searchbox", { name: "Filter the rows with a prompt" }).or(table.getByRole("textbox", { name: "Filter the rows with a prompt" }));
  await s.beat("prompt", async () => {
    await s.click(dlg.getByRole("button", { name: "Close" }));
    await s.said("a Prompt switch");
    await s.click(app.getByRole("radio", { name: "Prompt" }));
    await s.click(promptBox);
    await s.type(PROMPT, { cps: 20 });
    await s.press("Enter");
    await table.getByText(/^Filtered where/).waitFor({ timeout: 90000 });
    await s.hover(table.getByText(/^Filtered where/), 0.8, { dx: 0.6 });
  });
  await s.beat("promptsql", async () => {
    await s.click(app.getByRole("radio", { name: "SQL" }));
    await s.hover(table.getByRole("searchbox", { name: "Filter the rows with a SQL condition" }).or(table.getByRole("textbox", { name: "Filter the rows with a SQL condition" })), 0.8, { dx: 0.3 });
  });

  const end = await s.card({ kicker: "exuvia docs", title: "Where to go next", url: "exuvia.run/docs/downloads" });
  await s.show(end);
  await s.beat("outro");
}
