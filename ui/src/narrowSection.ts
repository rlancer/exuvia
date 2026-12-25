import { createContext, useCallback, useContext, useRef, useState } from "react";
import { useMediaQuery } from "@astryxdesign/core/hooks";

/**
 * How wide (px) a section must be for the admin tables' wide layouts: the widest of them (the server
 * settings, with a column for each variable) needs about 740. Under it each table folds a column into
 * another one's second line, so it fits without scrolling sideways.
 */
export const WIDE_SECTION = 760;

/**
 * Whether the section a table is in is too narrow for its wide layout. The admin page measures its
 * section and provides this: the navs beside the section (the hub's, and the panel's own above 1100px)
 * take a width the viewport alone doesn't tell. `null`: nobody measured.
 */
export const NarrowSection = createContext<boolean | null>(null);

/** Whether to lay a table out narrow: as the admin page measured its section, or else on a phone's width. */
export function useNarrowSection(): boolean {
  const measured = useContext(NarrowSection);
  const phone = useMediaQuery("(max-width: 800px)");
  return measured ?? phone;
}

/** A ref for a section, and how wide (px) it is: `null` until measured. */
export function useMeasuredWidth(): [(el: HTMLElement | null) => void, number | null] {
  const [width, setWidth] = useState<number | null>(null);
  const sized = useRef<ResizeObserver | null>(null);
  const measure = useCallback((el: HTMLElement | null) => {
    sized.current?.disconnect();
    sized.current = null;
    if (!el || typeof ResizeObserver === "undefined") return;
    sized.current = new ResizeObserver(([e]) => setWidth(e.contentRect.width));
    sized.current.observe(el);
  }, []);
  return [measure, width];
}

/** A ref for a section, and whether it is too narrow for its tables' wide layouts (`null` until measured). */
export function useMeasuredNarrow(): [(el: HTMLElement | null) => void, boolean | null] {
  const [measure, width] = useMeasuredWidth();
  return [measure, width === null ? null : width < WIDE_SECTION];
}
