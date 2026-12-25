import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "vitest";

/**
 * StyleX names a class by what it sets, and the app's layer comes after
 * Astryx's: `outlineStyle: { default: "none", … }` anywhere in the app
 * writes the class a list's row, among others, falls back to when it is not
 * focused, over the rule that draws its focus ring. `default: null` says the
 * same of the app's own element and takes nothing from Astryx's.
 */
test("no style of the app's turns off Astryx's focus rings", () => {
  const files = (readdirSync(__dirname, { recursive: true }) as string[]).filter((f) => /\.tsx?$/.test(f) && !/\.test\.tsx?$/.test(f));
  const bad = files.filter((f) => /outlineStyle:\s*(\{\s*default:\s*)?"none"/.test(readFileSync(join(__dirname, f), "utf8")));
  expect(bad).toEqual([]);
});
