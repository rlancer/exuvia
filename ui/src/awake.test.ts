import { afterEach, describe, expect, it, vi } from "vitest";
import { HIDDEN_MS, IDLE_MS, isAwake, noteInput } from "./awake";

describe("isAwake", () => {
  const now = 1_000_000_000;
  it("is awake while in view and used", () => {
    expect(isAwake({ hiddenSince: null, lastInput: now - 1000, now })).toBe(true);
  });
  it("sleeps after ten minutes without input", () => {
    expect(isAwake({ hiddenSince: null, lastInput: now - IDLE_MS + 1, now })).toBe(true);
    expect(isAwake({ hiddenSince: null, lastInput: now - IDLE_MS, now })).toBe(false);
  });
  it("sleeps once hidden for a minute, even if just used", () => {
    expect(isAwake({ hiddenSince: now - HIDDEN_MS + 1, lastInput: now - 1000, now })).toBe(true);
    expect(isAwake({ hiddenSince: now - HIDDEN_MS, lastInput: now - 1000, now })).toBe(false);
  });
});

describe("noteInput", () => {
  afterEach(() => vi.unstubAllGlobals());
  it("tells the page of input it could not see, as an event on the window", () => {
    const target = new EventTarget();
    vi.stubGlobal("window", target);
    let seen = 0;
    target.addEventListener("exuvia:input", () => seen++);
    noteInput();
    expect(seen).toBe(1);
  });
});
