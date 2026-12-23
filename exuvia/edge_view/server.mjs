/**
 * Minimal zero-dependency static edge server for published Exuvia views (#638).
 *
 * Compatible with Cloud Run source deploys (`--no-build --base-image=nodejs22`)
 * as well as standalone Node 22+ hosting. Serves pre-compressed `.br` and `.gz`
 * sidecars with `immutable` caching on content-addressed `/assets/*` and `/data/*`
 * and ETag / 304 revalidation on `index.html` and `manifest.json`.
 */
import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import crypto from "node:crypto";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const DIST_DIR = path.resolve(process.env.EXUVIA_STATIC_DIR || path.join(HERE, "dist"));
const PORT = Number(process.env.PORT || 8080);
const HOST = process.env.HOST || "0.0.0.0";

const MIME = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".arrow": "application/vnd.apache.arrow.stream",
  ".parquet": "application/vnd.apache.parquet",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".webp": "image/webp",
  ".avif": "image/avif",
  ".gif": "image/gif",
  ".woff2": "font/woff2",
  ".mp3": "audio/mpeg",
  ".glb": "model/gltf-binary",
  ".ico": "image/x-icon",
  ".wasm": "application/wasm",
  ".txt": "text/plain; charset=utf-8",
};

const IMMUTABLE_CC = "public, max-age=31536000, immutable";
const REVALIDATE_CC = "public, max-age=0, must-revalidate";

/** Cache weak ETags by (filepath, mtimeMs, size) so data-only refreshes update automatically. */
const etagCache = new Map();

function computeEtag(filePath, stat) {
  const cached = etagCache.get(filePath);
  if (cached && cached.mtimeMs === stat.mtimeMs && cached.size === stat.size) return cached.etag;
  const hash = crypto.createHash("sha256").update(fs.readFileSync(filePath)).digest("hex").slice(0, 16);
  const etag = `W/"${hash}"`;
  etagCache.set(filePath, { mtimeMs: stat.mtimeMs, size: stat.size, etag });
  return etag;
}

function etagMatches(header, etag) {
  if (!header) return false;
  if (header.trim() === "*") return true;
  const bare = etag.replace(/^W\//, "");
  return header.split(",").some((t) => t.trim().replace(/^W\//, "") === bare);
}

function safeResolve(urlPath) {
  let decoded;
  try {
    decoded = decodeURIComponent(urlPath);
  } catch {
    return null;
  }
  if (decoded.includes("\0")) return null;
  const clean = decoded === "/" ? "/index.html" : decoded;
  const full = path.resolve(DIST_DIR, "." + clean);
  if (full !== DIST_DIR && !full.startsWith(DIST_DIR + path.sep)) return null;
  return full;
}

function pickEncoding(reqHeaders, filePath) {
  const ae = String(reqHeaders["accept-encoding"] || "");
  if (/\bbr\b/i.test(ae) && fs.existsSync(filePath + ".br")) {
    return { path: filePath + ".br", encoding: "br" };
  }
  if (/\bgzip\b/i.test(ae) && fs.existsSync(filePath + ".gz")) {
    return { path: filePath + ".gz", encoding: "gzip" };
  }
  return { path: filePath, encoding: null };
}

function isImmutablePath(urlPath) {
  return urlPath.startsWith("/assets/") || urlPath.startsWith("/data/");
}

const server = http.createServer((req, res) => {
  const method = req.method || "GET";
  if (method !== "GET" && method !== "HEAD") {
    res.writeHead(405, { Allow: "GET, HEAD" });
    res.end();
    return;
  }

  const reqUrl = new URL(req.url || "/", "http://localhost");
  const urlPath = reqUrl.pathname;

  if (urlPath === "/healthz") {
    res.writeHead(200, { "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store" });
    res.end(method === "HEAD" ? undefined : "ok\n");
    return;
  }

  // Never serve pre-compressed sidecar files directly by .br/.gz extension.
  if (urlPath.endsWith(".br") || urlPath.endsWith(".gz")) {
    res.writeHead(404);
    res.end();
    return;
  }

  const target = safeResolve(urlPath);
  if (!target) {
    res.writeHead(400);
    res.end();
    return;
  }

  let stat;
  try {
    stat = fs.statSync(target);
  } catch {
    res.writeHead(404, { "Content-Type": "text/plain; charset=utf-8" });
    res.end(method === "HEAD" ? undefined : "Not found\n");
    return;
  }
  if (!stat.isFile()) {
    res.writeHead(404);
    res.end();
    return;
  }

  const ext = path.extname(target).toLowerCase();
  const contentType = MIME[ext] || "application/octet-stream";
  const immutable = isImmutablePath(urlPath);
  const chosen = pickEncoding(req.headers, target);
  const chosenStat = chosen.path === target ? stat : fs.statSync(chosen.path);

  const headers = {
    "Content-Type": contentType,
    "Cache-Control": immutable ? IMMUTABLE_CC : REVALIDATE_CC,
    "Vary": "Accept-Encoding",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
  };
  if (chosen.encoding) headers["Content-Encoding"] = chosen.encoding;

  if (!immutable) {
    const etag = computeEtag(target, stat);
    headers["ETag"] = etag;
    if (etagMatches(req.headers["if-none-match"], etag)) {
      res.writeHead(304, headers);
      res.end();
      return;
    }
  }

  headers["Content-Length"] = String(chosenStat.size);
  res.writeHead(200, headers);
  if (method === "HEAD") {
    res.end();
    return;
  }
  const stream = fs.createReadStream(chosen.path);
  stream.on("error", () => {
    if (!res.headersSent) res.writeHead(500);
    res.end();
  });
  stream.pipe(res);
});

server.listen(PORT, HOST, () => {
  console.log(`exuvia edge view listening on http://${HOST}:${PORT} (root: ${DIST_DIR})`);
});

for (const sig of ["SIGTERM", "SIGINT"]) {
  process.on(sig, () => {
    server.close(() => process.exit(0));
  });
}
