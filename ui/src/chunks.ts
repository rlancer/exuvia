/**
 * The app comes in pieces (main.tsx, ProjectPage.tsx and the `lazy` panes and
 * dialogs), fetched when first shown. A deploy replaces them under an open
 * tab: the page still names the old files, which are gone. Vite says so with
 * `vite:preloadError`; the page then reloads itself, once, to get the new
 * ones (the server sends the page `no-cache`). If the reload did not help, the
 * error goes on to Root's boundary, which says so instead of a blank page.
 */

const KEY = "exuvia-chunk-reload";
/** A second failure this soon after a reload is not a stale page: it is reported, not reloaded again. */
export const RELOAD_GAP_MS = 10_000;

/** Whether to reload for a piece that failed to load, given when the page last reloaded for one. */
export function shouldReload(now: number, last: number | null): boolean {
  return last === null || !Number.isFinite(last) || now - last > RELOAD_GAP_MS;
}

let reloading = false;
/** The page is reloading for a stale piece: what failed to load is not worth reporting. */
export const isReloading = () => reloading;

export function reloadOnStaleChunk(): void {
  window.addEventListener("vite:preloadError", (event) => {
    let last: number | null = null;
    try {
      const raw = sessionStorage.getItem(KEY);
      last = raw === null ? null : Number(raw);
    } catch {
      return; // no session storage: no way to tell a loop, so report it
    }
    if (!shouldReload(Date.now(), last)) return;
    try {
      sessionStorage.setItem(KEY, String(Date.now()));
    } catch {
      return;
    }
    event.preventDefault();
    reloading = true;
    location.reload();
  });
}
