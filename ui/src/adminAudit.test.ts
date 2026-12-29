import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { ACTIONS, actionLine, detailLine } from "./AdminAudit";

const entry = (action: string, target: string | null = null, target_name: string | null = null) => ({ action, target, target_name });

describe("the audit log in words", () => {
  it("has words for every action the hub records, and for no other", () => {
    const source = readFileSync(fileURLToPath(new URL("../../exuvia/audit.py", import.meta.url)), "utf8");
    const recorded = [...source.matchAll(/^ {4}Rule\("[A-Z]+", (?:_\w+ \+ )?(?:"[^"]*"|_\w+), "([^"]+)"/gm)].map((m) => m[1]);
    expect(recorded.length).toBeGreaterThan(50);
    expect(Object.keys(ACTIONS).sort()).toEqual([...new Set(["sign_in", ...recorded])].sort());
  });

  it("names what it was done to: by its name, else its id", () => {
    expect(actionLine(entry("variable.set", "DB_PASSWORD"))).toBe("Set the variable DB_PASSWORD");
    expect(actionLine(entry("group.delete", "g1", "Finance"))).toBe("Delete the group Finance");
    expect(actionLine(entry("group.delete", "g1", "$& Co"))).toBe("Delete the group $& Co");
    expect(actionLine(entry("something.new", "x"))).toBe("something.new x");
  });

  it("gives the rest by name rather than id", () => {
    expect(detailLine({ user: "u1", user_name: "Grace", role: "editor" })).toBe("user: Grace, role: editor");
    expect(detailLine({ secret: true, projects: ["a", "b"], reads: [] })).toBe("secret: yes, projects: a, b, reads: none");
    expect(detailLine({ viewers: { run: true, chat: false } })).toBe("viewers can run: yes, viewers can chat: no");
    expect(detailLine({})).toBe("");
  });
});
