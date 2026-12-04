import { createContext, useContext } from "react";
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
