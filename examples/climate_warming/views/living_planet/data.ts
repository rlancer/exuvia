import type { Planet } from "./engine";
import { toVec } from "./engine";

export interface FrameRow {
  year: number;
  months: number;
  anomaly_c: number;
  cells: string;
}
export interface MonthRow {
  year: number;
  month: number;
  anomaly_c: number;
}
export interface StationRow {
  name: string;
  lat: number;
  lon: number;
  trend: number;
  years: number;
  d1950: number | null;
  d1960: number | null;
  d1970: number | null;
  d1980: number | null;
  d1990: number | null;
  d2000: number | null;
  d2010: number | null;
  d2020: number | null;
}
export interface CountryRow {
  iso_a3: string;
  country: string;
  station_count: number;
  warming_c_decade: number | null;
  avg_hot_days_35c: number | null;
  peak_tmax_c: number | null;
  focus_year: string;
  lon: number;
  lat: number;
  geom: string;
}
export type Ring = [number, number][];
export interface Country extends Omit<CountryRow, "geom"> {
  polygons: Ring[][];
  box: [number, number, number, number];
}

export const DECADES = [1950, 1960, 1970, 1980, 1990, 2000, 2010, 2020] as const;
/** The histogram: columns 0.1 degrees wide, dots side by side in each. */
export const BIN = 0.1;
export const ACROSS = 8;

export interface Climate extends Planet {
  lastYear: number;
  /** Months in the last year so far. */
  lastMonths: number;
  stationRows: StationRow[];
  /** Share of stations above their own normal, per decade. */
  above: number[];
  /** Dots per column in the first decade, for its outline. */
  firstShape: Map<number, number>;
  /** Rows in the tallest column of any decade. */
  tallest: number;
}

export const CELLS = 72 * 36;

export function build(frames: FrameRow[], months: MonthRow[], stationRows: StationRow[]): Climate {
  const cells = new Int8Array(frames.length * CELLS);
  frames.forEach((f, y) => {
    const raw = atob(f.cells);
    for (let i = 0; i < CELLS; i++) cells[y * CELLS + i] = raw.charCodeAt(i);
  });
  const stations = new Float32Array(stationRows.length * 4);
  stationRows.forEach((s, i) => stations.set([...toVec(s.lon, s.lat), s.trend], i * 4));

  let tallest = 1;
  let firstShape = new Map<number, number>();
  const above: number[] = [];
  const decades = DECADES.map((d) => {
    const out = new Float32Array(stationRows.length * 3);
    const filled = new Map<number, number>();
    let up = 0;
    let n = 0;
    stationRows.forEach((s, i) => {
      const v = s[`d${d}`];
      if (v == null) return;
      n++;
      if (v > 0) up++;
      const bin = Math.floor(v / BIN + 1e-6);
      const k = filled.get(bin) ?? 0;
      filled.set(bin, k + 1);
      const row = Math.floor(k / ACROSS);
      if (row > tallest) tallest = row;
      out.set([(bin + ((k % ACROSS) + 0.5) / ACROSS) * BIN, row, 1], i * 3);
    });
    if (!firstShape.size) firstShape = filled;
    above.push(n ? up / n : 0);
    return out;
  });

  const last = frames[frames.length - 1];
  return {
    firstYear: frames[0].year,
    lastYear: last.year,
    lastMonths: last.months,
    years: frames.length,
    cells,
    months: Float32Array.from(months, (m) => m.anomaly_c),
    yearly: Float32Array.from(frames, (f) => f.anomaly_c),
    stations,
    decades,
    stationRows,
    above,
    firstShape,
    tallest: tallest + 1,
  };
}

export function parseCountries(rows: CountryRow[]): Country[] {
  return rows.map(({ geom, ...c }) => {
    const g = JSON.parse(geom) as { type: string; coordinates: unknown };
    const polygons = (g.type === "Polygon" ? [g.coordinates] : g.coordinates) as Ring[][];
    const box: Country["box"] = [180, 90, -180, -90];
    for (const p of polygons)
      for (const [x, y] of p[0]) {
        box[0] = Math.min(box[0], x);
        box[1] = Math.min(box[1], y);
        box[2] = Math.max(box[2], x);
        box[3] = Math.max(box[3], y);
      }
    return { ...c, polygons, box };
  });
}

function inside(ring: Ring, x: number, y: number): boolean {
  let hit = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, yi] = ring[i];
    const [xj, yj] = ring[j];
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) hit = !hit;
  }
  return hit;
}

export function countryAt(countries: Country[], lon: number, lat: number): Country | null {
  return (
    countries.find(
      ({ box, polygons }) =>
        lon >= box[0] && lon <= box[2] && lat >= box[1] && lat <= box[3] && polygons.some((p) => inside(p[0], lon, lat) && !p.slice(1).some((h) => inside(h, lon, lat))),
    ) ?? null
  );
}

