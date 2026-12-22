/**
 * The module system of a view, run inside its iframe: compiles each file of
 * the view with Sucrase (TypeScript + JSX → CommonJS) on first `require` and
 * evaluates it. No bundler, no network: a view can import
 *
 *  - its own files by relative path (`./Chart`, `../lib/format.ts`); the
 *    extension may be left out, and `./dir` finds `./dir/index.tsx`;
 *  - `.css` files (injected as a <style>), `.json` (the parsed value) and
 *    `.svg` (a data: URL string);
 *  - its pictures, fonts, sounds and models (assets.ts), each a data: URL
 *    string: how the server sends them. A `.css` file names one, or an
 *    `.svg`, as `url("./jost.woff2")`;
 *  - the packages the runtime ships, by bare name (`BUILTINS` in runtime.tsx);
 *  - the npm packages in the project's package.json, by bare name: the page
 *    sends the modules each is made of (`PackageModules`, from
 *    `GET /api/views/{name}/packages`), keyed by their path on the CDN
 *    (`/recharts@2.15.0/...`). Their imports of each other are those paths;
 *    their imports of the runtime's packages stay bare and get the same copy.
 */
import { transform } from "sucrase";
import { isAsset } from "./assets";
import { NO_PACKAGES, type PackageModules } from "./protocol";

const CODE = [".tsx", ".ts", ".jsx", ".js"];
const RESOLVE = [...CODE, ".json", ".css", ".svg"];

/** A file that failed to compile or evaluate, with where. */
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

/** What a view's file is called in a stack trace (its sourceURL). */
const FILE_URL = "view:///";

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

/**
 * The view file and line a stack trace names first: its innermost frame in
 * one of the view's own files. Sucrase keeps every line where it was, so a
 * line of the compiled code is the same line of the file.
 */
export function whereOf(stack: string | undefined, offset = lineOffset()): { file: string; line: number } | null {
  if (!stack) return null;
  const at = stack.indexOf(FILE_URL);
  if (at < 0) return null;
  const m = /^(.+?):(\d+)(?::\d+)?\)?[ \t\r]*(?:\n|$)/.exec(stack.slice(at + FILE_URL.length));
  if (!m) return null;
  return { file: m[1], line: Math.max(1, Number(m[2]) - offset) };
}

function normalize(parts: string[]): string | null {
  const out: string[] = [];
  for (const p of parts) {
    if (p === "" || p === ".") continue;
    if (p === "..") {
      if (!out.length) return null; // above the view folder
      out.pop();
    } else out.push(p);
  }
  return out.join("/");
}

function dirname(path: string): string {
  const i = path.lastIndexOf("/");
  return i < 0 ? "" : path.slice(0, i);
}

/** The view file `spec` (a relative import in `from`) names, or null. */
export function resolveImport(from: string, spec: string, files: Record<string, string>): string | null {
  if (!spec.startsWith("./") && !spec.startsWith("../")) return null;
  const base = normalize([...dirname(from).split("/"), ...spec.split("/")]);
  if (base === null) return null;
  const has = (p: string) => Object.prototype.hasOwnProperty.call(files, p);
  if (base && has(base)) return base;
  for (const ext of RESOLVE) if (has(base + ext)) return base + ext;
  for (const ext of CODE) if (has(`${base ? base + "/" : ""}index${ext}`)) return `${base ? base + "/" : ""}index${ext}`;
  return null;
}

const svgUrl = (source: string) => `data:image/svg+xml;charset=utf-8,${encodeURIComponent(source)}`;

