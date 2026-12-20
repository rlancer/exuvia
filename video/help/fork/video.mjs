/**
 * Make a copy: Ben, who can only view Ana's Markets, copies it, sees what the
 * copy still needs (a secret to set, schedules paused), sets the secret,
 * resumes a schedule, lowers the alert threshold and runs it, while Ana's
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
const KEY = "mdk_test_4c19be70d2";

export default async function film(s, { stage }) {
  const hub = startHub(stage);
  s.children.push(hub);
  await waitUp();
  await makeMarkets();

  const anaWindow = await s.window({ label: "Ana's browser", headers: headers("ana") });
  const benWindow = await s.window({ label: "Ben's browser", headers: headers("ben") });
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
  const copyFile = (rel) => path.join(stage, "projects", COPY, rel);
  const pointAtCode = async (page, file, text, dx = 0) => {
    const [line, col] = find(file, text);
    const at = await s.codeAt(line, col, editor(page));
    await s.move(at.x + dx, at.y);
  };
  await node(ana, "vol_alerts").waitFor();
  await ben.getByRole("link", { name: /^Markets/ }).first().waitFor();

  const card = await s.card({ kicker: "exuvia tutorial", title: "Make a copy", url: DOCS });
  await s.show(card);
  s.start();
  await s.beat("intro");

  // ---- a project Ben can only view ------------------------------------------------
  await s.show(ben);
  await s.beat("view", async () => {
    await s.said("Markets is Ana's");
    await s.click(ben.getByRole("main").getByRole("link", { name: /^Markets/ }).first());
    await node(ben, "vol_alerts").waitFor();
    await s.said("not change it");
    await s.hover(ben.getByText("View only.", { exact: false }).first(), 0.8);
    await s.said("a lower threshold");
    await s.hover(node(ben, "vol_alerts"), 1, { dx: 0.3, dy: 0.3 });
    await s.said("it needs a copy");
    const menu = ben.getByRole("button", { name: "Markets: project menu" });
    await s.hover(menu, 0.6);
  });

  // ---- the dialog ---------------------------------------------------------------------------
  const dialog = ben.getByRole("dialog");
  await s.beat("dialog", async () => {
    await s.click(ben.getByRole("button", { name: "Markets: project menu" }));
    await s.click(ben.getByRole("menuitem", { name: /Make a copy/ }).or(ben.getByText("Make a copy…")).first());
    const name = dialog.getByLabel("Name", { exact: true });
    await name.waitFor();
    await s.said("The name starts");
    await s.hover(name, 0.8, { dx: 0.2 });
    await s.said("the id follows");
    await s.click(name);
    await s.press("Control+a");
    await s.type(NAME, { cps: 14 });
    if ((await dialog.getByLabel("Id", { exact: true }).inputValue()) !== COPY) throw new Error(`the id isn't ${COPY}`);
    await s.said("keeps this one private");
    await s.click(dialog.getByRole("combobox", { name: "Who else can open it" }));
    await s.click(ben.getByRole("option", { name: /^Only me/ }).first());
    await s.wait(0.4);
    await s.click(dialog.getByRole("button", { name: "Copy and open" }));
  });

  // ---- what it still needs ---------------------------------------------------------------
  await s.beat("ready", async () => {
    const notes = dialog.getByRole("listitem");
    await notes.first().waitFor();
    await s.said("Markets reads a secret");
    await s.hover(notes.filter({ hasText: "MARKET_DATA_KEY" }), 1.6, { dx: 0.3 });
    await s.said("schedules start paused");
    await s.hover(notes.filter({ hasText: "paused" }), 1.6, { dx: 0.3 });
    await s.click(dialog.getByRole("button", { name: "Open the copy" }));
  });

  // ---- the copy ------------------------------------------------------------------------------
  await s.beat("copy", async () => {
    await node(ben, "vol_alerts").waitFor();
    await s.wait(0.6);
    await s.hover(ben.getByRole("button", { name: /^Run stale/ }), 1);
    await s.said("The nodes");
    await s.hover(node(ben, "rolling_vol"), 0.6, { dx: 0.3 });
    await s.hover(top(ben, "Views"), 0.6);
    await s.hover(top(ben, "Docs"), 0.6);
    await s.said("every node is new");
    await s.hover(ben.getByText(/^\d+ new$/).first(), 1);
  });

  // ---- the secret --------------------------------------------------------------------------
  await s.beat("secret", async () => {
    await s.click(ben.getByRole("tab", { name: /^Settings/ }));
    const request = ben.getByText(`Set MARKET_DATA_KEY for this copy`).first();
    await request.waitFor();
    await s.hover(request, 1.4);
    await s.said("Ben sets");
    await s.click(ben.getByRole("button", { name: "Set it" }).first());
    const env = ben.getByRole("dialog");
    await s.click(env.getByLabel("Value", { exact: true }));
    await s.type(KEY, { cps: 14 });
    await s.click(env.getByRole("button", { name: "Add", exact: true }));
    await env.getByText("Secret, hidden").waitFor();
    await s.said("plain variable");
    // The name: the value's cell, cut short, raises a tooltip with the whole of it.
    await s.hover(env.getByText("MARKET_DATA_URL", { exact: true }).first(), 1.4, { dx: 0.4 });
    await s.click(env.getByRole("button", { name: "Done" }));
  });

  // ---- a schedule ---------------------------------------------------------------------------
  await s.beat("schedule", async () => {
    await s.click(button(ben, "Open schedule"));
    const row = (name) => ben.getByRole("row").filter({ has: ben.getByText(name, { exact: true }) });
    await row("prices").waitFor();
    await s.hover(row("prices").getByText("paused"), 0.8);
    await s.said("Ben resumes prices");
    await s.click(row("prices").getByRole("button", { name: "Resume" }));
    await row("prices").getByRole("button", { name: "Pause" }).waitFor();
    await s.said("The alerts can wait");
    await s.hover(row("vol_alerts").getByText("paused"), 0.8);
  });

  // ---- a change, and a run --------------------------------------------------------------------
  await s.beat("change", async () => {
    await s.click(top(ben, "Graph"));
    await s.click(node(ben, "vol_alerts"), { dx: 0.3, dy: 0.3 });
    await s.click(tab(ben, "Code"));
    await editor(ben).waitFor();
    const [line, col] = find(copyFile("nodes/vol_alerts.py"), "0.40");
    await s.said("lower the threshold");
    await s.selectCode([line, col], [line, col + 4], editor(ben));
    await s.type("0.30", { cps: 10 });
    await s.press("Escape"); // the editor's completions
    await s.said("and save");
    await s.shortcut("Control+s", 900);
    if (!fs.readFileSync(copyFile("nodes/vol_alerts.py"), "utf8").includes("THRESHOLD = 0.30")) throw new Error("the edit didn't land");
    await s.said("Run stale");
    await s.click(ben.getByRole("button", { name: /^Run stale/ }));
  });
  await s.beat("ran", async () => {
    await s.fast(3, async () => {
      await new Promise((r) => setTimeout(r, 1000));
      const p = await settle("ben", COPY);
      const bad = p.nodes.filter((n) => n.state !== "fresh");
      if (bad.length) throw new Error(`the copy's run left ${bad.map((n) => `${n.name} ${n.state}`).join(", ")}`);
      await node(ben, "vol_alerts").filter({ hasText: "fresh" }).waitFor();
    });
    await s.click(node(ben, "prices"), { dx: 0.3, dy: 0.3 });
    await s.click(tab(ben, "Runs"));
    const masked = ben.getByText(/with key \*\*\*/).first();
    await masked.waitFor();
    await s.hover(masked, 1.4, { dx: 0.6 });
    await s.said("vol alerts now finds");
    await s.click(node(ben, "vol_alerts"), { dx: 0.3, dy: 0.3 });
    await s.click(tab(ben, "Data"));
    await s.wait(1.4);
  });

  // ---- the original ------------------------------------------------------------------------------
  await ana.reload();
  await node(ana, "vol_alerts").waitFor();
  await s.show(ana);
  await s.beat("original", async () => {
    await s.click(node(ana, "vol_alerts"), { dx: 0.3, dy: 0.3 });
    await s.click(tab(ana, "Code"));
    await editor(ana).waitFor();
    await pointAtCode(ana, path.join(stage, "projects", "markets", "nodes", "vol_alerts.py"), "THRESHOLD = 0.40", 60);
    await s.said("its schedules running");
    await s.hover(ana.getByText(/^30 18 \* \* 1-5/).first(), 1);
    await s.said("none of Ben's runs");
    await s.click(tab(ana, "Runs"));
    if (await ana.getByText(/\bben\b/).count()) throw new Error("a run of Ben's shows in Ana's Markets");
    await s.wait(1.2);
  });

  const end = await s.card({ kicker: "exuvia docs", title: "Copying a project", url: `${DOCS}/#copying-a-project` });
  await s.show(end);
  await s.beat("outro");
}
