import type { GraphNode, RunProgressSnapshot, RunRow } from "./api";

function isProgressSnapshot(v: unknown): v is RunProgressSnapshot {
  if (!v || typeof v !== "object") return false;
  const p = v as Partial<RunProgressSnapshot>;
  return (
    typeof p.completed === "number" &&
    Number.isFinite(p.completed) &&
    p.completed >= 0 &&
    (p.total === null || p.total === undefined || (typeof p.total === "number" && Number.isFinite(p.total) && p.total >= 0)) &&
    typeof p.attempt === "number" &&
    Number.isInteger(p.attempt) &&
    p.attempt >= 1
  );
}

function isNewerProgress(next: RunProgressSnapshot, prev: RunProgressSnapshot | undefined): boolean {
  if (!prev) return true;
  if (next.attempt !== prev.attempt) return next.attempt > prev.attempt;
  const nextSeq = typeof next.seq === "number" ? next.seq : 0;
  const prevSeq = typeof prev.seq === "number" ? prev.seq : 0;
  if (nextSeq > 0 && prevSeq > 0) return nextSeq > prevSeq;
  return (next.updated_at ?? 0) >= (prev.updated_at ?? 0);
}

/** Merge an incoming SSE `run_progress` event into the live progress map, enforcing monotonic (attempt, seq). */
export function applyProgressEvent(
  prev: Record<string, RunProgressSnapshot>,
  runId: string,
  raw: unknown,
): Record<string, RunProgressSnapshot> {
  if (!isProgressSnapshot(raw)) return prev;
  const cur = prev[runId];
  if (!isNewerProgress(raw, cur)) return prev;
  return { ...prev, [runId]: raw };
}

/** Update or clear a run's live progress entry when an SSE `run` event arrives. */
export function applyRunLifecycle(
  prev: Record<string, RunProgressSnapshot>,
  run: Partial<RunRow>,
): Record<string, RunProgressSnapshot> {
  if (typeof run.id !== "string") return prev;
  if (run.status !== "running") {
    if (!(run.id in prev)) return prev;
    const next = { ...prev };
    delete next[run.id];
    return next;
  }
  const cur = prev[run.id];
  const attempt = typeof run.attempt === "number" && run.attempt >= 1 ? run.attempt : 0;
  let next = prev;
  if (cur && attempt > 0 && cur.attempt < attempt) {
    next = { ...prev };
    delete next[run.id];
  }
  if (run.progress && isProgressSnapshot(run.progress)) {
    return applyProgressEvent(next, run.id, run.progress);
  }
  return next;
}

/** Resolve the authoritative live progress for a single run row, combining snapshot and SSE updates. */
export function resolveRunProgress(
  run: Pick<RunRow, "id" | "status" | "attempt" | "progress"> | null | undefined,
  liveMap: Record<string, RunProgressSnapshot>,
): RunProgressSnapshot | null {
  if (!run || run.status !== "running") return null;
  const minAttempt = typeof run.attempt === "number" && run.attempt >= 1 ? run.attempt : 0;
  const fromRow = run.progress && isProgressSnapshot(run.progress) && run.progress.attempt >= minAttempt ? run.progress : null;
  const rawLive = liveMap[run.id];
  const fromLive = rawLive && isProgressSnapshot(rawLive) && rawLive.attempt >= minAttempt ? rawLive : null;
  if (fromRow && fromLive) {
    return isNewerProgress(fromLive, fromRow) ? fromLive : fromRow;
  }
  return fromLive ?? fromRow;
}

/** Resolve the authoritative live progress for a GraphNode (null unless actively running). */
export function resolveNodeProgress(
  node: GraphNode,
  liveMap: Record<string, RunProgressSnapshot>,
): RunProgressSnapshot | null {
  if (node.state !== "running") return null;
  const fromRun = resolveRunProgress(node.last_run, liveMap);
  const fromNode = node.progress && isProgressSnapshot(node.progress) ? node.progress : null;
  if (fromRun && fromNode) {
    return isNewerProgress(fromRun, fromNode) ? fromRun : fromNode;
  }
  return fromRun ?? fromNode;
}

function fmtCount(n: number): string {
  return Number.isInteger(n) ? n.toLocaleString() : n.toLocaleString(undefined, { maximumFractionDigits: 2 });
}

/** Format a node's application progress for the workbench ("Parsing · 320 of 500 files (64%)" or compact "Parsing · 320 / 500 files"). */
export function formatRunProgress(p: RunProgressSnapshot, opts?: { compact?: boolean }): string {
  const compact = !!opts?.compact;
  const comp = fmtCount(p.completed);
  const unit = p.unit ? ` ${p.unit}` : "";
  let counts: string;
  if (p.total != null) {
    const tot = fmtCount(p.total);
    if (compact) {
      counts = `${comp} / ${tot}${unit}`;
    } else {
      const pct = p.total > 0 ? ` (${Math.min(100, Math.max(0, Math.round((p.completed / p.total) * 100)))}%)` : "";
      counts = `${comp} of ${tot}${unit}${pct}`;
    }
  } else {
    counts = p.unit ? `${comp}${unit}` : `${comp} done`;
  }
  return p.phase ? `${p.phase} · ${counts}` : counts;
}
