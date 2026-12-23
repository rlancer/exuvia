import { afterEach, describe, expect, it, vi } from "vitest";
import { copyText } from "./ui/useCopy";

/** A page with only what copying touches: where the field went, and whether the browser copied from it. */
function page(o: { clipboard?: (text: string) => Promise<void>; dialog?: boolean; copies?: boolean }) {
  const put: { where: string; text: string }[] = [];
  const holder = (where: string) => ({ appendChild: (field: { value: string }) => void put.push({ where, text: field.value }) });
  class HTMLElement {
    focus = vi.fn();
    closest = (what: string) => (what === "dialog" && o.dialog ? holder("dialog") : null);
  }
  const button = new HTMLElement();
  vi.stubGlobal("HTMLElement", HTMLElement);
  vi.stubGlobal("navigator", o.clipboard ? { clipboard: { writeText: o.clipboard } } : {});
  vi.stubGlobal("document", {
    activeElement: button,
    body: holder("body"),
    createElement: () => ({ value: "", select: () => {}, remove: () => {} }),
    execCommand: () => o.copies !== false,
  });
  return { put, button };
}

afterEach(() => vi.unstubAllGlobals());

describe("copying text", () => {
  it("uses the clipboard API where there is one", async () => {
    const written: string[] = [];
    const { put } = page({ clipboard: async (t) => void written.push(t) });
    expect(await copyText("select 1")).toBe(true);
    expect(written).toEqual(["select 1"]);
    expect(put).toEqual([]);
  });

  it("copies through a selection on plain http, inside the open dialog, and gives the focus back", async () => {
    const plain = page({});
    expect(await copyText("a")).toBe(true);
    expect(plain.put).toEqual([{ where: "body", text: "a" }]);
    const modal = page({ dialog: true });
    expect(await copyText("b")).toBe(true);
    expect(modal.put).toEqual([{ where: "dialog", text: "b" }]);
    expect(modal.button.focus).toHaveBeenCalled();
  });

  it("says so when nothing was copied", async () => {
    page({ clipboard: () => Promise.reject(new Error("denied")), copies: false });
    expect(await copyText("a")).toBe(false);
  });
});
