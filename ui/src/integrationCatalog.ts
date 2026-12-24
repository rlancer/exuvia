import type { AdminIntegration, IntegrationPlugin } from "./api";

/**
 * What an admin has to do before a plugin works: nothing, because the hub registers itself with the provider
 * ("automatic") or the manifest names its client ("ready"); or register an app and enter its client ID ("client").
 */
export type Setup = "automatic" | "ready" | "client";

export function setupOf(p: IntegrationPlugin): Setup {
  if (String(p.config.client_id ?? "").trim()) return "ready";
  return p.supports_dcr ? "automatic" : "client";
}

/**
 * The callback URL an integration of this ID gets. The hub answers with its public address, which can differ from
 * the one this page was opened at, so it comes from another callback URL of the same hub (`like`) when there is one.
 */
export function callbackUrl(id: string, origin: string, like?: string): string {
  const base = like?.match(/^(https?:\/\/.+)\/api\/integrations\/[^/]+\/callback$/)?.[1] ?? origin;
  return `${base}/api/integrations/${id}/callback`;
}

const ID = /^[a-z0-9][a-z0-9_-]{0,47}$/; // as exuvia/integrations.py has it
const MAX_ID = 48;

/** Why an integration can't be called this, or nothing. */
export function idProblem(id: string, taken: string[]): string | undefined {
  if (!id) return "Enter an ID.";
  if (!ID.test(id)) return "Use up to 48 lowercase letters, digits, hyphens and underscores, starting with a letter or a digit.";
  if (taken.includes(id)) return `An integration with the ID ${id} is already installed.`;
}

/** The number a copy of an integration gets: the first one that leaves its ID free. */
export function copyOf(id: string, taken: string[]): { id: string; n: number } {
  for (let n = 2; ; n++) {
    const end = `-${n}`;
    const free = id.slice(0, MAX_ID - end.length) + end;
    if (!taken.includes(free)) return { id: free, n };
  }
}

/** The plugins not on the hub yet, that have every word typed in their name, description, ID or variable. */
export function available(plugins: IntegrationPlugin[], installed: AdminIntegration[], typed = ""): IntegrationPlugin[] {
  const there = new Set(installed.map((it) => it.id));
  const words = typed.toLowerCase().split(/\s+/).filter(Boolean);
  return plugins.filter((p) => {
    const has = [p.name, p.description, p.id, p.env_var].join(" ").toLowerCase();
    return !there.has(p.id) && words.every((w) => has.includes(w));
  });
}

/** The variables a connected project gets: the token's, then the plugin's own, which hold no secret. */
export function variablesOf(it: { env_var: string; config: Record<string, unknown> }): { name: string; value?: string }[] {
  const env = it.config.env && typeof it.config.env === "object" ? (it.config.env as Record<string, unknown>) : {};
  return [{ name: it.env_var }, ...Object.entries(env).map(([name, value]) => ({ name, value: String(value) }))];
}

/** Where a person signs in and where the hub sends the client's secret: one host, or both when they differ. */
export function hostsOf(config: Record<string, unknown>): string[] {
  const hosts = [config.authorize_url, config.token_url].map((u) => {
    try {
      return new URL(String(u)).host;
    } catch {
      return "";
    }
  });
  return [...new Set(hosts)].filter(Boolean);
}

/** Where a plugin's manifest came from, as `source` in exuvia/integrations.py says it. */
export function sourceOf(source: string | undefined): string {
  if (!source || source === "bundled") return "Comes with exuvia";
  if (source === "host") return "Offered by this hub's host";
  if (source === "inline") return "Pasted JSON";
  return source.replace(/^package:/, "Python package ").replace(/^entrypoint:/, "Python entry point ");
}

/** Text with its web addresses apart, for them to be links. */
export function linked(text: string): { text: string; href?: string }[] {
  return text
    .split(/(https?:\/\/[^\s<>"'`]+[^\s<>"'`.,;:!?)\]])/)
    .filter(Boolean)
    .map((part) => (/^https?:\/\//.test(part) ? { text: part, href: part } : { text: part }));
}
