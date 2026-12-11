import type { APIRoute } from "astro";
import { ADVISORY, SITE } from "../../lib/project";

// RFC 9116: where to report a security problem. Made at build time because
// the file must carry an Expires date less than a year ahead; every deploy
// moves it forward, and the site deploys far more often than once a year.
const DAY = 24 * 3600 * 1000;

export const GET: APIRoute = () => {
  const expires = new Date(Date.now() + 300 * DAY);
  expires.setUTCHours(0, 0, 0, 0);
  const lines = [
    `Contact: ${ADVISORY}`,
    `Expires: ${expires.toISOString()}`,
    `Policy: ${SITE}/security/`,
    "Preferred-Languages: en",
    `Canonical: ${SITE}/.well-known/security.txt`,
  ];
  return new Response(lines.join("\n") + "\n", { headers: { "Content-Type": "text/plain; charset=utf-8" } });
};
