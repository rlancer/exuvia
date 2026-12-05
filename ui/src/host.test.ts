import { describe, expect, it } from "vitest";
import { hostActionUrl } from "./host";

describe("hostActionUrl", () => {
  it("fills in the project and the parameters, URL-encoded", () => {
    expect(hostActionUrl("https://app.example/w/{project}/post?params={params}", "sales-1", { as_of: "2026-12-04" })).toBe(
      "https://app.example/w/sales-1/post?params=%7B%22as_of%22%3A%222026-12-04%22%7D",
    );
  });

  it("encodes what would change the URL's shape", () => {
    expect(hostActionUrl("https://app.example/{project}?p={params}&x=1", "a&b", { q: "x y&z" })).toBe(
      "https://app.example/a%26b?p=%7B%22q%22%3A%22x%20y%26z%22%7D&x=1",
    );
  });

  it("leaves a URL with no placeholders as it is", () => {
    expect(hostActionUrl("https://app.example/feed", "p", {})).toBe("https://app.example/feed");
  });
});
