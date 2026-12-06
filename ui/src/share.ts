/**
 * Structural sharing between two snapshots of the same JSON (the project as
 * `/api/project` answers it, read again on every run or graph event and every
 * 30 s): what did not change keeps the object it had, so a memo'd component
 * shown it (a canvas card, a notebook cell) does not draw again. Pure, so it
 * is tested on its own (share.test.ts).
 */

type Json = unknown;

/** The key an array's items are matched by: their `name`, when every one has a different one. */
function byName(items: Json[]): Map<string, Json> | null {
  const m = new Map<string, Json>();
  for (const x of items) {
    if (!x || typeof x !== "object" || Array.isArray(x)) return null;
    const name = (x as { name?: unknown }).name;
    if (typeof name !== "string" || m.has(name)) return null;
    m.set(name, x);
  }
  return m;
}

/**
 * `next`, with every part of it that equals the same part of `prev` replaced
 * by `prev`'s object; `prev` itself when nothing changed. Items of an array
 * are matched by their `name` where they all have one (a node moved in the
 * list is still the same node), else by position.
 */
export function share<T>(prev: Json, next: T): T {
  if (Object.is(prev, next)) return prev as T;
  if (!prev || !next || typeof prev !== "object" || typeof next !== "object") return next;
  if (Array.isArray(next)) {
    if (!Array.isArray(prev)) return next;
    const named = byName(next) && byName(prev);
    let same = prev.length === next.length;
    const out = next.map((x, i) => {
      const before = named ? named.get((x as { name: string }).name) : prev[i];
      const kept = share(before, x);
      if (kept !== prev[i]) same = false;
      return kept;
    });
    return (same ? prev : out) as T;
  }
  if (Array.isArray(prev)) return next;
  const p = prev as Record<string, Json>;
  const n = next as Record<string, Json>;
  const keys = Object.keys(n);
  let same = keys.length === Object.keys(p).length;
  const out: Record<string, Json> = {};
  for (const k of keys) {
    out[k] = share(p[k], n[k]);
    if (out[k] !== p[k] || !(k in p)) same = false;
  }
  return (same ? prev : out) as T;
}

/**
 * A new snapshot of the project, sharing what did not change with the one
 * before. The project itself is always a new object: what reads it again
 * "when the project changes" (the documents, the schedule, the timeline's
 * count) is told on every snapshot, as before; the nodes, views and stages
 * that did not change are the objects they were.
 */
export function shareProject<P extends object>(prev: P | null, next: P): P {
  if (!prev) return next;
  const kept = share(prev, next);
  return kept === prev ? { ...prev } : kept;
}
