import { describe, expect, it } from "vitest";
import { HIDDEN_MS, IDLE_MS, inFrame, isAwake } from "./awake";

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

describe("inFrame", () => {
  const doc = (focus: boolean, tag: string) =>
    ({ hasFocus: () => focus, activeElement: { tagName: tag } }) as unknown as Pick<Document, "hasFocus" | "activeElement">;
  it("counts the focus in a view's frame as use, while the window has it", () => {
    expect(inFrame(doc(true, "IFRAME"))).toBe(true);
    expect(inFrame(doc(false, "IFRAME"))).toBe(false);
    expect(inFrame(doc(true, "BODY"))).toBe(false);
  });
});
