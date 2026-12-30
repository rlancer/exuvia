import type { Item } from "./chat";

/**
 * The agent's steps in words, as its chat lists them: what a step is doing
 * while it runs ("writing prices") and what it did once it has ended ("wrote
 * prices · 24 lines"). A tool starts before its arguments are here, so the
 * words stand without them.
 */

export type ToolStep = Extract<Item, { kind: "tool" }>;

/** Of each verb a tool's name starts with: while it runs, and after. */
const VERBS: Record<string, [string, string]> = {
  read: ["reading", "read"],
  write: ["writing", "wrote"],
  edit: ["editing", "edited"],
  delete: ["deleting", "deleted"],
  restore: ["restoring", "restored"],
  run: ["running", "ran"],
};

/** What a tool with nothing to name (or whose name says too little) is doing, and what it did. */
const WHOLE: Record<string, [string, string]> = {
  list_nodes: ["looking at the graph", "looked at the graph"],
  list_files: ["looking at the helper files", "looked at the helper files"],
  list_docs: ["looking at the documents", "looked at the documents"],
  list_views: ["looking at the views", "looked at the views"],
  list_revisions: ["looking at the history", "looked at the history"],
  list_tags: ["looking at the tags", "looked at the tags"],
  list_runs: ["looking at the runs", "looked at the runs"],
  list_packages: ["looking at the packages", "looked at the packages"],
  list_env: ["looking at the variables", "looked at the variables"],
  list_catalogs: ["looking at the data sources", "looked at the data sources"],
  list_resources: ["looking at the shared resources", "looked at the shared resources"],
  read_revision: ["reading an earlier version", "read an earlier version"],
  read_timeline: ["reading the timeline", "read the timeline"],
  read_run: ["reading a run's log", "read a run's log"],
  cancel_run: ["cancelling a run", "cancelled a run"],
  backfill: ["replaying the graph over a range", "replayed the graph over a range"],
  rename_project: ["renaming the project", "renamed the project"],
  describe_project: ["describing the project", "described the project"],
  version: ["checking the exuvia version", "checked the exuvia version"],
  guide: ["reading the guide", "read the guide"],
  // The compact agent's two tools (exuvia/guide.py), when what they were to call was left out.
  read: ["looking at the project", "looked at the project"],
  write: ["changing the project", "changed the project"],
  ask: ["asking you something", "asked you something"],
};

/** The same for a tool that acts on something it names: the words that go before the name. */
const ON: Record<string, [string, string]> = {
  read_tag: ["reading the tag", "read the tag"],
  create_tag: ["tagging", "tagged"],
  delete_tag: ["deleting the tag", "deleted the tag"],
  read_view: ["reading the view", "read the view"],
  write_view: ["setting up the view", "set up the view"],
  delete_view: ["deleting the view", "deleted the view"],
  read_view_log: ["reading the console of", "read the console of"],
  interact_view: ["trying out", "tried out"],
  screenshot_view: ["looking at a picture of", "looked at a picture of"],
  read_rows: ["reading the rows of", "read the rows of"],
  edit_rows: ["changing rows of", "changed rows of"],
  define_param: ["setting the parameter", "set the parameter"],
  delete_param: ["deleting the parameter", "deleted the parameter"],
  set_stage: ["arranging the stage", "arranged the stage"],
  delete_stage: ["deleting the stage", "deleted the stage"],
  describe_integration: ["looking at the integration", "looked at the integration"],
  describe_catalog: ["looking at the data source", "looked at the data source"],
  browse_catalog: ["looking through", "looked through"],
  request_secret: ["asking for the secret", "asked for the secret"],
  request_env: ["asking to change", "asked to change"],
  request_resource: ["asking for access to", "asked for access to"],
  withdraw_resource_request: ["taking back the request for", "took back the request for"],
  request_packages: ["asking for the package", "asked for the package"],
  add_view_packages: ["adding the view package", "added the view package"],
};

const text = (v: unknown): string => (Array.isArray(v) ? v.map(text).filter(Boolean).join(", ") : typeof v === "string" ? v : "");

/** The rows a run wrote. The summary may be JSON cut short. */
function rowsOf(summary: string | undefined): string {
  const m = summary?.match(/"rows":\s*(\d+)/);
  return m ? ` · ${Number(m[1]).toLocaleString()} rows` : "";
}

export function toolLabel(it: ToolStep): string {
  const i = it.input ?? {};
  const say = ([now, done]: [string, string]) => (it.ok === undefined ? now : done);
  const lines = typeof i.lines === "number" ? ` · ${i.lines} lines` : "";
  switch (it.name) {
    case "run_node":
      return `${say(VERBS.run)} ${text(i.name) || "a node"}${it.ok === false ? " · failed" : rowsOf(it.summary)}`;
    case "query_data": {
      const sql = text(i.sql).replace(/\s+/g, " ").slice(0, 80);
      return sql ? `query: ${sql}` : say(["querying the data", "queried the data"]);
    }
    case "show": {
      if (text(i.view)) return `${say(["showing the view", "showed the view"])} ${text(i.view)}${it.ok === false ? " · failed" : ""}`;
      const what = i.chart ? "chart" : "table";
      return `${say([`drawing a ${what}`, `drew a ${what}`])}${text(i.title) ? `: ${text(i.title)}` : ""}${it.ok === false ? " · failed" : ""}`;
    }
    case "read_data_file":
      return text(i.path) ? `${say(["looking into", "looked into"])} ${text(i.path)}` : say(["looking at the data files", "looked at the data files"]);
    case "docs":
      if (text(i.topic)) return `${say(VERBS.read)} the docs: ${text(i.topic)}`;
      if (text(i.query)) return `${say(["searching", "searched"])} the docs: ${text(i.query)}`;
      return say(["looking at the docs", "looked at the docs"]);
    case "report_issue":
      return `${say(["drafting an issue report", "drafted an issue report"])}${text(i.title) ? `: ${text(i.title).slice(0, 80)}` : ""}`;
  }
  if (WHOLE[it.name]) return say(WHOLE[it.name]);
  // The file of a view goes by both: "sales/App.tsx".
  const on = [text(i.name) || text(i.packages) || text(i.id), text(i.path)].filter(Boolean).join("/");
  if (ON[it.name]) return on ? `${say(ON[it.name])} ${on}` : say(ON[it.name]);
  const [verb, ...rest] = it.name.split("_");
  if (VERBS[verb] && rest.length) return `${say(VERBS[verb])} ${on || `a ${rest.join(" ")}`}${lines}`;
  // An outside MCP server's tool (exuvia/agent_mcp.py): <server>__<tool>.
  const cut = it.name.indexOf("__");
  return cut > 0 ? `${it.name.slice(0, cut)}: ${it.name.slice(cut + 2)}` : it.name.replace(/_/g, " ");
}

/**
 * What a step answered, as its detail shows it. The answer is the model's: for
 * a call that failed it is often JSON, cut short, with the message a person
 * wants inside it.
 */
export function stepDetail(it: ToolStep): string {
  const said = it.summary ?? "";
  if (it.ok !== false) return said;
  const error = said.match(/"error":\s*("(?:[^"\\]|\\.)*")/)?.[1];
  if (!error) return said;
  try {
    return String(JSON.parse(error));
  } catch {
    return said;
  }
}
