/**
 * Do the odds hold up: examples/kalshi grading settled markets, then reading an account with a key.
 *
 * Kalshi's Developer Agreement forbids sharing its data, so none is shown: the project is a copy of the example that
 * asks market.mjs, on this machine, in place of Kalshi. Its cities, prices and account are invented, and a label on
 * every page says so. All the rest is real: `exuvia serve`, the runs, the views, and the signature on the account's
 * requests, made with a key that this recording makes and throws away. A Kalshi key in the recording's own
 * environment is taken out of the project's.
 *
 * `EXUVIA` names the command that runs exuvia (`uvx exuvia`, the release on PyPI, by default).
 */
import { spawn } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { CITIES, serveMarket } from "./market.mjs";

const DOCS = "exuvia.run/docs/data-sources";
const APP = "http://127.0.0.1:7420/";
const MARKET = 7490;
const KEY_ID = "made-up-key-id";
const EXUVIA = (process.env.EXUVIA ?? "uvx exuvia").split(" ").filter(Boolean);
const EXAMPLE = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../../examples/kalshi");

function edit(file, change) {
  const before = fs.readFileSync(file, "utf8");
  const after = change(before);
  if (after === before) throw new Error(`${file} is not as this video knows it`);
  fs.writeFileSync(file, after);
}

export default async function film(s, { stage }) {
  const project = path.join(stage, "odds");
  fs.cpSync(EXAMPLE, project, { recursive: true, filter: (f) => ![".exuvia", ".env", "__pycache__"].includes(path.basename(f)) });
  edit(path.join(project, "lib/kalshi.py"), (t) => t.replace("https://external-api-read.kalshi.com", `http://127.0.0.1:${MARKET}`));
  edit(path.join(project, "exuvia.json"), (t) => {
    const config = JSON.parse(t);
    config.params.series.default = Object.keys(CITIES).join(", ");
    return JSON.stringify(config, null, 2);
  });
  const { publicKey, privateKey } = crypto.generateKeyPairSync("ed25519");
  const keyFile = path.join(stage, "made-up.key");
  fs.writeFileSync(keyFile, privateKey.export({ type: "pkcs8", format: "pem" }));

  const env = { ...process.env };
  delete env.KALSHI_API_KEY_ID;
  delete env.KALSHI_PRIVATE_KEY;
  const market = await serveMarket(MARKET, { id: KEY_ID, publicKey });
  const server = spawn(EXUVIA[0], [...EXUVIA.slice(1), "serve", "odds", "--port", "7420"], { cwd: stage, stdio: "ignore", env, detached: true });
  try {
    for (let i = 0; !(await fetch(APP).then((r) => r.ok, () => false)); i++) {
      if (i > 480) throw new Error(`no workbench at ${APP} after two minutes`);
      await new Promise((r) => setTimeout(r, 250));
    }
    await take(s, { keyFile });
  } finally {
    process.kill(-server.pid, "SIGINT");
    market.close();
  }
}

