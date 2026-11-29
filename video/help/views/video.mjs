/**
 * Building a view: the agent writes a view over two nodes, we change it by
 * hand in the view's Code tab, make one node live, and open the view as an
 * app. Everything on screen is real: `uvx exuvia serve` in bash
 * (help/tools/terminal.py), and the built-in agent on OpenRouter.
 *
 * What the agent writes varies from take to take, so the hand edits only
 * touch what every take has had: view.json's "title" line, and the chart's
 * `"line"` mark in App.tsx. A take where either is missing stops with an
 * error, rather than film an edit that isn't there.
 */
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const DOCS = "exuvia.lobster.mp/docs/views";
const APP = "http://127.0.0.1:7420/";
const PROMPT = "Make a view called signups: daily sign-ups per plan as a line chart, with the number of accounts waiting in the queue as a big number above it.";
// The default model wrote a broken view in four takes out of four (rlancer/exuvia#266);
// Claude Sonnet wrote a working one every time.
const MODEL = "anthropic/claude-sonnet-5.5";

// The project, made before the camera rolls. Dates are strings: a date column
// reaches a view as epoch milliseconds (rlancer/exuvia#268).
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

    time.sleep(6)  # the approval service takes its time
    return pd.DataFrame({"waiting": [random.randint(3, 40)], "as_of": [pd.Timestamp.now().floor("s")]})
