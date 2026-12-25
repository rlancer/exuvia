import { parseInline, type MathInlineNode } from "@astryxdesign/core/Markdown";

export function ago(ts?: number | null): string {
  if (!ts) return "";
  const s = Date.now() / 1000 - ts;
  if (s < 5) return "just now";
  if (s < 60) return `${Math.floor(s)}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}

export function until(ts?: number | null): string {
  if (!ts) return "";
  const s = ts - Date.now() / 1000;
  if (s <= 0) return "due";
  if (s < 60) return `in ${Math.ceil(s)}s`;
  if (s < 3600) return `in ${Math.round(s / 60)}m`;
  if (s < 86400) return `in ${Math.round(s / 3600)}h`;
  return `in ${Math.round(s / 86400)}d`;
}

export function dur(a?: number | null, b?: number | null): string {
  if (!a || !b) return "";
  const s = b - a;
  return s < 1 ? `${Math.round(s * 1000)}ms` : s < 60 ? `${s.toFixed(1)}s` : `${Math.floor(s / 60)}m${Math.round(s % 60)}s`;
}

export function fmtNum(n?: number | null): string {
  return n == null ? "" : n.toLocaleString();
}

/** A size in bytes, in the largest unit that keeps it at 1 or more: "812 B", "4.2 MB". */
export function fmtBytes(n?: number | null): string {
  if (n == null) return "";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  let v = n;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${i === 0 ? v : v.toLocaleString(undefined, { maximumFractionDigits: v < 10 ? 1 : 0 })} ${units[i]}`;
}

/**
 * A value as a table's cell shows it. A number has no thousands separators:
 * a year, an id or a code is not a count, and what is copied from a cell is
 * the number itself (fmtNum is for counts).
 */
export function fmtCell(v: unknown): string {
  if (v == null) return "∅";
  if (typeof v === "number") {
    if (Number.isInteger(v)) return v.toLocaleString(undefined, { useGrouping: false });
    const a = Math.abs(v);
    return a !== 0 && (a < 1e-3 || a >= 1e9) ? v.toExponential(3) : v.toLocaleString(undefined, { maximumFractionDigits: 6, useGrouping: false });
  }
  if (typeof v === "string" && /^\d{4}-\d\d-\d\dT00:00:00$/.test(v)) return v.slice(0, 10);
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

/** Props that make a row act as a button: it takes the focus, and Enter or Space press it. */
export function pressable(fn: () => void) {
  return {
    tabIndex: 0,
    role: "button",
    onClick: fn,
    onKeyDown: (e: { key: string; preventDefault: () => void }) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        fn();
      }
    },
  } as const;
}

/** How much of a description `summary` reads, in characters. */
const SUMMARY_READ = 2000;

/** The inline maths in a line of Markdown, as written (`$…$`), by the same
 * rules the app typesets it with (Astryx's parser): a price ("$5 to $10"), a
 * SQL parameter ("$as_of") and a code span are not maths. */
function mathSpans(line: string): string[] {
  if (!line.includes("$")) return [];
  return parseInline(line, { math: true })
    .filter((n): n is MathInlineNode => n.type === "math")
    .map((n) => `$${n.value}$`);
}

/**
 * A Markdown text's first paragraph as one line of plain text: what a node's
 * card shows of its docstring, where there is no room to render it. The marks
 * go (`code`, **bold**, _emphasis_, [links](…), a heading's #, a list's -) and
 * their words stay; an underscore inside a name (rolling_vol) is not emphasis.
 * Maths would read as raw TeX, so it does not: the summary stops at a formula
 * on its own line, as at a code fence, and a formula inside a sentence
 * becomes "…".
 */
export function summary(md: string): string {
  const lines: string[] = [];
  let inMath = false;
  // A card shows two lines of it: no more is read than could be shown, so a
  // very long first paragraph costs nothing to draw.
  for (const raw of md.trim().slice(0, SUMMARY_READ).split("\n")) {
    const line = raw.trim();
    if (inMath) {
      if (line.endsWith("$$")) inMath = false;
      continue;
    }
    if (line.startsWith("```") || line.startsWith("~~~")) {
      if (lines.length) break;
      continue;
    }
    // A formula on its own line: a `$$` block (perhaps over several lines)
    // or a line that is nothing but `$…$`.
    const spans = mathSpans(line);
    if (line.startsWith("$$") || (spans.length > 0 && !spans.reduce((rest, m) => rest.replace(m, ""), line).trim())) {
      if (lines.length) break;
      inMath = line.startsWith("$$") && (line === "$$" || !line.slice(2).endsWith("$$"));
      continue;
    }
    if (!line) {
      if (lines.length) break;
      continue;
    }
    const text = spans.reduce((rest, m) => rest.replace(m, "…"), line);
    lines.push(text.replace(/^#{1,6}\s+/, "").replace(/^>\s?/, "").replace(/^([-*+]|\d+[.)])\s+/, ""));
  }
  // Code spans keep their text as written; the marks are taken off around them.
  return lines
    .join(" ")
    .split(/(`+[^`]*`+)/)
    .map((part, i) =>
      i % 2
        ? part.replace(/^`+|`+$/g, "")
        : part
            .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1")
            .replace(/(\*\*|__)(?=\S)(.+?)(?<=\S)\1/g, "$2")
            .replace(/(^|[^\w*])\*(?=\S)([^*]+?)(?<=\S)\*(?!\w)/g, "$1$2")
            .replace(/(^|[^\w])_(?=\S)([^_]+?)(?<=\S)_(?!\w)/g, "$1$2")
            .replace(/~~(.+?)~~/g, "$1"),
    )
    .join("")
    .replace(/\s+/g, " ")
    .trim();
}
