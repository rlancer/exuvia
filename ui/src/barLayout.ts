/**
 * What the project's bar shows at a width: the richest of its layouts that
 * fits, giving up words before controls. Pure, so it is tested on its own
 * (barLayout.test.ts). The bar is measured, not the window: the side panel
 * beside it takes 340px of a wide window.
 *
 *   1. everything: Canvas / Notebook with their words, the state counts,
 *      the graph's buttons with their words
 *   2. Canvas / Notebook as icons
 *   3. the buttons as icons too
 *   4. without the state counts (the canvas's nodes carry them too)
 *   5. Canvas / Notebook as one button that switches, as on a phone
 *
 * and when even that is too wide (Parameters, Timeline's "n new" and
 * "Reconnecting…" all at once, #430), the tabs scroll sideways rather than
 * push the graph's buttons out of the bar. The tabs keep their words
 * throughout. On a phone (App.tsx) they lose their counts as well.
 */
export interface BarLayout {
  toggleLabels: boolean;
  buttonLabels: boolean;
  counts: boolean;
  /** Canvas / Notebook as one button that switches between them. */
  toggleOne: boolean;
  /** The tabs scroll sideways: nothing else is left to give way. */
  tabsScroll: boolean;
}

/** Widths measured in the app (px). */
export const BAR = {
  padding: 32,
  gap: 12,
  /** Under 900px (App.tsx's COMPACT) the bar's padding and gaps are smaller. */
  paddingCompact: 16,
  gapCompact: 8,
  /** Graph, Views, Docs and Timeline, with their counts: what is assumed until the tabs are measured (BarHas.tabs). */
  tabs: 290,
  toggleLabels: 173,
  toggleIcons: 66,
  /** Canvas / Notebook as one button. */
  toggleOne: 28,
  /** The "Reconnecting…" badge, while the page has lost the project's events. */
  reconnecting: 106,
  /** One state's dot, number and word ("9 fresh"). */
  perState: 62,
  buttonsLabels: 252,
  buttonsIcons: 88,
  /** Parameters (GraphParams.tsx), with its word or as an icon. */
  paramsLabel: 130,
  paramsIcon: 36,
};

const LAYOUTS: BarLayout[] = [
  { toggleLabels: true, buttonLabels: true, counts: true, toggleOne: false, tabsScroll: false },
  { toggleLabels: false, buttonLabels: true, counts: true, toggleOne: false, tabsScroll: false },
  { toggleLabels: false, buttonLabels: false, counts: true, toggleOne: false, tabsScroll: false },
  { toggleLabels: false, buttonLabels: false, counts: false, toggleOne: false, tabsScroll: false },
  { toggleLabels: false, buttonLabels: false, counts: false, toggleOne: true, tabsScroll: false },
];
const SMALLEST = LAYOUTS[LAYOUTS.length - 1];

/** What the bar holds: the states to count, the graph's buttons (an editor's), the layout switch (a graph with nodes), Parameters (a project with parameters) and "Reconnecting…". */
export interface BarHas {
  states: number;
  buttons: boolean;
  toggle: boolean;
  params?: boolean;
  /** The tabs' width as laid out, their counts and Timeline's "n new" included; BAR.tabs until measured. */
  tabs?: number;
  reconnecting?: boolean;
  /** A window under 900px wide: the bar's smaller padding and gaps. */
  compact?: boolean;
}

/** What a layout needs, for a bar that holds `has` (the tabs at their whole width, scrolling or not). */
export function barWidth(l: BarLayout, has: BarHas): number {
  const gap = has.compact ? BAR.gapCompact : BAR.gap;
  let w = (has.compact ? BAR.paddingCompact : BAR.padding) + (has.tabs || BAR.tabs) + gap; // the space that pushes the rest to the end
  if (has.toggle) w += (l.toggleOne ? BAR.toggleOne : l.toggleLabels ? BAR.toggleLabels : BAR.toggleIcons) + gap;
  if (has.reconnecting) w += BAR.reconnecting + gap;
  if (l.counts && has.states) w += has.states * BAR.perState + gap;
  if (has.buttons) w += (l.buttonLabels ? BAR.buttonsLabels : BAR.buttonsIcons) + gap;
  // Parameters gives up its word with the buttons.
  if (has.params) w += (l.buttonLabels ? BAR.paramsLabel : BAR.paramsIcon) + gap;
  return w;
}

export function barLayout(width: number, has: BarHas): BarLayout {
  return LAYOUTS.find((l) => barWidth(l, has) <= width) ?? { ...SMALLEST, tabsScroll: true };
}
