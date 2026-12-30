// The shared sign-in client's rules (auth/README.md).
import { describe, expect, test } from "bun:test";
import { readFile } from "node:fs/promises";
import {
  CLIENT_ID, HUB_CALLBACK, LIFETIME, ORIGIN, PROVIDERS, REDIRECT_URI, SignInError,
  authorizeUrl, handBack, parseHub, parseStart, remember,
} from "./auth/public/signin.js";

const STATE = "s".repeat(43);
const CHALLENGE = "c".repeat(43);
const ISS = "https://authx.alpaca.markets/v1";
const HUB = "https://hub.example.com";

class Storage {
  map = new Map();
  get length() { return this.map.size; }
  key(i) { return [...this.map.keys()][i] ?? null; }
  getItem(k) { return this.map.get(k) ?? null; }
  setItem(k, v) { this.map.set(k, String(v)); }
  removeItem(k) { this.map.delete(k); }
}

const link = (over = {}) =>
  "#" + new URLSearchParams({ provider: "alpaca-paper", hub: HUB, state: STATE, code_challenge: CHALLENGE, ...over });
const answer = (over = {}) => "?" + new URLSearchParams({ code: "abc", state: STATE, iss: ISS, ...over });
function confirmed(over, now) {
  const storage = new Storage();
  remember(storage, parseStart(link(over)), now);
  return storage;
}

describe("the hub's address", () => {
  test.each([
    ["https://hub.example.com", "https://hub.example.com"],
    ["https://hub.example.com:8443/", "https://hub.example.com:8443"],
    ["http://localhost:8000", "http://localhost:8000"],
    ["http://127.0.0.1:8000", "http://127.0.0.1:8000"],
    ["http://[::1]:8000", "http://[::1]:8000"],
  ])("%s is taken", (value, origin) => expect(parseHub(value).origin).toBe(origin));

  test.each([
    null, "", "hub.example.com", "http://hub.example.com", "http://192.168.1.4:8000", "http://localhost.example.com",
    "https://hub.example.com/path", "https://hub.example.com/?q=1", "https://hub.example.com/#x",
    "https://exuvia.run@evil.example", "javascript:alert(1)", "data:text/html,x", "file:///etc/passwd", "ftp://localhost",
    "blob:https://hub.example.com/x",
  ])("%s is refused", (value) => expect(() => parseHub(value)).toThrow(SignInError));

  test("a look-alike name is shown as it is on the wire", () => {
    expect(parseHub("https://еxuvia.run").host).toStartWith("xn--");
  });
});

describe("the start link", () => {
  test("goes to the provider's own page, with this client", () => {
    const url = new URL(authorizeUrl(parseStart(link())));
    expect(url.origin + url.pathname).toBe("https://authx.alpaca.markets/v1/oauth2/authorize");
    expect(Object.fromEntries(url.searchParams)).toEqual({
      response_type: "code", client_id: CLIENT_ID, redirect_uri: REDIRECT_URI, state: STATE,
      code_challenge: CHALLENGE, code_challenge_method: "S256", resource: "https://paper-api.alpaca.markets/mcp",
    });
  });

  test("asks Kalshi for the tools' scopes, on Kalshi's own page", () => {
    const url = new URL(authorizeUrl(parseStart(link({ provider: "kalshi", hub: "http://localhost:7420" }))));
    expect(url.origin + url.pathname).toBe("https://kalshi.com/oauth/authorize");
    expect(url.searchParams.get("resource")).toBe("https://api.elections.kalshi.com/mcp");
    expect(url.searchParams.get("scope")).toBe("read::mcp_portfolio read::mcp_alerts write::mcp_alerts");
  });

  test.each([
    { provider: "other" }, { provider: "constructor" }, { state: "short" }, { state: STATE + "&" },
    { code_challenge: "" }, { code_challenge: "x" }, { hub: "http://hub.example.com" },
  ])("%j is refused", (over) => expect(() => parseStart(link(over))).toThrow(SignInError));

  test("a parameter given twice is refused", () => {
    expect(() => parseStart(`${link()}&hub=https://evil.example`)).toThrow(SignInError);
  });
});

