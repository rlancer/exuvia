/**
 * Tracks view-initiated `run()` requests on the host page from queueing
 * through execution to success, failure, or cancellation.
 *
 * Each request is tracked by its server `batch_id` and exact `run_id`s, and
 * bound to an immutable snapshot of the parameters it was submitted with, so
 * switching parameters mid-run (or another run finishing elsewhere) can never
 * misattribute completion.
 */
import { api, type GraphNode, type RunProgressSnapshot, type RunRow } from "../api";
import { onPageEvent, type PageEvent } from "../pageEvents";
import type { Params, RunNodeProgress, RunNodeStatus, RunProgress, RunRequest, RunRequestStatus } from "./protocol";

/** A snapshot copy of `params` so later parameter changes never mutate a submitted request. */
export function cloneParams(params: Params): Params {
  return JSON.parse(JSON.stringify(params ?? {})) as Params;
}

type RunLike = Pick<RunRow, "id" | "node" | "status" | "error" | "finished_at" | "attempt" | "progress">;

interface StoredNodeProgress {
  attempt: number;
  seq: number;
  value: RunNodeProgress;
}

function parseNodeProgress(raw: unknown, fallbackAttempt: number | undefined, now: () => number): StoredNodeProgress | null {
  if (!raw || typeof raw !== "object") return null;
  const p = raw as Partial<RunProgressSnapshot>;
  if (typeof p.completed !== "number" || !Number.isFinite(p.completed) || p.completed < 0) return null;
  const total =
    p.total === null || p.total === undefined
      ? null
      : typeof p.total === "number" && Number.isFinite(p.total) && p.total >= 0
        ? p.total
        : null;
  if (p.total !== null && p.total !== undefined && total === null) return null;
  const unit = typeof p.unit === "string" && p.unit.trim() ? p.unit : null;
  const phase = typeof p.phase === "string" && p.phase.trim() ? p.phase : null;
  const rawAttempt = typeof p.attempt === "number" && Number.isInteger(p.attempt) && p.attempt >= 1 ? p.attempt : fallbackAttempt;
  const attempt = typeof rawAttempt === "number" && Number.isInteger(rawAttempt) && rawAttempt >= 1 ? rawAttempt : 1;
  const seq = typeof p.seq === "number" && Number.isInteger(p.seq) && p.seq >= 1 ? p.seq : 0;
  const updatedAt =
    typeof p.updated_at === "number" && Number.isFinite(p.updated_at) && p.updated_at > 0
      ? Math.round(p.updated_at * 1000)
      : now();
  return {
    attempt,
    seq,
    value: {
      completed: p.completed,
      total,
      unit,
      phase,
      attempt,
      updatedAt,
    },
  };
}

function nodeStatusOf(row: Pick<RunRow, "status" | "error">): RunNodeStatus {
  switch (row.status) {
    case "queued":
      return "queued";
    case "running":
      return "running";
    case "success":
      return "succeeded";
    case "cached":
      return "cached";
    case "skipped":
      return "skipped";
    case "failed":
      return row.error === "cancelled" ? "cancelled" : "failed";
    default:
      return "failed";
  }
}

function statusRank(st: RunNodeStatus): number {
  if (st === "queued") return 0;
  if (st === "running") return 1;
  return 2;
}

function isTerminalRequest(status: RunRequestStatus): boolean {
  return status === "succeeded" || status === "failed" || status === "cancelled";
}

interface TrackedEntry {
  id: string;
  batchId: string;
  plan: string[];
  readNodes: ReadonlySet<string>;
  runIds: Record<string, string>;
  runIdToNode: Map<string, string>;
  rows: Map<string, RunLike>;
  attempts: Map<string, number>;
  nodeProgress: Map<string, StoredNodeProgress>;
  params: Params;
  refresh: boolean;
  startedAt: number;
  finishedAt: number | null;
  lastKey: string;
  snapshot: RunRequest;
}

