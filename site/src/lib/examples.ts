import type { ImageMetadata } from "astro";
import climateWarmingShot from "../assets/shots/climate-warming.png";
import nycTaxiShot from "../assets/shots/nyc-taxi.png";
import satellitesShot from "../assets/shots/satellites.jpg";
import worldSoccerShot from "../assets/shots/world-soccer.jpg";
import viewsShot from "../assets/shots/views.png";
import { examples } from "./navigation";
import type { VideoName } from "./videos";

type Recipe = {
  summary: string;
  video?: VideoName;
  steps: [string, string, string][];
  prompt: string;
  repoPath?: string;
  liveUrl?: string;
  /** A live app's facts, and the view its deploy files publish. */
  live?: { view: string; facts: [string, string][] };
  image?: ImageMetadata;
  imageAlt?: string;
  preview?: { label: string; value: string; rows: [string, number][] };
};
const recipes: Record<keyof typeof examples, Recipe> = {
  "climate-warming": {
    summary: "Turn 177 years of NOAA temperature maps into a living 3D globe: scroll through every month since 1850, then click anywhere on Earth for its own history.",
    video: "climate-warming",
    repoPath: "examples/climate_warming",
    liveUrl: "/demos/climate-warming/",
    live: {
      view: "living_planet",
      facts: [
        ["Data", "NOAA, NASA and Natural Earth, open data"],
        ["Size", "5.5M grid readings since 1850, 5,900+ stations"],
        ["Refresh", "Every Monday, on a cron"],
        ["Download", "About 750 KiB"],
        ["Hosting", "$0, no server"],
      ],
    },
    image: climateWarmingShot,
    imageAlt: "The Earth at night glowing with heat, circled by rings of monthly temperatures from 1850 to now that turn from blue to orange",
    steps: [
      ["Ingest NOAA data", "Python nodes download NOAA's land and ocean grid since 1850 and its homogenized station records, while a live SQL view scans GHCN-Daily Parquet straight on public S3.", "data-sources"],
      ["Model and join", "NumPy fits per-station warming slopes and seasonal splits across 5,900+ stations, then DuckDB Spatial joins them onto Natural Earth country polygons.", "nodes"],
      ["Publish to the edge", "Bundle the React and WebGL globe with exuvia publish-view and serve the whole interactive app as static files with no backend.", "deploy-free"],
    ],
    prompt: "Open examples/climate_warming in this checkout. Run the graph, open the Every month since 1850 view and explore the globe. Then run exuvia publish-view examples/climate_warming living_planet --chrome none --out dist to build a standalone static bundle.",
  },
  "world-soccer": {
    summary: "Put every men's international since 1872 on one soccer field: scroll through 154 years of matches, then pick a team and see how it got where it is.",
    repoPath: "examples/world_soccer",
    liveUrl: "/demos/world-soccer/",
    live: {
      view: "every_match",
      facts: [
        ["Data", "International results by Mart Jürisoo and contributors, CC0"],
        ["Size", "50,000+ matches, 337 teams"],
        ["Refresh", "Every Monday, on a cron"],
        ["Download", "About 640 KiB"],
        ["Hosting", "$0, no server"],
      ],
    },
    image: worldSoccerShot,
    imageAlt: "A soccer field seen from the stand, each stripe of grass a decade, with every international match since 1872 as white dots that spread out toward the present",
    steps: [
      ["Attach the results", "A small JSON file makes the public results a data catalog of the project, and one SQL node reads all of them with no credentials.", "data-sources"],
      ["Rate every team", "A Python node works out both teams' Elo ratings after every match. SQL and Python nodes on top of it find the spells at number one and the World Cup's biggest upsets.", "nodes"],
      ["Publish to the edge", "Bundle the React and WebGL field with exuvia publish-view and serve it as static files with no backend.", "deploy-free"],
    ],
    prompt: "Open examples/world_soccer in this checkout. Run the graph, open the Every match since 1872 view and compare the United States with Mexico. Then run exuvia publish-view examples/world_soccer every_match --chrome none --out dist to build a standalone static bundle.",
  },
  satellites: {
    summary: "Draw every object tracked in orbit since Sputnik as a line at its real height, watch satellites, rockets and debris pile up, and see what was overhead on the day you were born.",
    repoPath: "examples/satellites",
    liveUrl: "/demos/satellites/",
    live: {
      view: "since_sputnik",
      facts: [
        ["Data", "GCAT by Jonathan McDowell, CC BY 4.0"],
        ["Size", "72,000+ objects since 1957"],
        ["Refresh", "Every Monday, on a cron"],
        ["Download", "About 620 KiB"],
        ["Hosting", "$0, no server"],
      ],
    },
    image: satellitesShot,
    imageAlt: "Tens of thousands of thin lines rising from a blue band of air: red debris, blue satellites and gray rockets, from 1957 at the back to the present at the front",
    steps: [
      ["Attach the catalog", "A small JSON file makes the public satellite catalog a data catalog of the project, and SQL nodes read it with no credentials.", "data-sources"],
      ["Work out each life", "SQL nodes turn it into one row per object: what it is, when it went up and came down, and how high it flew. Others find the breakups that left the most debris.", "nodes"],
      ["Publish to the edge", "Bundle the React and WebGL chart with exuvia publish-view and serve it as static files with no backend.", "deploy-free"],
    ],
    prompt: "Open examples/satellites in this checkout. Run the graph, open the Everything since Sputnik view and show only the debris of Fengyun 1C. Then run exuvia publish-view examples/satellites since_sputnik --chrome none --out dist to build a standalone static bundle.",
  },
  "nyc-taxi": {
    summary: "Query 2.9M NYC Yellow Taxi trips directly on public cloud storage, join onto 260 WGS84 taxi zones and ship an interactive choropleth to the edge.",
    video: "nyc-taxi-geo",
    repoPath: "examples/nyc_taxi",
    liveUrl: "/demos/nyc-taxi/",
    live: {
      view: "taxi_map",
      facts: [
        ["Data", "NYC TLC trip records, open data"],
        ["Size", "2.9M trips over 260 zones"],
        ["Refresh", "None: one month, January 2024"],
        ["Download", "About 180 KiB"],
        ["Hosting", "$0, no server"],
      ],
    },
    image: nycTaxiShot,
    imageAlt: "NYC Yellow Taxi Geo Explorer showing a 260-zone choropleth map, top zones table, and hourly pickup rhythm chart",
    steps: [
      ["Query public Parquet", "Attach the bundled public_s3 catalog and define a zero-copy live SQL view over monthly NYC TLC trip files and WGS84 zone polygons.", "data-sources"],
      ["Aggregate zones & flows", "SQL nodes compute per-zone pickups, revenue, average fares, tip rates, hourly borough rhythms, and top pickup-dropoff corridors.", "nodes"],
      ["Publish to the edge", "Bundle the React choropleth view with exuvia publish-view into 4 static files and host it on Cloudflare Workers with zero backend.", "deploy-free"],
    ],
    prompt: "Open examples/nyc_taxi in this checkout. Run the graph, open the NYC Taxi Map view and click a zone to inspect its corridors. Then run exuvia publish-view examples/nyc_taxi taxi_map --out dist to build a standalone static bundle.",
  },
  markets: {
    summary: "Rank sectors by volatility, inspect individual stocks and flag moves above a threshold.",
    video: "views",
    repoPath: "examples/markets",
    image: viewsShot,
    imageAlt: "Volatility board in the exuvia workbench",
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

/** The gallery in the order /examples/ shows it: what can be opened, then run, then built. */
export const groups = [
  { title: "Live apps", about: "Open one now. Each is a project in the repository, built by GitHub Actions and served by Cloudflare for $0.", items: gallery.filter(item => item.live) },
  { title: "Run it yourself", about: "A project to open in the workbench on your machine, with synthetic data.", items: gallery.filter(item => item.repoPath && !item.live) },
  { title: "Build guides", about: "Patterns to build with your coding agent. The previews show sample data.", items: gallery.filter(item => !item.repoPath) },
];
