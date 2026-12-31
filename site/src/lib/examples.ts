import type { ImageMetadata } from "astro";
import climateWarmingShot from "../assets/shots/climate-warming.png";
import nycTaxiShot from "../assets/shots/nyc-taxi.jpg";
import secResearchShot from "../assets/shots/sec-research.png";
import inflationForecastShot from "../assets/shots/inflation-forecast.png";
import privacyLawsShot from "../assets/shots/privacy-laws.png";
import slopdexShot from "../assets/shots/slopdex.png";
import satellitesShot from "../assets/shots/satellites.jpg";
import worldSoccerShot from "../assets/shots/world-soccer.jpg";
import viewsShot from "../assets/shots/views.png";
import { examples } from "./navigation";
import type { Crop } from "./shots";
import type { VideoName } from "./videos";

type Recipe = {
  summary: string;
  video?: VideoName;
  steps: [string, string, string][];
  prompt: string;
  repoPath?: string;
  liveUrl?: string;
  /** The colour a live app is known by, as red, green and blue: the light its picture gives off. */
  glow?: string;
  /** A live app's facts, the view its deploy files publish, and what those files need beyond Cloudflare's two secrets. */
  live?: { view: string; facts: [string, string][]; needs?: string };
  image?: ImageMetadata;
  /** The part of a screenshot of the workbench to show (components/Shot.astro). */
  crop?: Crop;
  imageAlt?: string;
  preview?: { label: string; value: string; rows: [string, number][] };
};
const recipes: Record<keyof typeof examples, Recipe> = {
  "climate-warming": {
    summary: "Turn 177 years of NOAA temperature maps into a living 3D globe: scroll through every month since 1850, then click anywhere on Earth for its own history.",
    video: "climate-warming",
    repoPath: "examples/climate_warming",
    liveUrl: "/demos/climate-warming/",
    glow: "255 106 40",
    live: {
      view: "living_planet",
      facts: [
        ["Data", "NOAA, NASA and Natural Earth, open data"],
        ["Size", "5.5M grid readings since 1850, 5,900+ stations"],
        ["Refresh", "Every Monday, on a schedule"],
        ["Download", "About 750 KiB"],
        ["Hosting", "Static files, no server"],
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
    glow: "52 200 110",
    live: {
      view: "every_match",
      facts: [
        ["Data", "International results by Mart Jürisoo and contributors, CC0"],
        ["Size", "50,000+ matches, 337 teams"],
        ["Refresh", "Every Monday, on a schedule"],
        ["Download", "About 640 KiB"],
        ["Hosting", "Static files, no server"],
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
    summary: "Watch the sky fill up around the Earth, from Sputnik alone to more than 34,000 satellites, rockets and pieces of debris, and see what was in orbit on the day you were born.",
    repoPath: "examples/satellites",
    liveUrl: "/demos/satellites/",
    glow: "80 135 255",
    live: {
      view: "since_sputnik",
      facts: [
        ["Data", "GCAT by Jonathan McDowell, CC BY 4.0"],
        ["Size", "72,000+ objects since 1957"],
        ["Refresh", "Every Monday, on a schedule"],
        ["Download", "About 1.2 MiB"],
        ["Hosting", "Static files, no server"],
      ],
    },
    image: satellitesShot,
    imageAlt: "The Earth from space inside a shell of tens of thousands of dots: blue satellites close in, orange debris around them, and a thin ring far out",
    steps: [
      ["Attach the catalog", "A small JSON file makes the public satellite catalog a data catalog of the project, and SQL nodes read it with no credentials.", "data-sources"],
      ["Work out each life", "SQL nodes turn it into one row per object: what it is, when it went up and came down, and how high it flew. Others find the breakups that left the most debris.", "nodes"],
      ["Publish to the edge", "Bundle the React and WebGL view with exuvia publish-view and serve it as static files with no backend.", "deploy-free"],
    ],
    prompt: "Open examples/satellites in this checkout. Run the graph, open the Everything since Sputnik view and show only the debris of Fengyun 1C. Then run exuvia publish-view examples/satellites since_sputnik --chrome none --out dist to build a standalone static bundle.",
  },
  "nyc-taxi": {
    summary: "See New York drawn by nothing but the spots where people got in and out of a cab: scroll through one Friday in 2010 ride by ride, on to Uber and Lyft today, then drop a pin on your own corner.",
    video: "nyc-taxi",
    repoPath: "examples/nyc_taxi",
    liveUrl: "/demos/nyc-taxi/",
    glow: "255 190 20",
    live: {
      view: "drawn_by_cabs",
      facts: [
        ["Data", "NYC TLC trip records, open data"],
        ["Size", "27.7M GPS spots, 560,000 rides in one day"],
        ["Refresh", "Every Monday, on a schedule"],
        ["Download", "About 4.6 MiB (0.8 MiB for the first view)"],
        ["Hosting", "Static files, no server"],
      ],
    },
    image: nycTaxiShot,
    imageAlt: "Manhattan, Brooklyn and Queens in black ink on taxi yellow, every street made of the spots where taxi rides began or ended",
    steps: [
      ["Attach public Parquet", "SQL nodes read the city's trip records from the bundled public_s3 catalog with no credentials: a month of 2010 with exact GPS spots, and the newest Friday with Uber and Lyft.", "data-sources"],
      ["Draw the city", "Python nodes render 27.7 million pickup and drop-off points like ink on paper and trace each river crossing from the cabs that made it. SQL nodes bucket the day into ten-minute intervals.", "nodes"],
      ["Publish to the edge", "Bundle the React and WebGL view with exuvia publish-view and serve it as static files with no backend.", "deploy-free"],
    ],
    prompt: "Open examples/nyc_taxi in this checkout. Run the graph, open the New York, drawn by its cabs view and pick the corner where most rides began after midnight. Then run exuvia publish-view examples/nyc_taxi drawn_by_cabs --chrome none --out dist to build a standalone static bundle.",
  },
  "sec-research": {
    summary: "See what 24 of the biggest U.S. companies told investors could go wrong, from 2021 to now: twelve themes, the sentence behind every square, and a search of the newest reports.",
    video: "sec-research",
    repoPath: "examples/sec_research",
    liveUrl: "/demos/sec-research/",
    glow: "255 207 51",
    live: {
      view: "company_worries",
      facts: [
        ["Data", "10-K filings from the SEC"],
        ["Size", "144 annual reports, 24 companies, 2021 to 2026"],
        ["Refresh", "Every Monday, on a schedule"],
        ["Download", "About 720 KiB"],
        ["Hosting", "Static files, no server"],
      ],
      needs: "This project downloads from the SEC and calls a model. Before you push, add two more Actions secrets, SEC_CONTACT (your email address, which the SEC asks for) and OPENROUTER_API_KEY, and pass both with env: to the step that runs the pipeline.",
    },
    image: secResearchShot,
    imageAlt: "Twelve themes and a grid of 24 companies by year on a dark page, the squares for artificial intelligence lighting up yellow from 2024 on, beside a sheet of paper with a highlighted sentence",
    steps: [
      ["Fetch the filings", "Python nodes ask the SEC which annual reports each company filed, and keep the risk factors of each as text. A later run downloads only the new ones.", "partitioned-nodes"],
      ["Read them with a model", "A model sorts each report's risks into themes and quotes a sentence for each. Code drops a quote that is not in the report word for word.", "nodes"],
      ["Publish to the edge", "Bundle the React view with exuvia publish-view and serve it as static files. The search of the newest reports runs in the browser.", "deploy-free"],
    ],
    prompt: "Open examples/sec_research in this checkout. Ask me for the email address to give the SEC and have me set SEC_CONTACT with exuvia env set. Run the nodes newest_reports, reports_read, theme_trends and new_topics, which need no model, and open the What could go wrong view. Then run exuvia publish-view examples/sec_research company_worries --chrome none --out dist to build a standalone static bundle.",
  },
  "inflation-forecast": {
    summary: "Who forecasts US inflation best: eleven banks, or the prediction market Kalshi? See who came closest over 20 reports, and how much of the lead is luck.",
    video: "inflation-forecast",
    repoPath: "examples/inflation_forecast",
    liveUrl: "/demos/inflation-forecast/",
    glow: "47 158 107",
    live: {
      view: "scoreboard",
      facts: [
        ["Data", "Banks' forecasts as MNI printed them, Kalshi and the Cleveland Fed"],
        ["Size", "20 inflation reports, August 2024 to September 2026"],
        ["Refresh", "When a report's forecasts are added"],
        ["Download", "About 90 KiB"],
        ["Hosting", "Static files, no server"],
      ],
      needs: "Kalshi's Developer Agreement limits sharing its API data, and your workbench would publish every price this project reads. Ask Kalshi before you publish a copy.",
    },
    image: inflationForecastShot,
    imageAlt: "Eleven banks ranked by how much closer to US inflation they came than Kalshi, Goldman Sachs first, beside a chart of every forecast and what was reported",
    steps: [
      ["Read the forecasts", "The banks' forecasts are a CSV file with a link for each. Python nodes read Kalshi's public prices from the evening before each report, with no key.", "data-sources"],
      ["Score them", "Python turns the odds into one number. SQL compares each bank with Kalshi on the reports it forecast, and a last node draws the reports again 6,000 times.", "nodes"],
      ["Publish to the edge", "Bundle the React view with exuvia publish-view and serve it as static files with no backend.", "deploy-free"],
    ],
    prompt: "Open examples/inflation_forecast in this checkout. Run the graph, which takes a few minutes because Kalshi limits requests without a key, open the Wall Street or Kalshi? view and tell me who came closest on core and on headline inflation, and how sure that is. Then run exuvia publish-view examples/inflation_forecast scoreboard --chrome none --out dist to build a standalone static bundle.",
  },
  "privacy-laws": {
    summary: "Which US states have a consumer privacy law, from when, and whom it covers? Models read the web for all 50, and every answer shows the sentence it rests on.",
    video: "privacy-laws",
    repoPath: "examples/privacy_laws",
    liveUrl: "/demos/privacy-laws/",
    glow: "31 95 139",
    live: {
      view: "state_privacy_laws",
      facts: [
        ["Data", "Statutes, attorneys general and law firms' pages, read and reviewed by models"],
        ["Size", "150 answers on 50 states, each with a quote found on its page"],
        ["Refresh", "When the models are asked again"],
        ["Download", "About 100 KiB"],
        ["Hosting", "Static files, no server"],
      ],
      needs: "It publishes the answers in the repository. To have the models read the web again, about $4 for all 50 states, run it with your own OpenRouter key, then tools/keep_answers.py. Change the questions in lib/questions.py for research of your own.",
    },
    image: privacyLawsShot,
    imageAlt: "A tile map of the US states with a privacy law, 19 in force and 4 passed, beside Maryland's three answers, each with the sentence it comes from and a link to the page",
    steps: [
      ["Ask each state", "One small research agent per state searches the web and reads pages. Code sends back a quote that is not on its page. A stopped run keeps the states it finished.", "deep-research"],
      ["Try to refute it", "A second model looks for the amendment that makes an answer wrong. A person's correction stands over both, in every later run.", "editable-tables"],
      ["Publish to the edge", "Bundle the React view with exuvia publish-view and serve it as static files with no backend.", "deploy-free"],
    ],
    prompt: "Open examples/privacy_laws in this checkout. Run the graph, which needs no key because it comes with its answers, open the State privacy laws view and tell me which answers are in doubt and why. Read the README's comparison and tell me when a single research agent would have been the better choice. Then run exuvia publish-view examples/privacy_laws state_privacy_laws --chrome none --out dist to build a standalone static bundle.",
  },
  slopdex: {
    summary: "See how far AI has come. Discover the year's most wonderful projects by independent makers and their AI agents, judged by a pig: planes on your ceiling, old Amazon Echoes with a second life, the whole Earth to drive across. Then explore thousands more.",
    repoPath: "examples/slopdex",
    liveUrl: "https://slop.exuvia.run/",
    glow: "255 172 205",
    live: {
      view: "this_year_in_slop",
      facts: [
        ["Data", "GitHub's public API"],
        ["Size", "134,860 repositories with 50 stars or more, since 2025"],
        ["Refresh", "When the catalogue is collected again"],
        ["Download", "About 1.3 MiB"],
        ["Hosting", "Static files, no server"],
      ],
      needs: "This project also has a pilot that needs a GitHub token and that the page does not read. Before you push, change the workflow's run command to: uvx exuvia run . arrivals first_month star_race fast_starts recompiled language_shift fakes suspect_list specimens star_curves platform_coverage",
    },
    image: slopdexShot,
    imageAlt: "The Sloppies 2026. Made with agents. Judged by a pig. Beside the words, the film of the ceremony: a pig and an old computer monitor, both in dinner jackets, on a stage.",
    steps: [
      ["Collect the projects", "A free GitHub Action looks for agent credits in recent commits of public non-fork repositories with 50 stars or more, created since 2025. A Python node loads the result.", "nodes"],
      ["Work out the year", "The report covers how fast projects move, the race for stars, the languages, and which projects are suspected malware.", "nodes"],
      ["Publish to the edge", "Bundle the React view with exuvia publish-view and serve it as static files. The search runs in the browser.", "deploy-free"],
    ],
    prompt: "Open examples/slopdex in this checkout. Run the nodes arrivals first_month star_race fast_starts recompiled language_shift fakes suspect_list specimens star_curves platform_coverage, which need no token, and open The Sloppies view. Then run exuvia publish-view examples/slopdex this_year_in_slop --chrome none --out dist to build a standalone static bundle.",
  },
  markets: {
    summary: "Rank sectors by volatility, inspect individual stocks and flag moves above a threshold.",
    video: "views",
    repoPath: "examples/markets",
    image: viewsShot,
    crop: [252, 190, 836, 522],
    imageAlt: "The Volatility board: eight tickers, sectors ranked by average volatility, and a chart of the one picked",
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
  { title: "Live apps", about: "Open one now. Each is a project in the repository, built by GitHub Actions and served by Cloudflare as static files.", items: gallery.filter(item => item.live) },
  { title: "Run it yourself", about: "A project to open in the workbench on your machine, with synthetic data.", items: gallery.filter(item => item.repoPath && !item.live) },
  { title: "Build guides", about: "Patterns to build with your coding agent. The previews show sample data.", items: gallery.filter(item => !item.repoPath) },
];
