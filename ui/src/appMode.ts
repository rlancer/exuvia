import type { Params } from "./views/protocol";
import type { ProjectParam } from "./api";
import { APP_HOST, type AppHost } from "./appHost";
import { SNAPSHOT, snapshotRoot } from "./snapshot";

/**
 * App mode: one view full screen, without the workbench around it, at
 * `?app=<view>`. Run parameters other than their defaults ride along as
 * `p.<name>=<value>`, so a link opens the view as it was shown.
 *
 * On an app's own host (appHost.ts) the page is always an app: `/` opens the
 * host's view, `?app=` another of its project's views, and the workbench is
 * on the hub's own address.
 */

const PREFIX = "p.";

/** Whether app mode fills the whole viewport (`full`) or renders inside the hub shell (`hub`, via `?frame=hub`). */
export type AppFrame = "full" | "hub";

/** The view the page opens as an app (`?app=<view>`, else an app host's own), or null for the workbench. */
export function appViewOf(search: string, host: AppHost | null = APP_HOST): string | null {
  const v = new URLSearchParams(search).get("app");
  return v && /^[a-z_][a-z0-9_]*$/.test(v) ? v : (host?.view ?? null);
}

/** The editable table the page opens by itself (`?table=<name>`, TableApp.tsx), or null. */
export function tableOf(search: string): string | null {
  const t = new URLSearchParams(search).get("table");
  return t && /^[a-z_][a-z0-9_]*$/i.test(t) ? t : null;
}

/** Whether `?frame=hub` was requested (ignored on standalone app hosts). */
export function appFrameOf(search: string, host: AppHost | null = APP_HOST): AppFrame {
  if (host) return "full";
  return new URLSearchParams(search).get("frame") === "hub" ? "hub" : "full";
}

/** The parameter values in an app address, typed by the project's parameters; unknown names are dropped. */
export function paramsOf(search: string, specs: ProjectParam[]): Params {
  const q = new URLSearchParams(search);
  const out: Params = {};
  for (const s of specs) {
    const raw = q.get(PREFIX + s.name);
    if (raw === null) continue;
    if (s.type === "number") {
      const n = Number(raw);
      if (raw.trim() !== "" && Number.isFinite(n)) out[s.name] = n;
    } else if (s.type === "boolean") {
      if (raw === "true" || raw === "false") out[s.name] = raw === "true";
    } else out[s.name] = raw;
  }
  return out;
}

/** The query string of an app address: the view (left out for an app host's own), optional frame, then its parameters in name order. */
export function appSearch(view: string, params: Params = {}, host: AppHost | null = APP_HOST, frame: AppFrame = "full"): string {
  const q = new URLSearchParams(host?.view === view ? {} : { app: view });
  if (frame === "hub" && !host) q.set("frame", "hub");
  for (const k of Object.keys(params).sort()) {
    const v = params[k];
    if (v !== null && v !== undefined && v !== "") q.set(PREFIX + k, String(v));
  }
  const s = q.toString();
  return s ? `?${s}` : "";
}

/**
 * Where this project's workbench lives: `/p/<project>/` on a hub, `/` on its
 * own server, the hub's own address from an app's host, and a published
 * workbench's own folder.
 */
export function projectRoot(project: string | null, host: AppHost | null = APP_HOST): string {
  if (SNAPSHOT) return snapshotRoot();
  if (!project) return "/";
  const root = `/p/${encodeURIComponent(project)}/`;
  return host?.project === project ? host.hub + root : root;
}

/** The whole address of a view as an app: on an app's host, at that host. */
export function appUrl(origin: string, project: string | null, view: string, params?: Params, host: AppHost | null = APP_HOST): string {
  if (host && host.project === project) return `${origin}/${appSearch(view, params, host)}`;
  return origin + projectRoot(project, null) + appSearch(view, params, null);
}

/** A share link opened on an app's own address (`https://<name>.<domain>/s/<token>`), from the link's path. */
export function linkOnAppHost(appAddress: string, linkPath: string): string {
  return appAddress.replace(/\/+$/, "") + linkPath;
}

/** A share link (`…/s/<token>`) that lands on a view as an app; without a view, on the workbench. */
export function linkToApp(link: string, view: string | null): string {
  return view ? `${link}?app=${encodeURIComponent(view)}` : link;
}
