import { describe, expect, it, vi } from "vitest";
import type { AgentEvent, AgentMessage as Asking, ShownRows } from "../api";
import { chartSpec, markdownBlocks } from "./AgentAnswer";
import { ViewAgent } from "./agentChat";
import type { AgentNews } from "./protocol";
import { ask, internal, resetAgent, stopAgent } from "./sdk";

const settle = () => new Promise((r) => setTimeout(r, 0));
const ROWS: ShownRows = { columns: [{ name: "month", type: "VARCHAR" }, { name: "n", type: "BIGINT" }], rows: [["Jan", 1], ["Feb", 2]], truncated: false, changed: [], gone: [] };

/** An agent whose server's side is played by the test. */
function played(rows: () => Promise<ShownRows> = async () => ROWS) {
  const asked: { body: Asking; say: (e: AgentEvent) => void; end: (e?: Error) => void }[] = [];
  const told: [number, AgentNews][] = [];
  const cancelled: string[] = [];
  const agent = new ViewAgent({
    stream: (body, say) => new Promise((ok, no) => asked.push({ body, say, end: (e) => (e ? no(e) : ok()) })),
    cancel: async (id) => void cancelled.push(id),
    rows,
    view: () => ({ name: "desk", params: { as_of: "2026-01-01" }, context: { region: "north" } }),
    tell: (turn, news) => void told.push([turn, news]),
  });
  return { agent, asked, told, cancelled };
}

describe("the page's side of a view's chat", () => {
  it("asks as the view, for what it shows, and tells the answer in order", async () => {
    let read: (r: ShownRows) => void = () => {};
    const { agent, asked, told } = played(() => new Promise((ok) => (read = ok)));
    const taken = agent.ask(1, "why?");
    await settle();
    expect(asked[0].body).toEqual({ message: "why?", session_id: null, selected: null, in_view: true, view: { name: "desk", params: { as_of: "2026-01-01" }, context: { region: "north" } } });
    const { say, end } = asked[0];
    say({ type: "session", session_id: "s1" });
    await taken;
    say({ type: "tool", id: "t1", name: "query_data", input: { sql: "select secret from t" } });
    say({ type: "tool_result", id: "t1", name: "query_data", ok: true, summary: "[[1]]" });
    say({ type: "tool_result", id: "t2", name: "show", ok: true, summary: "", shown: { id: "f1", title: "By month", at: 0, sql: "select 1", chart: null } });
    say({ type: "text", text: "It rose." });
    say({ type: "done" });
    end();
    await settle();
    expect(told.map(([, n]) => n.type)).toEqual(["step", "step"]); // the words wait for the figure's rows
    expect(JSON.stringify(told)).not.toContain("secret"); // nor SQL, nor a tool's answer
    read(ROWS);
    await settle();
    expect(told.slice(2).map(([, n]) => n)).toEqual([
      { type: "figure", figure: { id: "f1", title: "By month", sql: "select 1", chart: null, columns: ROWS.columns, rows: [{ month: "Jan", n: 1 }, { month: "Feb", n: 2 }], truncated: false, error: null } },
      { type: "step", text: null },
      { type: "text", text: "It rose." },
      { type: "end", status: "done", error: null },
    ]);
    void agent.ask(2, "and now?");
    await settle();
    expect(asked[1].body.session_id).toBe("s1");
  });

  it("says why it can't be asked, and how an answer failed", async () => {
    const { agent, asked, told } = played();
    const refused = agent.ask(1, "hi");
    await settle();
    asked[0].say({ type: "error", error: "view desk does not offer the agent" });
    asked[0].end();
    await expect(refused).rejects.toThrow(/does not offer/);
    expect(told).toEqual([]);

    const taken = agent.ask(2, "hi");
    await settle();
    asked[1].say({ type: "session", session_id: "s1" });
    await taken;
    await expect(agent.ask(3, "again")).rejects.toThrow(/still answering/);
    asked[1].say({ type: "text", text: "It" });
    asked[1].end(new Error("connection lost"));
    await settle();
    expect(told.at(-1)).toEqual([2, { type: "end", status: "failed", error: "connection lost" }]);
  });

  it("stops the answer on the server too, even before it has begun there, and keeps the conversation", async () => {
    const { agent, asked, told, cancelled } = played();
    void agent.ask(1, "hi");
    await settle();
    agent.stop();
    expect(told).toEqual([[1, { type: "end", status: "stopped", error: null }]]);
    void agent.ask(2, "next");
    await settle();
    expect(asked).toHaveLength(1); // not before the stopped one has ended
    asked[0].say({ type: "session", session_id: "s1" });
    expect(cancelled).toEqual(["s1"]);
    asked[0].say({ type: "text", text: "late" });
    asked[0].end();
    await settle();
    expect(told).toHaveLength(1);
    expect(asked[1].body).toMatchObject({ message: "next", session_id: "s1" });
    agent.reset();
    asked[1].say({ type: "session", session_id: "s1" });
    asked[1].end();
    void agent.ask(3, "afresh");
    await settle();
    expect(asked[2].body.session_id).toBeNull();
  });
});

