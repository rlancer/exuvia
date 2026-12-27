// How a chart reads a date. A DATE cell arrives as `2026-01-01`, which
// JavaScript takes as midnight UTC, and a chart's time axis is in local time:
// west of Greenwich January's bar would stand at December. So a field the spec
// puts on a time axis, whose cells are all such dates, is read as local
// midnight, as a timestamp without a zone already is.

const DAY = /^\d{4}-\d{2}-\d{2}$/;

/** Whether a cell is a date alone, with no time of day. */
export const isDay = (v: unknown): v is string => typeof v === "string" && DAY.test(v);

/** The fields a spec reads as times: on a temporal channel, or by time unit in a channel or a transform. */
function timeFields(spec: unknown, out = new Set<string>()): Set<string> {
  if (Array.isArray(spec)) for (const s of spec) timeFields(s, out);
  else if (spec && typeof spec === "object") {
    const s = spec as Record<string, unknown>;
    if (typeof s.field === "string" && (s.type === "temporal" || s.timeUnit)) out.add(s.field);
    for (const v of Object.values(s)) timeFields(v, out);
  }
  return out;
}

/**
 * Vega-Lite's `data.format` for a chart of `values`, or none where nothing
 * needs it. A spec that counts in UTC has dates right as they are, and a field
 * an expression reads (`datum.month`) stays the text it was written for.
 */
export function dayFormat(spec: unknown, values: Record<string, unknown>[]): { parse: Record<string, string> } | undefined {
  const text = JSON.stringify(spec) ?? "";
  if (/"timeUnit":\s*(\{"unit":\s*)?"utc|"type":\s*"utc"/.test(text)) return undefined;
  const parse: Record<string, string> = {};
  for (const f of timeFields(spec)) {
    if ([`datum.${f}`, `datum['${f}']`, `datum[\\"${f}\\"]`].some((read) => text.includes(read))) continue;
    const cells = values.map((r) => r[f]).filter((v) => v != null);
    if (cells.length && cells.every(isDay)) parse[f] = "date:'%Y-%m-%d'";
  }
  return Object.keys(parse).length ? { parse } : undefined;
}
