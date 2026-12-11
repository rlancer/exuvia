import { describe, expect, test } from "vitest";
import { busyUntil, describeCall, isBusy, LINGER_MS, NO_WORK, whoWorks, type AgentWork } from "./agentWork";

const ended = (at: number, by: string | null = "alice"): AgentWork => ({
  active: [],
  recent: [{ tool: "write_node", node: "prices", by, ok: true, at }],
  last_at: at,
});

describe("an outside agent at work", () => {
  test("is busy while a call goes on, and for a while after the last", () => {
    expect(isBusy(NO_WORK, 0)).toBe(false);
    const work = ended(100);
    expect(isBusy(work, 100_000 + LINGER_MS - 1)).toBe(true);
    expect(isBusy(work, 100_000 + LINGER_MS + 1)).toBe(false);
    expect(busyUntil(work)).toBe(100_000 + LINGER_MS);
    const going: AgentWork = { ...work, active: [{ id: 1, tool: "run_node", node: "slow", by: null, since: 100 }] };
    expect(isBusy(going, 10 ** 12)).toBe(true);
    expect(busyUntil(going)).toBeNull();
  });

  test("says what it is doing and whose it is", () => {
    expect(describeCall({ tool: "write_node", node: "prices" })).toBe("Writing prices");
    expect(describeCall({ tool: "run_node", node: "prices" })).toBe("Running prices");
    expect(describeCall({ tool: "list_nodes", node: null })).toBe("Looking over the nodes");
    expect(describeCall({ tool: "query_data", node: null })).toBe("Querying the data");
    expect(describeCall({ tool: "frobnicate_all", node: null })).toBe("frobnicate all");
    expect(whoWorks(ended(1))).toBe("alice's agent");
    expect(whoWorks(ended(1, null))).toBe("An agent");
  });
});
