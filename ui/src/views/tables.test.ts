import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, type EditTable, type RowEdit } from "../api";
import { onPageEvent, publishPageEvent } from "../pageEvents";
import { placed } from "./editable";
import { ViewBridge, type BridgeOptions } from "./host";
import { CHANNEL, isToHost } from "./protocol";
import { ViewTables, type ViewTablesOptions } from "./tables";

const row = (revision: number, values = {}, by = "ana") => ({ values, revision, updated_at: 1, updated_by: by });
const page = (revision = 1, over: Partial<EditTable> = {}) =>
  ({ columns: [], key: ["id"], apply: "auto", source: null, rows: [], total: 0, offset: 0, counts: {}, read_by: [], limits: { rows: 1, edits: 1 }, state: { status: "applied", revision, published: revision, published_at: 1, error: null, refused: false }, ...over }) as EditTable;

const make = (over: Partial<ViewTablesOptions> = {}) => {
  const said = { changed: [] as string[][], lost: [] as string[] };
  const t = new ViewTables({
    view: "board", params: () => undefined, canEdit: () => true, closed: () => null, polls: () => false,
    confirmDeletes: async () => true, changed: (x) => said.changed.push(x), lost: (_, r) => said.lost.push(r), ...over,
  });
  return { t, said };
};

