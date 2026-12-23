import { describe, expect, it } from "vitest";
import type { HubListing, HubProject } from "./api";
import { hubCommands, typedAhead } from "./hubCommands";

const project = (id: string, opened_at: number | null, more: Partial<HubProject> = {}): HubProject => ({ id, name: id, nodes: 1, loaded: true, opened_at, ...more });

const listing: HubListing = {
  projects: [project("old", 10), project("new", 30), project("mid", 20, { group: { id: "g1", name: "Research" } }), project("never", null)],
  templates: [],
  auth: false,
  sharing: null,
  groups: [{ id: "g1", name: "Research", owner: null, access: "owner", projects: 1, variables: 0 }],
};

describe("hub commands", () => {
  it("lists the other projects, the one used last first, and leaves out the one open", () => {
    const ids = hubCommands(listing, { place: { page: "project", id: "new" }, isAdmin: false })
      .filter((c) => c.group === "Projects")
      .map((c) => c.id);
    expect(ids).toEqual(["project:mid", "project:old", "project:never"]);
  });

  it("lists only the most recent until something is typed, from inside a project", () => {
    const shown = hubCommands(listing, { place: { page: "project", id: "new" }, isAdmin: false, recent: 1 }).filter((c) => c.group === "Projects");
    expect(shown.map((c) => !!c.isTypedOnly)).toEqual([false, true, true]);
  });

  it("keeps what is only open to everyone on the hub until something is typed, after the person's own", () => {
    const mixed = { ...listing, projects: [project("open", 99, { named: false }), project("own", 1, { named: true })] };
    const shown = hubCommands(mixed, { place: { page: "home" }, isAdmin: true }).filter((c) => c.group === "Projects");
    expect(shown.map((c) => [c.id, !!c.isTypedOnly])).toEqual([["project:own", false], ["project:open", true]]);
  });

  it("finds a project by its group, and offers the groups and the pages it is not on", () => {
    const all = hubCommands(listing, { place: { page: "home" }, isAdmin: true });
    expect(all.find((c) => c.id === "project:mid")?.keywords).toContain("Research");
    expect(all.map((c) => c.id)).toContain("group:g1");
    expect(all.map((c) => c.id)).toContain("go:admin");
    expect(all.map((c) => c.id)).not.toContain("go:home");
    expect(hubCommands(listing, { place: { page: "admin" }, isAdmin: true }).map((c) => c.id)).not.toContain("go:admin");
    expect(hubCommands(listing, { place: { page: "admin" }, isAdmin: false }).map((c) => c.id)).toContain("go:home");
  });
});

describe("keys typed while the menu loads (#396)", () => {
  const key = (k: string, more: Partial<KeyboardEvent> = {}) => ({ key: k, ctrlKey: false, metaKey: false, altKey: false, isComposing: false, ...more });

  it("keeps what is typed, Backspace included", () => {
    let kept = "";
    for (const k of ["v", "o", "x", "Backspace", "l", " "]) kept = typedAhead(kept, key(k)) ?? kept;
    expect(kept).toBe("vol ");
  });

  it("leaves shortcuts and keys that are not typing alone", () => {
    expect(typedAhead("a", key("k", { ctrlKey: true }))).toBeNull();
    expect(typedAhead("a", key("k", { metaKey: true }))).toBeNull();
    expect(typedAhead("a", key("ArrowDown"))).toBeNull();
    expect(typedAhead("a", key("Shift"))).toBeNull();
    expect(typedAhead("a", key("e", { isComposing: true }))).toBeNull();
  });
});
