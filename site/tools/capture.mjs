/**
 * Captures the site's product screenshots from a running exuvia, and the
 * social cards and video posters from the site's own /card/ pages. Uses the Chrome (or Edge)
 * already on the machine, or the browser CHROME_PATH names, so there is no
 * browser download. Every product shot is 1440x900 at twice the pixels, in
 * the dark theme, and lands in src/assets/shots/.
 *
 *   # in exuvia/: serve a scratch copy of the example, with an agent key set
 *   cp -r examples/markets /tmp/markets && uv run exuvia serve /tmp/markets --port 7431
 *   # in exuvia/site/
 *   node tools/capture.mjs app http://127.0.0.1:7431
 *       -> workbench, downloads, data, history, packages, files, views, view-code, data-tab,
 *          data-table, data-sources, timeline, docs-tab, notebook, storage, agent
 *
 *   # a hub on an empty directory, with sign-in from headers, ada as admin, and an agent key set
 *   EXUVIA_AUTH=headers EXUVIA_ADMINS=ada uv run exuvia hub /tmp/hub --port 7432
 *   node tools/capture.mjs hub http://127.0.0.1:7432           -> hub, share, data-keys, admin-keys, connect,
 *                                                                 admin-resources, admin-audit
 *
 *   # either mode at 3x, somewhere else: the overview video's 4K shots, beside the site's, not over them
 *   node tools/capture.mjs app http://127.0.0.1:7431 --scale 3 --out ../video/shots
 *
 *   # the getting-started project, from `exuvia init`
 *   uv run exuvia init /tmp/my-research && uv run exuvia serve /tmp/my-research --port 7433
 *   node tools/capture.mjs tutorial http://127.0.0.1:7433      -> tutorial-graph, tutorial-view
 *
 *   # an empty project: a folder of made-up contracts, dropped on it as a person would
 *   mkdir /tmp/audit && uv run exuvia serve /tmp/audit --port 7435
 *   node tools/capture.mjs files http://127.0.0.1:7435         -> folder
 *
 *   # a scratch copy of the soccer example, run, with an agent key set: what the product pages show close up
 *   cp -r ../examples/world_soccer /tmp/soccer && uv run exuvia run /tmp/soccer && uv run exuvia serve /tmp/soccer --port 7434
 *   node tools/capture.mjs showcase http://127.0.0.1:7434
 *       -> show-canvas, show-data, show-sql, show-prompt, show-agent, show-view, show-timeline,
 *          show-history, show-storage; `--only show-sql,show-view` retakes just those. 1200x750, so that text is still text on a page (components/Shot.astro)
 *
 *   # the live apps, as the public site serves them: five silent seconds of each, scrolled. Needs ffmpeg
 *   node tools/capture.mjs loops https://exuvia.run            -> src/assets/loops/<app>.mp4
 *
 *   # with the site itself running (npm run dev): the card pages exist only under `astro dev`
 *   node tools/capture.mjs cards http://localhost:4380  -> public/og/<card>.png, one for every card in
 *                                                          src/lib/cards.ts,
 *                                                          public/brand/<lockup>.png and src/assets/videos/<video>.jpg
 *
 * Each product mode changes the project it runs against, which is why they
 * want scratch copies. `app` adds lib/stats.py, makes rolling_vol use it (so
 * History has a change to show), adds scipy to the project's packages, and
 * last changes lib/stats.py again so Storage has earlier outputs to show.
 * Its model shots send two real prompts (a Data tab filter in words, and the
 * agent writing a node), which spend a few cents of model credit; pass
 * --no-agent to skip them. `hub`
 * signs in as three made-up people, creates three projects, puts one in a
 * group, shares one, and makes data API keys (ada, the admin, makes one in the dialog).
 * `tutorial` writes every `file=` block of src/docs/getting-started.md.
 */
import { execFileSync } from "node:child_process";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright-core";
import sharp from "sharp";

const SITE = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const REPO = path.resolve(SITE, "..");
const [mode, address, ...flags] = process.argv.slice(2);
const option = (name, fallback) => (flags.includes(`--${name}`) ? flags[flags.indexOf(`--${name}`) + 1] : fallback);
// --out puts the shots somewhere else (the overview video's 4K shots, say), and --scale sets their pixels
// per CSS pixel: 2 by default (2880x1800), 3 for 4320x2700. The layout is the same 1440x900 either way.
const SHOTS = path.resolve(option("out", path.join(SITE, "src/assets/shots")));
const SCALE = +option("scale", 2);
if (!["app", "hub", "tutorial", "files", "showcase", "loops", "cards"].includes(mode) || !address) {
  console.error("usage: node tools/capture.mjs app <exuvia url> [--no-agent] | hub <hub url> | tutorial <exuvia url> | files <exuvia url> | showcase <exuvia url> [--no-agent] | loops <site url> | cards <site url>");
  process.exit(2);
}
const base = address.replace(/\/+$/, "");

async function launch() {
  // A view's frame is a process of its own, and is photographed at half its size
  // when only the page is told of SCALE: the whole browser is.
  const args = [`--force-device-scale-factor=${mode === "loops" || mode === "cards" ? 1 : SCALE}`];
  if (mode === "loops") args.push("--enable-webgl", "--ignore-gpu-blocklist"); // A machine with no GPU draws them too, slowly.
  if (process.env.CHROME_PATH) return chromium.launch({ executablePath: process.env.CHROME_PATH, args });
  for (const channel of ["chrome", "msedge"]) {
    try {
      return await chromium.launch({ channel, args });
    } catch {
      /* try the next installed browser */
    }
  }
  throw new Error("Neither Chrome nor Edge is installed. Set CHROME_PATH to a Chromium binary.");
}

