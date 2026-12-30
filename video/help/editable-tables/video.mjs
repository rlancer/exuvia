/**
 * Editable tables: Ana fills in what the shop decided about each complaint,
 * corrects a cost the model got wrong and pastes the rest from a spreadsheet,
 * and the chart follows each time. Cleo, who has only the chart as an app, is
 * given the one table and fills in a row there. Ben changes a row that Ana changed first
 * and is asked which to keep; the history has it all.
 *
 * Everything on screen is real: `exuvia hub` with EXUVIA_AUTH=headers (hub.mjs),
 * and three people each in a browser window of their own. The shop (shop/) is invented.
 *
 * `EXUVIA` names the command that runs exuvia (`uvx exuvia`, the release on
 * PyPI, by default); a take of an unreleased change runs the checkout:
 *   EXUVIA="uv run --project /path/to/exuvia exuvia" node help/tools/record.mjs editable-tables
 */
import fs from "node:fs";
import path from "node:path";
import { HUB, headers, makeShop, startHub, waitUp } from "./hub.mjs";

const DOCS = "exuvia.run/docs/editable-tables";
const SHEET = [
  ["problem", "decision", "note"],
  ["Discount code refused", "fixx", "Expired codes"],
  ["Gift note missing", "watch", "Ask the packers"],
  ["Refund took too long", "fix", "Pay out the same day"],
];

