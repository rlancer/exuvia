/**
 * The workbench's address (the part after `#`), read and written in one
 * place. Pure, so it is tested on its own (route.test.ts).
 *
 *   (none)               the graph
 *   #notebook            the graph read as a notebook; #notebook/<node> on that node's cell
 *   #views               the views; #views/<name> that view, rendered
 *   #data                the tables the graph builds and queries over them; #data/<node> one table,
 *                        #data/<node>.<output> one table output of a node with several,
 *                        #data/<folder>/<file> one file of a folder of files
 *   #sources             external data catalogs and OAuth integrations inside the Data tab;
 *                        #sources/<id> one source open
 *   #docs                the documents; #docs/<name> one (README, plan, research/notes)
 *   #timeline            what the nodes posted; #timeline/<node> one node's posts
 *   #history             the code's history
 *   #settings            how the project runs and what it keeps: packages, environment, schedule, storage
 *   #schedule            when the graph runs by itself
 *   #storage             what the project keeps on disk
 *   #files/<path>        a file where it lives: a node on the graph, a view's
 *                        file in its Code tab, a helper (lib/…) in the editor,
 *                        a document (README.md, docs/…) under Docs
 *   #env, #env=<NAME>    the Environment dialog (on that variable)
 */
export type Route =
  | { page: "graph" }
  | { page: "notebook"; node: string | null }
  | { page: "views"; view: string | null }
  /** `table` is what the Data tab shows (a node, `<node>.<output>`, or `<folder>/<file>`); null: the query workspace. */
  | { page: "data"; table: string | null }
  /** External data sources (public catalogs and OAuth accounts) inside the Data tab; null: overview. */
  | { page: "sources"; source: string | null }
  /** `doc` is the document's short name: `README`, `plan`, `research/notes`. */
  | { page: "docs"; doc: string | null }
  | { page: "timeline"; node: string | null }
  | { page: "history" }
  | { page: "settings" }
  | { page: "schedule" }
  | { page: "storage" }
  | { page: "file"; path: string }
  | { page: "env"; name: string | null };

import { docNameOf, docPathOf } from "./docLinks";

const NAME = "[a-z_][a-z0-9_]*";
const SOURCE_ID = "[a-z0-9][a-z0-9_-]*";

