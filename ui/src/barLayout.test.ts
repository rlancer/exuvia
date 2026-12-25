import { describe, expect, it } from "vitest";
import { barLayout, barWidth } from "./barLayout";

// An editor's bar as embedded, where it holds New node and Run stale both.
const editor = { states: 3, buttons: true, run: true, toggle: true };

describe("barLayout", () => {
  it("shows everything where there is room", () => {
    expect(barLayout(1070, editor)).toMatchObject({ toggleLabels: true, buttonLabels: true, counts: true });
  });

  it("gives up the switch's words first", () => {
    expect(barLayout(970, editor)).toMatchObject({ toggleLabels: false, buttonLabels: true, counts: true });
  });

  it("then the buttons' words, then the counts", () => {
    expect(barLayout(820, editor)).toMatchObject({ toggleLabels: false, buttonLabels: false, counts: true });
    expect(barLayout(520, editor)).toMatchObject({ toggleLabels: false, buttonLabels: false, counts: false });
    expect(barLayout(370, editor)).toMatchObject({ toggleLabels: false, buttonLabels: false, counts: false });
  });

  it("never picks a layout wider than the bar when one fits", () => {
    for (let w = 500; w <= 2000; w += 7) {
      for (const has of [editor, { states: 6, buttons: true, run: true, toggle: true }, { states: 2, buttons: false, toggle: true }, { states: 1, buttons: true, run: true, toggle: false }]) {
        const l = barLayout(w, has);
        const smallest = barWidth({ toggleLabels: false, buttonLabels: false, counts: false, toggleOne: true, tabsScroll: false }, has);
        if (w >= smallest) expect(barWidth(l, has), `${w} ${JSON.stringify(has)}`).toBeLessThanOrEqual(w);
      }
    }
  });

  it("keeps the buttons' words longer with Run stale in the app bar", () => {
    // 820px: New node alone keeps its word, where New node and Run stale together lose theirs.
    expect(barLayout(820, { states: 3, buttons: true, toggle: true })).toMatchObject({ buttonLabels: true, counts: true });
    expect(barLayout(820, editor)).toMatchObject({ buttonLabels: false });
    expect(barWidth(barLayout(820, editor), { ...editor, run: false })).toBeLessThan(barWidth(barLayout(820, editor), editor));
  });

  it("keeps more words for a viewer, who has no buttons", () => {
    expect(barLayout(820, { states: 3, buttons: false, toggle: true })).toMatchObject({ toggleLabels: true, buttonLabels: true, counts: true });
  });

  it("counts the tabs as measured, Timeline's new posts included (#394)", () => {
    // 600px: tabs with a Timeline badge, two states and an editor's buttons leave no room for the counts.
    const has = { states: 2, buttons: true, run: true, toggle: true, tabs: 340 };
    const l = barLayout(600, has);
    expect(l.counts).toBe(false);
    expect(barWidth(l, has)).toBeLessThanOrEqual(600);
    expect(barWidth(l, has)).toBeGreaterThan(barWidth(l, { ...has, tabs: 240 }));
  });

  it("has room at 600px for parameters, Timeline's news and Reconnecting… (#430)", () => {
    // The window of the issue, its bar measured: tabs with their counts and "16 new", one state, an editor's buttons, Parameters.
    const has = { states: 1, buttons: true, run: true, toggle: true, params: true, tabs: 376, compact: true };
    const l = barLayout(600, has);
    expect(l).toMatchObject({ counts: false, toggleOne: true, tabsScroll: false });
    expect(barWidth(l, has)).toBeLessThanOrEqual(600);
    // Reconnecting… is counted: it takes the room that is left, and then the tabs scroll rather than push the buttons out.
    expect(barWidth(l, { ...has, reconnecting: true })).toBeGreaterThan(barWidth(l, has));
    expect(barLayout(570, { ...has, reconnecting: true })).toMatchObject({ toggleOne: true, tabsScroll: true });
  });

  it("is never wider than the bar: when nothing else gives way, the tabs scroll", () => {
    for (let w = 300; w <= 2000; w += 7) {
      for (const compact of [false, true]) {
        for (const reconnecting of [false, true]) {
          for (const has of [editor, { states: 6, buttons: true, run: true, toggle: true, params: true, tabs: 380 }, { states: 1, buttons: true, run: true, toggle: true, params: true, tabs: 340 }]) {
            const all = { ...has, compact, reconnecting };
            const l = barLayout(w, all);
            if (!l.tabsScroll) expect(barWidth(l, all), `${w} ${JSON.stringify(all)}`).toBeLessThanOrEqual(w);
          }
        }
      }
    }
  });

  it("scrolls the tabs only when the smallest layout is too wide", () => {
    expect(barLayout(1000, { ...editor, reconnecting: true }).tabsScroll).toBe(false);
    expect(barLayout(400, editor).tabsScroll).toBe(true);
  });

  it("assumes the four tabs until they are measured", () => {
    expect(barLayout(600, { states: 2, buttons: true, run: true, toggle: true }).counts).toBe(false);
  });

  it("counts the settings' gear, which embedded is in this bar", () => {
    const l = barLayout(820, editor);
    expect(barWidth(l, { ...editor, settings: true })).toBeGreaterThan(barWidth(l, editor));
  });

  it("counts more states as wider", () => {
    expect(barWidth({ toggleLabels: true, buttonLabels: true, counts: true, toggleOne: false, tabsScroll: false }, { ...editor, states: 6 })).toBeGreaterThan(
      barWidth({ toggleLabels: true, buttonLabels: true, counts: true, toggleOne: false, tabsScroll: false }, editor),
    );
  });
});
