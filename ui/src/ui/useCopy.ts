import { useCallback, useEffect, useRef, useState } from "react";

/**
 * Put text on the clipboard; false when the browser refuses. A page on plain
 * http (a hub on another machine without TLS) has no clipboard API: there the
 * text is copied through a selection. The field that holds it goes inside the
 * open dialog, if there is one: a modal makes the rest of the page inert, so
 * a selection outside it copies nothing.
 */
export async function copyText(text: string): Promise<boolean> {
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

/** Copy text to the clipboard; `copied` says so for a moment after. A refused clipboard leaves the text to copy by hand. */
export function useCopy(): [copied: boolean, copy: (text: string) => Promise<void>] {
  const [copied, setCopied] = useState(false);
  const timer = useRef<number | null>(null);
  useEffect(() => () => void (timer.current && clearTimeout(timer.current)), []);
  const copy = useCallback(async (text: string) => {
    if (!(await copyText(text))) return;
    setCopied(true);
    if (timer.current) clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setCopied(false), 1500);
  }, []);
  return [copied, copy];
}
