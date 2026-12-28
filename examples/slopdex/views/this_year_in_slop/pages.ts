import type { Ask } from "./data";
import { fromHash, toHash } from "./data";
import { picks } from "./picks";

/** What is open. Each has an address, so that it can be linked to. */
export type Page = { at: "report" } | { at: "suspects" } | { at: "how" } | { at: "slopdex"; ask: Ask } | { at: "project"; repo: string } | { at: "year"; owner: string };

export function pageOf(hash: string): Page {
  const ask = fromHash(hash);
  if (ask) return { at: "slopdex", ask };
  if (hash === "#suspects") return { at: "suspects" };
  if (hash === "#how") return { at: "how" };
  const named = /^#(project|year)(?:=(.*))?$/.exec(hash);
  if (!named) return { at: "report" };
  let value = named[2] ?? "";
  try {
    value = decodeURIComponent(value);
  } catch {
    /* as it is */
  }
  return named[1] === "project" ? { at: "project", repo: value } : { at: "year", owner: value };
}

/** What the browser's tab says. */
export function titleOf(page: Page): string {
  const names = { slopdex: "The Slopdex", suspects: "Suspected malware", how: "How we know" };
  switch (page.at) {
    case "report":
      return `The Sloppies ${picks.year}`;
    case "project":
      return `${page.repo} · The Slopdex`;
    case "year":
      return `${page.owner ? `${page.owner}’s` : "Your"} Year in Slop · The Sloppies`;
    default:
      return `${names[page.at]} · The Sloppies`;
  }
}

export function hashOf(page: Page): string {
  switch (page.at) {
    case "report":
      return "";
    case "slopdex":
      return toHash(page.ask);
    case "project":
      return `#project=${page.repo.split("/").map(encodeURIComponent).join("/")}`;
    case "year":
      return page.owner ? `#year=${encodeURIComponent(page.owner)}` : "#year";
    default:
      return `#${page.at}`;
  }
}
