/**
 * How a part of a screenshot fills a frame, for components/Shot.astro and the
 * docs' figures. The styles are `.shot-frame` in styles/global.css.
 */
import type { ImageMetadata } from "astro";

/** x, y, width and height, in the app's own pixels. */
export type Crop = readonly [number, number, number, number];

/** tools/capture.mjs photographs the app at twice its size. */
const SCALE = 2;

function whole(image: ImageMetadata): Crop {
  return [0, 0, image.width / SCALE, image.height / SCALE];
}

function part(image: ImageMetadata, crop: Crop = whole(image)): Crop {
  const [, , width, height] = whole(image);
  const [x, y, w, h] = crop;
  if (x < 0 || y < 0 || x + w > width || y + h > height) {
    throw new Error(`The crop ${crop.join(", ")} reaches past a screenshot of ${width} x ${height}: ${image.src}`);
  }
  return crop;
}

/** The frame's shape and where the picture sits in it, as custom properties. */
export function frameStyle(image: ImageMetadata, crop?: Crop, phone?: Crop): string {
  const width = image.width / SCALE;
  const set = (name: string, [x, y, w, h]: Crop) =>
    `--${name}ratio:${w}/${h};--${name}width:${round((width / w) * 100)}%;--${name}x:${round((-x / w) * 100)}%;--${name}y:${round((-y / h) * 100)}%`;
  return `${set("", part(image, crop))};${set("p-", part(image, phone ?? crop))}`;
}

/** The `sizes` of a picture that is larger than the frame it is seen through. */
export function shotSizes(image: ImageMetadata, crop: Crop | undefined, phone: Crop | undefined, slot: string, phoneSlot: string): string {
  const width = image.width / SCALE;
  const times = (c?: Crop) => round(width / part(image, c)[2], 2);
  return `(max-width: 700px) calc(${phoneSlot} * ${times(phone ?? crop)}), calc(${slot} * ${times(crop)})`;
}

const round = (n: number, digits = 3) => Number(n.toFixed(digits));

/**
 * The part of each screenshot that the docs show, by its name in
 * src/assets/shots/: a docs page is 46rem wide, and the whole window at that
 * size cannot be read. A click opens the window.
 */
export const DOCS_CROPS: Record<string, Crop> = {
  data: [636, 88, 464, 520],
  "data-tab": [256, 88, 844, 480],
  "data-table": [262, 88, 838, 520],
  files: [1106, 60, 334, 450],
  folder: [262, 88, 838, 380],
  "data-sources": [262, 88, 838, 570],
  notebook: [230, 88, 620, 560],
  "docs-tab": [236, 88, 850, 590],
  timeline: [256, 88, 830, 760],
  storage: [0, 88, 1010, 470],
  packages: [396, 238, 648, 420],
  views: [240, 88, 850, 620],
  "view-code": [240, 88, 850, 620],
  downloads: [636, 470, 464, 430],
  agent: [636, 88, 804, 620],
  history: [636, 88, 464, 480],
  hub: [470, 55, 760, 540],
  share: [440, 68, 560, 540],
  "data-keys": [398, 68, 644, 600],
  "admin-keys": [500, 60, 920, 600],
  "tutorial-graph": [130, 88, 970, 690],
  "tutorial-view": [236, 88, 520, 290],
};

/** A crop is shown a little larger than life at most: a narrow one does not fill the column. */
export const cropWidth = (crop: Crop): string => `${Math.round(crop[2] * 1.12)}px`;
