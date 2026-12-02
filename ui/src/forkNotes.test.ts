import { describe, expect, test } from "vitest";
import { forkNotes } from "./ForkDialog";

describe("forkNotes", () => {
  test("nothing to say when the copy needs nothing", () => {
    expect(forkNotes({ needs: [], paused: [], no_data: [] })).toEqual([]);
  });

  test("one line for each thing the copy still needs", () => {
    const notes = forkNotes({ needs: ["FRED_API_KEY"], paused: ["prices", "returns"], no_data: ["desk"] });
    expect(notes).toHaveLength(3);
    expect(notes[0].startsWith("Set a variable again: FRED_API_KEY.")).toBe(true);
    expect(notes[1].startsWith("2 schedules paused: prices, returns.")).toBe(true);
    expect(notes[2]).toContain("desk");
    expect(forkNotes({ needs: ["A", "B"], paused: ["p"], no_data: [] })[0].startsWith("Set 2 variables again: A, B.")).toBe(true);
    expect(forkNotes({ needs: [], paused: ["p"], no_data: [] })[0].startsWith("1 schedule paused: p.")).toBe(true);
  });
});
