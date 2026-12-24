/**
 * Building a view: the agent writes a view over two nodes, we change its chart
 * by hand in the view's Code tab, make one node live, and open the view as an
 * app. Everything on screen is real: `uvx exuvia serve`, started off
 * camera, and the built-in agent on exuvia's own default Claude model. Its key comes from the recording's environment
 * (ANTHROPIC_API_KEY), never from the project's .env.
 *
 * What the agent writes varies from take to take, so the hand edit only
 * touches what every take has had: the chart's `"line"` mark in App.tsx. A
 * take where it is missing stops with an error, rather than film an edit that
 * isn't there.
 */
import { execFileSync, spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const DOCS = "exuvia.run/docs/views";
const APP = "http://127.0.0.1:7420/";
const PROMPT = "Make a view called signups: daily sign-ups per plan as a line chart, with the number of accounts waiting in the queue as a big number above it.";

// The project, made before the camera rolls.
const SIGNUPS_PY = `"""Daily sign-ups per plan over the last eight weeks."""
import exuvia


@exuvia.node()
def signups():
    import numpy as np
    import pandas as pd

    rng = np.random.default_rng(7)
    days = pd.date_range(end=pd.Timestamp.today().normalize(), periods=56)
    plans = {"free": 120, "team": 30, "enterprise": 6}
    rows = [
        {"date": d.strftime("%Y-%m-%d"), "plan": p, "signups": int(rng.poisson(base * (1 + i / 80)))}
        for i, d in enumerate(days)
        for p, base in plans.items()
    ]
    return pd.DataFrame(rows)
`;
const QUEUE_PY = `"""Accounts waiting for approval right now."""
import exuvia


@exuvia.node()
def queue():
    import random
    import time

    import pandas as pd

    time.sleep(10)  # the approval service takes its time
    return pd.DataFrame({"waiting": [random.randint(3, 40)], "as_of": [pd.Timestamp.now().floor("s")]})
`;

export default async function film(s, { stage }) {
  const project = path.join(stage, "growth");
  execFileSync("uvx", ["exuvia", "init", "growth"], { cwd: stage, stdio: "ignore" });
  fs.rmSync(path.join(project, "nodes", "hello.py"));
  fs.writeFileSync(path.join(project, "nodes", "signups.py"), SIGNUPS_PY);
  fs.writeFileSync(path.join(project, "nodes", "queue.py"), QUEUE_PY);
  execFileSync("uvx", ["exuvia", "run", "growth"], { cwd: stage, stdio: "ignore" });

  const card = await s.card({ kicker: "Tutorial", title: "Building a view", url: DOCS, art: "graph" });
  const serve = spawn("uvx", ["exuvia", "serve", "growth", "--port", "7420"], { cwd: stage, stdio: "ignore", detached: true });
  try {
    await take(s, { project, card });
  } finally {
    process.kill(-serve.pid, "SIGINT");
  }
}

async function take(s, { project, card }) {

  // Where some text sits in a project file on disk, as [line, column] for the editor.
  const find = (file, text) => {
    const lines = fs.readFileSync(path.join(project, file), "utf8").split("\n");
    for (let i = 0; i < lines.length; i++) {
      const col = lines[i].indexOf(text);
      if (col >= 0) return [i + 1, col];
    }
    throw new Error(`"${text}" is not in ${file}:\n${lines.join("\n")}`);
  };
  const expectIn = (file, text) => {
    if (!fs.readFileSync(path.join(project, file), "utf8").includes(text)) throw new Error(`the edit didn't land: no "${text}" in ${file}`);
  };

  const app = await s.newPage(APP);
  const node = (name) => app.locator(`.react-flow__node[data-id="${name}"]`);
  const tab = (name) => app.getByRole("tablist", { name: /code, data, runs/ }).getByRole("tab", { name: new RegExp(`^${name}`) });
  const top = (name) => app.getByRole("tab", { name: new RegExp(`^${name}`) }).first();
  const editor = () => app.locator(".cm-editor").first();
  const save = () => s.shortcut("Control+s", 900);
  await node("queue").waitFor();

  await s.show(card);
  s.start();
  await s.beat("intro");
  await s.show(app);
  await s.beat("project", async () => {
    await s.hover(node("signups"), 1, { dx: 0.5, dy: 0.3, on: "the sign-ups" });
    await s.hover(node("queue"), 1, { dx: 0.5, dy: 0.3, on: "the accounts" });
  });

  // ---- the agent writes it -------------------------------------------------
  await s.beat("ask", async () => {
    await s.click(app.getByRole("textbox").last());
    await s.type(PROMPT, { cps: 24 });
    await s.press("Enter");
  });
  await s.beat("work", async () => {
    await s.fast(12, async () => {
      // The agent's Stop button comes with the request and goes with the answer.
      const stop = app.locator('button[aria-label="Stop"]');
      await stop.waitFor({ timeout: 20000 });
      await stop.waitFor({ state: "hidden", timeout: 600000 });
    });
    await s.wait(0.8);
    await s.click(app.getByRole("button", { name: "Collapse the side panel" })); // room for the view
  });
  const files = "views/signups";
  if (!fs.existsSync(path.join(project, files, "view.json"))) throw new Error("the agent wrote no views/signups: film it again");

  const frame = () => app.locator("iframe").first();
  await s.beat("open", async () => {
    await s.click(top("Views"), { on: "here it is" });
    await s.wait(0.6);
    await s.hover(app.getByText("Reads", { exact: true }).first(), 0.8, { dx: 3, on: "It sees" });
  });

  // ---- by hand ---------------------------------------------------------------
  await s.beat("code", async () => {
    await s.click(app.getByRole("tab", { name: /^Code/ }).first());
    await s.click(app.getByText("view.json", { exact: true }).first());
    await editor().waitFor();
    await s.said("which nodes", { lead: 0.4 });
    const at = await s.codeAt(find(`${files}/view.json`, '"reads"')[0], "indent");
    await s.move(at.x + 30, at.y);
  });
  await s.beat("tsx", async () => {
    await s.click(app.getByText("App.tsx", { exact: true }).first());
    const [line, col] = find(`${files}/App.tsx`, '"line"');
    await s.revealLine(line, editor());
    await s.selectCode([line, col + 1], [line, col + 5], editor(), { on: "from a line" });
    await s.type("area", { cps: 10 });
    await s.said("save");
    await save();
    expectIn(`${files}/App.tsx`, '"area"');
  });
  await s.beat("rebuild", async () => {
    await s.click(app.getByRole("tab", { name: "View", exact: true }), { on: "You save" });
    await s.wait(1.5);
  });

  await s.beat("history", async () => {
    await s.click(app.getByRole("tab", { name: /^History/ }).first(), { on: "every save" });
    await s.wait(2);
    await s.click(app.getByRole("tab", { name: "View", exact: true }), { on: "what the agent" });
  });

  // ---- live nodes -------------------------------------------------------------
  await s.beat("live", async () => {
    await s.hover(frame(), 0.6, { dx: 0.12, dy: 0.2 });
    await s.click(top("Graph"), { on: "So open" });
    await s.click(node("queue"), { dx: 0.3 });
    await s.click(tab("Code"));
    await editor().waitFor();
    const [line, col] = find("nodes/queue.py", "@exuvia.node(");
    await s.clickCode(line, col + "@exuvia.node(".length);
    await s.type("live=True", { cps: 12 });
    await s.press("Escape"); // the editor's completions
    await s.said("save");
    await save();
    expectIn("nodes/queue.py", "live=True");
  });
  await s.beat("refresh", async () => {
    await s.click(top("Views"), { on: "opening" });
    const refreshing = app.getByText("Refreshing").first();
    await refreshing.waitFor({ timeout: 10000 });
    await refreshing.waitFor({ state: "hidden", timeout: 60000 });
    await s.wait(1);
  });
  await s.beat("seconds", async () => {
    await s.click(top("Graph"));
    const [line, col] = find("nodes/queue.py", "live=True");
    await s.selectCode([line, col + 5], [line, col + 9], editor(), { on: "Give it" });
    await s.type("300", { cps: 10 });
    await s.press("Escape");
    await save();
    expectIn("nodes/queue.py", "live=300");
  });

  // ---- as an app -----------------------------------------------------------------
  await s.beat("app", async () => {
    await s.click(top("Views"));
    await s.wait(0.4);
    const popup = app.waitForEvent("popup");
    await s.click(app.getByRole("button", { name: "Open as an app" }), { on: "Open the view" });
    const alone = await popup;
    await alone.getByRole("button", { name: "Tools" }).waitFor();
    await s.show(alone);
    await s.wait(3);
  });
  await s.beat("tools", async () => {
    await s.click(s.page.getByRole("button", { name: "Tools" }), { on: "One small" });
    await s.wait(2);
  });

  const end = await s.card({ kicker: "Build and ship data apps with AI", title: "What will yours show?", url: "exuvia.run" });
  await s.show(end);
  await s.beat("outro");
}
