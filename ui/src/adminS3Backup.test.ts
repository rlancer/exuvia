import { describe, expect, it } from "vitest";
import { s3BackupLine, s3BackupRule } from "./AdminS3Backup";
import type { S3BackupStatus } from "./api";

const NOW = Date.now() / 1000;

const status = (over: Partial<S3BackupStatus> = {}): S3BackupStatus => ({
  configured: true,
  where: "s3://backups/hub/",
  every_hours: 1,
  keep_days: 30,
  storage_class: null,
  running: false,
  next_at: null,
  failures: 0,
  last_error: null,
  prune_error: null,
  list_error: null,
  backups: [],
  ...over,
});
const made = { name: "exuvia-hub-20270102T100000Z.tar.gz", at: NOW - 600, bytes: 2048, class: "STANDARD" };

describe("the backups in a bucket", () => {
  it("says where they stand", () => {
    expect(s3BackupLine(status(), NOW)).toBe("Not backed up yet.");
    expect(s3BackupLine(status({ running: true }), NOW)).toBe("Backing up now…");
    expect(s3BackupLine(status({ backups: [made], next_at: NOW + 3000 }), NOW)).toMatch(/^Last backed up .*\. Next one in 50 min\.$/);
    expect(s3BackupLine(status({ last_error: "refused", failures: 1, next_at: NOW + 300 }), NOW)).toBe("Not backed up yet. Next try in 5 min.");
  });

  it("does not say there are none when the bucket can't be listed", () => {
    expect(s3BackupLine(status({ list_error: "403" }), NOW)).not.toContain("Not backed up yet");
  });

  it("says how often and how long", () => {
    expect(s3BackupRule(status())).toContain("every hour. Those of the last 24 hours are kept, and the first one of each day for 30 days.");
    expect(s3BackupRule(status({ storage_class: "GLACIER_IR" }))).toContain("the first one of each day for 30 days, in GLACIER_IR.");
    expect(s3BackupRule(status({ every_hours: 6, keep_days: 0 }))).toBe("The hub exports itself to the bucket every 6 hours. Every one is kept.");
  });
});
