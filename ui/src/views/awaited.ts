/**
 * What a view still waits for, for a picture of it (runtime.tsx): the
 * requests it has made for the first time, and, once they are answered, its
 * time to draw them. Asking again for what it already has (a view that
 * polls) counts for nothing: the view shows it already.
 */

/** Turns of the frame's thread given to drawing an answer, counted and not timed: one busy with it takes each late. */
export const DRAW_TURNS = 5;
export const TURN_MS = 50;
/** How many of the last requests answered are told from new ones. */
export const ANSWERS_KEPT = 200;

export interface Awaited {
  /** The view was drawn for the first time. */
  rendered(): void;
  /** Request `id` was made. */
  asked(id: number, method: string, args: unknown): void;
  /** Request `id` was answered, or (`ok` false) refused: asking again is then a new request. */
  answered(id: number, ok: boolean): void;
  /** Outputs or parameters changed: what the view has is no longer the answer. */
  changed(): void;
  /** Whether nothing is waited for, and what came last has been drawn. */
  drawn(): boolean;
}

export function createAwaited(): Awaited {
  const waiting = new Map<number, string>();
  const have = new Set<string>();
  let isDrawn = false;
  let round = 0;

  const draw = () => {
    isDrawn = false;
    const mine = ++round;
    let left = DRAW_TURNS;
    const turn = () => {
      if (mine !== round || waiting.size) return;
      if (--left > 0) setTimeout(turn, TURN_MS);
      else isDrawn = true;
    };
    setTimeout(turn, TURN_MS);
  };

  return {
    rendered: draw,
    asked(id, method, args) {
      const what = JSON.stringify([method, args]);
      if (have.has(what)) return;
      waiting.set(id, what);
      isDrawn = false;
    },
    answered(id, ok) {
      const what = waiting.get(id);
      if (what === undefined) return;
      waiting.delete(id);
      if (ok) {
        have.add(what);
        if (have.size > ANSWERS_KEPT) have.delete(have.values().next().value!);
      }
      if (!waiting.size) draw();
    },
    changed() {
      have.clear();
      if (!waiting.size) draw();
    },
    drawn: () => isDrawn,
  };
}
