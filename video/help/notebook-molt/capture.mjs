/**
 * What the film shows of exuvia, taken from exuvia: Claude Code asked for one
 * node, the graph it lands in, that node's chart, a node's kept runs, and the
 * published climate app playing its 177 years. Writes shots/ (not in git), which film/film.ts reads.
 *
 *   # in the repo root: a clean copy of the project in a folder with a name fit for the camera, run and served
 *   mkdir <home> && cp -r examples/climate_warming <home>/climate_warming
 *   uvx exuvia run <home>/climate_warming && uvx exuvia serve <home>/climate_warming --port 7461
 *   # in video/
 *   node help/notebook-molt/capture.mjs agent <home>    # adds a node to that copy: a new copy for another take
 *   node help/notebook-molt/capture.mjs runs            # after agent: that node's chart, and three more runs of it
 *   node help/notebook-molt/capture.mjs page            # the live demo
 *
 *   # the same project (with the node `agent` made) keeping its outputs in a bucket: any S3 store, a local one here
 *   uvx --from 'moto[server]' moto_server -p 9000 && curl -X PUT http://127.0.0.1:9000/acme-data
 *   export EXUVIA_ARTIFACT_STORE=s3://acme-data/exuvia EXUVIA_S3_ENDPOINT=http://127.0.0.1:9000 AWS_ACCESS_KEY_ID=demo AWS_SECRET_ACCESS_KEY=demo
 *   uvx exuvia run <copy> && uvx exuvia serve <copy> --port 7463
 *   node help/notebook-molt/capture.mjs lake
 *
 *   # a hub with made-up people and projects, which the site's own capture fills (site/tools/capture.mjs)
 *   EXUVIA_AUTH=headers EXUVIA_ADMINS=ada uvx exuvia hub <empty folder> --port 7432
 *   (cd ../site && node tools/capture.mjs hub http://127.0.0.1:7432 --out <any folder>)
 *   node help/notebook-molt/capture.mjs team
 *
 * `agent` needs `claude` signed in, as own-agent does (../own-agent/video.mjs).
 */
