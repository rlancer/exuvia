import { describe, expect, test } from "vitest";
import { forkNotes } from "./ForkDialog";

describe("forkNotes", () => {
  test("nothing to say when the copy needs nothing", () => {
    expect(forkNotes({ needs: [], paused: [], no_data: [] })).toEqual([]);
  });

  test("one line for each thing the copy still needs", () => {
    const notes = forkNotes({ needs: ["FRED_API_KEY"], paused: ["prices", "returns"], no_data: ["desk"] });
    expect(notes).toHaveLength(3);
    expect(notes[0].startsWith("Set FRED_API_KEY in Settings, under Environment:")).toBe(true);
    expect(notes[1].startsWith("2 schedules paused: prices, returns.")).toBe(true);
    expect(notes[2]).toContain("desk");
    expect(forkNotes({ needs: ["A", "B", "C"], paused: ["p"], no_data: [] })[0].startsWith("Set A, B and C in Settings")).toBe(true);
    expect(notes[0]).toBe("Set FRED_API_KEY in Settings, under Environment: a copy doesn't take secrets.");
    expect(forkNotes({ needs: ["K"], paused: [], no_data: [] }, "Research")[0]).toBe(
      "Set K in Settings, under Environment: a copy doesn't take secrets, or the variables the original gets from Research.",
    );
    expect(notes[1]).toContain("Resume them");
    expect(forkNotes({ needs: [], paused: ["p"], no_data: [] })[0]).toBe(
      "1 schedule paused: p. Resume it under Schedule when the copy should run on its own.",
    );
  });
});
