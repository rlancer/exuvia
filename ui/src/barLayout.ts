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
 *
 * The tabs keep their words throughout. On a phone (App.tsx) they lose their
 * counts and Canvas / Notebook is one button instead.
 */
export interface BarLayout {
  toggleLabels: boolean;
  buttonLabels: boolean;
  counts: boolean;
}

/** Widths measured in the app (px). */
export const BAR = {
  padding: 32,
  gap: 12,
  /** Graph, Views, Docs and Timeline, with their counts: what is assumed until the tabs are measured (BarHas.tabs). */
  tabs: 290,
  toggleLabels: 173,
  toggleIcons: 66,
  /** One state's dot, number and word ("9 fresh"). */
  perState: 62,
  buttonsLabels: 252,
  buttonsIcons: 88,
  /** Parameters (GraphParams.tsx), with its word or as an icon. */
  paramsLabel: 130,
  paramsIcon: 36,
};

const LAYOUTS: BarLayout[] = [
  { toggleLabels: true, buttonLabels: true, counts: true },
  { toggleLabels: false, buttonLabels: true, counts: true },
  { toggleLabels: false, buttonLabels: false, counts: true },
  { toggleLabels: false, buttonLabels: false, counts: false },
];

/** What a layout needs, for a bar that holds `has`. */
/** What the bar holds: the states to count, the graph's buttons (an editor's), the layout switch (a graph with nodes) and Parameters (a project with parameters). */
export interface BarHas {
  states: number;
  buttons: boolean;
  toggle: boolean;
  params?: boolean;
  /** The tabs' width as laid out, their counts and Timeline's "n new" included; BAR.tabs until measured. */
  tabs?: number;
}

export function barWidth(l: BarLayout, has: BarHas): number {
  let w = BAR.padding + (has.tabs || BAR.tabs) + BAR.gap; // the space that pushes the rest to the end
  if (has.toggle) w += (l.toggleLabels ? BAR.toggleLabels : BAR.toggleIcons) + BAR.gap;
  if (l.counts && has.states) w += has.states * BAR.perState + BAR.gap;
  if (has.buttons) w += (l.buttonLabels ? BAR.buttonsLabels : BAR.buttonsIcons) + BAR.gap;
  // Parameters gives up its word with the buttons.
  if (has.params) w += (l.buttonLabels ? BAR.paramsLabel : BAR.paramsIcon) + BAR.gap;
  return w;
}

export function barLayout(width: number, has: BarHas): BarLayout {
  return LAYOUTS.find((l) => barWidth(l, has) <= width) ?? LAYOUTS[LAYOUTS.length - 1];
}
