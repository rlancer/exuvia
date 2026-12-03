/**
 * The page on an app's own host (`<name>.<EXUVIA_APPS_DOMAIN>`, exuvia/apphosts.py):
 * the hub serves its project's page at `/` with a meta tag naming the app,
 * since the path no longer says which project it is.
 */
export interface AppHost {
  /** The host's first label. */
  name: string;
  project: string;
  /** The view the host opens when the address names none. */
  view: string;
  /** The hub's own address (EXUVIA_PUBLIC_URL), where the workbench is. */
  hub: string;
}

/** The app a page's meta tag names, or null on any other page. */
export function readAppHost(content: string | null | undefined): AppHost | null {
  if (!content) return null;
  try {
    const a = JSON.parse(content) as Partial<AppHost>;
    if (typeof a.name !== "string" || typeof a.project !== "string" || typeof a.view !== "string" || typeof a.hub !== "string") return null;
    return { name: a.name, project: a.project, view: a.view, hub: a.hub.replace(/\/+$/, "") };
  } catch {
    return null;
  }
}

/** This page's app host, when it is one. */
export const APP_HOST: AppHost | null =
  typeof document === "undefined" ? null : readAppHost(document.querySelector('meta[name="exuvia-app"]')?.getAttribute("content"));

/** The hub's home page: `/`, or the hub's own address from an app's host (whose `/` is the app). */
export const HUB_HOME = APP_HOST ? `${APP_HOST.hub}/` : "/";
