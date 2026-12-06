import { describe, expect, it } from "vitest";
import { onPageEvent, publishPageEvent, type PageEvent } from "./pageEvents";

describe("the page's event stream, handed on", () => {
  it("reaches each listener until it stops listening", () => {
    const a: PageEvent[] = [];
    const b: PageEvent[] = [];
    const offA = onPageEvent((e) => a.push(e));
    const offB = onPageEvent((e) => b.push(e));
    publishPageEvent({ type: "agent_event", session_id: "s1" });
    offA();
    publishPageEvent({ type: "hello" });
    offB();
    publishPageEvent({ type: "graph" });
    expect(a.map((e) => e.type)).toEqual(["agent_event"]);
    expect(b.map((e) => e.type)).toEqual(["agent_event", "hello"]);
  });

  it("lets a listener stop from inside its own call without skipping the others", () => {
    const seen: string[] = [];
    const off = onPageEvent(() => {
      seen.push("first");
      off();
    });
    const off2 = onPageEvent(() => seen.push("second"));
    publishPageEvent({ type: "agent_event" });
    publishPageEvent({ type: "agent_event" });
    off2();
    expect(seen).toEqual(["first", "second", "second"]);
  });
});