/** A CSS comment (left alone), or a `url()`: its quote and address, or its bare address. */
const CSS_URL = /\/\*[\s\S]*?\*\/|url\(\s*(?:(["'])([\s\S]*?)\1|([^\s"')]+))\s*\)/gi;

/** The CSS of view file `path` with each `url()` of a file of the view as its
 * data: URL. Other addresses stay as they are; `onMissing` hears of a
 * relative one that names no picture or font of the view. */
export function inlineUrls(path: string, css: string, files: Record<string, string>, onMissing: (spec: string) => void): string {
  return css.replace(CSS_URL, (whole: string, _quote: string | undefined, quoted: string | undefined, plain: string | undefined) => {
    const spec = quoted ?? plain;
    if (!spec || /^(?:[a-z][a-z0-9+.-]*:|\/|#)/i.test(spec)) return whole;
    const [name] = spec.split(/[?#]/);
    // As the bundler of a published view reads it: `jost.woff2` is `./jost.woff2`.
    const file = resolveImport(path, name.startsWith(".") ? name : `./${name}`, files);
    if (file && isAsset(file)) return `url("${files[file]}")`;
    if (file?.endsWith(".svg")) return `url("${svgUrl(files[file])}")`;
    onMissing(spec);
    return whole;
  });
}

export function isBare(spec: string): boolean {
  return !spec.startsWith(".") && !spec.startsWith("/");
}

/** The package a bare import names: `lodash-es` for `lodash-es/debounce`, `@tanstack/react-table`. */
export function packageOf(spec: string): string {
  const parts = spec.split("/");
  return spec.startsWith("@") ? parts.slice(0, 2).join("/") : parts[0];
}

/** An npm module's id (a path on the CDN), as opposed to a file of the view. */
export const isPackageModule = (id: string) => id.startsWith("/");

/** The module id an import inside the npm module `from` names (`/x.mjs`, `./x.mjs`). */
export function resolvePackageImport(from: string, spec: string): string {
  if (spec.startsWith("/")) return spec;
  const u = new URL(spec, `https://cdn.invalid${from}`);
  return u.pathname + u.search;
}

/** One file → CommonJS source. An npm module is JavaScript already built
 * for the browser: only its imports are rewritten. */
export function compile(path: string, source: string): string {
  const pkg = isPackageModule(path);
  const ext = path.slice(path.lastIndexOf("."));
  const transforms: ("typescript" | "jsx" | "imports")[] =
    pkg ? ["imports"]
    : ext === ".tsx" ? ["typescript", "jsx", "imports"]
    : ext === ".ts" ? ["typescript", "imports"]
    : ["jsx", "imports"];
  // A module is evaluated as a function body, where import.meta does not parse.
  if (pkg) source = source.replace(/\bimport\.meta\b/g, "__importMeta");
  try {
    return transform(source, {
      transforms,
      filePath: path,
      jsxRuntime: "automatic",
      production: true,
      disableESTransforms: true,
    }).code;
  } catch (e) {
    const message = e instanceof Error ? e.message : String(e);
    // Sucrase says where: `loc` is the line and column of what it could not parse.
    const line = (e as { loc?: { line?: unknown } }).loc?.line;
    throw pkg ? new ViewError(`${path}: ${message}`) : new ViewError(message, path, typeof line === "number" ? line : undefined);
  }
}

export interface LoaderOptions {
  files: Record<string, string>;
  /** Packages a view may import by bare name, as module objects. */
  builtins: Record<string, unknown>;
  /** The project's npm packages the view imports. */
  packages?: PackageModules;
  /** Called once per imported .css file. */
  onCss: (path: string, css: string) => void;
}

type Module = { exports: Record<string, unknown> };

/** A `require` over the view's files. Each module is compiled and evaluated
 * once; a cycle sees the partly-filled exports, as in CommonJS. */
export function createLoader({ files, builtins, onCss, packages = NO_PACKAGES }: LoaderOptions): (path: string) => Record<string, unknown> {
  const cache = new Map<string, Module>();
  const has = (o: object, k: string) => Object.prototype.hasOwnProperty.call(o, k);

  /** A bare import in `path`: a package the runtime ships, then one of the project's npm packages. */
  const bare = (spec: string, path: string): unknown => {
    if (has(builtins, spec)) return builtins[spec];
    if (has(packages.entries, spec)) return load(packages.entries[spec]);
    if (isPackageModule(path))
      throw new ViewError(`The npm module ${path} imports "${spec}", which was not loaded: import "${spec}" in the view too.`);
    if (has(packages.errors, spec)) throw new ViewError(packages.errors[spec], path);
    const name = packageOf(spec);
    // The package list could not be read (a bad package.json, the server): say so, not that it is missing.
    if (packages.declared.includes(name) || packages.error)
      throw new ViewError(`Cannot import "${spec}": ${packages.error ?? `the modules of ${name} were not loaded`}.`, path);
    if (spec.includes(":"))
      throw new ViewError(`Cannot import "${spec}": a view runs in the browser, which has no ${spec.split(":")[0]}: modules.`, path);
    if (Object.keys(builtins).some((b) => packageOf(b) === name))
      throw new ViewError(
        `Cannot import "${spec}": the views runtime has ${name} but not that part of it; a view can import ` +
          `its own files and: ${Object.keys(builtins).join(", ")}.`,
        path,
      );
    throw new ViewError(
      `Cannot import "${spec}": ${name} is not in the project's package.json. Add it under Packages (npm, for views); ` +
        `without it, a view can import its own files and: ${Object.keys(builtins).join(", ")}.`,
      path,
    );
  };

  const load = (path: string): Record<string, unknown> => {
    const hit = cache.get(path);
    if (hit) return hit.exports;
    const pkg = isPackageModule(path);
    const source = pkg ? packages.modules[path] : files[path];
    if (source === undefined) throw pkg ? new ViewError(`The npm module ${path} was not loaded.`) : new ViewError(`No file ${path} in this view.`, path);
    const mod: Module = { exports: {} };
    cache.set(path, mod);
    if (path.endsWith(".css")) {
      onCss(path, pkg ? source : inlineUrls(path, source, files, (spec) => console.error(`url("${spec}") in ${path} names no picture or font of this view.`)));
      return mod.exports;
    }
    if (path.endsWith(".json")) {
      try {
        mod.exports = { __esModule: true, default: JSON.parse(source) } as Record<string, unknown>;
      } catch (e) {
        throw new ViewError(`Invalid JSON: ${(e as Error).message}`, path);
      }
      return mod.exports;
    }
    if (path.endsWith(".svg")) {
      mod.exports = { __esModule: true, default: svgUrl(source) };
      return mod.exports;
    }
    if (!pkg && isAsset(path)) {
      mod.exports = { __esModule: true, default: source };
      return mod.exports;
    }
    if (!pkg && !CODE.some((ext) => path.endsWith(ext))) throw new ViewError(`Cannot import ${path}.`, path);
    const code = compile(path, source);
    const require = (spec: string): unknown => {
      if (isBare(spec)) return bare(spec, path);
      if (pkg) return load(resolvePackageImport(path, spec));
      const target = resolveImport(path, spec, files);
      if (target === null) throw new ViewError(`Cannot find "${spec}" from ${path}.`, path);
      return load(target);
    };
    // An error in an npm module points at no file of the view; its message names the module.
    const file = pkg ? undefined : path;
    let fn: (require: unknown, module: Module, exports: unknown, importMeta: unknown) => void;
    try {
      // The sourceURL names the file in stack traces and the browser's devtools.
      const url = pkg ? `npm://${path}` : `${FILE_URL}${path}`;
      fn = new Function("require", "module", "exports", "__importMeta", `${code}\n//# sourceURL=${url}`) as typeof fn;
    } catch (e) {
      throw new ViewError(pkg ? `${path}: ${(e as Error).message}` : (e as Error).message, file);
    }
    try {
      fn(require, mod, mod.exports, { url: `https://cdn.invalid${path}` });
    } catch (e) {
      cache.delete(path);
      if (e instanceof ViewError) throw e;
      const stack = e instanceof Error ? e.stack : undefined;
      // The line of this file the stack names, when it is this file that threw.
      const at = whereOf(stack);
      const err = new ViewError(e instanceof Error ? e.message : String(e), file, at && at.file === file ? at.line : undefined);
      if (stack) err.stack = stack;
      throw err;
    }
    return mod.exports;
  };

  return load;
}
