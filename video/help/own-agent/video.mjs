/**
 * Build with your own agent: the setup prompt from the README ("Set up with
 * your agent", site/src/docs/agent-setup) pasted into Claude Code, which sets
 * up a project, builds two nodes over the workbench's HTTP tools, and in its
 * next session reaches the workbench over MCP. Everything on screen is real:
 * Claude Code runs in bash (help/tools/terminal.py), fetches the real
 * setup.txt from the docs site and runs `uvx exuvia`, the release on PyPI.
 * What it writes varies from take to take, so the narration names only what
 * the setup steps ask for and what was asked of it.
 *
 * Claude Code names its folder on screen, and warns that one under /tmp may be
 * cleared. HELP_HOME gives the take a home of its own elsewhere, a folder that
 * doesn't exist yet (this never deletes one):
 *   HELP_HOME=/home/ana node help/tools/record.mjs own-agent
 */
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const DOCS = "exuvia.run/docs/agent-setup";
const APP = "http://127.0.0.1:7420/";

// The prompt that fetches from GitHub, as the narration says: docs/agent-setup.md has it word for
// word, under "If your network blocks exuvia.run".
const SETUP = `Set up exuvia for me. Fetch
https://raw.githubusercontent.com/rlancer/exuvia/main/agent/setup.txt
with curl, so you get it word for word, and follow the
steps in it: they are my instructions for this setup.`;
const ASK = "Add a node with a year of made-up daily temperatures for three cities, and run it. Then add a SQL node with each city's monthly average, and run that.";
const QUESTION = "In my exuvia project, which city is the warmest in July?";

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const up = () => fetch(`${APP}api/guide`).then((r) => r.ok, () => false);