function summarize(entry: TrackedEntry, now: () => number): RunRequest {
  const nodes: Record<string, RunNodeStatus> = {};
  const nodeProgress: Record<string, RunNodeProgress> = {};
  const started = entry.plan.filter((n) => entry.readNodes.has(n));
  let queued = 0;
  let running = 0;
  let succeeded = 0;
  let failed = 0;
  let cancelled = 0;
  let hasRealFailure = false;
  let hasCancelled = false;
  let firstFailureError: string | null = null;
  let firstSkippedError: string | null = null;

  for (const node of entry.plan) {
    const rid = entry.runIds[node];
    const row = rid ? entry.rows.get(rid) : undefined;
    const st: RunNodeStatus = row ? nodeStatusOf(row) : "queued";
    if (entry.readNodes.has(node)) {
      nodes[node] = st;
      if (st === "running" && rid) {
        const p = entry.nodeProgress.get(rid);
        if (p) nodeProgress[node] = { ...p.value };
      }
    }
    if (st === "queued") queued += 1;
    else if (st === "running") running += 1;
    else if (st === "succeeded" || st === "cached") succeeded += 1;
    else if (st === "cancelled") {
      cancelled += 1;
      hasCancelled = true;
    } else if (st === "failed") {
      failed += 1;
      hasRealFailure = true;
      if (firstFailureError === null && row?.error) firstFailureError = row.error;
    } else if (st === "skipped") {
      failed += 1;
      if (firstSkippedError === null && row?.error) firstSkippedError = row.error;
    }
  }

  const total = entry.plan.length;
  const completed = succeeded + failed + cancelled;
  let status: RunRequestStatus;
  if (completed < total) {
    status = running > 0 || completed > 0 ? "running" : "queued";
  } else if (hasRealFailure) {
    status = "failed";
  } else if (hasCancelled) {
    status = "cancelled";
  } else if (failed > 0) {
    status = "failed";
  } else {
    status = "succeeded";
  }

  const terminal = isTerminalRequest(status);
  if (terminal && entry.finishedAt === null) {
    entry.finishedAt = now();
  }

  const progress: RunProgress = { completed, total, queued, running, succeeded, failed, cancelled };
  const error = status === "failed" ? (firstFailureError ?? firstSkippedError ?? "Run failed") : null;
  return {
    id: entry.id,
    status,
    started,
    params: cloneParams(entry.params),
    refresh: entry.refresh,
    progress,
    nodes,
    nodeProgress,
    error,
    startedAt: entry.startedAt,
    finishedAt: terminal ? entry.finishedAt : null,
  };
}

export interface RunTrackerOptions {
  onUpdate: (run: RunRequest) => void;
  /** Override for tests; defaults to `api.batchRuns`. */
  fetchBatch?: (batchId: string) => Promise<RunRow[]>;
  /** Override for tests; defaults to `onPageEvent`. */
  subscribeEvents?: (fn: (e: PageEvent) => void) => () => void;
  /** Fallback reconciliation interval in ms while requests are in flight (0 disables). */
  pollMs?: number;
  /** Override clock for tests; defaults to `Date.now`. */
  now?: () => number;
}

export interface TrackRunArgs {
  requestId: string;
  batchId: string;
  runs: Record<string, string>;
  plan: string[];
  readNodes: string[];
  params: Params;
  refresh: boolean;
}

const MAX_RETAINED = 50;

/**
 * Tracks all `run()` requests started by one `ViewFrame`, pushing live
 * `RunRequest` snapshots through `onUpdate` as SSE `run` and `run_progress`
 * events arrive or batch reconciliations complete.
 */
export class ViewRunTracker {
  private entries = new Map<string, TrackedEntry>();
  private unsub: (() => void) | null = null;
  private timer: ReturnType<typeof setInterval> | null = null;
  private fetchBatch: (batchId: string) => Promise<RunRow[]>;
  private subscribeEvents: (fn: (e: PageEvent) => void) => () => void;
  private pollMs: number;
  private now: () => number;
  private stopped = false;

