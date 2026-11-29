/**
 * Share it with your team: the hub "Deploy a hub" ends with (Compose, Dex and
 * oauth2-proxy, EXUVIA_AUTH=headers, Ana an admin), with two people signed in,
 * each in a browser window of their own: Ana, who owns two projects, and Ben.
 * Ben asks for edit access and Ana grants it, Ana makes a group that gives
 * Ben a second project and a secret, and the admin pages show it all.
 *
 * Everything on screen is real; the projects are made through the hub's own
 * API as Ana before the camera starts (needs a running Docker daemon).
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
const PRICES = `import os

import exuvia
import pandas as pd


@exuvia.node()
def prices():
    """Prices from the market data service."""
    key = os.environ["MARKET_DATA_KEY"]
    print(f"Calling the market data service with key {key}")
    return pd.DataFrame({"ticker": ["ACME", "GLOBEX", "INITECH"], "price": [101.2, 54.7, 12.9]})
`;

export default async function film(s, { stage }) {
  startHub(stage);

  // Two people, each in a window of their own; Ben has signed in once, so Ana can find him by name.
  const anaWindow = await s.window({ label: "Ana's browser" });
  const benWindow = await s.window({ label: "Ben's browser" });
  const ana = await s.newPage(undefined, { context: anaWindow });
  const ben = await s.newPage(undefined, { context: benWindow });
  await signIn(ana, "ana");
  await signIn(ben, "ben");

  // Ana's projects: Revenue open to view (the default), Forecast private.
  await api(ana, "POST", "/api/projects", { id: "revenue", name: "Revenue", access: "view" });
  await api(ana, "POST", "/p/revenue/api/nodes", { name: "orders", kind: "python", source: ORDERS });
  await api(ana, "POST", "/p/revenue/api/nodes", { name: "by_region", kind: "sql", source: BY_REGION });
  await api(ana, "POST", "/p/revenue/api/run-stale");
  await settle(ana, "revenue");
  await api(ana, "POST", "/api/projects", { id: "forecast", name: "Forecast", access: "private" });
  await api(ana, "POST", "/p/forecast/api/nodes", { name: "prices", kind: "python", source: PRICES });
  await ana.reload();
  await ben.reload();

  const node = (page, name) => page.locator(`.react-flow__node[data-id="${name}"]`);
  const tab = (page, name) => page.getByRole("tablist", { name: /code, data, runs/ }).getByRole("tab", { name: new RegExp(`^${name}`) });
  const button = (page, name) => page.getByRole("button", { name, exact: true });
  const row = (page, name) => page.getByRole("main").getByRole("listitem").filter({ has: page.getByRole("link", { name: new RegExp(`^${name}`) }) });

  const card = await s.card({ kicker: "exuvia tutorial", title: "Share it with your team", url: DOCS });
  await s.show(card);
  s.start();
  await s.beat("intro");

  // ---- what Ben sees, and a request ---------------------------------------------
  await s.show(ben);
  await s.beat("benhome", async () => {
    await s.said("Ana made Revenue");
    await s.hover(row(ben, "Revenue"), 1);
    await s.said("Forecast");
    await s.move(640, 520);
  });
  await s.beat("benview", async () => {
    await s.click(row(ben, "Revenue").getByRole("link"));
    await node(ben, "by_region").waitFor();
    await s.click(node(ben, "by_region"), { dx: 0.3 });
    await s.said("view only");
    await s.hover(ben.getByText("View only.", { exact: false }).first(), 0.8);
    await s.said("One click");
    await s.click(button(ben, "Request edit access"));
    await s.wait(0.8);
  });

  // ---- Ana answers it in the Share dialog ----------------------------------------
  await ana.reload();
  await s.show(ana);
  const share = ana.getByRole("dialog");
  await s.beat("anarequest", async () => {
    await s.hover(row(ana, "Revenue").getByText("1 request"), 0.8);
    await s.said("Share dialog");
    await s.click(row(ana, "Revenue").getByRole("button", { name: "Share" }));
    await share.getByRole("button", { name: "Approve" }).waitFor();
    await s.said("add people");
    await s.hover(share.getByPlaceholder("Name or email"), 0.8);
  });
  await s.beat("approve", async () => {
    await s.click(share.getByRole("button", { name: "Approve" }));
    await s.said("General access");
    await s.hover(share.getByRole("heading", { name: "General access" }), 0.8);
    await s.said("share link");
    await s.hover(share.getByRole("button", { name: "Create link" }), 0.6);
    await s.click(share.getByRole("button", { name: "Done" }));
  });

  // ---- Ben, now an editor ------------------------------------------------------------
  await ben.reload();
  await node(ben, "by_region").waitFor();
  await s.show(ben);
  await s.beat("benruns", async () => {
    await s.click(node(ben, "by_region"), { dx: 0.3 });
    await s.click(button(ben, "Run"));
    await node(ben, "by_region").filter({ hasText: "fresh" }).waitFor({ timeout: 60000 });
    await s.click(tab(ben, "Runs"));
    await s.wait(1);
  });

  // ---- a group: people and a secret for several projects ---------------------------------
  await ana.goto(`${HUB}/`);
  await s.show(ana);
  const dialog = ana.getByRole("dialog");
  await s.beat("group", async () => {
    await s.hover(row(ana, "Forecast"), 0.8);
    await s.said("That's what a group");
    await s.hover(ana.getByRole("heading", { name: "Groups" }), 1);
  });
  await s.beat("groupmake", async () => {
    await s.click(button(ana, "New group"));
    await s.click(dialog.getByPlaceholder("Research team"));
    await s.type("Research");
    await s.click(dialog.getByRole("button", { name: "Create" }));
    await dialog.getByRole("radio", { name: /^People/ }).waitFor();
    await s.said("adds Ben");
    await s.click(dialog.getByRole("radio", { name: /^People/ }));
    await s.click(dialog.getByPlaceholder("Name or email"));
    await s.type("ben", { cps: 10 });
    await s.click(ana.getByRole("option", { name: /ben@example.com/ }).first());
    await s.click(dialog.getByRole("combobox", { name: "Role" }));
    await s.click(ana.getByRole("option", { name: /^Editor/ }).first());
    await s.click(dialog.getByRole("button", { name: "Add", exact: true }));
    await s.wait(0.6);
  });
  await s.beat("groupvar", async () => {
    await s.click(dialog.getByRole("radio", { name: /^Variables/ }));
    await s.click(dialog.getByLabel("Name", { exact: true }));
    await s.type("MARKET_DATA_KEY", { cps: 14 });
    await s.click(dialog.getByLabel("Value", { exact: true }));
    await s.type("mdk_live_7f3a91c2e8", { cps: 14 });
    await s.click(dialog.getByRole("button", { name: "Add", exact: true }));
    await s.said("The warning");
    await s.hover(dialog.getByText(/Everyone who can edit a project in this group/), 1.2);
  });
  await s.beat("groupadd", async () => {
    await s.click(dialog.getByRole("radio", { name: /^Projects/ }));
    await s.click(dialog.getByRole("button", { name: "Add a project" }));
    const add = ana.getByRole("dialog", { name: /Add a project/ });
    await s.click(add.getByRole("combobox", { name: "Project" }));
    await s.click(ana.getByRole("option", { name: /Forecast/ }).first());
    await s.click(add.getByRole("button", { name: "Add to group" }));
    await s.wait(0.8);
    await s.click(dialog.getByRole("button", { name: "Done" }).last());
  });

  // ---- Ben gets Forecast, and the key ---------------------------------------------------------
  await ben.goto(`${HUB}/`);
  await s.show(ben);
  await s.beat("benforecast", async () => {
    await s.click(row(ben, "Forecast").getByRole("link"));
    await node(ben, "prices").waitFor();
    await s.click(node(ben, "prices"), { dx: 0.3 });
    await s.click(button(ben, "Run"));
    await node(ben, "prices").filter({ hasText: "fresh" }).waitFor({ timeout: 120000 });
    await s.click(tab(ben, "Runs"));
    await s.wait(1.5);
  });

  // ---- the admin pages ---------------------------------------------------------------------------
  await ana.goto(`${HUB}/admin`);
  await s.show(ana);
  const section = (name) => ana.getByRole("navigation").getByText(name, { exact: true }).last();
  await s.beat("admin", async () => {
    await s.click(section("Users"));
    await s.wait(0.6);
    await s.said("make someone else");
    await s.hover(ana.getByRole("main").getByText("ben@example.com").first(), 1);
  });
  await s.beat("adminprojects", async () => {
    await s.click(section("Projects"));
    await s.said("Storage");
    await s.click(section("Storage"));
    await s.wait(0.8);
  });
  await s.beat("adminkeys", async () => {
    await s.click(section("API keys"));
    await s.wait(1);
  });

  const end = await s.card({ kicker: "exuvia docs", title: "Where to go next", url: DOCS });
  await s.show(end);
  await s.beat("outro");
}
