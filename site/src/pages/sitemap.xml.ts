import type { APIRoute } from "astro";
import { getDocs } from "../lib/docs";
import { SITE } from "../lib/project";

// XML sitemap for search engines on https://exuvia.run/.
// Lists every public HTML page; redirects and plain-text agent files are left out.
const STATIC_PAGES = [
  "/",
  "/docs/",
  "/brand/",
  "/about/",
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
    .map((p) => `  <url><loc>${escapeXml(`${origin}${p}`)}</loc></url>`)
    .join("\n");
  const xml =
    `<?xml version="1.0" encoding="UTF-8"?>\n` +
    `<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n` +
    `${entries}\n` +
    `</urlset>\n`;
  return new Response(xml, { headers: { "Content-Type": "application/xml; charset=utf-8" } });
};
