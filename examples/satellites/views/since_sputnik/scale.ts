/** On the chart, x is decades since 1950 and y is height on a log scale: every step up of OCTAVE is twice as high, from 0 at 100 km. */
export const OCTAVE = 0.45;
export const GROUND = -0.1;
/** Where the lines of what left for good go. */
export const AWAY = 5.4;
/** How the lines move between the heights that are known, in decades: debris spreading, and a satellite climbing to work. */
export const SCATTER = 0.012;
export const CLIMB = 0.04;
/** How suddenly something falls: small is late and fast. */
export const FALL = 0.12;
/** At real scale: the middle of the Earth on the chart, its radius, and how far a unit is. */
export const KM_PER_UNIT = 21082;
export const EARTH = 6378 / KM_PER_UNIT;
export const RING: [number, number] = [6.2, 2.15];
export const HEIGHTS = [200, 500, 1000, 2000, 5000, 10000, 20000, 35786, 60000];

export const yOf = (km: number) => OCTAVE * Math.log2(Math.max(km, 100) / 100);
export const kmOf = (y: number) => 100 * 2 ** (y / OCTAVE);
