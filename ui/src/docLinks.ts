/*
 * Links from a project document to the graph: `[[node:risk_model]]`,
 * `[[view:status_board]]`, `[[doc:plan]]`, and `[[node:risk_model|the risk
 * model]]` for other words (exuvia/project.py `DOC_LINK`). Before the
 * Markdown is rendered each becomes an ordinary Markdown link to an address
 * of the page itself (`#exuvia-link/node/risk_model`), which the document's
 * link renderer opens in the workbench. Pure, so it is tested on its own
 * (docLinks.test.ts).
 */

export type DocLinkKind = "node" | "view" | "doc";
export interface DocLink {
  kind: DocLinkKind;
  target: string;
}

const LINK = /\[\[(node|view|doc):([^\]|\n]+?)(?:\|([^\]\n]*))?\]\]/g;
const PREFIX = "#exuvia-link/";

/** A link's words as Markdown link text: brackets and backslashes escaped. */
const words = (s: string) => s.replace(/[\\[\]]/g, (c) => `\\${c}`);

function linkLine(line: string): string {
  // Leave code spans as written: `[[node:x]]` in backticks is about the syntax.
  return line
    .split(/(`+[^`]*`+)/)
    .map((part, i) =>
      i % 2
        ? part
        : part.replace(LINK, (_m, kind: string, target: string, label?: string) => {
            const t = target.trim();
            return `[${words((label ?? "").trim() || t)}](${PREFIX}${kind}/${encodeURIComponent(t)})`;
          }),
    )
    .join("");
}

/** The document's text with every `[[kind:target]]` outside code turned into a Markdown link. */
export function withDocLinks(text: string): string {
  let fence: string | null = null;
  return text
    .split("\n")
    .map((line) => {
      const m = /^\s{0,3}(`{3,}|~{3,})/.exec(line);
      if (m) {
        if (fence === null) fence = m[1][0];
        else if (m[1][0] === fence) fence = null;
        return line;
      }
      return fence === null ? linkLine(line) : line;
    })
    .join("\n");
}

/** What a rendered link's address names, when it is one of these. */
export function docLinkOf(href: string): DocLink | null {
  if (!href.startsWith(PREFIX)) return null;
  const m = /^(node|view|doc)\/(.+)$/.exec(href.slice(PREFIX.length));
  if (!m) return null;
  try {
    return { kind: m[1] as DocLinkKind, target: decodeURIComponent(m[2]) };
  } catch {
    return null;
  }
}

const PART = /^[A-Za-z0-9_][A-Za-z0-9_.-]*$/;

/**
 * The path a document reference names, as the server reads it
 * (exuvia/project.py `doc_path`): `README` is README.md, `plan` and
 * `docs/plan.md` are docs/plan.md. Null for anything else.
 */
export function docPathOf(ref: string): string | null {
  const r = ref.trim();
  if (!r) return null;
  if (["readme", "readme.md"].includes(r.toLowerCase())) return "README.md";
  let parts = r.split("/");
  if (parts[0] === "docs") parts = parts.slice(1);
  if (parts.length && !parts[parts.length - 1].includes(".")) parts[parts.length - 1] += ".md";
  if (!parts.length || parts.length > 6 || !parts.every((p) => PART.test(p)) || !parts[parts.length - 1].endsWith(".md")) return null;
  return ["docs", ...parts].join("/");
}

/** A document's short name, as `[[doc:…]]` writes it. */
export function docNameOf(path: string): string {
  return path === "README.md" ? "README" : path.replace(/^docs\//, "").replace(/\.md$/, "");
}
