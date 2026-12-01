import { describe, expect, test } from "vitest";
import type { Post } from "./api";
import { byDay, hiddenText, paramsText, triggerText } from "./timelinePosts";

const post = (id: string, at: Date): Post => ({
  id, run_id: "r", node: "n", seq: 0, trigger: "schedule", params: {}, started_by: null,
  created_at: at.getTime() / 1000, markdown: "x", by_hand: false, view: null,
});

describe("byDay", () => {
  test("groups posts by local day, today and yesterday named", () => {
    const now = new Date(2026, 11, 1, 20, 0);
    const days = byDay(
      [
        post("a", new Date(2026, 11, 1, 18, 2)),
        post("b", new Date(2026, 11, 1, 17, 4)),
        post("c", new Date(2026, 10, 30, 18, 1)),
        post("d", new Date(2026, 10, 27, 18, 0)),
        post("e", new Date(2025, 10, 27, 18, 0)),
      ],
      now,
    );
    expect(days.map((d) => d.posts.map((p) => p.id))).toEqual([["a", "b"], ["c"], ["d"], ["e"]]);
    expect(days[0].label.startsWith("Today · ")).toBe(true);
    expect(days[1].label.startsWith("Yesterday · ")).toBe(true);
    expect(days[2].label.startsWith("Today") || days[2].label.startsWith("Yesterday")).toBe(false);
    expect(days[3].label).toContain("2025");
    expect(days[2].label).not.toContain("2026");
  });
  test("nothing is no days", () => expect(byDay([])).toEqual([]));
});

test("triggers read as words", () => {
  expect(triggerText("schedule")).toBe("scheduled");
  expect(triggerText("manual")).toBe("by hand");
  expect(triggerText("backfill")).toBe("replay");
  expect(triggerText("something_new")).toBe("something_new");
});

test("the hidden note", () => {
  expect(hiddenText(0)).toBeNull();
  expect(hiddenText(1)).toContain("1 post from");
  expect(hiddenText(3)).toContain("3 posts from");
});

test("a run's parameters in a line", () => {
  expect(paramsText({})).toBeNull();
  expect(paramsText(null)).toBeNull();
  expect(paramsText({ as_of: "2026-11-25" })).toBe("as_of=2026-11-25");
  expect(paramsText({ as_of: "2026-11-25", top: 5, live: true })).toBe("as_of=2026-11-25, top=5, live=true");
});
