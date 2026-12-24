/**
 * Make a copy: Ben, who can only view Ana's Markets, copies it, sees what the
 * copy still needs (a secret to set, schedules paused), sets the secret,
 * lowers the alert threshold, runs it and resumes a schedule, while Ana's
 * Markets stays as it was.
 *
 * Everything on screen is real: `exuvia hub` with EXUVIA_AUTH=headers (hub.mjs),
 * two people each in a browser window of their own, whose requests carry the
 * headers a sign-in proxy would add. Markets is made through the hub's API, as
 * Ana, before the camera starts.
 *
 * `EXUVIA` names the command that runs exuvia (`uvx exuvia`, the release on
 * PyPI, by default); a take of an unreleased change runs the checkout:
 *   EXUVIA="uv run --project /path/to/exuvia exuvia" node help/tools/record.mjs fork
 */
import fs from "node:fs";
import path from "node:path";
import { HUB, api, headers, makeMarkets, settle, startHub, waitUp } from "./hub.mjs";

const DOCS = "exuvia.run/docs/hub";
const NAME = "Markets sandbox";
const COPY = "markets-sandbox";
const KEY = "bens-made-up-key";

export default async function film(s, { stage }) {
  const hub = startHub(stage);
  s.children.push(hub);
  await waitUp();
  await makeMarkets();

  const anaWindow = await s.window({ label: "Ana's browser", headers: headers("ana") });
  const benWindow = await s.window({ label: "Ben's browser", headers: headers("ben") });
  // Both keep the side panel folded, as a browser remembers it: the graph, the code and the table get its room.
  for (const w of [anaWindow, benWindow])
    await w.addInitScript(() => {
      if (window === window.top && !localStorage.getItem("exuvia-agent")) localStorage.setItem("exuvia-agent", "closed");
    });
  const ana = await s.newPage(`${HUB}/p/markets/`, { context: anaWindow });
  const ben = await s.newPage(`${HUB}/`, { context: benWindow });

  const node = (page, name) => page.locator(`.react-flow__node[data-id="${name}"]`);
  const top = (page, name) => page.getByRole("tab", { name: new RegExp(`^${name}`) }).first();
  const tab = (page, name) => page.getByRole("tablist", { name: /code, data, runs/ }).getByRole("tab", { name: new RegExp(`^${name}`) });
  const button = (page, name) => page.getByRole("button", { name, exact: true });
  const editor = (page) => page.locator(".cm-editor").first();
  // Where some text sits in a file on disk, as [line, column] for the editor.
  const find = (file, text) => {
    const lines = fs.readFileSync(file, "utf8").split("\n");
    for (let i = 0; i < lines.length; i++) {
      const col = lines[i].indexOf(text);
      if (col >= 0) return [i + 1, col];
    }
    throw new Error(`"${text}" is not in ${file}`);
  };
  // The code pane is ready when its line numbers stand beside their lines, a moment after the text is there.
  const lined = async (page, line) => {
    for (const end = Date.now() + 30000; ; await new Promise((r) => setTimeout(r, 60))) {
      try {
        return await s.codeAt(line, 0, editor(page));
      } catch (error) {
        if (Date.now() > end) throw error;
      }
    }
  };
  const copyFile = (rel) => path.join(stage, "projects", COPY, rel);
  const pointAtCode = async (page, file, text, dx = 0) => {
    const [line, col] = find(file, text);
    const at = await s.codeAt(line, col, editor(page));
    await s.move(at.x + dx, at.y);
  };
  await node(ana, "vol_alerts").waitFor();
  await ben.getByRole("link", { name: /^Markets/ }).first().waitFor();

  const card = await s.card({ kicker: "Tutorial", title: "Make a copy", url: DOCS, art: "mark" });
  await s.show(card);
  s.start();
  await s.beat("intro");

  // ---- a project Ben can only view ------------------------------------------------
  await s.show(ben);
  await s.beat("view", async () => {
    await s.click(ben.getByRole("main").getByRole("link", { name: /^Markets/ }).first(), { on: "Markets" });
    await node(ben, "vol_alerts").waitFor();
    await s.hover(ben.getByText("View only.", { exact: false }).first(), 0.8, { on: "but not change" });
    await s.hover(node(ben, "vol_alerts"), 1, { dx: 0.3, dy: 0.3, on: "these alerts" });
  });

  // ---- the dialog ---------------------------------------------------------------------------
  const dialog = ben.getByRole("dialog");
  await s.beat("dialog", async () => {
    await s.click(ben.getByRole("button", { name: "Markets: project menu" }), { on: "open the menu" });
    await s.click(ben.getByRole("menuitem", { name: /Make a copy/ }).or(ben.getByText("Make a copy…")).first(), { on: "Make a copy" });
    const name = dialog.getByLabel("Name", { exact: true });
    await name.waitFor();
    await s.click(name, { on: "Give it" });
    await s.press("Control+a");
    await s.type(NAME, { cps: 14 });
    if ((await dialog.getByLabel("Id", { exact: true }).inputValue()) !== COPY) throw new Error(`the id isn't ${COPY}`);
    await s.click(dialog.getByRole("combobox", { name: "Who else can open it" }), { on: "keep it private" });
    await s.click(ben.getByRole("option", { name: /^Only me/ }).first());
    await s.wait(0.4);
    await s.click(dialog.getByRole("button", { name: "Copy and open" }));
  });

  // ---- what it still needs ---------------------------------------------------------------
  await s.beat("ready", async () => {
    const notes = dialog.getByRole("listitem");
    await notes.first().waitFor();
    await s.hover(notes.filter({ hasText: "MARKET_DATA_KEY" }), 1.6, { dx: 0.3, on: "Secrets never" });
    await s.hover(notes.filter({ hasText: "paused" }), 1.6, { dx: 0.3, on: "the schedules" });
    await s.click(dialog.getByRole("button", { name: "Open the copy" }));
  });

  // ---- the copy ------------------------------------------------------------------------------
  await s.beat("copy", async () => {
    await node(ben, "vol_alerts").waitFor();
    await s.hover(node(ben, "rolling_vol"), 0.6, { dx: 0.3, on: "The code" });
    await s.hover(top(ben, "Views"), 0.6);
    await s.hover(top(ben, "Docs"), 0.6);
    await s.hover(ben.getByText(/^\d+ new$/).first(), 1, { on: "every node is new" });
  });

  // ---- the secret --------------------------------------------------------------------------
  await s.beat("secret", async () => {
    await s.click(ben.getByRole("group", { name: "Side panel" }).getByRole("button", { name: /^Settings/ }));
    const request = ben.getByText(`Set MARKET_DATA_KEY for this copy`).first();
    await request.waitFor();
    await s.hover(request, 1.4);
    await s.click(ben.getByRole("button", { name: "Set it" }).first(), { on: "Ben fills" });
    const env = ben.getByRole("dialog");
    await s.click(env.getByLabel("Value", { exact: true }));
    await s.type(KEY, { cps: 14 });
    await s.click(env.getByRole("button", { name: "Add", exact: true }));
    await env.getByText("Secret, hidden").waitFor();
    await s.wait(0.6);
    await s.click(env.getByRole("button", { name: "Done" }));
    await s.click(button(ben, "Collapse the side panel"));
  });

  // ---- a change, and a run --------------------------------------------------------------------
  await s.beat("change", async () => {
    await s.click(node(ben, "vol_alerts"), { dx: 0.3, dy: 0.3 });
    await lined(ben, 4);
    const [line, col] = find(copyFile("nodes/vol_alerts.py"), "0.40");
    await s.selectCode([line, col], [line, col + 4], editor(ben), { on: "Make it thirty" });
    await s.type("0.30", { cps: 10 });
    await s.press("Escape"); // the editor's completions
    await s.said("save");
    await s.shortcut("Control+s", 900);
    if (!fs.readFileSync(copyFile("nodes/vol_alerts.py"), "utf8").includes("THRESHOLD = 0.30")) throw new Error("the edit didn't land");
    await s.click(ben.getByRole("button", { name: /^Run stale/ }), { on: "run it all" });
  });
  await s.beat("ran", async () => {
    await s.fast(3, async () => {
      await new Promise((r) => setTimeout(r, 1000));
      const p = await settle("ben", COPY);
      const bad = p.nodes.filter((n) => n.state !== "fresh");
      if (bad.length) throw new Error(`the copy's run left ${bad.map((n) => `${n.name} ${n.state}`).join(", ")}`);
      await node(ben, "vol_alerts").filter({ hasText: "fresh" }).waitFor();
    });
    await s.click(tab(ben, "Data"));
    await s.wait(1.4);
  });

  // ---- a schedule ---------------------------------------------------------------------------
  await s.beat("schedule", async () => {
    await s.click(node(ben, "prices"), { dx: 0.3, dy: 0.3 });
    await s.click(button(ben, "Resume"), { on: "resume the schedule" });
    await button(ben, "Pause").waitFor();
    await s.hover(ben.getByText(/^\(next /).first(), 1.5, { on: "From now on" });
  });

  // ---- the original ------------------------------------------------------------------------------
  await ana.reload();
  await node(ana, "vol_alerts").waitFor();
  await s.show(ana);
  await s.beat("original", async () => {
    await s.click(node(ana, "vol_alerts"), { dx: 0.3, dy: 0.3 });
    await lined(ana, 4);
    await pointAtCode(ana, path.join(stage, "projects", "markets", "nodes", "vol_alerts.py"), "THRESHOLD = 0.40", 140);
    await s.click(tab(ana, "Runs"), { on: "not a single" });
    if (await ana.getByText(/\bben\b/).count()) throw new Error("a run of Ben's shows in Ana's Markets");
    await s.wait(1.2);
  });

  const end = await s.card({ kicker: "Build and ship data apps with AI", title: "Whose work will you build on?", url: "exuvia.run" });
  await s.show(end);
  await s.beat("outro");
}
