import { useCallback, useLayoutEffect, useMemo, useRef, useState, type FocusEvent, type KeyboardEvent, type ReactNode } from "react";
import { flushSync } from "react-dom";
import * as stylex from "@stylexjs/stylex";
import { sizedWindow, windowWith, type RowWindow } from "../rowWindow";

/** From this many rows on, a list draws only the rows in view: a hub of hundreds of projects is not hundreds of rows drawn at once. */
const WINDOW_FROM = 60;
/** Rows to draw ahead when Tab crosses the drawn window edge, avoiding a flushSync on every row during fast Tabbing. */
const KEY_OVERSCAN = 10;
const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select, textarea, [tabindex]:not([tabindex="-1"])';
const ALL_ROWS: RowWindow = { start: 0, end: Number.MAX_SAFE_INTEGER, padTop: 0, padBottom: 0 };

/** The places Tab stops in `el`, in order: what can take focus and is shown. */
const tabStops = (el: Element) =>
  [...el.querySelectorAll<HTMLElement>(FOCUSABLE)].filter((f) => f.tabIndex >= 0 && f.getClientRects().length > 0);

/** Where a row is in its list, for assistive technology, which is told of the rows drawn only: spread on the row's `listitem`. */
export type RowPlace = { "aria-posinset": number; "aria-setsize": number };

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
 * `row` is given where its row is in the whole list (`RowPlace`), for the
 * row's `listitem`: a screen reader hears "12 of 300" though only some dozens
 * of rows are drawn. Tab and Shift+Tab go row by row through all of them,
 * however fast: past the rows drawn, the next one is drawn and focused at once.
 */
export function WindowedRows<T>(props: {
  items: T[];
  row: (item: T, place: RowPlace) => ReactNode;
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
  // The window as last drawn, read right after a draw forced from a key or a focus (flushSync), before this render's closure knows it.
  const drawnWin = useRef(win);
  drawnWin.current = win;
  const heightsNow = useRef(heights);
  heightsNow.current = heights;
  /** The rows drawn, as elements: the `<li>`s of a list in what `wrap` made, or else its children. */
  const drawn = () => {
    const holder = [...(box.current?.children ?? [])].find((c) => c !== top.current && c !== bottom.current);
    return holder?.querySelector("ul")?.children ?? holder?.children;
  };
  /**
   * Draws row `i` now, unless it is drawn already, and focuses the first place Tab stops in it (or, `last`,
   * the last): false when it has none. The scroll the focus makes then draws the rows around it.
   */
  const focusRow = (i: number, last: boolean, from: (w: RowWindow) => RowWindow) => {
    flushSync(() => setWin(from));
    // That draw can measure rows anew and so read the scroll again, which the browser's scroll anchoring may
    // have moved as the space over the rows changed: grow the window to the row until it is drawn.
    const has = () => drawnWin.current.start <= i && i < drawnWin.current.end;
    for (let tries = 0; tries < 3 && !has(); tries++) flushSync(() => setWin((w) => windowWith(w, i, heightsNow.current)));
    const row = drawn()?.[i - drawnWin.current.start];
    const stops = row ? tabStops(row) : [];
    const to = stops[last ? stops.length - 1 : 0];
    to?.focus();
    return !!to;
  };
  // Tab on the last place it stops in the rows drawn, while rows are left out after them, goes on to the next
  // row, drawn here at once (and Shift+Tab on the first, to the row before): left to the browser, a press
  // quicker than the scroll that draws the next rows would leave the list, past rows never drawn.
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const rows = drawn();
    if (!windowed || e.key !== "Tab" || e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey || !rows?.length) return;
    const back = e.shiftKey;
    const step = back ? -1 : 1;
    // Only from the last place Tab stops in its row (the first, going back), with no row past it that has one.
    const at = [...rows].findIndex((r) => r.contains(e.target as Node));
    const stops = at < 0 ? [] : tabStops(rows[at]);
    if (e.target !== stops[back ? 0 : stops.length - 1]) return;
    for (let k = at + step; k >= 0 && k < rows.length; k += step) if (tabStops(rows[k]).length) return;
    for (let i = back ? win.start - 1 : win.end; i >= 0 && i < items.length; i += back ? -1 : 1) {
      e.preventDefault();
      const ahead = back ? Math.max(0, i - KEY_OVERSCAN) : Math.min(items.length - 1, i + KEY_OVERSCAN);
      if (focusRow(i, back, (w) => windowWith(w, ahead, heightsNow.current))) return;
    }
  };
  // Focus coming in from outside onto the first or last row drawn, while rows are left out before or after
  // it, came by Tab from above the list or by Shift+Tab from below it (a dialog's focus going round): it
  // belongs on the list's own first or last row, which is drawn and focused here at once. Taken as the focus
  // goes down to the row, not as it comes back up: what takes focus in the row (a tooltip that opens) can
  // have React draw at once, and with it a redraw still to come from a scroll, which drops the row, and a
  // focus event from a row no longer drawn never comes back up to here (#496).
  const onFocusCapture = (e: FocusEvent<HTMLDivElement>) => {
    const el = box.current;
    const rows = drawn();
    if (!windowed || !el || !scroller || !rows?.length || el.contains(e.relatedTarget as Node | null)) return;
    const at = [...rows].findIndex((r) => r.contains(e.target));
    const edge = at === 0 && win.start > 0 ? "first" : at === rows.length - 1 && win.end < items.length ? "last" : null;
    if (!edge) return;
    const viewport = scroller === document.scrollingElement ? window.innerHeight : scroller.clientHeight;
    const scrollTop = edge === "first" ? 0 : heights.reduce((a, b) => a + b, 0) - viewport;
    focusRow(edge === "first" ? 0 : items.length - 1, edge === "last", () => sizedWindow({ heights, scrollTop, viewport }));
  };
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
    <div ref={box} onFocusCapture={onFocusCapture} onKeyDown={onKeyDown} {...stylex.props(props.xstyle)}>
      {windowed && win.padTop > 0 && <div ref={top} {...stylex.props(spacer.height(win.padTop))} />}
      {props.wrap(shown.map((it, k) => props.row(it, { "aria-posinset": (windowed ? win.start : 0) + k + 1, "aria-setsize": items.length })))}
      {windowed && win.padBottom > 0 && <div ref={bottom} {...stylex.props(spacer.height(win.padBottom))} />}
    </div>
  );
}

const spacer = stylex.create({
  height: (px: number) => ({ height: `${px}px`, flexShrink: 0 }),
});
