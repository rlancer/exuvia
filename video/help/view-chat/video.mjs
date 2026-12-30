/**
 * An assistant in your app: a view with a chat of its own (`useAgent`), in its
 * own design. Ana asks it why sales grew, sees the code that makes it, and
 * finds that it can't change anything. Ben, who can only view the project,
 * asks for it from the page; Ana lets viewers chat, and Ben asks too.
 *
 * Everything on screen is real: `exuvia hub` with EXUVIA_AUTH=headers, two
 * people each in a browser window of their own whose requests carry the
 * headers a sign-in proxy would add, and the built-in agent on the model an
 * OpenRouter key gets by default. The shop and its orders are ask-why's
 * (invented, and seeded, so the figures are the same on every take); the view
 * is board/. What the agent says is not the same on every take: one whose
 * answer lacks what the narration states, or has no chart, stops with an error.
 *
 * `EXUVIA` names the command that runs exuvia (`uvx exuvia`, the release on
 * PyPI, by default); a take of an unreleased change runs the checkout:
 *   EXUVIA="uv run --project /path/to/exuvia exuvia" node help/tools/record.mjs view-chat
 */
import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { ordersCsv } from "../ask-why/orders.mjs";
import { HUB, api, headers, settle, waitUp } from "../fork/hub.mjs";

const HERE = import.meta.dirname;
const EXUVIA = (process.env.EXUVIA ?? "uvx exuvia").split(" ").filter(Boolean);
const WHY = "Why did sales go up here? Show me a chart.";
const CHANGE = "Double all the West's prices.";
const BENS = "Which region sells the least?";