import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { launch } from "../../tools/browser.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SHOTS = path.join(HERE, "shots");
const APP = "http://127.0.0.1:7461/";
const HUB = "http://127.0.0.1:7432/";
const LAKE = "http://127.0.0.1:7463/";
const DEMO = "https://exuvia.run/demos/climate-warming/";
const ASK = "Add a SQL node: the planet's average temperature per year, with a line chart. Run it.";
const [part, home] = process.argv.slice(2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const clean = (name) => {
  const dir = path.join(SHOTS, name);
  fs.rmSync(dir, { recursive: true, force: true });
  fs.mkdirSync(dir, { recursive: true });
  return dir;
};
const number = (i) => String(i).padStart(4, "0");

/** Photographs a page until told to stop, each picture with the second it was taken. */
function filming(page, name, begun) {
  const dir = clean(name);
  const frames = [];
  let on = true;
  const done = (async () => {
    while (on) {
      const at = (Date.now() - begun) / 1000;
      const file = `${number(frames.length)}.jpg`;
      await page.screenshot({ path: path.join(dir, file), type: "jpeg", quality: 90 });
      frames.push([+at.toFixed(2), file]);
      await sleep(60);
    }
    fs.writeFileSync(path.join(dir, "frames.json"), JSON.stringify(frames));
  })();
  return async () => {
    on = false;
    await done;
    return frames.length;
  };
}

async function agent() {
  const project = path.join(path.resolve(home), "climate_warming");
  // Claude Code as someone already has it: past its first-run screens, dark, trusting this folder, with exuvia's tools allowed.
  fs.writeFileSync(path.join(home, ".claude.json"), JSON.stringify({ hasCompletedOnboarding: true, hasSeenAutoDefaultNotice: true, theme: "dark", projects: { [project]: { hasTrustDialogAccepted: true } } }));
  fs.writeFileSync(path.join(project, ".mcp.json"), JSON.stringify({ mcpServers: { exuvia: { type: "http", url: `${APP}mcp` } } }));
  fs.mkdirSync(path.join(project, ".claude"), { recursive: true });
  fs.writeFileSync(path.join(project, ".claude", "settings.json"), JSON.stringify({ enableAllProjectMcpServers: true, spinnerTipsEnabled: false, permissions: { allow: ["mcp__exuvia"] } }));

  const child = spawn("python3", [path.join(HERE, "..", "tools", "terminal.py"), "--port", "7462", "--home", home, "--cwd", project, "--title", "Claude Code"], { stdio: ["ignore", "pipe", "inherit"] });
  await new Promise((resolve) => child.stdout.once("data", resolve));
  const browser = await launch();
  try {
    const dark = { colorScheme: "dark", deviceScaleFactor: 3 };
    const shell = await (await browser.newContext({ ...dark, viewport: { width: 600, height: 560 } })).newPage();
    await shell.route("**/", async (route) => {
      const response = await route.fetch();
      // The film draws the window round it.
      await route.fulfill({ response, body: (await response.text()).replace("</style>", ".window{width:100vw;height:100vh;border:0;border-radius:0}.bar{display:none}.window{grid-template:100%/100%}#term{min-width:0;overflow:hidden}</style>") });
    });
    await shell.goto("http://127.0.0.1:7462/");
    await shell.waitForFunction("window.READY === true");
    const text = () => shell.evaluate(() => window.screenText());
    const until = async (test, seconds, what) => {
      for (const end = Date.now() + seconds * 1000; !(await test()); await sleep(100)) if (Date.now() > end) throw new Error(`${what}; the terminal ends:\n${(await text()).slice(-1200)}`);
    };
    await shell.keyboard.type("claude\n");
    await until(async () => /❯/.test(await text()), 60, "claude never started");
    await sleep(5000);
    // Its start screen (the version, whatever is news that week) is not what the film is about.
    await shell.keyboard.type("/clear\n");
    await sleep(2500);

    const context = await browser.newContext({ ...dark, viewport: { width: 760, height: 1000 } });
    await context.addInitScript(() => localStorage.setItem("exuvia-theme", "dark"));
    const app = await context.newPage();
    await app.goto(APP);
    await app.locator('.react-flow__node[data-id="planet_monthly"]').waitFor();
    for (const name of ["Close Activity", "Collapse the side panel", "Collapse the inspector", "Fit View"]) {
      const button = app.getByRole("button", { name, exact: true });
      if (await button.isVisible().catch(() => false)) await button.click();
      await sleep(400);
    }
    await app.mouse.move(380, 990);
    await sleep(1000);

    const boxes = async () => {
      const all = {};
      for (const el of await app.locator(".react-flow__node").all()) all[await el.getAttribute("data-id")] = await el.boundingBox();
      return all;
    };
    const before = await boxes();
    await app.screenshot({ path: path.join(SHOTS, "graph-before.png") });

    const begun = Date.now();
    const marks = {};
    const mark = (name) => (marks[name] = +((Date.now() - begun) / 1000).toFixed(2));
    const stops = [filming(shell, "claude", begun), filming(app, "graph", begun)];
    const had = new Set(fs.readdirSync(path.join(project, "nodes")));
    await sleep(500);
    mark("type");
    for (const c of ASK) {
      await shell.keyboard.type(c);
      await sleep(35);
    }
    await sleep(400);
    await shell.keyboard.press("Enter");
    mark("sent");
    let node;
    await until(() => (node = fs.readdirSync(path.join(project, "nodes")).find((f) => f.endsWith(".sql") && !had.has(f))), 240, "no new node");
    mark("file");
    node = node.replace(/\.sql$/, "");
    let quiet = 0;
    await until(async () => (quiet = /esc to interrupt/.test((await text()).slice(-700)) ? 0 : quiet + 1) > 25, 300, "claude is still at work");
    mark("done");
    await sleep(1500);
    const count = await Promise.all(stops.map((stop) => stop()));
    const after = await boxes();

    fs.writeFileSync(path.join(SHOTS, "agent.json"), JSON.stringify({ node, ask: ASK, marks, before, after, sql: fs.readFileSync(path.join(project, "nodes", `${node}.sql`), "utf8") }, null, 1));
    console.log(count, node, marks);
  } finally {
    await browser.close();
    child.kill("SIGTERM");
  }
}

/** The node Claude Code made: its chart, then its runs, once it has been run a few more times from the button. */
async function runs() {
  const { node } = JSON.parse(fs.readFileSync(path.join(SHOTS, "agent.json"), "utf8"));
  const browser = await launch();
  try {
    const context = await browser.newContext({ colorScheme: "dark", deviceScaleFactor: 3, viewport: { width: 600, height: 780 } });
    await context.addInitScript(() => localStorage.setItem("exuvia-theme", "dark"));
    const app = await context.newPage();
    app.setDefaultTimeout(8000);
    await app.goto(APP);
    // Not a real click: at this height the minimap lies over the nodes at the right.
    await app.locator(`.react-flow__node[data-id="${node}"]`).dispatchEvent("click");
    const tabs = app.getByRole("tablist", { name: /code, data, runs/ });
    await tabs.getByRole("tab", { name: /^Data/ }).click();
    // The app says an agent is at work for a while after it has stopped.
    await app.getByText("An agent is working").waitFor({ state: "hidden", timeout: 90000 });
    await sleep(2000);
    await app.screenshot({ path: path.join(SHOTS, "data.png") });
    await tabs.getByRole("tab", { name: /^Runs/ }).click();
    for (let i = 0; i < 3; i++) {
      await app.getByRole("button", { name: "Run", exact: true }).last().click();
      await sleep(3000);
    }
    await app.mouse.move(380, 755);
    await sleep(800);
    await app.screenshot({ path: path.join(SHOTS, "runs.png") });
    // The film's notebook plots the same numbers: each full year's mean.
    const { rows } = await (await fetch(`${APP}api/nodes/planet_monthly/data?limit=5000`)).json();
    const years = Map.groupBy(rows, ([year]) => year);
    const yearly = [...years].filter(([, months]) => months.length === 12).map(([year, months]) => [year, +(months.reduce((sum, [, , v]) => sum + v, 0) / 12).toFixed(3)]);
    fs.writeFileSync(path.join(SHOTS, "yearly.json"), JSON.stringify(yearly));
    console.log("runs", yearly.length, yearly.at(-1));
  } finally {
    await browser.close();
  }
}

/** The project's own lake: what each node has in the bucket, and a query over it. */
async function lake() {
  const browser = await launch();
  try {
    const context = await browser.newContext({ colorScheme: "dark", deviceScaleFactor: 3, viewport: { width: 640, height: 760 } });
    await context.addInitScript(() => localStorage.setItem("exuvia-theme", "dark"));
    const app = await context.newPage();
    app.setDefaultTimeout(15000);
    await app.goto(`${LAKE}#storage`);
    await app.getByText("Outputs by node").waitFor();
    await sleep(1000);
    await app.screenshot({ path: path.join(SHOTS, "storage.png") });
    await app.goto(`${LAKE}#data`);
    const editor = app.locator(".cm-content").filter({ visible: true }).first();
    await editor.click();
    await app.keyboard.press("ControlOrMeta+a");
    await app.keyboard.type("select year::text as year, anomaly_c from planet_yearly\norder by anomaly_c desc limit 5");
    await app.keyboard.press("Escape");
    await app.getByRole("button", { name: "Run query" }).filter({ visible: true }).first().click();
    await sleep(2500);
    await app.screenshot({ path: path.join(SHOTS, "query.png") });
    console.log("lake");
  } finally {
    await browser.close();
  }
}

/** A hub with people on it: who asks to come in, which projects ask for a database, and what the audit log says of it. */
async function team() {
  const browser = await launch();
  try {
    const headers = { "X-Forwarded-User": "ada", "X-Forwarded-Email": "ada@example.com" };
    const context = await browser.newContext({ colorScheme: "dark", deviceScaleFactor: 3, viewport: { width: 640, height: 640 }, extraHTTPHeaders: headers });
    await context.addInitScript(() => localStorage.setItem("exuvia-theme", "dark"));
    const hub = await context.newPage();
    hub.setDefaultTimeout(15000);
    await hub.goto(`${HUB}p/markets/`);
    await hub.getByRole("button", { name: "Share" }).first().click();
    await hub.getByText("Asking for access", { exact: false }).waitFor();
    await sleep(800);
    await hub.screenshot({ path: path.join(SHOTS, "share.png") });
    await hub.goto(`${HUB}admin?section=databases`);
    await hub.getByRole("button", { name: "Approve" }).first().waitFor();
    await sleep(800);
    await hub.screenshot({ path: path.join(SHOTS, "databases.png") });
    await hub.goto(`${HUB}admin?section=audit`);
    await hub.getByText("Denied", { exact: true }).nth(1).waitFor();
    await sleep(800);
    await hub.screenshot({ path: path.join(SHOTS, "audit.png") });
    console.log("team");
  } finally {
    await browser.close();
  }
}

/** The published page, a frame at a time: its clock moves only when `step` is called (as in ../climate-warming/capture.mjs). */
async function page(count) {
  const browser = await launch({ args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"] });
  try {
    const context = await browser.newContext({ viewport: { width: 800, height: 744 }, deviceScaleFactor: 2.5, locale: "en-US" });
    await context.addInitScript(() => {
      let queue = [];
      let now = 0;
      let quiet = false;
      window.requestAnimationFrame = (f) => queue.push(f);
      window.cancelAnimationFrame = () => {};
      for (const name of ["drawArrays", "drawArraysInstanced"]) {
        const draw = WebGL2RenderingContext.prototype[name];
        WebGL2RenderingContext.prototype[name] = function (...args) {
          if (!quiet) draw.apply(this, args);
        };
      }
      window.step = (ms, skip = false) => {
        now += ms;
        quiet = skip;
        const due = queue;
        queue = [];
        for (const f of due) f(now);
        for (const a of document.getAnimations()) {
          a.pause();
          a.currentTime = (a.currentTime ?? 0) + ms;
        }
      };
    });
    const live = await context.newPage();
    await live.goto(`${DEMO}#explore`);
    await live.locator(".planet.exploring").waitFor({ timeout: 60000 });
    await live.evaluate(() => {
      for (let i = 0; i < 60; i++) step(600, true);
    });
    await live.getByRole("button", { name: /Play 1850/ }).click();
    const dir = clean("page");
    for (let f = 0; f < count; f++) {
      await live.evaluate(() => {
        // Three times its speed: 1850 to now takes it a quarter of a minute.
        for (let i = 0; i < 5; i++) step(1000 / 60, true);
        step(1000 / 60);
      });
      await live.screenshot({ path: path.join(dir, `${number(f)}.jpg`), type: "jpeg", quality: 92 });
    }
    console.log(`page: ${count} frames`);
  } finally {
    await browser.close();
  }
}

if (part === "agent" && home) await agent();
else if (part === "runs") await runs();
else if (part === "lake") await lake();
else if (part === "team") await team();
else if (part === "page") await page(+(home ?? 180));
else {
  console.error("usage: node help/notebook-molt/capture.mjs agent <home> | runs | lake | team | page");
  process.exit(2);
}
