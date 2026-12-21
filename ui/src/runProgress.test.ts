import { describe, expect, it } from "vitest";
import type { GraphNode, RunProgressSnapshot, RunRow } from "./api";
import { applyProgressEvent, applyRunLifecycle, formatRunProgress, resolveNodeProgress, resolveRunProgress } from "./runProgress";

const snap = (over: Partial<RunProgressSnapshot> = {}): RunProgressSnapshot => ({
  completed: 320,
  total: 500,
  unit: "files",
  phase: null,
  attempt: 1,
  seq: 1,
  updated_at: 1000,
  ...over,
});

describe("formatRunProgress", () => {
  it("formats known totals, unknown totals, units, and optional phases", () => {
    expect(formatRunProgress(snap())).toBe("320 of 500 files (64%)");
    expect(formatRunProgress(snap(), { compact: true })).toBe("320 / 500 files");
    expect(formatRunProgress(snap({ phase: "Parsing" }))).toBe("Parsing · 320 of 500 files (64%)");
    expect(formatRunProgress(snap({ phase: "Parsing" }), { compact: true })).toBe("Parsing · 320 / 500 files");
    expect(formatRunProgress(snap({ total: null, completed: 42, unit: "pages", phase: "Fetching" }))).toBe("Fetching · 42 pages");
    expect(formatRunProgress(snap({ total: null, completed: 42, unit: null, phase: null }))).toBe("42 done");
    expect(formatRunProgress(snap({ completed: 600, total: 500, unit: "files" }))).toBe("600 of 500 files (100%)");
  });
});

describe("workbench progress state helpers", () => {
  it("enforces monotonic (attempt, seq) and clears on retry, failure, cancel, and completion", () => {
    let map: Record<string, RunProgressSnapshot> = {};
    map = applyProgressEvent(map, "r1", snap({ completed: 100, seq: 2 }));
    expect(map.r1.completed).toBe(100);
    // Out-of-order older seq is ignored.
    expect(applyProgressEvent(map, "r1", snap({ completed: 50, seq: 1 }))).toBe(map);
    // Retry moves run back to queued -> clears stale progress.
    map = applyRunLifecycle(map, { id: "r1", status: "queued", attempt: 2 });
    expect(map.r1).toBeUndefined();
    // Attempt 2 starts; older attempt 1 progress is rejected by resolveRunProgress.
    const row: Pick<RunRow, "id" | "status" | "attempt" | "progress"> = {
      id: "r1",
      status: "running",
      attempt: 2,
      progress: null,
    };
    const staleMap = { r1: snap({ completed: 400, attempt: 1, seq: 9 }) };
    expect(resolveRunProgress(row, staleMap)).toBeNull();
    // Attempt 2 progress is accepted.
    const freshMap = { r1: snap({ completed: 10, attempt: 2, seq: 1 }) };
    expect(resolveRunProgress(row, freshMap)?.completed).toBe(10);
    // Terminal run always returns null.
    expect(resolveRunProgress({ ...row, status: "success" }, freshMap)).toBeNull();
    expect(resolveRunProgress({ ...row, status: "failed" }, freshMap)).toBeNull();
  });

  it("resolves live progress on running GraphNodes and hides it when not running", () => {
    const runningNode = {
      name: "ingest",
      state: "running",
      last_run: { id: "r1", status: "running", attempt: 1, progress: snap({ completed: 20, seq: 1 }) },
      progress: snap({ completed: 20, seq: 1 }),
    } as unknown as GraphNode;
    const liveMap = { r1: snap({ completed: 80, seq: 3 }) };
    expect(resolveNodeProgress(runningNode, liveMap)?.completed).toBe(80);
    expect(resolveNodeProgress({ ...runningNode, state: "fresh" }, liveMap)).toBeNull();
  });
});
