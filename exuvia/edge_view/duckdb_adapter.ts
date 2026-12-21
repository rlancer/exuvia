/**
 * Client-side DuckDB-WASM query adapter for statically published views (#639).
 *
 * Only bundled when a view contains dynamic `useQuery(...)` calls and uses
 * `--query-mode duckdb-wasm` (or `auto` without `--origin-url`). Lazily
 * boots DuckDB-WASM on the first uncached query and registers content-addressed
 * Parquet artifacts via HTTP Range requests.
 */
import type { EdgeManifest, EdgeParamSet, Table } from "./sdk";

const DEFAULT_DUCKDB_ESM = "https://cdn.jsdelivr.net/npm/@duckdb/duckdb-wasm@1.29.0/+esm";

interface DuckDbConnection {
  query(sql: string): Promise<Table>;
}

interface DuckDbInstance {
  registerFileURL(name: string, url: string, protocol: number, directIO: boolean): Promise<void>;
  connect(): Promise<DuckDbConnection>;
}

let dbPromise: Promise<{ db: DuckDbInstance; conn: DuckDbConnection; httpProtocol: number }> | null = null;
let mountedKey: string | null = null;

function sqlIdent(name: string): string {
  return `"${name.replace(/"/g, '""')}"`;
}

function sqlLit(value: string): string {
  return `'${value.replace(/'/g, "''")}'`;
}

async function ensureDb(manifest: EdgeManifest): Promise<{ db: DuckDbInstance; conn: DuckDbConnection; httpProtocol: number }> {
  if (dbPromise) return dbPromise;
  dbPromise = (async () => {
    const esmUrl = manifest.duckdb?.bundleUrl || DEFAULT_DUCKDB_ESM;
    // Dynamic runtime import so DuckDB-WASM stays off the critical first-paint path.
    const duckdb = await (new Function("u", "return import(u)")(esmUrl) as Promise<{
      getJsDelivrBundles(): unknown;
      selectBundle(bundles: unknown): Promise<{ mainModule: string; mainWorker: string | null; pthreadWorker?: string | null }>;
      ConsoleLogger: new (level?: number) => unknown;
      AsyncDuckDB: new (logger: unknown, worker: Worker) => DuckDbInstance & { instantiate(mod: string, pthread?: string | null): Promise<void> };
      DuckDBDataProtocol: { HTTP: number };
    }>);
    const bundles = duckdb.getJsDelivrBundles();
    const bundle = await duckdb.selectBundle(bundles);
    if (!bundle.mainWorker) throw new Error("DuckDB-WASM bundle did not provide a worker URL.");
    const workerUrl = URL.createObjectURL(
      new Blob([`importScripts(${JSON.stringify(bundle.mainWorker)});`], { type: "text/javascript" }),
    );
    const worker = new Worker(workerUrl);
    const logger = new duckdb.ConsoleLogger(3); // WARNING+
    const db = new duckdb.AsyncDuckDB(logger, worker);
    await db.instantiate(bundle.mainModule, bundle.pthreadWorker);
    URL.revokeObjectURL(workerUrl);
    const conn = await db.connect();
    return { db, conn, httpProtocol: duckdb.DuckDBDataProtocol.HTTP };
  })();
  dbPromise.catch(() => {
    dbPromise = null;
  });
  return dbPromise;
}

async function mountParquetViews(
  db: DuckDbInstance,
  conn: DuckDbConnection,
  httpProtocol: number,
  ps: EdgeParamSet,
): Promise<void> {
  if (mountedKey === ps.key) return;
  const parquet = ps.parquet ?? {};
  const schemas = new Set<string>();
  for (const [name, relPath] of Object.entries(parquet)) {
    const absUrl = /^https?:\/\//i.test(relPath) ? relPath : new URL(relPath, document.baseURI).href;
    const regName = `${ps.key}_${name.replace(/[^A-Za-z0-9_.-]/g, "_")}.parquet`;
    await db.registerFileURL(regName, absUrl, httpProtocol, false);
    const dot = name.indexOf(".");
    if (dot > 0) {
      const schema = name.slice(0, dot);
      const part = name.slice(dot + 1);
      if (!schemas.has(schema)) {
        await conn.query(`CREATE SCHEMA IF NOT EXISTS ${sqlIdent(schema)}`);
        schemas.add(schema);
      }
      await conn.query(
        `CREATE OR REPLACE VIEW ${sqlIdent(schema)}.${sqlIdent(part)} AS SELECT * FROM read_parquet(${sqlLit(regName)})`,
      );
      await conn.query(
        `CREATE OR REPLACE VIEW ${sqlIdent(name)} AS SELECT * FROM ${sqlIdent(schema)}.${sqlIdent(part)}`,
      );
    } else {
      await conn.query(
        `CREATE OR REPLACE VIEW ${sqlIdent(name)} AS SELECT * FROM read_parquet(${sqlLit(regName)})`,
      );
    }
  }
  mountedKey = ps.key;
}

export async function runDuckDbQuery(sql: string, ps: EdgeParamSet, manifest: EdgeManifest): Promise<Table> {
  if (!ps.parquet || Object.keys(ps.parquet).length === 0) {
    throw new Error("No Parquet artifacts were exported for client-side DuckDB-WASM queries.");
  }
  const { db, conn, httpProtocol } = await ensureDb(manifest);
  await mountParquetViews(db, conn, httpProtocol, ps);
  return conn.query(sql);
}
