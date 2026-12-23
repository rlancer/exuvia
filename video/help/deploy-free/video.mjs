/**
 * Deploy free: the app from Getting started (examples/quakes is what the
 * agent made in that video), put online with `exuvia setup cloudflare --publish`.
 *
 * The app, publish-view, the setup command, the commit and the push are real,
 * and so are the deploy and the live app: the run is the first one of
 * .github/workflows/deploy-quakes.yml, which puts examples/quakes online, and
 * the address is the one it printed (EXUVIA_QUAKES_URL; it names the account,
 * so it is neither here nor on screen). What is acted out is the new GitHub
 * repository and its two secrets (standin/gh), and the video says so on screen.
 */
import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const EXAMPLE = path.join(HERE, "../../../examples/quakes");
const DOCS = "exuvia.run/docs/deploy-free";
const CRON = "17 7 * * *";
const RUN = "https://github.com/rlancer/exuvia/actions/runs/51457839320";
const JOB = "159015287147";
const LIVE = process.env.EXUVIA_QUAKES_URL;

/** A small note in a corner of the page. */
async function note(page, text, { mono = false, top = false } = {}) {
  await page.evaluate(([t, mono, top]) => {
    const el = document.createElement("div");
    el.textContent = t;
    el.style.cssText =
      `position:fixed;right:44px;${top ? "top:28px" : "bottom:40px"};z-index:99999;padding:8px 14px;border-radius:8px;border:1px solid #2b3b66;` +
      `background:#0b1020;color:#c9d6ff;font:500 14px ${mono ? "'JetBrains Mono',ui-monospace,monospace" : "Inter,system-ui,sans-serif"};white-space:nowrap`;
    document.body.append(el);
  }, [text, mono, top]);
}

export default async function film(s, { stage }) {
  if (!LIVE) throw new Error("set EXUVIA_QUAKES_URL to the address at the end of the deploy step's log (deploy-quakes.yml)");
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
  const back = await s.terminal({ port: 7433, home: stage, title: "~" });

  // Off camera: the project has been run, as it was in Getting started, and its app is open.
  const run = (command, args, options = {}) =>
    new Promise((resolve, reject) => {
      const child = spawn(command, args, { cwd: stage, stdio: "ignore", ...options });
      child.on("exit", (code) => (code ? reject(new Error(`${command} ${args.join(" ")} exited ${code}`)) : resolve()));
    });
  await run("uvx", ["exuvia", "run", "quakes"]);
  const serve = spawn("uvx", ["exuvia", "serve", "quakes", "--port", "7420"], { cwd: stage, stdio: "ignore", detached: true });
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
      await note(shell.page, "Re-enacted: the new repository and its secrets");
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
    const job = await s.newPage(`${RUN}/job/${JOB}`);
    const step = (name) => job.getByText(name, { exact: true }).first();
    await step("Deploy to Cloudflare").waitFor();
    await s.show(job);
    await s.beat("deploy", async () => {
      await s.point(step("Run the pipeline and build the app"), { dx: 0.9, on: "runs the Python" });
      await s.point(step("Deploy to Cloudflare"), { dx: 0.9, on: "hands it to" });
    });
    const live = await s.newPage(LIVE);
    await live.waitForTimeout(3000);
    await note(live, "https://quakes.<you>.workers.dev", { mono: true, top: true });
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
    process.kill(-serve.pid, "SIGINT");
  }
}
