import { describe, expect, it } from "vitest";
import { ApiError, type RowEdit, type RowsSaved, type SavedRow } from "./api";
import { byWhom, changeLines, isThere, isUndoKey, madeOf, ownChange, readEntry, rowId, savedWords, shownEntry, stillOwn, underWay } from "./entries";
import { cells, pasted, Saver } from "./tables";

describe("rows", () => {
  it("are gone once deleted, unless the source has them", () => {
    expect(isThere({ source: null, row: null, draft: null })).toBe(false);
    expect(isThere({ source: { n: 1 }, row: null, draft: null })).toBe(true);
    expect(isThere({ source: null, row: null, draft: { delete: true } })).toBe(true); // until it is saved
  });
});

describe("values", () => {
  it("reads what was typed by the column's type", () => {
    expect(readEntry({ type: "number" }, " 1,234.5 ")).toEqual({ value: 1234.5 });
    expect(readEntry({ type: "number" }, "1,5")).toEqual({ error: "must be a number" });
    expect(readEntry({ type: "integer" }, "1.5")).toEqual({ error: "must be a whole number" });
    expect(readEntry({ type: "text" }, "a ")).toEqual({ value: "a " });
    expect(readEntry({ type: "text" }, " ")).toEqual({ value: null });
    expect(readEntry({ type: "datetime" }, "2027-01-31 09:30")).toEqual({ value: "2027-01-31T09:30" });
    expect(readEntry({ type: "datetime" }, "31/1")).toHaveProperty("error");
    expect([shownEntry("2027-01-31T09:30:00"), shownEntry("2027-01-31 00:00:00"), shownEntry(false), shownEntry(null), shownEntry(0)]).toEqual(["2027-01-31 09:30", "2027-01-31", "No", "", "0"]);
  });

  it("names a row by its key, in any order", () => {
    expect(rowId({ b: 1, a: "x" })).toBe(rowId({ a: "x", b: 1 }));
    expect(rowId({ a: "1" })).not.toBe(rowId({ a: 1 }));
  });
});

describe("a paste", () => {
  it("is read from a spreadsheet and from a CSV", () => {
    expect(cells('a\tb, c\r\n\r\n"two\nlines"\t"say ""hi"""\n')).toEqual([["a", "b, c"], ["two\nlines", 'say "hi"']]);
    expect(cells('a,"b, c"')).toEqual([["a", "b, c"]]);
  });

  it("goes by the names on its first line, or by the table's order", () => {
    const columns = ["id", "status", "note"];
    expect(pasted("Note\tID\nhello\t1", columns).rows).toEqual([{ note: "hello", id: "1" }]);
    expect(pasted("1\tdone", columns).rows).toEqual([{ id: "1", status: "done" }]);
    expect(pasted("id\tcolour\n1\tred", columns).error).toContain("no column colour");
    expect(pasted("1\t2\t3\t4", columns).error).toContain("4 cells");
  });
});

it("says what a save did", () => {
  expect(changeLines({ key: { id: "a" }, before: { id: "a", s: "x", n: 1 }, after: { id: "a", s: "y", n: 1 } })).toEqual(["s: x → y"]);
  expect(changeLines({ key: { id: "a" }, before: { id: "a", n: 1 }, after: { id: "a" } })).toEqual(["n: 1 → nothing"]);
  expect(changeLines({ key: { id: "a" }, before: null, after: { id: "a", s: "y", n: null } })).toEqual(["s: y"]);
});

/** A server whose answers are given by hand. */
function server() {
  const asked: { id: string; edits: RowEdit[]; ok: (r: RowsSaved) => void; no: (e: unknown) => void }[] = [];
  const waited: number[] = [];
  const saver = new Saver(
    (id, edits) => new Promise((ok, no) => asked.push({ id, edits, ok, no })),
    (ms) => (waited.push(ms), Promise.resolve()),
  );
  const settle = () => new Promise((ok) => setTimeout(ok));
  return { asked, waited, saver, settle };
}
const row = (revision: number, values: SavedRow["values"]): SavedRow => ({ values, revision, updated_at: 0, updated_by: "ada" });
const A = { id: "a" };
const B = { id: "b" };

