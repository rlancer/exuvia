import { describe, expect, it } from "vitest";
import { NAME_MAX, nameProblem } from "./RenameDialog";

describe("a project's name", () => {
  it("takes one line, trimmed, up to the server's limit", () => {
    expect(nameProblem("  Put selling  ")).toBeNull();
    expect(nameProblem("")).toBeNull(); // the id shows
    expect(nameProblem("x".repeat(NAME_MAX))).toBeNull();
    expect(nameProblem("x".repeat(NAME_MAX + 1))).toMatch(/at most/i);
    expect(nameProblem("two\nlines")).toMatch(/one line/);
    expect(nameProblem("a\tb")).toMatch(/one line/);
    expect(nameProblem("a\u202eb")).toMatch(/one line/);
    expect(nameProblem("x".repeat(NAME_MAX - 1) + "🎉")).toBeNull();
  });
});
