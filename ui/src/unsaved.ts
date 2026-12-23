/**
 * The files with unsaved edits in this page, whichever of its editors has
 * them, open or not: while there are any, the browser asks before the page
 * goes away.
 */
const held = new Set<string>();

const ask = (e: BeforeUnloadEvent) => e.preventDefault();

/** Say whether `file` has unsaved edits. An editor that closes with some leaves its file held: they are kept. */
export function holdUnsaved(file: string, unsaved: boolean) {
  const before = held.size;
  if (unsaved) held.add(file);
  else held.delete(file);
  if (!before && held.size) window.addEventListener("beforeunload", ask);
  else if (before && !held.size) window.removeEventListener("beforeunload", ask);
}
