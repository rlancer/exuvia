/**
 * Schedules and backfills: a cron schedule on a node, a partitioned node that
 * adds the days it doesn't have yet, a node that reads the `as_of` run
 * parameter, and a replay of a range of dates over the HTTP API. Everything
 * on screen is real: `uvx exuvia` in bash (help/tools/terminal.py), and the
 * backfill is `POST /api/backfill`, which has no button in the workbench yet
 * (rlancer/exuvia#271).
 *
 * The partitioned node doesn't read `as_of`: a backfill over `as_of` skips a
 * partitioned node (rlancer/exuvia#272), so the two ideas are shown on two
 * nodes, as the docs show them.
 */
import { execFileSync } from "node:child_process";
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
const FX_PY = `"""Closing exchange rates against the dollar, one row per currency per business day."""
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

  const card = await s.card({ kicker: "exuvia tutorial", title: "Schedules and backfills", url: DOCS });
  const shell = await s.terminal({ port: 7431, home, title: "~ — exuvia serve" });
  const shell2 = await s.terminal({ port: 7432, home, title: "~" });

  const find = (file, text) => {
    const lines = fs.readFileSync(path.join(project, file), "utf8").split("\n");
    for (let i = 0; i < lines.length; i++) {
      const col = lines[i].indexOf(text);
      if (col >= 0) return [i + 1, col];
    }
    throw new Error(`"${text}" is not in ${file}`);
  };

  await s.show(card);
  s.start();
  await s.beat("intro");

  // ---- the project ----------------------------------------------------------
  await s.show(shell.page);
  await s.beat("project", async () => {
    await shell.run("cat rates/exuvia.json");
  });
  let app;
  await s.beat("serve", async () => {
    await shell.run("uvx exuvia serve rates", { until: /http:\/\/127\.0\.0\.1:7420/ });
    app = await s.newPage();
    // The address is printed a moment before the server takes connections.
    for (let i = 0; ; i++) {
      try {
        await app.goto(APP);
        break;
      } catch (error) {
        if (i > 40) throw error;
        await new Promise((r) => setTimeout(r, 250));
      }
    }
    await app.locator('.react-flow__node[data-id="moves"]').waitFor();
    await s.show(app);
    await s.said("fx,");
    await s.hover(app.locator('.react-flow__node[data-id="fx"]'), 0.8, { dx: 0.5, dy: 0.3 });
    await s.said("and moves");
    await s.hover(app.locator('.react-flow__node[data-id="moves"]'), 0.8, { dx: 0.5, dy: 0.3 });
  });

  const node = (name) => app.locator(`.react-flow__node[data-id="${name}"]`);
  const tab = (name) => app.getByRole("tablist", { name: /code, data, runs/ }).getByRole("tab", { name: new RegExp(`^${name}`) });
  const button = (name) => app.getByRole("button", { name, exact: true });
  const editor = () => app.locator(".cm-editor").first();
  const pointAtCode = async (file, text, dx = 0) => {
    const [line, col] = find(file, text);
    const at = await s.codeAt(line, col, editor());
    await s.move(at.x + dx, at.y);
  };

  // ---- a schedule --------------------------------------------------------------
  await s.beat("cron", async () => {
    await s.click(node("fx"), { dx: 0.3 });
    await editor().waitFor();
    await s.said("a cron expression");
    await pointAtCode("nodes/fx.py", "schedule=", 40);
    await s.said("The inspector");
    await s.hover(app.getByText(/next in/).first(), 1);
    await s.said("Pause");
    await s.hover(button("Pause"), 1);
  });
  await s.beat("schedulepage", async () => {
    await s.click(app.getByRole("tab", { name: "Settings" }));
    await s.click(app.getByRole("button", { name: /Open schedule/ }));
    await s.said("the nodes a new output");
    await s.hover(app.getByText("Then runs", { exact: true }), 0.8, { dy: 3 });
    await s.said("the fires");
    await s.hover(app.getByText("Coming up", { exact: true }), 0.8, { dy: 3 });
  });

  // ---- a partitioned node -----------------------------------------------------------
  await s.beat("partitioned", async () => {
    await s.click(app.getByRole("button", { name: /^Close/ }).first());
    await s.click(app.getByRole("tab", { name: /^Graph/ }));
    await s.click(node("fx"), { dx: 0.3 });
    await s.click(tab("Code"));
    await pointAtCode("nodes/fx.py", 'partition_by="date"', 30);
    await s.said("asks exuvia");
    await pointAtCode("nodes/fx.py", "exuvia.partitions()", 60);
    await s.said("only the days");
    await pointAtCode("nodes/fx.py", "days[days >", 60);
  });
  await s.beat("firstrun", async () => {
    await s.click(button("Run"));
    await node("fx").filter({ hasText: "fresh" }).waitFor({ timeout: 60000 });
    await s.click(tab("Runs"));
    await s.wait(0.6);
    await s.click(app.getByRole("tabpanel").getByText(/success/).first());
    await app.getByText(/fetching \d+ days/).first().waitFor({ timeout: 10000 }).catch(() => console.warn("no fetching line seen"));
    await s.said("That first run");
    await s.click(tab("Data"));
  });
  await s.beat("again", async () => {
    await s.click(button("Run"));
    await s.wait(1.5);
    await s.click(tab("Runs"));
    await s.wait(0.6);
    await s.click(app.getByRole("tabpanel").getByText(/success|cached/).first());
    await app.getByText("up to date").first().waitFor({ timeout: 15000 }).catch(() => console.warn("no up-to-date line seen"));
  });

  // ---- run parameters --------------------------------------------------------------------
  await s.beat("params", async () => {
    await s.click(node("moves"), { dx: 0.3 });
    await s.click(tab("Code"));
    await editor().waitFor();
    await pointAtCode("nodes/moves.sql", "params: as_of", 60);
    await s.said("dollar as of");
    await pointAtCode("nodes/moves.sql", "$as_of", 20);
  });
  await s.show(shell2.page);
  await s.beat("runparam", async () => {
    await shell2.run(`uvx exuvia run rates moves --param as_of=${DAY}`);
  });
  await s.beat("perday", async () => {
    await shell2.run(`uvx exuvia run rates moves --param as_of=${DAY}`);
  });

  // ---- a replay ------------------------------------------------------------------------------
  await s.show(app);
  const parameters = () => app.getByRole("button", { name: /^Parameters/ });
  await s.beat("backfill", async () => {
    await s.said("open Parameters");
    await s.click(parameters());
    await s.click(app.getByRole("button", { name: "Replay…" }));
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
    await s.fast(3, () => app.getByText("Replayed as_of").waitFor({ timeout: 300000 }));
    await s.wait(0.8);
    await s.press("Escape");
  });

  // ---- every run in one table ----------------------------------------------------------------
  await s.beat("series", async () => {
    await s.press("Escape");
    await s.click(app.locator(".react-flow__pane"), { dx: 0.8, dy: 0.9 });
    await s.click(app.locator(".cm-editor").first(), { dx: 0.6, dy: 0.3 });
    await s.shortcut("Control+a", 200);
    await s.type("select _as_of, currency, change", { cps: 18 });
    await s.pause(200);
    if (await app.locator(".cm-tooltip-autocomplete").isVisible()) await s.press("Escape", 150);
    await s.press("Enter");
    await s.type("from moves__runs order by currency, _as_of", { cps: 18 });
    await s.pause(200);
    if (await app.locator(".cm-tooltip-autocomplete").isVisible()) await s.press("Escape", 150);
    await s.shortcut("Control+Enter", 600);
  });
  await s.beat("slot", async () => {
    await s.hover(app.getByText(FROM, { exact: true }).first(), 1.5);
  });

  const end = await s.card({ kicker: "exuvia docs", title: "Run parameters and replays", url: DOCS });
  await s.show(end);
  await s.beat("outro");
}
