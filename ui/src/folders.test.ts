import { describe, expect, it } from "vitest";
import type { FileCheck, SourceFileInfo } from "./api";
import { addedText, amongThem, droppedFiles, freeName, isDocument, isSpreadsheet, nextSteps, pagesText, sha256, splitKey, tableName, toSend, whereTo, type Chosen } from "./folders";

const chosen = (id: number, name: string, size: number, check: FileCheck | null): Chosen => ({ id, file: { name, size } as File, sha: null, check, keepBoth: false });
const info = (id: string, filename: string, more: Partial<SourceFileInfo> = {}): SourceFileInfo => ({ id, filename, size: 1, pages: null, has_text: null, status: "new", ...more });

describe("names", () => {
  it("makes a table's name of a file's, and one nothing has", () => {
    expect(tableName("Freight Rates 2027.xlsx", [])).toBe("freight_rates_2027");
    expect(tableName("rates.xlsx", ["rates", "rates_2"])).toBe("rates_3");
    expect(tableName("2027.csv", [])).toBe("table");
    expect(tableName("предложение.xlsx", ["table"])).toBe("table_2");
    expect(freeName("contracts_text", ["contracts"])).toBe("contracts_text");
  });

  it("puts a dropped folder in the one of its name, or offers its name for a new one", () => {
    expect(whereTo("Supplier Contracts", [], [])).toEqual({ to: null, name: "supplier_contracts" });
    expect(whereTo("Contracts", ["archive", "contracts"], ["archive", "contracts"]).to).toBe("contracts");
    expect(whereTo("Invoices", ["archive"], ["archive", "invoices"])).toEqual({ to: "archive", name: "invoices_2" });
    expect(whereTo("договоры", [], []).name).toBe("uploads");
    expect(whereTo(null, [], ["uploads"])).toEqual({ to: null, name: "uploads_2" });
  });

  it("reads a folder and a file from an address, whatever the file is called", () => {
    expect(splitKey("contracts")).toEqual({ folder: "contracts", file: null });
    expect(splitKey("contracts/a (2).b.pdf")).toEqual({ folder: "contracts", file: "a (2).b.pdf" });
  });

  it("knows what reads as a table and what has text", () => {
    expect(["a.XLSX", "a.csv", "a.xls", "a.pdf", "csv"].map(isSpreadsheet)).toEqual([true, true, false, false, false]);
    expect(isDocument({ filename: "a.pdf", has_text: true })).toBe(true);
    expect(isDocument({ filename: "scan.pdf", has_text: false })).toBe(false);
    expect(isDocument({ filename: "a.docx", has_text: null })).toBe(true);
    expect(isDocument({ filename: "a.png", has_text: null })).toBe(false);
  });
});

describe("what is sent", () => {
  it("passes over what is there and what is too big, and waits for the rest", () => {
    const all = [chosen(1, "new.pdf", 5, { status: "new" }), chosen(2, "same.pdf", 5, { status: "same" }), chosen(3, "big.zip", 50, { status: "new" }), chosen(4, "next.pdf", 5, { status: "changed" }), chosen(5, "asked.pdf", 5, null), chosen(6, "maybe.pdf", 5, { status: "unknown" })];
    expect(toSend(all, 10).map((f) => f.id)).toEqual([1, 4, 6]);
  });

  it("sends the same contents once, and keeps two files that share a name", () => {
    const f = (id: number, name: string, sha: string | null, check: FileCheck | null = { status: "new" }) => ({ ...chosen(id, name, 5, check), sha });
    const got = amongThem([f(1, "a.md", "x"), f(2, "b.md", "x"), f(3, "a.md", "y"), f(4, "a.md", null), f(5, "c.md", "z", { status: "same", as: "c.md" }), f(6, "d.md", "w", null)]);
    expect(got.map((g) => [g.check?.status, g.keepBoth, g.twin])).toEqual([
      ["new", false, undefined],
      ["same", false, "contents"],
      ["new", true, "name"],
      ["new", true, "name"],
      ["same", false, undefined],
      [undefined, false, undefined],
    ]);
    expect(got[1].check?.as).toBe("a.md");
    expect(toSend(got, 10).map((g) => g.id)).toEqual([1, 3, 4]);
  });

  it("hashes as the server does", async () => {
    expect(await sha256(new File(["hello"], "a.txt"))).toBe("2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824");
  });
});

describe("what was done", () => {
  it("says it in a line", () => {
    expect(addedText([{ status: "new" }], "contracts")).toBe("1 file added to contracts");
    expect(addedText([{ status: "new" }, { status: "new" }, { status: "changed" }, { status: "same" }], "contracts")).toBe("2 files added to contracts, 1 file updated, 1 already there");
    expect(addedText([{ status: "changed" }], "contracts")).toBe("1 file updated in contracts");
  });

  it("offers what the new files are good for, by the names they were given", () => {
    const sent = [info("1", "rates.xlsx"), info("2", "terms.pdf", { has_text: true }), info("3", "scan.pdf", { has_text: false }), info("4", "old.csv"), info("5", "same.pdf")];
    const done = [
      { file_id: "1", name: "rates (2).xlsx", status: "new" },
      { file_id: "2", name: "terms.pdf", status: "new" },
      { file_id: "3", name: "scan.pdf", status: "new" },
      { file_id: "4", name: "old.csv", status: "changed" },
      { file_id: null, name: "same.pdf", status: "same" },
    ];
    expect(nextSteps(sent, done)).toEqual({ spreadsheets: ["rates (2).xlsx"], documents: 1, scans: ["scan.pdf"] });
  });

  it("says a scan is one", () => {
    expect(pagesText({ pages: 3, has_text: false })).toBe("3 pages, no text");
    expect(pagesText({ pages: 1, has_text: true })).toBe("1 page");
    expect(pagesText({ pages: null, has_text: null })).toBe("");
  });
});

describe("a drop", () => {
  const file = (name: string) => ({ name, isFile: true, isDirectory: false, file: (ok: (f: File) => void) => ok(new File(["x"], name)) });
  const dir = (name: string, reads: unknown[][]) => {
    const left = [...reads, []];
    return { name, isFile: false, isDirectory: true, createReader: () => ({ readEntries: (ok: (e: unknown[]) => void) => ok(left.shift()!) }) };
  };
  const drop = (...entries: unknown[]) => ({ items: entries.map((e) => ({ kind: "file", webkitGetAsEntry: () => e })), files: [] }) as unknown as DataTransfer;

  it("goes through folders to their end, and leaves out what the system keeps in them", async () => {
    const got = await droppedFiles(drop(file("a.pdf"), dir("contracts", [[file("b.pdf"), file(".DS_Store")], [file("~$c.xlsx"), dir("2027", [[file("d.pdf")]])]])));
    expect(got.files.map((f) => f.name)).toEqual(["a.pdf", "b.pdf", "d.pdf"]);
    expect(got.folder).toBe(null); // a file came beside it: neither names what was dropped
  });

  it("gives a folder's files by name, its own before those of the folders in it", async () => {
    const got = await droppedFiles(drop(dir("invoices", [[dir("2026", [[file("a.pdf")]]), file("no 10.pdf"), file("no 9.pdf")]])));
    expect(got.files.map((f) => f.name)).toEqual(["no 9.pdf", "no 10.pdf", "a.pdf"]);
    expect(got.folder).toBe("invoices");
  });
});
