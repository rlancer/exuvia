import { signed } from "./data";

/** The data is in Celsius. These are the two ways it is written on the page. */
export interface Units {
  name: "°C" | "°F";
  /** A difference in degrees, which has no freezing point to add. */
  change(c: number, digits?: number): string;
  /** A temperature on the thermometer. */
  reading(c: number, digits?: number): string;
  distance(km: number): string;
  /** The Paris Agreement's 1.5 °C, on the spiral and in a sentence. */
  limit: string;
  limitText: string;
  /** The numbers on the stations' axis and at the ends of the colour scales, in this unit. */
  ticks: number[];
  scale: [number, number];
  globalScale: [number, number];
  /** Celsius in one of this unit's degrees. */
  degree: number;
}

export const CELSIUS: Units = {
  name: "°C",
  change: (c, digits) => `${signed(c, digits)} °C`,
  reading: (c, digits = 0) => `${c.toFixed(digits)} °C`,
  distance: (km) => `${Math.round(km)} km`,
  limit: "1.5 °C",
  limitText: "1.5 °C",
  ticks: [-2, -1, 0, 1, 2, 3, 4, 5],
  scale: [-2, 6],
  globalScale: [-0.5, 2],
  degree: 1,
};
export const FAHRENHEIT: Units = {
  name: "°F",
  change: (c, digits) => `${signed(c * 1.8, digits)} °F`,
  reading: (c, digits = 0) => `${(c * 1.8 + 32).toFixed(digits)} °F`,
  distance: (km) => `${Math.round(km / 1.609344)} mi`,
  limit: "2.7 °F",
  limitText: "2.7 °F (1.5 °C)",
  ticks: [-2, 0, 2, 4, 6, 8, 10],
  scale: [-4, 10],
  globalScale: [-1, 4],
  degree: 1 / 1.8,
};

const KEPT = "living-planet-units";
/** Where a thermometer reads in Fahrenheit. */
const PLACES = new Set(["US", "BS", "BZ", "KY", "PW", "FM", "MH", "LR", "PR", "GU", "VI", "AS", "MP"]);

/** What the reader chose before, or else what their browser's region uses. */
export function preferredUnits(): Units {
  try {
    const kept = localStorage.getItem(KEPT);
    if (kept) return kept === FAHRENHEIT.name ? FAHRENHEIT : CELSIUS;
  } catch {
    /* no storage in the workbench's sandbox */
  }
  try {
    return PLACES.has(new Intl.Locale(navigator.language).region ?? "") ? FAHRENHEIT : CELSIUS;
  } catch {
    return CELSIUS;
  }
}
export function keepUnits(units: Units): void {
  try {
    localStorage.setItem(KEPT, units.name);
  } catch {
    /* as above */
  }
}
