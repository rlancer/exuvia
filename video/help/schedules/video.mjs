/**
 * Schedules and backfills: a cron schedule on a node, a partitioned node that
 * adds the days it doesn't have yet, a node that reads the `as_of` run
 * parameter, and a replay of a range of dates from the workbench. Everything
 * on screen is real except the exchange rates, which are made up, and both the
 * node and the narration say so: `uvx exuvia serve` runs off camera.
 *
 * The partitioned node doesn't read `as_of`, so the two ideas are shown on two
 * nodes, as the docs show them.
 */
import { execFileSync, spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const DOCS = "exuvia.run/docs/run-parameters";
const APP = "http://127.0.0.1:7420/";
// A fixed fortnight: well after fx's START and before any day this is recorded on.
const DAY = "2026-11-20";
const FROM = "2026-11-09";

const EXUVIA_JSON = `{
  "name": "rates",
  "timezone": "America/New_York",
  "params": {
    "as_of": {"type": "date", "default": "today", "description": "Run date"}
  }
}
`;
const FX_PY = `"""Exchange rates against the dollar, one a day (made up)."""
import exuvia

START = "2026-10-01"


@exuvia.node(partition_by="date", schedule="0 17 * * 1-5")
def fx():
    import numpy as np
    import pandas as pd

    have = exuvia.partitions()  # the dates already stored, oldest first
    days = pd.bdate_range(START, pd.Timestamp.today().normalize())
    if have:
        days = days[days > pd.Timestamp(have[-1])]
    if days.empty:
        print("up to date")
        return None
    print(f"fetching {len(days)} days")
    rows = []
    for currency, base in {"EUR": 0.92, "GBP": 0.79, "JPY": 151.0}.items():
        for day in days:
            rng = np.random.default_rng([int(base * 100), day.toordinal()])  # the same day, the same rate
            rows.append({"date": day.date(), "currency": currency, "rate": round(base * (1 + rng.normal(0, 0.004)), 4)})
    return pd.DataFrame(rows)
`;
const MOVES_SQL = `-- How far each rate moved on the run date, against the business day before.
-- params: as_of
select currency, date, rate,
       round(rate / lag(rate) over (partition by currency order by date) - 1, 5) as change
from fx
qualify date = cast($as_of as date)
order by currency
`;

export default async function film(s, { stage }) {
  const home = stage;
  const project = path.join(home, "rates");
  execFileSync("uvx", ["exuvia", "init", "rates"], { cwd: home, stdio: "ignore" });
  fs.rmSync(path.join(project, "nodes", "hello.py"));
  fs.writeFileSync(path.join(project, "exuvia.json"), EXUVIA_JSON);
  fs.writeFileSync(path.join(project, "nodes", "fx.py"), FX_PY);
  fs.writeFileSync(path.join(project, "nodes", "moves.sql"), MOVES_SQL);

  const card = await s.card({ kicker: "Tutorial", title: "Schedules and backfills", url: DOCS, art: "earth" });
  const serve = spawn("uvx", ["exuvia", "serve", "rates", "--port", "7420"], { cwd: home, stdio: "ignore", detached: true });
  try {
    await take(s, { project, card });
  } finally {
    process.kill(-serve.pid, "SIGINT");
  }
}

async function take(s, { project, card }) {
  const find = (file, text) => {
    const lines = fs.readFileSync(path.join(project, file), "utf8").split("\n");
    for (let i = 0; i < lines.length; i++) {
      const col = lines[i].indexOf(text);
      if (col >= 0) return [i + 1, col];
    }
    throw new Error(`"${text}" is not in ${file}`);
  };
  const app = await s.newPage(APP);
  const node = (name) => app.locator(`.react-flow__node[data-id="${name}"]`);
  const tab = (name) => app.getByRole("tablist", { name: /code, data, runs/ }).getByRole("tab", { name: new RegExp(`^${name}`) });
  const button = (name) => app.getByRole("button", { name, exact: true });
  const editor = () => app.locator(".cm-editor").first();
  const pointAtCode = async (file, text, dx, on) => {
    const [line, col] = find(file, text);
    const at = await s.codeAt(line, col, editor());
    await s.move(at.x + dx, at.y, { on });
  };
  await node("moves").waitFor();
  await app.getByRole("button", { name: "Collapse the side panel" }).click(); // the agent's: the code gets its room

  await s.show(card);
  s.start();
  await s.beat("intro");

  // ---- a schedule --------------------------------------------------------------
  await s.show(app);
  await s.beat("cron", async () => {
    await s.click(node("fx"), { dx: 0.3, on: "This node" });
    await editor().waitFor();
    await pointAtCode("nodes/fx.py", "schedule=", 40, "the schedule is real");
  });
  await s.beat("next", async () => {
    await s.hover(app.getByText(/next in/).first(), 1, { on: "Up here" });
    await s.hover(button("Pause"), 1, { on: "Pause" });
  });
  await s.beat("page", async () => {
    await s.click(app.getByRole("group", { name: "Side panel" }).getByRole("button", { name: "Settings" }));
    await s.click(app.getByRole("button", { name: /Open schedule/ }), { on: "a page" });
    await s.hover(app.getByText("Coming up", { exact: true }), 1, { dy: 3, on: "everything" });
  });

  // ---- a partitioned node -----------------------------------------------------------
  await app.getByRole("button", { name: /^Close/ }).first().click();
  await app.getByRole("button", { name: "Collapse the side panel" }).click();
  await s.beat("partitioned", async () => {
    await s.click(app.getByRole("tab", { name: /^Graph/ }));
    await s.click(node("fx"), { dx: 0.3 });
    await s.click(tab("Code"));
    await pointAtCode("nodes/fx.py", "exuvia.partitions()", 60, "asks which");
    await pointAtCode("nodes/fx.py", "days[days >", 60, "gets only");
  });
  const logged = async (text) => {
    await s.click(tab("Runs"));
    await s.click(app.getByRole("tabpanel").getByText(/success|cached/).first());
    const log = app.getByRole("tabpanel").getByText(text).first(); // the whole log, which starts with that line
    await log.waitFor({ timeout: 15000 });
    await s.hover(log, 1, { dx: 0.2, dy: 0.15 });
  };
  await s.beat("first", async () => {
    await s.click(button("Run"));
    await node("fx").filter({ hasText: "fresh" }).waitFor({ timeout: 60000 });
    await logged(/fetching \d+ days/);
  });
  await s.beat("again", async () => {
    await s.click(button("Run"), { on: "Run it again" });
    await s.wait(1.5);
    await logged("up to date");
  });

  // ---- a run parameter ------------------------------------------------------------------
  await s.beat("params", async () => {
    await s.click(node("moves"), { dx: 0.3, on: "The second" });
    await s.click(tab("Code"));
    await editor().waitFor();
    await pointAtCode("nodes/moves.sql", "params: as_of", 60, "The day is");
    await pointAtCode("nodes/moves.sql", "$as_of", 20, "called as of");
  });

  // ---- a replay ------------------------------------------------------------------------------
  const parameters = () => app.getByRole("button", { name: /^Parameters/ });
  await s.beat("replay", async () => {
    await s.click(parameters(), { on: "Open Parameters" });
    await s.click(app.getByRole("button", { name: "Replay…" }), { on: "choose Replay" });
    const dialog = app.getByRole("dialog");
    const dates = dialog.getByPlaceholder("Select a date");
    for (const [i, day] of [FROM, DAY].entries()) {
      await s.click(dates.nth(i));
      await s.press("Control+a");
      await s.type(day, { cps: 16 });
      await s.press("Tab");
    }
    await s.wait(0.5);
    await s.click(dialog.getByRole("button", { name: "Replay", exact: true }));
    await dialog.waitFor({ state: "hidden" });
  });
  await s.beat("progress", async () => {
    if (!(await app.getByText(/Replay(ing|ed) as_of/).isVisible())) await s.click(parameters());
    await app.getByText(/Replay(ing|ed) as_of/).waitFor();
    await s.fast(4, () => app.getByText("Replayed as_of").waitFor({ timeout: 300000 }));
    await s.wait(1.2);
  });

  // ---- every run in one table ----------------------------------------------------------------
  await s.beat("series", async () => {
    await s.press("Escape");
    await s.press("Escape");
    await s.click(app.locator(".react-flow__pane"), { dx: 0.8, dy: 0.9 });
    await s.click(app.locator(".cm-editor").first(), { dx: 0.6, dy: 0.3 });
    await s.shortcut("Control+a", 200);
    for (const [i, line] of ["select _as_of, currency, change", "from moves__runs order by currency, _as_of"].entries()) {
      if (i) await s.press("Enter");
      await s.type(line, { cps: 26 });
      await s.pause(200);
      if (await app.locator(".cm-tooltip-autocomplete").isVisible()) await s.press("Escape", 150);
    }
    await s.shortcut("Control+Enter", 600);
    await app.getByText(FROM, { exact: true }).first().waitFor({ timeout: 15000 });
    await s.hover(app.getByText(FROM, { exact: true }).first(), 1.5);
  });

  const end = await s.card({ kicker: "Build and ship data apps with AI", title: "What should be ready tomorrow?", url: "exuvia.run" });
  await s.show(end);
  await s.beat("outro");
}