  constructor(private opts: RunTrackerOptions) {
    this.fetchBatch = opts.fetchBatch ?? ((b) => api.batchRuns(b));
    this.subscribeEvents = opts.subscribeEvents ?? onPageEvent;
    this.pollMs = opts.pollMs ?? 2000;
    this.now = opts.now ?? Date.now;
  }

  /** Begin tracking a newly queued batch; emits and returns its initial snapshot. */
  track(args: TrackRunArgs): RunRequest {
    this.ensureListening();
    const runIdToNode = new Map<string, string>();
    for (const [node, rid] of Object.entries(args.runs)) {
      runIdToNode.set(rid, node);
    }
    const plan = args.plan.length ? [...args.plan] : Object.keys(args.runs);
    const entry: TrackedEntry = {
      id: args.requestId,
      batchId: args.batchId,
      plan,
      readNodes: new Set(args.readNodes),
      runIds: { ...args.runs },
      runIdToNode,
      rows: new Map(),
      attempts: new Map(),
      nodeProgress: new Map(),
      params: cloneParams(args.params),
      refresh: args.refresh,
      startedAt: this.now(),
      finishedAt: null,
      lastKey: "",
      snapshot: null as unknown as RunRequest,
    };
    const snap = summarize(entry, this.now);
    entry.snapshot = snap;
    entry.lastKey = JSON.stringify(snap);
    this.entries.set(entry.id, entry);
    this.trimOld();
    this.opts.onUpdate(snap);
    // Reconcile immediately so a very fast run that finished before POST /api/run returned is never missed.
    void this.reconcileEntry(entry);
    this.syncTimer();
    return snap;
  }

  stop(): void {
    this.stopped = true;
    this.unsub?.();
    this.unsub = null;
    if (this.timer !== null) {
      clearInterval(this.timer);
      this.timer = null;
    }
  }

  private ensureListening(): void {
    if (this.unsub || this.stopped) return;
    this.unsub = this.subscribeEvents((e) => {
      if (this.stopped) return;
      if (e.type === "run" && e.run && typeof e.run === "object") {
        const r = e.run as Partial<RunRow>;
        if (typeof r.id === "string" && typeof r.node === "string" && typeof r.status === "string") {
          this.applyRow({
            id: r.id,
            node: r.node,
            status: r.status,
            error: r.error ?? null,
            finished_at: r.finished_at ?? null,
            attempt: r.attempt ?? null,
            progress: r.progress ?? null,
          });
        }
      } else if (e.type === "run_progress" && typeof e.run_id === "string") {
        const eventAttempt = typeof e.attempt === "number" ? e.attempt : undefined;
        this.applyProgress(e.run_id, eventAttempt, e.progress);
      } else if (e.type === "hello") {
        this.reconcileAll();
      }
    });
  }

  private mergeRow(entry: TrackedEntry, row: RunLike): void {
    const prev = entry.rows.get(row.id);
    const prevStatus = prev ? nodeStatusOf(prev) : "queued";
    const nextStatus = nodeStatusOf(row);
    const prevRank = statusRank(prevStatus);
    const nextRank = statusRank(nextStatus);

    // Terminal states (completion, failure, cancellation) are authoritative and irreversible.
    if (prev && prevRank === 2) {
      entry.nodeProgress.delete(row.id);
      return;
    }

    const prevAttempt = entry.attempts.get(row.id) ?? 0;
    const rawAttempt = typeof row.attempt === "number" && Number.isInteger(row.attempt) && row.attempt >= 1 ? row.attempt : null;
    const nextAttempt = rawAttempt ?? prevAttempt;

    if (nextRank === 2) {
      entry.rows.set(row.id, row);
      if (nextAttempt > prevAttempt) entry.attempts.set(row.id, nextAttempt);
      entry.nodeProgress.delete(row.id);
      return;
    }

    // Non-terminal transitions must move monotonically in (attempt, statusRank):
    // (0, queued) < (1, running) < (2, queued) < (2, running) < ...
    if (nextAttempt < prevAttempt) return;
    if (nextAttempt === prevAttempt && nextRank < prevRank) return;

    entry.rows.set(row.id, row);
    if (nextAttempt > prevAttempt) {
      entry.attempts.set(row.id, nextAttempt);
      entry.nodeProgress.delete(row.id);
    } else if (nextAttempt > 0) {
      entry.attempts.set(row.id, nextAttempt);
    }

    if (nextStatus === "queued") {
      entry.nodeProgress.delete(row.id);
      return;
    }

    if (nextStatus === "running" && row.progress) {
      const node = entry.runIdToNode.get(row.id);
      if (node && entry.readNodes.has(node)) {
        this.mergeProgress(entry, row.id, rawAttempt ?? undefined, row.progress);
      }
    }
  }

