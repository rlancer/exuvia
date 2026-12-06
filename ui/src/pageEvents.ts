/**
 * The page's one event stream (`/api/events`, which App.tsx holds open while
 * the tab is in use), handed on to whatever else on the page wants its
 * events: the agent panel following a turn that runs elsewhere. A browser
 * allows six connections to an HTTP/1.1 origin; a second stream per tab spent
 * one of them, and a subscriber on the server's bus.
 */

/** An event as the stream sends it (exuvia/events.py): its `type`, and what that type carries. */
export type PageEvent = { type: string } & Record<string, unknown>;

const listeners = new Set<(e: PageEvent) => void>();

/** Hand an event of the stream to every listener (App.tsx, for each one it reads). */
export function publishPageEvent(e: PageEvent): void {
  for (const l of [...listeners]) l(e);
}

/**
 * Listen to the page's stream until the returned function is called. A
 * `hello` is the stream (re)opened: what came while it was closed (an idle
 * tab lets it go, awake.ts) was missed, and is to be read again.
 */
export function onPageEvent(fn: (e: PageEvent) => void): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}