/** Outlines as segments just above the ground, for Engine.setLine. */
export function outlines(countries: Country[]): Float32Array {
  const out: number[] = [];
  for (const c of countries)
    for (const p of c.polygons)
      for (const ring of p)
        for (let i = 1; i < ring.length; i++) {
          const [a, b] = [ring[i - 1], ring[i]];
          // The seam at 180 degrees is not a border.
          if (Math.abs(a[0]) > 179.9 && Math.abs(b[0]) > 179.9) continue;
          out.push(...toVec(a[0], a[1], 1.002), ...toVec(b[0], b[1], 1.002));
        }
  return Float32Array.from(out);
}

const cellOf = (lon: number, lat: number) =>
  Math.min(35, Math.max(0, Math.floor((lat + 90) / 5))) * 72 + (Math.floor((lon + 180) / 5) + 72) % 72;

/** One place's yearly anomalies. */
export function seriesAt(c: Climate, lon: number, lat: number): number[] {
  const cell = cellOf(lon, lat);
  return Array.from({ length: c.years }, (_, y) => c.cells[y * CELLS + cell] / 10);
}

export const mean = (v: ArrayLike<number>, from = 0, to = v.length) => {
  let sum = 0;
  for (let i = from; i < to; i++) sum += v[i];
  return sum / Math.max(1, to - from);
};

/** The mean of the last ten years above a latitude, weighted by area. */
export function northOf(c: Climate, lat: number): number {
  let sum = 0;
  let weight = 0;
  for (let row = Math.floor((lat + 90) / 5); row < 36; row++) {
    const w = Math.cos(((-87.5 + row * 5) * Math.PI) / 180);
    for (let y = c.years - 10; y < c.years; y++)
      for (let x = 0; x < 72; x++) {
        sum += (w * c.cells[y * CELLS + row * 72 + x]) / 10;
        weight += w;
      }
  }
  return sum / weight;
}

/** The ten years round a birth: the first and last index, kept inside the record and out of the present decade. */
export function around(c: Climate, year: number): [number, number] {
  const from = Math.max(0, Math.min(c.years - 20, year - c.firstYear - 5));
  return [from, from + 10];
}

/** Every cell's change between the ten years round `year` and the last ten. */
export function changeSince(c: Climate, year: number): Int8Array {
  const [from, to] = around(c, year);
  const out = new Int8Array(CELLS);
  for (let i = 0; i < CELLS; i++) {
    let v = 0;
    for (let y = 0; y < 10; y++) v += c.cells[(c.years - 10 + y) * CELLS + i] - c.cells[(from + y) * CELLS + i];
    out[i] = Math.max(-127, Math.min(127, Math.round(v / (to - from))));
  }
  return out;
}

export function nearestStations(c: Climate, lon: number, lat: number, count = 3): { row: StationRow; km: number }[] {
  const p = toVec(lon, lat);
  return c.stationRows
    .map((row, i) => ({
      row,
      km: 6371 * Math.acos(Math.min(1, p[0] * c.stations[i * 4] + p[1] * c.stations[i * 4 + 1] + p[2] * c.stations[i * 4 + 2])),
    }))
    .filter((s) => s.km < 600)
    .sort((a, b) => a.km - b.km)
    .slice(0, count);
}

export const signed = (v: number, digits = 1) => `${v < 0 ? "−" : "+"}${Math.abs(v).toFixed(digits)}`;
export const stationName = (raw: string) =>
  raw
    .replace(/_/g, " ")
    .toLowerCase()
    .replace(/(^|[\s(/-])\p{L}/gu, (m) => m.toUpperCase());
export const placeName = (lat: number, lon: number) =>
  `${Math.abs(lat).toFixed(1)}°${lat < 0 ? "S" : "N"} ${Math.abs(lon).toFixed(1)}°${lon < 0 ? "W" : "E"}`;
export const MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

/** earth.json's three maps, unpacked into the channels of one image. */
export async function loadEarth(asset: { image: string; width: number; height: number }): Promise<ImageData> {
  const { width: w, height: h } = asset;
  const img = new Image();
  img.src = asset.image;
  await img.decode();
  const canvas = document.createElement("canvas");
  canvas.width = w;
  canvas.height = h * 3;
  const ctx = canvas.getContext("2d", { willReadFrequently: true })!;
  ctx.drawImage(img, 0, 0);
  const src = ctx.getImageData(0, 0, w, h * 3).data;
  const out = new ImageData(w, h);
  const n = w * h * 4;
  for (let i = 0; i < n; i += 4) {
    out.data[i] = src[i];
    out.data[i + 1] = src[n + i];
    out.data[i + 2] = src[2 * n + i];
    out.data[i + 3] = 255;
  }
  return out;
}
