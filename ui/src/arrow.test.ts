import { describe, expect, it } from "vitest";
import { Decimal, Field, Int64, List, Table, makeData, makeVector, tableFromArrays, tableToIPC, vectorFromArray } from "apache-arrow";
import { ARROW_STREAM } from "./api";
import { arrowMeta, readArrow, toGrid } from "./arrow";

/** An Arrow IPC stream of `batches` record batches, with exuvia's schema metadata. */
function ipcStream(batches: number): Uint8Array {
  const parts = Array.from({ length: batches }, (_, b) =>
    tableFromArrays({ i: Int32Array.from({ length: 1000 }, (_, k) => b * 1000 + k) }),
  );
  const table = parts[0].concat(...parts.slice(1));
  table.schema.metadata.set("exuvia", JSON.stringify({ columns: [{ name: "i", type: "INTEGER" }] }));
  return tableToIPC(table, "stream");
}

/** A response whose body arrives in `size`-byte pieces, cutting messages anywhere. */
function chunked(bytes: Uint8Array, size: number): Response {
  let at = 0;
  const body = new ReadableStream<Uint8Array>({
    pull(controller) {
      if (at >= bytes.length) return controller.close();
      controller.enqueue(bytes.slice(at, at + size));
      at += size;
    },
  });
  return new Response(body, { headers: { "Content-Type": ARROW_STREAM } });
}

describe("readArrow", () => {
  it("reads a stream that arrives in pieces, batch boundaries anywhere", async () => {
    const table = await readArrow(chunked(ipcStream(3), 333));
    expect(table.batches.length).toBe(3);
    expect(table.numRows).toBe(3000);
    expect(table.getChild("i")?.get(2999)).toBe(2999);
    expect(arrowMeta(table).columns).toEqual([{ name: "i", type: "INTEGER" }]);
  });

  it("reads a body that arrives in one piece", async () => {
    const table = await readArrow(chunked(ipcStream(1), Infinity));
    expect(table.numRows).toBe(1000);
  });

  it("fails on a stream cut short", async () => {
    const bytes = ipcStream(2);
    await expect(readArrow(chunked(bytes.slice(0, bytes.length - 500), 4096))).rejects.toThrow();
  });
});

/** A 128-bit decimal column of unscaled values, as DuckDB sends a HUGEINT (scale 0), a UHUGEINT or a DECIMAL. */
function decimals(values: (bigint | null)[], scale: number) {
  const words = new Uint32Array(values.length * 4);
  const valid = new Uint8Array(Math.ceil(values.length / 8));
  values.forEach((v, i) => {
    if (v === null) return;
    valid[i >> 3] |= 1 << (i & 7);
    let u = BigInt.asUintN(128, v);
    for (let w = 0; w < 4; w++, u >>= 32n) words[i * 4 + w] = Number(u & 0xffffffffn);
  });
  return makeVector(makeData({ type: new Decimal(scale, 38, 128), length: values.length, data: words, nullBitmap: valid }));
}

describe("toGrid", () => {
  it("shows a wide number exactly: a number when it is one, else its digits", () => {
    const table = new Table({
      d: decimals([150n, -5n, 1234567890123456789012n, -1234567890123456789012n, null], 2),
      h: decimals([3n, 2n ** 53n + 1n, 2n ** 127n - 1n, -(2n ** 127n), null], 0),
      u: decimals([3n, 2n ** 127n, 2n ** 128n - 1n, 0n, null], 0),
      i: vectorFromArray([1n, 2n ** 60n, -(2n ** 53n) - 1n, 0n, null], new Int64()),
    });
    const columns = [
      { name: "d", type: "DECIMAL(38,2)" },
      { name: "h", type: "HUGEINT" },
      { name: "u", type: "UHUGEINT" },
      { name: "i", type: "BIGINT" },
    ];
    table.schema.metadata.set("exuvia", JSON.stringify({ columns }));
    const grid = toGrid(table);
    expect(grid.columns).toEqual(columns);
    expect(grid.rows).toEqual([
      [1.5, 3, 3, 1],
      [-0.05, "9007199254740993", "170141183460469231731687303715884105728", "1152921504606846976"],
      ["12345678901234567890.12", "170141183460469231731687303715884105727", "340282366920938463463374607431768211455", "-9007199254740993"],
      ["-12345678901234567890.12", "-170141183460469231731687303715884105728", 0, 0],
      [null, null, null, null],
    ]);
  });

  it("reads a UHUGEINT signed when the stream does not say what it is", () => {
    expect(toGrid(new Table({ u: decimals([2n ** 128n - 1n], 0) })).rows).toEqual([[-1]]);
  });

  it("reads the items of a UHUGEINT list unsigned", () => {
    const items = decimals([3n, 2n ** 128n - 1n], 0);
    const type = new List(new Field("item", items.type, true));
    const list = makeVector(makeData({ type, length: 1, valueOffsets: Int32Array.from([0, 2]), child: items.data[0] }));
    const table = new Table({ l: list });
    table.schema.metadata.set("exuvia", JSON.stringify({ columns: [{ name: "l", type: "UHUGEINT[]" }] }));
    expect(toGrid(table).rows).toEqual([[[3, "340282366920938463463374607431768211455"]]]);
  });
});
