import { useCallback, useLayoutEffect, useMemo, useRef, useState, type FocusEvent, type ReactNode } from "react";
import * as stylex from "@stylexjs/stylex";
import { sizedWindow, type RowWindow } from "../rowWindow";

/** From this many rows on, a list draws only the rows in view: a hub of hundreds of projects is not hundreds of rows drawn at once. */
const WINDOW_FROM = 60;
const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select, textarea, [tabindex]:not([tabindex="-1"])';
const ALL_ROWS: RowWindow = { start: 0, end: Number.MAX_SAFE_INTEGER, padTop: 0, padBottom: 0 };

/** The nearest element over `el` that scrolls its content up and down: the page's own scroller when nothing nearer does. */
function scrollerOf(el: HTMLElement): HTMLElement {
  for (let at = el.parentElement; at; at = at.parentElement) {
    const { overflowY } = getComputedStyle(at);
    if (overflowY === "auto" || overflowY === "scroll") return at;
  }
  return document.scrollingElement as HTMLElement;
}

/**
 * A list of any length, drawn a window at a time once it is long: the rows in
 * view of its scroller and some either side (sizedWindow), with space
 * standing for the rest, so the scroller scrolls as if every row were there.
 * The hub's project list, the projects in its left nav, a group's projects.
 *
 * Rows differ in height by kind (`kindOf`, a project with a description under
 * its name is a line taller): each kind is `guess` px until one is drawn, and
 * then as measured. `wrap` puts the rows drawn in what holds them (a `List`);
 * the rows measured are the `<li>`s of a list in it, or else its children.
 * Several windowed lists can share a scroller (the nav's folders): each works
 * out where it is in it.
 *
 * Tab and Shift+Tab still go row by row: the browser scrolls the row focused
 * into view, which draws the ones past it.
 */
export function WindowedRows<T>(props: {
  items: T[];
  row: (item: T) => ReactNode;
  wrap: (rows: ReactNode[]) => ReactNode;
  guess: Record<string, number>;
  kindOf?: (item: T) => string;
  /** The element that scrolls the list: left out, the nearest one over it that does (null: not yet known). */
  scroller?: HTMLElement | null;
  xstyle?: stylex.StyleXStyles;
}) {
  const { items, guess } = props;
  // The caller's function, which may be a new one each render: the rows' heights change with the rows and the sizes measured.
  const kinds = useRef(props.kindOf);
  kinds.current = props.kindOf;
  const kindOf = useCallback((it: T) => kinds.current?.(it) ?? Object.keys(guess)[0], [guess]);
  const windowed = items.length > WINDOW_FROM;
  const box = useRef<HTMLDivElement>(null);
  const top = useRef<HTMLDivElement>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const [found, setFound] = useState<HTMLElement | null>(null);
  const scroller = props.scroller === undefined ? found : props.scroller;
  useLayoutEffect(() => {
    if (props.scroller === undefined && windowed && box.current) setFound(scrollerOf(box.current));
  }, [props.scroller, windowed]);
  const [sizes, setSizes] = useState(guess);
  const heights = useMemo(() => items.map((it) => sizes[kindOf(it)] ?? 0), [items, sizes, kindOf]);
  // At first, the rows a window's height holds from the top: never every row, even for the one render before the list is measured.
  const [win, setWin] = useState<RowWindow>(() => (windowed ? sizedWindow({ heights, scrollTop: 0, viewport: window.innerHeight }) : ALL_ROWS));
  const read = useCallback(() => {
    const el = box.current;
    if (!windowed || !el || !scroller) return;
    const scrolled = scroller === document.scrollingElement ? 0 : scroller.getBoundingClientRect().top;
    // How far into the list the scroller's top is: less than nothing while the list starts below it, which shows only what reaches into view.
    const into = scrolled - el.getBoundingClientRect().top;
    const next = sizedWindow({ heights, scrollTop: into, viewport: Math.max(0, scroller.clientHeight + Math.min(0, into)) });
    // Only a scroll that changes which rows are drawn draws again.
    setWin((w) => (w.start === next.start && w.end === next.end && w.padTop === next.padTop && w.padBottom === next.padBottom ? w : next));
  }, [windowed, scroller, heights]);
  useLayoutEffect(() => {
    if (!windowed || !scroller) return;
    read();
    const on = scroller === document.scrollingElement ? window : scroller;
    on.addEventListener("scroll", read, { passive: true });
    const seen = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(read);
    seen?.observe(scroller);
    return () => {
      on.removeEventListener("scroll", read);
      seen?.disconnect();
    };
  }, [windowed, scroller, read]);
  const shown = windowed ? items.slice(win.start, win.end) : items;
  /** The rows drawn, as elements: the `<li>`s of a list in what `wrap` made, or else its children. */
  const drawn = () => {
    const holder = [...(box.current?.children ?? [])].find((c) => c !== top.current && c !== bottom.current);
    return holder?.querySelector("ul")?.children ?? holder?.children;
  };
  // Focus coming in from outside onto the first or last row drawn, while rows are left out before or after
  // it, came by Tab from above the list or by Shift+Tab from below it (a dialog's focus going round): it
  // belongs on the list's own first or last row, which is drawn and focused here.
  const jump = useRef<"first" | "last" | null>(null);
  const onFocus = (e: FocusEvent<HTMLDivElement>) => {
    const el = box.current;
    const rows = drawn();
    if (!windowed || !el || !scroller || !rows?.length || el.contains(e.relatedTarget as Node | null)) return;
    const at = [...rows].findIndex((r) => r.contains(e.target));
    const edge = at === 0 && win.start > 0 ? "first" : at === rows.length - 1 && win.end < items.length ? "last" : null;
    if (!edge) return;
    jump.current = edge;
    const list = el.getBoundingClientRect();
    const view = scroller === document.scrollingElement ? { top: 0, bottom: window.innerHeight } : scroller.getBoundingClientRect();
    scroller.scrollTop += edge === "first" ? list.top - view.top : list.bottom - view.bottom;
    read();
  };
  useLayoutEffect(() => {
    const edge = jump.current;
    const rows = drawn();
    if (!edge || !rows?.length) return;
    if ((edge === "first" && win.start > 0) || (edge === "last" && win.end < items.length)) return;
    jump.current = null;
    const focusable = rows[edge === "first" ? 0 : rows.length - 1].querySelectorAll<HTMLElement>(FOCUSABLE);
    focusable[edge === "first" ? 0 : focusable.length - 1]?.focus();
  });
  // Each kind of row's real height, from the rows drawn (the last one drawn may have no divider under it).
  useLayoutEffect(() => {
    if (!windowed) return;
    const rows = drawn();
    if (!rows) return;
    const measured: Record<string, number> = {};
    for (let i = 0; i < Math.min(rows.length - 1, shown.length); i++) measured[kindOf(shown[i])] ??= rows[i].getBoundingClientRect().height;
    if (Object.keys(measured).some((k) => Math.abs(measured[k] - (sizes[k] ?? 0)) > 0.5)) setSizes((s) => ({ ...s, ...measured }));
  });
  return (
    <div ref={box} onFocus={onFocus} {...stylex.props(props.xstyle)}>
      {windowed && win.padTop > 0 && <div ref={top} {...stylex.props(spacer.height(win.padTop))} />}
      {props.wrap(shown.map(props.row))}
      {windowed && win.padBottom > 0 && <div ref={bottom} {...stylex.props(spacer.height(win.padBottom))} />}
    </div>
  );
}

const spacer = stylex.create({
  height: (px: number) => ({ height: `${px}px`, flexShrink: 0 }),
});