describe("Saver", () => {
  it("sends one request at a time, and an edit made meanwhile on top of it", async () => {
    const { asked, saver, settle } = server();
    saver.edit(A, null, { set: { s: "x" } });
    saver.edit(B, row(4, { ...B, s: "o" }), { set: { s: "z" } });
    await settle();
    expect(asked.map((r) => r.edits)).toEqual([[{ key: A, base: 0, set: { s: "x" }, unset: [] }, { key: B, base: 4, set: { s: "z" }, unset: [] }]]);
    saver.edit(A, null, { set: { n: 1 } }); // begun before the first was saved
    await settle();
    expect(asked).toHaveLength(1);
    expect(saver.draft(rowId(A))?.set).toEqual({ s: "x", n: 1 });
    asked[0].ok({ revision: 5, rows: [{ key: A, row: row(5, { ...A, s: "x" }) }, { key: B, row: row(5, { ...B, s: "z" }) }] });
    await settle();
    expect(asked[1].edits).toEqual([{ key: A, base: 5, set: { n: 1 }, unset: [] }]);
    asked[1].ok({ revision: 6, rows: [{ key: A, row: row(6, { ...A, s: "x", n: 1 }) }] });
    await settle();
    expect([saver.state, saver.unsaved, saver.revision]).toEqual(["idle", 0, 6]);
    // The page still has the row as it was: an edit from it goes on top of one's own.
    expect(saver.row(rowId(A), null)?.revision).toBe(6);
    saver.edit(A, null, { set: { s: "again" } });
    await settle();
    expect(asked[2].edits[0].base).toBe(6);
    saver.loaded(6);
    expect(saver.row(rowId(B), null)).toBeNull();
  });

  it("sends a lost request again as it was", async () => {
    const { asked, waited, saver, settle } = server();
    saver.edit(A, null, { set: { s: "x" } });
    await settle();
    asked[0].no(new TypeError("network"));
    await settle();
    expect(saver.state).toBe("retrying");
    saver.edit(A, null, { set: { s: "y" } });
    asked[1].no(new ApiError("down", 503));
    await settle();
    expect(waited).toEqual([1000, 3000]);
    expect(asked[2].id).toBe(asked[0].id);
    expect(asked[2].edits).toEqual(asked[0].edits);
    asked[2].ok({ revision: 1, rows: [{ key: A, row: row(1, { ...A, s: "x" }) }] });
    await settle();
    expect(asked[3].edits).toEqual([{ key: A, base: 1, set: { s: "y" }, unset: [] }]);
    expect(asked[3].id).not.toBe(asked[0].id);
  });

  it("keeps what is refused and saves the rest", async () => {
    const { asked, saver, settle } = server();
    saver.edit(A, null, { set: { n: 1 } });
    saver.edit(B, null, { set: { n: 2 } });
    await settle();
    asked[0].no(new ApiError("no", 422, { errors: [{ index: 0, column: "s", message: "needs a value" }] }));
    await settle();
    expect(asked[1].edits.map((e) => e.key)).toEqual([B]);
    asked[1].ok({ revision: 1, rows: [{ key: B, row: row(1, { ...B, n: 2 }) }] });
    await settle();
    expect([saver.state, saver.unsaved]).toEqual(["idle", 1]);
    expect(saver.draft(rowId(A))?.errors).toEqual({ s: "needs a value" });
    saver.edit(A, null, { set: { s: "x" } }); // put right: sent with what was typed before
    await settle();
    expect(asked[2].edits).toEqual([{ key: A, base: 0, set: { n: 1, s: "x" }, unset: [] }]);
  });

  it("asks which of two edits to keep", async () => {
    const { asked, saver, settle } = server();
    const theirs = row(7, { ...A, s: "hers", n: 3 });
    saver.edit(A, row(4, { ...A, s: "old", n: 3 }), { set: { s: "mine" } });
    await settle();
    asked[0].no(new ApiError("changed", 409, { conflicts: [{ index: 0, now: theirs }] }));
    await settle();
    expect(asked).toHaveLength(1);
    expect(saver.draft(rowId(A))?.now).toEqual(theirs);
    saver.edit(A, theirs, { set: { n: 9 } });
    await settle();
    expect(asked).toHaveLength(1); // not until the person has chosen
    saver.keepMine(rowId(A));
    await settle();
    expect(asked[1].edits).toEqual([{ key: A, base: 7, set: { s: "mine", n: 9 }, unset: [] }]);
    // Deleted meanwhile: the row is made again as it was, with the edit.
    asked[1].no(new ApiError("changed", 409, { conflicts: [{ index: 0, now: null }] }));
    await settle();
    saver.keepMine(rowId(A));
    await settle();
    expect(asked[2].edits).toEqual([{ key: A, base: 0, set: { id: "a", s: "mine", n: 9 }, unset: [] }]);
    asked[2].no(new ApiError("changed", 409, { conflicts: [{ index: 0, now: theirs }] }));
    await settle();
    saver.discard(rowId(A));
    expect(saver.unsaved).toBe(0);
  });
});

