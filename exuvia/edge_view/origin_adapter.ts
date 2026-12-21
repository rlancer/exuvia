/**
 * Edge-cached origin query fallback for statically published views (#639).
 *
 * Routes dynamic `useQuery(sql)` calls to an Exuvia read-only origin via
 * `GET /api/views/{name}/query?v=<outputs_fingerprint>&sql=...` (falling back
 * to POST for very long SQL) so repeated queries can be served from CDN/edge cache.
 */
import { EdgeTable, type ArrowDecoder, type ColumnarPayload, type EdgeManifest, type EdgeParamSet, type Table } from "./sdk";

const GET_MAX_QS = 2048;
const ARROW_STREAM = "application/vnd.apache.arrow.stream";

function jsonRowsToEdgeTable(body: { columns?: { name: string; type: string }[]; rows?: unknown[][] }): EdgeTable {
  const cols = body.columns ?? [];
  const rows = body.rows ?? [];
  const f: [string, string][] = cols.map((c) => [c.name, c.type || "VARCHAR"]);
  const c: unknown[][] = cols.map((_, j) => rows.map((r) => r[j]));
  const payload: ColumnarPayload = { format: "columnar", f, c, n: rows.length };
  return new EdgeTable(payload);
}

export function createOriginQuery(decodeArrow?: ArrowDecoder) {
  return async function runOriginQuery(sql: string, ps: EdgeParamSet, manifest: EdgeManifest): Promise<Table> {
    if (!manifest.origin?.url) {
      throw new Error("No origin URL configured for dynamic queries.");
    }
    const base = manifest.origin.url.replace(/\/+$/, "");
    const viewName = encodeURIComponent(manifest.origin.view || manifest.view.name);
    const endpoint = `${base}/api/views/${viewName}/query`;
    const accept = decodeArrow ? `${ARROW_STREAM}, application/json` : "application/json";

    const q = new URLSearchParams({ sql });
    if (ps.fingerprint) q.set("v", ps.fingerprint);
    if (ps.params && Object.keys(ps.params).length) q.set("params", JSON.stringify(ps.params));
    const qs = q.toString();

    let res: Response;
    if (qs.length <= GET_MAX_QS) {
      res = await fetch(`${endpoint}?${qs}`, { method: "GET", headers: { Accept: accept } });
    } else {
      res = await fetch(endpoint, {
        method: "POST",
        headers: { Accept: accept, "Content-Type": "application/json" },
        body: JSON.stringify({ sql, params: ps.params ?? null }),
      });
    }
    if (!res.ok) {
      let msg = `${res.status} ${res.statusText}`;
      try {
        const err = (await res.json()) as { detail?: string };
        if (err.detail) msg = err.detail;
      } catch {
        // non-JSON error
      }
      throw new Error(`Origin query failed: ${msg}`);
    }
    const ct = (res.headers.get("Content-Type") ?? "").toLowerCase();
    if (decodeArrow && ct.startsWith(ARROW_STREAM)) {
      return decodeArrow(new Uint8Array(await res.arrayBuffer()));
    }
    const body = (await res.json()) as { columns?: { name: string; type: string }[]; rows?: unknown[][] };
    return jsonRowsToEdgeTable(body);
  };
}
