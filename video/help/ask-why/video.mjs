/**
 * Ask your dashboard why: a question about the view on screen, answered for
 * what is picked in it, with a chart; the line of code that says what is
 * picked; the view itself in the chat; a chat opened again after new data; and
 * the Ask button of a view shown as an app. Everything on screen is real:
 * `exuvia serve` on a small shop (shop/), and the built-in agent on the model
 * an OpenRouter key gets by default. Its key comes from the recording's
 * environment, never from the project's .env.
 *
 * The shop and its orders are invented (orders.mjs) and seeded, so the figures
 * are the same on every take. What the agent says about them is not: a take
 * whose answer lacks a figure the narration states, or has no chart, stops
 * with an error.
 *
 * `EXUVIA` names the command that runs exuvia (`uvx exuvia`, the release on
 * PyPI, by default); a take of an unreleased change runs the checkout:
 *   EXUVIA="uv run --project /path/to/exuvia exuvia" node help/tools/record.mjs ask-why
 */
import { execFileSync, spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { ordersCsv } from "./orders.mjs";

const DOCS = "exuvia.run/docs/agent";
const APP = "http://127.0.0.1:7420/";
const EXUVIA = (process.env.EXUVIA ?? "uvx exuvia").split(" ").filter(Boolean);
const SHOP = path.join(path.dirname(fileURLToPath(import.meta.url)), "shop");
const WHY = "Why did this grow so much since January?";
const SHOW = "Show me the sales board";
const WEST = "How is this one doing?";

export default async function film(s, { stage }) {
  const project = path.join(stage, "homeware");
  fs.cpSync(SHOP, project, { recursive: true });
  fs.mkdirSync(path.join(project, "data"));
  const orders = (months) => fs.writeFileSync(path.join(project, "data", "orders.csv"), ordersCsv(months));
  orders(10); // January to October
  // The recording's machine may have a key only its proxy knows: any value turns the agent on.
  const env = { ...process.env, OPENROUTER_API_KEY: process.env.OPENROUTER_API_KEY || "proxy-injected" };
  execFileSync(EXUVIA[0], [...EXUVIA.slice(1), "run", "homeware"], { cwd: stage, stdio: "ignore", env });
  const server = spawn(EXUVIA[0], [...EXUVIA.slice(1), "serve", "homeware", "--port", "7420"], { cwd: stage, stdio: "ignore", env, detached: true });
  try {
    for (let i = 0; !(await fetch(APP).then((r) => r.ok, () => false)); i++) {
      if (i > 480) throw new Error(`no workbench at ${APP} after two minutes`);
      await new Promise((r) => setTimeout(r, 250));
    }
    await take(s, { orders });
  } finally {
    process.kill(-server.pid, "SIGINT");
  }
}

async function take(s, { orders }) {
  const card = await s.card({ kicker: "Tutorial", title: "Ask your dashboard why", url: DOCS, art: "graph" });
  const app = await s.newPage(APP);
  // A wider chat, before the camera rolls: its charts and the view in it have more to show. Dragged beside
  // the graph: beside a view, the browser gives its frame the moves a script makes (a hand's it does not).
  const edge = await app.getByRole("separator", { name: "Resize the side panel" }).boundingBox();
  const x = edge.x + edge.width / 2;
  await app.mouse.move(x, 380);
  await app.mouse.down();
  await app.mouse.move(x - 90, 380, { steps: 5 });
  await app.mouse.up();
  await app.getByRole("tab", { name: /^Views/ }).first().click();
  const board = app.locator("iframe").first();
  await board.contentFrame().getByRole("button", { name: "South" }).waitFor();

  const top = (name) => app.getByRole("tab", { name: new RegExp(`^${name}`) }).first();
  const node = (name) => app.locator(`.react-flow__node[data-id="${name}"]`);
  const chat = (page) => page.locator(".astryx-chat-layout");
  const said = async (page, ...parts) => {
    const text = await chat(page).innerText();
    for (const part of parts) if (!part.test(text)) throw new Error(`the agent's answer has no ${part}: film it again\n${text}`);
  };
  const type = async (page, text) => {
    await s.click(chat(page).getByRole("textbox"));
    await s.type(text, { cps: 20 });
  };
  /** The agent at work, played faster: its Stop button comes with the request and goes with the answer. */
  const work = (page, speed) =>
    s.fast(speed, async () => {
      const stop = page.locator('button[aria-label="Stop"]');
      await stop.waitFor({ timeout: 20000 });
      await stop.waitFor({ state: "hidden", timeout: 300000 });
    });
  /** Scrolls the chat with the wheel until `locator` is `margin` px under its top, the pointer at its left edge. */
  const wheelTo = async (page, locator, margin = 12) => {
    const area = await chat(page).boundingBox();
    await s.move(area.x + 16, area.y + 150); // clear of the edge that resizes the panel
    const dy = (await locator.boundingBox()).y - area.y - margin;
    const steps = Math.max(1, Math.round(Math.abs(dy) / 40));
    for (let i = 0; i < steps; i++) {
      await page.mouse.wheel(0, dy / steps);
      await s.pause(25);
    }
    await s.pause(300);
  };
  const shown = (page) => chat(page).getByRole("figure");

  await s.show(card);
  s.start();
  await s.beat("intro");

  // ---- the question -----------------------------------------------------------
  await s.show(app);
  await s.beat("board", async () => {
    await s.click(board.contentFrame().getByRole("button", { name: "South" }), { on: "Pick the South" });
    await s.wait(0.7);
    await s.hover(board.contentFrame().getByRole("heading"), 1, { dx: 0.3, on: "more than doubled" });
    const first = await board.contentFrame().locator("header").innerText();
    if (!/\$17,646[\s\S]*\$7,254/.test(first)) throw new Error(`the board shows other figures: ${first}`);
  });
  await s.beat("ask", async () => {
    await type(app, WHY);
    await s.hover(chat(app).getByText("Sales board", { exact: true }).last(), 1.5, { on: "The view we're" });
  });
  await s.beat("work", async () => {
    await s.press("Enter");
    await work(app, 5);
  });
  await s.beat("answer", async () => {
    const chart = shown(app).last();
    await chart.locator("svg.marks").waitFor();
    await said(app, /espresso set/i, /\b12\b/, /\b1[13]6\b/); // October's or September's
    await wheelTo(app, chart);
    // Then down to the words with the figures, and back up for the button.
    await s.said("In January", { lead: 0.6 });
    await wheelTo(app, chat(app).getByText(/\b1[13]6\b/).last(), 260);
    await s.said("more than a");
    await s.wait(1.6);
  });
  await s.beat("full", async () => {
    await wheelTo(app, shown(app).last());
    await s.click(shown(app).last().getByRole("button", { name: "Full screen" }), { on: "Open the chart" });
    const dialog = app.getByRole("dialog");
    await dialog.locator("svg.marks").waitFor();
    await s.click(dialog.getByRole("button", { name: "The rows" }), { on: "the rows" });
    await s.wait(1);
    await s.click(dialog.getByRole("button", { name: "The rows" }), { on: "and the query" });
    await s.click(dialog.getByRole("button", { name: "The query" }));
    await s.wait(2.2);
    await s.press("Escape");
  });
  await s.beat("code", async () => {
    await s.click(app.getByRole("tab", { name: /^Code/ }).first(), { on: "The view told" });
    await s.click(app.getByText("App.tsx", { exact: true }).first());
    const lines = fs.readFileSync(path.join(SHOP, "views/sales_board/App.tsx"), "utf8").split("\n");
    const line = lines.findIndex((l) => l.includes("useAgentContext({")) + 1;
    const editor = app.locator(".cm-editor").first();
    await editor.waitFor();
    await s.said("One line", { lead: 0.3 });
    await s.selectCode([line, "indent"], [line, "end"], editor);
    await s.wait(2);
  });

  // ---- a view in the chat -----------------------------------------------------------
  await s.beat("view", async () => {
    await s.click(top("Graph"));
    await type(app, SHOW);
    await s.press("Enter");
    await work(app, 3);
    // It opens on Everywhere: a take in which the agent says otherwise is not one to show.
    const answer = (await chat(app).innerText()).split(SHOW).at(-1);
    if (/for the South|South region|South is/.test(answer)) throw new Error(`the agent takes the board for the South's: film it again\n${answer}`);
  });
  await s.beat("live", async () => {
    const figure = shown(app).last();
    const frame = figure.locator("iframe").contentFrame();
    await frame.getByRole("heading").waitFor();
    await wheelTo(app, figure);
    await s.click(frame.getByRole("button", { name: "North" }), { on: "Pick another" });
    await s.wait(1.5);
  });

  // ---- new data ------------------------------------------------------------------------
  await s.beat("november", async () => {
    orders(11);
    await s.click(node("orders"), { dx: 0.4, dy: 0.3 });
    await s.click(app.getByRole("button", { name: "Run", exact: true }).first());
    // monthly_sales runs after it.
    await s.fast(2, () => node("monthly_sales").getByText("44 rows").waitFor({ timeout: 60000 }));
  });
  await s.beat("later", async () => {
    await s.click(app.getByRole("button", { name: "New chat" }));
    await s.click(chat(app).getByText(WHY), { on: "that first chat" });
    const chart = shown(app).first();
    await chart.locator("svg.marks").waitFor();
    await wheelTo(app, chart);
    const current = chart.getByRole("button", { name: "Show current" });
    await s.hover(current, 0.3, { dx: -1.2, on: "it tells you" });
    await s.click(current, { on: "One click" });
    await chart.getByRole("button", { name: "Show as answered" }).waitFor();
    await s.wait(1.5);
  });

  // ---- as an app ----------------------------------------------------------------------------
  await s.beat("app", async () => {
    await s.click(top("Views"));
    await s.click(app.getByRole("tab", { name: "View", exact: true }));
    const popup = app.waitForEvent("popup");
    await s.click(app.getByRole("button", { name: "Open as an app" }), { on: "Open a view" });
    const alone = await popup;
    const west = alone.locator("iframe").first().contentFrame().getByRole("button", { name: "West" });
    await west.waitFor();
    await s.show(alone);
    await s.click(west);
    await s.click(alone.getByRole("button", { name: "Ask", exact: true }), { on: "an Ask button" });
    await chat(alone).getByRole("textbox").waitFor();
    await s.wait(0.8);
    await s.click(alone.getByRole("button", { name: "New chat" }));
  });
  await s.beat("west", async () => {
    await type(s.page, WEST);
    await s.press("Enter");
    await work(s.page, 5);
    await said(s.page, /\bWest\b/);
    await s.wait(3);
  });

  const end = await s.card({ kicker: "Build and ship data apps with AI", title: "What would you ask yours?", url: "exuvia.run" });
  await s.show(end);
  await s.beat("outro");
}
