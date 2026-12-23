import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  CLICK_AFTER_MS,
  CLICK_BEFORE_MS,
  CLICK_HOLD_MS,
  MOVE_MAX_MS,
  MOVE_MIN_MS,
  Studio,
  ease,
  moveDuration,
} from "./studio.mjs";

const delay = (ms) => new Promise((r) => setTimeout(r, ms));

function mockPage({ moveDelayMs = 0 } = {}) {
  const events = [];
  return {
    events,
    async evaluate() {},
    mouse: {
      async move(x, y) {
        if (moveDelayMs) await delay(moveDelayMs);
        events.push({ type: "move", x, y, t: performance.now() });
      },
      async down() {
        events.push({ type: "down", t: performance.now() });
      },
      async up() {
        events.push({ type: "up", t: performance.now() });
      },
      async wheel(dx, dy) {
        events.push({ type: "wheel", dx, dy, t: performance.now() });
      },
    },
  };
}

function mockLocator(box, events) {
  return {
    async waitFor() {
      events.push({ type: "waitFor", t: performance.now() });
    },
    async scrollIntoViewIfNeeded() {
      events.push({ type: "scroll", t: performance.now() });
    },
    async boundingBox() {
      return box;
    },
  };
}

function makeStudio({ segments = [{ id: "b1", text: "Click the Finland button now", est: 2.0, pad: 0 }], slow = 1 } = {}) {
  return new Studio({
    browser: null,
    script: { segments },
    timings: null,
    frames: "/tmp",
    slow,
  });
}

describe("ease and moveDuration", () => {
  it("uses a snappy cubic ease-out curve", () => {
    assert.equal(ease(0), 0);
    assert.equal(ease(1), 1);
    assert.ok(ease(0.25) > 0.55, `expected ease(0.25) > 0.55, got ${ease(0.25)}`);
    assert.ok(ease(0.5) > 0.85, `expected ease(0.5) > 0.85, got ${ease(0.5)}`);
    for (let i = 1; i <= 10; i++) {
      assert.ok(ease(i / 10) > ease((i - 1) / 10));
    }
  });

  it("skips tiny moves and caps long moves at MOVE_MAX_MS", () => {
    assert.equal(moveDuration(0), 0);
    assert.equal(moveDuration(1.5), 0);
    assert.ok(moveDuration(50) >= MOVE_MIN_MS && moveDuration(50) < 200);
    assert.ok(moveDuration(500) < 300);
    assert.equal(moveDuration(1200), MOVE_MAX_MS);
  });
});

describe("Studio.move", () => {
  it("paces steps against wall-clock so slow IPC does not compound duration", async () => {
    const studio = makeStudio();
    const page = mockPage({ moveDelayMs: 30 });
    studio.page = page;
    studio.pointer.set(page, { x: 100, y: 100 });

    const t0 = performance.now();
    await studio.move(1000, 600, { duration: 240 });
    const elapsed = performance.now() - t0;

    const moves = page.events.filter((e) => e.type === "move");
    assert.ok(moves.length >= 2 && moves.length <= 10, `expected <= 10 moves, got ${moves.length}`);
    assert.deepEqual(
      { x: moves.at(-1).x, y: moves.at(-1).y },
      { x: 1000, y: 600 },
    );
    // Even with 30ms IPC per call, total duration stays close to 240ms (+ final IPC),
    // nowhere near the old 56 * (16 + 30) = 2500ms blowup.
    assert.ok(elapsed >= 220 && elapsed < 380, `expected ~240ms wall time, got ${elapsed.toFixed(0)}ms`);
  });

  it("skips gliding when already at the destination", async () => {
    const studio = makeStudio();
    const page = mockPage();
    studio.page = page;
    studio.pointer.set(page, { x: 400, y: 300 });

    const t0 = performance.now();
    await studio.move(400.5, 300.5);
    const elapsed = performance.now() - t0;

    assert.equal(page.events.filter((e) => e.type === "move").length, 1);
    assert.ok(elapsed < 40, `expected near-instant move, got ${elapsed.toFixed(0)}ms`);
  });

  it("scales wall-clock duration with slow factor", async () => {
    const studio = makeStudio({ slow: 2 });
    const page = mockPage();
    studio.page = page;
    studio.pointer.set(page, { x: 0, y: 0 });

    const t0 = performance.now();
    await studio.move(500, 500, { duration: 120 });
    const elapsed = performance.now() - t0;

    assert.ok(elapsed >= 210 && elapsed < 360, `expected ~240ms at slow=2, got ${elapsed.toFixed(0)}ms`);
  });
});

