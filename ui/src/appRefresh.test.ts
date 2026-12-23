import { describe, expect, it } from "vitest";
import {
  appUpdateMode,
  isAnonymousShareLink,
  pollIntervalMs,
  SHARE_LINK_LIVE_POLL_MS,
  SHARE_LINK_POLL_MS,
} from "./appRefresh";

describe("appRefresh", () => {
  it("uses conditional polling for anonymous share-link viewers", () => {
    expect(isAnonymousShareLink({ link: true, user: null })).toBe(true);
    expect(appUpdateMode({ link: true, user: null })).toBe("poll");
  });

  it("keeps SSE for signed-in users even when arriving via a share link", () => {
    const signedIn = { link: true, user: { id: "alice", uid: "u1", user: "Alice", email: null, method: "oidc", role: "member" as const } };
    expect(isAnonymousShareLink(signedIn)).toBe(false);
    expect(appUpdateMode(signedIn)).toBe("sse");
  });

  it("keeps SSE for local serve (no access object) and normal signed-in sessions", () => {
    expect(appUpdateMode(null)).toBe("sse");
    expect(appUpdateMode(undefined)).toBe("sse");
    expect(appUpdateMode({ link: false, user: null })).toBe("sse");
  });

  it("uses conditional polling for app-scoped readers", () => {
    const appReader = {
      link: false,
      role: "app_reader" as const,
      user: { id: "bob", uid: "u2", user: "Bob", email: null, method: "oidc", role: "member" as const },
    };
    expect(appUpdateMode(appReader)).toBe("poll");
  });

  it("polls faster while live nodes are refreshing and backs off once settled", () => {
    expect(pollIntervalMs(0)).toBe(SHARE_LINK_POLL_MS);
    expect(pollIntervalMs(1)).toBe(SHARE_LINK_LIVE_POLL_MS);
    expect(pollIntervalMs(3)).toBe(SHARE_LINK_LIVE_POLL_MS);
    expect(SHARE_LINK_LIVE_POLL_MS).toBeLessThan(SHARE_LINK_POLL_MS);
  });
});
