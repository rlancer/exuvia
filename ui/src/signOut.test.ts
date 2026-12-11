import { describe, expect, it } from "vitest";
import { canSignOut, signOutTarget } from "./signOut";

const user = (method: string) => ({ id: "jdoe", user: "jdoe", email: null, method, uid: "u1", role: "member" as const });

describe("sign out", () => {
  it("is offered to someone exuvia signed in itself", () => {
    expect(canSignOut({ auth: "oidc", user: user("oidc") })).toBe(true);
  });

  it("is not offered behind a sign-in proxy, to an agent token, or to nobody", () => {
    expect(canSignOut({ auth: "headers", user: user("headers") })).toBe(false);
    expect(canSignOut({ auth: "oidc", user: user("token") })).toBe(false);
    expect(canSignOut({ auth: "oidc", user: null })).toBe(false);
    expect(canSignOut({ auth: "token", user: null })).toBe(false);
    expect(canSignOut(null)).toBe(false);
  });

  it("posts to the server's sign-out, or opens the hub's from an app's own host", () => {
    expect(signOutTarget(null)).toEqual({ method: "post", url: "/auth/logout" });
    expect(signOutTarget("https://exuvia.example.com")).toEqual({ method: "get", url: "https://exuvia.example.com/auth/logout" });
  });
});
