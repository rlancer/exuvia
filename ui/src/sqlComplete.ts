/**
 * SQL completion for every SQL editor, the way the DuckDB UI completes:
 * from DuckDB itself. The tables and columns are the outputs a query reads
 * (`GET /api/sql/tables`), the functions, keywords and types DuckDB's own
 * catalog (`GET /api/sql/dictionary`, with each function's signatures and
 * documentation). Which of them come first depends on where the cursor is:
 *
 * - after `from` / `join` (and a `,` in a from list): tables, then table functions;
 * - after `x.`: the columns of `x`, a table or an alias the statement gives
 *   one (`from prices p` … `p.`), or the tables of a node with several outputs;
 * - after `::` or `cast(x as`: types;
 * - anywhere else in an expression: the columns of the tables the statement
 *   reads, then functions, keywords and tables.
 *
 * `sqlCompletions` is the pure part (text and cursor in, options out);
 * `duckdbSql()` is the editor extension: highlighting plus this completion.
 */
import { LanguageSupport } from "@codemirror/language";
import type { Completion, CompletionContext, CompletionResult } from "@codemirror/autocomplete";
import { PostgreSQL } from "@codemirror/lang-sql";
import type { EditorView } from "@uiw/react-codemirror";
import { api, getGraphParams } from "./api";

export interface SqlTable {
  /** null for a node with one table; the node's name for one with several (`node.part`). */
  schema: string | null;
  name: string;
  columns: { name: string; type: string }[];
}

export interface SqlFunction {
  name: string;
  kind: "scalar" | "aggregate" | "window" | "table";
  signatures: string[];
  description: string | null;
  example: string | null;
}

export interface SqlDictionary {
  functions: SqlFunction[];
  keywords: string[];
  reserved: string[];
  types: string[];
}

export interface SqlCatalog {
  tables: SqlTable[];
  dictionary: SqlDictionary;
}

// ---------------------------------------------------------------- tokens

type TokenKind = "word" | "quoted" | "string" | "comment" | "number" | "punct";

export interface Token {
  kind: TokenKind;
  from: number;
  to: number;
  /** A word lowercased, a quoted name without its quotes, punctuation as written. */
  text: string;
}

/** DuckDB SQL as tokens. A string or comment left open runs to the end. */
export function tokenize(src: string): Token[] {
  const out: Token[] = [];
  let i = 0;
  while (i < src.length) {
    const c = src[i];
    const start = i;
    if (/\s/.test(c)) {
      i++;
      continue;
    }
    if (c === "-" && src[i + 1] === "-") {
      const nl = src.indexOf("\n", i);
      i = nl < 0 ? src.length : nl;
      out.push({ kind: "comment", from: start, to: i, text: "" });
    } else if (c === "/" && src[i + 1] === "*") {
      const end = src.indexOf("*/", i + 2);
      i = end < 0 ? src.length : end + 2;
      out.push({ kind: "comment", from: start, to: i, text: "" });
    } else if (c === "'" || c === '"') {
      i++;
      for (;;) {
        const end = src.indexOf(c, i);
        if (end < 0) {
          i = src.length;
          break;
        }
        if (src[end + 1] === c) {
          i = end + 2; // '' or "" inside
          continue;
        }
        i = end + 1;
        break;
      }
      const closed = i - start >= 2 && src[i - 1] === c;
      const body = src.slice(start + 1, closed ? i - 1 : i);
      out.push(
        c === "'"
          ? { kind: "string", from: start, to: i, text: "" }
          : { kind: "quoted", from: start, to: i, text: body.replaceAll('""', '"') },
      );
    } else if (/[A-Za-z_]/.test(c)) {
      while (i < src.length && /[\w$]/.test(src[i])) i++;
      out.push({ kind: "word", from: start, to: i, text: src.slice(start, i).toLowerCase() });
    } else if (/[0-9]/.test(c)) {
      while (i < src.length && /[\w.]/.test(src[i])) i++;
      out.push({ kind: "number", from: start, to: i, text: "" });
    } else {
      i += c === ":" && src[i + 1] === ":" ? 2 : 1;
      out.push({ kind: "punct", from: start, to: i, text: src.slice(start, i) });
    }
  }
  return out;
}

// ---------------------------------------------------------------- the statement around the cursor

