import { describe, expect, it } from "vitest";
import type { HubListing, HubProject } from "./api";
import { hubCommands } from "./hubCommands";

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
