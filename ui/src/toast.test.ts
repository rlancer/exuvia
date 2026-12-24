import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const read = (rel: string) => readFileSync(fileURLToPath(new URL(rel, import.meta.url)), "utf8");

describe("error feedback on admin pages and plugin installs (#800)", () => {
  it("mounts <Toasts /> once in Root so every page (including AdminPage) displays notifyError/failed", () => {
    expect(read("./Root.tsx")).toContain("<Toasts />");
    expect(read("./App.tsx")).not.toContain("<Toasts />");
    expect(read("./AppView.tsx")).not.toContain("<Toasts />");
    expect(read("./Hub.tsx")).not.toContain("<Toasts />");
  });

  it("renders a persistent inline alert banner in InstallPluginDialog when loading a manifest fails", () => {
    const src = read("./Integrations.tsx");
    expect(src).toContain('role="alert" status="error"');
    expect(src).toContain('showError("Could not load plugin manifest", e)');
  });
});