/** Words that end a table reference: never an alias. */
const NOT_ALIAS = new Set([
  "where", "join", "on", "using", "left", "right", "inner", "outer", "full", "cross", "natural", "positional",
  "asof", "anti", "semi", "lateral", "group", "order", "having", "qualify", "window", "limit", "offset", "union",
  "intersect", "except", "select", "from", "set", "returning", "sample", "tablesample", "pivot", "unpivot", "as",
  "values", "with", "by", "fetch", "for",
]);

/** Words after which a table name comes. */
const TABLE_BEFORE = new Set(["from", "join", "update", "into", "table", "describe", "summarize", "pivot", "unpivot"]);

/** Words that start a clause, to tell which one the cursor is in. */
const CLAUSES = new Set([
  "select", "from", "join", "where", "on", "using", "group", "order", "having", "qualify", "window", "limit",
  "set", "values", "returning", "update", "into",
]);

const isName = (t: Token | undefined): t is Token => !!t && (t.kind === "quoted" || t.kind === "word");

export interface Scope {
  /** What a name the statement reads (a table or its alias) stands for: the table's `schema.name` or name. */
  names: Map<string, string>;
  /** The tables the statement reads, as `schema.name` or name. */
  tables: string[];
  /** The names `with x as (…)` gives. */
  ctes: string[];
}

/** The tables a statement reads, with their aliases, and its CTEs. */
export function scopeOf(tokens: Token[]): Scope {
  const names = new Map<string, string>();
  const tables: string[] = [];
  const ctes: string[] = [];
  for (let i = 0; i < tokens.length; i++) {
    const t = tokens[i];
    // with x as ( … ), y as ( … )
    if (isName(t) && tokens[i + 1]?.text === "as" && tokens[i + 2]?.text === "(") {
      const before = tokens[i - 1];
      if (before && (before.text === "with" || before.text === "recursive" || before.text === ",")) ctes.push(t.text);
    }
    if (t.kind !== "word" || !(t.text === "from" || t.text === "join" || t.text === "update")) continue;
    let j = i + 1;
    for (;;) {
      if (!isName(tokens[j]) || (tokens[j].kind === "word" && NOT_ALIAS.has(tokens[j].text))) break;
      let table = tokens[j].text;
      j++;
      if (tokens[j]?.text === "." && isName(tokens[j + 1])) {
        table = `${table}.${tokens[j + 1].text}`;
        j += 2;
      }
      if (!tables.includes(table)) tables.push(table);
      names.set(table, table);
      const last = table.slice(table.lastIndexOf(".") + 1);
      if (!names.has(last)) names.set(last, table);
      if (tokens[j]?.text === "as") j++;
      const alias = tokens[j];
      if (isName(alias) && !(alias.kind === "word" && NOT_ALIAS.has(alias.text))) {
        names.set(alias.text, table);
        j++;
        if (tokens[j]?.text === "(") {
          // An alias's column names: from t as x(a, b).
          while (j < tokens.length && tokens[j].text !== ")") j++;
          j++;
        }
      }
      if (t.text !== "from" || tokens[j]?.text !== ",") break;
      j++;
    }
  }
  return { names, tables, ctes };
}

type Place = "table" | "type" | "afterTable" | "expr";

/** Where the cursor is, from the tokens before it (`before`, the word being typed left out). */
export function placeOf(before: Token[]): Place {
  const prev = before[before.length - 1];
  if (!prev) return "expr";
  if (prev.text === "::") return "type";
  if (prev.kind === "word" && TABLE_BEFORE.has(prev.text)) return "table";
  // Walk back over balanced parentheses to the clause the cursor is in, and the parenthesis it is inside.
  let depth = 0;
  let clause: string | null = null;
  let open: number | null = null;
  for (let i = before.length - 1; i >= 0; i--) {
    const t = before[i];
    if (t.text === ")") depth++;
    else if (t.text === "(") {
      if (depth === 0) {
        open = i;
        break;
      }
      depth--;
    } else if (depth === 0 && t.kind === "word" && CLAUSES.has(t.text)) {
      clause = t.text;
      break;
    }
  }
  if (prev.text === "as" && open !== null) {
    const fn = before[open - 1];
    if (fn && (fn.text === "cast" || fn.text === "try_cast")) return "type";
  }
  if (clause === "from" || clause === "join") {
    if (prev.text === ",") return "table";
    if (prev.text === ")" || isName(prev)) return "afterTable";
  }
  return "expr";
}

