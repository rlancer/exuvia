import { useEffect, useRef, useState } from "react";

/**
 * Whether this tab is being used, so live connections can let go of a server
 * nobody is looking at. An open event stream is a request held open, and a
 * tab left behind other windows, or a browser left running, would otherwise
 * hold one for days: the stream reconnects by itself, and a hub that stops
 * when idle (exuvia hosted per person, say) never would.
 *
 * Asleep: hidden for a minute, or ten minutes without input. Any input, or
 * the tab coming back into view, wakes it at once. Input inside a view's
 * frame never reaches this page, so the frame says when it has some
 * (views/runtime.tsx) and its host passes that on with `noteInput`.
 */
export const HIDDEN_MS = 60_000;
export const IDLE_MS = 10 * 60_000;

export function isAwake(s: { hiddenSince: number | null; lastInput: number; now: number }): boolean {
  if (s.hiddenSince !== null && s.now - s.hiddenSince >= HIDDEN_MS) return false;
  return s.now - s.lastInput < IDLE_MS;
}

/** What `noteInput` dispatches on the window: input the page did not see itself. */
const NOTED = "exuvia:input";

/** Count as input something the page can't see: someone clicking, typing or scrolling in a view's frame (views/host.ts). */
export function noteInput(): void {
  window.dispatchEvent(new Event(NOTED));
}

const INPUT = ["pointerdown", "pointermove", "keydown", "wheel", "touchstart", "focus", NOTED] as const;

export function useAwake(): boolean {
  const [awake, setAwake] = useState(true);
  const lastInput = useRef(Date.now());
  const hiddenSince = useRef<number | null>(document.visibilityState === "hidden" ? Date.now() : null);

  useEffect(() => {
    const check = () => {
      setAwake(isAwake({ hiddenSince: hiddenSince.current, lastInput: lastInput.current, now: Date.now() }));
    };
    const onInput = () => {
      lastInput.current = Date.now();
      setAwake(true);
    };
    const onVisibility = () => {
      if (document.visibilityState === "hidden") hiddenSince.current = Date.now();
      else {
        hiddenSince.current = null;
        onInput();
      }
    };
    for (const name of INPUT) window.addEventListener(name, onInput, { passive: true });
    document.addEventListener("visibilitychange", onVisibility);
    const timer = window.setInterval(check, 15_000);
    return () => {
      for (const name of INPUT) window.removeEventListener(name, onInput);
      document.removeEventListener("visibilitychange", onVisibility);
      window.clearInterval(timer);
    };
  }, []);
  return awake;
}
