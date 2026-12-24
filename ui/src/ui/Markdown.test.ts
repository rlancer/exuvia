import { describe, expect, it } from "vitest";
import { asPlain } from "./Markdown";

describe("asPlain", () => {
  it("leaves out the bytes of an image that carries its own, closed or still streaming in", () => {
    const bytes = "iVBORw0KGgo+/A".repeat(10_000);
    expect(asPlain(`Up **3%**.\n\n![chart](data:image/png;base64,${bytes}==) and on`)).toBe("Up **3%**.\n\n![chart](data:image/png) and on");
    expect(asPlain(`![chart](data:image/svg+xml;base64,${bytes}`)).toBe("![chart](data:image/svg+xml");
  });
  it("leaves the rest as written", () => {
    const text = "# A\n\n- see [[node:n01]]\n- ![x](https://example.com/a.png)\n";
    expect(asPlain(text)).toBe(text);
  });
});
