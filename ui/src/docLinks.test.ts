import { describe, expect, it } from "vitest";
import { docLinkOf, docNameOf, docPathOf, withDocLinks } from "./docLinks";

describe("withDocLinks", () => {
  it("turns each link into a Markdown link the page opens", () => {
    expect(withDocLinks("Built on [[node:risk_model]] and [[view:board|the board]].")).toBe(
      "Built on [risk_model](#exuvia-link/node/risk_model) and [the board](#exuvia-link/view/board).",
    );
    expect(withDocLinks("See [[doc:research/notes]].")).toBe("See [research/notes](#exuvia-link/doc/research%2Fnotes).");
  });

  it("escapes the words and leaves code alone", () => {
    expect(withDocLinks("[[node:a|a [b]]")).toBe("[a \\[b](#exuvia-link/node/a)");
    expect(withDocLinks("write `[[node:a]]` to link")).toBe("write `[[node:a]]` to link");
    expect(withDocLinks("```\n[[node:a]]\n```\n[[node:b]]")).toBe("```\n[[node:a]]\n```\n[b](#exuvia-link/node/b)");
    expect(withDocLinks("[[nope:a]] and [[node:]]")).toBe("[[nope:a]] and [[node:]]");
  });
});

describe("docLinkOf", () => {
  it("reads back what withDocLinks wrote", () => {
    expect(docLinkOf("#exuvia-link/node/risk_model")).toEqual({ kind: "node", target: "risk_model" });
    expect(docLinkOf("#exuvia-link/doc/research%2Fnotes")).toEqual({ kind: "doc", target: "research/notes" });
    expect(docLinkOf("https://example.com")).toBeNull();
    expect(docLinkOf("#exuvia-link/table/x")).toBeNull();
    expect(docLinkOf("#exuvia-link/doc/%E0%A4%A")).toBeNull();
  });
});

describe("docPathOf", () => {
  it("names a path as the server does", () => {
    expect(docPathOf("README")).toBe("README.md");
    expect(docPathOf("readme.md")).toBe("README.md");
    expect(docPathOf("plan")).toBe("docs/plan.md");
    expect(docPathOf("docs/plan.md")).toBe("docs/plan.md");
    expect(docPathOf("research/notes")).toBe("docs/research/notes.md");
    for (const bad of ["", "../x", "docs/.x.md", "notes.txt", "a b", "/etc/passwd"]) expect(docPathOf(bad), bad).toBeNull();
    expect(docNameOf("docs/research/notes.md")).toBe("research/notes");
    expect(docNameOf("README.md")).toBe("README");
  });
});
