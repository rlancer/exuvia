import { examples } from "./navigation";
import type { VideoName } from "./videos";

type Recipe = {
  summary: string;
  video: VideoName;
  steps: [string, string, string][];
  prompt: string;
  preview?: { label: string; value: string; rows: [string, number][] };
};
const recipes: Record<keyof typeof examples, Recipe> = {
  markets: {
    summary: "Rank sectors by volatility, inspect individual stocks and flag moves above a threshold.",
    video: "views",
    steps: [
      ["Generate prices", "The weekday schedule adds synthetic closing prices for eight tickers. The first run fills in the history.", "partitioned-nodes"],
      ["Calculate risk", "Python computes returns and 20-day volatility. A SQL query joins the results to the sector list.", "nodes"],
      ["Open the board", "Select a sector in the React view. The alert node posts the board to the timeline when annualized volatility exceeds 40%.", "timeline"],
    ],
    prompt: "Open examples/markets in this checkout. Run the graph, open the volatility board and verify that selecting a sector changes the chart. Explain how vol_alerts decides when to post.",
  },
  operations: {
    summary: "Give operations a live backlog by region and let a manager drill into late orders.",
    video: "exploring-data",
    preview: { label: "Open orders", value: "128", rows: [["West", 62], ["Central", 41], ["East", 25]] },
    steps: [
      ["Read orders", "Attach the orders database read-only in SQL. Supply the connection password through a project secret.", "attach"],
      ["Refresh on demand", "Group open orders by region and age. Set a five-minute freshness window for the query.", "live-nodes"],
      ["Find delays", "Show the oldest orders first and let viewers select a region to filter the table.", "views"],
    ],
    prompt: "Build an operations dashboard in exuvia. Start with synthetic orders with id, region, created_at, promised_at and status. Use a live SQL node with a 300-second freshness window. Show open orders by region, flag overdue orders and verify that filtering a region updates both the count and the table.",
  },
  review: {
    summary: "Classify incoming documents and send ambiguous results to a human review queue.",
    video: "own-agent",
    preview: { label: "Awaiting review", value: "16", rows: [["Invoices", 8], ["Contracts", 5], ["Other", 3]] },
    steps: [
      ["Track new documents", "Start with a table of document IDs and text. Keep a cursor so the next scheduled run knows where to resume.", "state"],
      ["Classify each record", "Call a model from a Python node. Save the label, rationale and review flag with each document ID.", "nodes"],
      ["Review exceptions", "Put flagged records first in a view that shows the original text beside the suggested label.", "views"],
    ],
    prompt: "Create a scheduled exuvia document review workflow with synthetic invoices and contracts. Use a mock classifier until I configure a model. Store the document ID, text, label, rationale and review flag. Build a queue that opens the selected document and test it with an ambiguous record.",
  },
  briefing: {
    summary: "Summarize yesterday’s performance and keep the original chart with every briefing.",
    video: "timeline",
    preview: { label: "Daily revenue", value: "$18,240", rows: [["Online", 10240], ["Retail", 6200], ["Partners", 1800]] },
    steps: [
      ["Roll up revenue", "Aggregate daily sales by channel and calculate the change from the prior day.", "nodes"],
      ["Keep the evidence", "Post a short summary and a chart to the timeline. Each post keeps the output versions it used.", "timeline"],
      ["Deliver the report", "Configure mail delivery and include a screenshot of the same chart in the morning email.", "node-email"],
    ],
    prompt: "Build a daily revenue briefing in exuvia with synthetic sales. Compare yesterday with the previous day by channel, create a React chart and post it to the timeline with a short summary. Prepare an email preview without sending anything.",
  },
  quality: {
    summary: "Catch duplicate keys and missing values before they reach a shared report.",
    video: "schedules",
    preview: { label: "Checks passed", value: "24 / 27", rows: [["Orders", 9], ["Accounts", 8], ["Products", 7]] },
    steps: [
      ["Profile the input", "Compute a daily count of missing values and duplicate IDs for each incoming table.", "partitioned-nodes"],
      ["Protect downstream data", "Require a unique key on the cleaned output so duplicate records fail validation.", "keys"],
      ["Investigate an alert", "Post the failing checks to the timeline with a link to the affected run and inspect its inputs.", "timeline"],
    ],
    prompt: "Build an exuvia data quality monitor over synthetic orders, accounts and products. Track daily null counts and duplicate IDs. Record the check results before validating the cleaned output. Show failing checks in a React view and test with one duplicate order.",
  },
};

export const gallery = (Object.keys(examples) as (keyof typeof examples)[]).map(id => ({
  id, title: examples[id], ...recipes[id],
}));
