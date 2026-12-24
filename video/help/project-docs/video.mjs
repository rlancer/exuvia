/**
 * Project documents: the Docs tab, the README rendered, a [[node:…]] link
 * opening the node, the plan, writing a new document, the agent logging a
 * decision in the plan with edit_doc, that edit in the plan's history, and
 * the README at the top of the Notebook. Everything on screen is real:
 * `exuvia serve` on the markets example, and the built-in agent on exuvia's own
 * default Claude model. Its key comes from the recording's environment
 * (ANTHROPIC_API_KEY), never from the project's .env.
 *
 * `EXUVIA` names the command that runs exuvia (`uvx exuvia`, the release on
 * PyPI, by default); a take of an unreleased change runs the checkout:
 *   EXUVIA="uv run --project /path/to/exuvia exuvia" node help/tools/record.mjs project-docs
 */
import { execFileSync, spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const DOCS = "exuvia.run/docs/documents";
const APP = "http://127.0.0.1:7420/";
const EXUVIA = (process.env.EXUVIA ?? "uvx exuvia").split(" ").filter(Boolean);
const EXAMPLE = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../../examples/markets");
const PROMPT = "Log a decision in the plan: volatility is annualised with 252 trading days, the desk's convention.";

const README = `# Markets research

Daily prices, returns and volatility for a basket of tickers, with a board for the desk. Owned by the research team.

## Where to start

- Open [[view:vol_board|the volatility board]] for today's picture.
- The pipeline starts at [[node:prices]]; volatility is [[node:rolling_vol]].
- The working plan is [[doc:plan]].

Volatility is annualised: $\\sigma_{ann} = \\sigma_{daily}\\sqrt{252}$.
`;
const PLAN = `# The plan

## Phase 1: data
- [x] Daily closes in [[node:prices]]
- [x] Log returns in [[node:returns]]
- [ ] Data-gap tests on [[node:returns]]
- [ ] A factor model in [[node:risk_model]] (not built yet)

## Decisions
| When | What | Why |
|---|---|---|
| 2026-11-24 | 20-day window for realized vol | matches the desk's reports |
`;
const CAVEATS = `## Known gaps

- Prices are synthetic until the vendor feed lands in [[node:vendor_feed]].
- [[node:universe]] has no delisted tickers yet.
`;

export default async function film(s, { stage }) {
  const home = stage;
  const project = path.join(home, "markets");
  fs.cpSync(EXAMPLE, project, { recursive: true });
  fs.rmSync(path.join(project, ".exuvia"), { recursive: true, force: true });
  fs.writeFileSync(path.join(project, "README.md"), README);
  fs.mkdirSync(path.join(project, "docs"), { recursive: true });
  fs.writeFileSync(path.join(project, "docs", "plan.md"), PLAN);
  execFileSync(EXUVIA[0], [...EXUVIA.slice(1), "run", "markets"], { cwd: home, stdio: "ignore" });
  // The workbench is started off camera: this video is about the documents, not how it starts.
  const server = spawn(EXUVIA[0], [...EXUVIA.slice(1), "serve", "markets"], { cwd: home, stdio: "ignore" });
  s.children.push(server);

  const card = await s.card({ kicker: "Tutorial", title: "Project documents", url: DOCS, art: "graph" });
  const read = (file) => fs.readFileSync(path.join(project, file), "utf8");
  const app = await s.newPage(APP);
  await app.locator('.react-flow__node[data-id="prices"]').waitFor();

  await s.show(card);
  s.start();
  await s.beat("intro");

  const top = (name) => app.getByRole("tab", { name: new RegExp(`^${name}`) }).first();
  const list = () => app.getByRole("complementary", { name: "Documents" });
  // The open document's own tabs (Read, Edit, History), in the main area.
  const docTab = (name) => app.locator("section").getByText(name, { exact: true }).first();

  // ---- the Docs tab -----------------------------------------------------------
  await s.show(app);
  await s.beat("tab", async () => {
    await s.click(top("Docs"), { on: "Docs" });
    await app.getByRole("heading", { name: "Markets research" }).first().waitFor();
    await s.hover(app.getByRole("heading", { name: "Where to start" }).first(), 0.6, { dx: 0.2, on: "where to start" });
  });
  await s.beat("links", async () => {
    await s.click(app.getByRole("link", { name: "rolling_vol", exact: true }), { on: "Click rolling vol" });
    await app.locator('.react-flow__node[data-id="rolling_vol"]').waitFor();
    await s.wait(1.2);
  });
  await s.beat("board", async () => {
    await s.click(top("Docs"));
    await s.click(app.getByRole("link", { name: "the volatility board" }), { on: "One click" });
    await app.locator("iframe").first().waitFor();
    await s.wait(1.5);
  });
  await s.beat("plan", async () => {
    await s.click(top("Docs"));
    await s.click(list().getByText("The plan", { exact: true }), { on: "the plan" });
    await app.getByRole("heading", { name: "Decisions" }).waitFor();
    await s.hover(app.getByText("Data-gap tests on", { exact: false }).first(), 0.4, { on: "what isn't" });
    await s.hover(app.getByText("risk_model", { exact: true }).first(), 1.4, { on: "This node" });
  });

  // ---- write one ------------------------------------------------------------------
  await s.beat("new", async () => {
    await s.click(list().getByRole("button", { name: "New document" }), { on: "plus" });
    const dialog = app.getByRole("dialog");
    await s.click(dialog.getByRole("textbox").first());
    await s.type("caveats", { cps: 10 });
    await s.click(dialog.getByRole("button", { name: "Create" }));
    await app.locator(".cm-editor").first().waitFor();
  });
  const broken = app.getByText(/these links name nothing/);
  await s.beat("write", async () => {
    await s.click(app.locator(".cm-content").first(), { dx: 0.3, dy: 0.9 });
    await s.press("Control+End");
    await s.type(CAVEATS, { cps: 38 });
    await s.click(app.getByRole("button", { name: "Create", exact: true }));
    await broken.waitFor();
    await s.hover(broken, 1.5);
  });
  if (!fs.existsSync(path.join(project, "docs", "caveats.md"))) throw new Error("docs/caveats.md was not saved");
  await s.beat("read", async () => {
    await s.click(docTab("Read"));
    await s.wait(1);
  });

  // ---- the agent ----------------------------------------------------------------------
  await s.beat("ask", async () => {
    await s.click(list().getByText("The plan", { exact: true }), { on: "plans" });
    await app.getByRole("heading", { name: "Decisions" }).waitFor();
    // The agent's box: the last textbox on the page while the document is on Read (no editor open).
    await s.click(app.getByRole("textbox").last());
    await s.type(PROMPT, { cps: 26 });
    await s.press("Enter");
  });
  await s.beat("work", () =>
    s.fast(6, async () => {
      // The agent's Stop button comes with the request and goes with the answer.
      const stop = app.locator('button[aria-label="Stop"]');
      await stop.waitFor({ timeout: 20000 });
      await stop.waitFor({ state: "hidden", timeout: 300000 });
    }),
  );
  if (!/^\|.*252/m.test(read("docs/plan.md"))) throw new Error(`the agent logged no decision in the table:\n${read("docs/plan.md")}`);
  await s.beat("result", () => s.hover(app.locator("section").getByRole("cell").filter({ hasText: /252/ }).first(), 1.5, { on: "the decision" }));

  // ---- versions ---------------------------------------------------------------------
  await s.beat("history", async () => {
    await s.click(docTab("History"), { on: "Every save" });
    await app.getByText("agent", { exact: true }).first().waitFor();
    await s.hover(app.locator(".cm-editor").getByText(/252/).first(), 0.8, { on: "exactly what" });
    await s.click(app.getByText("load", { exact: true }).first(), { on: "go back" });
    await s.hover(app.getByRole("button", { name: /^Restore/ }).first(), 1);
  });

  // ---- the README first ------------------------------------------------------------------
  await s.beat("notebook", async () => {
    await s.click(top("Graph"));
    await s.click(app.getByText("Notebook", { exact: true }).first(), { on: "the notebook" });
    // It opens at the node that was selected last; the README is at its top.
    const readme = app.getByText("README.md", { exact: true }).first();
    await readme.waitFor();
    await s.said("read from top", { lead: 0.3 });
    await readme.evaluate((el) => {
      while (el && !(el.scrollTop > 0)) el = el.parentElement;
      el?.scrollTo({ top: 0, behavior: "smooth" });
    });
    await s.wait(1);
    await s.hover(readme, 1.5, { on: "the README comes" });
  });

  const end = await s.card({ kicker: "Build and ship data apps with AI", title: "What should people know?", url: "exuvia.run" });
  await s.show(end);
  await s.beat("outro");
}
