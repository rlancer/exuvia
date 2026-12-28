/**
 * Work with your files: a folder dropped on an empty project, a workbook made a
 * table, the documents made searchable, one of them amended and dropped again,
 * a question to the agent, and the graph of it all. Everything on screen is
 * real: `exuvia serve` on an empty project, the files of samples.mjs, and the
 * built-in agent on the model an OpenRouter key gets by default. Only the files
 * under the pointer are drawn, as headless Chrome shows none while it drags;
 * the drop itself is Chrome's own, of files on disk.
 *
 * What the agent says is not the same on every take: one whose answer lacks
 * what the narration says stops with an error.
 *
 * `EXUVIA` names the command that runs exuvia (`uvx exuvia`, the release on
 * PyPI, by default); a take of an unreleased change runs the checkout:
 *   EXUVIA="uv run --project /path/to/exuvia exuvia" node help/tools/record.mjs files
 */
import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { makeSamples } from "./samples.mjs";

const DOCS = "exuvia.run/docs/files";
const APP = "http://127.0.0.1:7420/";
const EXUVIA = (process.env.EXUVIA ?? "uvx exuvia").split(" ").filter(Boolean);
const PHRASE = "days of written notice";
const QUESTION = "Which contract gives us the longest to pay?";

export default async function film(s, { stage }) {
  const samples = await makeSamples(s.browser, path.join(stage, "desktop"));
  const project = path.join(stage, "suppliers");
  fs.mkdirSync(path.join(project, "nodes"), { recursive: true });
  // The recording's machine may have a key only its proxy knows: any value turns the agent on.
  const env = { ...process.env, OPENROUTER_API_KEY: process.env.OPENROUTER_API_KEY || "proxy-injected" };
  const server = spawn(EXUVIA[0], [...EXUVIA.slice(1), "serve", "suppliers", "--port", "7420"], { cwd: stage, stdio: "ignore", env, detached: true });
  try {
    for (let i = 0; !(await fetch(APP).then((r) => r.ok, () => false)); i++) {
      if (i > 480) throw new Error(`no workbench at ${APP} after two minutes`);
      await new Promise((r) => setTimeout(r, 250));
    }
    await take(s, samples);
  } finally {
    process.kill(-server.pid, "SIGINT");
  }
}

/** Drags a folder in from the edge of the window and lets it go at (x, y): the page gets Chrome's own drag events. */
async function dropFolder(s, folder, x, y, { on } = {}) {
  const { page } = s;
  const cdp = await page.context().newCDPSession(page);
  const data = { items: [], files: [folder], dragOperationsMask: 1 };
  const send = (type, px, py) => cdp.send("Input.dispatchDragEvent", { type, x: px, y: py, data });
  if (on) await s.said(on, { lead: 1.5 });
  const from = { x: 8, y: 640 };
  await s.move(from.x, from.y, { duration: 0 });
  await page.evaluate((name) => {
    const held = document.createElement("div");
    held.id = "__helpHeld";
    held.style.cssText =
      "position:fixed;left:0;top:0;z-index:2147483645;pointer-events:none;display:flex;align-items:center;gap:8px;padding:8px 14px 8px 10px;" +
      "border-radius:8px;background:rgba(40,52,84,.94);color:#fff;font:600 13px system-ui,sans-serif;box-shadow:0 6px 20px rgba(0,0,0,.45);transform:translate(-300px,0)";
    held.innerHTML = '<svg width="22" height="18" viewBox="0 0 22 18"><path d="M1 3a2 2 0 0 1 2-2h5l2 2h9a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2z" fill="#7aa2ff"/></svg>';
    held.append(name);
    document.documentElement.append(held);
  }, path.basename(folder));
  // The page hears of the drag, not of the mouse: the pointer and what it holds are moved with it.
  const at = (px, py) =>
    page.evaluate(([a, b]) => {
      window.dispatchEvent(new MouseEvent("mousemove", { clientX: a, clientY: b, bubbles: true }));
      document.getElementById("__helpHeld").style.transform = `translate(${a + 14}px, ${b + 12}px)`;
    }, [px, py]);
  await send("dragEnter", from.x, from.y);
  const steps = 26;
  for (let i = 1; i <= steps; i++) {
    const t = 1 - (1 - i / steps) ** 3;
    const px = from.x + (x - from.x) * t, py = from.y + (y - from.y) * t;
    await at(px, py);
    await send("dragOver", px, py);
    await s.pause(28);
  }
  await s.pause(350);
  await send("drop", x, y);
  await page.evaluate(() => document.getElementById("__helpHeld").remove());
  s.pointer.set(page, { x, y });
  await cdp.detach();
}

