/**
 * Evaluates a view's server-compiled Rolldown bundle inside its sandboxed
 * iframe (no browser-side compiler, no network).
 *
 * The server (`exuvia/view_bundle.py`) compiles the view's TSX/TS/JSX/JS/JSON/
 * SVG/assets into a single CommonJS chunk plus extracted CSS (with relative
 * `url()` assets already inlined), a view-only line map for stack traces, and
 * Tier-1 pre-compiled CJS modules for any declared npm packages.
 */
import type { CompiledBundle } from "./protocol";

/** A view bundle that failed to compile or evaluate, with where. */
export class ViewError extends Error {
  file?: string;
  line?: number;
  constructor(message: string, file?: string, line?: number) {
    super(message);
    this.name = "ViewError";
    this.file = file;
    this.line = line;
  }
}

/** What a view's evaluated bundle is called in a stack trace (its sourceURL). */
const FILE_URL = "view:///";
const BUNDLE_NAME = "__bundle__.js";

/**
 * How many lines a browser puts before the body of a `new Function`: its
 * stack traces count from the function's own first line (`function
 * anonymous(...) {`), which engines write on one line or two. Measured once,
 * with a function that throws on the first line of its body.
 */
let wrapperLines: number | null = null;
function lineOffset(): number {
  if (wrapperLines === null) {
    wrapperLines = 0;
    try {
      new Function(`throw new Error("probe");\n//# sourceURL=${FILE_URL}__probe__`)();
    } catch (e) {
      const m = /__probe__:(\d+)/.exec((e as Error).stack ?? "");
      if (m) wrapperLines = Number(m[1]) - 1;
    }
  }
  return wrapperLines;
}

const FRAME_RE = /view:\/\/\/(.+?):(\d+)(?::\d+)?\)?[ \t\r]*(?:\n|$)/g;

/**
 * The view file and line a stack trace names first: its innermost frame in
 * one of the view's own files. When `lineMap` is given (from Rolldown's
 * sourcemap, mapping bundle lines of `__bundle__.js` to `[file, origLine]`
 * for view files only), library frames are skipped automatically.
 */
export function whereOf(
  stack: string | undefined,
  lineMap?: Record<string, [string, number]>,
  offset = lineOffset(),
): { file: string; line: number } | null {
  if (!stack) return null;
  FRAME_RE.lastIndex = 0;
  let m: RegExpExecArray | null;
  while ((m = FRAME_RE.exec(stack)) !== null) {
    const target = m[1];
    const rawLine = Math.max(1, Number(m[2]) - offset);
    if (target === BUNDLE_NAME && lineMap) {
      const mapped = lineMap[String(rawLine)];
      if (mapped) return { file: mapped[0], line: mapped[1] };
      continue;
    }
    if (target !== BUNDLE_NAME) {
      return { file: target, line: rawLine };
    }
  }
  return null;
}

export interface EvaluateOptions {
  bundle: CompiledBundle;
  /** Packages a view may import by bare name, as module objects (`BUILTINS` in runtime.tsx). */
  builtins: Record<string, unknown>;
  /** Called once per imported stylesheet. */
  onCss: (path: string, css: string) => void;
}

type Module = { exports: Record<string, unknown> };

/**
 * Injects the bundle's stylesheets and evaluates its pre-compiled CJS entry
 * chunk, returning its exports object.
 */
export function evaluateBundle({ bundle, builtins, onCss }: EvaluateOptions): Record<string, unknown> {
  if (!bundle.ok) {
    const err = bundle.error;
    throw new ViewError(err?.message || "Failed to compile view.", err?.file ?? undefined, err?.line ?? undefined);
  }
  for (const sheet of bundle.css ?? []) {
    onCss(sheet.path, sheet.source);
  }
  for (const warning of bundle.css_warnings ?? []) {
    console.error(warning);
  }

  const has = (o: object, k: string) => Object.prototype.hasOwnProperty.call(o, k);
  const npm = bundle.npm ?? {};
  const npmCache = new Map<string, Module>();

  const require = (spec: string): unknown => {
    if (has(builtins, spec)) return builtins[spec];
    if (has(npm, spec)) {
      const hit = npmCache.get(spec);
      if (hit) return hit.exports;
      const mod: Module = { exports: {} };
      npmCache.set(spec, mod);
      let fn: (req: unknown, m: Module, exp: unknown) => void;
      try {
        fn = new Function("require", "module", "exports", `${npm[spec]}\n//# sourceURL=npm:///${spec}`) as typeof fn;
      } catch (e) {
        npmCache.delete(spec);
        throw new ViewError(`${spec}: ${(e as Error).message}`);
      }
      try {
        fn(require, mod, mod.exports);
      } catch (e) {
        npmCache.delete(spec);
        if (e instanceof ViewError) throw e;
        const err = new ViewError(e instanceof Error ? e.message : String(e));
        if (e instanceof Error && e.stack) err.stack = e.stack;
        throw err;
      }
      return mod.exports;
    }
    throw new ViewError(`Cannot import "${spec}".`);
  };

  const mod: Module = { exports: {} };
  let fn: (req: unknown, m: Module, exp: unknown) => void;
  try {
    fn = new Function("require", "module", "exports", `${bundle.code}\n//# sourceURL=${FILE_URL}${BUNDLE_NAME}`) as typeof fn;
  } catch (e) {
    throw new ViewError((e as Error).message);
  }
  try {
    fn(require, mod, mod.exports);
  } catch (e) {
    if (e instanceof ViewError) throw e;
    const stack = e instanceof Error ? e.stack : undefined;
    const at = whereOf(stack, bundle.line_map);
    const err = new ViewError(e instanceof Error ? e.message : String(e), at?.file, at?.line);
    if (stack) err.stack = stack;
    throw err;
  }
  return mod.exports;
}