beforeEach(() => void vi.useFakeTimers());
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("the tables a view edits, on the page's side", () => {
  it("saves as the view, and says what became of each row", async () => {
    const save = vi.spyOn(api, "saveRows").mockImplementation(async (_t, _id, edits) => {
      if (edits.some((e) => e.key.id === "bad")) throw new ApiError("no", 422, { errors: [{ index: edits.findIndex((e) => e.key.id === "bad"), column: "note", message: "is too long" }] });
      if (edits.some((e) => e.key.id === "late")) throw new ApiError("no", 409, { conflicts: [{ index: edits.findIndex((e) => e.key.id === "late"), now: row(7, { note: "theirs" }, "ben") }] });
      return { revision: 8, rows: edits.map((e) => ({ key: e.key, row: row(8, e.set) })) };
    });
    const { t } = make();
    const edits: RowEdit[] = ["a", "bad", "late"].map((id) => ({ key: { id }, base: 0, set: { note: id } }));
    const got = await t.save("notes", edits);
    expect(got[0]).toMatchObject({ ok: true, revision: 8, row: { revision: 8, values: { note: "a" } } });
    expect(got[1]).toEqual({ ok: false, row: null, errors: { note: "is too long" } });
    expect(got[2]).toMatchObject({ ok: false, conflict: true, row: { updated_by: "ben" } });
    expect(save.mock.calls.every((c) => c[3] === "board")).toBe(true);
    expect(t.unsaved).toBe(0);
    // Refused once is not refused for good: the view saves again over what the person has seen.
    save.mockResolvedValue({ revision: 9, rows: [{ key: { id: "late" }, row: row(9, { note: "mine" }) }] });
    expect(await t.save("notes", [{ key: { id: "late" }, base: 7, set: { note: "mine" } }])).toMatchObject([{ ok: true, row: { revision: 9 } }]);
    expect(save.mock.lastCall?.[2]).toMatchObject([{ base: 7 }]);
  });

  it("saves once when the connection drops, also for a view that is gone", async () => {
    const save = vi.spyOn(api, "saveRows").mockRejectedValueOnce(new TypeError("Failed to fetch")).mockRejectedValueOnce(new ApiError("no", 400));
    const { t, said } = make();
    const done = t.save("notes", [{ key: { id: "a" }, base: 0, set: { note: "x" } }]);
    await vi.advanceTimersByTimeAsync(10);
    expect(t.unsaved).toBe(1);
    t.stop();
    await vi.advanceTimersByTimeAsync(2000);
    expect(await done).toMatchObject([{ ok: false }]);
    expect(save.mock.calls[0][1]).toBe(save.mock.calls[1][1]);
    expect(said.lost).toEqual(["a"]);
  });

  it("adds a row only where there is none, also one of the person's own", async () => {
    const save = vi.spyOn(api, "saveRows").mockResolvedValueOnce({ revision: 2, rows: [{ key: { id: "a" }, row: row(2) }] }).mockRejectedValueOnce(new ApiError("no", 409, { conflicts: [{ index: 0, now: row(2) }] }));
    const { t } = make();
    await t.save("notes", [{ key: { id: "a" }, base: 0, set: { note: "x" } }]);
    expect(await t.save("notes", [{ key: { id: "a" }, base: 0, set: { note: "y" }, isNew: true }])).toMatchObject([{ ok: false, conflict: true }]);
    expect(save.mock.lastCall?.[2]).toEqual([{ key: { id: "a" }, base: 0, set: { note: "y" } }]);
  });

  it("asks before it deletes more than one row, however they come", async () => {
    vi.spyOn(api, "saveRows").mockImplementation(async (_t, _id, edits) => ({ revision: 2, rows: edits.map((e) => ({ key: e.key, row: null })) }));
    const asked: number[] = [];
    const { t } = make({ confirmDeletes: async (_, n) => (asked.push(n), false) });
    const del = (id: string): RowEdit => ({ key: { id }, base: 1, delete: true });
    expect(await t.save("notes", [del("a")])).toMatchObject([{ ok: true }]);
    expect(asked).toEqual([]);
    const next = await Promise.all([t.save("notes", [del("b")]), t.save("notes", [del("c")])]);
    expect(next.flat().every((o) => o.declined && !o.ok)).toBe(true);
    expect(asked).toEqual([1, 2]);
    await vi.advanceTimersByTimeAsync(5000);
    expect(await t.save("notes", [del("d")])).toMatchObject([{ ok: true }]);
    expect(await t.save("notes", [del("e"), del("f"), { key: { id: "g" }, base: 0, set: {} }])).toMatchObject([{ declined: true }, { declined: true }, { ok: true }]);
  });

  it("saves nothing for someone who may not, and opens nothing for someone with the app alone", async () => {
    const save = vi.spyOn(api, "saveRows");
    const read = vi.spyOn(api, "editTable");
    const { t } = make({ canEdit: () => false, closed: () => "ask the owner" });
    await expect(t.save("notes", [{ key: { id: "a" }, base: 0, set: {} }])).rejects.toThrow("ask the owner");
    await expect(t.read("notes", { offset: 0, limit: 1, find: "", show: "all" })).rejects.toThrow("ask the owner");
    expect(save.mock.calls.length + read.mock.calls.length).toBe(0);
  });

  it("tells the view when somebody else changed the table, or its source ran", async () => {
    vi.spyOn(api, "editTable").mockResolvedValue(page(1, { source: { node: "themes", columns: [], error: null, made_at: 1 } }));
    const { t, said } = make();
    await t.read("notes", { offset: 0, limit: 10, find: "", show: "all" });
    publishPageEvent({ type: "table", node: "other", revision: 2 });
    publishPageEvent({ type: "run", run: { node: "joined" } });
    await vi.advanceTimersByTimeAsync(400);
    expect(said.changed).toEqual([]);
    publishPageEvent({ type: "table", node: "notes", revision: 2 });
    publishPageEvent({ type: "run", run: { node: "themes" } });
    await vi.advanceTimersByTimeAsync(400);
    expect(said.changed).toEqual([["notes"]]);
    t.stop();
  });

  it("with an event stream, asks by itself only while an edit is on its way", async () => {
    const read = vi.spyOn(api, "editTable").mockResolvedValue(page(1));
    vi.spyOn(api, "saveRows").mockResolvedValue({ revision: 2, rows: [{ key: { id: "a" }, row: row(2) }] });
    const { t } = make();
    const events: string[] = [];
    const off = onPageEvent((e) => events.push(e.type));
    await t.read("notes", { offset: 0, limit: 10, find: "", show: "all" });
    await vi.advanceTimersByTimeAsync(20_000);
    expect(read).toHaveBeenCalledTimes(1);
    const going = page(2);
    going.state.updating = true;
    read.mockResolvedValue(going);
    await t.save("notes", [{ key: { id: "a" }, base: 0, set: {} }]);
    await vi.advanceTimersByTimeAsync(3100);
    expect(events).not.toContain("caught-up");
    read.mockResolvedValue(page(2));
    await vi.advanceTimersByTimeAsync(1600);
    expect(events).toContain("caught-up");
    const n = read.mock.calls.length;
    await vi.advanceTimersByTimeAsync(20_000);
    expect(read.mock.calls.length).toBe(n);
    t.stop();
    off();
  });

  it("asks every few seconds where there is no event stream, and says an edit was made", async () => {
    const read = vi.spyOn(api, "editTable").mockResolvedValue(page(1));
    vi.spyOn(api, "saveRows").mockResolvedValue({ revision: 2, rows: [{ key: { id: "a" }, row: row(2) }] });
    const { t, said } = make({ polls: () => true });
    const events: string[] = [];
    const off = onPageEvent((e) => events.push(e.type));
    await t.read("notes", { offset: 0, limit: 10, find: "", show: "all" });
    await vi.advanceTimersByTimeAsync(5100);
    expect(read).toHaveBeenCalledTimes(2);
    expect(said.changed).toEqual([]);
    read.mockResolvedValue(page(3));
    await vi.advanceTimersByTimeAsync(5400);
    expect(said.changed).toEqual([["notes"]]);
    await t.save("notes", [{ key: { id: "a" }, base: 0, set: {} }]);
    expect(events).toContain("edited");
    const n = read.mock.calls.length;
    await vi.advanceTimersByTimeAsync(1600);
    expect(read.mock.calls.length).toBe(n + 1); // sooner, while it is on its way
    t.stop();
    off();
    await vi.advanceTimersByTimeAsync(20_000);
    expect(read.mock.calls.length).toBe(n + 1);
  });
});

