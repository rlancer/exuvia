import { describe, expect, it } from "vitest";
import { mirrorLine, mirrorOrder } from "./Mirror";
import type { MirrorProject, MirrorStatus } from "./api";

const NOW = 1_800_000_000;

const status = (over: Partial<MirrorStatus> = {}): MirrorStatus => ({
  enabled: true,
  remote: "https://github.com/me/code.git",
  managed: false,
  manage_url: null,
  branch: "exuvia",
  username: null,
  token: "saved",
  pending: false,
  due_at: null,
  running: false,
  failures: 0,
  attention: false,
  last_run_at: null,
  last_ok_at: null,
  last_error: null,
  tip: null,
  projects: [],
  git: true,
  can_edit: true,
  user: "u1",
  ...over,
});

const project = (over: Partial<MirrorProject> = {}): MirrorProject => ({
  id: "sales",
  name: "Sales",
  folder: "sales",
  included: true,
  ok: null,
  error: null,
  revision: null,
  commit: null,
  attempted_at: null,
  folder_fixed: false,
  role: "owner",
  owned: true,
  allowed: true,
  ...over,
});

describe("mirrorLine", () => {
  it("says whether the mirror is set up, and when it next pushes", () => {
    expect(mirrorLine(status({ enabled: false, remote: null }), NOW)).toBe("Not set up yet.");
    expect(mirrorLine(status({ enabled: false }), NOW)).toBe("Switched off.");
    expect(mirrorLine(status({ enabled: false, remote: null, managed: true }), NOW)).toBe("Switched off.");
    expect(mirrorLine(status({ running: true }), NOW)).toBe("Pushing now…");
    expect(mirrorLine(status(), NOW)).toBe("Not pushed yet.");
    expect(mirrorLine(status({ last_ok_at: NOW - 30, pending: true, due_at: NOW + 240 }), NOW)).toMatch(/pushed in 4 min\.$/);
  });
});

describe("mirrorOrder", () => {
  it("lists your projects first, then the ones you can edit, then the ones you no longer can", () => {
    const order = mirrorOrder([
      project({ id: "gone", name: "Alpha", owned: false, allowed: false, role: null }),
      project({ id: "edit", name: "Beta", owned: false, role: "editor" }),
      project({ id: "mine2", name: "Zeta" }),
      project({ id: "mine1", name: "Gamma" }),
    ]);
    expect(order.map((p) => p.id)).toEqual(["mine1", "mine2", "edit", "gone"]);
  });
});
