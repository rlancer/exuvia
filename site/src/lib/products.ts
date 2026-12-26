import pipelines from "../assets/shots/show-canvas.png";
import apps from "../assets/shots/show-view.png";
import documents from "../assets/shots/documents.png";
import ai from "../assets/shots/show-agent.png";
import storage from "../assets/shots/show-history.png";
import teams from "../assets/shots/share.png";
import type { ImageMetadata } from "astro";
import { products } from "./navigation";
import type { Crop } from "./shots";

// Each shows the part of the app it is about (components/Shot.astro), and no two look alike.
export const platform = [
  {
    id: "pipelines", image: pipelines, crop: [264, 248, 536, 372], phone: [480, 250, 320, 226],
    alt: "The ratings node picked on the canvas: blue lines run from its 50,093 rows to teams, match_pack, number_one and everything after them",
    summary: "Connect Python functions and SQL queries by name. Schedule a daily import, backfill missing dates and rerun only the steps affected by new data.",
    docs: "nodes", action: "Write a node",
  },
  {
    id: "apps", image: apps, crop: [240, 100, 920, 634], phone: [260, 285, 600, 400],
    alt: "A React app in the workbench, with the four nodes it reads: every international soccer match since 1872 drawn as white dots on a field",
    summary: "Give your team a React app with its own URL. Start with a table, add filters and charts, then let a live query refresh the data when someone opens it.",
    docs: "views", action: "Build a view",
  },
  {
    id: "documents", image: documents, crop: [240, 266, 860, 590], phone: [240, 318, 480, 330],
    alt: "A search of annual reports for losing key people to rivals: passages on attracting and keeping talent from UnitedHealth, Goldman Sachs and Microsoft, each in its own words",
    summary: "Search your PDFs and reports by meaning, answer questions with the page each answer came from, and follow a theme from year to year. The index is a table in your project, not another server.",
    docs: "document-search", action: "Build document search",
  },
  {
    id: "ai", image: ai, crop: [484, 84, 710, 490], phone: [866, 84, 330, 290],
    alt: "An agent asked which teams spent the most days at number one: it added a node, ran it and drew a bar chart of the years each has had there, England first with almost 33",
    summary: "Ask an agent to add a calculation, run it and check the result in the browser. Work in exuvia or connect the coding agent you already use.",
    docs: "mcp", action: "Connect your agent",
  },
  {
    id: "storage", image: storage, crop: [706, 192, 452, 330], phone: [706, 192, 452, 330],
    alt: "The History tab of a node: two saved versions, and a diff that caps the points a big win is worth",
    summary: "Keep Parquet outputs on disk or in your own bucket. Open an earlier run to see which code and inputs produced the numbers your team saw that day.",
    docs: "storage", action: "Choose a storage location",
  },
  {
    id: "teams", image: teams, crop: [440, 68, 560, 386], phone: [440, 68, 560, 386],
    alt: "The Share dialog: a request to approve, and the people with access, each with a role",
    summary: "Move from a local project to a shared hub. Give editors access to the workbench and send everyone else a link to the finished app.",
    docs: "deploying", action: "Deploy a hub",
  },
] as const satisfies readonly { image: ImageMetadata; crop: Crop; phone: Crop; [key: string]: unknown }[];

export const tours = platform.map(item => ({ ...item, title: products[item.id] }));
