import { describe, expect, it } from "vitest";
import { DESCRIPTION_MAX, descriptionProblem, hasTags, TAG_MAX, tagCounts, tagsFrom, TAGS_MAX, tagsProblem, withTags } from "./projectInfo";

describe("a project's tags", () => {
  it("are kept as the server keeps them", () => {
    expect(tagsFrom("  #Risk ")).toEqual(["risk"]);
    expect(tagsFrom("Risk, put  Selling,, risk")).toEqual(["risk", "put selling"]);
    expect(tagsFrom(" # ")).toEqual([]);
    expect(withTags(["risk"], "RISK, daily")).toEqual(["risk", "daily"]);
  });

  it("say what is wrong with them", () => {
    expect(tagsProblem([])).toBeNull();
    expect(tagsProblem(["x".repeat(TAG_MAX)])).toBeNull();
    expect(tagsProblem(["x".repeat(TAG_MAX + 1)])).toMatch(/at most 30/);
    expect(tagsProblem(Array.from({ length: TAGS_MAX + 1 }, (_, i) => `t${i}`))).toMatch(/At most 12 tags/);
  });

  it("are counted over the projects, the most used first", () => {
    const list = [{ tags: ["risk", "daily"] }, { tags: ["risk"] }, {}, { tags: ["alpha"] }];
    expect(tagCounts(list)).toEqual([
      { tag: "risk", count: 2 },
      { tag: "alpha", count: 1 },
      { tag: "daily", count: 1 },
    ]);
  });

  it("narrow a list to what has all of them", () => {
    expect(hasTags({ tags: ["risk", "daily"] }, ["daily", "risk"])).toBe(true);
    expect(hasTags({ tags: ["risk"] }, ["daily", "risk"])).toBe(false);
    expect(hasTags({}, [])).toBe(true);
  });
});

describe("a project's description", () => {
  it("is measured as it is stored, on one line", () => {
    expect(descriptionProblem("Two\n\nlines")).toBeNull();
    expect(descriptionProblem("x".repeat(DESCRIPTION_MAX) + "\n ")).toBeNull();
    expect(descriptionProblem("x".repeat(DESCRIPTION_MAX + 1))).toMatch(/At most 500/);
  });
});
