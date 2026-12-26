import { expect, test } from "vitest";
import { rowsText, sinceText } from "./shownWords";

const rows = (n: number) => Array.from({ length: n }, () => [1]);

test("a table says how many rows it has, and when it has more", () => {
  expect(rowsText({ rows: [], truncated: false })).toBe("No rows");
  expect(rowsText({ rows: rows(1), truncated: false })).toBe("1 row");
  expect(rowsText({ rows: rows(5000), truncated: true })).toBe("The first 5,000 rows");
});

test("the figures say which ones they are only where there are newer ones", () => {
  const at = Date.now() / 1000 - 3 * 86400;
  expect(sinceText({ changed: [], gone: [] }, at, false)).toBeNull();
  expect(sinceText({ changed: ["sales"], gone: [] }, at, false)).toBe("As of 3d ago; sales has changed since");
  expect(sinceText({ changed: ["a", "b", "c"], gone: [] }, at, false)).toBe("As of 3d ago; a and 2 more have changed since");
  expect(sinceText({ changed: ["sales"], gone: [] }, at, true)).toBe("The current figures");
  expect(sinceText({ changed: [], gone: [], edited: false }, at, false)).toBeNull();
  expect(sinceText({ changed: ["sales"], gone: [], edited: true }, at, false)).toBe("As of 3d ago; the view and sales have changed since");
  expect(sinceText({ changed: [], gone: [], edited: true }, at, true)).toBe("The current version");
  expect(sinceText({ changed: ["sales"], gone: ["sales"] }, at, false)).toBe("The output this was drawn from is no longer kept (sales)");
});
