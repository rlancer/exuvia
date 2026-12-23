import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { ASSET_ACCEPT, ASSET_MAX_BYTES, assetBytes, assetName, assetProblem, assetUse, isAsset, isPicture } from "./assets";

describe("a view's assets", () => {
  it("are the ones the server takes, with its limit", () => {
    const py = readFileSync(new URL("../../../exuvia/project.py", import.meta.url), "utf8");
    const listed = /VIEW_ASSETS = \{([^}]+)\}/.exec(py)![1];
    expect([...listed.matchAll(/"(\.\w+)":/g)].map((m) => m[1]).join(",")).toBe(ASSET_ACCEPT);
    expect(py).toContain(`VIEW_ASSET_MAX_BYTES = ${ASSET_MAX_BYTES / 1024 / 1024} * 1024 * 1024`);
  });

  it("are told from text files, and pictures from the rest", () => {
    expect(isAsset("img/earth.webp")).toBe(true);
    expect(isAsset("App.tsx")).toBe(false);
    expect(isAsset("toString")).toBe(false);
    expect(isPicture("earth.webp")).toBe(true);
    expect(isPicture("jost.woff2")).toBe(false);
  });

  it("get a name a view's file may have, and the reason when they cannot be one", () => {
    expect(assetName("IMG 1 (2).JPG")).toBe("IMG-1-2.jpg");
    expect(assetName(".png")).toBe("file.png");
    expect(assetProblem({ name: "earth.png", size: 10 })).toBeNull();
    expect(assetProblem({ name: "film.mov", size: 10 })).toContain("film.mov: a view takes .png");
    expect(assetProblem({ name: "earth.png", size: ASSET_MAX_BYTES * 1.5 })).toBe("earth.png is 7.5 MB: a view's picture, font, sound or model is at most 5 MB");
  });

  it("say their size and how code uses them", () => {
    for (const n of [1, 2, 3, 10]) expect(assetBytes(`data:image/png;base64,${btoa("x".repeat(n))}`)).toBe(n);
    expect(assetUse("img/blue-marble_2.png")).toBe('import blueMarble2 from "./img/blue-marble_2.png"');
    expect(assetUse("2016.png")).toBe('import asset2016 from "./2016.png"');
    expect(assetUse("jost.woff2")).toBe('src: url("./jost.woff2") in the view\'s CSS');
  });
});
