/**
 * Numbers wider than a JS number, as Arrow gives them (a 64-bit integer as a
 * bigint, a DECIMAL or a 128-bit HUGEINT as its 32-bit words), made plain: a
 * number when it is one exactly, else a string of its digits. Shared by the
 * workbench's tables (arrow.ts) and a view's `rows()` (views/sdk.ts).
 */

const SAFE_MAX = BigInt(Number.MAX_SAFE_INTEGER);
const SAFE_MIN = BigInt(Number.MIN_SAFE_INTEGER);

/** An integer as a number when it is one exactly (within ±2^53), else its digits. */
export function integer(v: bigint): number | string {
  return v <= SAFE_MAX && v >= SAFE_MIN ? Number(v) : `${v}`;
}

/**
 * A decimal from Arrow (its words, least significant first, two's
 * complement unless `unsigned`) at its scale: a number when a double gives
 * the same decimal back at that scale (an integer when within ±2^53), else
 * its digits (`"12345678901234567890.12"`). Not Arrow's own
 * `toString`/`toJSON`, which leave out the scale (`"150"` for 1.50) and put
 * quotes inside the string (`"\"3\""`). DuckDB sends a UHUGEINT as a signed
 * 128-bit decimal: read it `unsigned`.
 */
export function decimal(words: unknown, scale: number, unsigned = false): unknown {
  if (!(words instanceof Uint32Array)) return words;
  let v = 0n;
  for (let i = words.length - 1; i >= 0; i--) v = (v << 32n) | BigInt(words[i]);
  const bits = BigInt(32 * words.length);
  if (!unsigned && v >> (bits - 1n)) v -= 1n << bits;
  if (scale <= 0) return integer(scale < 0 ? v * 10n ** BigInt(-scale) : v);
  const digits = `${v < 0n ? -v : v}`.padStart(scale + 1, "0");
  const text = `${v < 0n ? "-" : ""}${digits.slice(0, -scale)}.${digits.slice(-scale)}`;
  const n = Number(text);
  // A double that gives the same decimal back at its scale is that decimal.
  return n.toFixed(scale) === text ? n : text;
}
