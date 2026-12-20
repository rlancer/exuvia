import pipelines from "../assets/shots/workbench.png";
import apps from "../assets/shots/views.png";
import ai from "../assets/shots/agent.png";
import storage from "../assets/shots/history.png";
import teams from "../assets/shots/share.png";
import { products } from "./navigation";

export const platform = [
  {
    id: "pipelines", image: pipelines, alt: "The markets graph and rolling volatility data in the workbench",
    summary: "Connect Python functions and SQL queries by name. Schedule a daily import, backfill missing dates and rerun only the steps affected by new data.",
    docs: "nodes", action: "Write a node",
  },
  {
    id: "apps", image: apps, alt: "The volatility board showing a sector ranking and a chart",
    summary: "Give your team a React app with its own URL. Start with a table, add filters and charts, then let a live query refresh the data when someone opens it.",
    docs: "views", action: "Build a view",
  },
  {
    id: "ai", image: ai, alt: "An agent adding a drawdown calculation to the market monitor",
    summary: "Ask an agent to add a calculation, run it and check the result in the browser. Work in exuvia or connect the coding agent you already use.",
    docs: "mcp", action: "Connect your agent",
  },
  {
    id: "storage", image: storage, alt: "Code changes and saved versions in the History tab",
    summary: "Keep Parquet outputs on disk or in your own bucket. Open an earlier run to see which code and inputs produced the numbers your team saw that day.",
    docs: "storage", action: "Choose a storage location",
  },
  {
    id: "teams", image: teams, alt: "A project owner managing viewer and editor access",
    summary: "Move from a local project to a shared hub. Give editors access to the workbench and send everyone else a link to the finished app.",
    docs: "deploying", action: "Deploy a hub",
  },
] as const;

export const tours = platform.map(item => ({ ...item, title: products[item.id] }));
