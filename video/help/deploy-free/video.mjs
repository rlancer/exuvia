/**
 * Deploy free: the app from Getting started (examples/quakes is what the
 * agent made in that video), put online with `exuvia setup cloudflare --publish`.
 *
 * What runs on this machine is real, in a draft too: the app, publish-view,
 * the setup command, the commit and the push. What needs two accounts is not
 * in a draft: standin/gh acts the GitHub CLI out, the workflow's own commands
 * run here on a fresh clone in place of GitHub's runner, and the app they
 * build is served from here. Each of those is labelled on screen. A finished
 * take is to show the real ones: it stops until that is filmed.
 */
import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const EXAMPLE = path.join(HERE, "../../../examples/quakes");
const DOCS = "exuvia.run/docs/deploy-free";
const CRON = "17 7 * * *";
const LIVE = 7434;

/** A label over the page, for what a draft acts out. */
async function standin(page, text) {
  await page.evaluate((t) => {
    const badge = document.createElement("div");
    badge.textContent = `DRAFT · ${t}`;
    badge.style.cssText =
      "position:fixed;left:50%;bottom:22px;transform:translateX(-50%);z-index:99999;padding:7px 14px;border-radius:7px;" +
      "background:#ffcf5c;color:#1b1400;font:600 14px Inter,system-ui,sans-serif;white-space:nowrap";
    document.body.append(badge);
  }, text);
}

export default async function film(s, { stage, draft }) {
  if (!draft) throw new Error("the deploy itself is not filmed yet: it needs a GitHub and a Cloudflare account. Record with --draft");
  const project = path.join(stage, "quakes");
  // The app's own files only: examples/quakes is deployed, so what this video writes is there already.
  for (const folder of ["nodes", "views"]) fs.cpSync(path.join(EXAMPLE, folder), path.join(project, folder), { recursive: true });
  fs.writeFileSync(
    path.join(stage, ".gitconfig"),
    `[user]\n\tname = You\n\temail = you@example.com\n[url "${stage}/.standin/"]\n\tinsteadOf = https://github.com/you/\n`,
  );
  process.env.PATH = `${path.join(HERE, "standin")}:${process.env.PATH}`;

  const card = await s.card({ kicker: "Tutorial", title: "Deploy free", url: DOCS, art: "earth" });
  const plan = await s.card({ kicker: "Two free accounts", title: "GitHub builds it. Cloudflare serves it.", url: DOCS, art: "graph" });
  const shell = await s.terminal({ port: 7431, home: stage, title: "~" });
  const runner = await s.terminal({ port: 7432, home: path.join(stage, ".runner"), title: "GitHub Actions: Refresh data and deploy app" });
  const back = await s.terminal({ port: 7433, home: stage, title: "~" });

  // Off camera: the project has been run, as it was in Getting started, and its app is open.
  const run = (command, args, options = {}) =>
    new Promise((resolve, reject) => {
      const child = spawn(command, args, { cwd: stage, stdio: "ignore", ...options });
      child.on("exit", (code) => (code ? reject(new Error(`${command} ${args.join(" ")} exited ${code}`)) : resolve()));
    });
  await run("uvx", ["exuvia", "run", "quakes"]);
  const serve = spawn("uvx", ["exuvia", "serve", "quakes", "--port", "7420"], { cwd: stage, stdio: "ignore", detached: true });
  let site;
  try {
    for (let i = 0; ; i++) {
      if (await fetch("http://127.0.0.1:7420/").then((r) => r.ok, () => false)) break;
      if (i > 120) throw new Error("exuvia serve did not start");
      await new Promise((resolve) => setTimeout(resolve, 500));
    }
    const app = await s.newPage("http://127.0.0.1:7420/?app=earthquakes");
    await app.waitForTimeout(5000); // the map is drawn

    await s.show(card);
    s.start();
    await s.beat("intro");
    await s.show(app);
    await s.beat("app", () => s.wait(2));

    // ---- plain files ----------------------------------------------------------------
    await s.show(shell.page);
    await s.beat("build", async () => {
      await s.said("publish-view", { lead: 0.6 });
      await shell.run("uvx exuvia publish-view quakes earthquakes --out quakes/dist", { cps: 26 });
      await shell.run("ls quakes/dist quakes/dist/*/");
    });
    await s.show(plan);
    await s.beat("plan");

    // ---- one command ------------------------------------------------------------------
    await s.show(shell.page);
    await s.beat("command", async () => {
      await shell.run("clear");
      await standin(shell.page, "GitHub is acted out here: nothing leaves this machine");
      await s.said("exuvia setup", { lead: 0.3 });
      await shell.run(`uvx exuvia setup cloudflare quakes --cron "${CRON}" --publish`, { until: /Publish\? \[y\/N\]/, cps: 15 });
    });
    await s.beat("check", () => s.wait(2));
    await s.beat("yes", async () => {
      await s.said("yes");
      await s.type("y", { cps: 8 });
      await s.press("Enter");
      await shell.waitFor(/Paste your secret/);
    });
    await s.beat("secrets", async () => {
      await s.said("an API token");
      await s.type("a-stand-in-token", { cps: 40 }); // hidden, as gh hides it
      await s.press("Enter");
      await shell.waitFor(/saved {2}CLOUDFLARE_API_TOKEN[\s\S]*Paste your secret/);
      await s.said("your account ID");
      await s.type("a-stand-in-id", { cps: 40 });
      await s.press("Enter");
      await shell.waitFor(/Pushed\./);
    });

    // ---- what GitHub does with it ---------------------------------------------------------
    await standin(runner.page, "stands in for GitHub: the same commands, on a fresh clone");
    await s.show(runner.page);
    await s.beat("deploy", async () => {
      await runner.run(`git clone -q ${stage}/.standin/quakes.git app && cd app`, { cps: 40 });
      await s.said("runs the Python", { lead: 0.8 });
      await runner.run("uvx exuvia run .", { cps: 30 });
      await runner.run("uvx exuvia publish-view . earthquakes --out dist --no-precompress", { cps: 40 });
    });
    site = spawn("python3", ["-m", "http.server", String(LIVE), "-d", path.join(stage, ".runner", "app", "dist")], { stdio: "ignore" });
    await new Promise((resolve) => setTimeout(resolve, 1000));
    const live = await s.newPage(`http://127.0.0.1:${LIVE}/`);
    await live.waitForTimeout(3000);
    await standin(live, "stands in for https://quakes.<you>.workers.dev");
    await s.show(live);
    await s.beat("live", async () => {
      await s.wait(2.5);
      await live.mouse.move(640, 400);
      for (let i = 0; i < 24; i++) {
        await live.mouse.wheel(0, 16);
        await s.wait(0.04);
      }
    });

    // ---- from here on ------------------------------------------------------------------------
    await s.show(back.page);
    await s.beat("refresh", () => back.run("grep -A 3 schedule quakes/.github/workflows/deploy.yml", { cps: 26 }));
    const docs = await s.newPage(`https://${DOCS}/#what-the-free-tiers-leave-out`);
    await docs.waitForTimeout(1000);
    await s.show(docs);
    await s.beat("limits");

    const end = await s.card({ kicker: "Build and ship data apps with AI", title: "What will you put online?", url: "exuvia.run" });
    await s.show(end);
    await s.beat("outro");
  } finally {
    site?.kill();
    process.kill(-serve.pid, "SIGINT");
  }
}