describe("the way back", () => {
  test("a code goes to the hub that was confirmed, once", () => {
    const storage = confirmed();
    const url = new URL(handBack(storage, answer()));
    expect(url.origin + url.pathname).toBe(HUB + HUB_CALLBACK);
    expect(Object.fromEntries(url.searchParams)).toEqual({ code: "abc", state: STATE, iss: ISS });
    expect(() => handBack(storage, answer())).toThrow(SignInError);
  });

  test("nothing goes anywhere without a confirmation in this browser", () => {
    expect(() => handBack(new Storage(), answer())).toThrow(SignInError);
    expect(() => handBack(confirmed(), answer({ state: "t".repeat(43) }))).toThrow(SignInError);
  });

  test("an address in the answer changes nothing", () => {
    expect(new URL(handBack(confirmed(), answer({ hub: "https://evil.example" }))).origin).toBe(HUB);
  });

  test("a confirmation runs out, and is then forgotten", () => {
    const now = 1_000_000_000;
    expect(handBack(confirmed({}, now), answer(), now + LIFETIME)).toStartWith(HUB);
    const storage = confirmed({}, now);
    expect(() => handBack(storage, answer(), now + LIFETIME + 1)).toThrow(SignInError);
    expect(storage.length).toBe(0);
  });

  test("a code needs the provider's issuer", () => {
    expect(() => handBack(confirmed(), answer({ iss: "https://evil.example" }))).toThrow(SignInError);
    expect(() => handBack(confirmed(), `?code=abc&state=${STATE}`)).toThrow(SignInError);
  });

  test("a refusal reaches the hub, with or without an issuer", () => {
    const said = `?error=access_denied&error_description=No&state=${STATE}`;
    const url = new URL(handBack(confirmed(), said));
    expect(Object.fromEntries(url.searchParams)).toEqual({ error: "access_denied", error_description: "No", state: STATE });
    expect(() => handBack(confirmed(), `${said}&iss=https://evil.example`)).toThrow(SignInError);
  });

  test("an answer with both a code and an error, neither, or two codes is refused", () => {
    expect(() => handBack(confirmed(), answer({ error: "x" }))).toThrow(SignInError);
    expect(() => handBack(confirmed(), `?state=${STATE}&iss=${ISS}`)).toThrow(SignInError);
    expect(() => handBack(confirmed(), `${answer()}&code=other`)).toThrow(SignInError);
  });
});

describe("the files", () => {
  const read = (name) => readFile(new URL(`./auth/public/${name}`, import.meta.url), "utf8");

  test("the client document is the client the pages use", async () => {
    const doc = JSON.parse(await read("oauth/client.json"));
    expect(doc.client_id).toBe(CLIENT_ID);
    expect(doc.redirect_uris).toEqual([REDIRECT_URI]);
    expect(doc.token_endpoint_auth_method).toBe("none");
    expect(CLIENT_ID).toStartWith(`${ORIGIN}/`);
  });

  test("every provider is on https, with its issuer", () => {
    for (const p of PROVIDERS.values()) {
      for (const u of [p.issuer, p.authorize, p.resource]) expect(u).toStartWith("https://");
    }
  });

  test("the pages keep to their policy: no inline code, nothing from elsewhere", async () => {
    for (const name of ["index.html", "start.html", "oauth/callback.html"]) {
      const page = await read(name);
      expect(page).not.toMatch(/<script(?![^>]*src="\/)/);
      expect(page).not.toMatch(/<style|\sstyle=|\son\w+=/);
      expect(page).not.toMatch(/(?:src|<link[^>]*href)="(?!\/)/);
    }
    expect(await read("_headers")).toContain("frame-ancestors 'none'");
  });
});