// ---------------------------------------------------------------- options

const PLAIN = /^[a-z_][a-z0-9_]*$/;

/** A name as SQL writes it: in double quotes unless it is a plain lowercase word that is not reserved. */
export function ident(name: string, reserved: Set<string>): string {
  return PLAIN.test(name) && !reserved.has(name) ? name : `"${name.replaceAll('"', '""')}"`;
}

const qualified = (t: SqlTable) => (t.schema ? `${t.schema}.${t.name}` : t.name);

/** A function name inserted with its parentheses, the cursor between them (none added before a `(`). */
function callApply(name: string) {
  return (view: EditorView, _c: Completion, from: number, to: number) => {
    const call = view.state.sliceDoc(to, to + 1) !== "(";
    view.dispatch({
      changes: { from, to, insert: call ? `${name}()` : name },
      selection: { anchor: from + name.length + (call ? 1 : 0) },
      userEvent: "input.complete",
    });
  };
}

/** A function's signatures, description and example, for the panel beside the list. */
function functionInfo(f: SqlFunction): () => Node {
  return () => {
    const box = document.createElement("div");
    box.className = "cm-sql-info";
    for (const s of f.signatures) {
      const sig = document.createElement("div");
      sig.className = "cm-sql-signature";
      sig.textContent = s;
      box.append(sig);
    }
    if (f.description) {
      const d = document.createElement("div");
      d.className = "cm-sql-description";
      d.textContent = f.description.replaceAll("`", "");
      box.append(d);
    }
    if (f.example) {
      const e = document.createElement("div");
      e.className = "cm-sql-example";
      e.textContent = f.example;
      box.append(e);
    }
    return box;
  };
}

function tableInfo(t: SqlTable): string {
  const cols = t.columns.slice(0, 12).map((c) => `${c.name}  ${c.type}`);
  if (t.columns.length > 12) cols.push(`… ${t.columns.length - 12} more`);
  return cols.join("\n");
}

// How the kinds rank against each other where several fit (CodeMirror adds this to how well each matches).
const BOOST = { inScope: 60, table: 50, alias: 45, keywordHere: 40, common: 20, fn: 0, keyword: -10, other: -30 };

/** Keywords an expression is made of, ranked over functions there. */
const COMMON = new Set([
  "and", "or", "not", "in", "is", "null", "like", "ilike", "between", "as", "asc", "desc", "from", "where", "group",
  "order", "by", "having", "limit", "case", "when", "then", "else", "end", "distinct", "over", "partition", "true",
  "false", "exists", "join", "on", "union", "all", "qualify", "window", "filter", "exclude", "replace", "using",
  "with", "cast", "interval", "select", "nulls", "first", "last",
]);

/** How a statement starts. */
const STARTS = [
  "select", "from", "with", "describe", "summarize", "pivot", "unpivot", "values", "explain", "insert", "create",
];

/** Words worth offering right after a table reference. */
const AFTER_TABLE = [
  "where", "join", "left join", "inner join", "full join", "cross join", "positional join", "asof join", "on",
  "using", "as", "group by", "order by", "having", "qualify", "limit", "union", "union by name", "window", "sample",
];

export interface SqlCompletions {
  from: number;
  options: Completion[];
  validFor: RegExp;
}

/**
 * What to offer at `pos` in `doc`: null when nothing should open (inside a
 * string or a comment, or nothing typed and not asked for with Ctrl-Space).
 */
