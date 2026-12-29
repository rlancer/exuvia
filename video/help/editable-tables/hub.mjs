/**
 * The hub this video films, brought up off camera: `exuvia hub` with
 * EXUVIA_AUTH=headers and three people signed in, as for `fork`. Ana owns
 * Homeware (shop/), Ben can edit it, and Cleo has only its view, as an app. Its data is invented.
 */
import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { PORT, api, settle } from "../fork/hub.mjs";

export { HUB, headers, waitUp } from "../fork/hub.mjs";
const EXUVIA = (process.env.EXUVIA ?? "uvx exuvia").split(" ").filter(Boolean);

/** Starts `exuvia hub` on <stage>/projects, with <stage>/templates/homeware; returns the process. */
export function startHub(stage) {
  fs.cpSync(path.join(import.meta.dirname, "shop"), path.join(stage, "templates", "homeware"), { recursive: true });
  fs.mkdirSync(path.join(stage, "projects"), { recursive: true });
  const env = { ...process.env, EXUVIA_AUTH: "headers" };
  for (const k of Object.keys(env)) if (k.startsWith("EXUVIA_") && k !== "EXUVIA_AUTH") delete env[k];
  return spawn(EXUVIA[0], [...EXUVIA.slice(1), "hub", "projects", "--port", String(PORT), "--templates", "templates"], {
    cwd: stage,
    env,
    stdio: ["ignore", "ignore", "inherit"],
  });
}

/** Homeware, made from the template and run once. */
export async function makeShop() {
  await api("ana", "POST", "/api/projects", { id: "homeware", name: "Homeware", template: "homeware", access: "private" });
  for (const who of ["ben", "cleo"]) await api(who, "GET", "/api/me"); // signed in once, so that Ana can name them
  await api("ana", "PUT", "/api/projects/homeware/sharing/people", { email: "ben@example.com", role: "editor" });
  await api("ana", "POST", "/api/projects/homeware/apps/fix_first/access/grants", { email: "cleo@example.com", reads: ["fix_list"] });
  await api("ana", "POST", "/p/homeware/api/run-stale");
  await new Promise((r) => setTimeout(r, 1500));
  const p = await settle("ana", "homeware");
  const bad = p.nodes.filter((n) => n.state !== "fresh");
  if (bad.length) throw new Error(`the first run left ${bad.map((n) => `${n.name} ${n.state}`).join(", ")}`);
}
