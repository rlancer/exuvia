/**
 * Share it with your team: the hub "Deploy a hub" ends with (Compose, the hub's
 * own OIDC sign-in against Dex, Ana an admin), with two people signed in,
 * each in a browser window of their own: Ana, who owns two projects, and Ben.
 * Ben asks for edit access and Ana grants it, Ana makes a group that gives
 * Ben a second project and a secret, and the admin pages show it all.
 *
 * Everything on screen is real; the projects are made through the hub's own
 * API as Ana before the camera starts (needs a running Docker daemon).
 */
import { HUB, api, settle, signIn, startHub } from "../deploy-hub/hub.mjs";

const DOCS = "exuvia.run/docs/hub";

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

  const card = await s.card({ kicker: "Tutorial", title: "Share it with your team", url: DOCS, art: "graph" });
  await s.show(card);
  s.start();
  await s.beat("intro");

  // ---- what Ben sees, and a request ---------------------------------------------
  await s.show(ben);
  await s.beat("benhome", async () => {
    await s.hover(row(ben, "Revenue"), 1, { on: "Revenue is" });
    await s.said("Ana has");
    await s.move(640, 520);
  });
  await s.beat("benview", async () => {
    await s.click(row(ben, "Revenue").getByRole("link"));
    await node(ben, "by_region").waitFor();
    await s.click(node(ben, "by_region"), { dx: 0.3 });
    await s.hover(ben.getByText("View only.", { exact: false }).first(), 0.6, { on: "but not change" });
    await s.click(button(ben, "Request edit access"), { on: "a button" });
    await s.wait(0.8);
  });

  // ---- Ana answers it in the Share dialog ----------------------------------------
  await ana.reload();
  await s.show(ana);
  const share = ana.getByRole("dialog");
  await s.beat("anarequest", async () => {
    await s.hover(row(ana, "Revenue").getByText("1 request"), 0.8, { on: "The request" });
    await s.click(row(ana, "Revenue").getByRole("button", { name: "Share" }), { on: "Open Share" });
    await share.getByRole("button", { name: "Approve" }).waitFor();
    await s.hover(share.getByRole("button", { name: "Approve" }), 0.5, { on: "there's Ben" });
  });
  await s.beat("approve", async () => {
    await s.click(share.getByRole("button", { name: "Approve" }));
    await s.hover(share.getByPlaceholder("Name or email"), 0.8, { on: "add people" });
    await s.hover(share.getByRole("button", { name: "Create link" }), 1.2, { on: "make a link" });
    await s.click(share.getByRole("button", { name: "Done" }));
  });

  // ---- Ben, now an editor ------------------------------------------------------------
  await ben.reload();
  await node(ben, "by_region").waitFor();
  await ben.getByRole("button", { name: "Collapse the side panel" }).click(); // the agent's: the runs get its room
  await s.show(ben);
  await s.beat("benruns", async () => {
    await s.click(node(ben, "by_region"), { dx: 0.3 });
    await s.click(button(ben, "Run"));
    await node(ben, "by_region").filter({ hasText: "fresh" }).waitFor({ timeout: 60000 });
    await s.click(tab(ben, "Runs"));
    await s.hover(ben.getByRole("tabpanel").getByText("ben@example.com").first(), 1, { on: "who started" });
  });

  // ---- a group: people and a secret for several projects ---------------------------------
  await ana.goto(`${HUB}/`);
  await s.show(ana);
  const dialog = ana.getByRole("dialog");
  await s.beat("group", async () => {
    await s.hover(row(ana, "Forecast"), 0.8);
    await s.hover(ana.getByRole("heading", { name: "Groups" }), 1, { on: "make a group" });
  });
  await s.beat("groupmake", async () => {
    await s.click(button(ana, "New group"));
    await s.click(dialog.getByPlaceholder("Research team"));
    await s.type("Research");
    await s.click(dialog.getByRole("button", { name: "Create" }));
    await dialog.getByRole("radio", { name: /^People/ }).waitFor();
    await s.click(dialog.getByRole("radio", { name: /^People/ }), { on: "add Ben" });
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
    await s.type("a-made-up-key-for-this-video", { cps: 22 });
    await s.click(dialog.getByRole("button", { name: "Add", exact: true }));
    await s.hover(dialog.getByText(/Everyone who can edit a project in this group/), 1.2, { on: "but remember" });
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
  await row(ben, "Forecast").waitFor();
  await s.show(ben);
  await s.beat("benforecast", async () => {
    await s.hover(row(ben, "Forecast"), 0.3);
    await s.click(row(ben, "Forecast").getByRole("link"), { on: "list as well" });
    await node(ben, "prices").waitFor();
    await s.click(node(ben, "prices"), { dx: 0.3 });
    await s.click(button(ben, "Run"));
    await node(ben, "prices").filter({ hasText: "fresh" }).waitFor({ timeout: 120000 });
    await s.click(tab(ben, "Runs"));
    await s.hover(ben.getByRole("tabpanel").getByText(/with key \*/).first(), 1.5, { dx: 0.4, dy: 0.05 });
  });

  // ---- the admin pages ---------------------------------------------------------------------------
  await ana.goto(`${HUB}/admin`);
  const section = (name) => ana.getByRole("navigation").getByText(name, { exact: true }).last();
  await section("Users").waitFor();
  await s.show(ana);
  await s.beat("admin", async () => {
    await s.click(section("Users"));
    await s.wait(0.6);
    await s.hover(ana.getByRole("main").getByText(/ago$/).first(), 1, { on: "everyone" });
  });
  await s.beat("adminprojects", async () => {
    await s.click(section("Projects"));
    await s.hover(ana.getByRole("main").getByText("Forecast").first(), 1, { on: "The private" });
  });

  const end = await s.card({ kicker: "Build and ship data apps with AI", title: "Who are you sharing with?", url: "exuvia.run" });
  await s.show(end);
  await s.beat("outro");
}