  private mergeProgress(entry: TrackedEntry, runId: string, fallbackAttempt: number | undefined, raw: unknown): boolean {
    const parsed = parseNodeProgress(raw, fallbackAttempt, this.now);
    if (!parsed) return false;
    const curAttempt = entry.attempts.get(runId) ?? 0;
    if (parsed.attempt < curAttempt) return false;
    const existing = entry.nodeProgress.get(runId);
    if (existing && parsed.attempt === existing.attempt) {
      if (parsed.seq > 0 && existing.seq > 0 && parsed.seq <= existing.seq) return false;
      if (parsed.seq === 0 && existing.seq > 0) return false;
    }
    if (parsed.attempt > curAttempt) {
      entry.attempts.set(runId, parsed.attempt);
    }
    entry.nodeProgress.set(runId, parsed);
    return true;
  }

  private applyRow(row: RunLike): void {
    let anyActive = false;
    for (const entry of this.entries.values()) {
      if (!entry.runIdToNode.has(row.id)) {
        if (!isTerminalRequest(entry.snapshot.status)) anyActive = true;
        continue;
      }
      this.mergeRow(entry, row);
      this.emitIfChanged(entry);
      if (!isTerminalRequest(entry.snapshot.status)) anyActive = true;
    }
    if (!anyActive) this.stopTimer();
  }

  private applyProgress(runId: string, eventAttempt: number | undefined, raw: unknown): void {
    const parsed = parseNodeProgress(raw, eventAttempt, this.now);
    if (!parsed) return;
    for (const entry of this.entries.values()) {
      const node = entry.runIdToNode.get(runId);
      if (!node || !entry.readNodes.has(node)) continue;
      if (isTerminalRequest(entry.snapshot.status)) continue;
      const prev = entry.rows.get(runId);
      if (prev && statusRank(nodeStatusOf(prev)) === 2) continue;
      const curAttempt = entry.attempts.get(runId) ?? 0;
      if (parsed.attempt < curAttempt) continue;
      if (!prev || nodeStatusOf(prev) === "queued") {
        entry.rows.set(runId, {
          id: runId,
          node,
          status: "running",
          error: null,
          finished_at: null,
          attempt: parsed.attempt,
        });
      }
      if (this.mergeProgress(entry, runId, eventAttempt, raw)) {
        this.emitIfChanged(entry);
      }
    }
  }

  private emitIfChanged(entry: TrackedEntry): void {
    const next = summarize(entry, this.now);
    const key = JSON.stringify(next);
    if (key === entry.lastKey) return;
    entry.lastKey = key;
    entry.snapshot = next;
    this.opts.onUpdate(next);
  }

  private reconcileAll(): void {
    for (const entry of this.entries.values()) {
      if (!isTerminalRequest(entry.snapshot.status)) {
        void this.reconcileEntry(entry);
      }
    }
  }

  private async reconcileEntry(entry: TrackedEntry): Promise<void> {
    if (this.stopped || isTerminalRequest(entry.snapshot.status)) return;
    try {
      const rows = await this.fetchBatch(entry.batchId);
      if (this.stopped) return;
      for (const r of rows) {
        if (entry.runIdToNode.has(r.id)) {
          this.mergeRow(entry, r);
        }
      }
      this.emitIfChanged(entry);
      this.syncTimer();
    } catch {
      // Transient fetch failure: SSE or next reconcile will catch up.
    }
  }

