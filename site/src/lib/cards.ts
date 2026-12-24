/**
 * The social cards: the picture a link to the site unfolds into when it is
 * shared (`og:image`). Every page names one (layouts/Base.astro), and the
 * brand page shows them all.
 *
 * A card is a picture, and nothing is written over it: the site that unfolds
 * the link sets the page's title and description beside it, and a card is
 * often shown too small to read. The home page has one, each part of the
 * product has the part of the app it is about, each live app has its own
 * opening, the docs' front page has one, each group of docs pages shares one,
 * and the brand page has one.
 *
 * A card is a 1200 x 630 PNG in `public/og/`. Its source is a page of this
 * site, `/card/<name>/`, which exists only under `astro dev`;
 * `bun tools/capture.mjs cards <site url>` photographs each one. The build
 * fails when a card has no PNG, so a group of docs added to the site is
 * given its card or stops the build, never shared with the wrong picture.
 */
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import type { ImageMetadata } from "astro";
import audit from "../assets/shots/admin-audit.png";
import { ENTERPRISE } from "./enterprise";
import { gallery } from "./examples";
import { tours } from "./products";
import type { Crop } from "./shots";
import { GROUPS, getDocs, type DocGroup } from "./docs";

export const CARD = { width: 1200, height: 630 };

/**
 * The mark beside the name, as a see-through PNG in `public/brand/`: the one
 * piece of the brand that cannot be a plain SVG, because the name is set in
 * a typeface. `ink` is the name's colour; with `flat` the mark is that
 * colour too, for a place with one ink.
 */
export type Lockup = { name: string; what: string; ink: string; flat?: boolean };
export const LOCKUPS: Lockup[] = [
  { name: "exuvia-lockup-on-dark", what: "The mark and the name, for a dark ground", ink: "#e9e7e1" },
  { name: "exuvia-lockup-on-light", what: "The mark and the name, for a light ground", ink: "#111214" },
  { name: "exuvia-lockup-one-colour", what: "The mark and the name in one ink", ink: "#111214", flat: true },
];

export type Card = {
  /** The PNG is `public/og/<name>.png`. */
  name: string;
  /** How it is drawn (pages/card/[...name].astro). */
  look: "sea" | "docs" | "group" | "brand" | "shot" | "app";
  /** A page that wears it, root-relative. */
  page: string;
  /** What it is the card of, as the brand page says it. */
  label: string;
  /** The animal of src/lib/poly.ts drawn on it. */
  animal?: string;
  /** The picture on it: a part of the app ("shot"), or a live app's opening ("app"). */
  picture?: { image: ImageMetadata; crop?: Crop };
  /** What the picture shows, for someone who cannot see it. */
  alt: string;
};

// The docs run from the oldest animal to the lobster: each group of pages has
// one of the five, in outline, on its card.
const ANIMALS = {
  Start: "Waptia",
  Build: "Ceratiocaris",
  Run: "Palaeopalaemon",
  Integrate: "Eryma",
  Project: "Homarus",
};

// Related topics share the existing set of five illustrations and stable PNG URLs.
const artwork: Record<DocGroup, keyof typeof ANIMALS> = {
  "Start": "Start",
  "Data pipelines": "Build",
  "Connecting data": "Integrate",
  "Building apps": "Build",
  "AI and agents": "Integrate",
  "Automation and delivery": "Run",
  "Deployment and administration": "Run",
  "Reference": "Project",
};
export const groupCard = (group: DocGroup) => `docs-${artwork[group].toLowerCase()}`;

export async function getCards(): Promise<Card[]> {
  const docs = await getDocs();
  return [
    {
      name: "home",
      look: "sea",
      page: "/",
      label: "Home page",
      animal: "Homarus",
      alt: "A lobster drawn in dots of blue light, in dark water over a sea floor drawn the same way.",
    },
    ...tours.map((tour): Card => ({
      name: `product-${tour.id}`,
      look: "shot",
      page: `/product/${tour.id}/`,
      label: tour.title,
      picture: { image: tour.image, crop: tour.crop },
      alt: `${tour.alt}.`,
    })),
    {
      name: "enterprise",
      look: "shot",
      page: "/enterprise/",
      label: "Enterprise",
      picture: { image: audit, crop: ENTERPRISE.crop },
      alt: `${ENTERPRISE.alt}.`,
    },
    ...gallery.flatMap((item): Card[] =>
      item.live && item.image
        ? [{
            name: `example-${item.id}`,
            look: "app",
            page: `/examples/${item.id}/`,
            label: item.title,
            picture: { image: item.image },
            alt: `${item.imageAlt ?? item.title}.`,
          }]
        : [],
    ),
    {
      name: "docs",
      look: "docs",
      page: "/docs/",
      label: "Docs",
      animal: "Homarus",
      alt: "A low-poly blue lobster, and above it the outlines of four older shelled animals.",
    },
    ...Object.entries(ANIMALS).map(([key, animal]): Card => {
      const groups = GROUPS.filter(group => artwork[group] === key);
      const group = groups[0];
      const first = docs.find((doc) => doc.group === group);
      if (!first) throw new Error(`Missing docs page for the ${key} social card.`);
      return {
        name: groupCard(group),
        look: "group",
        page: `/docs/${first.slug}/`,
        label: `Docs: ${groups.join(", ")}`,
        animal,
        alt: `The outline of ${animal}, a shelled animal drawn in low-poly lines.`,
      };
    }),
    {
      name: "brand",
      look: "brand",
      page: "/brand/",
      label: "Brand",
      animal: "Homarus",
      alt: "The exuvia mark, a low-poly lobster's claw, above the colours of the site.",
    },
  ];
}

/** The card called `name`, and the address of its PNG. */
export async function getCard(name: string): Promise<Card & { src: string }> {
  const card = (await getCards()).find((c) => c.name === name);
  if (!card) throw new Error(`No social card called "${name}" (src/lib/cards.ts).`);
  const file = path.join(process.cwd(), "public", "og", `${name}.png`);
  if (!existsSync(file)) {
    // While the cards are being drawn there is nothing to photograph yet.
    if (import.meta.env.DEV) return { ...card, src: `/og/${name}.png` };
    throw new Error(
      `The social card public/og/${name}.png is missing. With the site running (bun run dev): bun tools/capture.mjs cards http://localhost:4380`,
    );
  }
  // Sites that unfold links keep the picture by its address, so the address
  // changes when the picture does.
  const stamp = createHash("sha1").update(readFileSync(file)).digest("hex").slice(0, 8);
  return { ...card, src: `/og/${name}.png?v=${stamp}` };
}
