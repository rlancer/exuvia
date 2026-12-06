import { useSyncExternalStore } from "react";
import { ago } from "./util";

/**
 * The page's clock for relative times ("8m ago", "in 2d"): one timer for
 * every component that shows one, ticking every 30 s while any does. A
 * memo'd component that a new snapshot of the project leaves alone (a canvas
 * card, a notebook cell) still keeps its relative times true by reading it.
 */
export const TICK_MS = 30_000;

let now = Date.now();
let timer: ReturnType<typeof setInterval> | null = null;
const listeners = new Set<() => void>();

function subscribe(fn: () => void): () => void {
  listeners.add(fn);
  if (!timer) {
    now = Date.now();
    timer = setInterval(() => {
      now = Date.now();
      listeners.forEach((l) => l());
    }, TICK_MS);
  }
  return () => {
    listeners.delete(fn);
    if (!listeners.size && timer) {
      clearInterval(timer);
      timer = null;
    }
  };
}

/** The time of the clock's last tick: the component reading it draws again on every tick. */
export function useClock(): number {
  return useSyncExternalStore(subscribe, () => now);
}

/** "8m ago", kept true by the clock. */
export function Ago({ ts }: { ts?: number | null }) {
  useClock();
  return <>{ago(ts)}</>;
}
