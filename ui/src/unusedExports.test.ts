/**
 * No exported value that nothing uses (#416). `tsc` with noUnusedLocals does
 * not look at exports, so a function kept only for its test, or an icon no
 * screen draws, stayed. This reads the app as `tsc` does (tsconfig.json, the
 * vite config included) and lists every exported value under src/ that no
 * file other than a test refers to, not even its own. Types are left out: a
 * type exported beside the function that takes it is part of its signature.
 *
 * An export meant for a test only is fine where its doc comment starts
 * "For tests". A module read by something other than the app's code lists
 * all of its exports as used: OUTSIDE below.
 */
import path from "node:path";
import ts from "typescript";
import { describe, expect, it } from "vitest";

const ROOT = path.resolve(__dirname, "..");

/** Modules whose exports are read from outside the app's own code. */
const OUTSIDE = [
  // `bun run theme` (astryx theme build) reads the theme from it.
  "src/theme/exuviaTheme.ts",
];

function unusedExports(): string[] {
  const read = ts.readConfigFile(path.join(ROOT, "tsconfig.json"), ts.sys.readFile);
  const cfg = ts.parseJsonConfigFileContent(read.config, ts.sys, ROOT);
  // Our own modules alone: who uses an export shows in them, and reading and
  // checking every package's typings took most of a minute on a busy machine.
  const options: ts.CompilerOptions = { ...cfg.options, noLib: true, types: [] };
  const host = ts.createCompilerHost(options);
  host.resolveModuleNameLiterals = (specs, from) =>
    specs.map((s) => (s.text.startsWith(".") ? ts.resolveModuleName(s.text, from, options, host) : { resolvedModule: undefined }));
  const program = ts.createProgram(cfg.fileNames, options, host);
  const checker = program.getTypeChecker();
  const isTest = (f: string) => /\.test\.tsx?$/.test(f);
  const ours = program.getSourceFiles().filter((f) => !f.isDeclarationFile && !f.fileName.includes("/node_modules/"));
  const target = (s: ts.Symbol) => (s.flags & ts.SymbolFlags.Alias ? checker.getAliasedSymbol(s) : s);
  const used = new Set<ts.Symbol>();
  const useAll = (spec: ts.Expression) => {
    const mod = checker.getSymbolAtLocation(spec);
    if (mod) for (const e of checker.getExportsOfModule(mod)) used.add(target(e));
  };
  for (const sf of ours) {
    if (isTest(sf.fileName)) continue;
    const visit = (n: ts.Node): void => {
      if (ts.isIdentifier(n)) {
        const s = checker.getSymbolAtLocation(n);
        if (s && !s.declarations?.some((d) => (d as ts.NamedDeclaration).name === n)) used.add(target(s));
      }
      // `import * as m`, `export * from`, and `import("./m")`: any export of the module may be read off it.
      if (ts.isImportDeclaration(n) && n.importClause?.namedBindings && ts.isNamespaceImport(n.importClause.namedBindings)) useAll(n.moduleSpecifier);
      if (ts.isExportDeclaration(n) && !n.exportClause && n.moduleSpecifier) useAll(n.moduleSpecifier);
      if (ts.isCallExpression(n) && n.expression.kind === ts.SyntaxKind.ImportKeyword && n.arguments[0]) useAll(n.arguments[0]);
      n.forEachChild(visit);
    };
    visit(sf);
  }
  const found: string[] = [];
  for (const sf of ours) {
    const rel = path.relative(ROOT, sf.fileName).split(path.sep).join("/");
    if (isTest(sf.fileName) || !rel.startsWith("src/") || OUTSIDE.includes(rel)) continue;
    const mod = checker.getSymbolAtLocation(sf);
    if (!mod) continue;
    for (const e of checker.getExportsOfModule(mod)) {
      const t = target(e);
      if (!(t.flags & ts.SymbolFlags.Value) || used.has(t)) continue;
      const doc = ts.displayPartsToString(t.getDocumentationComment(checker));
      if (doc.startsWith("For tests")) continue;
      found.push(`${rel}: ${e.name}`);
    }
  }
  return found.sort();
}

describe("exports", () => {
  it("are each used by something other than a test", () => {
    expect(unusedExports()).toEqual([]);
  }, 60_000);
});