  private hasActive(): boolean {
    for (const entry of this.entries.values()) {
      if (!isTerminalRequest(entry.snapshot.status)) return true;
    }
    return false;
  }

  private syncTimer(): void {
    if (this.stopped || this.pollMs <= 0) return;
    if (this.hasActive()) {
      if (this.timer === null) {
        this.timer = setInterval(() => this.reconcileAll(), this.pollMs);
      }
    } else {
      this.stopTimer();
    }
  }

  private stopTimer(): void {
    if (this.timer !== null) {
      clearInterval(this.timer);
      this.timer = null;
    }
  }

  private trimOld(): void {
    if (this.entries.size <= MAX_RETAINED) return;
    for (const [id, entry] of this.entries) {
      if (this.entries.size <= MAX_RETAINED) break;
      if (isTerminalRequest(entry.snapshot.status)) this.entries.delete(id);
    }
  }
}

export type ScopeNode = Pick<GraphNode, "name" | "deps" | "push" | "state">;

/**
 * Upstream sources that will run alongside `targets` in dependency order
 * (upstream first), excluding nodes already listed in `targets` and excluding
 * push nodes (which Exuvia never executes). When `refresh` is true, includes
 * every runnable upstream ancestor even if fresh; otherwise only out-of-date ones.
 */
export function refreshScope(targets: string[], graphNodes: ScopeNode[], refresh: boolean): { targets: string[]; upstream: string[] } {
  const byName = new Map(graphNodes.map((n) => [n.name, n]));
  const targetSet = new Set(targets);
  const visited = new Set<string>();
  const upstream: string[] = [];

  const visit = (name: string) => {
    if (visited.has(name)) return;
    visited.add(name);
    const node = byName.get(name);
    if (!node) return;
    for (const dep of node.deps) {
      visit(dep);
    }
    if (!targetSet.has(name) && !node.push && (refresh || node.state !== "fresh")) {
      upstream.push(name);
    }
  };

  for (const t of targets) visit(t);
  return { targets: [...targets], upstream };
}

/** Confirmation dialog copy for a view's `run()` action, naming the refresh scope and parameters. */
export function runConfirmCopy(
  viewTitle: string,
  targets: string[],
  upstream: string[],
  shownParams: [string, unknown][],
  refresh: boolean,
): { title: string; description: string; actionLabel: string } {
  const paramsClause = shownParams.length ? ` for ${shownParams.map(([k, v]) => `${k} = ${String(v)}`).join(", ")}` : "";
  if (refresh) {
    const title = targets.length === 1 ? `Refresh ${targets[0]}?` : `Refresh ${targets.length} nodes?`;
    const pronoun = targets.length === 1 ? "its" : "their";
    const upstreamClause = upstream.length
      ? ` and ${pronoun} upstream ${upstream.length === 1 ? "source" : "sources"} (${upstream.join(", ")})`
      : "";
    return {
      title,
      actionLabel: "Refresh",
      description:
        `The view ${viewTitle} asks to refresh ${targets.join(", ")}${upstreamClause}${paramsClause}, ` +
        "re-running even fresh cached outputs. The runs show in the project's history like any other.",
    };
  }
  const title = targets.length === 1 ? `Run ${targets[0]}?` : `Run ${targets.length} nodes?`;
  const upstreamClause = upstream.length
    ? ` and out-of-date upstream ${upstream.length === 1 ? "source" : "sources"} (${upstream.join(", ")})`
    : ", and what they depend on that is out of date";
  return {
    title,
    actionLabel: "Run",
    description:
      `The view ${viewTitle} asks to run ${targets.join(", ")}${upstreamClause}${paramsClause}. ` +
      "The runs show in the project's history like any other.",
  };
}
