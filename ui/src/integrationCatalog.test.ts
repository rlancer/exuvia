import { describe, expect, it } from "vitest";
import type { AdminIntegration, IntegrationPlugin } from "./api";
import { agentSetupPrompt, available, callbackUrl, copyOf, hostsOf, idProblem, linked, setupOf, sourceOf, variablesOf } from "./integrationCatalog";

const plugin = (over: Partial<IntegrationPlugin> = {}): IntegrationPlugin => ({
  schema_version: 1,
  id: "acme",
  name: "Acme",
  description: "Prices and orders",
  mode: "oauth",
  env_var: "ACME_TOKEN",
  config: {},
  supports_dcr: false,
  needs_client_id: true,
  callback_url: "https://hub.example.com/api/integrations/acme/callback",
  ...over,
});
const installed = (...ids: string[]) => ids.map((id) => ({ id }) as AdminIntegration);

describe("the integration catalog", () => {
  it("says what a plugin needs first", () => {
    expect(setupOf(plugin())).toBe("client");
    expect(setupOf(plugin({ supports_dcr: true }))).toBe("automatic");
    // The hub registers only when the manifest names no client.
    expect(setupOf(plugin({ supports_dcr: true, config: { client_id: "abc" } }))).toBe("ready");
  });

  it("gives the callback URL at the hub's public address", () => {
    const like = "https://hub.example.com/team/api/integrations/acme/callback";
    expect(callbackUrl("acme-2", "http://10.0.0.4:8000", like)).toBe("https://hub.example.com/team/api/integrations/acme-2/callback");
    expect(callbackUrl("acme", "http://localhost:8000")).toBe("http://localhost:8000/api/integrations/acme/callback");
    // An answer without an address is a path alone.
    expect(callbackUrl("acme", "http://localhost:8000", "/api/integrations/x/callback")).toBe("http://localhost:8000/api/integrations/acme/callback");
  });

  it("refuses an ID the hub would", () => {
    expect(idProblem("acme-2", ["acme"])).toBeUndefined();
    expect(idProblem("", [])).toMatch(/Enter/);
    for (const bad of ["-acme", "Acme", "ac me", "a".repeat(49)]) expect(idProblem(bad, []), bad).toMatch(/lowercase/);
    expect(idProblem("acme", ["acme"])).toMatch(/already installed/);
  });

  it("finds a free ID for a copy", () => {
    expect(copyOf("acme", ["acme"])).toEqual({ id: "acme-2", n: 2 });
    expect(copyOf("acme", ["acme", "acme-2"])).toEqual({ id: "acme-3", n: 3 });
    const long = copyOf("a".repeat(48), []).id;
    expect(idProblem(long, [])).toBeUndefined();
  });

  it("lists what is not installed, by every word typed", () => {
    const list = [plugin(), plugin({ id: "globex", name: "Globex", description: "Orders", env_var: "GLOBEX_KEY" })];
    expect(available(list, installed("acme")).map((p) => p.id)).toEqual(["globex"]);
    expect(available(list, []).map((p) => p.id)).toEqual(["acme", "globex"]);
    expect(available(list, [], " orders PRICES ").map((p) => p.id)).toEqual(["acme"]);
    expect(available(list, [], "globex_key").map((p) => p.id)).toEqual(["globex"]);
  });

  it("names the variables, the hosts and the source", () => {
    expect(variablesOf(plugin({ config: { env: { ACME_API: "https://api.acme.example" } } }))).toEqual([
      { name: "ACME_TOKEN" },
      { name: "ACME_API", value: "https://api.acme.example" },
    ]);
    expect(hostsOf({ authorize_url: "https://a.example/x", token_url: "https://a.example/y" })).toEqual(["a.example"]);
    expect(hostsOf({ authorize_url: "https://a.example/x", token_url: "https://b.example/y" })).toEqual(["a.example", "b.example"]);
    expect(hostsOf({ authorize_url: "nonsense" })).toEqual([]);
    expect(sourceOf("package:acme-exuvia")).toBe("Python package acme-exuvia");
    expect(sourceOf("https://example.com/plugin.json")).toBe("https://example.com/plugin.json");
  });

  it("links the addresses in a text, and no other scheme", () => {
    expect(linked("Register at https://app.example.com/new?a=1. Then (see https://docs.example.com) javascript:alert(1)")).toEqual([
      { text: "Register at " },
      { text: "https://app.example.com/new?a=1", href: "https://app.example.com/new?a=1" },
      { text: ". Then (see " },
      { text: "https://docs.example.com", href: "https://docs.example.com" },
      { text: ") javascript:alert(1)" },
    ]);
  });

  it("builds a browser-automation setup prompt from a plugin's template or setup notes", () => {
    const custom = agentSetupPrompt({
      name: "Acme {scopes}",
      callbackUrl: "https://hub.example.com/team/api/integrations/acme/callback",
      scopes: "read:all",
      config: { agent_setup: "Register {name} with {callback_url} at {hub_url} for {scopes}." },
    });
    expect(custom).toBe(
      "Register Acme {scopes} with https://hub.example.com/team/api/integrations/acme/callback at https://hub.example.com/team for read:all.",
    );

    const fromNotes = agentSetupPrompt({
      name: "Globex",
      callbackUrl: "https://hub.example.com/api/integrations/globex/callback",
      scopes: "orders:read",
      config: {
        authorize_url: "https://login.globex.example/oauth/authorize",
        setup_notes: "Create an app at https://dev.globex.example/apps first.",
      },
    });
    expect(fromNotes).toContain("Use browser automation");
    expect(fromNotes).toContain("https://dev.globex.example/apps");
    expect(fromNotes).toContain("https://hub.example.com/api/integrations/globex/callback");
    expect(fromNotes).toContain("orders:read");
    expect(fromNotes).toContain("https://hub.example.com/admin?section=integrations");

    const bare = agentSetupPrompt({
      name: "Bare",
      callbackUrl: "https://hub.example.com/api/integrations/bare/callback",
      config: { authorize_url: "https://auth.bare.example/authorize" },
    });
    expect(bare).toContain("https://auth.bare.example");
    expect(bare).toContain("https://hub.example.com/api/integrations/bare/callback");
  });
});
