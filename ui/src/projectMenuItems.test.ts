import { describe, expect, test } from "vitest";
import { pickedBy, projectMenu, type ProjectMenuAllows } from "./projectMenuItems";

const none: ProjectMenuAllows = { canEdit: false, onHub: false, canShare: false, canFork: false, canGroup: false, canDelete: false };
const actions = (a: ProjectMenuAllows) => projectMenu(a).map((s) => s.map((e) => e.action));

describe("projectMenu", () => {
  test("a viewer of a local project downloads, and opens the settings and the history, nothing more", () => {
    expect(actions(none)).toEqual([["download"], ["settings", "history"]]);
  });

  test("the owner of a hub project has every entry, delete last on its own", () => {
    const all = { canEdit: true, onHub: true, canShare: true, canFork: true, canGroup: true, canDelete: true };
    expect(actions(all)).toEqual([["rename", "copy", "share", "link"], ["group", "download"], ["settings", "history"], ["delete"]]);
  });

  test("a project in a group is moved rather than added", () => {
    expect(projectMenu({ ...none, canGroup: true, inGroup: true })[0][0].label).toBe("Move to group…");
    expect(projectMenu({ ...none, canGroup: true })[0][0].label).toBe("Add to group…");
  });
});

describe("pickedBy", () => {
  const menu = projectMenu({ ...none, canEdit: true, canDelete: true });
  const key = (k: string, mods: Partial<KeyboardEvent> = {}) => ({ key: k, ctrlKey: false, metaKey: false, altKey: false, ...mods });

  test("a bare letter picks its entry, in either case", () => {
    expect(pickedBy(menu, key("r"))?.action).toBe("rename");
    expect(pickedBy(menu, key("D"))?.action).toBe("delete");
  });

  test("a letter for an entry that isn't there, or with a modifier, picks nothing", () => {
    expect(pickedBy(menu, key("f"))).toBeNull();
    expect(pickedBy(menu, key("r", { metaKey: true }))).toBeNull();
    expect(pickedBy(menu, key("ArrowDown"))).toBeNull();
  });
});
