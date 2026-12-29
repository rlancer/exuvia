// First-party, cookieless analytics endpoint for exuvia.run and slop.exuvia.run.
//
// Static assets are served directly by Cloudflare's Asset Worker; only `/api/e`
// is routed here via `assets.run_worker_first`. Any other request that falls
// through (for example, a 404 page) is handed back to `env.ASSETS`.
//
// Writes go to the `exuvia_site` Workers Analytics Engine dataset with no
// cookies, no IP addresses, no user-agent strings, and no visitor identifiers:
//   index1  "<host>:<event>"
//   blob1   event        (pageview | copy | demo | video | outbound)
//   blob2   host         (exuvia.run | slop.exuvia.run)
//   blob3   path         (pathname only, no query or fragment)
//   blob4   target       (copy label, demo slug, video id/title, or host+path)
//   blob5   ref_host     (external referrer hostname only, lowercase, no www.)
//   blob6   utm_source
//   blob7   utm_medium
//   blob8   utm_campaign
//   blob9   country      (2-letter ISO code from Cloudflare edge, or "")
//   blob10  device       (mobile | tablet | desktop | "")
//   double1 1

const MAX_BODY_BYTES = 2048;

const ALLOWED_EVENTS = new Set(["pageview", "copy", "demo", "video", "outbound"]);
const ALLOWED_DEVICES = new Set(["mobile", "tablet", "desktop"]);
const HOST_ALIASES = new Map([
  ["exuvia.run", "exuvia.run"],
  ["www.exuvia.run", "exuvia.run"],
  ["slop.exuvia.run", "slop.exuvia.run"],
]);

const BOT_UA_RE =
  /\b(?:googlebot|bingbot|duckduckbot|baiduspider|yandexbot|slurp|facebookexternalhit|twitterbot|slackbot|discordbot|linkedinbot|whatsapp|applebot|ahrefsbot|semrushbot|mj12bot|dotbot|petalbot|bytespider|gptbot|claudebot|oai-searchbot|perplexitybot|ccbot|crawler|spider)\b/i;

const HOSTNAME_RE = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/;
const COUNTRY_RE = /^[A-Z]{2}$/;
const CONTROL_RE = /[\u0000-\u001f\u007f]+/g;

function cleanText(value, maxLen) {
  if (typeof value !== "string") return "";
  return value.replace(CONTROL_RE, " ").replace(/\s+/g, " ").trim().slice(0, maxLen);
}

function cleanPath(value) {
  if (typeof value !== "string") return "";
  const stripped = value.split(/[?#]/, 1)[0];
  const cleaned = cleanText(stripped, 256);
  return cleaned.startsWith("/") ? cleaned : "";
}

function cleanTarget(event, value) {
  const raw = typeof value === "string" ? value : "";
  const base = event === "outbound" ? raw.split(/[?#]/, 1)[0] : raw;
  return cleanText(base, 256);
}

function cleanRefHost(value, selfHost) {
  if (typeof value !== "string") return "";
  let host = value.trim().toLowerCase();
  if (!host) return "";
  if (host.includes("://")) {
    try {
      host = new URL(host).hostname.toLowerCase();
    } catch {
      return "";
    }
  } else {
    host = host.split(/[/?#:]/, 1)[0];
  }
  host = host.replace(/^www\./, "").slice(0, 128);
  if (!host || host === selfHost || !HOSTNAME_RE.test(host)) return "";
  return host;
}

function cleanUtm(value) {
  const cleaned = cleanText(value, 64);
  return cleaned.replace(/[^A-Za-z0-9._:/ -]/g, "").trim();
}

export function isBotUserAgent(ua) {
  return typeof ua === "string" && BOT_UA_RE.test(ua);
}

export function isAllowedOrigin(request, url) {
  const origin = request.headers.get("origin");
  const fetchSite = request.headers.get("sec-fetch-site");
  if (!origin && !fetchSite) return false;
  if (origin && origin !== url.origin) return false;
  if (fetchSite && fetchSite !== "same-origin") return false;
  return true;
}

export function parseEvent(payload, { hostname = "", country = "" } = {}) {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) return null;

  const event = typeof payload.event === "string" ? payload.event.trim() : "";
  if (!ALLOWED_EVENTS.has(event)) return null;

  const path = cleanPath(payload.path);
  if (!path) return null;

  const normalizedHost = HOST_ALIASES.get(String(hostname).toLowerCase()) || "";
  const host = normalizedHost || String(hostname).toLowerCase().slice(0, 128);
  const target = cleanTarget(event, payload.target);
  const refHost = cleanRefHost(payload.ref_host, host);
  const utmSource = cleanUtm(payload.utm_source);
  const utmMedium = cleanUtm(payload.utm_medium);
  const utmCampaign = cleanUtm(payload.utm_campaign);
  const safeCountry = typeof country === "string" && COUNTRY_RE.test(country) ? country : "";
  const device = typeof payload.device === "string" && ALLOWED_DEVICES.has(payload.device) ? payload.device : "";

  return {
    prod: Boolean(normalizedHost),
    point: {
      indexes: [`${host}:${event}`.slice(0, 96)],
      blobs: [event, host, path, target, refHost, utmSource, utmMedium, utmCampaign, safeCountry, device],
      doubles: [1],
    },
  };
}

const NO_STORE = { "Cache-Control": "no-store" };

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname !== "/api/e") {
      return env.ASSETS.fetch(request);
    }

    if (request.method !== "POST") {
      return new Response(null, { status: 405, headers: { ...NO_STORE, Allow: "POST" } });
    }

    if (!isAllowedOrigin(request, url)) {
      return new Response(null, { status: 403, headers: NO_STORE });
    }

    if (isBotUserAgent(request.headers.get("user-agent") || "")) {
      return new Response(null, { status: 204, headers: NO_STORE });
    }

    const declaredLen = Number(request.headers.get("content-length") || "0");
    if (Number.isFinite(declaredLen) && declaredLen > MAX_BODY_BYTES) {
      return new Response(null, { status: 413, headers: NO_STORE });
    }

    let raw;
    try {
      raw = await request.text();
    } catch {
      return new Response(null, { status: 400, headers: NO_STORE });
    }
    if (raw.length > MAX_BODY_BYTES) {
      return new Response(null, { status: 413, headers: NO_STORE });
    }

    let payload;
    try {
      payload = JSON.parse(raw);
    } catch {
      return new Response(null, { status: 400, headers: NO_STORE });
    }

    const parsed = parseEvent(payload, {
      hostname: url.hostname,
      country: request.cf?.country || "",
    });
    if (!parsed) {
      return new Response(null, { status: 400, headers: NO_STORE });
    }

    if (parsed.prod && env.ANALYTICS) {
      try {
        env.ANALYTICS.writeDataPoint(parsed.point);
      } catch {
        // Never fail the beacon response if Analytics Engine is unavailable.
      }
    }

    return new Response(null, { status: 204, headers: NO_STORE });
  },
};