export function sqlCompletions(doc: string, pos: number, explicit: boolean, catalog: SqlCatalog): SqlCompletions | null {
  const all = tokenize(doc);
  if (all.some((t) => inside(t, pos, doc))) return null;
  // The statement the cursor is in: between the semicolons around it.
  let start = 0;
  let end = all.length;
  for (let i = 0; i < all.length; i++) {
    if (all[i].text !== ";") continue;
    if (all[i].to <= pos) start = i + 1;
    else {
      end = i;
      break;
    }
  }
  const stmt = all.slice(start, end).filter((t) => t.kind !== "comment");
  // The word being typed (possibly a quoted name still open), and what is before it.
  const word = /"?[\w$]*$/.exec(doc.slice(0, pos))![0];
  const quoted = word.startsWith('"');
  const from = pos - word.length + (quoted ? 1 : 0);
  const before = stmt.filter((t) => t.to <= from - (quoted ? 1 : 0));
  if (!word && !explicit && before[before.length - 1]?.text !== ".") return null;
  if (/^\d/.test(word)) return null;

  const { dictionary } = catalog;
  const reserved = new Set(dictionary.reserved);
  const upper = word.length > 0 && word === word.toUpperCase() && /[A-Z]/.test(word);
  const kw = (k: string) => (upper ? k.toUpperCase() : k);
  const scope = scopeOf(stmt);
  const byName = new Map(catalog.tables.map((t) => [qualified(t), t]));
  const validFor = /^[\w$]*$/;
  // In a name still in double quotes: only names, closed with their quote.
  const done = (r: SqlCompletions): SqlCompletions => {
    if (!quoted) return r;
    const close = doc[pos] === '"' ? "" : '"';
    const names = r.options.filter((o) => o.type === "property" || o.type === "class" || o.type === "namespace");
    return { ...r, options: names.map((o) => ({ ...o, apply: o.label.replaceAll('"', '""') + close })) };
  };

  // x. — the columns of x, or the tables of a node with several outputs.
  const prev = before[before.length - 1];
  if (prev?.text === "." && isName(before[before.length - 2])) {
    const q = before[before.length - 2];
    const head = before[before.length - 3]?.text === "." && isName(before[before.length - 4]) ? `${before[before.length - 4].text}.${q.text}` : q.text;
    const options: Completion[] = [];
    const table = byName.get(scope.names.get(head) ?? head) ?? byName.get(scope.names.get(q.text) ?? q.text);
    if (table) {
      table.columns.forEach((c, i) =>
        options.push({ label: c.name, apply: ident(c.name, reserved), type: "property", detail: c.type, boost: 99 - Math.min(i, 99) }),
      );
    }
    for (const t of catalog.tables)
      if (t.schema === q.text) options.push({ label: t.name, apply: ident(t.name, reserved), type: "class", detail: `${t.columns.length} columns`, info: tableInfo(t) });
    return done({ from, options, validFor });
  }

  const place = placeOf(before);
  const options: Completion[] = [];
  const tableOptions = (boost: number, skip = new Set<string>()) => {
    const schemas = new Set<string>();
    for (const t of catalog.tables) {
      if (t.schema) schemas.add(t.schema);
      else if (!skip.has(t.name)) options.push({ label: t.name, apply: ident(t.name, reserved), type: "class", detail: `${t.columns.length} columns`, info: tableInfo(t), boost });
    }
    for (const s of schemas)
      options.push({ label: s, apply: ident(s, reserved), type: "namespace", detail: "several outputs", boost });
    for (const c of scope.ctes) options.push({ label: c, type: "class", detail: "with", boost });
  };
  const functionOptions = (kinds: SqlFunction["kind"][], boost: number) => {
    for (const f of dictionary.functions) {
      if (!kinds.includes(f.kind)) continue;
      options.push({
        label: f.name,
        type: "function",
        detail: f.kind === "scalar" ? undefined : f.kind,
        info: functionInfo(f),
        apply: callApply(f.name),
        boost,
      });
    }
  };
  /** Every other keyword, after the ones `first` offers higher. */
  const keywordOptions = (boost: number, first: string[] = []) => {
    for (const k of first) options.push({ label: kw(k), type: "keyword", boost: BOOST.keywordHere });
    for (const k of dictionary.keywords) if (!first.includes(k)) options.push({ label: kw(k), type: "keyword", boost });
  };

  if (!before.length) {
    // The start of a statement: what it does.
    keywordOptions(BOOST.keyword, STARTS);
  } else if (place === "type") {
    for (const t of dictionary.types) options.push({ label: kw(t), type: "type" });
  } else if (place === "table") {
    tableOptions(BOOST.table);
    functionOptions(["table"], BOOST.fn);
    options.push({ label: kw("select"), type: "keyword", boost: BOOST.other });
  } else if (place === "afterTable") {
    keywordOptions(BOOST.keyword, AFTER_TABLE);
  } else {
    // The columns of the tables the statement reads (of every table when it reads none yet).
    const read = scope.tables.map((n) => byName.get(n)).filter((t): t is SqlTable => !!t);
    const shown = read.length ? read : catalog.tables;
    const seen = new Map<string, Completion>();
    for (const t of shown)
      for (const c of t.columns) {
        const had = seen.get(c.name);
        if (had) {
          had.detail = `${had.detail}, ${t.name}`;
          continue;
        }
        const o: Completion = {
          label: c.name,
          apply: ident(c.name, reserved),
          type: "property",
          detail: `${c.type} · ${t.name}`,
          boost: read.length ? BOOST.inScope : BOOST.other,
        };
        seen.set(c.name, o);
        options.push(o);
      }
    // The names the statement gives its tables, to qualify a column with.
    for (const [name, table] of scope.names)
      if (name !== table || !table.includes("."))
        options.push({ label: name, type: "variable", detail: name === table ? "table" : table, boost: BOOST.alias });
    functionOptions(["scalar", "aggregate", "window"], BOOST.fn);
    for (const k of dictionary.keywords)
      options.push({ label: kw(k), type: "keyword", boost: COMMON.has(k) ? BOOST.common : BOOST.keyword });
    tableOptions(BOOST.other, new Set(scope.names.keys()));
  }
  return done({ from, options, validFor });
}

