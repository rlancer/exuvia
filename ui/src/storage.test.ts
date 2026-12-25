import { describe, expect, it } from "vitest";
import type { StorageState } from "./api";
import { files, fmtDurable, otherPlaces, places, ratio, underPrefix } from "./Storage";

describe("storage", () => {
  it("tells compression as how many times smaller, or nothing", () => {
    expect(ratio(3400, 1000)).toBe("3.4×");
    expect(ratio(25_000, 1000)).toBe("25×");
    expect(ratio(0, 1000)).toBe("");
    expect(ratio(1000, 0)).toBe("");
  });

  it("counts files in words", () => {
    expect(files(1)).toBe("1 file");
    expect(files(1200)).toBe(`${(1200).toLocaleString()} files`);
  });

  it("formats durable remote sizes cleanly including unknown and partial sizes", () => {
    expect(fmtDurable(null, false, 3)).toBe("unknown");
    expect(fmtDurable(1024, true, 0)).toBe("1 KB");
    expect(fmtDurable(1024, false, 2)).toBe("1 KB (+ 2 unknown)");
    expect(fmtDurable(1024, false, 0)).toBe("1 KB (partial)");
  });

  it("lists the project's own files beside .exuvia's parts, largest first", () => {
    const s = {
      code: { bytes: 50, files: 4 },
      state: [
        { key: "artifacts", label: "Node outputs", bytes: 900, files: 3 },
        { key: "exuvia.db", label: "Records database", bytes: 20, files: 1 },
      ],
      other_local: [
        { key: "parts", label: "Extracted parts (cache)", bytes: 300, files: 2, rebuildable: true },
        { key: "code", label: "Project files", bytes: 50, files: 4, rebuildable: false },
      ],
    } as unknown as StorageState;
    expect(places(s).map((p) => p.key)).toEqual(["artifacts", "code", "exuvia.db"]);
    expect(places(s)[1].label).toBe("Project files");
    expect(otherPlaces(s).map((p) => [p.key, p.rebuildable])).toEqual([
      ["parts", true],
      ["code", false],
    ]);
  });

  it("names a stored file under its node's prefix, and in full when it is kept elsewhere", () => {
    expect(underPrefix("s3://b/p/px/a.parquet", "s3://b/p/px/")).toBe("a.parquet");
    expect(underPrefix("s3://b/p/px/parts/a.json", "s3://b/p/px/")).toBe("parts/a.json");
    expect(underPrefix("s3://b/p/other/a.parquet", "s3://b/p/px/")).toBe("s3://b/p/other/a.parquet");
    expect(underPrefix("a.parquet", null)).toBe("a.parquet");
  });
});
