/**
 * esbuild bundler invoked by `exuvia/view_publish.py` to pre-bundle an
 * unmodified Exuvia view against the lightweight `exuvia` edge SDK shim.
 *
 * Reads a JSON build config from the file path passed as argv[2] and prints a
 * single JSON summary object to stdout.
 */
import fs from "node:fs";
import path from "node:path";
import crypto from "node:crypto";
import { createRequire } from "node:module";

const cfgPath = process.argv[2];
if (!cfgPath) {
  console.error("Usage: node build.mjs <config.json>");
  process.exit(1);
}
const cfg = JSON.parse(fs.readFileSync(cfgPath, "utf8"));

const nodeModulesDirs = cfg.nodeModulesDirs || [];
const requireFrom = nodeModulesDirs.length
  ? createRequire(path.join(nodeModulesDirs[0], "_resolve.js"))
  : createRequire(import.meta.url);

let esbuild;
try {
  esbuild = requireFrom("esbuild");
} catch (err) {
  console.error(`Failed to load esbuild from ${nodeModulesDirs.join(", ")}: ${err.message}`);
  process.exit(2);
}

const edgeDir = cfg.edgeDir;
const viewDir = cfg.viewDir;
const viewEntry = path.resolve(viewDir, cfg.viewEntry);
const outAssetsDir = cfg.outAssetsDir;
fs.mkdirSync(outAssetsDir, { recursive: true });

const npmEntries = cfg.npmPackages?.entries || {};
const npmModules = cfg.npmPackages?.modules || {};

const queryMode = cfg.queryMode || "static";
const includeArrow = Boolean(cfg.includeArrow);

/** Virtual plugin wiring `exuvia`, view entry, optional adapters, and esm.sh npm packages. */
const exuviaPlugin = {
  name: "exuvia-edge-view",
  setup(build) {
    // 1. Alias `exuvia` to our lightweight edge SDK shim.
    build.onResolve({ filter: /^exuvia$/ }, () => ({
      path: path.join(edgeDir, "sdk.ts"),
    }));

    // 2. Virtual view entry point.
    build.onResolve({ filter: /^__exuvia_view__$/ }, () => ({
      path: viewEntry,
    }));

    // A view's own files are those in its folder: on a hub, a path out of it leads to other projects.
    // (`C:/…` and `\\…` are paths on Windows; elsewhere they are names in the folder, and pass.)
    build.onResolve({ filter: /^(\.|[\\/]|[a-zA-Z]:|file:)/ }, (args) => {
      if (args.importer !== viewDir && !args.importer.startsWith(viewDir + path.sep)) return null;
      const target = path.relative(viewDir, path.resolve(args.resolveDir, args.path));
      if (!args.path.startsWith("file:") && target !== ".." && !target.startsWith(".." + path.sep) && !path.isAbsolute(target)) return null;
      return { errors: [{ text: `${args.path} is outside the view's folder` }] };
    });

    // 3. Optional Arrow IPC decoder (0 bytes unless needed).
    build.onResolve({ filter: /^__exuvia_arrow__$/ }, () => ({
      path: includeArrow ? path.join(edgeDir, "arrow_decoder.ts") : "__exuvia_arrow_stub__",
      namespace: includeArrow ? "file" : "exuvia-virtual",
    }));

    // 4. Optional dynamic query adapter (0 bytes in static mode).
    build.onResolve({ filter: /^__exuvia_query__$/ }, () => ({
      path: "__exuvia_query__",
      namespace: "exuvia-virtual",
    }));

    build.onLoad({ filter: /^__exuvia_arrow_stub__$/, namespace: "exuvia-virtual" }, () => ({
      contents: "export const decodeArrow = undefined;\n",
      loader: "ts",
    }));

    build.onLoad({ filter: /^__exuvia_query__$/, namespace: "exuvia-virtual" }, () => {
      const resolveDir = edgeDir;
      if (queryMode === "duckdb-wasm") {
        return {
          resolveDir,
          contents: `
            import { runDuckDbQuery } from "./duckdb_adapter.ts";
            export function createDynamicQuery() { return runDuckDbQuery; }
          `,
          loader: "ts",
        };
      }
      if (queryMode === "origin") {
        return {
          resolveDir,
          contents: `
            import { createOriginQuery } from "./origin_adapter.ts";
            export function createDynamicQuery(decodeArrow) { return createOriginQuery(decodeArrow); }
          `,
          loader: "ts",
        };
      }
      if (queryMode === "hybrid") {
        return {
          resolveDir,
          contents: `
            import { runDuckDbQuery } from "./duckdb_adapter.ts";
            import { createOriginQuery } from "./origin_adapter.ts";
            export function createDynamicQuery(decodeArrow) {
              const origin = createOriginQuery(decodeArrow);
              return async (sql, ps, manifest) => {
                if (/\\bst_[a-z0-9_]+\\s*\\(/i.test(sql) || !ps.parquet || !Object.keys(ps.parquet).length) {
                  return origin(sql, ps, manifest);
                }
                try {
                  return await runDuckDbQuery(sql, ps, manifest);
                } catch {
                  return origin(sql, ps, manifest);
                }
              };
            }
          `,
          loader: "ts",
        };
      }
      return {
        contents: "export function createDynamicQuery() { return undefined; }\n",
        loader: "ts",
      };
    });

    // 5. Project npm packages fetched through Exuvia's esm.sh cache (if any).
    build.onResolve({ filter: /.*/ }, (args) => {
      if (args.namespace === "exuvia-npm") {
        let target = args.path;
        if (target.startsWith(".")) {
          const baseDir = path.posix.dirname(args.importer);
          target = path.posix.normalize(path.posix.join(baseDir, target));
        }
        if (npmModules[target] !== undefined) {
          return { path: target, namespace: "exuvia-npm" };
        }
        if (npmEntries[args.path] && npmModules[npmEntries[args.path]] !== undefined) {
          return { path: npmEntries[args.path], namespace: "exuvia-npm" };
        }
        return null;
      }
      if (npmEntries[args.path] && npmModules[npmEntries[args.path]] !== undefined) {
        return { path: npmEntries[args.path], namespace: "exuvia-npm" };
      }
      return null;
    });

    build.onLoad({ filter: /.*/, namespace: "exuvia-npm" }, (args) => {
      const contents = npmModules[args.path];
      const loader = args.path.endsWith(".css") ? "css" : "js";
      return { contents, loader };
    });
  },
};

