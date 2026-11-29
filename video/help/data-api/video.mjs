/**
 * Read your data from your own apps: on the hub "Deploy a hub" ends with, Ana
 * makes a data API key for two projects, and a terminal reads their outputs
 * with it: the listing and a query across both projects with curl, an Arrow
 * query from a Python script run with uv, the ETag and a 304, and an output
 * fetched by its hash. The admin page then counts the key's requests.
 *
 * Everything on screen is real; the projects are made through the hub's own
 * API as Ana before the camera starts (needs a running Docker daemon). The
 * data API is reached through the sign-in proxy, which lets /api/data/
 * through: exuvia checks the key itself.
 */
import { HUB, api, settle, signIn, startHub } from "../deploy-hub/hub.mjs";

const DOCS = "exuvia.lobster.mp/docs/hub";

const ORDERS = `import exuvia
import pandas as pd


@exuvia.node()
def orders():
    """Every order this quarter."""
    return pd.DataFrame({
        "region": ["East", "West", "East", "North", "West", "South"],
        "amount": [120.0, 80.0, 45.5, 60.0, 99.0, 30.0],
    })
`;
const BY_REGION = `-- Revenue by region, largest first.
select region, sum(amount) as revenue
from orders
group by region
order by revenue desc
`;
const REGIONS = `import exuvia
import pandas as pd


@exuvia.node()
def regions():
    """Who manages each sales region."""
    return pd.DataFrame({
        "region": ["East", "West", "North", "South"],
        "manager": ["Priya", "Tomás", "Ingrid", "Kwame"],
    })
`;
const REPORT = `# /// script
# dependencies = ["requests", "pyarrow"]
# ///
import os

import pyarrow as pa
import requests

answer = requests.post(
    "http://localhost:4180/api/data/query",
    headers={
        "Authorization": f"Bearer {os.environ['EXUVIA_KEY']}",
        "Accept": "application/vnd.apache.arrow.stream",
    },
    json={"sql": 'select * from "revenue".orders'},
)
answer.raise_for_status()
table = pa.ipc.open_stream(answer.content).read_all()
print(table)
`;
const heredoc = (file, body) => `cat > ${file} <<'EOF'\n${body}EOF\n`;

