import { readdirSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const SRC = fileURLToPath(new URL(".", import.meta.url));
const MODULE = /\.(ts|tsx|js|jsx|mts|mjs)$/;

/** Every module under src/, without its extension, relative to src/. */
function modules(dir: string, prefix = ""): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = prefix + entry.name;
    if (entry.isDirectory()) return modules(join(dir, entry.name), `${path}/`);
    return MODULE.test(entry.name) ? [path.replace(MODULE, "")] : [];
  });
}

describe("module names", () => {
  // On a case-insensitive filesystem (Windows, macOS) `./Host` can resolve
  // to host.ts rather than Host.tsx, and the build fails there (#481).
  it("no two modules differ only in case", () => {
    const byLower = new Map<string, Set<string>>();
    for (const name of modules(SRC)) {
      const key = name.toLowerCase();
      byLower.set(key, (byLower.get(key) ?? new Set()).add(name));
    }
    const clashes = [...byLower.values()].filter((names) => names.size > 1).map((names) => [...names].sort());
    expect(clashes).toEqual([]);
  });
});
