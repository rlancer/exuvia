import type { Access } from "./api";

/**
 * How an app-mode view (`AppView.tsx`) learns about project changes.
 * Signed-in users and local `exuvia serve` sessions keep a real-time
 * `/api/events` SSE stream; anonymous share-link viewers (`acc?.link && !acc?.user`)
 * poll `GET /api/project` conditionally with `ETag` / `304` instead so high-
 * concurrency shared links never hold open long-lived SSE sockets.
 */
/** For tests: normal polling cadence (ms) for an awake anonymous share-link app view. */
export const SHARE_LINK_POLL_MS = 45_000;

/** For tests: faster polling cadence (ms) while a live node the view reads is refreshing. */
export const SHARE_LINK_LIVE_POLL_MS = 3_000;

/** For tests: whether this viewer opened the app via an anonymous share link (no signed-in user). */
export function isAnonymousShareLink(acc: Pick<Access, "link" | "user"> | null | undefined): boolean {
  return Boolean(acc?.link && !acc?.user);
}

/** Update transport for `AppView`: conditional polling for anonymous share links and app-scoped readers, SSE otherwise. */
export function appUpdateMode(acc: (Pick<Access, "link" | "user"> & { role?: Access["role"] }) | null | undefined): "sse" | "poll" {
  return isAnonymousShareLink(acc) || acc?.role === "app_reader" ? "poll" : "sse";
}

/** Polling interval (ms) for an anonymous share-link app view. */
export function pollIntervalMs(refreshingCount: number): number {
  return refreshingCount > 0 ? SHARE_LINK_LIVE_POLL_MS : SHARE_LINK_POLL_MS;
}
