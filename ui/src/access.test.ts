import { describe, expect, it } from "vitest";
import { accessState, agentAccess, sideTabFor } from "./Access";
import { declined, RunDeclined, runAllowed, setRunGate } from "./runGate";

describe("a project whose code is managed elsewhere", () => {
  const locked = { source: "git: acme/etl", run_confirm: "Runs write the warehouse." };

  it("can be run by an editor but not edited by anyone", () => {
    const editor = accessState({ role: "owner", sharing: false, people: false, user: null, locked });
    expect(editor).toMatchObject({ canEdit: false, canRun: true, locked });
    const viewer = accessState({ role: "viewer", sharing: true, people: true, user: null, locked });
    expect(viewer).toMatchObject({ canEdit: false, canRun: false });
    expect(accessState({ role: "editor", sharing: true, people: true, user: null })).toMatchObject({ canEdit: true, canRun: true, locked: null });
  });

  it("offers the agent tab and read/run affordances to a locked project's editor, not its viewer, while keeping code-edit AI actions gated on canEdit", () => {
    const lockedOwner = accessState({ role: "owner", sharing: false, people: false, user: null, locked });
    const lockedEditor = accessState({ role: "editor", sharing: true, people: true, user: null, locked });
    const unlockedEditor = accessState({ role: "editor", sharing: true, people: true, user: null });
    const viewer = accessState({ role: "viewer", sharing: true, people: true, user: null, locked });
    const unlockedViewer = accessState({ role: "viewer", sharing: true, people: true, user: null });

    expect(agentAccess(lockedOwner, true)).toEqual({ tab: true, ask: true, edit: false });
    expect(agentAccess(lockedEditor, true)).toEqual({ tab: true, ask: true, edit: false });
    expect(agentAccess(lockedEditor, false)).toEqual({ tab: true, ask: false, edit: false });
    expect(agentAccess(unlockedEditor, true)).toEqual({ tab: true, ask: true, edit: true });
    expect(agentAccess(unlockedEditor, false)).toEqual({ tab: true, ask: false, edit: false });
    expect(agentAccess(viewer, true)).toEqual({ tab: false, ask: false, edit: false });
    expect(agentAccess(unlockedViewer, true)).toEqual({ tab: false, ask: false, edit: false });

    expect(sideTabFor("agent", agentAccess(lockedOwner, true).tab)).toBe("agent");
    expect(sideTabFor("agent", agentAccess(viewer, true).tab)).toBe("files");
    expect(sideTabFor("history", agentAccess(viewer, true).tab)).toBe("history");
  });

  it("starts a run only once the page's confirmation says yes", async () => {
    await expect(runAllowed()).resolves.toBeUndefined();
    setRunGate(() => Promise.resolve(false));
    const no = await runAllowed().catch((e: unknown) => e);
    expect(no).toBeInstanceOf(RunDeclined);
    expect(declined(no)).toBe(true);
    setRunGate(() => Promise.resolve(true));
    await expect(runAllowed()).resolves.toBeUndefined();
    setRunGate(null);
    expect(declined(new Error("x"))).toBe(false);
  });

  it("treats app_reader as a restricted viewer with no project management, run, or agent access", () => {
    const reader = accessState({
      role: "app_reader",
      sharing: false,
      people: false,
      user: { id: "bob", uid: "u2", user: "Bob", email: null, method: "oidc", role: "member" },
      app_access: { views: ["report"], approved_outputs: { report: ["summary"] }, approved_docs: { report: [] } },
    });
    expect(reader).toMatchObject({
      role: "viewer",
      isAppReader: true,
      canEdit: false,
      canRun: false,
      canManage: false,
    });
    expect(agentAccess(reader, true)).toEqual({ tab: false, ask: false, edit: false });
  });
});
