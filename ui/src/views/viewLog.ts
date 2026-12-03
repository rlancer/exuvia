/**
 * Sends a view frame's console to the server a batch at a time
 * (`api.logView`), so the agent that wrote the view can read what only a
 * browser sees: the warnings a chart library logs, its own `console.log`
 * lines, and every error thrown, in the order they came.
 */
import type { ViewLogEntry } from "../api";

/** How long entries wait for others before they are sent. */
export const LOG_WAIT_MS = 400;
/** The most entries in one request (the server takes 200). */
export const LOG_BATCH = 100;
/** The most entries sent for one frame: the server keeps fewer. */
export const LOG_MAX = 600;

export interface LogSender {
  /** Queue one entry; one without `ms` (the frame's own clock) gets the time since this queue was made. */
  add: (e: Omit<ViewLogEntry, "ms"> & { ms?: number }) => void;
  /** Send what is waiting now, e.g. as the frame goes. */
  flush: () => void;
}

/**
 * A queue in front of `send`: entries are sent together `LOG_WAIT_MS` after
 * the first of them, `LOG_BATCH` at a time, and no more than `LOG_MAX` for
 * the frame. `send` failing loses its batch and nothing else.
 */
export function logSender(send: (entries: ViewLogEntry[]) => Promise<unknown>, now: () => number = () => performance.now()): LogSender {
  const started = now();
  let queue: ViewLogEntry[] = [];
  let taken = 0;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const flush = () => {
    clearTimeout(timer);
    timer = undefined;
    while (queue.length) {
      const batch = queue.slice(0, LOG_BATCH);
      queue = queue.slice(LOG_BATCH);
      send(batch).catch(() => {});
    }
  };
  return {
    add: (e) => {
      if (taken >= LOG_MAX) return;
      taken++;
      queue.push({ ...e, ms: Math.max(0, Math.round(typeof e.ms === "number" ? e.ms : now() - started)) });
      if (queue.length >= LOG_BATCH) flush();
      else timer ??= setTimeout(flush, LOG_WAIT_MS);
    },
    flush,
  };
}

/** An id for one frame of a view, so the server can tell two pages rendering the same version apart. */
export function renderId(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}