/** The route an address names; anything else (or nothing) is the graph. */
export function parse(hash: string): Route {
  const h = hash.startsWith("#") ? hash : `#${hash}`;
  let m: RegExpExecArray | null;
  if ((m = new RegExp(`^#notebook(?:/(${NAME}))?$`).exec(h))) return { page: "notebook", node: m[1] ?? null };
  if ((m = new RegExp(`^#views(?:/(${NAME}))?$`).exec(h))) return { page: "views", view: m[1] ?? null };
  if ((m = new RegExp(`^#data(?:/(${NAME}(?:\\.${NAME})?))?$`).exec(h))) return { page: "data", table: m[1] ?? null };
  if ((m = new RegExp(`^#data/(${NAME})/(.+)$`).exec(h))) {
    try {
      return { page: "data", table: `${m[1]}/${decodeURIComponent(m[2])}` };
    } catch {
      /* a malformed address */
    }
  }
  if ((m = new RegExp(`^#sources(?:/(${SOURCE_ID}))?$`).exec(h))) return { page: "sources", source: m[1] ?? null };
  if (h === "#docs") return { page: "docs", doc: null };
  if ((m = /^#docs\/(.+)$/.exec(h))) {
    try {
      const path = docPathOf(decodeURI(m[1]));
      if (path) return { page: "docs", doc: docNameOf(path) };
    } catch {
      /* a malformed address */
    }
  }
  if ((m = new RegExp(`^#timeline(?:/(${NAME}))?$`).exec(h))) return { page: "timeline", node: m[1] ?? null };
  if (h === "#history") return { page: "history" };
  if (h === "#settings") return { page: "settings" };
  if (h === "#schedule") return { page: "schedule" };
  if (h === "#storage") return { page: "storage" };
  if ((m = /^#env(?:=([A-Za-z_][A-Za-z0-9_]{0,127}))?$/.exec(h))) return { page: "env", name: m[1] ?? null };
  if ((m = /^#files\/(.+)$/.exec(h))) {
    try {
      return { page: "file", path: decodeURI(m[1]) };
    } catch {
      /* a malformed address */
    }
  }
  return { page: "graph" };
}

/** The address of a route: `""` for the graph, which has none of its own. */
export function format(r: Route): string {
  switch (r.page) {
    case "graph":
      return "";
    case "notebook":
      return r.node ? `#notebook/${r.node}` : "#notebook";
    case "views":
      return r.view ? `#views/${r.view}` : "#views";
    case "data":
      return r.table ? `#data/${r.table.split("/").map(encodeURIComponent).join("/")}` : "#data";
    case "sources":
      return r.source ? `#sources/${r.source}` : "#sources";
    case "docs":
      return r.doc ? `#docs/${encodeURI(r.doc)}` : "#docs";
    case "timeline":
      return r.node ? `#timeline/${r.node}` : "#timeline";
    case "history":
    case "settings":
    case "schedule":
    case "storage":
      return `#${r.page}`;
    case "file":
      return `#files/${encodeURI(r.path)}`;
    case "env":
      return r.name ? `#env=${r.name}` : "#env";
  }
}

/** What the main area shows: the graph, the views, the data, the documents, the timeline, the settings, the schedule, storage, a shared helper, or the code's history. */
export type Mode = "graph" | "views" | "data" | "settings" | "schedule" | "storage" | "helper" | "doc" | "timeline" | "history";

/** A project document: README.md at the root, or Markdown under docs/ (exuvia/project.py `doc_path`). */
export function isDocPath(path: string): boolean {
  return path === "README.md" || /^docs\/(?:[A-Za-z0-9_][A-Za-z0-9_.-]*\/)*[A-Za-z0-9_][A-Za-z0-9_.-]*\.md$/.test(path);
}
/** How Graph mode shows the graph: drawn on the canvas, or read as a notebook. */
export type Layout = "canvas" | "notebook";

/** Where the workbench opens for a route: its mode, and the node, view (and file), helper or document (its path) it opens on. */
export interface Landing {
  mode: Mode;
  layout?: Layout;
  node?: string;
  view?: { view: string; file?: string };
  helper?: string;
  doc?: string;
  /** The node the timeline is filtered to. */
  timelineNode?: string;
  /** The table the Data tab opens on. */
  table?: string;
  /** The external data source the Data tab opens on (`""` for the sources overview). */
  source?: string;
}

export function landing(r: Route): Landing {
  switch (r.page) {
    case "notebook":
      return { mode: "graph", layout: "notebook", ...(r.node ? { node: r.node } : {}) };
    case "views":
      return r.view ? { mode: "views", view: { view: r.view } } : { mode: "views" };
    case "data":
      return r.table ? { mode: "data", table: r.table } : { mode: "data" };
    case "sources":
      return { mode: "data", source: r.source ?? "" };
    case "docs": {
      const doc = r.doc ? docPathOf(r.doc) : null;
      return doc ? { mode: "doc", doc } : { mode: "doc" };
    }
    case "timeline":
      return r.node ? { mode: "timeline", timelineNode: r.node } : { mode: "timeline" };
    case "history":
    case "settings":
    case "schedule":
    case "storage":
      return { mode: r.page };
    case "file": {
      const node = /^nodes\/([^/]+)\.(py|sql)$/.exec(r.path);
      if (node) return { mode: "graph", node: node[1] };
      const view = /^views\/([^/]+)\/(.+)$/.exec(r.path);
      if (view) return { mode: "views", view: { view: view[1], file: view[2] } };
      if (r.path.startsWith("lib/")) return { mode: "helper", helper: r.path };
      if (isDocPath(r.path)) return { mode: "doc", doc: r.path };
      return { mode: "graph" };
    }
    default:
      return { mode: "graph" };
  }
}

/** The address a mode is left at: the views and history lists, the settings, the schedule, the open helper, document or table, or the graph's. */
export function routeOf(
  mode: Mode,
  helper: string | null,
  doc: string | null = null,
  timelineNode: string | null = null,
  table: string | null = null,
  source: string | null = null,
): Route {
  switch (mode) {
    case "views":
    case "history":
    case "settings":
    case "schedule":
    case "storage":
      return mode === "views" ? { page: "views", view: null } : { page: mode };
    case "helper":
      return helper ? { page: "file", path: helper } : { page: "graph" };
    case "doc":
      return { page: "docs", doc: doc ? docNameOf(doc) : null };
    case "timeline":
      return { page: "timeline", node: timelineNode };
    case "data":
      if (source !== null) return { page: "sources", source: source || null };
      return { page: "data", table };
    default:
      return { page: "graph" };
  }
}
