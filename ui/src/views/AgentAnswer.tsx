/**
 * `<AgentAnswer message={m} />`: a message of a view's own chat with the
 * agent (`useAgent`), drawn with the view's colours (`--text`, `--line`, …):
 * its Markdown, and the charts and tables in it. What is around it (bubbles,
 * a panel, the box to write in) is the view's.
 */
import { Fragment, useEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from "react";
import type { AgentFigure, AgentMessage } from "./protocol";

/** `vega-embed`, as the runtime has it. */
export type DrawChart = (el: HTMLElement, spec: Record<string, unknown>) => Promise<{ finalize?: () => void }>;

export interface AgentAnswerProps {
  message: AgentMessage;
  /** Rows of a table drawn at first (default 20); the rest are a click away. */
  tableRows?: number;
  /** The colours of a chart's categories, in order: the view's own instead of Vega's. */
  colors?: string[];
  className?: string;
  style?: CSSProperties;
}

const CSS = `
.exv-aa{color:inherit;min-width:0;overflow-wrap:anywhere}
.exv-aa>*,.exv-aa blockquote>*{margin-top:.7em}
.exv-aa p,.exv-aa ul,.exv-aa ol,.exv-aa blockquote,.exv-aa pre,.exv-aa figure{margin-bottom:0}
.exv-aa>style+*,.exv-aa blockquote>:first-child{margin-top:0}
.exv-aa ul,.exv-aa ol{padding-left:1.5em}.exv-aa li+li{margin-top:.25em}
.exv-aa-h{font-weight:600}
.exv-aa code{font:.92em var(--mono);background:var(--panel-2);border-radius:4px;padding:.1em .35em}
.exv-aa pre{background:var(--panel-2);border-radius:6px;padding:8px 10px;overflow:auto}
.exv-aa pre code{background:none;padding:0;white-space:pre}
.exv-aa blockquote{margin-inline:0;padding-left:.9em;border-left:3px solid var(--line);color:var(--muted)}
.exv-aa hr{border:0;border-top:1px solid var(--line)}
.exv-aa figure{margin-inline:0}
.exv-aa figcaption{font-weight:500;margin-bottom:6px}
.exv-aa-rows{overflow:auto;max-height:320px;border:1px solid var(--line);border-radius:6px}
.exv-aa table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
.exv-aa th{position:sticky;top:0;background:var(--panel);text-align:left;font-weight:500;color:var(--muted);white-space:nowrap}
.exv-aa th,.exv-aa td{padding:4px 8px;border-bottom:1px solid var(--line)}
.exv-aa tr:last-child td{border-bottom:0}.exv-aa [data-n]{text-align:right}
.exv-aa-more{font:inherit;color:var(--accent);background:none;border:0;padding:4px 0;cursor:pointer}
.exv-aa-dim{color:var(--muted)}.exv-aa-bad{color:var(--failed)}`;

// -- Markdown ----------------------------------------------------------------------

export type Block =
  | { kind: "p"; text: string }
  | { kind: "h"; level: number; text: string }
  | { kind: "code"; text: string }
  | { kind: "hr" }
  | { kind: "quote"; blocks: Block[] }
  | { kind: "list"; ordered: boolean; start: number; items: Block[][] }
  | { kind: "table"; head: string[]; right: boolean[]; rows: string[][] };

const ITEM = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/;
const FENCE = /^\s*(```+|~~~+)/;
const HEAD = /^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$/;
const RULE = /^\s{0,3}([-*_])(\s*\1){2,}\s*$/;
const ALIGN = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/;
const cells = (line: string) =>
  line
    .trim()
    .replace(/^\||(?<!\\)\|$/g, "")
    .split(/(?<!\\)\|/)
    .map((c) => c.trim().replace(/\\\|/g, "|"));
const indentOf = (line: string) => line.length - line.trimStart().length;

/** The blocks of a Markdown text: what an agent writes, not all of CommonMark. A block still being written is what it is so far. */
export function markdownBlocks(text: string): Block[] {
  const lines = text.replace(/\r\n?/g, "\n").split("\n");
  const out: Block[] = [];
  let i = 0;
  /** Whether line `at` begins something else than the paragraph before it. */
  const begins = (at: number) =>
    FENCE.test(lines[at]) || HEAD.test(lines[at]) || RULE.test(lines[at]) || ITEM.test(lines[at]) || /^\s*>/.test(lines[at]) || tableAt(at);
  const tableAt = (at: number) => lines[at].includes("|") && at + 1 < lines.length && lines[at + 1].includes("-") && ALIGN.test(lines[at + 1]) && cells(lines[at]).length === cells(lines[at + 1]).length;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      i++;
      continue;
    }
    const fence = FENCE.exec(line);
    if (fence) {
      const body: string[] = [];
      const pad = indentOf(line);
      for (i++; i < lines.length && !(FENCE.exec(lines[i])?.[1].startsWith(fence[1]) ?? false); i++) body.push(lines[i].slice(Math.min(pad, indentOf(lines[i]))));
      i++;
      out.push({ kind: "code", text: body.join("\n") });
      continue;
    }
    const head = HEAD.exec(line);
    if (head) {
      out.push({ kind: "h", level: head[1].length, text: head[2] });
      i++;
      continue;
    }
    if (RULE.test(line)) {
      out.push({ kind: "hr" });
      i++;
      continue;
    }
    if (/^\s*>/.test(line)) {
      const body: string[] = [];
      for (; i < lines.length && /^\s*>/.test(lines[i]); i++) body.push(lines[i].replace(/^\s*> ?/, ""));
      out.push({ kind: "quote", blocks: markdownBlocks(body.join("\n")) });
      continue;
    }
    if (tableAt(i)) {
      const headings = cells(line);
      const right = cells(lines[i + 1]).map((c) => c.endsWith(":") && !c.startsWith(":"));
      const rows: string[][] = [];
      for (i += 2; i < lines.length && lines[i].trim() && lines[i].includes("|"); i++) rows.push(cells(lines[i]));
      out.push({ kind: "table", head: headings, right, rows });
      continue;
    }
    const item = ITEM.exec(line);
    if (item) {
      const base = item[1].length;
      const ordered = /\d/.test(item[2]);
      const items: string[][] = [];
      let inner = 0;
      for (; i < lines.length; i++) {
        const next = ITEM.exec(lines[i]);
        if (next && next[1].length < base + 2 && /\d/.test(next[2]) === ordered && !RULE.test(lines[i])) {
          inner = lines[i].length - next[3].length;
          items.push([next[3]]);
        } else if (!lines[i].trim()) {
          // A blank line ends the list, unless what follows is more of it.
          const after = lines.slice(i + 1).find((l) => l.trim());
          const more = after === undefined ? null : ITEM.exec(after);
          if (after === undefined || !(indentOf(after) >= base + 2 || (more && more[1].length < base + 2 && /\d/.test(more[2]) === ordered))) break;
          items[items.length - 1].push("");
        } else if (indentOf(lines[i]) >= base + 2) items[items.length - 1].push(lines[i].slice(Math.min(inner, indentOf(lines[i]))));
        else if (!begins(i) && lines[i - 1].trim()) items[items.length - 1].push(lines[i].trim());
        else break;
      }
      out.push({ kind: "list", ordered, start: ordered ? parseInt(item[2], 10) : 1, items: items.map((b) => markdownBlocks(b.join("\n"))) });
      continue;
    }
    const body = [line.trim()];
    for (i++; i < lines.length && lines[i].trim() && !begins(i); i++) body.push(lines[i].trim());
    out.push({ kind: "p", text: body.join("\n") });
  }
  return out;
}

const INLINE = /(`+)(.+?)\1(?!`)|\*\*(?=\S)(.+?)(?<=\S)\*\*|(?<![\w*])\*(?=[^\s*])([^*]+?)(?<=\S)\*(?![\w*])|(?<!\w)_(?=\S)([^_]+?)(?<=\S)_(?!\w)|!?\[([^\]]*)\]\(([^)\s]+)[^)]*\)/s;

/** A line's emphasis, code and links. A link is its words, with the address on hover: a view's frame can't leave itself. */
export function inline(text: string): ReactNode[] {
  const out: ReactNode[] = [];
  let rest = text;
  for (let key = 0; rest; key++) {
    const m = INLINE.exec(rest);
    if (!m) break;
    if (m.index) out.push(rest.slice(0, m.index));
    if (m[1]) out.push(<code key={key}>{m[2].trim() || m[2]}</code>);
    else if (m[3]) out.push(<strong key={key}>{inline(m[3])}</strong>);
    else if (m[4] ?? m[5]) out.push(<em key={key}>{inline(m[4] ?? m[5])}</em>);
    else out.push(<span key={key} title={m[7]}>{m[6] ? inline(m[6]) : m[7]}</span>);
    rest = rest.slice(m.index + m[0].length);
  }
  if (rest) out.push(rest);
  return out;
}

function Blocks({ blocks }: { blocks: Block[] }) {
  return (
    <>
      {blocks.map((b, i) => {
        switch (b.kind) {
          case "p":
            return <p key={i}>{inline(b.text)}</p>;
          case "h":
            return <p key={i} className="exv-aa-h" role="heading" aria-level={Math.min(6, b.level + 2)}>{inline(b.text)}</p>;
          case "code":
            return <pre key={i} tabIndex={0}><code>{b.text}</code></pre>;
          case "hr":
            return <hr key={i} />;
          case "quote":
            return <blockquote key={i}><Blocks blocks={b.blocks} /></blockquote>;
          case "list": {
            const items = b.items.map((it, n) => (
              <li key={n}>{it.map((x, k) => (x.kind === "p" && !k ? <Fragment key={k}>{inline(x.text)}</Fragment> : <Blocks key={k} blocks={[x]} />))}</li>
            ));
            return b.ordered ? <ol key={i} start={b.start}>{items}</ol> : <ul key={i}>{items}</ul>;
          }
          case "table":
            return (
              <div key={i} className="exv-aa-rows" tabIndex={0}>
                <table>
                  <thead><tr>{b.head.map((h, n) => <th key={n} data-n={b.right[n] || undefined}>{inline(h)}</th>)}</tr></thead>
                  <tbody>{b.rows.map((r, n) => <tr key={n}>{b.head.map((_, k) => <td key={k} data-n={b.right[k] || undefined}>{inline(r[k] ?? "")}</td>)}</tr>)}</tbody>
                </table>
              </div>
            );
        }
      })}
    </>
  );
}

// -- figures -----------------------------------------------------------------------

const NUMBER = /^(U?(TINY|SMALL|BIG|HUGE)?INT(EGER)?|FLOAT|REAL|DOUBLE|DECIMAL.*)$/i;

/** A value as a table shows it. */
function shown(v: unknown): string {
  if (v === null || v === undefined) return "–";
  if (typeof v === "number") return v.toLocaleString("en", { maximumFractionDigits: Math.abs(v) >= 100 ? 2 : 4 });
  return typeof v === "object" ? JSON.stringify(v) : String(v);
}

function Rows({ figure: f, most }: { figure: AgentFigure; most: number }) {
  const [all, setAll] = useState(false);
  const rows = all ? f.rows : f.rows.slice(0, most);
  const left = f.rows.length - rows.length;
  return (
    <>
      <div className="exv-aa-rows" tabIndex={0} role="region" aria-label={`${f.title}: rows`}>
        <table>
          <thead><tr>{f.columns.map((c) => <th key={c.name} data-n={NUMBER.test(c.type) || undefined}>{c.name}</th>)}</tr></thead>
          <tbody>{rows.map((r, i) => <tr key={i}>{f.columns.map((c) => <td key={c.name} data-n={NUMBER.test(c.type) || undefined}>{shown(r[c.name])}</td>)}</tr>)}</tbody>
        </table>
      </div>
      {left > 0 && <button type="button" className="exv-aa-more" onClick={() => setAll(true)}>{`Show ${left.toLocaleString("en")} more ${left === 1 ? "row" : "rows"}`}</button>}
      {!left && f.truncated && <div className="exv-aa-dim">{`The first ${f.rows.length.toLocaleString("en")} rows`}</div>}
    </>
  );
}

/** `chart` over its rows, as wide as the answer and in the view's colours. Exported for tests. */
export function chartSpec(f: AgentFigure, el: Element, colors?: string[]): Record<string, unknown> {
  const css = getComputedStyle(el);
  const color = (name: string) => css.getPropertyValue(name).trim();
  const words = { labelColor: color("--muted"), titleColor: color("--muted"), labelFont: css.fontFamily, titleFont: css.fontFamily };
  const given = f.chart as Record<string, unknown>;
  const composed = ["facet", "hconcat", "vconcat", "concat", "repeat"].some((k) => k in given);
  return {
    ...(composed ? {} : { width: "container", height: 220 }),
    ...given,
    $schema: "https://vega.github.io/schema/vega-lite/v6.json",
    data: { values: f.rows },
    background: "transparent",
    autosize: { type: "fit-x", contains: "padding" },
    config: {
      ...(given.config as object | undefined),
      view: { stroke: null },
      mark: { color: color("--accent") },
      axis: { ...words, gridColor: color("--line"), domainColor: color("--line"), tickColor: color("--line") },
      legend: words,
      header: words,
      ...(colors?.length ? { range: { category: colors } } : {}),
    },
  };
}

// -- the component -----------------------------------------------------------------

/** Make the component over the runtime's `vega-embed` and its theme. */
export function createAgentAnswer({ draw, useDark }: { draw: DrawChart; useDark: () => boolean }) {
  function Chart({ figure, colors }: { figure: AgentFigure; colors?: string[] }) {
    const ref = useRef<HTMLDivElement>(null);
    const dark = useDark();
    const [error, setError] = useState<string | null>(null);
    const palette = colors?.join(";"); // a list written in the view's JSX is another one each time it draws
    useEffect(() => {
      const el = ref.current!;
      let gone = false;
      let done: (() => void) | undefined;
      setError(null);
      draw(el, chartSpec(figure, el, colors)).then(
        (r) => (gone ? r.finalize?.() : (done = r.finalize)),
        (e: unknown) => !gone && setError(e instanceof Error ? e.message : String(e)),
      );
      return () => {
        gone = true;
        done?.();
      };
    }, [figure, dark, palette]);
    return (
      <>
        <div ref={ref} style={{ width: "100%" }} role="img" aria-label={figure.title} />
        {error && <div className="exv-aa-bad" role="alert">{`This chart couldn't be drawn: ${error}`}</div>}
      </>
    );
  }

  function Words({ text }: { text: string }) {
    return <Blocks blocks={useMemo(() => markdownBlocks(text), [text])} />;
  }

  return function AgentAnswer({ message, tableRows = 20, colors, className, style }: AgentAnswerProps) {
    return (
      <div className={className ? `exv-aa ${className}` : "exv-aa"} style={style}>
        <style>{CSS}</style>
        {message.parts.map((p, i) =>
          p.type === "text" ? (
            // What a person wrote is shown as written.
            message.role === "user" ? <p key={i} style={{ whiteSpace: "pre-wrap" }}>{p.text}</p> : <Words key={i} text={p.text} />
          ) : (
            <figure key={p.figure.id}>
              <figcaption>{p.figure.title}</figcaption>
              {p.figure.error ? (
                <div className="exv-aa-bad" role="alert">{`Its figures couldn't be read: ${p.figure.error}`}</div>
              ) : p.figure.chart ? (
                <Chart figure={p.figure} colors={colors} />
              ) : (
                <Rows figure={p.figure} most={tableRows} />
              )}
            </figure>
          ),
        )}
        {message.status === "stopped" && <div className="exv-aa-dim">Stopped</div>}
        {message.status === "failed" && <div className="exv-aa-bad" role="alert">{message.error ?? "The agent could not answer."}</div>}
      </div>
    );
  };
}