describe("ask() in a view", () => {
  const connect = (call: (method: string, args: unknown) => Promise<unknown>) =>
    internal.connect(call as never, { name: "desk", title: "", entry: "App.tsx", reads: [], actions: ["ask"], bundle: {} as never }, { params: {}, specs: [] }, false);

  it("resolves with the answer: its words by paragraph, its figures between them", async () => {
    let turn = 0;
    connect(async (m, a) => void (m === "ask" && (turn = (a as { turn: number }).turn)));
    const answer = ask("  why? ");
    await expect(ask("more")).rejects.toThrow(/still answering/);
    const figure = { id: "f", title: "T", sql: "", chart: null, columns: [], rows: [], truncated: false, error: null };
    for (const n of [
      { type: "text", text: "Let me" }, { type: "text", text: " look." }, { type: "step", text: "querying the data" }, { type: "step", text: null },
      { type: "figure", figure }, { type: "text", text: "It rose." }, { type: "step", text: "reading prices" }, { type: "end", status: "done", error: null },
    ] as AgentNews[]) internal.agentNews(turn, n);
    expect(await answer).toMatchObject({
      role: "agent", status: "done", error: null, text: "Let me look.\n\nIt rose.",
      parts: [{ type: "text", text: "Let me look." }, { type: "figure", figure }, { type: "text", text: "It rose." }],
    });
  });

  it("gives what can't be asked as a failed answer, and one stopped or reset as stopped", async () => {
    connect(() => Promise.reject(new Error("No model is set up")));
    expect(await ask("hi")).toMatchObject({ status: "failed", error: "No model is set up", text: "" });
    await expect(ask(" ")).rejects.toThrow(TypeError);
    let turn = 0;
    connect(async (m, a) => {
      if (m === "ask") turn = (a as { turn: number }).turn;
      if (m === "askStop") internal.agentNews(turn, { type: "end", status: "stopped", error: null });
    });
    const stopped = ask("hi");
    await stopAgent();
    expect((await stopped).status).toBe("stopped");
    const left = ask("hi");
    await resetAgent();
    expect((await left).status).toBe("stopped");
  });
});

describe("a chart in an answer", () => {
  it("is drawn over its rows in the view's colours, its categories in those the view gives", () => {
    vi.stubGlobal("getComputedStyle", () => ({ fontFamily: "Inter", getPropertyValue: (name: string) => ` ${name}` }));
    const figure = { id: "f", title: "T", sql: "", chart: { mark: "line" }, columns: [], rows: [{ n: 1 }], truncated: false, error: null };
    const spec = chartSpec(figure, null as never);
    expect(spec).toMatchObject({ mark: "line", width: "container", data: { values: [{ n: 1 }] }, config: { mark: { color: "--accent" }, axis: { gridColor: "--line" } } });
    expect(spec.config).not.toHaveProperty("range");
    expect(chartSpec(figure, null as never, ["#e58a5b", "#f4e9dd"]).config).toMatchObject({ range: { category: ["#e58a5b", "#f4e9dd"] } });
    expect(chartSpec({ ...figure, chart: { hconcat: [] } }, null as never)).not.toHaveProperty("width");
    vi.unstubAllGlobals();
  });
});

describe("markdownBlocks", () => {
  it("reads what an agent writes", () => {
    const md = "## Costs\nThey **rose**\nby 4%.\n\n1. One\n   - a\n   - b\n2. Two\n\n| month | n |\n|:--|--:|\n| Jan | 1 |\n\n```sql\nselect 1 -- | x |\n```\n> note\n\n---\n- x\n\n- y\nend";
    expect(markdownBlocks(md)).toEqual([
      { kind: "h", level: 2, text: "Costs" },
      { kind: "p", text: "They **rose**\nby 4%." },
      { kind: "list", ordered: true, start: 1, items: [
        [{ kind: "p", text: "One" }, { kind: "list", ordered: false, start: 1, items: [[{ kind: "p", text: "a" }], [{ kind: "p", text: "b" }]] }],
        [{ kind: "p", text: "Two" }],
      ] },
      { kind: "table", head: ["month", "n"], right: [false, true], rows: [["Jan", "1"]] },
      { kind: "code", text: "select 1 -- | x |" },
      { kind: "quote", blocks: [{ kind: "p", text: "note" }] },
      { kind: "hr" },
      { kind: "list", ordered: false, start: 1, items: [[{ kind: "p", text: "x" }], [{ kind: "p", text: "y\nend" }]] },
    ]);
  });

  it("takes any prefix of an answer, as one being written is", () => {
    const md = "# A\n- one\n  1. two\n\n```py\nx = 1\n```\n| a | b |\n|---|---|\n| 1 | 2 |\n> q\n***\n* z";
    for (let i = 0; i <= md.length; i++) expect(Array.isArray(markdownBlocks(md.slice(0, i)))).toBe(true);
  });
});