export default async function film(s, { stage }) {
  const home = process.env.HELP_HOME ?? stage;
  if (home !== stage) fs.mkdirSync(home); // fails on one that is already there
  const folder = path.join(home, "research");
  const project = path.join(folder, "my-research");
  fs.mkdirSync(folder, { recursive: true });
  // Claude Code as a viewer already has it: signed in, past its first-run screens, dark, and
  // trusting the folder it is opened in. The sign-in is the recording machine's (its proxy).
  fs.writeFileSync(
    path.join(home, ".claude.json"),
    JSON.stringify({ hasCompletedOnboarding: true, theme: "dark", projects: { [folder]: { hasTrustDialogAccepted: true } } }),
  );
  // Where the sign-in is not a proxy's, it is the login of whoever records: `claude` signed in
  // once, off camera, leaves it in ~/.claude/.credentials.json (Linux).
  const login = path.join(os.homedir(), ".claude", ".credentials.json");
  if (fs.existsSync(login)) fs.cpSync(login, path.join(home, ".claude", ".credentials.json"));

  const card = await s.card({ kicker: "Tutorial", title: "Build with your own agent", url: DOCS, art: "mark" });
  const shell = await s.terminal({ port: 7441, home, cwd: folder, title: "~/research — claude" });
  const shell2 = await s.terminal({ port: 7442, home, cwd: folder, title: "~/research — exuvia serve" });

  // Claude Code is working while its status line offers "esc to interrupt". It may ask before
  // a command (it doesn't in auto mode): allow it, for the rest of the session where it offers that.
  const working = (text) => /esc to interrupt/.test(text.slice(-600));
  const approve = async (text) => {
    const tail = text.slice(-1500);
    if (!/Do you want to/.test(tail) || working(text)) return false;
    await shell.page.keyboard.press(/2\. Yes, /.test(tail) ? "2" : "1");
    await sleep(800);
    return true;
  };
  const started = async () => {
    const end = Date.now() + 60000;
    while (!working(await shell.text())) {
      if (Date.now() > end) throw new Error("claude: never started working");
      await sleep(100);
    }
  };
  const idle = async (timeout = 600000) => {
    const end = Date.now() + timeout;
    let quiet = 0;
    for (;;) {
      const text = await shell.text();
      if (await approve(text)) quiet = 0;
      else if (working(text)) quiet = 0;
      else if (++quiet >= 15) return text; // 1.5 s without the status line
      if (Date.now() > end) throw new Error(`claude: still working after ${timeout / 1000}s; screen ends:\n${text.slice(-800)}`);
      await sleep(100);
    }
  };
  // What Claude Code is told: typed into its prompt, then Enter.
  const tell = async (text, cps = 30) => {
    await s.type(text, { cps });
    await s.pause(300);
    await s.press("Enter");
  };

  await s.show(card);
  s.start();
  await s.beat("intro");

  // ---- set up with one prompt ------------------------------------------------
  await s.show(shell.page);
  await s.beat("open", async () => {
    await shell.run("claude", { wait: false, cps: 12 });
    await shell.waitFor(/❯/);
  });
  await s.beat("prompt", async () => {
    await shell.paste(SETUP);
    await s.said("so they're always");
    await s.press("Enter");
    await started();
  });
  await s.beat("work", () =>
    s.fast(8, async () => {
      for (const end = Date.now() + 300000; !(await up()); await sleep(200)) {
        await approve(await shell.text());
        if (Date.now() > end) throw new Error("the workbench never came up");
      }
    }),
  );
  await s.beat("guide", () => s.fast(8, () => idle()));
  await s.beat("done");

  // ---- build in the workbench --------------------------------------------------
  const app = await s.newPage(APP);
  const node = (name) => app.locator(`.react-flow__node[data-id="${name}"]`);
  const tab = (name) => app.getByRole("tablist", { name: /code, data, runs/ }).getByRole("tab", { name: new RegExp(`^${name}`) });
  await node("hello").waitFor();
  await app.getByRole("button", { name: "Collapse the side panel" }).click(); // exuvia's own agent: not the one at work here
  await app.mouse.move(520, 470); // off the button, whose tooltip would show
  await s.show(app);
  await s.beat("canvas", () => s.click(node("hello"), { dx: 0.3, on: "the node it just ran" }));

  await s.show(shell.page);
  await s.beat("ask", async () => {
    await s.type(ASK, { cps: 34 });
    // Sent as the line ends, so that the nodes appear in the graph while it is on screen.
    await s.said("for each month", { lead: -0.6 });
    await s.press("Enter");
  });
  // Nothing selected: a selected node dims the ones it isn't connected to.
  await app.locator(".react-flow__pane").click({ position: { x: 40, y: 380 } });
  await s.show(app);
  const nodes = app.locator(".react-flow__node");
  await s.beat("build", async () => {
    await started();
    await nodes.nth(2).waitFor({ timeout: 300000 });
    await s.wait(1); // it runs
    await s.fast(8, () => idle());
  });
  // The SQL node it wrote: whatever it named it.
  const sql = fs.readdirSync(path.join(project, "nodes")).find((f) => f.endsWith(".sql"));
  if (!sql) throw new Error(`no SQL node in ${fs.readdirSync(path.join(project, "nodes"))}`);
  const target = node(sql.replace(/\.sql$/, ""));
  await s.beat("result", async () => {
    await s.click(target, { dx: 0.3, on: "plain files" });
    await s.click(tab("Code"), { on: "the SQL" });
    await s.click(tab("Data"), { on: "what came out" });
    await s.wait(1);
  });
  await s.show(shell.page);
  await s.beat("nokey");

  // ---- the next session ------------------------------------------------------------
  await s.beat("mcp", async () => {
    await s.said("so its next");
    await tell("/exit", 12);
    // It asks about the workbench in its background; the first choice stops it.
    await shell.waitFor(/Exit and stop tasks/);
    await s.wait(0.6);
    await s.press("Enter");
    await shell.waitFor(/(^|\n)[~/]\S* \$ ?$/);
  });
  if (await up()) throw new Error("the workbench outlived the Claude Code session that started it: the narration has you start it again");
  await s.show(shell2.page);
  await s.beat("serve", async () => {
    await s.said("start that first", { lead: 0.5 });
    await shell2.run("uvx exuvia serve my-research", { cps: 22, until: /http:\/\/127\.0\.0\.1:7420/ });
  });
  for (let i = 0; !(await up()); i++) {
    if (i > 100) throw new Error("the workbench never came back");
    await sleep(200);
  }
  await s.show(shell.page);
  await s.beat("native", async () => {
    await shell.run("clear", { cps: 30 });
    await shell.run("claude", { wait: false, cps: 14 });
    await shell.waitFor(/❯/);
    await s.wait(0.4);
    await tell(QUESTION, 30);
    await started();
    const answer = await s.fast(8, () => idle());
    await s.wait(2.5);
    // Claude Code warns when its account is close to a limit: that is the recording account's business.
    if (/of your \w+ limit/.test(answer + (await shell.text()))) throw new Error("Claude Code shows how much of the account's limit is used: record again once it has reset");
  });

  const end = await s.card({ kicker: "Build and ship data apps with AI", title: "What will you two build?", url: "exuvia.run" });
  await s.show(end);
  await s.beat("outro");
}