async function take(s, { first, later }) {
  const card = await s.card({ kicker: "Tutorial", title: "Work with your files", url: DOCS, art: "graph" });
  const app = await s.newPage(APP);
  await app.getByRole("button", { name: "Add files" }).waitFor();

  const button = (name) => app.getByRole("button", { name, exact: true });
  const dialog = app.getByRole("dialog");
  const chat = app.locator(".astryx-chat-layout");
  const top = (name) => app.getByRole("tab", { name: new RegExp(`^${name}`) }).first();
  const folder = app.getByRole("button", { name: /^contracts\b/ }).or(app.getByText("contracts", { exact: true })).first();
  const search = app.getByRole("textbox", { name: "Search in the files" });
  /** The page a phrase is on, of the Norrvik contract, once it says `days`. */
  const hit = (days) => app.getByText(new RegExp(`by giving ${days} days of written`)).first();

  await s.show(card);
  s.start();
  await s.beat("intro");

  await s.show(app);
  await s.beat("drop", async () => {
    await dropFolder(s, first, 640, 330, { on: "You see" });
    await button("Add 5 files").waitFor();
    await s.said("Give it a name", { lead: 0.4 });
    await s.click(dialog.getByRole("textbox", { name: "Folder" }));
    await s.press("Control+a", 60);
    await s.type("contracts", { cps: 14 });
    await s.click(button("Add 5 files"), { on: "add them" });
  });
  await s.beat("next", async () => {
    await dialog.getByText("What would you like to do with them?").waitFor();
    await s.hover(dialog.getByText("Warehouse lease.pdf has no text to read"), 1, { dx: 0.8, on: "one is a scan" });
  });
  await s.beat("sheet", async () => {
    await s.click(dialog.getByText("Use Freight rates 2027.xlsx as a table"), { on: "workbook" });
    const sheet = dialog.getByRole("combobox", { name: "Sheet" });
    await s.click(sheet, { on: "Pick a sheet" });
    await s.pause(350);
    await s.click(app.getByRole("option", { name: "Sea" }));
    await dialog.getByText("40 ft EUR").waitFor();
    await s.hover(dialog.getByText("40 ft EUR"), 0.6, { dy: 2.5, on: "check the rows" });
    await s.click(button("Make the table"), { on: "it's a table" });
    await app.getByText("10 rows").first().waitFor();
    await s.wait(1.4);
  });
  await s.beat("text", async () => {
    await s.click(folder);
    await s.click(button("More for this folder"), { on: "make" });
    await s.pause(250);
    await s.click(app.getByRole("menuitem", { name: "Make the files searchable" }));
    await app.getByText("Osterlund Cold Chain.pdf").first().waitFor();
    await s.wait(0.9);
  });
  await s.beat("search", async () => {
    await s.click(folder);
    await s.click(search);
    await s.type(PHRASE, { cps: 20 });
    await hit("sixty").waitFor();
    await s.hover(hit("sixty"), 1.2, { dx: 0.7, dy: 0.2, on: "Norrvik wants" });
  });

  await s.beat("later", async () => {
    await s.click(app.getByRole("button", { name: /^Clear/ }).first());
    await dropFolder(s, later, 560, 420, { on: "Drop the same" });
    await button("Add 1 file").waitFor();
    if ((await dialog.getByText("Already here", { exact: true }).count()) !== 4) throw new Error("four files should be there already");
    await s.hover(dialog.getByText("Already here", { exact: true }).nth(1), 0.5, { on: "Four files" });
    await s.hover(dialog.getByText("New version", { exact: true }).first(), 0.4, { on: "only the new" });
    await s.click(button("Add 1 file"), { on: "added" });
    await app.getByText(/version 2/).first().waitFor();
    await s.wait(0.6);
  });
  await s.beat("again", async () => {
    await s.click(search);
    await s.type(PHRASE, { cps: 26 });
    await hit("ninety").waitFor();
    await s.hover(hit("ninety"), 1, { dx: 0.7, dy: 0.2 });
  });

  await s.beat("ask", async () => {
    // The notice of the new version is over the agent's box for a few seconds: put away, if it is still there.
    const notice = button("Dismiss notification").first();
    if (await notice.isVisible()) await s.click(notice);
    await s.click(chat.getByRole("textbox"));
    await s.type(QUESTION, { cps: 17 });
  });
  await s.press("Enter");
  await s.fast(4, async () => {
    const stop = app.locator('button[aria-label="Stop"]');
    await stop.waitFor({ timeout: 20000 });
    await stop.waitFor({ state: "hidden", timeout: 300000 });
  });
  await s.beat("answer", async () => {
    const text = await chat.innerText();
    if (!/Halden/.test(text) || !/45|forty-five/i.test(text)) throw new Error(`the agent's answer is another one: film it again\n${text}`);
    await s.hover(chat.getByText(/Halden Shipping/).first(), 1.5);
  });

  await s.beat("graph", async () => {
    await s.click(top("Graph"), { on: "on the graph" });
    const node = app.locator('.react-flow__node[data-id="contracts_text"]');
    await s.hover(app.locator('.react-flow__node[data-id="contracts"]'), 0.4, { on: "your folder" });
    await s.click(node, { on: "built from it" });
    await s.click(app.getByRole("tab", { name: "Runs" }).last());
    const log = app.getByText(/partition\(s\) written \(Norrvik Freight\.pdf\)/).first();
    await log.waitFor();
    const lines = await log.boundingBox(); // the log's whole pane: the file's name is in its first lines
    await s.move(lines.x + lines.width * 0.45, lines.y + 46, { on: "the only file" });
    await s.wait(1.4);
  });
  await s.show(card);
  await s.beat("outro");
}
