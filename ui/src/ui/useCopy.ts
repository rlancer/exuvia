import { useCallback, useEffect, useRef, useState } from "react";
import { useAnnounce } from "@astryxdesign/core/hooks";

/**
 * Put text on the clipboard; false when the browser refuses. A page on plain
 * http (a hub on another machine without TLS) has no clipboard API: there the
 * text is copied through a selection. The field that holds it goes inside the
 * open dialog, if there is one: a modal makes the rest of the page inert, so
 * a selection outside it copies nothing.
 *
 * Text still to be fetched is passed as its promise, not awaited first:
 * Safari takes a write only during the click, and a promise handed over then
 * counts. It rejects when the promise does.
 */
export async function copyText(text: string | Promise<string>): Promise<boolean> {
  if (typeof text !== "string") {
    const blob = text.then((t) => new Blob([t], { type: "text/plain" }));
    blob.catch(() => {}); // said below, by the text itself
    try {
      await navigator.clipboard.write([new ClipboardItem({ "text/plain": blob })]);
      return true;
    } catch {
      text = await text;
    }
  }
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const focused = document.activeElement;
    const field = document.createElement("textarea");
    field.value = text;
    (focused?.closest("dialog") ?? document.body).appendChild(field);
    field.select();
    const done = document.execCommand("copy");
    field.remove();
    if (focused instanceof HTMLElement) focused.focus();
    return done;
  }
}

/** What the last copy came to, for a moment after it. */
export type CopyState = "idle" | "copied" | "failed";

/** What a control says of the last copy, seen and read out. */
export const COPY_WORDS = { copied: "Copied", failed: "Couldn't copy" } as const;

/**
 * Copy text to the clipboard. `state` says how it went for two seconds, and a
 * screen reader is told: a changed icon says nothing to it. For a control
 * that is not a `CopyButton` (a menu's entry).
 */
export function useCopy(): [state: CopyState, copy: (text: string | Promise<string>) => Promise<boolean>] {
  const announce = useAnnounce();
  const [state, setState] = useState<CopyState>("idle");
  const timer = useRef<number | null>(null);
  useEffect(() => () => void (timer.current && clearTimeout(timer.current)), []);
  const copy = useCallback(
    async (text: string | Promise<string>) => {
      const done = await copyText(text);
      const now = done ? "copied" : "failed";
      setState(now);
      announce(COPY_WORDS[now], done ? "polite" : "assertive");
      if (timer.current) clearTimeout(timer.current);
      timer.current = window.setTimeout(() => setState("idle"), 2000);
      return done;
    },
    [announce],
  );
  return [state, copy];
}
