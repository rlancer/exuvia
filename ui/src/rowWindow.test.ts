import { describe, expect, it } from "vitest";
import { columnChars, pagesFor, pagesToDrop, rowWindow, sizedWindow, windowWith } from "./rowWindow";

describe("sizedWindow", () => {
  // 100 rows, every third one a line taller (a description).
  const heights = Array.from({ length: 100 }, (_, i) => (i % 3 === 0 ? 85 : 65));
  const sum = (a: number[]) => a.reduce((x, y) => x + y, 0);
  const at = (scrollTop: number, viewport = 400) => sizedWindow({ heights, scrollTop, viewport, overscan: 2 });

  it("draws the rows in view and the overscan, with the rest as space of their real height", () => {
    const w = at(0);
    expect(w.start).toBe(0);
    // 0..399 px: rows 0-5 (85+65+65+85+65+65 = 430 reaches past 400), then 2 more.
    expect(w.end).toBe(8);
    expect(w.padTop).toBe(0);
    expect(w.padTop + sum(heights.slice(w.start, w.end)) + w.padBottom).toBe(sum(heights));
  });

  it("follows the scroll, keeping the list's full height", () => {
    const top = sum(heights.slice(0, 40)) + 10; // 10 px into row 40
    const w = at(top);
    expect(w.start).toBe(38);
    expect(w.padTop).toBe(sum(heights.slice(0, 38)));
    expect(w.end).toBeGreaterThan(40);
    expect(w.padTop + sum(heights.slice(w.start, w.end)) + w.padBottom).toBe(sum(heights));
  });

  it("ends at the last row, and copes with a scroll past the end or above the start", () => {
    const past = at(1e7);
    expect(past.end).toBe(100);
    expect(past.start).toBe(97);
    expect(past.padBottom).toBe(0);
    expect(at(-50).start).toBe(0);
    expect(sizedWindow({ heights: [], scrollTop: 0, viewport: 400 })).toEqual({ start: 0, end: 0, padTop: 0, padBottom: 0 });
  });

  it("draws every row of a list shorter than the view", () => {
    expect(sizedWindow({ heights: [65, 85, 65], scrollTop: 0, viewport: 900 })).toEqual({ start: 0, end: 3, padTop: 0, padBottom: 0 });
  });
});

describe("windowWith", () => {
  const heights = Array.from({ length: 100 }, (_, i) => (i % 3 === 0 ? 85 : 65));
  const sum = (a: number[]) => a.reduce((x, y) => x + y, 0);
  const w = sizedWindow({ heights, scrollTop: sum(heights.slice(0, 40)), viewport: 400, overscan: 2 });

  it("grows the window by the row past its end or before its start, keeping the list's full height", () => {
    const after = windowWith(w, w.end, heights);
    expect(after).toMatchObject({ start: w.start, end: w.end + 1, padTop: w.padTop });
    expect(after.padTop + sum(heights.slice(after.start, after.end)) + after.padBottom).toBe(sum(heights));
    const before = windowWith(w, w.start - 1, heights);
    expect(before).toMatchObject({ start: w.start - 1, end: w.end, padBottom: w.padBottom });
    expect(before.padTop + sum(heights.slice(before.start, before.end)) + before.padBottom).toBe(sum(heights));
  });

  it("leaves a window that has the row already as it is, and stays inside the list", () => {
    expect(windowWith(w, w.start, heights)).toBe(w);
    expect(windowWith(w, w.end - 1, heights)).toBe(w);
    expect(windowWith(w, 1000, heights)).toMatchObject({ end: 100, padBottom: 0 });
    expect(windowWith(w, -5, heights)).toMatchObject({ start: 0, padTop: 0 });
  });
});

describe("rowWindow", () => {
  const at = (scrollTop: number, total = 1000) => rowWindow({ scrollTop, viewport: 300, rowHeight: 30, total, overscan: 5 });

  it("draws the rows in view and a few on each side", () => {
    expect(at(0)).toEqual({ start: 0, end: 15, padTop: 0, padBottom: 985 * 30 });
    expect(at(3000)).toEqual({ start: 95, end: 115, padTop: 95 * 30, padBottom: 885 * 30 });
  });

  it("stands for every row it does not draw", () => {
    for (const top of [0, 17, 4000, 29_700, 99_999]) {
      const w = at(top);
      expect(w.padTop + (w.end - w.start) * 30 + w.padBottom).toBe(1000 * 30);
    }
  });

  it("ends at the last row", () => {
    expect(at(1000 * 30 - 300)).toMatchObject({ start: 985, end: 1000, padBottom: 0 });
    expect(at(1e9)).toMatchObject({ end: 1000, padBottom: 0 });
  });

  it("draws nothing of no rows, and all of a few", () => {
    expect(at(0, 0)).toEqual({ start: 0, end: 0, padTop: 0, padBottom: 0 });
    expect(at(0, 3)).toEqual({ start: 0, end: 3, padTop: 0, padBottom: 0 });
  });

  describe("past the tallest a browser lays out", () => {
    const total = 10_000_000;
    const maxHeight = 1_000_000;
    const big = (scrollTop: number) => rowWindow({ scrollTop, viewport: 300, rowHeight: 30, total, overscan: 5, maxHeight });

    it("is never taller than that", () => {
      for (const top of [0, 1234, 500_000, maxHeight - 300]) {
        const w = big(top);
        expect(w.padTop + (w.end - w.start) * 30 + w.padBottom).toBe(maxHeight);
      }
    });

    it("starts at the first row and reaches the last", () => {
      expect(big(0)).toMatchObject({ start: 0, padTop: 0 });
      expect(big(maxHeight - 300)).toMatchObject({ end: total, padBottom: 0 });
    });

    it("puts the first row in view where the area is scrolled to", () => {
      const w = big(500_000);
      // Half way down: the row half way through, five rows of overscan over it.
      expect(w.start + 5).toBe(Math.round((500_000 / (maxHeight - 300)) * (total - 10)));
      expect(w.padTop).toBe(500_000 - 5 * 30);
    });
  });
});

describe("pagesFor", () => {
  it("names the pages that hold a range of rows", () => {
    expect(pagesFor(0, 30, 500)).toEqual([0]);
    expect(pagesFor(490, 510, 500)).toEqual([0, 1]);
    expect(pagesFor(500, 1000, 500)).toEqual([1]);
    expect(pagesFor(5, 5, 500)).toEqual([]);
  });
});

describe("pagesToDrop", () => {
  it("drops nothing while few are held", () => {
    expect(pagesToDrop([0, 1, 2], 1, 1, 3)).toEqual([]);
  });

  it("drops the pages furthest from the ones in view", () => {
    expect(pagesToDrop([0, 1, 7, 8, 9, 40], 8, 9, 3).sort((a, b) => a - b)).toEqual([0, 1, 40]);
  });
});

describe("columnChars", () => {
  it("only ever widens a column, up to the cap", () => {
    const first = columnChars([["ab", 1], ["abcd", 22]], String, [], 10);
    expect(first).toEqual([4, 2]);
    expect(columnChars([["a", 333], ["x".repeat(50), 1]], String, first, 10)).toEqual([10, 3]);
  });
});
