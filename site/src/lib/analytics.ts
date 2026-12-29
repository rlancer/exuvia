// First-party, cookieless analytics client for exuvia.run.
//
// Sends small JSON beacons to `/api/e` on the same origin (handled by
// site/worker.js and stored in Cloudflare Workers Analytics Engine). Uses no
// cookies, no browser storage, no visitor identifiers, and never sends query
// parameters on outbound URLs or anything typed into forms.

export type AnalyticsEvent = "pageview" | "copy" | "demo" | "video" | "outbound";

interface BeaconPayload {
  event: AnalyticsEvent;
  path: string;
  target?: string;
  ref_host?: string;
  utm_source?: string;
  utm_medium?: string;
  utm_campaign?: string;
  device: "mobile" | "tablet" | "desktop";
}

function deviceClass(): "mobile" | "tablet" | "desktop" {
  const w = window.innerWidth || 0;
  if (w > 0 && w < 768) return "mobile";
  if (w >= 768 && w < 1024) return "tablet";
  return "desktop";
}

function externalRefHost(): string {
  if (!document.referrer) return "";
  try {
    const ref = new URL(document.referrer);
    const host = ref.hostname.toLowerCase().replace(/^www\./, "");
    const self = location.hostname.toLowerCase().replace(/^www\./, "");
    return host && host !== self ? host : "";
  } catch {
    return "";
  }
}

function campaignParams(): Pick<BeaconPayload, "utm_source" | "utm_medium" | "utm_campaign"> {
  if (!location.search) return {};
  const params = new URLSearchParams(location.search);
  const out: Pick<BeaconPayload, "utm_source" | "utm_medium" | "utm_campaign"> = {};
  const source = params.get("utm_source")?.trim();
  const medium = params.get("utm_medium")?.trim();
  const campaign = params.get("utm_campaign")?.trim();
  if (source) out.utm_source = source.slice(0, 64);
  if (medium) out.utm_medium = medium.slice(0, 64);
  if (campaign) out.utm_campaign = campaign.slice(0, 64);
  return out;
}

function send(payload: BeaconPayload): void {
  if (location.protocol !== "https:" && location.protocol !== "http:") return;
  const body = JSON.stringify(payload);
  try {
    if (navigator.sendBeacon) {
      const ok = navigator.sendBeacon("/api/e", new Blob([body], { type: "application/json" }));
      if (ok) return;
    }
  } catch {
    // Fall back to keepalive fetch below.
  }
  try {
    fetch("/api/e", {
      method: "POST",
      body,
      headers: { "Content-Type": "application/json" },
      keepalive: true,
      credentials: "omit",
    }).catch(() => {});
  } catch {
    // Analytics must never interrupt page interactions.
  }
}

export function track(event: AnalyticsEvent, target = ""): void {
  const payload: BeaconPayload = {
    event,
    path: location.pathname || "/",
    device: deviceClass(),
  };
  if (target) payload.target = target.slice(0, 256);
  if (event === "pageview") {
    const ref = externalRefHost();
    if (ref) payload.ref_host = ref;
    Object.assign(payload, campaignParams());
  }
  send(payload);
}

export function copyTarget(text: string): string {
  return (
    text
      .split(/\r?\n/)
      .map((line) => line.trim())
      .find(Boolean)
      ?.slice(0, 120) ?? ""
  );
}

let initialized = false;

export function initAnalytics(): void {
  if (initialized) return;
  initialized = true;

  const firePageview = () => track("pageview");
  if ((document.visibilityState as string) === "prerender") {
    document.addEventListener("visibilitychange", firePageview, { once: true });
  } else {
    firePageview();
  }

  const onLink = (event: MouseEvent) => {
    if (event.type === "click" && event.button !== 0) return;
    if (event.type === "auxclick" && event.button !== 1) return;
    const link = (event.target as HTMLElement | null)?.closest<HTMLAnchorElement>("a[href]");
    if (!link || link.classList.contains("video-poster")) return;

    let dest: URL;
    try {
      dest = new URL(link.href, location.href);
    } catch {
      return;
    }
    if (dest.protocol !== "http:" && dest.protocol !== "https:") return;

    const selfHost = location.hostname.toLowerCase().replace(/^www\./, "");
    const destHost = dest.hostname.toLowerCase().replace(/^www\./, "");

    if (destHost === selfHost && dest.pathname.startsWith("/demos/")) {
      const slug = dest.pathname.slice("/demos/".length).replace(/\/+$/, "");
      if (slug) track("demo", slug);
      return;
    }

    if (destHost === "slop.exuvia.run" && selfHost !== "slop.exuvia.run") {
      const sub = dest.pathname.replace(/^\/+|\/+$/g, "");
      track("demo", sub ? `slopdex/${sub}` : "slopdex");
      return;
    }

    if (destHost !== selfHost) {
      const path = dest.pathname === "/" ? "" : dest.pathname;
      track("outbound", `${destHost}${path}`);
    }
  };

  document.addEventListener("click", onLink);
  document.addEventListener("auxclick", onLink);
}