`;

export default async function film(s, { stage }) {
  const home = stage;
  const project = path.join(home, "growth");
  execFileSync("uvx", ["exuvia", "init", "growth"], { cwd: home, stdio: "ignore" });
  fs.rmSync(path.join(project, "nodes", "hello.py"));
  fs.writeFileSync(path.join(project, "nodes", "signups.py"), SIGNUPS_PY);
  fs.writeFileSync(path.join(project, "nodes", "queue.py"), QUEUE_PY);
  fs.appendFileSync(path.join(project, ".env"), `OPENROUTER_API_KEY=sk-or-...\nEXUVIA_MODEL=${MODEL}\n`);
  execFileSync("uvx", ["exuvia", "run", "growth"], { cwd: home, stdio: "ignore" });

  const card = await s.card({ kicker: "exuvia tutorial", title: "Building a view", url: DOCS });
  const shell = await s.terminal({ port: 7431, home, title: "~ — exuvia serve" });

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

  await s.show(card);
  s.start();
  await s.beat("intro");

  // ---- the project and the workbench ------------------------------------
  await s.show(shell.page);
  let app;
  const node = (name) => app.locator(`.react-flow__node[data-id="${name}"]`);
  const tab = (name) => app.getByRole("tablist", { name: /code, data, runs/ }).getByRole("tab", { name: new RegExp(`^${name}`) });
  const top = (name) => app.getByRole("tab", { name: new RegExp(`^${name}`) }).first();
  const editor = () => app.locator(".cm-editor").first();
  const save = () => s.shortcut("Control+s", 900);
  await s.beat("project", async () => {
    await shell.run("uvx exuvia serve growth", { until: /http:\/\/127\.0\.0\.1:7420/ });
    app = await s.newPage();
    // The address is printed a moment before the server takes connections.
    for (let i = 0; ; i++) {
      try {
        await app.goto(APP);
        break;
      } catch (error) {
        if (i > 40) throw error;
        await new Promise((r) => setTimeout(r, 250));
      }
    }
    await node("queue").waitFor();
    await s.show(app);
    await s.said("Signups is");
    await s.hover(node("signups"), 1.2, { dx: 0.5, dy: 0.3 });
    await s.said("Queue is");
    await s.hover(node("queue"), 1, { dx: 0.5, dy: 0.3 });
  });

  // ---- the agent writes it -------------------------------------------------
  const agentBox = app.getByRole("textbox").last();
  await s.beat("ask", async () => {
    await s.click(agentBox);
    await s.type(PROMPT, { cps: 24 });
    await s.press("Enter");
  });
  await s.beat("agentwork", async () => {
    await app.getByRole("button", { name: /^Stop/ }).waitFor({ timeout: 30000 }).catch(() => {});
    await app.getByRole("button", { name: /^Stop/ }).waitFor({ state: "hidden", timeout: 300000 });
    await s.wait(0.8);
  });
  if (!fs.existsSync(path.join(project, "views", "signups", "view.json"))) throw new Error("the agent wrote no views/signups");

  await s.beat("open", async () => {
    await s.click(top("Views"));
    await s.wait(0.6);
    await s.hover(app.getByText("Reads", { exact: true }).first(), 0.8, { dx: 3 });
  });
  await s.beat("sandbox", async () => {
    await s.hover(app.locator("iframe").first(), 1.5, { dx: 0.5, dy: 0.25 });
  });

  // ---- by hand ---------------------------------------------------------------
  const files = "views/signups";
  await s.beat("code", async () => {
    await s.click(app.getByRole("tab", { name: /^Code/ }).first());
    await s.click(app.getByText("view.json", { exact: true }).first());
    await editor().waitFor();
    await s.said("reads,");
    const [line] = find(`${files}/view.json`, '"reads"');
    const at = await s.codeAt(line, "indent");
    await s.move(at.x + 30, at.y);
  });
  await s.beat("pin", async () => {
    const [line] = find(`${files}/view.json`, '"title"');
    await s.clickCode(line, "end");
    await s.press("Enter");
    await s.type('"canvas": true,', { cps: 12 });
    await s.said("save");
    await save();
    expectIn(`${files}/view.json`, '"canvas": true');
  });
  await s.beat("tsx", async () => {
    await s.click(app.getByText("App.tsx", { exact: true }).first());
    await s.wait(0.6);
    const [line, col] = find(`${files}/App.tsx`, '"line"');
    await s.said("change the mark");
    await s.selectCode([line, col + 1], [line, col + 5], editor());
    await s.type("area", { cps: 10 });
    await s.said("save");
    await save();
    expectIn(`${files}/App.tsx`, '"area"');
  });
  await s.beat("rebuild", async () => {
    await s.click(app.getByRole("tab", { name: "View", exact: true }));
    await s.said("every save");
    await s.hover(app.getByRole("tab", { name: /^History/ }).first(), 1);
  });
  await s.beat("canvas", async () => {
    await s.click(top("Graph"));
    await s.wait(0.8);
    await s.hover(app.locator(".react-flow__node").filter({ hasText: "Sign-ups" }).first(), 1, { dx: 0.5, dy: 0.1 });
  });

  // ---- live nodes -------------------------------------------------------------
  await s.beat("live", async () => {
    await s.click(node("queue"), { dx: 0.3 });
    await s.click(tab("Code"));
    await editor().waitFor();
    await s.said("live equals");
    const [line, col] = find("nodes/queue.py", "@exuvia.node(");
    await s.clickCode(line, col + "@exuvia.node(".length);
    await s.type("live=True", { cps: 10 });
    await s.press("Escape"); // the editor's completions
    await s.said("Save");
    await save();
    expectIn("nodes/queue.py", "live=True");
  });
  await s.beat("refresh", async () => {
    await s.click(top("Views"));
    await app.getByText("Refreshing").first().waitFor({ timeout: 10000 }).catch(() => console.warn("no Refreshing seen"));
    await s.hover(app.locator("iframe").first(), 1, { dx: 0.15, dy: 0.15 });
    await app.getByText("Refreshing").first().waitFor({ state: "hidden", timeout: 60000 });
  });
  await s.beat("seconds", async () => {
    await s.click(top("Graph"));
    await s.wait(0.4);
    const [line, col] = find("nodes/queue.py", "live=True");
    await s.said("Give it a number");
    await s.selectCode([line, col + 5], [line, col + 9], editor());
    await s.type("300", { cps: 10 });
    await s.press("Escape");
    await save();
    expectIn("nodes/queue.py", "live=300");
  });

  // ---- as an app -----------------------------------------------------------------
  await s.beat("app", async () => {
    await s.click(top("Views"));
    await s.wait(0.5);
    const popup = app.context().waitForEvent("page");
    await s.click(app.getByRole("button", { name: "Open as an app" }));
    const standalone = await popup;
    await standalone.waitForLoadState();
    await standalone.getByRole("button", { name: "Tools" }).waitFor();
    await s.show(standalone);
    await s.wait(1);
    await s.said("One Tools");
    await s.click(standalone.getByRole("button", { name: "Tools" }));
    await s.wait(2);
  });

  const end = await s.card({ kicker: "exuvia docs", title: "Views", url: DOCS });
  await s.show(end);
  await s.beat("outro");
}
