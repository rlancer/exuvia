// The rules of the shared sign-in client (../README.md), apart from the pages
// so that ../../auth.test.mjs can run them.

export const ORIGIN = "https://auth.exuvia.run";
export const CLIENT_ID = `${ORIGIN}/oauth/client.json`;
export const REDIRECT_URI = `${ORIGIN}/oauth/callback`;
export const HUB_CALLBACK = "/api/me/mcp/oauth/callback";
export const LIFETIME = 10 * 60 * 1000;

const ALPACA = {
  issuer: "https://authx.alpaca.markets/v1",
  authorize: "https://authx.alpaca.markets/v1/oauth2/authorize",
};

export const PROVIDERS = new Map([
  ["alpaca-paper", { ...ALPACA, name: "Alpaca", account: "paper trading", resource: "https://paper-api.alpaca.markets/mcp" }],
  [
    "alpaca-live",
    { ...ALPACA, name: "Alpaca", account: "live trading", resource: "https://api.alpaca.markets/mcp", warning: "This is live trading, with real money." },
  ],
  [
    "kalshi",
    {
      issuer: "https://api.elections.kalshi.com",
      authorize: "https://kalshi.com/oauth/authorize",
      name: "Kalshi",
      account: "portfolio and price alerts",
      resource: "https://api.elections.kalshi.com/mcp",
      scope: "read::mcp_portfolio read::mcp_alerts write::mcp_alerts",
    },
  ],
]);

const STATE = /^[A-Za-z0-9_-]{32,256}$/;
const CHALLENGE = /^[A-Za-z0-9_-]{43}$/; // base64url of a SHA-256
const LOOPBACK = new Set(["localhost", "127.0.0.1", "[::1]"]);
const PREFIX = "signin:";

/** A problem to show the person as it is. */
export class SignInError extends Error {}

/** A parameter that is there exactly once, or null. */
function single(params, name) {
  const all = params.getAll(name);
  if (all.length > 1) throw new SignInError("This sign-in link is not valid.");
  return all.length ? all[0] : null;
}

/** The hub's origin as a URL. Only an origin: no path, query or user name. */
export function parseHub(value) {
  let url;
  try {
    url = new URL(value ?? "");
  } catch {
    throw new SignInError("This sign-in link does not name an exuvia address.");
  }
  // The origin as the browser writes it (ASCII host, no default port) must be
  // all there is, give or take the last slash.
  if (url.href !== `${url.origin}/`) throw new SignInError("This sign-in link does not name an exuvia address.");
  const local = LOOPBACK.has(url.hostname);
  if (url.protocol !== "https:" && !(url.protocol === "http:" && local)) {
    throw new SignInError("This exuvia is not on https://, which this sign-in needs (except on your own computer).");
  }
  return { origin: url.origin, host: url.host, local };
}

/** What a hub asked for, from the part of the address after the #. */
export function parseStart(hash) {
  const params = new URLSearchParams(hash.replace(/^#/, ""));
  const id = single(params, "provider");
  const provider = PROVIDERS.get(id);
  if (!provider) throw new SignInError("This sign-in link does not name a provider this page knows.");
  const state = single(params, "state") ?? "";
  const challenge = single(params, "code_challenge") ?? "";
  if (!STATE.test(state) || !CHALLENGE.test(challenge)) throw new SignInError("This sign-in link is not valid.");
  return { id, provider, state, challenge, hub: parseHub(single(params, "hub")) };
}

/** The provider's own sign-in page for it. */
export function authorizeUrl({ provider, state, challenge }) {
  const url = new URL(provider.authorize);
  url.search = new URLSearchParams({
    response_type: "code",
    client_id: CLIENT_ID,
    redirect_uri: REDIRECT_URI,
    state,
    code_challenge: challenge,
    code_challenge_method: "S256",
    resource: provider.resource,
    ...(provider.scope && { scope: provider.scope }),
  }).toString();
  return url.href;
}

/** Forget sign-ins that ran out, and entries that can't be read. */
function prune(storage, now) {
  const keys = Array.from({ length: storage.length }, (_, i) => storage.key(i)).filter((k) => k?.startsWith(PREFIX));
  for (const key of keys) {
    let at;
    try {
      at = JSON.parse(storage.getItem(key)).at;
    } catch {
      at = undefined;
    }
    if (typeof at !== "number" || at > now || now - at > LIFETIME) storage.removeItem(key);
  }
}

/** Keep that the person said yes to this hub, for the way back. */
export function remember(storage, { id, state, hub }, now = Date.now()) {
  prune(storage, now);
  storage.setItem(PREFIX + state, JSON.stringify({ provider: id, hub: hub.origin, at: now }));
}

/** Where the provider's answer goes: the hub's callback. Uses the sign-in up. */
export function handBack(storage, search, now = Date.now()) {
  prune(storage, now);
  const params = new URLSearchParams(search);
  const state = single(params, "state") ?? "";
  const kept = STATE.test(state) ? storage.getItem(PREFIX + state) : null;
  if (!kept) {
    throw new SignInError(
      "This sign-in was not started in this browser, or it ran out or was already used. Start it again from exuvia.",
    );
  }
  storage.removeItem(PREFIX + state);
  const { provider: id, hub } = JSON.parse(kept);
  const provider = PROVIDERS.get(id);
  if (!provider) throw new SignInError("This sign-in is for a provider this page no longer knows.");

  const code = single(params, "code");
  const error = single(params, "error");
  const iss = single(params, "iss");
  // A code always comes with its issuer; an error may come without.
  if (iss === null ? !error : iss !== provider.issuer) {
    throw new SignInError(`This answer did not come from ${provider.name}. Start the sign-in again from exuvia.`);
  }
  if (!code === !error) throw new SignInError(`${provider.name} sent no usable answer. Start the sign-in again from exuvia.`);

  const out = new URLSearchParams({ state });
  if (iss !== null) out.set("iss", iss);
  if (code) {
    out.set("code", code);
  } else {
    out.set("error", error.slice(0, 200));
    const why = single(params, "error_description");
    if (why) out.set("error_description", why.slice(0, 500));
  }
  return `${parseHub(hub).origin}${HUB_CALLBACK}?${out}`;
}
