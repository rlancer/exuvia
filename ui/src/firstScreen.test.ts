import { existsSync, readFileSync, statSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { describe, expect, it } from "vitest";

/**
 * The workbench's first download (App.tsx and what it imports statically)
 * draws the canvas, the overview and the agent: no editor. CodeMirror comes
 * with the lazy pieces that show one (the inspector, a helper, the docs, the
 * history, the overview's query box), so a static import that pulls it back
 * in is caught here rather than in the size of the build.
 */

const SRC = resolve(__dirname);
const EDITOR = /^(@codemirror\/|@uiw\/react-codemirror$)/;

/** A module's static imports (not `import()`, not `import type`). */
function staticImports(file: string): string[] {
  const text = readFileSync(file, "utf8");
  const out: string[] = [];
  for (const m of text.matchAll(/^import\s+(?!type\b)(?:[^"';]*?\sfrom\s+)?["']([^"']+)["']/gm)) out.push(m[1]);
  return out;
}

function resolveLocal(from: string, spec: string): string | null {
  const base = join(dirname(from), spec);
  for (const f of [base, `${base}.ts`, `${base}.tsx`, join(base, "index.ts"), join(base, "index.tsx")]) {
    if (existsSync(f) && statSync(f).isFile()) return f;
  }
  return null;
}

/** Every editor package reached from `entry` by static imports, with the chain that reaches it. */
function editorImports(entry: string): string[] {
  const seen = new Set<string>();
  const found: string[] = [];
  const walk = (file: string, chain: string[]) => {
    if (seen.has(file)) return;
    seen.add(file);
    for (const spec of staticImports(file)) {
      if (spec.startsWith(".")) {
        const next = resolveLocal(file, spec);
        if (next) walk(next, [...chain, next.slice(SRC.length + 1)]);
      } else if (EDITOR.test(spec)) found.push(`${[...chain, spec].join(" -> ")}`);
    }
  };
  walk(entry, [entry.slice(SRC.length + 1)]);
  return found;
}

describe("the workbench's first download", () => {
  it("has no code editor in it", () => {
    expect(editorImports(join(SRC, "App.tsx"))).toEqual([]);
  });

  it("is what the check walks: the lazy pieces do have one", () => {
    expect(editorImports(join(SRC, "Inspector.tsx")).length).toBeGreaterThan(0);
  });
});
