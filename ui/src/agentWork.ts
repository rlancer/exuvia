/**
 * What an outside agent (an MCP client, `exuvia tool`) is doing in the
 * project, as the event stream sends it (`agent_work`, exuvia/agentwork.py),
 * and how the workbench words it while it lights up (AgentWorking.tsx).
 */

/** A call going on now. */
export interface AgentCall {
  id: number;
  tool: string;
  /** What it is on: a node, view, helper ... named in its arguments. */
  node: string | null;
  /** The person it signed in as; null: a hub nobody signs in to, the API token, or hidden from a share link. */
  by: string | null;
  since: number;
}

/** A call that ended. */
export interface AgentCallDone {
  tool: string;
  node: string | null;
  by: string | null;
  ok: boolean;
  at: number;
}

export interface AgentWork {
  active: AgentCall[];
  /** Newest first. */
  recent: AgentCallDone[];
  /** When a call last started or ended (epoch seconds). */
  last_at: number | null;
}

export const NO_WORK: AgentWork = { active: [], recent: [], last_at: null };

/**
 * How long after its last call an agent still counts as working: its model
 * thinks between calls. exuvia/agentwork.py LINGER_S is the same.
 */
export const LINGER_MS = 20_000;

/** Whether the agent is working at `now` (ms): a call going on, or one ended less than LINGER_MS ago. */
export function isBusy(work: AgentWork, now: number): boolean {
  if (work.active.length) return true;
  return work.last_at !== null && now - work.last_at * 1000 < LINGER_MS;
}

/** When it stops counting as busy with no more calls (ms), or null while a call goes on. */
export function busyUntil(work: AgentWork): number | null {
  if (work.active.length || work.last_at === null) return null;
  return work.last_at * 1000 + LINGER_MS;
}

/** What a tool does, as a verb: "write_node" is "Writing". */
function verb(tool: string): string {
  const exact: Record<string, string> = {
    run_node: "Running",
    cancel_run: "Cancelling a run of",
    query_data: "Querying the data",
    read_data_file: "Looking into a data file",
    screenshot_view: "Looking at",
    interact_view: "Trying out",
    request_secret: "Asking for the secret",
    request_env: "Proposing a change to a variable",
    restore_revision: "Restoring",
    docs: "Reading the docs",
    version: "Checking the version",
  };
  if (exact[tool]) return exact[tool];
  const [head] = tool.split("_");
  const verbs: Record<string, string> = {
    write: "Writing",
    edit: "Editing",
    delete: "Deleting",
    read: "Reading",
    list: "Looking over",
    get: "Reading",
    set: "Setting",
    add: "Adding",
    create: "Creating",
    rename: "Renaming",
    move: "Moving",
  };
  return verbs[head] ?? tool.replace(/_/g, " ");
}

/** A call in words: "Writing prices", "Looking over the nodes". */
export function describeCall(call: { tool: string; node: string | null }): string {
  const v = verb(call.tool);
  if (call.node) return `${v} ${call.node}`;
  const what = call.tool.split("_").slice(1).join(" ");
  if (v === verb("list_x") && what) return `${v} the ${what}`;
  return v;
}

/** The call to name now: the newest going on, else the last that ended. */
export function latestCall(work: AgentWork): { tool: string; node: string | null; by: string | null } | null {
  return work.active.at(-1) ?? work.recent[0] ?? null;
}

/** Who is working, in words. */
export function whoWorks(work: AgentWork): string {
  const by = latestCall(work)?.by;
  return by ? `${by}'s agent` : "An agent";
}
