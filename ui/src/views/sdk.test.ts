import { describe, expect, it } from "vitest";
import { DateDay, Int64, Table, Timestamp, TimeUnit, Utf8, vectorFromArray } from "apache-arrow";
import { rows } from "./sdk";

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
    expect(b.n).toBe(2n ** 60n); // too large for a number: stays a bigint
    // They sort as strings, the way a view would sort them.
    expect(["2024-10-01", a.date as string].sort((x, y) => x.localeCompare(y))[0]).toBe("2024-09-25");
  });
});
