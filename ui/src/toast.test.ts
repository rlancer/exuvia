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

  // What stays on the page is driven in tests/test_integrations_page.py and tests/test_workbench_page.py.
  it("tells no failure of the integrations page in a toast alone", () => {
    const src = read("./Integrations.tsx") + read("./IntegrationSetup.tsx");
    expect(src).toContain('role="alert" status="error"');
    expect(src).not.toMatch(/\b(failed|notifyError)\(/);
  });

  it("places toasts at bottomStart via LayerProvider so they do not cover the Agent prompt (#901)", () => {
    const root = read("./Root.tsx");
    expect(root).toContain('"@astryxdesign/core/Layer"');
    expect(root).toMatch(/<LayerProvider\s+toast=\{\{\s*position:\s*"bottomStart"\s*\}\}>/);
  });
});
