/**
 * Asking before a run. A project whose code is managed elsewhere can say its
 * runs reach something that matters (exuvia/locks.py `run_confirm`): then
 * every run the page starts (a node, the graph, a view's, a backfill) waits
 * for the person to confirm it first (Access.tsx `RunConfirm`).
 */

import { NeedsServer } from "./snapshot";

/** The person declined: nothing was started, and there is nothing to report. */
export class RunDeclined extends Error {
  constructor() {
    super("Run not started");
    this.name = "RunDeclined";
  }
}

let gate: (() => Promise<boolean>) | null = null;

/** Set while a page asks before every run; null: runs start at once. */
export function setRunGate(ask: (() => Promise<boolean>) | null): void {
  gate = ask;
}

/** Resolves when a run may start; throws {@link RunDeclined} when the person said no. */
export async function runAllowed(): Promise<void> {
  if (gate && !(await gate())) throw new RunDeclined();
}

/** Whether `e` needs no error shown: the person declined a run, or has been told that a demo cannot do it (snapshot.ts). */
export const declined = (e: unknown): boolean => e instanceof RunDeclined || e instanceof NeedsServer;
