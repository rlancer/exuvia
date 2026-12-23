import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ANSWERS_KEPT, createAwaited, DRAW_TURNS, TURN_MS } from "./awaited";

const DRAW = DRAW_TURNS * TURN_MS;

describe("what a view waits for, for its picture", () => {
  beforeEach(() => void vi.useFakeTimers());
  afterEach(() => void vi.useRealTimers());

  it("is drawn a few turns after a render that asked for nothing", () => {
    const a = createAwaited();
    expect(a.drawn()).toBe(false);
    a.rendered();
    vi.advanceTimersByTime(DRAW - 1);
    expect(a.drawn()).toBe(false);
    vi.advanceTimersByTime(1);
    expect(a.drawn()).toBe(true);
  });

  it("waits for every answer, and then for its turns to draw them", () => {
    const a = createAwaited();
    a.asked(1, "table", { node: "level" });
    a.asked(2, "query", { sql: "select 1" });
    a.rendered();
    vi.advanceTimersByTime(60_000);
    expect(a.drawn()).toBe(false);
    a.answered(1, true);
    vi.advanceTimersByTime(60_000);
    expect(a.drawn()).toBe(false);
    a.answered(2, true);
    vi.advanceTimersByTime(DRAW - 1);
    expect(a.drawn()).toBe(false);
    vi.advanceTimersByTime(1);
    expect(a.drawn()).toBe(true);
  });

  it("waits again for what an answer made the view ask for", () => {
    const a = createAwaited();
    a.asked(1, "table", { node: "level" });
    a.rendered();
    a.answered(1, true);
    vi.advanceTimersByTime(TURN_MS);
    a.asked(2, "query", { sql: "select 1" });
    vi.advanceTimersByTime(60_000);
    expect(a.drawn()).toBe(false);
    a.answered(2, true);
    vi.advanceTimersByTime(DRAW);
    expect(a.drawn()).toBe(true);
  });

  it("does not wait for what the view already has, asked for again", () => {
    const a = createAwaited();
    a.asked(1, "table", { node: "level" });
    a.rendered();
    a.answered(1, true);
    a.asked(2, "table", { node: "level" });
    vi.advanceTimersByTime(DRAW);
    expect(a.drawn()).toBe(true);
    a.answered(2, true);
    a.asked(3, "table", { node: "level" });
    expect(a.drawn()).toBe(true);
  });

  it("waits for what the view reads again once the outputs or parameters changed", () => {
    const a = createAwaited();
    a.asked(1, "table", { node: "level" });
    a.rendered();
    a.answered(1, true);
    vi.advanceTimersByTime(DRAW);
    a.changed();
    expect(a.drawn()).toBe(false);
    a.asked(2, "table", { node: "level" });
    vi.advanceTimersByTime(60_000);
    expect(a.drawn()).toBe(false);
    a.answered(2, true);
    vi.advanceTimersByTime(DRAW);
    expect(a.drawn()).toBe(true);
  });

  it("waits for a request made again after it was refused", () => {
    const a = createAwaited();
    a.asked(1, "table", { node: "level" });
    a.rendered();
    a.answered(1, false);
    vi.advanceTimersByTime(DRAW);
    expect(a.drawn()).toBe(true); // it may show the refusal
    a.asked(2, "table", { node: "level" });
    expect(a.drawn()).toBe(false);
  });

  it("forgets the oldest answers of a view that never asks the same twice", () => {
    const a = createAwaited();
    for (let i = 0; i <= ANSWERS_KEPT; i++) {
      a.asked(i, "query", { sql: `select ${i}` });
      a.answered(i, true);
    }
    vi.advanceTimersByTime(DRAW);
    a.asked(1000, "query", { sql: `select ${ANSWERS_KEPT}` });
    expect(a.drawn()).toBe(true);
    a.asked(1001, "query", { sql: "select 0" });
    expect(a.drawn()).toBe(false);
  });
});