export default async function film(s, { stage }) {
  s.children.push(startHub(stage));
  await waitUp();
  await makeShop();

  const anaWindow = await s.window({ label: "Ana's browser", headers: headers("ana") });
  const benWindow = await s.window({ label: "Ben's browser", headers: headers("ben") });
  const cleoWindow = await s.window({ label: "Cleo's browser", headers: headers("cleo") });
  // All keep the side panel folded, as a browser remembers it: the table and the chart get its room.
  for (const w of [anaWindow, benWindow, cleoWindow])
    await w.addInitScript(() => {
      if (window === window.top && !localStorage.getItem("exuvia-agent")) localStorage.setItem("exuvia-agent", "closed");
    });
  const ana = await s.newPage(`${HUB}/p/homeware/`, { context: anaWindow });

  const top = (page, name) => page.getByRole("tab", { name: new RegExp(`^${name}`) }).first();
  const node = (page, name) => page.locator(`.react-flow__node[data-id="${name}"]`);
  const button = (page, name) => page.getByRole("button", { name, exact: true });
  const cell = (page, column, problem) => page.getByRole("button", { name: new RegExp(`^${column} of ${problem}`) });
  const applied = (page) => page.getByRole("status").filter({ hasText: /^Saved\. Up to date/ }).first().waitFor({ timeout: 30000 });
  const waiting = (page) => page.getByRole("status").filter({ hasText: /^Saved\. Updating/ }).first().waitFor({ timeout: 10000 });
  const chart = ana.locator("iframe").first().contentFrame();
  /** The chart, once it says `total`: what was entered has reached it. */
  const board = async (total) => {
    await s.click(top(ana, "Views"));
    await chart.getByRole("heading", { name: total, exact: true }).waitFor({ timeout: 30000 });
  };
  const table = async (page) => {
    await top(page, "Data").click();
    await page.getByRole("button", { name: "decisions", exact: true }).click();
    await button(page, "Paste rows").waitFor();
  };

  await node(ana, "decisions").waitFor();
  await top(ana, "Views").click();
  await chart.getByText("Mugs chipped in the post").waitFor();

  const card = await s.card({ kicker: "Tutorial", title: "Editable tables", url: DOCS, art: "graph" });
  await s.show(card);
  s.start();
  await s.beat("intro");

  // ---- the chart ------------------------------------------------------------------
  await s.show(ana);
  await s.beat("board", async () => {
    await s.hover(chart.getByText("$1,900", { exact: true }), 1, { on: "what a model thinks" });
    await s.hover(chart.getByText("8 to decide"), 1, { dx: 0.9, on: "But what will" });
  });

  // ---- the node ------------------------------------------------------------------------
  await s.beat("code", async () => {
    await s.click(top(ana, "Graph"));
    await s.click(node(ana, "decisions"), { dx: 0.3, dy: 0.3, on: "give them" });
    await s.click(ana.getByRole("tablist", { name: /code, data, runs/ }).getByRole("tab", { name: /^Code/ }));
    const editor = ana.locator(".cm-editor").first();
    await editor.waitFor();
    const lines = fs.readFileSync(path.join(import.meta.dirname, "shop/nodes/decisions.py"), "utf8").split("\n");
    const at = (text) => lines.findIndex((l) => l.includes(text)) + 1;
    await s.selectCode([at("rows_from"), "indent"], [at("rows_from"), "end"], editor, { on: "which rows" });
    await s.selectCode([at('"decision"'), "indent"], [at('"note"'), "end"], editor, { on: "which columns", duration: 700 });
  });

  // ---- filling it in --------------------------------------------------------------------
  await s.beat("open", async () => {
    await s.click(button(ana, "Open the table"), { on: "Open the table" });
    await cell(ana, "note", "Mugs").waitFor();
    await s.hover(ana.getByText("Not filled in 8"), 0.8, { on: "waiting" });
  });
  await s.beat("fill", async () => {
    await s.click(ana.getByRole("combobox", { name: "decision of Mugs chipped in the post" }));
    await s.click(ana.getByRole("option", { name: "fix", exact: true }), { on: "fix those" });
    await s.click(cell(ana, "note", "Mugs"), { on: "And a note" });
    await s.type("Thicker boxes", { cps: 13 });
    await s.press("Enter");
    await waiting(ana);
    await s.point(ana.getByRole("status").filter({ hasText: /^Saved\./ }).first(), { dx: 1.1, dy: 0.9, on: "There's no save" });
    await applied(ana);
    await s.wait(0.6);
  });
  await s.beat("lit", async () => {
    await board("$1,900");
    await s.hover(chart.getByText("Thicker boxes"), 1, { dx: 0.9 });
  });

  // ---- a correction ------------------------------------------------------------------------
  await s.beat("correct", async () => {
    await s.click(top(ana, "Data"));
    await s.click(cell(ana, "cost", "Teapot"), { on: "four hundred" });
    await s.press("Control+a");
    await s.said("Ana knows");
    await s.type("2600", { cps: 7 });
    await s.press("Enter");
    await s.hover(ana.getByRole("button", { name: /^Reset cost of Teapot/ }), 1.8, { on: "The estimate" });
    await s.click(ana.getByRole("combobox", { name: "decision of Teapot lid doesn't fit" }));
    await s.click(ana.getByRole("option", { name: "fix", exact: true }));
    await waiting(ana);
    await board("$4,500"); // on camera as the new rows reach it, and the bars change places
  });
  await s.beat("top", async () => {
    await s.hover(chart.getByText("$2,600", { exact: true }), 1);
  });

  // ---- from a spreadsheet ---------------------------------------------------------------------
  const dialog = ana.getByRole("dialog");
  const rows = dialog.getByRole("textbox", { name: "Rows" });
  await s.beat("paste", async () => {
    await s.click(top(ana, "Data"));
    await s.click(button(ana, "Paste rows"), { on: "Paste them in" });
    await rows.waitFor();
    await s.wait(0.4);
    await ana.keyboard.insertText(SHEET.map((r) => r.join("\t")).join("\n"));
    await s.hover(dialog.getByText("must be one of", { exact: false }), 1.6, { on: "this one has" });
  });
  await s.beat("saved", async () => {
    // To the end of "fixx" with the keyboard: the caret is at the end of the paste.
    await rows.evaluate((el) => {
      const i = el.value.indexOf("fixx") + 4;
      el.setSelectionRange(i, i);
    });
    await s.press("Backspace");
    await s.click(dialog.getByRole("button", { name: "Save 3 rows" }), { on: "save all" });
    await dialog.waitFor({ state: "hidden" });
    await s.wait(0.8);
  });
  await s.beat("left", async () => {
    await s.click(ana.getByText(/^Not filled in 3$/), { on: "Not filled in" });
    await s.wait(1.2);
  });

  // ---- somebody who isn't on the project -----------------------------------------------------------
  const cleo = await s.newPage(`${HUB}/p/homeware/?app=fix_first`, { context: cleoWindow });
  const app = cleo.locator("iframe").first().contentFrame();
  await app.getByText("Parcel left in the rain").waitFor();
  await s.beat("give", async () => {
    await s.hover(ana.getByText("Parcel left in the rain", { exact: true }), 0.8, { on: "parcels" });
    await s.said("She has this", { lead: 0.3 });
    await s.show(cleo);
    await s.said("under Share", { lead: 0.9 });
    await s.show(ana);
    await s.click(button(ana, "Share"), { on: "Share" });
    const share = ana.getByRole("dialog");
    const who = share.getByRole("combobox", { name: "Who fills them in" });
    await who.waitFor();
    await s.click(who, { on: "gives her" });
    await s.type("cleo", { cps: 9 });
    await s.click(ana.getByRole("option", { name: /cleo/i }));
    await s.click(share.getByRole("button", { name: "Give", exact: true }));
    await share.getByRole("button", { name: /^More for cleo/i }).waitFor();
    await s.wait(1);
  });
  await cleo.reload();
  const decide = app.getByRole("group", { name: "What to do about Parcel left in the rain" }).getByRole("button", { name: "fix" });
  await decide.waitFor();
  await s.show(cleo);
  await s.beat("home", async () => {
    await s.hover(decide, 1.2, { on: "in the app" });
  });
  await s.beat("cleo", async () => {
    await s.click(decide, { on: "picks fix" });
    const how = app.getByRole("textbox", { name: "How to fix Parcel left in the rain" });
    await how.waitFor({ timeout: 30000 });
    await s.click(how, { on: "says how" });
    await s.type("Waterproof bags", { cps: 14 });
    await s.press("Enter");
  });
  await s.beat("follows", async () => {
    await app.getByRole("heading", { name: "$6,900", exact: true }).waitFor({ timeout: 30000 });
    await app.getByText("Waterproof bags").waitFor({ timeout: 30000 });
    await s.hover(app.getByText("Waterproof bags"), 1, { dx: 0.9 });
  });
  await ana.getByRole("dialog").getByRole("button", { name: "Done" }).click();
  await s.show(ana);
  await top(ana, "Data").click();

  // ---- two people ----------------------------------------------------------------------------------
  const ben = await s.newPage(`${HUB}/p/homeware/`, { context: benWindow });
  await node(ben, "decisions").waitFor();
  await table(ben);
  await cell(ben, "note", "Wrong colour").waitFor();
  await s.show(ben);
  await s.beat("both", async () => {
    await s.click(cell(ben, "note", "Wrong colour"));
    await s.type("New labels on the shelves", { cps: 14 });
    await s.said("But Ana", { lead: 0.2 });
    await s.show(ana);
    await s.click(cell(ana, "note", "Wrong colour"));
    await s.type("Scan before packing", { cps: 16 });
    await s.press("Enter");
    await waiting(ana);
    await s.wait(0.7);
  });
  await s.show(ben);
  await s.beat("choose", async () => {
    await s.press("Enter");
    await ben.getByText("before your edit was saved").waitFor();
    await s.hover(ben.getByText("theirs", { exact: false }).first(), 0.8, { dx: 0.4, on: "Ben sees" });
    await s.click(button(ben, "Keep theirs"), { on: "picks one" });
    await s.wait(1);
  });

  // ---- the history ------------------------------------------------------------------------------
  await s.beat("history", async () => {
    await s.click(button(ben, "History").first(), { on: "in the history" });
    await ben.getByRole("dialog").getByText("Scan before packing").waitFor();
    await s.hover(ben.getByRole("dialog").getByRole("button", { name: /^Undo/ }).first(), 1.5, { on: "undo it" });
  });
  await s.show(ana);
  await s.beat("final", async () => {
    await board("$6,900");
    await s.wait(2);
  });

  const end = await s.card({ kicker: "Build and ship data apps with AI", title: "What do your people know?", url: "exuvia.run" });
  await s.show(end);
  await s.beat("outro");
}