export default async function film(s, { stage }) {
  startHub(stage);
  const home = stage;

  const anaWindow = await s.window();
  const ana = await s.newPage(undefined, { context: anaWindow });
  await signIn(ana, "ana");
  await api(ana, "POST", "/api/projects", { id: "revenue", name: "Revenue" });
  await api(ana, "POST", "/p/revenue/api/nodes", { name: "orders", kind: "python", source: ORDERS });
  await api(ana, "POST", "/p/revenue/api/nodes", { name: "by_region", kind: "sql", source: BY_REGION });
  await api(ana, "POST", "/p/revenue/api/run-stale");
  await api(ana, "POST", "/api/projects", { id: "crm", name: "CRM" });
  await api(ana, "POST", "/p/crm/api/nodes", { name: "regions", kind: "python", source: REGIONS });
  await api(ana, "POST", "/p/crm/api/run-stale");
  await settle(ana, "revenue");
  await settle(ana, "crm");
  await ana.reload();

  const shell = await s.terminal({ port: 7431, home, title: "~ — bash" });
  const card = await s.card({ kicker: "exuvia tutorial", title: "Read your data from your own apps", url: DOCS });
  await s.show(card);
  s.start();
  await s.beat("intro");

  // ---- a key ------------------------------------------------------------------------
  await s.show(ana);
  const dialog = ana.getByRole("dialog");
  await s.beat("makekey", async () => {
    await s.click(ana.getByRole("button", { name: /account/i }).first());
    await s.click(ana.getByRole("menuitem", { name: /Data API keys/ }).or(ana.getByText("Data API keys…")).first());
    await s.click(dialog.getByLabel("What the key is for"));
    await s.type("sales dashboard");
    await s.said("tick the projects");
    await s.click(dialog.getByLabel("Revenue (revenue)"));
    await s.click(dialog.getByLabel("CRM (crm)"));
    await s.click(dialog.getByRole("button", { name: "Create key" }));
  });
  let key;
  await s.beat("keyshown", async () => {
    await dialog.getByText("Your new key").waitFor();
    key = (await dialog.getByText(/^exd_\S+$/).first().textContent()).trim();
    await s.hover(dialog.getByText(/^exd_/).first(), 1);
    await s.said("a curl command");
    await s.click(dialog.getByRole("tab", { name: "curl" }));
    await s.said("a prompt");
    await s.click(dialog.getByRole("tab", { name: /agent/i }));
    await s.wait(1);
  });

  // ---- curl ------------------------------------------------------------------------------
  await s.show(shell.page);
  await s.beat("export", async () => {
    await shell.run(`export EXUVIA_KEY=${key}`, { cps: 40 });
    await shell.run('auth="Authorization: Bearer $EXUVIA_KEY"');
    await s.said("The listing");
    await shell.run(`curl -s localhost:4180/api/data/projects -H "$auth" | jq -c '.projects[].nodes[] | {name, rows, artifact_id}'`, { cps: 30 });
  });
  await s.beat("query", async () => {
    await shell.run("clear", { cps: 12 });
    await shell.paste(
      `curl -s localhost:4180/api/data/query -H "$auth" -H "Content-Type: application/json" -d '{"sql": "select region, revenue, manager from revenue.by_region join crm.regions using (region) order by revenue desc"}' | jq -c '.rows[]'\n`,
    );
    await shell.waitFor(/Kwame|Priya/);
    await s.wait(0.5);
  });

  // ---- Arrow, from Python ---------------------------------------------------------------------
  await s.beat("arrow", async () => {
    await shell.run("clear", { cps: 12 });
    await shell.paste(heredoc("report.py", REPORT));
    await s.wait(1);
  });
  await s.beat("arrowrun", async () => {
    await shell.run("uv run -q report.py", { timeout: 300000 });
  });

  // ---- caching ------------------------------------------------------------------------------------
  await s.beat("cache", async () => {
    await shell.run("clear", { cps: 12 });
    await shell.run('q="localhost:4180/api/data/query?sql=select+*+from+revenue.by_region"');
    await shell.run('curl -s -D - -o /dev/null "$q" -H "$auth" | grep -iE "^(HTTP|etag|cache-control)"', { cps: 30 });
  });
  await s.beat("notmodified", async () => {
    await shell.run(`etag=$(curl -s -D - -o /dev/null "$q" -H "$auth" | grep -i "^etag" | cut -d" " -f2- | tr -d "\\r")`, { cps: 30 });
    await shell.run('curl -s -D - -o /dev/null "$q" -H "$auth" -H "If-None-Match: $etag" | head -1', { cps: 30 });
  });
  await s.beat("immutable", async () => {
    await shell.run(`url=$(curl -s localhost:4180/api/data/projects/revenue -H "$auth" | jq -r '.nodes[] | select(.name == "orders") | .url')`, { cps: 30 });
    await shell.run("echo $url", { cps: 20 });
    await shell.run('curl -s -D - -o orders.parquet "localhost:4180$url" -H "$auth" | grep -iE "^(HTTP|cache-control)"', { cps: 30 });
  });

  // ---- the key's use, on the admin page -----------------------------------------------------------------
  await ana.goto(`${HUB}/admin`);
  await s.show(ana);
  await s.beat("usage", async () => {
    await s.click(ana.getByRole("navigation").getByText("API keys", { exact: true }).last());
    await s.wait(0.6);
    await s.hover(ana.getByRole("main").getByText("sales dashboard").first(), 1.2);
  });

  const end = await s.card({ kicker: "exuvia docs", title: "Where to go next", url: DOCS });
  await s.show(end);
  await s.beat("outro");
}