/** Whether `pos` is inside the string or comment `t` (a line comment runs to its line's end, an open one to the doc's). */
function inside(t: Token, pos: number, doc: string): boolean {
  if (t.kind !== "string" && t.kind !== "comment") return false;
  if (pos <= t.from || pos > t.to) return false;
  if (pos < t.to) return true;
  // At its end: still in it when it is a line comment, or it was never closed.
  if (t.kind === "comment") return doc.startsWith("--", t.from) || !doc.startsWith("*/", t.to - 2) || t.to - t.from < 4;
  return t.to - t.from < 2 || doc[t.to - 1] !== "'" || openQuote(doc.slice(t.from, t.to));
}

/** Whether a string token's last quote is an escaped one ('it''), so the string is still open. */
function openQuote(s: string): boolean {
  let n = 0;
  for (const c of s) if (c === "'") n++;
  return n % 2 === 1;
}

// ---------------------------------------------------------------- the editor extension

let dictionary: Promise<SqlDictionary> | null = null;
let tables: { at: number; params: string; list: Promise<SqlTable[]> } | null = null;
// How long a list of tables is used before it is asked for again (a run can add one).
const TABLES_FOR_MS = 5000;

async function catalog(): Promise<SqlCatalog> {
  dictionary ??= api.sqlDictionary().catch((e) => {
    dictionary = null;
    throw e;
  });
  const params = JSON.stringify(getGraphParams());
  if (!tables || tables.params !== params || Date.now() - tables.at > TABLES_FOR_MS)
    tables = { at: Date.now(), params, list: api.sqlTables().catch(() => []) };
  const [d, t] = await Promise.all([dictionary.catch(() => EMPTY), tables.list]);
  return { tables: t, dictionary: d };
}

const EMPTY: SqlDictionary = { functions: [], keywords: [], reserved: [], types: [] };

/** The completion source; `before` is SQL the editor's text is read after (see `duckdbSql`). */
function source(before: string) {
  return async (ctx: CompletionContext): Promise<CompletionResult | null> => {
    const doc = before + ctx.state.doc.toString();
    const pos = before.length + ctx.pos;
    // Decide whether to open before asking the server.
    if (!sqlCompletions(doc, pos, ctx.explicit, { tables: [], dictionary: EMPTY })) return null;
    const cat = await catalog();
    if (ctx.aborted) return null;
    const r = sqlCompletions(doc, pos, ctx.explicit, cat);
    return r && { ...r, from: r.from - before.length };
  };
}

/**
 * DuckDB SQL for an editor: highlighting (PostgreSQL's, the closest
 * dialect) and this completion. `before` is SQL the editor's text continues,
 * for an editor that holds part of a statement: the filter box holds a
 * condition, completed as `select * from <its table> where <the condition>`.
 */
export function duckdbSql(before = ""): LanguageSupport {
  return new LanguageSupport(PostgreSQL.language, PostgreSQL.language.data.of({ autocomplete: source(before) }));
}
