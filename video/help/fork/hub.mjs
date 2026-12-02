/**
 * The hub this video films, brought up off camera: `exuvia hub` from
 * EXUVIA (the checkout, while the copy isn't on PyPI) with
 * EXUVIA_AUTH=headers, and two people signed in, each in a window of their
 * own whose requests carry the headers a sign-in proxy would add. Ana
 * owns Markets: the markets example, whose prices node reads a
 * secret key for its market data service.
 */
import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

export const PORT = 7420;
export const HUB = `http://127.0.0.1:${PORT}`;
const EXUVIA = (process.env.EXUVIA ?? "uvx exuvia").split(" ").filter(Boolean);
const EXAMPLE = path.resolve(import.meta.dirname, "../../../examples/markets");

// prices, as the example has it, but from a market data service that wants a key.
const PRICES_HEAD = `"""Daily closes per ticker, from the market data service.

The service is a stand-in: a seeded random walk, so the demo runs offline.
It still wants the key, as the real one would.
"""
import os

import exuvia

START = "2025-01-01"


@exuvia.node(partition_by="date", key=["date", "ticker"], schedule="0 17 * * 1-5", tags=["source"])
def prices(universe):
    import numpy as np
    import pandas as pd

    url, key = os.environ["MARKET_DATA_URL"], os.environ["MARKET_DATA_KEY"]
    print(f"fetching closes from {url} with key {key}")
`;

// vol_alerts, as the example has it, with its threshold in one place: the copy changes it.
export const VOL_ALERTS_PY = `"""Tickers whose latest 20-day vol is above THRESHOLD, posted to the timeline."""
import exuvia

THRESHOLD = 0.40


@exuvia.node(schedule="30 18 * * 1-5")
def vol_alerts(rolling_vol, universe, sector_summary):
    day = rolling_vol.date.max()
    latest = rolling_vol[rolling_vol.date == day].merge(universe, on="ticker")
    high = latest[latest.vol_20d > THRESHOLD]
    high = high.sort_values("vol_20d", ascending=False)
    if len(high):
        lines = "\\n".join(
            f"- \`{r.ticker}\` ({r.sector}): {r.vol_20d:.1%}"
            for r in high.itertuples()
        )
        exuvia.post(
            f"**Above {THRESHOLD:.0%}** on {day.date()}:\\n\\n{lines}",
            view="vol_board",
        )
    return high[["date", "ticker", "sector", "vol_20d"]]
`;

/** The source project's files, in `dir`: the markets example with prices behind a key. */
export function template(dir) {
  fs.cpSync(EXAMPLE, dir, { recursive: true });
  fs.rmSync(path.join(dir, ".exuvia"), { recursive: true, force: true });
  const file = path.join(dir, "nodes", "prices.py");
  const body = fs.readFileSync(file, "utf8").split("    have = exuvia.partitions()")[1];
  if (!body) throw new Error("examples/markets/nodes/prices.py has changed: no exuvia.partitions() to start from");
  fs.writeFileSync(file, `${PRICES_HEAD}\n    have = exuvia.partitions()${body}`);
  fs.writeFileSync(path.join(dir, "nodes", "vol_alerts.py"), VOL_ALERTS_PY);
}

/** Starts `exuvia hub` on <stage>/projects, with <stage>/templates/markets; returns the process. */
export function startHub(stage) {
  const templates = path.join(stage, "templates");
  template(path.join(templates, "markets"));
  fs.mkdirSync(path.join(stage, "projects"), { recursive: true });
  const env = { ...process.env, EXUVIA_AUTH: "headers" };
  for (const k of Object.keys(env)) if (k.startsWith("EXUVIA_") && k !== "EXUVIA_AUTH") delete env[k];
  return spawn(EXUVIA[0], [...EXUVIA.slice(1), "hub", "projects", "--port", String(PORT), "--templates", "templates"], {
    cwd: stage,
    env,
    stdio: ["ignore", "ignore", "inherit"],
  });
}

/** What a sign-in proxy in front of the hub adds to each of `who`'s requests. */
export const headers = (who) => ({ "X-Forwarded-User": who, "X-Forwarded-Email": `${who}@example.com` });

export async function waitUp(timeout = 120000) {
  const end = Date.now() + timeout;
  for (;;) {
    const up = await fetch(`${HUB}/api/projects`, { headers: headers("ana") }).then((r) => r.ok, () => false);
    if (up) return;
    if (Date.now() > end) throw new Error(`no hub at ${HUB}`);
    await new Promise((r) => setTimeout(r, 250));
  }
}

/** Calls the hub's API as `who`; throws on an error status. */
export async function api(who, method, url, body) {
  const r = await fetch(`${HUB}${url}`, {
    method,
    headers: { ...headers(who), "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  const text = await r.text();
  if (!r.ok) throw new Error(`${method} ${url}: ${r.status} ${text.slice(0, 300)}`);
  return text ? JSON.parse(text) : null;
}

/** Waits until no node of `project` is waiting or running. */
export async function settle(who, project, timeout = 300000) {
  const end = Date.now() + timeout;
  for (;;) {
    const p = await api(who, "GET", `/p/${project}/api/project`);
    if (!p.nodes.some((n) => ["queued", "running", "waiting"].includes(n.state))) return p;
    if (Date.now() > end) throw new Error(`${project}: still running after ${timeout} ms`);
    await new Promise((r) => setTimeout(r, 500));
  }
}

/** Ana's Markets, ready to be copied: made from the template, its variables set, run once. */
export async function makeMarkets() {
  await api("ana", "POST", "/api/projects", { id: "markets", name: "Markets", template: "markets", access: "view" });
  await api("ana", "PUT", "/p/markets/api/env/MARKET_DATA_URL", { value: "https://data.example.com/v2", secret: false });
  await api("ana", "PUT", "/p/markets/api/env/MARKET_DATA_KEY", { value: "mdk_live_7f3a91c2e8", secret: true });
  await api("ana", "POST", "/p/markets/api/run-stale");
  await new Promise((r) => setTimeout(r, 1500));
  return settle("ana", "markets");
}
