import type { APIRoute } from "astro";
import { datasets } from "../lib/datasets";
import { getDocs } from "../lib/docs";
import { products, examples } from "../lib/navigation";
import { url } from "../lib/paths";
import { SITE } from "../lib/project";

// XML sitemap for search engines on https://exuvia.run/.
// Lists every public HTML page; redirects and plain-text agent files are left out.
const STATIC_PAGES = [
  "/",
  "/get-started/",
  "/product/",
  ...Object.keys(products).map(slug => `/product/${slug}/`),
  "/features/",
  "/connectors/",
  "/datasets/",
  ...datasets.map(d => `/datasets/${d.slug}/`),
  "/enterprise/",
  "/examples/",
  ...Object.keys(examples).map(slug => `/examples/${slug}/`),
  "/demos/climate-warming/",
  "/demos/climate-warming/workbench/",
  "/demos/world-soccer/",
  "/demos/world-soccer/workbench/",
  "/demos/satellites/",
  "/demos/satellites/workbench/",
  "/demos/nyc-taxi/",
  "/demos/nyc-taxi/workbench/",
  "/demos/sec-research/",
  "/demos/sec-research/workbench/",
  "/demos/inflation-forecast/",
  "/demos/inflation-forecast/workbench/",
  "/demos/privacy-laws/",
  "/demos/privacy-laws/workbench/",
  "/compare/",
  "/changelog/",
  "/docs/",
  "/brand/",
  "/about/",
  "/built-on/",
  "/contact/",
  "/privacy/",
  "/security/",
  "/terms/",
];

const escapeXml = (s: string) =>
  s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

export const GET: APIRoute = async ({ site }) => {
  const origin = (site ? site.origin : SITE).replace(/\/+$/, "");
  const docs = await getDocs();
  const paths = [...STATIC_PAGES, ...docs.map((d) => `/docs/${d.slug}/`)];
  const entries = paths
    .map((p) => `  <url><loc>${escapeXml(`${origin}${url(p)}`)}</loc></url>`)
    .join("\n");
  const xml =
    `<?xml version="1.0" encoding="UTF-8"?>\n` +
    `<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n` +
    `${entries}\n` +
    `</urlset>\n`;
  return new Response(xml, { headers: { "Content-Type": "application/xml; charset=utf-8" } });
};
