import { describe, expect, it } from "vitest";
import { backupLine, dueIn, projectState } from "./AdminBackup";
import type { BackupProject, BackupStatus } from "./api";

const NOW = 1_800_000_000;

const status = (over: Partial<BackupStatus> = {}): BackupStatus => ({
  enabled: true,
  remote: "https://github.com/me/backup.git",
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
  ...over,
});

const project = (over: Partial<BackupProject> = {}): BackupProject => ({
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
  ...over,
});

describe("the backup to git", () => {
  it("says when the next backup runs", () => {
    expect(dueIn(NOW + 10, NOW)).toBe("now");
    expect(dueIn(NOW + 240, NOW)).toBe("in 4 min");
    expect(dueIn(NOW + 3 * 3600, NOW)).toBe("in 3 h");
  });

  it("says where the backup stands", () => {
    expect(backupLine(status({ enabled: false, remote: null }), NOW)).toBe("Not set up yet.");
    expect(backupLine(status({ enabled: false }), NOW)).toBe("Switched off.");
    expect(backupLine(status({ enabled: false, remote: null, managed: true }), NOW)).toBe("Switched off.");
    expect(backupLine(status({ running: true }), NOW)).toBe("Backing up now…");
    expect(backupLine(status(), NOW)).toBe("Not backed up yet.");
    expect(backupLine(status({ last_ok_at: NOW - 120 }), NOW)).toMatch(/^Last backed up .*\. Every saved change is in it\.$/);
    expect(backupLine(status({ last_ok_at: NOW - 120, pending: true, due_at: NOW + 300 }), NOW)).toMatch(
      /Changes since then are backed up in 5 min\.$/,
    );
  });

  it("shows a project's last backup as a state", () => {
    expect(projectState(project())).toBeNull();
    expect(projectState(project({ ok: true }))).toBe("success");
    expect(projectState(project({ ok: false, error: "push refused" }))).toBe("error");
    expect(projectState(project({ ok: false, included: false }))).toBeNull();
  });
});
