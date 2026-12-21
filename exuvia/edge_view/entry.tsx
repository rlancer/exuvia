/**
 * Standalone entry point for a statically published Exuvia view (#638, #639).
 *
 * The bundler (`build.mjs`) wires virtual modules:
 * - `exuvia`              -> `./sdk.ts`
 * - `__exuvia_view__`     -> the unmodified view's entry file (e.g. `App.tsx`)
 * - `__exuvia_arrow__`    -> `./arrow_decoder.ts` or empty stub (tree-shaken)
 * - `__exuvia_query__`    -> dynamic query adapter or empty stub (tree-shaken)
 */
import React, { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { internal, useDark, useParams, type EdgeManifest } from "./sdk";
// @ts-expect-error virtual module resolved by build.mjs
import ViewEntry from "__exuvia_view__";
// @ts-expect-error virtual module resolved by build.mjs
import { decodeArrow } from "__exuvia_arrow__";
// @ts-expect-error virtual module resolved by build.mjs
import { createDynamicQuery } from "__exuvia_query__";

class Boundary extends React.Component<{ children: React.ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) {
    return { error };
  }
  render() {
    if (this.state.error) {
      return (
        <div className="exv-error">
          <b>This view encountered an error.</b>
          <pre>{this.state.error.message}</pre>
        </div>
      );
    }
    return this.props.children;
  }
}

function EdgeChrome({ manifest }: { manifest: EdgeManifest }) {
  const dark = useDark();
  const [params, setParams, specs] = useParams();
  const [open, setOpen] = useState(false);
  const paramKeys = Object.keys(manifest.paramSets);
  const multiParams = paramKeys.length > 1 && specs.length > 0;

  const toggleTheme = () => {
    const next = !dark;
    internal.setTheme(next);
    try {
      localStorage.setItem("exuvia-theme", next ? "dark" : "light");
    } catch {
      // storage blocked
    }
  };

  if (manifest.chrome === "none") return null;

  return (
    <div className="exv-edge-chrome" data-exuvia-chrome>
      {multiParams && open && (
        <div className="exv-edge-panel" role="dialog" aria-label="Parameters">
          <div className="exv-edge-panel-head">
            <span>Parameters</span>
            <button type="button" className="exv-edge-close" onClick={() => setOpen(false)} aria-label="Close">
              ×
            </button>
          </div>
          <label className="exv-edge-field">
            <span>Preset</span>
            <select
              value={
                paramKeys.find((k) => {
                  const ps = manifest.paramSets[k];
                  return Object.keys(ps.params).every(
                    (p) => JSON.stringify(ps.params[p] ?? null) === JSON.stringify(params[p] ?? null),
                  );
                }) ?? manifest.defaultKey
              }
              onChange={(e) => {
                const ps = manifest.paramSets[e.target.value];
                if (ps) void setParams(ps.params);
              }}
            >
              {paramKeys.map((k) => {
                const ps = manifest.paramSets[k];
                const label = Object.entries(ps.params)
                  .map(([p, v]) => `${p}=${v}`)
                  .join(", ") || "Default";
                return (
                  <option key={k} value={k}>
                    {label}
                  </option>
                );
              })}
            </select>
          </label>
        </div>
      )}
      <div className="exv-edge-bar">
        {multiParams && (
          <button
            type="button"
            className="exv-edge-btn"
            onClick={() => setOpen((o) => !o)}
            title="Switch exported parameter sets"
            aria-label="Parameters"
          >
            Params
          </button>
        )}
        <button
          type="button"
          className="exv-edge-btn"
          onClick={toggleTheme}
          title={dark ? "Switch to light theme" : "Switch to dark theme"}
          aria-label={dark ? "Light theme" : "Dark theme"}
        >
          {dark ? "☀" : "☾"}
        </button>
      </div>
    </div>
  );
}

function EdgeShell({ manifest }: { manifest: EdgeManifest }) {
  useEffect(() => {
    const mq = window.matchMedia?.("(prefers-color-scheme: dark)");
    if (!mq) return;
    const onChange = (e: MediaQueryListEvent) => {
      try {
        if (localStorage.getItem("exuvia-theme")) return;
      } catch {
        // ignore
      }
      internal.setTheme(e.matches);
    };
    mq.addEventListener?.("change", onChange);
    return () => mq.removeEventListener?.("change", onChange);
  }, []);

  const ViewComponent = ViewEntry as React.ComponentType;
  return (
    <Boundary>
      <ViewComponent />
      <EdgeChrome manifest={manifest} />
    </Boundary>
  );
}

async function loadManifest(): Promise<EdgeManifest> {
  const inlineEl = document.getElementById("__exuvia_manifest__");
  if (inlineEl && inlineEl.textContent) {
    return JSON.parse(inlineEl.textContent) as EdgeManifest;
  }
  const res = await fetch(new URL("./manifest.json", document.baseURI).href);
  if (!res.ok) throw new Error(`Failed to load manifest.json: ${res.status} ${res.statusText}`);
  return (await res.json()) as EdgeManifest;
}

async function boot(): Promise<void> {
  const rootEl = document.getElementById("root");
  if (!rootEl) return;
  try {
    const manifest = await loadManifest();
    document.title = manifest.view.title || manifest.view.name;
    const dynamicQuery = createDynamicQuery(decodeArrow);
    internal.init(manifest, {
      arrowDecoder: decodeArrow,
      dynamicQuery,
    });
    createRoot(rootEl).render(<EdgeShell manifest={manifest} />);
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    rootEl.innerHTML = `<div class="exv-error"><b>Failed to boot view.</b><pre>${msg.replace(/[<>&]/g, (c) => ({ "<": "&lt;", ">": "&gt;", "&": "&amp;" })[c] || c)}</pre></div>`;
  }
}

void boot();