async function take(s, { keyFile }) {
  const card = await s.card({ kicker: "Example", title: "Do the odds hold up?", url: DOCS, art: "graph" });
  const app = await s.newPage(APP, { context: await s.window({ label: "Made-up data" }) });
  const node = (name) => app.locator(`.react-flow__node[data-id="${name}"]`);
  const top = (name) => app.getByRole("tab", { name: new RegExp(`^${name}`) }).first();
  const view = () => s.page.locator("iframe").first().contentFrame();
  const wheel = async (dy) => {
    for (let i = 0; i < 24; i++) {
      await s.page.mouse.wheel(0, dy / 24);
      await s.pause(25);
    }
  };
  const field = (name) => app.getByRole("dialog").getByRole("textbox", { name, exact: true });

  // Before the camera rolls: only the graph, as large as it goes.
  await node("scores").waitFor();
  await app.getByRole("button", { name: "Collapse the side panel" }).click();
  await app.getByRole("button", { name: "Collapse the inspector" }).click();
  await app.getByRole("button", { name: "Fit View" }).click();
  await app.mouse.move(640, 640);

  await s.show(card);
  s.start();
  await s.beat("intro");

  // ---- the odds ------------------------------------------------------------------
  await s.show(app);
  await s.beat("madeup", async () => {
    await s.hover(app.locator("#__helpWindow"), 1.5, { dy: 1.6, on: "every market" });
  });
  await s.beat("run", async () => {
    await s.click(app.getByRole("button", { name: /^Run (stale|all)/ }).first(), { on: "run" });
    await s.hover(node("settled_markets"), 0.5, { on: "One step" });
    await s.hover(node("prices"), 0.5, { on: "The next" });
    await s.hover(node("quotes"), 0.5, { on: "a little SQL" });
    await node("scores").getByText("36 rows").waitFor({ timeout: 90000 });
  });
  await s.beat("odds", async () => {
    await s.click(top("Views"));
    await s.click(app.getByText("Do the odds hold up?", { exact: true }).first());
    // On its own page, where the headline and the chart fit together.
    const popup = app.waitForEvent("popup");
    await s.click(app.getByRole("button", { name: "Open as an app" }));
    const alone = await popup;
    await alone.locator("iframe").first().contentFrame().locator(".point").first().waitFor();
    await s.show(alone);
    await view().locator(".point").first().waitFor();
    await s.hover(view().getByText("Price of yes"), 0.6, { on: "Across" });
    await s.hover(view().getByText("How often it happened"), 0.6, { on: "Up is" });
    await s.hover(view().locator(".perfect"), 0.6, { on: "On the dashed" });
  });
  await s.beat("dot", async () => {
    await s.hover(view().locator(".point circle").nth(2), 0.5, { on: "Point at" });
    await s.hover(view().locator(".point circle").nth(3), 0.5, { on: "twenty-five percent came" });
    const title = await view().getByRole("heading", { level: 1 }).innerText();
    if (!/said 25%, it happened 26%/.test(title)) throw new Error(`the view shows other figures: ${title}`);
  });
  await s.beat("hours", async () => {
    await s.click(view().getByRole("button", { name: "36 h before" }), { on: "A day and a half" });
    await s.click(view().getByRole("button", { name: "1 h before", exact: true }), { on: "An hour before" });
  });
  await s.beat("sharp", async () => {
    const chart = view().getByRole("img", { name: /^Brier/ });
    await wheel(900);
    const box = await chart.boundingBox();
    await s.move(box.x + 60, box.y + 90, { on: "Lower is better" });
    await s.move(box.x + box.width - 24, box.y + 150, { duration: 1800 });
  });

  // ---- the account ------------------------------------------------------------------
  await s.show(app);
  await s.beat("key", async () => {
    await s.click(app.getByText("Your account", { exact: true }).first(), { on: "Your own account" });
    await view().getByText("Make a key on Kalshi").waitFor();
    await s.hover(view().getByText("Make a key on Kalshi"), 0.6, { on: "Make one" });
  });
  await s.beat("secrets", async () => {
    await s.click(app.getByRole("button", { name: "Settings", exact: true }));
    await s.click(app.getByRole("button", { name: "Manage variables" }));
    const dialog = app.getByRole("dialog");
    const add = dialog.getByRole("button", { name: "Add", exact: true });
    await s.click(field("Name"));
    await s.type("KALSHI_API_KEY_ID", { cps: 26 });
    await s.click(field("Value"));
    await s.type(KEY_ID, { cps: 26 });
    await s.click(add);
    await dialog.getByText("KALSHI_API_KEY_ID", { exact: true }).waitFor();
    await s.click(field("Name"));
    await s.type("KALSHI_PRIVATE_KEY", { cps: 26 });
    const chooser = app.waitForEvent("filechooser");
    await s.click(dialog.getByText("Choose a file"));
    await (await chooser).setFiles(keyFile);
    await s.wait(0.6);
    await s.click(add);
    await dialog.getByText("KALSHI_PRIVATE_KEY", { exact: true }).waitFor();
    await s.wait(0.8);
    await s.click(dialog.getByRole("button", { name: "Done" }));
  });
  await s.beat("read", async () => {
    await s.click(top("Views"));
    await s.click(app.getByText("Your account", { exact: true }).first());
    await s.click(view().getByRole("button", { name: "Read my account" }));
    const title = view().getByRole("heading", { name: /after fees/ });
    await title.waitFor({ timeout: 60000 });
    if (!/^\+\$61\.08 after fees/.test(await title.innerText())) throw new Error(`the account shows other figures: ${await title.innerText()}`);
    await s.hover(view().getByText("Open markets"), 0.8);
    await s.hover(view().getByRole("row", { name: /HIGHCORAL/ }), 0.8, { dx: 0.72 });
    await s.hover(view().getByRole("row", { name: /HIGHAMBER/ }), 0.8, { dx: 0.72 });
  });
  await s.beat("code", async () => {
    await s.click(top("Graph"));
    await s.click(node("pnl_by_series"), { dy: 0.3 });
    await s.click(app.getByRole("button", { name: /^(Expand|Open|Show) the inspector/ }));
    await app.locator(".cm-editor").filter({ hasText: "sum(profit)" }).first().waitFor();
    await s.hover(app.locator(".cm-editor").filter({ hasText: "sum(profit)" }).first(), 1.5, { on: "the whole step" });
  });

  const end = await s.card({ kicker: "Build and ship data apps with AI", title: "Grade the odds yourself", url: "exuvia.run" });
  await s.show(end);
  await s.beat("outro");
}