export default async function film(s, { stage }) {
  const shop = path.join(stage, "templates", "homeware");
  fs.cpSync(path.join(HERE, "../ask-why/shop"), shop, { recursive: true });
  fs.rmSync(path.join(shop, "views"), { recursive: true });
  fs.cpSync(path.join(HERE, "board"), path.join(shop, "views", "sales"), { recursive: true });
  fs.mkdirSync(path.join(shop, "data"));
  fs.writeFileSync(path.join(shop, "data", "orders.csv"), ordersCsv(10)); // January to October
  fs.mkdirSync(path.join(stage, "projects"));
  // The recording's machine may have a key only its proxy knows: any value turns the agent on.
  const env = { ...process.env, EXUVIA_AUTH: "headers", OPENROUTER_API_KEY: process.env.OPENROUTER_API_KEY || "proxy-injected" };
  for (const k of Object.keys(env)) if (k.startsWith("EXUVIA_") && k !== "EXUVIA_AUTH") delete env[k];
  s.children.push(
    spawn(EXUVIA[0], [...EXUVIA.slice(1), "hub", "projects", "--port", new URL(HUB).port, "--templates", "templates"], { cwd: stage, env, stdio: ["ignore", "ignore", "inherit"] }),
  );
  await waitUp();
  await api("ana", "POST", "/api/projects", { id: "homeware", name: "Homeware", template: "homeware", access: "view" });
  await api("ana", "POST", "/p/homeware/api/run-stale");
  await new Promise((r) => setTimeout(r, 1500));
  const made = await settle("ana", "homeware");
  if (made.nodes.some((n) => n.state !== "fresh")) throw new Error("the shop's nodes did not run");

  const anaWindow = await s.window({ label: "Ana's browser", headers: headers("ana") });
  const benWindow = await s.window({ label: "Ben's browser", headers: headers("ben") });
  // The workbench with its side panel folded, as a browser remembers it: the code gets its room.
  await anaWindow.addInitScript(() => {
    if (window === window.top && !localStorage.getItem("exuvia-agent")) localStorage.setItem("exuvia-agent", "closed");
  });
  const PAGE = `${HUB}/p/homeware/?app=sales`;
  const ana = await s.newPage(PAGE, { context: anaWindow });
  const bench = await s.newPage(`${HUB}/p/homeware/`, { context: anaWindow });
  const ben = await s.newPage(PAGE, { context: benWindow });

  const view = (page) => page.locator("iframe").first().contentFrame();
  const region = (page, name) => view(page).getByRole("button", { name, exact: true });
  const answers = (page) => view(page).locator(".agent");
  const ask = async (page, text) => {
    await s.click(view(page).getByRole("textbox", { name: "Ask Clay" }));
    await s.type(text, { cps: 20 });
    await s.press("Enter");
  };
  /** Clay at work, played faster: "Clay is thinking…" comes with the question and goes with the answer. */
  const work = (page, speed) =>
    s.fast(speed, async () => {
      const busy = view(page).getByRole("status");
      await busy.waitFor({ timeout: 20000 });
      await busy.waitFor({ state: "hidden", timeout: 300000 });
    });
  const said = async (page, ...parts) => {
    const text = await answers(page).last().innerText();
    console.log(`        Clay: ${text.replace(/\s+/g, " ").slice(0, 700)}`);
    for (const part of parts) if (!part.test(text)) throw new Error(`the answer has no ${part}: film it again\n${text}`);
  };
  /** Scrolls the conversation with the wheel until `locator` is `margin` px under its top. */
  const wheelTo = async (page, locator, margin = 10) => {
    const area = await view(page).locator(".log").boundingBox();
    await s.move(area.x + area.width * 0.9, area.y + area.height * 0.55);
    const dy = (await locator.boundingBox()).y - area.y - margin;
    const steps = Math.max(1, Math.round(Math.abs(dy) / 30));
    for (let i = 0; i < steps; i++) {
      await page.mouse.wheel(0, dy / steps);
      await s.pause(25);
    }
    await s.pause(300);
  };

  await region(ana, "South").waitFor();
  await view(ben).getByRole("button", { name: "Ask to talk to Clay" }).waitFor();
  await bench.getByRole("tab", { name: /^Views/ }).first().click();
  await bench.getByRole("tab", { name: /^Code/ }).first().click();
  const file = (name) => bench.getByText(name, { exact: true }).first();
  await file("Clay.tsx").waitFor();
  const card = await s.card({ kicker: "Tutorial", title: "An assistant in your app", url: "exuvia.run/docs/view-chat", art: "graph" });

  await s.show(card);
  s.start();
  await s.beat("intro");

  // ---- a question, asked in the page ----------------------------------------------
  await s.show(ana);
  await s.beat("app", async () => {
    await s.hover(view(ana).getByText("Homeware", { exact: true }), 0.8, { on: "a small shop" });
    await s.hover(view(ana).getByText("Hi, I'm Clay", { exact: false }), 1, { dx: 0.5, on: "this is Clay" });
    await s.hover(view(ana).getByRole("textbox"), 1, { on: "right there" });
  });
  await s.beat("ask", async () => {
    await s.click(region(ana, "South"), { on: "the South" });
    await ask(ana, WHY);
  });
  await s.beat("work", () => work(ana, 5));
  await s.beat("answer", async () => {
    await said(ana, /espresso/i);
    const chart = answers(ana).last().locator("figure", { has: ana.locator(".vega-embed canvas, .vega-embed svg") }).last();
    await wheelTo(ana, answers(ana).last(), 10);
    await s.said("And the chart", { lead: 0.7 });
    await wheelTo(ana, chart);
    await s.wait(2.6);
  });

  // ---- the code -----------------------------------------------------------------------
  await s.show(bench);
  await s.beat("code", async () => {
    const editor = bench.locator(".cm-editor").first();
    const pick = async (name, text, on) => {
      const lines = fs.readFileSync(path.join(HERE, "board", name), "utf8").split("\n");
      const line = lines.findIndex((l) => l.includes(text)) + 1;
      await s.selectCode([line, "indent"], [line, "end"], editor, { on });
    };
    await s.click(file("view.json"), { on: "The view's settings" });
    await editor.getByText('"actions"').waitFor();
    await pick("view.json", '"actions"');
    await s.click(file("Clay.tsx"), { on: "Then, one hook", lead: 0.6 });
    await editor.getByText("useAgent();").waitFor();
    await pick("Clay.tsx", "= useAgent()");
    await pick("Clay.tsx", "<AgentAnswer", "one component");
    await s.wait(1.5);
  });

  // ---- it only reads -------------------------------------------------------------------
  await s.show(ana);
  await s.beat("change", async () => {
    await s.said("Ana owns");
    await ask(ana, CHANGE);
    await work(ana, 5);
  });
  await s.beat("refused", async () => {
    await said(ana, /can.?t|cannot|can only|not able|unable/i);
    await wheelTo(ana, answers(ana).last(), 50);
    await s.wait(1.5);
  });

  // ---- someone who can only look ----------------------------------------------------------
  await s.show(ben);
  await s.beat("ben", async () => {
    await s.click(view(ben).getByRole("button", { name: "Ask to talk to Clay" }), { on: "a button to ask" });
    const send = ben.getByRole("dialog").getByRole("button", { name: "Send request" });
    await send.waitFor();
    await s.wait(1.6);
    await s.click(send);
    await view(ben).getByText("You've asked", { exact: false }).waitFor();
    await s.wait(1.2);
  });
  await s.show(bench);
  await s.beat("share", async () => {
    await s.click(bench.getByRole("button", { name: /^Share/ }).first());
    const allow = bench.getByRole("dialog").getByRole("button", { name: "Let viewers chat" });
    await s.hover(bench.getByRole("dialog").getByText("Asked to chat with the agent", { exact: false }), 0.8, { on: "the request" });
    await s.click(allow, { on: "lets viewers chat" });
    await allow.waitFor({ state: "detached" });
    await s.wait(1);
  });
  await s.show(ben);
  await s.beat("open", async () => {
    await ben.reload();
    await view(ben).getByRole("textbox", { name: "Ask Clay" }).waitFor();
    await ask(ben, BENS);
    await work(ben, 5);
  });
  await s.beat("bens", async () => {
    await said(ben, /\bWest\b/);
    await wheelTo(ben, answers(ben).last(), 50);
    await s.wait(1.5);
  });

  const end = await s.card({ kicker: "Build and ship data apps with AI", title: "What will people ask yours?", url: "exuvia.run" });
  await s.show(end);
  await s.beat("outro");
}
