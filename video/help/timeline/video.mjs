/**
 * The timeline: a node that posts with exuvia.post, a replay of two weeks of
 * run dates that fills the timeline, a post's view as it was for its run, a
 * run by hand whose post stays off the timeline until asked for, the filters
 * and the canvas's mark, and the agent reading it. Everything on screen is
 * real: `exuvia serve` on a copy of the markets example, and the built-in
 * agent on OpenRouter.
 *
 * The copy differs from the example in what a replay needs: an `as_of` run
 * parameter that rolling_vol and sector_summary read, so each date has its
 * own outputs and its own board. The prices are a seeded random walk, so the
 * fortnight below posts the same four alerts on every take; a take that
 * finds another number stops with an error, rather than film a line that
 * isn't true.
 *
 * `EXUVIA` names the command that runs exuvia (`uvx exuvia`, the release on
 * PyPI, by default); a take of an unreleased change runs the checkout:
 *   EXUVIA="uv run --project /path/to/exuvia exuvia" node help/tools/record.mjs timeline
 */
import { execFileSync, spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const DOCS = "exuvia.lobster.mp/docs/timeline";
const APP = "http://127.0.0.1:7420/";
const EXUVIA = (process.env.EXUVIA ?? "uvx exuvia").split(" ").filter(Boolean);
const EXAMPLE = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../../examples/markets");
const MODEL = "anthropic/claude-sonnet-5.5";
const PROMPT = "What has this project reported lately?";
// A fixed fortnight of run dates, before any day this is recorded on: ten weekdays, two of them Fridays.
const FROM = "2026-11-16";
const TO = "2026-11-27";
const ALERTS = ["2026-11-25", "2026-11-24", "2026-11-23", "2026-11-20"]; // the days above 45%, newest first
const OLDEST = ALERTS.at(-1);
// The run date of every run outside the replay. The example's closes are seeded, a day's never changes, so
// with the date fixed the video shows the same numbers whenever it is recorded: on this day nothing is
// above 45% (the first run, off camera, posts nothing) and two tickers are above 40% (the run by hand posts).
const DAY = "2026-11-30";

const EXUVIA_JSON = `{
  "name": "markets",
  "timezone": "America/New_York",
  "params": {
    "as_of": {"type": "date", "default": "${DAY}", "description": "Run date"}
  },
  "stages": {
    "ingest": {"title": "Ingest", "description": "The tickers and their daily closes", "nodes": ["universe", "prices"]},
    "features": {"title": "Features", "description": "Returns and realized vol", "nodes": ["returns", "rolling_vol"]},
    "reports": {"title": "Reports", "nodes": ["sector_summary", "vol_alerts", "weekly_note"]}
  }
}
`;
const ROLLING_VOL_PY = `"""20-day annualized realized volatility per ticker, up to the run date."""
import exuvia


@exuvia.node(key=["date", "ticker"], params=["as_of"])
def rolling_vol(returns):
    import pandas as pd

    out = returns[returns.date <= pd.Timestamp(exuvia.param("as_of"))].sort_values("date").copy()
    out["vol_20d"] = out.groupby("ticker")["ret"].transform(lambda s: s.rolling(20).std() * 252**0.5)
    return out.dropna(subset=["vol_20d"])[["date", "ticker", "vol_20d"]].reset_index(drop=True)
`;
// Short lines: the inspector shows about 58 characters, and a wrapped line is hard to follow on video.
const VOL_ALERTS_PY = `"""Posts the tickers above the volatility threshold."""
import exuvia

THRESHOLD = 0.45


@exuvia.node(schedule="30 18 * * 1-5")
def vol_alerts(rolling_vol, universe, sector_summary):
    # all that the board reads: this runs after them
    day = rolling_vol.date.max()
    latest = rolling_vol[rolling_vol.date == day]
    high = latest[latest.vol_20d > THRESHOLD]
    if len(high):
        lines = "\\n".join(
            f"- \`{r.ticker}\`: {r.vol_20d:.1%}"
            for r in high.itertuples()
        )
        exuvia.post(
            f"**Volatility above {THRESHOLD:.0%}** on "
            f"{day.date()}:\\n\\n{lines}",
            view="vol_board",
        )
    return high
`;
const WEEKLY_NOTE_PY = `"""The week in a sentence, posted to the timeline each Friday."""
import exuvia


@exuvia.node(params=["as_of"], schedule="35 18 * * 5")
def weekly_note(sector_summary):
    import pandas as pd

    day = pd.Timestamp(exuvia.param("as_of"))
    top, calm = sector_summary.iloc[0], sector_summary.iloc[-1]
    if day.dayofweek == 4:  # a Friday
        exuvia.post(
            f"**Week ending {day.date()}.** {top.sector} was the most volatile sector, at {top.avg_vol:.0%} on "
            f"average, and {calm.sector} the calmest, at {calm.avg_vol:.0%}. The numbers are in [[node:sector_summary]]."
        )
    return sector_summary[["sector", "avg_vol"]]
`;

export default async function film(s, { stage }) {
  const home = stage;
  const project = path.join(home, "markets");
  fs.cpSync(EXAMPLE, project, { recursive: true });
  fs.rmSync(path.join(project, ".exuvia"), { recursive: true, force: true });
  const write = (file, text) => fs.writeFileSync(path.join(project, file), text);
  const read = (file) => fs.readFileSync(path.join(project, file), "utf8");
  write("exuvia.json", EXUVIA_JSON);
  write("nodes/rolling_vol.py", ROLLING_VOL_PY);
  write("nodes/vol_alerts.py", VOL_ALERTS_PY);
  write("nodes/weekly_note.py", WEEKLY_NOTE_PY);
  // sector_summary as of the run date too: its month of returns ends there.
  const summary = read("nodes/sector_summary.sql")
    .replace(/^-- key: sector\r?$/m, "$&\n-- params: as_of")
    .replace("where date >= (select max(date) from returns) - interval 30 day", "where date <= cast($as_of as date) and date >= cast($as_of as date) - interval 30 day");
  if (!summary.includes("$as_of") || !summary.includes("-- params: as_of")) throw new Error("examples/markets/nodes/sector_summary.sql has changed: the as_of edit found nothing to replace");
  write("nodes/sector_summary.sql", summary);
  fs.appendFileSync(path.join(project, ".env"), `OPENROUTER_API_KEY=sk-or-...\nEXUVIA_MODEL=${MODEL}\n`);
  const began = Date.now();
  execFileSync(EXUVIA[0], [...EXUVIA.slice(1), "run", "markets"], { cwd: home, stdio: "ignore" });
  // How much faster the replay is played, so that it takes about six seconds of video on any machine,
  // which is what its line leaves it: a replayed day runs four of the seven nodes this run just ran, there
  // are ten days, and with the workbench and the camera on the same machine they take twice as long.
  const replaySeconds = ((Date.now() - began) / 1000) * (4 / 7) * 10 * 2;
  const speed = Math.max(3, Math.min(120, Math.ceil(replaySeconds / 6)));
  console.log(`the replay plays at ${speed}x`);
  // The workbench is started off camera: this video is about the timeline, not how it starts.
  const server = spawn(EXUVIA[0], [...EXUVIA.slice(1), "serve", "markets"], { cwd: home, stdio: "ignore" });
  s.children.push(server);
  // And it is up before the video begins: on a slow machine it takes longer to start than the opening line.
  for (let i = 0; ; i++) {
    const up = await fetch(APP).then((r) => r.ok, () => false);
    if (up) break;
    if (i > 480) throw new Error(`no workbench at ${APP} after two minutes`);
    await new Promise((r) => setTimeout(r, 250));
  }

  const card = await s.card({ kicker: "exuvia tutorial", title: "The timeline", url: DOCS });
  // Where some text sits in a project file on disk, as [line, column] for the editor.
  const find = (file, text) => {
    const lines = read(file).split("\n");
    for (let i = 0; i < lines.length; i++) {
      const col = lines[i].indexOf(text);
      if (col >= 0) return [i + 1, col];
    }
    throw new Error(`"${text}" is not in ${file}`);
  };

  await s.show(card);
  s.start();
  const app = await s.newPage();
  const node = (name) => app.locator(`.react-flow__node[data-id="${name}"]`);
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
    await node("vol_alerts").waitFor();
    // The side panel folded to its rail, so the inspector has room for the code; it opens again for the agent.
    await app.getByRole("button", { name: "Collapse the side panel" }).click();
  });

  const top = (name) => app.getByRole("tab", { name: new RegExp(`^${name}`) }).first();
  const tab = (name) => app.getByRole("tablist", { name: /code, data, runs/ }).getByRole("tab", { name: new RegExp(`^${name}`) });
  const button = (name) => app.getByRole("button", { name, exact: true });
  const editor = () => app.locator(".cm-editor").first();
  const save = () => s.shortcut("Control+s", 900);
  const pointAtCode = async (file, text, dx = 0) => {
    const [line, col] = find(file, text);
    const at = await s.codeAt(line, col, editor());
    await s.move(at.x + dx, at.y);
  };
  const timeline = () => app.getByRole("region", { name: "Timeline", exact: true });
  const posts = () => timeline().getByRole("article");
  const filters = () => app.getByRole("complementary", { name: "Filter the timeline" });
  // Scrolls the timeline with the wheel until `locator` is near its top, the pointer in the margin beside the posts
  // (over a view, the wheel would scroll the view's own frame).
  const wheelTo = async (locator, margin = 110) => {
    const area = await timeline().boundingBox();
    await s.move(area.x + 28, area.y + area.height * 0.55);
    const dy = (await locator.boundingBox()).y - area.y - margin;
    const steps = Math.max(1, Math.round(Math.abs(dy) / 50));
    for (let i = 0; i < steps; i++) {
      await app.mouse.wheel(0, dy / steps);
      await s.pause(22);
    }
    await s.pause(350);
  };

  // ---- a node that posts --------------------------------------------------------
  await s.show(app);
  await s.beat("node", async () => {
    await s.click(node("vol_alerts"), { dx: 0.3, dy: 0.3 });
    await s.click(tab("Code"));
    await editor().waitFor();
    await s.said("on a schedule");
    await pointAtCode("nodes/vol_alerts.py", "schedule=", 50);
    await s.said("above the threshold");
    await pointAtCode("nodes/vol_alerts.py", "THRESHOLD = 0.45", 60);
    await s.said("exuvia dot post");
    await pointAtCode("nodes/vol_alerts.py", "exuvia.post(", 40);
    await s.said("names a view");
    await pointAtCode("nodes/vol_alerts.py", 'view="vol_board"', 50);
    await s.said("behind an if");
    await pointAtCode("nodes/vol_alerts.py", "if len(high)", 40);
  });

  // ---- runs that post: a replay of two weeks ---------------------------------------
  const parameters = () => app.getByRole("button", { name: /^Parameters/ });
  await s.beat("replay", async () => {
    // A little ahead of the words: the dialog and its two dates take longer than the rest of the line.
    await s.said("To get two weeks");
    await s.click(parameters());
    await s.click(app.getByRole("button", { name: "Replay…" }));
    const dialog = app.getByRole("dialog");
    const dates = dialog.getByPlaceholder("Select a date");
    for (const [i, day] of [FROM, TO].entries()) {
      await s.click(dates.nth(i));
      await s.press("Control+a");
      await s.type(day, { cps: 16 });
      await s.press("Tab");
    }
    await s.wait(0.6);
    await s.click(dialog.getByRole("button", { name: "Replay", exact: true }));
    await dialog.waitFor({ state: "hidden" });
  });
  await s.beat("replaying", async () => {
    // The replay's progress is under Parameters.
    if (!(await app.getByText(/Replay(ing|ed) as_of/).isVisible())) await s.click(parameters());
    await app.getByText(/Replay(ing|ed) as_of/).waitFor();
    await s.fast(speed, () => app.getByText("Replayed as_of").waitFor({ timeout: 900000 }));
    await s.wait(0.6);
    await s.press("Escape");
    await s.said("the Timeline tab counts");
    await s.hover(top("Timeline"), 1.2, { dx: 0.8 });
  });

  // ---- the Timeline tab ------------------------------------------------------------------
  await s.beat("timeline", async () => {
    await s.click(top("Timeline"), { dx: 0.3 });
    await posts().first().waitFor();
    await app.locator("iframe").first().waitFor();
    const alerts = await posts().filter({ hasText: "Volatility above" }).count();
    const notes = await posts().filter({ hasText: "Week ending" }).count();
    if (alerts !== ALERTS.length || notes !== 2) throw new Error(`the replay left ${alerts} alerts and ${notes} weekly notes, not ${ALERTS.length} and 2`);
    await s.said("Each post names");
    const alert = posts().filter({ hasText: ALERTS[0] }).first();
    await s.hover(alert.getByText(/replay/).first(), 1.6, { dx: 0.6 });
    await s.said("Under the text");
    await s.hover(alert.getByText("as of this run").first(), 1.2);
  });
  const oldest = () => posts().filter({ hasText: `Volatility above 45% on ${OLDEST}` }).first();
  await s.beat("pinned", async () => {
    await s.said("the others open on Show");
    await wheelTo(oldest());
    await s.click(oldest().getByRole("button", { name: "Show", exact: true }));
    await oldest().locator("iframe").waitFor();
    await s.said("This is the board");
    await wheelTo(oldest(), 70);
    await s.hover(oldest().getByText("as of this run").first(), 1.5, { dx: 3 });
    await s.said("Current version");
    await s.click(oldest().getByRole("button", { name: "Current version" }));
    await app.locator("iframe").first().waitFor();
    await s.wait(1.2);
  });

  // ---- trying a node out ---------------------------------------------------------------------
  await s.beat("tryout", async () => {
    await s.click(top("Graph"));
    await s.click(node("vol_alerts"), { dx: 0.3, dy: 0.3 });
    await s.click(tab("Code"));
    await editor().waitFor();
    const [line, col] = find("nodes/vol_alerts.py", "0.45");
    await s.said("Lower the threshold");
    await s.selectCode([line, col], [line, col + 4], editor());
    await s.type("0.40", { cps: 10 });
    await s.press("Escape"); // the editor's completions
    await s.said("save");
    await save();
    if (!read("nodes/vol_alerts.py").includes("THRESHOLD = 0.40")) throw new Error("the edit didn't land: no THRESHOLD = 0.40 in nodes/vol_alerts.py");
    await s.said("run it by hand");
    await s.click(button("Run"));
  });
  await s.beat("hidden", async () => {
    await s.click(tab("Runs"));
    const posted = app.getByText(/^Posted .*by hand/).first();
    await posted.waitFor({ timeout: 120000 });
    await s.hover(posted, 1.2, { dx: 0.3 });
    await s.said("left off the timeline");
    await s.click(top("Timeline"), { dx: 0.3 });
    await posts().first().waitFor();
    if (await posts().filter({ hasText: "by hand" }).count()) throw new Error("the post of the run by hand shows on the timeline without being asked for");
    await s.said("Tick Runs started");
    await s.click(filters().getByText("Runs started by someone too", { exact: true }));
    const mine = posts().filter({ hasText: "by hand" }).first();
    await mine.waitFor();
    await s.said("marked by hand");
    await s.hover(mine.getByText(/by hand/).first(), 1.5, { dx: 0.4 });
  });

  // ---- filters, and the canvas's mark ------------------------------------------------------------
  await s.beat("filters", async () => {
    await s.click(filters().getByText("weekly_note", { exact: true }));
    await s.wait(0.9);
    await s.said("or by stage");
    await s.click(filters().getByText("Reports", { exact: true }));
    await s.said("on the canvas");
    await s.click(top("Graph"));
    const mark = button("vol_alerts's posts on the timeline");
    await s.hover(mark, 1);
    await s.said("Click it");
    await s.click(mark);
    await posts().first().waitFor();
    await s.wait(0.8);
  });

  // ---- the agent ---------------------------------------------------------------------------------
  await s.beat("agent", async () => {
    await s.click(app.getByRole("group", { name: "Side panel" }).getByRole("button", { name: "Agent" }));
    // The agent's box: the last textbox on the page, the timeline having none of its own.
    await s.click(app.getByRole("textbox").last());
    await s.type(PROMPT, { cps: 24 });
    await s.press("Enter");
  });
  await s.beat("answer", async () => {
    await app.getByRole("button", { name: /^Stop/ }).waitFor({ timeout: 30000 }).catch(() => {});
    await s.fast(3, () => app.getByRole("button", { name: /^Stop/ }).waitFor({ state: "hidden", timeout: 300000 }));
    if (!(await app.getByText("read_timeline").count())) console.warn("the agent's turn shows no read_timeline call");
    await s.wait(1.5);
  });

  const end = await s.card({ kicker: "exuvia docs", title: "Timeline", url: DOCS });
  await s.show(end);
  await s.beat("outro");
}
