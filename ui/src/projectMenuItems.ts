/**
 * What the project's menu (ProjectMenu.tsx, the chevron beside its name in
 * the app bar) offers, from what this person may do with the project here.
 * Each entry has a letter that picks it while the menu is open.
 */

export type ProjectAction = "rename" | "copy" | "share" | "link" | "group" | "download" | "settings" | "history" | "delete";

export interface ProjectMenuEntry {
  action: ProjectAction;
  label: string;
  /** The letter that picks it while the menu is open. */
  key?: string;
}

export interface ProjectMenuAllows {
  /** Change the project: its name. */
  canEdit: boolean;
  /** A hub project: it has a link to copy. */
  onHub: boolean;
  canShare: boolean;
  canFork: boolean;
  /** Put it in a group or take it out. */
  canGroup: boolean;
  /** Its owner, who may delete it. */
  canDelete: boolean;
  /** In a group now (the entry says Move rather than Add). */
  inGroup?: boolean;
}

/** The menu's sections, in order, with what is not allowed left out (and an empty section with it). */
export function projectMenu(a: ProjectMenuAllows): ProjectMenuEntry[][] {
  const sections: (ProjectMenuEntry | false)[][] = [
    [
      a.canEdit && { action: "rename", label: "Rename…", key: "r" },
      a.canFork && { action: "copy", label: "Make a copy…", key: "f" },
      a.canShare && { action: "share", label: "Share…", key: "s" },
      a.onHub && { action: "link", label: "Copy link", key: "l" },
    ],
    [
      a.canGroup && { action: "group", label: a.inGroup ? "Move to group…" : "Add to group…", key: "g" },
      { action: "download", label: "Download code" },
    ],
    [
      { action: "settings", label: "Settings" },
      { action: "history", label: "History and tags" },
    ],
    [a.canDelete && { action: "delete", label: "Delete…", key: "d" }],
  ];
  return sections.map((s) => s.filter((e): e is ProjectMenuEntry => !!e)).filter((s) => s.length);
}

/** The entry a key picks, or null: a bare letter, with no modifier held. */
export function pickedBy(sections: ProjectMenuEntry[][], e: Pick<KeyboardEvent, "key" | "ctrlKey" | "metaKey" | "altKey">): ProjectMenuEntry | null {
  if (e.ctrlKey || e.metaKey || e.altKey) return null;
  const k = e.key.toLowerCase();
  return sections.flat().find((x) => x.key === k) ?? null;
}