describe("Studio.click", () => {
  it("uses tightened default pauses and skips move when pre-positioned", async () => {
    const studio = makeStudio();
    const page = mockPage();
    studio.page = page;
    const loc = mockLocator({ x: 300, y: 200, width: 100, height: 40 }, page.events);

    await studio.point(loc, { duration: 0 });
    page.events.length = 0;

    const t0 = performance.now();
    await studio.click(loc);
    const elapsed = performance.now() - t0;

    const down = page.events.find((e) => e.type === "down");
    const up = page.events.find((e) => e.type === "up");
    assert.ok(down && up);
    const expectedTotal = CLICK_BEFORE_MS + CLICK_HOLD_MS + CLICK_AFTER_MS;
    assert.ok(
      elapsed >= expectedTotal - 25 && elapsed < expectedTotal + 120,
      `expected ~${expectedTotal}ms click total, got ${elapsed.toFixed(0)}ms`,
    );
  });
});

describe("Studio beat cues (said / { on })", () => {
  it("throws when saidAt is called outside a beat or with an unknown phrase", () => {
    const studio = makeStudio();
    assert.throws(() => studio.saidAt("Finland"), /outside a beat/);
    studio.current = { at: 0, duration: 2, text: "Click Finland" };
    assert.throws(() => studio.saidAt("Sweden"), /is not in/);
  });

  it("leads into { on } cues so mousedown lands right on the spoken word", async () => {
    // 20-char line over 1.0s => "Finland" at index 10 is spoken at t = 0.50s.
    const text = "0123456789Finland   ";
    const studio = makeStudio({ segments: [{ id: "b1", text, est: 1.0, pad: 0 }] });
    const page = mockPage();
    studio.page = page;
    studio.pointer.set(page, { x: 50, y: 50 });
    const loc = mockLocator({ x: 900, y: 500, width: 40, height: 40 }, page.events);

    studio.start();
    let clickVideoSec = null;
    let firstMoveVideoSec = null;
    let scrollVideoSec = null;
    let cueAt = null;
    await studio.beat("b1", async () => {
      cueAt = studio.saidAt("Finland");
      const beatWall0 = performance.now();
      await studio.click(loc, { on: "Finland", after: 0 });
      const down = page.events.find((e) => e.type === "down");
      const firstMove = page.events.find((e) => e.type === "move");
      const scroll = page.events.find((e) => e.type === "scroll");
      clickVideoSec = (down.t - beatWall0) / 1000;
      firstMoveVideoSec = (firstMove.t - beatWall0) / 1000;
      scrollVideoSec = (scroll.t - beatWall0) / 1000;
    });

    // Half way through the line, from when the beat started: on a busy machine that is a moment after start().
    assert.equal(cueAt, studio.beats[0].at + 0.5);
    // Glide started BEFORE 0.50s so the click lands right on 0.50s.
    assert.ok(firstMoveVideoSec < cueAt - 0.1, `expected glide to lead cue (${firstMoveVideoSec.toFixed(3)}s vs ${cueAt}s)`);
    // Scroll happened right before the glide, not immediately at t=0.
    assert.ok(scrollVideoSec > 0.05, `expected scroll to wait until lead-in, got ${scrollVideoSec.toFixed(3)}s`);
    // Click landed on the spoken word (within ±90ms timer tolerance).
    assert.ok(
      Math.abs(clickVideoSec - cueAt) < 0.09,
      `expected click near ${cueAt}s, landed at ${clickVideoSec.toFixed(3)}s`,
    );
  });

  it("supports said(phrase, { lead }) to wake up ahead of a spoken word", async () => {
    const text = "0123456789Finland   ";
    const studio = makeStudio({ segments: [{ id: "b1", text, est: 1.0, pad: 0 }] });
    studio.start();
    let wokeAt = null;
    await studio.beat("b1", async () => {
      await studio.said("Finland", { lead: 0.25 });
      wokeAt = studio.now();
    });
    assert.ok(wokeAt >= 0.22 && wokeAt < 0.36, `expected wakeup near 0.25s, got ${wokeAt.toFixed(3)}s`);
  });

  it("fails fast on a bad { on } phrase before waiting for the locator", async () => {
    const studio = makeStudio();
    const page = mockPage();
    studio.page = page;
    const loc = mockLocator({ x: 100, y: 100, width: 50, height: 30 }, page.events);
    studio.start();
    await assert.rejects(
      () => studio.beat("b1", () => studio.click(loc, { on: "nonexistent phrase" })),
      /is not in/,
    );
    assert.equal(page.events.filter((e) => e.type === "waitFor").length, 0);
  });
});
