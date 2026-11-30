/**
 * Project documents: the Docs tab, the README rendered, a [[node:…]] link
 * opening the node, the plan, writing a new document, the agent logging a
 * decision in the plan with edit_doc, that edit in the plan's history, and
 * the README at the top of the Notebook. Everything on screen is real: `exuvia serve` on the
 * markets example, and the built-in agent on OpenRouter.
 *
 * `EXUVIA` names the command that runs exuvia (`uvx exuvia`, the release on
 * PyPI, by default); a take of an unreleased change runs the checkout:
 *   EXUVIA="uv run --project /path/to/exuvia exuvia" node help/tools/record.mjs project-docs
 */
import { execFileSync, spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const DOCS = "exuvia.lobster.mp/docs/documents";
const APP = "http://127.0.0.1:7420/";
const EXUVIA = (process.env.EXUVIA ?? "uvx exuvia").split(" ").filter(Boolean);
const EXAMPLE = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../../examples/markets");
const MODEL = "anthropic/claude-sonnet-5.5";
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
  fs.appendFileSync(path.join(project, ".env"), `OPENROUTER_API_KEY=sk-or-...\nEXUVIA_MODEL=${MODEL}\n`);
  execFileSync(EXUVIA[0], [...EXUVIA.slice(1), "run", "markets"], { cwd: home, stdio: "ignore" });
  // The workbench is started off camera: this video is about the documents, not how it starts.
  const server = spawn(EXUVIA[0], [...EXUVIA.slice(1), "serve", "markets"], { cwd: home, stdio: "ignore" });
  s.children.push(server);

  const card = await s.card({ kicker: "exuvia tutorial", title: "Project documents", url: DOCS });
  const read = (file) => fs.readFileSync(path.join(project, file), "utf8");

  await s.show(card);
  s.start();
  const app = await s.newPage();
  await s.beat("intro", async () => {
    for (let i = 0; ; i++) {
      try {
        await app.goto(APP);
        break;
      } catch (error) {
        if (i > 120) throw error;
        await new Promise((r) => setTimeout(r, 250));
      }
    }
    await app.locator('.react-flow__node[data-id="prices"]').waitFor();
  });

  const top = (name) => app.getByRole("tab", { name: new RegExp(`^${name}`) }).first();
  const list = () => app.getByRole("complementary", { name: "Documents" });
  // The open document's own tabs (Read, Edit, History), in the main area.
  const docTab = (name) => app.locator("section").getByText(name, { exact: true }).first();

  // ---- the Docs tab -----------------------------------------------------------
  await s.show(app);
  await s.beat("tab", async () => {
    await s.click(top("Docs"));
    await app.getByRole("heading", { name: "Markets research" }).first().waitFor();
    await s.said("rendered");
    await s.hover(app.getByText("Volatility is annualised", { exact: false }).first(), 1.2, { dx: 0.9 });
  });
  await s.beat("links", async () => {
    await s.hover(app.getByRole("link", { name: "the volatility board" }), 0.8);
    await s.said("Click rolling vol");
    await s.click(app.getByRole("link", { name: "rolling_vol", exact: true }));
    await app.locator('.react-flow__node[data-id="rolling_vol"]').waitFor();
    await s.wait(1.2);
  });
  await s.beat("plan", async () => {
    await s.click(top("Docs"));
    await s.click(list().getByText("The plan", { exact: true }));
    await app.getByRole("heading", { name: "Decisions" }).waitFor();
    await s.said("Task lists");
    await s.hover(app.getByText("Data-gap tests on", { exact: false }).first(), 0.8);
    await s.said("a link to a node");
    await s.hover(app.getByText("risk_model", { exact: true }).first(), 1.4);
  });

  // ---- write one ------------------------------------------------------------------
  await s.beat("new", async () => {
    await s.click(list().getByRole("button", { name: "New document" }));
    const dialog = app.getByRole("dialog");
    await s.click(dialog.getByRole("textbox").first());
    await s.type("caveats", { cps: 10 });
    await s.wait(0.5);
    await s.click(dialog.getByRole("button", { name: "Create" }));
    await app.locator(".cm-editor").first().waitFor();
  });
  await s.beat("write", async () => {
    const content = app.locator(".cm-content").first();
    await s.click(content, { dx: 0.3, dy: 0.9 });
    await s.press("Control+End");
    await s.type(CAVEATS, { cps: 40 });
    await s.said("press Create");
    await s.click(app.getByRole("button", { name: "Create", exact: true }));
    await app.getByText(/Saved, but these links name nothing/).waitFor();
    await s.hover(app.getByText(/Saved, but these links name nothing/), 1);
  });
  if (!fs.existsSync(path.join(project, "docs", "caveats.md"))) throw new Error("docs/caveats.md was not saved");
  await s.beat("read", async () => {
    await s.click(docTab("Read"));
    await s.wait(0.6);
    await s.hover(app.getByText("vendor_feed", { exact: true }).first(), 1.2);
  });

  // ---- the agent ----------------------------------------------------------------------
  // The agent's box: the last textbox on the page while the document is on Read (no editor open).
  const agentBox = app.getByRole("textbox").last();
  await s.beat("ask", async () => {
    await s.click(list().getByText("The plan", { exact: true }));
    await app.getByRole("heading", { name: "Decisions" }).waitFor();
    await s.click(agentBox);
    await s.type(PROMPT, { cps: 26 });
    await s.press("Enter");
  });
  await s.beat("agentwork", async () => {
    await app.getByRole("button", { name: /^Stop/ }).waitFor({ timeout: 30000 }).catch(() => {});
    await s.fast(3, () => app.getByRole("button", { name: /^Stop/ }).waitFor({ state: "hidden", timeout: 300000 }));
    await s.wait(0.6);
  });
  if (!read("docs/plan.md").includes("252")) throw new Error(`the agent didn't log the decision:\n${read("docs/plan.md")}`);
  await s.beat("result", async () => {
    await app.getByText("252", { exact: false }).first().waitFor();
    await s.hover(app.locator("section").getByText(/252/).first(), 1.5);
  });

  // ---- versions ---------------------------------------------------------------------
  await s.beat("history", async () => {
    await s.click(docTab("History"));
    await app.getByText("agent", { exact: true }).first().waitFor();
    await s.wait(0.6);
    await s.hover(app.locator(".cm-editor").getByText(/252/).first(), 1.2);
    await s.said("restore either");
    await s.click(app.getByText("load", { exact: true }).first());
    await s.hover(app.getByRole("button", { name: /^Restore/ }).first(), 1);
  });

  // ---- the README first ------------------------------------------------------------------
  await s.beat("notebook", async () => {
    await s.click(top("Graph"));
    await s.click(app.getByText("Notebook", { exact: true }).first());
    await app.getByText("README.md", { exact: true }).first().waitFor();
    await s.wait(0.8);
    await s.said("first stage");
    await s.hover(app.getByRole("heading", { name: "Ingest" }).first(), 1);
  });

  const end = await s.card({ kicker: "exuvia docs", title: "Documents", url: DOCS });
  await s.show(end);
  await s.beat("outro");
}