describe("what a view may ask of them", () => {
  const ask = (method: string, args: object) => ({ channel: CHANNEL, type: "request", id: 1, method, args });
  const save = { table: "notes", edits: [{ key: { id: "a" }, base: 0, set: { note: "x" } }] };

  it("takes only well-formed requests", () => {
    expect(isToHost(ask("saveRows", save))).toBe(true);
    for (const bad of [{ table: "notes" }, { ...save, edits: [{ key: "a", base: 0 }] }, { ...save, edits: [{ key: {}, base: -1 }] }, { ...save, edits: [{ key: {}, base: 0, unset: [1] }] }, { edits: [] }])
      expect(isToHost(ask("saveRows", bad))).toBe(false);
    expect(isToHost(ask("editable", { table: "notes", offset: 0, limit: 10, find: "", show: "all" }))).toBe(true);
    expect(isToHost(ask("editable", { table: "notes", offset: 0, limit: 10, find: "", show: "secret" }))).toBe(false);
    expect(isToHost(ask("undoRows", { table: "notes" }))).toBe(false);
  });

  it("only the tables in `edits`, and saves only once somebody has used the view", async () => {
    vi.stubGlobal("window", new EventTarget());
    let active = false;
    const posted: { ok?: boolean; error?: string }[] = [];
    const frame = { contentWindow: { postMessage: (m: object) => posted.push(m) } } as never;
    const tables = { read: vi.fn(async () => ({})), save: vi.fn(async () => []), changes: vi.fn(), undo: vi.fn(), apply: vi.fn() };
    const view = { name: "board", reads: [], edits: ["notes"], outputs: [] } as never;
    const b = new ViewBridge(frame, view, { params: {}, specs: [] }, false, { act: { tables }, activated: () => active } as unknown as BridgeOptions);
    const send = async (m: object) => {
      await (b as unknown as { handle: (m: object) => Promise<void> }).handle(m);
      return posted[posted.length - 1];
    };
    expect(await send(ask("editable", { table: "themes", offset: 0, limit: 1, find: "", show: "all" }))).toMatchObject({ ok: false, error: expect.stringContaining('add it to "edits"') });
    expect(await send(ask("editable", { table: "notes", offset: 0, limit: 1, find: "", show: "all" }))).toMatchObject({ ok: true });
    await send({ channel: CHANNEL, type: "input" }); // the frame says so; the browser doesn't
    await vi.advanceTimersByTimeAsync(200);
    expect(await send(ask("saveRows", save))).toMatchObject({ ok: false, error: expect.stringContaining("click or type in it first") });
    expect(tables.save).not.toHaveBeenCalled();
    active = true;
    await send({ channel: CHANNEL, type: "input" });
    active = false; // a pause, then the field is left
    expect(await send(ask("saveRows", save))).toMatchObject({ ok: true });
  });
});

describe("the rows on screen", () => {
  const rows = [{ key: { id: "a" }, source: { n: 1 }, row: null }, { key: { id: "b" }, source: null, row: row(1) }];
  it("stay in their place as they are saved, and a new one goes last", () => {
    expect(placed(rows, { id: "a" }, row(2))[0]).toMatchObject({ source: { n: 1 }, row: { revision: 2 } });
    expect(placed(rows, { id: "b" }, null)).toHaveLength(1);
    expect(placed(rows, { id: "a" }, null)[0].source).toEqual({ n: 1 });
    expect(placed(rows, { id: "c" }, row(3)).map((r) => r.key.id)).toEqual(["a", "b", "c"]);
  });
});