it("a save by an agent is never shown as the person's own", () => {
  expect([byWhom("ada", null), byWhom("ada", "mcp"), byWhom(null, "agent"), byWhom(null, null)]).toEqual(["ada", "an agent of ada", "an agent", null]);
});

describe("taking a change back", () => {
  const row = (revision: number, values: SavedRow["values"] = {}, by: string | null = null, agent: string | null = null): SavedRow => ({ values, revision, updated_at: 0, updated_by: by, by_agent: agent });
  it("the last first, and only what this person's saves changed", async () => {
    let n = 4;
    const saver = new Saver(async (_id, edits) => (edits[0].set?.note === "same" ? { revision: 9, rows: [{ key: edits[0].key, row: row(edits[0].base) }] } : { revision: ++n, rows: edits.map((e) => ({ key: e.key, row: e.delete ? null : row(n, { ...e.key, ...e.set }, "ana") })) }));
    const idle = async () => { while (saver.state !== "idle") await new Promise((ok) => setTimeout(ok)); };
    saver.edit({ id: "a" }, null, { set: { note: "x" } });
    await idle();
    saver.edit({ id: "b" }, row(3), { delete: true });
    await idle();
    saver.edit({ id: "c" }, row(8), { set: { note: "same" } }); // nothing to change: the revision it answers is somebody else's
    await idle();
    expect(saver.made).toEqual([
      { revision: 5, rows: [{ id: rowId({ id: "a" }), key: { id: "a" }, columns: ["note"], after: { id: "a", note: "x" }, by: "ana" }] },
      { revision: 6, rows: [{ id: rowId({ id: "b" }), key: { id: "b" }, columns: [], after: null, by: null }] },
    ]);
    const undone: number[] = [];
    saver.edit({ id: "d" }, null, { set: { note: "z" } }); // still being saved as it is taken back
    for (let i = 0; i < 4; i++) await saver.undoLast(async (r) => undone.push(r));
    expect(undone).toEqual([7, 6, 5]);
  });

  it("shows Saved and Undo only while the row is still as that save left it", () => {
    const id = rowId(A);
    const saved = row(5, { id: "a", note: "first" }, "ana");
    const last = madeOf(5, [{ key: A, base: 4, set: { note: "first" } }], () => saved);
    expect(ownChange(last, id, saved)?.columns).toEqual(["note"]);
    // Ben changed the row, added another column, changed it back, or deleted it.
    expect(ownChange(last, id, row(6, { id: "a", note: "ben" }, "ben"))).toBeUndefined();
    expect(ownChange(last, id, row(6, { id: "a", note: "first", extra: "hi" }, "ben"))).toBeUndefined();
    expect(ownChange(last, id, row(7, { id: "a", note: "first" }, "ben"))).toBeUndefined();
    expect(ownChange(last, id, null)).toBeUndefined();
    // An agent changed it, even for the same person and back to the same values.
    expect(ownChange(last, id, row(6, { id: "a", note: "first" }, "ana", "mcp"))).toBeUndefined();
    // An override emptied on purpose (`null`) is not the same as an omitted column.
    const unset = madeOf(5, [{ key: A, base: 4, unset: ["note"] }], () => row(5, { id: "a" }, "ana"));
    expect(ownChange(unset, id, row(6, { id: "a", note: null }, "ana"))).toBeUndefined();
    // After Ana undoes a later change, the row has a newer revision with the earlier save's values: still hers to undo.
    expect(ownChange(last, id, row(8, { note: "first", id: "a" }, "ana"))?.columns).toEqual(["note"]);
    // Without sign-in, the values still tell a later edit from an undo back to this save.
    const anon = madeOf(5, [{ key: A, base: 4, set: { note: "first" } }], () => row(5, { id: "a", note: "first" }, null));
    expect(ownChange(anon, id, row(6, { id: "a", note: "other" }, null))).toBeUndefined();
    expect(ownChange(anon, id, row(7, { id: "a", note: "first" }, null))?.columns).toEqual(["note"]);
    // A cleared row stays cleared until somebody enters it again, and again after undoing a re-entry.
    const cleared = madeOf(6, [{ key: A, base: 5, delete: true }], () => null);
    expect(ownChange(cleared, id, null)?.columns).toEqual([]);
    expect(ownChange(cleared, id, row(7, { id: "a", note: "ben" }, "ben"))).toBeUndefined();
    // Multi-row save: if any shown row changed since, none of its rows offers a conflicting Undo.
    const two = madeOf(
      9,
      [{ key: A, base: 0, set: { note: "a" } }, { key: B, base: 0, set: { note: "b" } }],
      (i) => (i === 0 ? row(9, { id: "a", note: "a" }, "ana") : row(9, { id: "b", note: "b" }, "ana")),
    );
    expect(stillOwn(two, [{ id: rowId(A), row: row(9, { id: "a", note: "a" }, "ana") }, { id: rowId(B), row: row(9, { id: "b", note: "b" }, "ana") }])).toBe(two);
    expect(stillOwn(two, [{ id: rowId(A), row: row(10, { id: "a", note: "ben" }, "ben") }, { id: rowId(B), row: row(9, { id: "b", note: "b" }, "ana") }])).toBeNull();
  });

  it("Ctrl+Z, but not where it takes back typing", () => {
    const key = (over: object, inField = false) => ({ key: "z", ctrlKey: true, metaKey: false, shiftKey: false, altKey: false, defaultPrevented: false, target: { closest: () => (inField ? {} : null) }, ...over }) as unknown as KeyboardEvent;
    expect([key({}), key({ ctrlKey: false, metaKey: true }), key({}, true), key({ shiftKey: true }), key({ ctrlKey: false })].map(isUndoKey)).toEqual([true, true, false, false, false]);
  });
});

it("says an edit is up to date only once what uses it is", () => {
  const st = (over: object) => ({ status: "applied", revision: 3, published: 3, published_at: 1, error: null, refused: false, ...over }) as Parameters<typeof savedWords>[0];
  expect([st({}), st({ updating: true }), st({ behind: true }), st({ status: "waiting" }), st({ status: "publishing" }), st({ status: "failed" }), st({ revision: 0 })].map((s) => savedWords(s, "auto").text)).toEqual([
    "Saved. Up to date", "Saved. Updating…", "Saved, but something that uses it couldn't update", "Saved. Updating…", "Saved. Updating…", "Saved, but not in use yet", "Nothing entered",
  ]);
  expect(savedWords(st({ status: "waiting" }), "manual").text).toBe("Saved, not applied yet");
  expect([underWay(st({ status: "waiting" }), "manual"), underWay(st({ status: "waiting" }), "auto"), underWay(st({ updating: true }), "manual")]).toEqual([false, true, true]);
});
