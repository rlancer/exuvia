/**
 * Getting started: one question, asked of the built-in agent, turned into a
 * live app. Everything on screen is real: the commands run in bash
 * (help/tools/terminal.py), the workbench is `uvx exuvia serve`, the agent is
 * the one a user gets with an OpenRouter key, and the earthquakes are the
 * U.S. Geological Survey's for the week it is filmed.
 *
 * The agent writes other files on every take, so nothing here counts on their
 * names: the nodes and the view are found on disk once it has written them.
 */
import fs from "node:fs";
import path from "node:path";

const DOCS = "exuvia.run/docs/getting-started";
const APP = "http://127.0.0.1:7420/";
const QUESTION = "Chart this week's earthquakes around the world, and refresh them every morning.";
const MORE = "Make it an app. Add one SQL node with the quakes of magnitude 4.5 and up, and a view of them: a big world map, with the countries from the public data drawn in, and a list of the biggest. Keep the 4.5 in the SQL only: the app's text says how many strong quakes there are, and never names the limit.";

export default async function film(s, { stage }) {
  const project = path.join(stage, "quakes");
  const card = await s.card({ kicker: "Tutorial", title: "Getting started", url: DOCS, art: "earth" });
  const shell = await s.terminal({ port: 7431, home: stage, title: "~ — exuvia serve" });
  const shell2 = await s.terminal({ port: 7432, home: stage, title: "~" });

  const files = (folder) => (fs.existsSync(path.join(project, folder)) ? fs.readdirSync(path.join(project, folder)) : []);
  const nodeFile = (ext) => files("nodes").find((f) => f.endsWith(ext));
  const read = (file) => fs.readFileSync(path.join(project, file), "utf8").split("\n");

  await s.show(card);
  s.start();
  await s.beat("intro");

  // ---- a key, and the workbench -------------------------------------------------
  await s.show(shell.page);
  await s.beat("key", async () => {
    await s.said("This one's");
    // The proxy in front of the recording adds the real key: this one is what a person would see of theirs.
    await shell.run("export OPENROUTER_API_KEY=sk-or-...");
  });
  await s.beat("serve", async () => {
    await shell.run("uvx exuvia serve quakes", { until: /http:\/\/127\.0\.0\.1:7420/ });
  });

  const app = await s.newPage(APP);
  const node = (name) => app.locator(`.react-flow__node[data-id="${name}"]`);
  const tab = (name) => app.getByRole("tablist", { name: /code, data, runs/ }).getByRole("tab", { name: new RegExp(`^${name}`) });
  const top = (name) => app.getByRole("tab", { name: new RegExp(`^${name}`) }).first();
  const editor = () => app.locator(".cm-editor").first();
  /** Until the agent has answered: its Stop button comes with the request and goes with the answer. (A running node has one too, with no label.) */
  const answered = async () => {
    const stop = app.locator('button[aria-label="Stop"]');
    await stop.waitFor({ timeout: 20000 });
    await stop.waitFor({ state: "hidden", timeout: 600000 });
  };

  // ---- the question -------------------------------------------------------------
  const box = app.getByRole("textbox").first();
  await app.getByRole("heading", { name: "What do you want to build?" }).waitFor();
  await s.show(app);
  await s.beat("ask", async () => {
    await s.click(box, { on: "what do you want" });
    await s.type(QUESTION, { cps: 15 });
    await s.press("Enter");
  });
  await s.beat("work", () => s.fast(8, answered));

  // ---- what it made ---------------------------------------------------------------
  const first = nodeFile(".py")?.replace(/\.py$/, "");
  if (!first) throw new Error("the agent wrote no Python node: film it again");
  await s.beat("node", async () => {
    await s.click(node(first), { dx: 0.3, on: "one node" });
    await s.click(tab("Code"));
    await s.said("it gets the earthquakes");
    const line = read(`nodes/${first}.py`).findIndex((l) => /^def /.test(l)) + 1;
    await s.revealLine(line, editor());
  });
  await s.beat("data", async () => {
    await s.click(tab("Data"));
    await s.wait(1.2);
    await s.click(app.getByRole("button", { name: "Full screen" }).first());
    const full = app.getByRole("dialog", { name: first });
    await s.click(full.getByRole("button", { name: "The rows" }), { on: "with the rows" });
    await s.wait(2.2);
    await s.click(full.getByRole("button", { name: "Close" }));
  });
  await s.beat("schedule", async () => {
    await s.hover(node(first), 1, { dx: 0.55, dy: 0.82, on: "The clock" });
  });

  // ---- an app -----------------------------------------------------------------------
  await s.beat("more", async () => {
    await s.click(app.getByRole("textbox").last());
    await s.type(MORE, { cps: 24 });
    await s.press("Enter");
  });
  await s.beat("build", () => s.fast(16, answered));
  // The agent may write a SQL node for the map's countries too: the one to change is the one with the 4.5.
  const second = files("nodes").find((f) => f.endsWith(".sql") && read(`nodes/${f}`).some((l) => l.includes("4.5")))?.replace(/\.sql$/, "");
  const view = files("views").find((v) => fs.existsSync(path.join(project, "views", v, "view.json")));
  if (!second || !view) throw new Error("the agent wrote no SQL node with 4.5 in it, or no view: film it again");
  const { title } = JSON.parse(read(`views/${view}/view.json`).join("\n"));
  const lines = read(`nodes/${second}.sql`);
  const line = lines.findIndex((l) => !l.trim().startsWith("--") && l.includes("4.5")) + 1;
  if (!line) throw new Error(`no 4.5 in nodes/${second}.sql: film it again`);
  const col = lines[line - 1].indexOf("4.5");

  let live; // the app, in a tab of its own
  // The app must not go on saying 4.5 after the change below.
  for (const file of files(`views/${view}`).filter((f) => /\.tsx?$/.test(f)))
    if (read(`views/${view}/${file}`).some((l) => /\b4\.5\b/.test(l))) console.warn(`views/${view}/${file} says 4.5: look at the app after the change`);

  await s.beat("app", async () => {
    await s.click(top("Views"));
    await s.wait(0.6);
    const open = app.getByRole("button", { name: "Open as an app" });
    if (!(await open.isVisible())) await s.click(app.getByText(title, { exact: true }).first());
    const popup = app.waitForEvent("popup");
    await s.click(open);
    live = await popup;
    await live.waitForLoadState();
    await s.show(live);
    await s.wait(3.5);
  });

  // ---- by hand ----------------------------------------------------------------------
  await app.bringToFront();
  await top("Graph").click();
  await node(second).waitFor();
  await app.locator(".react-flow__controls-fitview").click(); // the whole graph, as the view's card came in
  await app.waitForTimeout(600);
  await s.show(app);
  await s.beat("change", async () => {
    await s.click(node(second), { dx: 0.3, on: "Open the SQL node" });
    await s.click(tab("Code"));
    await s.selectCode([line, col], [line, col + 3], editor());
    await s.type("5.0", { cps: 8 });
    await s.shortcut("Control+s", 900);
    if (!read(`nodes/${second}.sql`).join("\n").includes("5.0")) throw new Error("the change by hand did not reach the file");
  });
  await s.beat("rerun", async () => {
    await s.click(app.getByRole("button", { name: /^Run stale/ }), { on: "run what's stale" });
    await node(second).filter({ hasText: "fresh" }).waitFor({ timeout: 60000 });
    await s.hover(node(first), 0.8, { dx: 0.3, dy: 0.8, on: "The earthquakes" });
  });
  await s.show(live);
  await s.beat("follow", () => s.wait(2));
  await s.show(app);
  await s.beat("history", async () => {
    await s.click(tab("History"), { on: "kept" });
    await s.wait(0.6);
    await s.hover(app.getByRole("tabpanel").last(), 1, { dx: 0.4, dy: 0.2 });
  });

  // ---- out into the world -------------------------------------------------------------
  await s.show(shell2.page);
  await s.beat("ship", async () => {
    await s.said("exuvia setup", { lead: 0.4 });
    await shell2.run("uvx exuvia setup cloudflare quakes");
  });

  const end = await s.card({ kicker: "Build and ship data apps with AI", title: "What do you want to build?", url: "exuvia.run" });
  await s.show(end);
  await s.beat("outro");
}
