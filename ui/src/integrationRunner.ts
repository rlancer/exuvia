import { HUB_PROJECT, integrationApi, type ProjectIntegration } from "./api";

export const CUSTOM_SCRIPT_EXAMPLE = `// Triggered when a project editor clicks Connect.
// \`exuvia\` provides: openPopup(url), awaitCallback(), saveToken(token, opts),
// status(msg), callbackUrl, state, project, and integration.
const loginUrl =
  "https://provider.example.com/connect" +
  "?redirect_uri=" + encodeURIComponent(exuvia.callbackUrl) +
  "&state=" + encodeURIComponent(exuvia.state);

exuvia.status("Waiting for sign-in…");
exuvia.openPopup(loginUrl);

const cb = await exuvia.awaitCallback();
const token = cb.query.token || cb.hash.access_token;
if (!token) throw new Error(cb.query.error || "No token returned by provider.");

await exuvia.saveToken(token, {
  account: cb.query.account || cb.query.email || undefined,
});
`;

interface CallbackResult {
  query: Record<string, string>;
  hash: Record<string, string>;
  raw: Record<string, unknown>;
  origin: string;
}

const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor as new (
  ...args: string[]
) => (...params: unknown[]) => Promise<unknown>;

function openCenteredPopup(url: string, width = 620, height = 720): Window {
  const left = Math.max(0, Math.round(window.screenX + (window.outerWidth - width) / 2));
  const top = Math.max(0, Math.round(window.screenY + (window.outerHeight - height) / 2));
  const win = window.open(url, "exuvia-integration", `popup=yes,width=${width},height=${height},left=${left},top=${top}`);
  if (!win) {
    throw new Error("Pop-up was blocked by the browser. Allow pop-ups for this site and try again.");
  }
  return win;
}

/**
 * Run an integration's connect flow (built-in OAuth 2.0 popup or admin-defined
 * custom JS). Returns the refreshed project integration list once saved.
 */
export async function runIntegrationConnect(
  integration: ProjectIntegration,
  onStatus?: (msg: string) => void,
): Promise<ProjectIntegration[]> {
  onStatus?.("Starting sign-in…");
  const started = await integrationApi.start(integration.id);

  if (started.mode === "oauth") {
    if (!started.url) throw new Error("Integration did not provide an authorization URL.");
    const popup = openCenteredPopup(started.url);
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

  // Custom admin JS flow
  const script = started.script ?? integration.script ?? "";
  if (!script.trim()) throw new Error("This custom integration has no script configured.");

  let latestList: ProjectIntegration[] | null = null;
  const popupRef: { current: Window | null } = { current: null };

  const sdk = {
    integration: { id: integration.id, name: integration.name, env_var: integration.env_var },
    project: HUB_PROJECT ?? "",
    state: started.state,
    callbackUrl: started.callback_url,
    status: (msg: string) => onStatus?.(String(msg)),
    openPopup: (url: string, opts?: { width?: number; height?: number }) => {
      popupRef.current = openCenteredPopup(String(url), opts?.width, opts?.height);
      return popupRef.current;
    },
    awaitCallback: (opts?: { timeoutMs?: number; accept?: (data: unknown, origin: string) => boolean }) =>
      new Promise<CallbackResult>((resolve, reject) => {
        const timeoutMs = opts?.timeoutMs ?? 5 * 60_000;
        let settled = false;
        const cleanup = () => {
          settled = true;
          window.removeEventListener("message", onMessage);
          window.clearInterval(closedTimer);
          window.clearTimeout(timer);
        };
        const onMessage = (ev: MessageEvent) => {
          if (opts?.accept) {
            if (!opts.accept(ev.data, ev.origin)) return;
            cleanup();
            const raw = ev.data && typeof ev.data === "object" ? (ev.data as Record<string, unknown>) : { value: ev.data };
            resolve({ query: {}, hash: {}, raw, origin: ev.origin });
            return;
          }
          if (ev.origin !== location.origin || !ev.data || typeof ev.data !== "object") return;
          const d = ev.data as Record<string, unknown>;
          if (d.type !== "exuvia-integration-callback" || d.integration !== integration.id) return;
          if (d.state && d.state !== started.state) return;
          cleanup();
          resolve({
            query: (d.query && typeof d.query === "object" ? d.query : {}) as Record<string, string>,
            hash: (d.hash && typeof d.hash === "object" ? d.hash : {}) as Record<string, string>,
            raw: d,
            origin: ev.origin,
          });
        };
        const closedTimer = window.setInterval(() => {
          if (popupRef.current && popupRef.current.closed && !settled) {
            cleanup();
            reject(new Error("Sign-in window was closed before completing."));
          }
        }, 400);
        const timer = window.setTimeout(() => {
          if (!settled) {
            cleanup();
            reject(new Error("Timed out waiting for sign-in callback."));
          }
        }, timeoutMs);
        window.addEventListener("message", onMessage);
      }),
    saveToken: async (
      token: string,
      opts?: {
        refreshToken?: string;
        expiresIn?: number;
        expiresAt?: number;
        account?: string;
        extraEnv?: Record<string, string>;
      },
    ) => {
      onStatus?.("Saving token…");
      latestList = await integrationApi.saveToken(integration.id, {
        access_token: String(token),
        refresh_token: opts?.refreshToken,
        expires_in: opts?.expiresIn,
        expires_at: opts?.expiresAt,
        account: opts?.account,
        extra_env: opts?.extraEnv,
      });
    },
  };

  try {
    const fn = new AsyncFunction("exuvia", script);
    await fn(sdk);
  } finally {
    try {
      if (popupRef.current && !popupRef.current.closed) popupRef.current.close();
    } catch {
      // ignore cross-origin close errors
    }
  }

  return latestList ?? (await integrationApi.project());
}
