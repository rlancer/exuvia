import { integrationApi, type ProjectIntegration } from "./api";

function isHttpUrl(url: string): boolean {
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" || parsed.protocol === "http:";
  } catch {
    return false;
  }
}

function openCenteredPopup(width = 620, height = 720): Window | null {
  const left = Math.max(0, Math.round(window.screenX + (window.outerWidth - width) / 2));
  const top = Math.max(0, Math.round(window.screenY + (window.outerHeight - height) / 2));
  return window.open("", "_blank", `popup=yes,width=${width},height=${height},left=${left},top=${top}`);
}

/**
 * Run an OAuth 2.0 integration connect flow in a pop-up window opened
 * synchronously on the user click (avoiding Safari/Firefox pop-up blockers).
 * Verifies same-origin, integration ID, and OAuth ``state`` before resolving.
 */
export async function runIntegrationConnect(
  integration: ProjectIntegration,
  onStatus?: (msg: string) => void,
): Promise<ProjectIntegration[]> {
  onStatus?.("Starting sign-in…");
  // Open synchronously while transient user activation is still live.
  const popup = openCenteredPopup();
  let started;
  try {
    started = await integrationApi.start(integration.id);
  } catch (e) {
    try {
      if (popup && !popup.closed) popup.close();
    } catch {
      // ignore close errors
    }
    throw e;
  }

  if (!started.url || !isHttpUrl(started.url)) {
    try {
      if (popup && !popup.closed) popup.close();
    } catch {
      // ignore close errors
    }
    throw new Error("Integration did not provide a valid authorization URL.");
  }

  if (!popup) {
    throw new Error("Pop-up was blocked by the browser. Allow pop-ups for this site and try again.");
  }

  popup.location.href = started.url;
  onStatus?.("Waiting for sign-in…");

  return await new Promise<ProjectIntegration[]>((resolve, reject) => {
    let done = false;
    const cleanup = () => {
      done = true;
      window.removeEventListener("message", onMessage);
      window.clearInterval(closedTimer);
      window.clearTimeout(timeout);
    };
    const finish = async (ok: boolean, err?: string) => {
      if (done) return;
      cleanup();
      try {
        if (!popup.closed) popup.close();
      } catch {
        // ignore cross-origin close errors
      }
      if (!ok) {
        reject(new Error(err || "Sign-in did not complete."));
        return;
      }
      try {
        resolve(await integrationApi.project());
      } catch (e) {
        reject(e);
      }
    };
    const onMessage = (ev: MessageEvent) => {
      if (ev.origin !== location.origin || !ev.data || typeof ev.data !== "object") return;
      const d = ev.data as Record<string, unknown>;
      if (d.type !== "exuvia-integration-callback" || d.integration !== integration.id) return;
      if (typeof d.state !== "string" || d.state !== started.state) return;
      void finish(Boolean(d.ok), typeof d.error === "string" ? d.error : undefined);
    };
    const closedTimer = window.setInterval(() => {
      if (popup.closed) void finish(false, "Sign-in window was closed before completing.");
    }, 400);
    const timeout = window.setTimeout(() => {
      void finish(false, "Timed out waiting for sign-in.");
    }, 5 * 60_000);
    window.addEventListener("message", onMessage);
  });
}
