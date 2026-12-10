import { APP_HOST } from "./appHost";
import type { Me } from "./api";

/*
 * Signing out, where exuvia signs people in itself (EXUVIA_AUTH=oidc,
 * exuvia/oidc.py). Behind a sign-in proxy (headers) the proxy owns the
 * sign-in, and with a token there is no one to sign out, so the account menu
 * offers it only here.
 */

/** Whether the account menu offers Sign out: someone signed in through the server's own OIDC sign-in. */
export function canSignOut(me: Pick<Me, "auth" | "user"> | null | undefined): boolean {
  return me?.auth === "oidc" && me.user?.method === "oidc";
}

/**
 * Where signing out goes: a POST to the server's `/auth/logout`, which ends
 * the session and sends the browser on to the sign-in provider. An app's own
 * host has no sign-out of its own, so it opens the hub's, which asks first
 * and signs the app out with it.
 */
export function signOutTarget(appHub: string | null = APP_HOST?.hub ?? null): { method: "post" | "get"; url: string } {
  return appHub ? { method: "get", url: `${appHub}/auth/logout` } : { method: "post", url: "/auth/logout" };
}

/** Sign out: a form, so the browser follows the server's redirects (to the provider and back to "Signed out"). */
export function signOut(): void {
  const target = signOutTarget();
  if (target.method === "get") {
    location.assign(target.url);
    return;
  }
  const form = document.createElement("form");
  form.method = "post";
  form.action = target.url;
  document.body.append(form);
  form.submit();
}
