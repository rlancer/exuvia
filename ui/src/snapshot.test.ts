import { gzipSync } from "node:zlib";
import { afterEach, describe, expect, it, vi } from "vitest";
import { answer, answerKey, apiFetch, NeedsServer, onNeedsServer, readSnapshot, whatNeedsServer, type Manifest } from "./snapshot";
import { declined } from "./runGate";

const made: Manifest = {
  params: { region: "us", years: 8 },
  runs: { items: "r2" },
  entries: {
    "/project": { file: "data/p.json" },
    "/nodes/items/data": { file: "data/items.bin", arrow: true, rows: 2000 },
    "/nodes/both/data?part=a": { file: "data/a.bin", arrow: true },
    "/views/board/query select a from items": { file: "data/q.bin", arrow: true },
    "/catalogs": { file: "data/c.json" },
  },
};
const read = async (file: string) => new Response(file.endsWith(".json") ? JSON.stringify({ file }) : gzipSync(file));
const ask = (url: string, init?: RequestInit) => answer(made, url, init, read);
const post = (url: string, body: unknown = {}) => ask(url, { method: "POST", body: JSON.stringify(body) });

const told: string[] = [];
onNeedsServer((what) => told.push(what));
afterEach(() => void told.splice(0));

describe("a published workbench", () => {
  it("is named by the page's meta tag, with a docs address that is one", () => {
    expect(readSnapshot('{"docs":"https://exuvia.run/docs/"}')).toEqual({ docs: "https://exuvia.run/docs/" });
    for (const no of [null, "", "{", "{}", '{"docs":"javascript:alert(1)"}']) expect(readSnapshot(no)).toBeNull();
  });

  it("files an answer under what decides it", () => {
    expect(answerKey("/api/nodes/items/data?limit=500&offset=0&run_id=r2")).toBe("/nodes/items/data");
    expect(answerKey("/api/nodes/both/data?limit=5&part=a")).toBe("/nodes/both/data?part=a");
    expect(answerKey("/api/views/board/query", "select a\n   from items ")).toBe("/views/board/query select a from items");
  });

  it("answers reads from the files, unpacked", async () => {
    expect(await (await ask("/api/project")).json()).toEqual({ file: "data/p.json" });
    expect(await (await ask("/api/nodes/both/data?part=a&limit=50000")).text()).toBe("data/a.bin");
    expect((await ask("/api/project", { headers: { "If-None-Match": 'W/"snapshot"' } })).status).toBe(304);
    expect(told).toEqual([]);
  });

  it("answers a view's own SQL, by GET or POST, at the parameters it was made at", async () => {
    const sql = "select a\nfrom items";
    const params = { region: "us" };
    expect(await (await ask(`/api/views/board/query?${new URLSearchParams({ sql, params: JSON.stringify(params) })}`)).text()).toBe("data/q.bin");
    expect(await (await post("/api/views/board/query", { sql, params })).text()).toBe("data/q.bin");
    await expect(post("/api/views/board/query", { sql, params: { region: "eu" } })).rejects.toThrow(NeedsServer);
    expect(told).toEqual(["Changing a parameter"]);
  });

  it("says so when someone tries what needs a server", async () => {
    const tried: [() => Promise<Response>, string][] = [
      [() => post("/api/nodes/items/run"), "Running nodes"],
      [() => post("/api/run"), "Running nodes"],
      [() => post("/api/query", { sql: "select 1" }), "Querying, filtering or sorting data"],
      [() => post("/api/agent", { message: "hi" }), "The agent"],
      [() => ask("/api/nodes/items", { method: "PUT", body: "{}" }), "Changing the project"],
      [() => ask("/api/catalogs/noaa/browse"), "Connecting data sources"],
      [() => post("/api/query/export", { sql: "select 1" }), "Downloading"],
    ];
    for (const [request, what] of tried) {
      const e = await request().then(() => null, (err: unknown) => err);
      expect(e).toBeInstanceOf(NeedsServer);
      expect(told.pop()).toBe(what);
      expect(declined(e)).toBe(true); // the notice has said it: no error toast on top
    }
    expect(whatNeedsServer("POST", "/packages")).toBe("Changing packages");
  });

  it("keeps quiet about what the page does by itself", async () => {
    for (const url of ["/api/presence", "/api/views/board/report", "/api/views/board/log"]) expect(await (await post(url)).json()).toEqual({ ok: true });
    expect(await (await post("/api/views/board/refresh")).json()).toEqual({ live: [], started: [], skipped: {} });
    await expect(ask("/api/integrations")).rejects.toThrow(NeedsServer);
    await expect(ask("/api/nodes/items/data?run_id=r1")).rejects.toThrow("An earlier run's output");
    expect(told).toEqual([]);
  });

  it("says once that a big table has only its first rows", async () => {
    expect((await ask("/api/nodes/items/data?offset=1500&limit=500")).status).toBe(200);
    for (let i = 0; i < 3; i++) await expect(ask("/api/nodes/items/data?offset=2000&limit=500")).rejects.toThrow(NeedsServer);
    expect(told).toEqual(["This demo has the first 2,000 rows of the table. Reading the rest"]);
  });

  it("leaves every other page's requests to fetch", async () => {
    const fetched = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response("ok"));
    await apiFetch("/api/project", { method: "GET" });
    expect(fetched).toHaveBeenCalledWith("/api/project", { method: "GET" });
    fetched.mockRestore();
  });
});
