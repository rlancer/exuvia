import { afterEach, describe, expect, it } from "vitest";
import { integrationApi, type ProjectIntegration } from "./api";
import { runIntegrationConnect } from "./integrationRunner";

const origStart = integrationApi.start;
const origProject = integrationApi.project;

const SAMPLE: ProjectIntegration = {
  id: "acme",
  name: "Acme",
  description: "",
  mode: "oauth",
  env_var: "ACME_TOKEN",
  callback_url: "https://hub.example/api/integrations/acme/callback",
  connected: false,
  account: null,
  connected_at: null,
  connected_by: null,
  expires_at: null,
  expired: false,
  needs_reconnect: false,
  has_refresh_token: false,
  refresh_error: null,
  refresh_failed_at: null,
};

afterEach(() => {
  integrationApi.start = origStart;
  integrationApi.project = origProject;
  delete (globalThis as Record<string, unknown>).window;
  delete (globalThis as Record<string, unknown>).location;
});

function makeWindow() {
  const listeners = new Map<string, Set<(ev: MessageEvent) => void>>();
  const popup = {
    closed: false,
    location: { href: "" },
    close() {
      this.closed = true;
    },
  };
  let openedCount = 0;
  const loc = { origin: "https://hub.example" };
  const win = {
    screenX: 0,
    screenY: 0,
    outerWidth: 1200,
    outerHeight: 900,
    location: loc,
    open() {
      openedCount += 1;
      return popup;
    },
    setInterval,
    clearInterval,
    setTimeout,
    clearTimeout,
    addEventListener(type: string, fn: (ev: MessageEvent) => void) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type)!.add(fn);
    },
    removeEventListener(type: string, fn: (ev: MessageEvent) => void) {
      listeners.get(type)?.delete(fn);
    },
    emitMessage(origin: string, data: unknown) {
      for (const fn of [...(listeners.get("message") ?? [])]) {
        fn({ origin, data } as MessageEvent);
      }
    },
  };
  (globalThis as Record<string, unknown>).window = win;
  (globalThis as Record<string, unknown>).location = loc;
  return { win, popup, getOpenedCount: () => openedCount };
}

describe("runIntegrationConnect", () => {
  it("opens popup synchronously and ignores mismatched OAuth state messages", async () => {
    const { win, popup, getOpenedCount } = makeWindow();
    let resolveStart!: (v: Awaited<ReturnType<typeof integrationApi.start>>) => void;
    integrationApi.start = () =>
      new Promise((res) => {
        resolveStart = res;
      });
    const updated: ProjectIntegration[] = [{ ...SAMPLE, connected: true, account: "alice@acme.test" }];
    integrationApi.project = async () => updated;

    const p = runIntegrationConnect(SAMPLE);
    // Popup is opened immediately inside the click gesture before the start fetch resolves.
    expect(getOpenedCount()).toBe(1);

    resolveStart({
      mode: "oauth",
      url: "https://idp.example/authorize?state=good-state",
      state: "good-state",
      callback_url: "https://hub.example/api/integrations/acme/callback",
    });
    await Promise.resolve();
    await Promise.resolve();
    expect(popup.location.href).toBe("https://idp.example/authorize?state=good-state");

    // Wrong origin and wrong state are both ignored.
    win.emitMessage("https://evil.example", { type: "exuvia-integration-callback", integration: "acme", state: "good-state", ok: true });
    win.emitMessage("https://hub.example", { type: "exuvia-integration-callback", integration: "acme", state: "wrong-state", ok: true });
    win.emitMessage("https://hub.example", { type: "exuvia-integration-callback", integration: "acme", state: "good-state", ok: true });

    await expect(p).resolves.toEqual(updated);
    expect(popup.closed).toBe(true);
  });

  it("rejects non-http(s) authorize URLs and closes popup", async () => {
    const { popup } = makeWindow();
    integrationApi.start = async () => ({
      mode: "oauth",
      url: "javascript:alert(1)",
      state: "s1",
      callback_url: "https://hub.example/api/integrations/acme/callback",
    });

    await expect(runIntegrationConnect(SAMPLE)).rejects.toThrow("valid authorization URL");
    expect(popup.closed).toBe(true);
  });
});
