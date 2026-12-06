import { describe, expect, it } from "vitest";
import { DateDay, Decimal, Field, Int64, Schema, Table, Timestamp, TimeUnit, Uint64, Utf8, makeData, makeVector, vectorFromArray } from "apache-arrow";
import { rows } from "./sdk";

/** A 128-bit decimal column of unscaled values, as DuckDB sends a HUGEINT (scale 0) or a DECIMAL. */
function decimals(values: (bigint | null)[], scale: number) {
  const words = new Uint32Array(values.length * 4);
  const valid = new Uint8Array(Math.ceil(values.length / 8));
  values.forEach((v, i) => {
    if (v === null) return;
    valid[i >> 3] |= 1 << (i & 7);
    let u = BigInt.asUintN(128, v);
    for (let w = 0; w < 4; w++, u >>= 32n) words[i * 4 + w] = Number(u & 0xffffffffn);
  });
  const type = new Decimal(scale, 38, 128);
  return makeVector(makeData({ type, length: values.length, data: words, nullBitmap: valid }));
}

/** A table of these columns, with the DuckDB types the server's stream says they are. */
function table(columns: Record<string, ReturnType<typeof decimals>>, duck: Record<string, string>) {
  const fields = Object.entries(columns).map(([name, v]) => new Field(name, v.type, true));
  const meta = new Map([["exuvia", JSON.stringify({ columns: Object.keys(columns).map((name) => ({ name, type: duck[name] })) })]]);
  return new Table(new Schema(fields, meta), columns);
}

describe("rows", () => {
  it("gives dates as YYYY-MM-DD and timestamps as ISO strings, not epoch milliseconds", () => {
    const at = new Date(Date.UTC(2024, 8, 25, 13, 5, 7, 123));
    const t = new Table({
      date: vectorFromArray([new Date(Date.UTC(2024, 8, 25)), null], new DateDay()),
      naive: vectorFromArray([at, at], new Timestamp(TimeUnit.MICROSECOND)),
      utc: vectorFromArray([at, at], new Timestamp(TimeUnit.MILLISECOND, "UTC")),
      n: vectorFromArray([1n, 2n ** 60n], new Int64()),
      plan: vectorFromArray(["pro", "free"], new Utf8()),
    });
    const [a, b] = rows(t);
    expect(a).toEqual({ date: "2024-09-25", naive: "2024-09-25T13:05:07.123", utc: "2024-09-25T13:05:07.123Z", n: 1, plan: "pro" });
    expect(b.date).toBeNull();
    expect(b.n).toBe("1152921504606846976"); // too large for a number: its digits
    // They sort as strings, the way a view would sort them.
    expect(["2024-10-01", a.date as string].sort((x, y) => x.localeCompare(y))[0]).toBe("2024-09-25");
  });

  it("gives 64-bit integers as numbers within the safe range, else as their digits (#446)", () => {
    const t = new Table({
      i: vectorFromArray([2n ** 53n - 1n, -(2n ** 53n) + 1n, 2n ** 53n + 1n, -(2n ** 53n) - 1n, null], new Int64()),
      u: vectorFromArray([3n, 2n ** 64n - 1n, 0n, 1n, null], new Uint64()),
    });
    expect(rows(t)).toEqual([
      { i: 9007199254740991, u: 3 },
      { i: -9007199254740991, u: "18446744073709551615" },
      { i: "9007199254740993", u: 0 },
      { i: "-9007199254740993", u: 1 },
      { i: null, u: null },
    ]);
    // Rows a view can write as JSON: no bigint left.
    expect(JSON.parse(JSON.stringify(rows(t)))).toEqual(rows(t));
  });

  it("gives a HUGEINT (a SUM over a BIGINT column) as a number, not a quoted string (#446)", () => {
    const t = table({ total: decimals([3n, -3n, 2n ** 53n + 1n, 2n ** 127n - 1n, -(2n ** 127n), null], 0) }, { total: "HUGEINT" });
    expect(rows(t).map((r) => r.total)).toEqual([
      3,
      -3,
      "9007199254740993",
      "170141183460469231731687303715884105727",
      "-170141183460469231731687303715884105728",
      null,
    ]);
    expect(JSON.stringify(rows(t)[0])).toBe('{"total":3}');
  });

  it("reads a UHUGEINT unsigned: DuckDB sends it as a signed 128-bit decimal", () => {
    const t = table({ u: decimals([3n, 2n ** 127n, 2n ** 128n - 1n], 0) }, { u: "UHUGEINT" });
    expect(rows(t).map((r) => r.u)).toEqual([3, "170141183460469231731687303715884105728", "340282366920938463463374607431768211455"]);
    // Without the server's word for it, the same bits are a signed HUGEINT.
    expect(rows(new Table({ u: decimals([2n ** 128n - 1n], 0) })).map((r) => r.u)).toEqual([-1]);
  });

  it("gives a DECIMAL at its scale: a number when a double gives it back, else its digits", () => {
    const t = table(
      {
        d: decimals([150n, -5n, 0n, 1234567890123456789012n, -1234567890123456789012n, 1234567890123456712n, null], 2),
        tiny: decimals([1n, -1n, 10n, 0n, 0n, 0n, 0n], 7),
      },
      { d: "DECIMAL(38,2)", tiny: "DECIMAL(10,7)" },
    );
    expect(rows(t)).toEqual([
      { d: 1.5, tiny: 1e-7 },
      { d: -0.05, tiny: -1e-7 },
      { d: 0, tiny: 0.000001 },
      { d: "12345678901234567890.12", tiny: 0 },
      { d: "-12345678901234567890.12", tiny: 0 },
      { d: "12345678901234567.12", tiny: 0 }, // the nearest double is 12345678901234568
      { d: null, tiny: 0 },
    ]);
  });
});
