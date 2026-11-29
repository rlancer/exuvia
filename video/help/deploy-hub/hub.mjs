/**
 * The hub "Deploy a hub" ends with, brought up off camera for the videos that
 * start from it (team, data-api): deploy/compose.yaml with the same override
 * (Dex and oauth2-proxy in front, EXUVIA_AUTH=headers, Ana an admin), in
 * <stage>/hub, and people signed in through the real sign-in page.
 */
import { execFileSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { DEX_YAML, OVERRIDE, cleanSlate } from "./video.mjs";

export const HUB = "http://localhost:4180";

/** Starts the hub with sign-in; returns its folder (Compose project `hub`). */
export function startHub(stage) {
  const dir = path.join(stage, "hub");
  cleanSlate(dir);
  fs.mkdirSync(dir, { recursive: true });
  fs.copyFileSync(path.resolve(import.meta.dirname, "../../../deploy/compose.yaml"), path.join(dir, "compose.yaml"));
  fs.writeFileSync(path.join(dir, "compose.override.yaml"), OVERRIDE);
  fs.writeFileSync(path.join(dir, "dex.yaml"), DEX_YAML);
  const secret = () => crypto.randomBytes(16).toString("hex");
  fs.writeFileSync(path.join(dir, ".env"), `EXUVIA_API_TOKEN=${secret()}\nCOOKIE_SECRET=${secret()}\n`);
  execFileSync("docker", ["compose", "up", "-d", "--wait"], { cwd: dir, stdio: "inherit" });
  return dir;
}

/** Signs `who` (ana or ben, password demo) in on `page` through Dex; leaves the page on the hub's home. */
export async function signIn(page, who) {
  await page.goto(`${HUB}/`);
  await page.locator("input[name=login]").fill(`${who}@example.com`);
  await page.locator("input[name=password]").fill("demo");
  await page.locator("button[type=submit]").click();
  await page.waitForURL(`${HUB}/`);
}

/** Calls the hub's API as whoever is signed in on `page`; throws on an error status. */
export function api(page, method, url, body) {
  return page.evaluate(
    async ([method, url, body]) => {
      const r = await fetch(url, { method, headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
      const text = await r.text();
      if (!r.ok) throw new Error(`${method} ${url}: ${r.status} ${text.slice(0, 300)}`);
      return text ? JSON.parse(text) : null;
    },
    [method, url, body],
  );
}

/** Waits until every node of `project` has run (fresh, or failed). */
export async function settle(page, project, timeout = 120000) {
  const end = Date.now() + timeout;
  for (;;) {
    const p = await api(page, "GET", `/p/${project}/api/project`);
    const busy = p.nodes.some((n) => !["fresh", "failed", "error"].includes(n.state));
    if (!busy) return p;
    if (Date.now() > end) throw new Error(`${project}: still running after ${timeout} ms`);
    await new Promise((r) => setTimeout(r, 500));
  }
}
