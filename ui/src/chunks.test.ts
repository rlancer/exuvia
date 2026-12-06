import { describe, expect, it } from "vitest";
import { RELOAD_GAP_MS, shouldReload } from "./chunks";

describe("shouldReload", () => {
  it("reloads for a missing piece the first time", () => {
    expect(shouldReload(1_000_000, null)).toBe(true);
    expect(shouldReload(1_000_000, Number("garbage"))).toBe(true);
  });
  it("does not reload again right after a reload: the error is shown instead of looping", () => {
    expect(shouldReload(1_000_000, 1_000_000 - 500)).toBe(false);
    expect(shouldReload(1_000_000, 1_000_000 - RELOAD_GAP_MS)).toBe(false);
  });
  it("reloads again for a later deploy", () => {
    expect(shouldReload(1_000_000, 1_000_000 - RELOAD_GAP_MS - 1)).toBe(true);
  });
});
