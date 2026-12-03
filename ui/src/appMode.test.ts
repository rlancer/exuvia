import { describe, expect, it } from "vitest";
import type { ProjectParam } from "./api";
import { readAppHost } from "./appHost";
import { appSearch, appUrl, appViewOf, linkOnAppHost, linkToApp, paramsOf, projectRoot } from "./appMode";

const specs: ProjectParam[] = [
  { name: "as_of", type: "date", default: null, value: null },
  { name: "top", type: "number", default: 10, value: 10 },
  { name: "live", type: "boolean", default: false, value: false },
  { name: "region", type: "string", default: "", value: "" },
];

describe("app mode addresses", () => {
  it("reads the view only when it is a view name", () => {
    expect(appViewOf("?app=vol_board")).toBe("vol_board");
    expect(appViewOf("?embed&app=vol_board")).toBe("vol_board");
    expect(appViewOf("")).toBeNull();
    expect(appViewOf("?app=")).toBeNull();
    expect(appViewOf("?app=../x")).toBeNull();
  });

  it("round-trips the parameters, typed, and drops what it doesn't know", () => {
    const params = { top: 5, live: true, as_of: "2024-03-01", region: "EU & UK" };
    const search = appSearch("vol_board", params);
    expect(search).toBe("?app=vol_board&p.as_of=2024-03-01&p.live=true&p.region=EU+%26+UK&p.top=5");
    expect(paramsOf(search, specs)).toEqual(params);
    expect(paramsOf("?app=v&p.top=lots&p.live=yes&p.nope=1", specs)).toEqual({});
    expect(appSearch("v", { top: null, region: "" })).toBe("?app=v");
  });

  it("builds the address on a hub, on a server of its own, and through a share link", () => {
    expect(appUrl("https://hub.example", "sales", "board")).toBe("https://hub.example/p/sales/?app=board");
    expect(appUrl("http://127.0.0.1:7420", null, "board", { top: 3 })).toBe("http://127.0.0.1:7420/?app=board&p.top=3");
    expect(linkToApp("https://hub.example/s/exs_abc", "board")).toBe("https://hub.example/s/exs_abc?app=board");
    expect(linkToApp("https://hub.example/s/exs_abc", null)).toBe("https://hub.example/s/exs_abc");
  });
});

describe("on an app's own host", () => {
  const host = { name: "board", project: "sales", view: "vol_board", hub: "https://exuvia.example.com" };

  it("opens the host's view unless the address names another", () => {
    expect(appViewOf("", host)).toBe("vol_board");
    expect(appViewOf("?p.top=3", host)).toBe("vol_board");
    expect(appViewOf("?app=kpis", host)).toBe("kpis");
    expect(appViewOf("?app=../x", host)).toBe("vol_board");
  });

  it("keeps the host's own view out of the address", () => {
    expect(appSearch("vol_board", {}, host)).toBe("");
    expect(appSearch("vol_board", { top: 3 }, host)).toBe("?p.top=3");
    expect(appSearch("kpis", {}, host)).toBe("?app=kpis");
    expect(appUrl("https://board.apps.example.com", "sales", "vol_board", { top: 3 }, host)).toBe("https://board.apps.example.com/?p.top=3");
    expect(appUrl("https://board.apps.example.com", "sales", "kpis", {}, host)).toBe("https://board.apps.example.com/?app=kpis");
  });

  it("sends the workbench to the hub's own address", () => {
    expect(projectRoot("sales", host)).toBe("https://exuvia.example.com/p/sales/");
    expect(projectRoot("ops", host)).toBe("/p/ops/");
    expect(projectRoot(null, host)).toBe("/");
  });

  it("opens a share link at the app's address", () => {
    expect(linkOnAppHost("https://board.apps.example.com/", "/s/exs_abc")).toBe("https://board.apps.example.com/s/exs_abc");
  });

  it("reads the host from the page's meta tag, and nothing else", () => {
    expect(readAppHost(JSON.stringify({ ...host, hub: "https://exuvia.example.com/" }))).toEqual(host);
    expect(readAppHost(null)).toBeNull();
    expect(readAppHost("{not json")).toBeNull();
    expect(readAppHost(JSON.stringify({ name: "board" }))).toBeNull();
  });
});
