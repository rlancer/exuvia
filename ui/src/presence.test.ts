import { describe, expect, it } from "vitest";
import { doing, isSaveConflict, names, onNode, others, people, savedBy, SESSION_ID, type PresenceSession } from "./presence";

const s = (session: string, t: Partial<PresenceSession> = {}): PresenceSession => ({
  session, name: null, user: null, link: false, since: 0, node: null, editing: false, ...t,
});

describe("who else is here", () => {
  const alice1 = s("a1", { name: "alice", user: "u-a", node: "prices", editing: true });
  const alice2 = s("a2", { name: "alice", user: "u-a", node: "returns" });
  const bob = s("b1", { name: "bob", user: "u-b", node: "prices" });
  const anon = s("x1");
  const link = s("l1", { link: true });

  it("leaves this tab out", () => {
    expect(others([s(SESSION_ID), bob]).map((x) => x.session)).toEqual(["b1"]);
    expect(SESSION_ID).toMatch(/^[0-9a-f-]{32,36}$/);
  });

  it("shows each person once, with every tab of theirs", () => {
    const ps = people([alice1, bob, alice2, anon, link], "carol");
    expect(ps.map((p) => p.label)).toEqual(["alice", "bob", "Another tab or person", "Someone with the share link"]);
    expect(ps[0].sessions.map((x) => x.session)).toEqual(["a1", "a2"]);
  });

  it("calls your own other tab you", () => {
    expect(people([alice1], "alice")[0].label).toBe("You (another tab)");
  });

  it("says what each is doing", () => {
    const [a, b, x] = people([alice1, alice2, bob, anon], null);
    expect(doing(a)).toBe("alice · editing prices · on returns");
    expect(doing(b)).toBe("bob · on prices");
    expect(doing(x)).toBe("Another tab or person · here");
  });

  it("lists those on a node, editors first", () => {
    expect(onNode([bob, alice2, alice1], "prices").map((x) => x.session)).toEqual(["a1", "b1"]);
  });

  it("names a few people as a sentence", () => {
    const c = s("c1", { name: "carol" });
    const d = s("d1", { name: "dan" });
    expect(names([], null)).toBe("");
    expect(names([bob], null)).toBe("bob");
    expect(names([alice1, alice2, bob], null)).toBe("alice and bob");
    expect(names([alice1, bob, c], null)).toBe("alice, bob and carol");
    expect(names([alice1, bob, c, d], null)).toBe("alice, bob and 2 others");
  });

  it("knows a save conflict from any other error detail", () => {
    expect(isSaveConflict({ conflict: true, message: "x", source: "", source_hash: "h", revision: null })).toBe(true);
    expect(isSaveConflict("prices was changed")).toBe(false);
    expect(isSaveConflict(null)).toBe(false);
  });

  it("says who saved the version that conflicts", () => {
    expect(savedBy({ author: "bob", origin: "ui" })).toBe("bob");
    expect(savedBy({ author: "alice", origin: "agent" })).toBe("The agent");
    expect(savedBy({ author: null, origin: "file" })).toBe("An editor outside exuvia");
    expect(savedBy(null)).toBe("Someone");
  });
});