const result = await esbuild.build({
  entryPoints: [path.join(edgeDir, "entry.tsx")],
  bundle: true,
  format: "esm",
  target: ["es2022"],
  jsx: "automatic",
  minify: true,
  treeShaking: true,
  write: false,
  metafile: true,
  outdir: outAssetsDir,
  entryNames: "app",
  define: {
    "process.env.NODE_ENV": '"production"',
  },
  nodePaths: nodeModulesDirs,
  plugins: [exuviaPlugin],
  // A view's pictures, fonts, sounds and models (VIEW_ASSETS in project.py) are
  // files of their own under assets/, named by their content. The CSS is inlined
  // in index.html, so its url()s and the script's are both relative to the page.
  assetNames: "[name].[hash]",
  publicPath: "./assets",
  loader: {
    ".svg": "dataurl",
    ...Object.fromEntries((cfg.assetSuffixes || []).map((ext) => [ext, "file"])),
  },
});

let jsBytes = Buffer.alloc(0);
let cssText = "";
const assets = [];
for (const out of result.outputFiles || []) {
  if (out.path.endsWith(".js")) {
    jsBytes = Buffer.from(out.contents);
  } else if (out.path.endsWith(".css")) {
    cssText += out.text;
  } else {
    assets.push({ name: path.basename(out.path), contents: out.contents });
  }
}

const jsHash = crypto.createHash("sha256").update(jsBytes).digest("hex").slice(0, 12);
const jsFileName = `app.${jsHash}.js`;
const jsFullPath = path.join(outAssetsDir, jsFileName);

// Clean older app.*.js bundles in assets dir so stale bundles don't accumulate on rebuild,
// and the assets (named by this script: name.HASH.ext) the view no longer uses.
const used = new Set(assets.map((a) => a.name));
const named = (f) => /\.[0-9A-Z]{8}\.[^.]+$/.test(f) && (cfg.assetSuffixes || []).includes(path.extname(f));
for (const existing of fs.readdirSync(outAssetsDir)) {
  if (/^app\.[0-9a-f]+\.js(\.(br|gz))?$/.test(existing) && existing !== jsFileName) {
    fs.unlinkSync(path.join(outAssetsDir, existing));
  } else if (named(existing) && !used.has(existing)) {
    fs.unlinkSync(path.join(outAssetsDir, existing));
  }
}
for (const a of assets) fs.writeFileSync(path.join(outAssetsDir, a.name), a.contents);
fs.writeFileSync(jsFullPath, jsBytes);

const inputs = Object.keys(result.metafile?.inputs || {});
console.log(
  JSON.stringify({
    jsFile: `assets/${jsFileName}`,
    jsBytes: jsBytes.length,
    cssText,
    cssBytes: Buffer.byteLength(cssText, "utf8"),
    inputsCount: inputs.length,
    assets: assets.map((a) => ({ file: `assets/${a.name}`, bytes: a.contents.length })),
    bundledPackages: [...new Set(inputs.map((p) => {
      const m = p.match(/node_modules\/((?:@[^/]+\/)?[^/]+)/);
      return m ? m[1] : null;
    }).filter(Boolean))].sort(),
  }),
);