// -- helpers for the product shots ---------------------------------------------

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** Calls exuvia's API as the workbench does, so the code it saves is labelled `ui` in History. */
async function api(method, route, body, headers = {}) {
  const response = await fetch(`${base}${route}`, {
    method,
    headers: { "content-type": "application/json", "X-Exuvia-Origin": "ui", ...headers },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await response.text();
  if (!response.ok) throw new Error(`${method} ${route} answered ${response.status}: ${text}`);
  return text ? JSON.parse(text) : null;
}

async function until(what, check, seconds) {
  for (let i = 0; i < seconds * 2; i++) {
    if (await check()) return;
    await sleep(500);
  }
  throw new Error(`gave up waiting for ${what}`);
}

/** Runs every stale node of a project and waits until all of them are fresh. */
async function runStale(prefix = "", headers = {}) {
  await api("POST", `${prefix}/api/run-stale`, undefined, headers);
  await until("every node to be fresh", async () => {
    const project = await api("GET", `${prefix}/api/project`, undefined, headers);
    return project.nodes.every((n) => n.state === "fresh");
  }, 120);
}

async function workbench({ headers, width = 1440, height = 900 } = {}) {
  const context = await browser.newContext({
    viewport: { width, height },
    deviceScaleFactor: SCALE,
    colorScheme: "dark",
    extraHTTPHeaders: headers,
  });
  await context.addInitScript(() => localStorage.setItem("exuvia-theme", "dark"));
  return context.newPage();
}

await fs.mkdir(SHOTS, { recursive: true });

async function shot(page, name, locator) {
  await page.waitForTimeout(600);
  const file = path.join(SHOTS, `${name}.png`);
  await (locator ?? page).screenshot({ path: file });
  console.log(`wrote ${name}.png`);
}

const tab = (page, name) => page.getByRole("tab", { name, exact: true });
// A node's card on the graph, and the side panel (agent, files, history).
const node = (page, name) => page.locator(".react-flow__node", { hasText: name });
const side = (page) => page.locator('aside[aria-label="Side panel"]');

// -- app: the example project ----------------------------------------------------

const STATS = `"""Statistics the market nodes share."""


def annualized_vol(returns, window=20, days=252):
    """Rolling standard deviation of daily returns, scaled to a year."""
    return returns.rolling(window).std() * days**0.5
`;

/** rolling_vol as the example has it, changed to use the helper in lib/stats.py. */
function useHelper(source) {
  const changed = source
    .replace("def rolling_vol(returns):\n", "def rolling_vol(returns):\n    from lib.stats import annualized_vol\n\n")
    .replace(".transform(lambda s: s.rolling(20).std() * 252**0.5)", ".transform(annualized_vol)");
  if (!changed.includes("transform(annualized_vol)") || !changed.includes("from lib.stats")) {
    throw new Error("examples/markets/nodes/rolling_vol.py changed: update useHelper() in tools/capture.mjs.");
  }
  return changed;
}

async function app() {
  // What the History, Files and Packages shots show.
  await api("PUT", "/api/files/lib/stats.py", { source: STATS });
  const { source } = await api("GET", "/api/nodes/rolling_vol");
  if (!source.includes("annualized_vol")) await api("PUT", "/api/nodes/rolling_vol", { source: useHelper(source), kind: "python" });
  await api("POST", "/api/packages", { add: ["scipy"] });
  await until("scipy to install", async () => (await api("GET", "/api/packages")).status === "ready", 300);
  await runStale();

  const page = await workbench();

  // The workbench: graph on the left, a node's Data tab, its chart over its rows.
  await page.goto(base);
  await node(page, "rolling_vol").click();
  // The inspector's Data tab: the project's bar has one too.
  await page.getByRole("tablist", { name: /^rolling_vol:/ }).getByRole("tab", { name: /^Data/ }).click();
  await page.locator(".vega-embed canvas, .vega-embed svg").first().waitFor();
  await page.getByText("Data shape").first().waitFor();
  await shot(page, "workbench");

  // Downloads: the node's rows, and the formats they save as.
  await page.locator("button", { hasText: "Download" }).last().click();
  await page.getByText("Parquet", { exact: true }).last().waitFor();
  await shot(page, "downloads");
  await page.keyboard.press("Escape");

  // Data: rows asked for in plain words. The model writes the SQL condition,
  // which shows under the box. It spends a little model credit, as the agent does.
  if (!flags.includes("--no-agent")) {
    await page.getByText("Prompt", { exact: true }).first().click();
    await page.getByRole("radio", { name: "Prompt" }).click().catch(() => {});
    const box = page.getByPlaceholder(/^Filter: say which rows/);
    await box.fill("AAPL, MSFT and NVDA since July 2026");
    await box.press("Enter");
    // The condition the model wrote shows under the box once it is applied.
    await page.getByText(/^Filtered where/).first().waitFor({ timeout: 120_000 });
    await page.waitForTimeout(2500);
    await shot(page, "data");
  }

  // History: the edit to rolling_vol, against the version before it.
  await page.goto(base);
  await node(page, "rolling_vol").click();
  // The node's History tab, which shows its word; the side panel's History is an icon with the same name.
  await tab(page, "History").filter({ hasText: "History" }).first().click();
  await page.getByText("vs previous").first().waitFor();
  await shot(page, "history");

  // Packages: the project's pyproject.toml, managed from the project's Settings page.
  await page.goto(base);
  await page.getByRole("button", { name: /^Settings/ }).click();
  await page.getByRole("button", { name: "Manage packages" }).click();
  await page.getByText("scipy").first().waitFor();
  await shot(page, "packages");
  await page.keyboard.press("Escape");

  // Files: every node, helper and view file in one tree, with a helper open.
  await tab(page, "Code").click();
  await page.getByText("stats.py", { exact: true }).click();
  await page.getByText("annualized_vol").first().waitFor();
  await shot(page, "files");

  // Views: custom UI over node outputs, and the files it is made of.
  await page.goto(base);
  await page.getByRole("tab", { name: /Views/ }).click();
  await page.frameLocator("iframe").locator("body *").first().waitFor({ timeout: 30_000 });
  await page.waitForTimeout(1500);
  await shot(page, "views");
  await page.getByRole("tab", { name: /^Code/ }).first().click(); // the view's, before the side panel's
  await page.getByRole("button", { name: "App.tsx" }).click();
  await shot(page, "view-code");

  // Data: the tables the graph builds, with a query of one's own over them; then one table's page.
  await page.goto(base);
  await page.getByRole("tab", { name: /^Data/ }).first().click();
  await page.getByRole("button", { name: "Run query" }).waitFor();
  await page.getByRole("textbox", { name: "The query's name" }).fill("Volatility by sector");
  await page.locator(".cm-content").first().click();
  await page.keyboard.press("ControlOrMeta+A");
  await page.keyboard.insertText(
    "select u.sector, v.date,\n       avg(v.vol_20d) as avg_vol, count(*) as tickers\nfrom rolling_vol v\njoin universe u using (ticker)\ngroup by 1, 2\norder by 2 desc, 1",
  );
  await page.getByRole("button", { name: "Run query" }).click();
  await page.getByText(/^[\d,]+ rows · 4 columns/).waitFor();
  await page.mouse.move(700, 880);
  await shot(page, "data-tab");
  await page.getByRole("button", { name: "rolling_vol" }).first().click();
  const columns = page.getByRole("complementary", { name: "Columns" });
  if (!(await columns.count())) await page.getByRole("button", { name: "Show the columns" }).click();
  await columns.getByText("vol_20d", { exact: true }).waitFor();
  await page.getByRole("columnheader", { name: /^vol_20d/ }).waitFor();
  await shot(page, "data-table");

  // Data sources: Public data & Connections & OAuth explorer (live preview of Public S3 when reachable, else overview).
  await page.getByText("Public S3 & Open Data", { exact: true }).first().click();
  await page.getByRole("heading", { name: "Public S3 & Open Data" }).waitFor({ timeout: 15_000 });
  try {
    await page.getByRole("button", { name: "Open" }).first().waitFor({ timeout: 10_000 });
    await page.getByText("media", { exact: true }).first().click();
    await page.getByRole("button", { name: "Preview" }).first().waitFor({ timeout: 10_000 });
    await page.getByRole("button", { name: "Preview" }).first().click();
    await page.getByRole("button", { name: "Create view node" }).waitFor({ timeout: 30_000 });
  } catch {
    await page.getByRole("button", { name: "All sources" }).click();
    await page.getByRole("heading", { name: "Data sources" }).waitFor({ timeout: 10_000 });
  }
  await page.mouse.move(10, 10);
  await shot(page, "data-sources");

  // Timeline: what vol_alerts posted, with the Volatility board pinned to that run's data.
  // On some calendar dates the synthetic random walk sits just under 40% vol on the latest day;
  // if vol_alerts stayed quiet, lower its threshold on this scratch copy so the screenshot has a post.
  const { posts } = await api("GET", "/api/timeline?include_manual=true");
  if (!posts?.length) {
    const { source: alertSrc } = await api("GET", "/api/nodes/vol_alerts");
    await api("PUT", "/api/nodes/vol_alerts", {
      source: alertSrc.replace("0.40", "0.35").replaceAll("above 40%", "above 35%"),
      kind: "python",
    });
    await runStale();
  }
  await page.goto(base);
  await page.getByRole("tab", { name: /^Timeline/ }).click();
  const manualToggle = page.getByLabel("Include runs people started");
  if ((await manualToggle.count()) && !(await manualToggle.isChecked())) await manualToggle.check();
  await page.getByText("annualized vol", { exact: false }).first().waitFor({ timeout: 30_000 });
  const pinnedFrame = page.locator("iframe").filter({ visible: true }).first();
  if (await pinnedFrame.count()) {
    await pinnedFrame.contentFrame().locator("body *").first().waitFor({ timeout: 30_000 });
    await page.waitForTimeout(1200);
  }
  await page.mouse.move(700, 880);
  await shot(page, "timeline");

  // Docs: the project's README and plan, with live links into the graph and views.
  await api("PUT", "/api/docs/README", {
    source: [
      "# Markets monitor",
      "",
      "Daily realized volatility across eight US equities, grouped by sector.",
      "Open [[view:vol_board|Volatility board]] for the current ranking, or read [[doc:plan|the working plan]].",
      "",
      "## Pipeline",
      "",
      "- **Ingest**: [[node:universe]] defines the tickers and sectors; [[node:prices]] appends each business day's closes (partitioned by `date`, keyed by `date, ticker`).",
      "- **Features**: [[node:returns]] computes daily log returns and [[node:rolling_vol]] calculates 20-day annualized volatility using `lib/stats.py`.",
      "- **Reports**: [[node:sector_summary]] rolls up latest sector averages in DuckDB SQL, and [[node:vol_alerts]] posts to the timeline when any ticker crosses 40% vol.",
      "",
      "## Schedules",
      "",
      "| Node | Schedule | Output |",
      "| --- | --- | --- |",
      "| `prices` | `0 17 * * 1-5` | Partitioned Parquet, keyed by `(date, ticker)` |",
      "| `vol_alerts` | `30 18 * * 1-5` | Timeline post with pinned [[view:vol_board]] |",
      "",
      "Annualized volatility uses the standard 252 trading-day scaling: $\\sigma_{\\text{ann}} = \\sigma_{20d} \\sqrt{252}$.",
    ].join("\n"),
  });
  await api("PUT", "/api/docs/plan", {
    source: [
      "# Working plan",
      "",
      "- [x] Partition [[node:prices]] by date so daily runs append instead of rebuilding",
      "- [x] Share annualized volatility helper in `lib/stats.py`",
      "- [x] Alert on 40%+ annualized volatility in [[node:vol_alerts]]",
      "- [ ] Publish [[node:sector_summary]] to the risk warehouse table",
    ].join("\n"),
  });
  await page.goto(base);
  await page.reload();
  await page.getByRole("tab", { name: /^Docs/ }).click();
  await page.getByText("Markets monitor").first().waitFor({ timeout: 15_000 });
  await page.getByText("Volatility board").first().waitFor({ timeout: 15_000 });
  await page.mouse.move(700, 880);
  await shot(page, "docs-tab");

  // Notebook: the same graph read top to bottom, on rolling_vol's cell, with
  // the contents down the left and the side panel folded away.
  const nb = await workbench();
  await nb.goto(`${base}/#notebook/rolling_vol`);
  await nb.getByRole("button", { name: "Collapse the side panel" }).click();
  const contents = nb.getByRole("button", { name: "Show the contents" });
  if (await contents.count()) await contents.click();
  await nb.locator(".vega-embed canvas, .vega-embed svg").first().waitFor();
  // A pick in the contents keeps the cell at the top while the ones above it load.
  await nb.getByRole("tree").getByText("rolling_vol", { exact: true }).click();
  await nb.mouse.move(700, 880);
  await nb.waitForTimeout(2500);
  await shot(nb, "notebook");

  if (!flags.includes("--no-agent")) await agentTurn(page);

  // Storage: what the project keeps, by node, after one more change, so it
  // has earlier outputs to show beside the current ones.
  await api("PUT", "/api/files/lib/stats.py", { source: STATS.replace(".std()", ".std(ddof=0)") });
  await runStale();
  await nb.goto(`${base}/#storage`);
  await nb.reload();
  await nb.getByText("Outputs by node").waitFor();
  // Scroll the page's own pane (not the window) to the outputs, under the bars.
  await nb.getByText("Outputs by node").evaluate((el) => {
    let pane = el.parentElement;
    while (pane && !(pane.scrollHeight > pane.clientHeight && /auto|scroll/.test(getComputedStyle(pane).overflowY))) pane = pane.parentElement;
    if (pane) pane.scrollTop += el.getBoundingClientRect().top - pane.getBoundingClientRect().top - 16;
  });
  await nb.mouse.move(700, 880); // off the rail, so no tooltip shows
  await shot(nb, "storage");
}

/** Waits out the turn just sent. The chat's own Stop: the inspector has one too, while the node picked runs. */
async function turnEnds(page) {
  const stop = side(page).getByRole("button", { name: "Stop", exact: true });
  await stop.waitFor({ timeout: 15_000 });
  await stop.waitFor({ state: "detached", timeout: 300_000 });
}

/** The agent, after one real turn, with the node it made selected. */
async function agentTurn(page) {
  await page.goto(base);
  await tab(page, "Agent").click();
  await node(page, "prices").click();
  await side(page).getByRole("textbox").fill("Add a drawdown node per ticker with a chart");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await turnEnds(page);
  if (await node(page, "drawdown").count()) {
    await node(page, "drawdown").click();
    await page.getByRole("tablist", { name: /^drawdown:/ }).getByRole("tab", { name: /^Data/ }).click();
  }
  await page.waitForTimeout(1200);
  await shot(page, "agent");
}

// -- hub: projects, people and sharing -------------------------------------------

/** The headers a sign-in proxy would send for this person (EXUVIA_AUTH=headers). */
const person = (name) => ({ "X-Forwarded-User": name, "X-Forwarded-Email": `${name}@example.com` });

async function createProject(id, name, owner) {
  const { projects } = await api("GET", "/api/projects", undefined, person(owner));
  if (!projects.some((p) => p.id === id)) await api("POST", "/api/projects", { id, name }, person(owner));
}

/** Copies examples/markets into a hub project through its API. */
async function fillFromExample(project, owner) {
  const example = path.join(REPO, "examples/markets");
  const prefix = `/p/${project}/api`;
  for (const file of (await fs.readdir(path.join(example, "nodes"))).sort()) {
    const source = await fs.readFile(path.join(example, "nodes", file), "utf8");
    const [name, ext] = file.split(".");
    await api("PUT", `${prefix}/nodes/${name}`, { source, kind: ext === "sql" ? "sql" : "python" }, person(owner));
  }
  for (const view of await fs.readdir(path.join(example, "views"))) {
    const dir = path.join(example, "views", view);
    await api("PUT", `${prefix}/views/${view}`, JSON.parse(await fs.readFile(path.join(dir, "view.json"), "utf8")), person(owner));
    for (const file of await fs.readdir(dir)) {
      if (file === "view.json") continue;
      await api("PUT", `${prefix}/views/${view}/files/${file}`, { source: await fs.readFile(path.join(dir, file), "utf8") }, person(owner));
    }
  }
}

/** Two small nodes for each project the hub shot lists besides Markets, so none reads "0 nodes". */
const SMALL_PROJECTS = {
  credit_risk: {
    "loans.py": `"""Open loans with their balance and days past due."""\nimport exuvia\n\n\n@exuvia.node()\ndef loans():\n    import pandas as pd\n\n    return pd.DataFrame({"loan": [1, 2, 3, 4], "balance": [12000, 5400, 830, 22000], "dpd": [0, 35, 0, 95]})\n`,
    "past_due.sql": `-- Balance more than 30 days past due.\nselect sum(balance) as past_due from loans where dpd > 30\n`,
  },
  churn: {
    "accounts.py": `"""Accounts with their plan and whether they cancelled."""\nimport exuvia\n\n\n@exuvia.node()\ndef accounts():\n    import pandas as pd\n\n    return pd.DataFrame({"plan": ["team", "team", "solo", "solo"], "cancelled": [False, True, False, False]})\n`,
    "churn_by_plan.sql": `-- Share of accounts that cancelled, per plan.\nselect plan, avg(cancelled::int) as churn from accounts group by plan\n`,
  },
};

async function hub() {
  const uid = {};
  for (const name of ["ada", "grace", "linus"]) uid[name] = (await api("GET", "/api/me", undefined, person(name))).user.uid;

  await createProject("markets", "Markets", "ada");
  await createProject("credit_risk", "Credit risk", "ada");
  await createProject("churn", "Customer churn", "grace");
  await fillFromExample("markets", "ada");
  for (const [project, files] of Object.entries(SMALL_PROJECTS)) {
    const owner = project === "churn" ? "grace" : "ada";
    for (const [file, source] of Object.entries(files)) {
      const [name, ext] = file.split(".");
      await api("PUT", `/p/${project}/api/nodes/${name}`, { source, kind: ext === "sql" ? "sql" : "python" }, person(owner));
    }
  }
  await runStale("/p/markets", person("ada"));
  await runStale("/p/credit_risk", person("ada"));
  await runStale("/p/churn", person("grace"));

  // Markets is ada's: private, shared with grace and an invited colleague, with a link and linus asking in.
  const sharing = "/api/projects/markets/sharing";
  await api("PATCH", sharing, { general: "private" }, person("ada"));
  await api("PUT", `${sharing}/people`, { user: uid.grace, role: "editor" }, person("ada"));
  await api("PUT", `${sharing}/people`, { email: "margaret@example.com", role: "viewer" }, person("ada"));
  const { links } = await api("GET", sharing, undefined, person("ada"));
  if (!links.some((l) => l.name === "Weekly review")) {
    await api("POST", `${sharing}/links`, { name: "Weekly review", expires_in_days: 30 }, person("ada"));
  }
  const ask = { role: "editor", message: "I'd like to add a fixed-income node." };
  await api("POST", `${sharing}/requests`, ask, person("linus")).catch(() => {});

  // A group, Risk: ada's, with grace as an editor, holding Credit risk, so the nav shows a folder.
  const { groups } = await api("GET", "/api/groups", undefined, person("ada"));
  const risk = groups.find((g) => g.name === "Risk") ?? (await api("POST", "/api/groups", { name: "Risk" }, person("ada")));
  await api("PUT", `/api/groups/${risk.id}/people`, { user: uid.grace, role: "editor" }, person("ada"));
  await api("PUT", "/api/projects/credit_risk/group", { group: risk.id }, person("ada"));

  // The hub's home page as grace sees it: her own project and two of ada's, one of them in the Risk group.
  const home = await workbench({ headers: person("grace"), height: 640 });
  await home.goto(base);
  await home.getByText("Customer churn").first().waitFor();
  await shot(home, "hub");

  // The Share dialog, from the workbench of the project's owner.
  const page = await workbench({ headers: person("ada") });
  await page.goto(`${base}/p/markets/`);
  await page.getByRole("button", { name: "Share" }).first().click();
  await page.getByText("Asking for access", { exact: false }).waitFor();
  await shot(page, "share");

  // Data API keys: two apps' keys with some use behind them, so the admin page has numbers to show.
  const { keys } = await api("GET", "/api/data-keys", undefined, person("ada"));
  if (!keys.some((k) => k.name === "risk dashboard")) {
    const made = [
      await api("POST", "/api/data-keys", { name: "risk dashboard", projects: ["markets", "credit_risk"] }, person("ada")),
      await api("POST", "/api/data-keys", { name: "churn alerts", projects: ["churn"] }, person("grace")),
    ];
    const queries = [
      ['select * from "markets".sector_summary', 'select count(*) from "credit_risk".loans', 'select * from "markets".universe'],
      ['select * from "churn".churn_by_plan'],
    ];
    for (const [i, { key }] of made.entries()) {
      for (let n = 0; n < 6 + 5 * (1 - i); n++) {
        await api("POST", "/api/data/query", { sql: queries[i][n % queries[i].length] }, { authorization: `Bearer ${key}` });
      }
    }
  }

  // A new key from the account menu, with the prompt that hands it to a coding agent.
  const keysPage = await workbench({ headers: person("ada") });
  await keysPage.goto(base);
  await keysPage.getByRole("button", { name: "Account" }).click();
  await keysPage.getByText("Data API keys…").click();
  const dialog = keysPage.getByRole("dialog");
  await dialog.getByLabel("What the key is for").fill("sales dashboard");
  await dialog.getByLabel(/^Markets/).check();
  await dialog.getByRole("button", { name: "Create key" }).click();
  await dialog.getByText("Your new key").waitFor();
  await shot(keysPage, "data-keys");

  // The admin page's API keys section: every key on the hub, whose it is and how much it is used.
  await keysPage.goto(`${base}/admin?section=keys`);
  await keysPage.getByText("risk dashboard").first().waitFor();
  await shot(keysPage, "admin-keys");

  // Connecting an agent of one's own: pick it, and follow its steps.
  await home.goto(base);
  await home.getByRole("button", { name: "Account" }).click();
  await home.getByText("Connect an agent…").click();
  await home.getByRole("dialog").waitFor();
  await home.setViewportSize({ width: 1440, height: 900 });
  await shot(home, "connect");

  // Shared logins on the admin page: one granted to Markets, one that Credit risk and Customer churn ask for.
  const admin = "/api/admin/resources";
  const shared = Object.fromEntries((await api("GET", admin, undefined, person("ada"))).map((r) => [r.name, r.id]));
  for (const [name, kind, value] of [
    ["warehouse", "postgres", "postgresql://exuvia_ro:made-up@db.example.com/warehouse"],
    ["billing", "postgres", "postgresql://exuvia_ro:made-up@db.example.com/billing"],
    ["ERP_TOKEN", "secret", "made-up"],
  ]) {
    if (shared[name]) continue;
    const all = await api("POST", admin, { name, kind, value, max_queries: kind === "secret" ? null : 8 }, person("ada"));
    shared[name] = all.find((r) => r.name === name).id;
  }
  await api("PUT", `${admin}/${shared.warehouse}/grants/markets`, undefined, person("ada"));
  await api("PUT", `/api/projects/credit_risk/resources/${shared.billing}/request`, undefined, person("grace"));
  await api("PUT", `/api/projects/churn/resources/${shared.warehouse}/request`, undefined, person("grace"));

  // The audit log: what the lines above did, and what linus was refused.
  await api("POST", "/api/me/tokens", { name: "Claude Code" }, person("grace"));
  await api("PUT", "/p/churn/api/env/CRM_TOKEN", { value: "made-up", secret: true }, person("grace"));
  await api("PUT", "/p/markets/api/env/PRICES_TOKEN", { value: "made-up", secret: true }, person("linus")).catch(() => {});

  const adminPage = await workbench({ headers: person("ada") });
  await adminPage.goto(`${base}/admin?section=databases`);
  await adminPage.getByRole("button", { name: "Approve" }).first().waitFor();
  await shot(adminPage, "admin-resources");
  await adminPage.goto(`${base}/admin?section=audit`);
  await adminPage.getByText("Denied", { exact: true }).nth(1).waitFor();
  await shot(adminPage, "admin-audit");
}

// -- tutorial: the getting-started project -----------------------------------------

async function tutorial() {
  const markdown = await fs.readFile(path.join(SITE, "src/docs/getting-started.md"), "utf8");
  const files = [...markdown.matchAll(/^```\w+ file=(\S+)\n([\s\S]*?)^```$/gm)].map(([, file, source]) => ({ file, source }));
  for (const { file, source } of files) {
    const nodeFile = /^nodes\/(\w+)\.(py|sql)$/.exec(file);
    const viewFile = /^views\/(\w+)\/(.+)$/.exec(file);
    if (nodeFile) {
      await api("PUT", `/api/nodes/${nodeFile[1]}`, { source, kind: nodeFile[2] === "sql" ? "sql" : "python" });
    } else if (viewFile?.[2] === "view.json") {
      await api("PUT", `/api/views/${viewFile[1]}`, JSON.parse(source));
    } else if (viewFile) {
      await api("PUT", `/api/views/${viewFile[1]}/files/${viewFile[2]}`, { source });
    } else {
      throw new Error(`getting-started.md has a file=${file} block that tools/capture.mjs does not know where to put.`);
    }
  }
  await runStale();

  const page = await workbench();
  await page.goto(base);
  await node(page, "summary").click();
  await page.getByRole("tablist", { name: /^summary:/ }).getByRole("tab", { name: /^Data/ }).click();
  await page.locator("table").first().waitFor();
  await shot(page, "tutorial-graph");

  await page.getByRole("tab", { name: /Views/ }).click();
  // The view is mounted twice (one hidden), so wait on the one that shows.
  await page.locator("iframe").filter({ visible: true }).contentFrame().locator("li").first().waitFor({ timeout: 30_000 });
  await page.waitForTimeout(1000);
  await shot(page, "tutorial-view");
}

// -- a folder of files -----------------------------------------------------------

async function files() {
  const page = await workbench();
  const paper = await (await browser.newContext()).newPage();
  const pdf = async (name, ...pages) => {
    await paper.setContent(pages.map((p) => `<div style="font: 13pt/1.6 sans-serif; break-after: page">${p}</div>`).join(""));
    return { name, mimeType: "application/pdf", buffer: await paper.pdf({ format: "A4" }) };
  };
  const rates = ["lane,carrier,rate_eur,valid_from", ...["Oslo", "Gothenburg", "Aarhus", "Tallinn"].flatMap((to, i) => ["Northwind", "Halden"].map((c, j) => `Hamburg to ${to},${c},${410 + i * 55 + j * 18},2027-01-01`))].join("\n");
  const first = [
    await pdf("Northwind terms.pdf", "<h1>Northwind Freight</h1><p>Payment is due thirty days from the date of the invoice.</p>", "<p>Either party may end this agreement with sixty days of notice.</p>"),
    await pdf("Halden terms.pdf", "<h1>Halden Shipping</h1><p>Payment is due forty five days from the date of the invoice.</p>", "<p>This agreement renews each year unless either party objects.</p>"),
    await pdf("Insurance certificate.pdf", "<h1>Cargo insurance</h1><p>Covers goods in transit to EUR 2,000,000.</p>"),
    { name: "Freight rates.csv", mimeType: "text/csv", buffer: Buffer.from(rates) },
    { name: "Meeting notes.md", mimeType: "text/markdown", buffer: Buffer.from("# Supplier review\n\nAsk Halden why their invoices fall due later than the others.") },
  ];
  const amended = await pdf("Northwind terms.pdf", "<h1>Northwind Freight</h1><p>Payment is due forty days from the date of the invoice, as amended.</p>", "<p>Either party may end this agreement with sixty days of notice.</p>");
  const add = async (button, given, confirm) => {
    const chooser = page.waitForEvent("filechooser");
    await page.getByRole("button", { name: button }).first().click();
    await (await chooser).setFiles(given);
    await confirm();
  };
  await page.goto(base);
  await add("Add files", first, async () => {
    await page.getByRole("textbox", { name: "Folder" }).fill("contracts");
    await page.getByRole("button", { name: "Add 5 files" }).click();
    await page.getByRole("button", { name: "Just keep them" }).click();
  });
  await api("POST", "/api/folders/contracts/table", { file: "Freight rates.csv", name: "freight_rates" });
  await api("POST", "/api/folders/contracts/text", { name: "contracts_text" });
  await runStale();
  await page.goto(`${base}/#data/contracts`);
  await add("Add files", [amended], () => page.getByRole("dialog").getByRole("button", { name: "Add 1 file" }).click());
  await page.getByText("version 2", { exact: false }).first().waitFor();
  await runStale();
  await page.reload();
  await page.getByRole("textbox", { name: "Search in the files" }).waitFor();
  await page.mouse.move(700, 880);
  await shot(page, "folder");
}

// -- showcase: a real project, close up ----------------------------------------------

/** A node that posts to the timeline, so there is something on it. */
const UPSET_POST = `"""Posts the most unexpected World Cup result to the timeline."""
import exuvia


@exuvia.node()
def upset_report(world_cup, match_pack, teams, number_one):
    wins = world_cup.dropna(subset=["winner_expected"]).sort_values("winner_expected")
    top = wins.head(5)
    first = top.iloc[0]
    lines = "\\n".join(
        f"- **{m.winner}** beat {m.away_team if m.winner == m.home_team else m.home_team} in {m.year}: {m.winner_expected:.0%}"
        for m in top.itertuples()
    )
    exuvia.post(
        f"**{first.winner}** in {first.year} is still the biggest World Cup upset: "
        f"the ratings gave them {first.winner_expected:.0%} of the points.\\n\\n{lines}",
        view="every_match",
    )
    return top[["match_date", "home_team", "away_team", "winner", "winner_expected"]]
`;

/** ratings.py with one rule changed, for History to show. */
function capMargin(source) {
  const changed = source
    .replace('"""How much a winning margin adds."""', '"""How much a winning margin adds: past ten goals, nothing more."""')
    .replace("(11 + goals) / 8", "(11 + min(goals, 10)) / 8");
  if (!changed.includes("min(goals, 10)")) throw new Error("examples/world_soccer/nodes/ratings.py changed: update capMargin() in tools/capture.mjs.");
  return changed;
}

async function showcase() {
  const { source } = await api("GET", "/api/nodes/ratings");
  if (!source.includes("min(goals, 10)")) await api("PUT", "/api/nodes/ratings", { source: capMargin(source), kind: "python" });
  await api("PUT", "/api/nodes/upset_report", { source: UPSET_POST, kind: "python" });
  await api("PUT", "/api/stages/report", { title: "Report", nodes: ["upset_report"] });
  await runStale();

  let page;
  // A browser of its own for each shot: the workbench remembers which panels were folded. One at a time,
  // or the others show as people looking at the project.
  const open = async (hash = "", { keepSide = false } = {}) => {
    await page?.context().close();
    page = await workbench({ width: 1200, height: 750 });
    await page.goto(`${base}/${hash}`);
    const fold = page.getByRole("button", { name: "Collapse the side panel" });
    await fold.waitFor();
    if (!keepSide) await fold.click();
    await rest();
  };
  // The pointer off every button, so that no tooltip shows.
  const rest = async (ms = 900) => {
    await page.mouse.move(600, 748);
    await page.waitForTimeout(ms);
  };
  const pick = async (name, tabName) => {
    await page.locator(".react-flow__node").getByText(name, { exact: true }).first().click();
    await page.getByRole("tablist", { name: new RegExp(`^${name}:`) }).getByRole("tab", { name: new RegExp(`^${tabName}`) }).click();
    await rest();
  };

  // The node the agent made, once it has.
  const known = ["matches", "match_pack", "number_one", "ratings", "scorelines", "teams", "world_cup", "upset_report"];
  const added = async () => (await api("GET", "/api/project")).nodes.map((n) => n.name).find((n) => !known.includes(n));

  const shots = {
    async "show-agent"() {
      const ask = "Which teams spent the most days at number one? Add a node, with a bar chart";
      await open("", { keepSide: true });
      // A second picture of the same turn costs nothing: the conversation is kept.
      if (!(await added())) {
        await side(page).getByRole("textbox").fill(ask);
        await page.getByRole("button", { name: "Send", exact: true }).click();
        await turnEnds(page);
      } else {
        await side(page).getByText(ask.slice(0, 30)).first().click(); // under "Recent chats"
      }
      const made = await added();
      if (!made) throw new Error("the agent made no node: read its answer in the workbench, and run this again");
      await pick(made, "Data");
      await page.locator(".vega-embed canvas, .vega-embed svg").first().waitFor();
      // Its steps come folded into one row: opened, the picture shows what it did.
      const steps = side(page).getByRole("button", { name: /^Complete/, expanded: false }).first();
      if (await steps.count()) await steps.click();
      await side(page).getByText(ask).first().evaluate((el) => el.scrollIntoView({ block: "start" }));
      await rest(1500);
    },
    // The canvas with nothing beside it.
    async "show-canvas"() {
      await open();
      await page.getByText("Query outputs", { exact: true }).locator("xpath=following::button[1]").click();
      await page.getByRole("button", { name: /fit view/i }).click();
      // Picked, ratings lights up what it reads and everything that reads it.
      await page.locator(".react-flow__node").getByText("ratings", { exact: true }).first().click();
      await rest(1200);
    },
    async "show-data"() {
      await open();
      await pick((await added()) ?? "number_one", "Data");
      await rest(1500);
    },
    // A filter in words: the model writes the SQL.
    async "show-prompt"() {
      await open();
      await pick("number_one", "Data");
      await page.getByText("Prompt", { exact: true }).first().click();
      const box = page.getByPlaceholder(/^Filter: say which rows/);
      await box.fill("Brazil, over a year");
      await box.press("Enter");
      await page.getByText(/^Filtered where/).first().waitFor({ timeout: 120_000 });
      await rest(2000);
    },
    async "show-history"() {
      await open();
      await pick("ratings", "History");
      await page.getByText("vs previous").first().waitFor();
    },
    async "show-sql"() {
      await open();
      await page.getByRole("tab", { name: /^Data/ }).first().click();
      await page.getByRole("textbox", { name: "The query's name" }).fill("Biggest World Cup upsets");
      await page.locator(".cm-content").first().click();
      await page.keyboard.press("ControlOrMeta+A");
      await page.keyboard.insertText(
        "select cast(year as varchar) as cup, winner,\n       if(winner = home_team, away_team, home_team) as beat,\n       round(100 * winner_expected) as expected_pct\nfrom world_cup\nwhere winner is not null\norder by winner_expected",
      );
      await page.keyboard.press("Escape"); // the list of columns to complete
      await page.getByRole("button", { name: "Run query" }).click();
      await page.getByText(/^[\d,]+ rows/).first().waitFor();
      await rest();
    },
    async "show-view"() {
      await open();
      await page.getByRole("tab", { name: /^Views/ }).click();
      await page.locator("iframe").filter({ visible: true }).first().waitFor();
      await rest(24_000); // The view plays through the years as it opens.
    },
    async "show-timeline"() {
      await open();
      await page.getByRole("tab", { name: /^Timeline/ }).click();
      const manual = page.getByLabel("Include runs people started");
      if ((await manual.count()) && !(await manual.isChecked())) await manual.check();
      await page.getByText("biggest World Cup upset").first().waitFor();
      await rest(24_000);
    },
    async "show-storage"() {
      await open("#storage");
      await page.getByText("Outputs by node").waitFor();
      await rest();
    },
  };
  const only = option("only", "").split(",").filter(Boolean);
  for (const [name, take] of Object.entries(shots)) {
    if (only.length ? !only.includes(name) : flags.includes("--no-agent") && ["show-agent", "show-prompt"].includes(name)) continue;
    await take();
    await shot(page, name);
  }
}

// -- loops: the live apps, moving ----------------------------------------------------

/** The stretch of each app's page that tells its story, in pixels scrolled at 960 x 600. */
const STRETCHES = {
  "climate-warming": [500, 5200],
  "world-soccer": [4300, 8000],
  satellites: [6000, 12000],
  "nyc-taxi": [8000, 11600],
};
const LOOP = { frames: 80, rate: 16 }; // Five seconds: longer than that, moving pictures need a pause button.

async function loops() {
  const out = path.join(SITE, "src/assets/loops");
  await fs.mkdir(out, { recursive: true });
  const only = option("only", "").split(",").filter(Boolean);
  await Promise.all(
    Object.entries(STRETCHES).map(async ([app, [from, to]]) => {
      if (only.length && !only.includes(app)) return;
      const frames = await fs.mkdtemp(path.join(os.tmpdir(), `loop-${app}-`));
      const page = await browser.newPage({ viewport: { width: 960, height: 600 } });
      await page.goto(`${base}/demos/${app}/`);
      await page.waitForTimeout(5000);
      for (let i = 0; i < LOOP.frames; i++) {
        await page.evaluate((top) => scrollTo({ top, behavior: "instant" }), from + ((to - from) * i) / (LOOP.frames - 1));
        await page.waitForTimeout(i ? 60 : 4000); // The first is a jump, and the app takes a while to follow.
        await page.screenshot({ path: path.join(frames, `${String(i).padStart(3, "0")}.jpg`), type: "jpeg", quality: 94 });
      }
      await page.close();
      const video = path.join(out, `${app}.mp4`);
      execFileSync("ffmpeg", [
        ...["-v", "error", "-y", "-framerate", String(LOOP.rate), "-i", path.join(frames, "%03d.jpg")],
        ...["-an", "-c:v", "libx264", "-preset", "veryslow", "-crf", "30", "-pix_fmt", "yuv420p", "-movflags", "+faststart", video],
      ]);
      await fs.rm(frames, { recursive: true });
      console.log(`wrote ${app}.mp4, ${Math.round((await fs.stat(video)).size / 1024)} KB`);
    }),
  );
}

// -- cards: the social cards and lockups -------------------------------------------

/**
 * Photographs every social card, and the lockups, from the site's /card/
 * pages. A PNG whose card is gone is deleted, so public/og/ holds the cards
 * of src/lib/cards.ts and nothing else.
 */
async function cards() {
  const og = path.join(SITE, "public/og");
  const brand = path.join(SITE, "public/brand");
  await fs.mkdir(og, { recursive: true });
  await fs.mkdir(brand, { recursive: true });
  const open = async (page, name = "") => {
    const response = await page.goto(`${base}/card/${name && `${name}/`}`);
    if (!response?.ok()) throw new Error(`${base}/card/${name} answered ${response?.status()}: is this the site under astro dev?`);
    await page.evaluate(() => document.fonts.ready);
    await page.waitForTimeout(200);
  };

  const context = await browser.newContext({ viewport: { width: 1200, height: 630 }, deviceScaleFactor: 1, reducedMotion: "reduce" });
  const page = await context.newPage();
  await open(page);
  const names = await page.locator("a[data-card]").evaluateAll((links) => links.map((a) => a.dataset.card));
  const lockups = await page.locator("a[data-lockup]").evaluateAll((links) => links.map((a) => a.dataset.lockup));
  for (const name of names) {
    await open(page, name);
    // A card is flat colour and a few gradients: 256 colours hold it at a fraction of the size. The one in
    // dots of light is all blues, and gets fewer. Some sites unfold no picture over 300 KB: a live app full
    // of dots gives up its dithering, and then some colours, to fit.
    const shot = await page.screenshot();
    let png;
    for (const look of name === "home" ? [{ colours: 16 }] : [{ colours: 256 }, { quality: 60, dither: 0 }, { quality: 40, dither: 0 }]) {
      png = await sharp(shot).png({ palette: true, effort: 10, ...look }).toBuffer();
      if (png.length < 300_000) break;
    }
    await fs.writeFile(path.join(og, `${name}.png`), png);
  }
  for (const file of await fs.readdir(og)) {
    if (!names.includes(path.basename(file, ".png"))) await fs.rm(path.join(og, file));
  }
  console.log(`wrote ${names.length} cards to public/og/`);

  // The lockups: twice the size and on nothing, so they sit on any ground.
  const large = await (await browser.newContext({ deviceScaleFactor: 2 })).newPage();
  for (const name of lockups) {
    await open(large, name);
    await large.locator("[data-shot]").screenshot({ path: path.join(brand, `${name}.png`), omitBackground: true });
  }
  console.log(`wrote ${lockups.length} lockups to public/brand/`);

  // The walkthroughs' posters.
  const videos = path.join(SITE, "src/assets/videos");
  await page.setViewportSize({ width: 1280, height: 720 });
  await open(page);
  const posters = await page.locator("a[data-poster]").evaluateAll((links) => links.map((a) => a.dataset.poster));
  // All of them, and then the files: the dev server reloads its pages when a picture of the site changes.
  const taken = [];
  for (const name of posters) {
    await open(page, `video-${name}`);
    taken.push([name, await page.screenshot()]);
  }
  await page.close();
  for (const [name, png] of taken) await sharp(png).jpeg({ quality: 86, mozjpeg: true }).toFile(path.join(videos, `${name}.jpg`));
  console.log(`wrote ${posters.length} posters to src/assets/videos/`);
}

// Last, so every constant above is defined before a mode runs.
const browser = await launch();
try {
  await { app, hub, tutorial, files, showcase, loops, cards }[mode]();
} finally {
  await browser.close();
}
