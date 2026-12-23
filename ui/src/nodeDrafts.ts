import { useSyncExternalStore } from "react";
import type { SaveConflict } from "./presence";
import { holdUnsaved } from "./unsaved";

/**
 * The unsaved edits to a node's code, kept while its editor (Inspector.tsx)
 * is closed: another node picked, another tab of the project open.
 */
export interface NodeDraft {
  source: string;
  /** The saved text they started from, and its hash: what their save says it replaces. */
  saved: string;
  base: string | undefined;
  /** The version of the node (`<name>:<code hash>`) the editor last looked at. */
  seen: string;
  /** Someone saved the file since, and nobody has picked a version yet. */
  conflict: SaveConflict | null;
}

const drafts = new Map<string, NodeDraft>();
const watchers = new Set<() => void>();
const holdKey = (node: string) => `node:${node}`;

export const nodeDraft = (node: string): NodeDraft | undefined => drafts.get(node);

/** Keep a node's unsaved edits, or (with null) drop them: they were saved, discarded, or the node was deleted. */
export function keepNodeDraft(node: string, draft: NodeDraft | null) {
  const had = drafts.has(node);
  if (draft) drafts.set(node, draft);
  else drafts.delete(node);
  if (had === !!draft) return;
  holdUnsaved(holdKey(node), !!draft);
  for (const w of [...watchers]) w();
}

/** A save wrote `source`: those edits are no longer unsaved, wherever their editor is, and any made since start from it. */
export function nodeSaved(node: string, source: string, base: string) {
  const d = drafts.get(node);
  if (d) keepNodeDraft(node, d.source === source ? null : { ...d, saved: source, base, conflict: null });
}

/** A node that is gone has no editor to save its edits in: they stay, should it come back, but no longer hold the page. */
export function holdNodeDrafts(nodes: Set<string>) {
  for (const name of drafts.keys()) holdUnsaved(holdKey(name), nodes.has(name));
}

const watch = (w: () => void) => {
  watchers.add(w);
  return () => void watchers.delete(w);
};

/** Whether a node has unsaved edits, for the marks on its card and its file. */
export const useNodeUnsaved = (node: string | null) => useSyncExternalStore(watch, () => node !== null && drafts.has(node), () => false);
