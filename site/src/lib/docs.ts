/**
 * The docs portal is built from the Markdown files in `docs/` at the
 * repository root, the same files `exuvia/docs.py` bundles for the offline
 * `docs` tool.
 *
 * Each `docs/*.md` file listed in PAGES becomes one page. A file in `docs/`
 * that is not in PAGES fails the build, so a page added to `docs/` is
 * published on purpose, never dropped by accident. Two pages are not in
 * `docs/`: the tutorial in `src/docs/getting-started.md`, and the Videos page,
 * written here from VIDEOS (see videosMarkdown).
 *
 * Screenshots of the app (`src/assets/shots/`, taken by `tools/capture.mjs`)
 * go into docs pages through FIGURES, so the Markdown files in `docs/` stay
 * text-only. Videos (src/lib/videos.ts) go into docs pages through PAGE_VIDEOS.
 * The tutorial places its own screenshots as Markdown images with a `shot:`
 * address, and its video as an image with a `video:` address:
 * `![title](video:<name> "caption")`, in a paragraph of its own (several
 * such lines in one paragraph sit side by side).
 */
import { existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import { Lexer, Marked, type Tokens } from "marked";
import { codeFigure, escapeHtml, getHighlighter } from "./highlight";
import { absolute, markdownPath, url } from "./paths";
import { GITHUB, RAW, SITE } from "./project";
import { DEPLOY_TARGETS, EXAMPLE_HOSTNAME } from "./targets";
import { CHANNEL, VIDEOS, isVideoName, videoList, watchUrl, type VideoName } from "./videos";

export { DEPLOY_TARGETS, EXAMPLE_HOSTNAME };

export const GROUPS = [
  "Start",
  "Data pipelines",
  "Connecting data",
  "Building apps",
  "AI and agents",
  "Automation and delivery",
  "Deployment and administration",
  "Reference",
] as const;
export type DocGroup = (typeof GROUPS)[number];

type PageSpec = {
  slug: string;
  group: DocGroup;
  /** File in root `docs/`, a site-only file under `src/docs/`, or the Videos page. */
  source: { doc: string } | { file: string } | { videos: true };
  /** Shorter name for the sidebar and the page title. Defaults to the file's `# ` heading. */
  title?: string;
  summary: string;
};

/** Docs files (and, within one, the `## ` subsection) whose first ```text
 * block is a prompt the landing page offers to copy, and whose ```text file=…
 * block is the steps that prompt has the agent fetch from this repo/site. */
const AGENT_SETUP = "agent-setup.md";
const DEPLOY = { doc: "deploying.md", subheading: "Hand it to an agent" };

const PAGES: PageSpec[] = [
  {
    slug: "getting-started",
    group: "Start",
    source: { file: "getting-started.md" },
    title: "Getting started",
    summary: "Install exuvia, build a three-node graph, put a view on it, and turn on the agent.",
  },
  {
    slug: "agent-setup",
    group: "Start",
    source: { doc: AGENT_SETUP },
    summary: "A prompt to paste into Claude Code, Cursor or any coding agent: it installs exuvia, starts the workbench and connects itself to the graph.",
  },
  {
    slug: "videos",
    group: "Start",
    source: { videos: true },
    title: "Videos",
    summary: "Every exuvia video in one place: short walkthroughs recorded in the real app, from a two-minute overview to deploying a hub.",
  },
  {
    slug: "nodes",
    group: "Data pipelines",
    source: { doc: "nodes.md" },
    summary: "Python and SQL node files, dependencies, shared helpers, the Data tab for querying across tables, and calling models from node code with exuvia.llm.",
  },
  {
    slug: "packages",
    group: "Data pipelines",
    source: { doc: "packages.md" },
    summary: "The packages nodes import, listed in the project's pyproject.toml, private package indexes included.",
  },
  {
    slug: "run-parameters",
    group: "Data pipelines",
    source: { doc: "run-parameters.md" },
    summary: "Declare run parameters, keep one output per value, and replay date ranges.",
  },
  {
    slug: "partitioned-nodes",
    group: "Data pipelines",
    source: { doc: "partitioned-nodes.md" },
    title: "Partitioned nodes",
    summary: "Nodes whose runs add, replace or merge by key into a day (or any partition) of one output: daily runs, backfills and corrections without rewriting the history.",
  },
  {
    slug: "keys",
    group: "Data pipelines",
    source: { doc: "keys.md" },
    title: "Keys",
    summary: "Declare the columns that identify a row, and a run that would store a duplicate or a null key fails instead.",
  },
  {
    slug: "state",
    group: "Data pipelines",
    source: { doc: "state.md" },
    title: "State",
    summary: "A cursor, a short work queue or when each item was last fetched, kept by exuvia.state() and saved only when the run succeeds.",
  },
  {
    slug: "progress",
    group: "Data pipelines",
    source: { doc: "progress.md" },
    title: "Progress",
    summary: "Report structured in-node progress with exuvia.progress() for views and the workbench, out-of-band across local and remote execution.",
  },
  {
    slug: "files",
    group: "Connecting data",
    source: { doc: "files.md" },
    title: "Files",
    summary: "Drop PDFs, spreadsheets and documents on the workbench: kept once per project with their versions, read as tables, searched by page, and read again only when they change.",
  },
  {
    slug: "editable-tables",
    group: "Connecting data",
    source: { doc: "editable-tables.md" },
    title: "Editable tables",
    summary: "Small tables people fill in: labels, review status, notes and corrections, declared in a node, edited in the workbench or inside an app with undo and history, shareable with non-editors, and read by SQL, Python and views as any output.",
  },
  {
    slug: "data-sources",
    group: "Connecting data",
    source: { doc: "data-sources.md" },
    title: "Data sources",
    summary: "Browse Public S3, Hugging Face, BigQuery, Google Sheets, Iceberg REST, ClickHouse and OAuth accounts in Data, install custom JSON catalogs, and bypass storage on big tables with -- store: view.",
  },
  {
    slug: "attach",
    group: "Connecting data",
    source: { doc: "attach.md" },
    title: "Attach",
    summary: "A SQL node reads Postgres, MySQL, SQLite, DuckDB files, Iceberg and DuckLake catalogs, or custom Python connectors, read-only and with secrets kept out of the file.",
  },
  {
    slug: "push-nodes",
    group: "Connecting data",
    source: { doc: "push-nodes.md" },
    title: "Push nodes",
    summary: "Data only one desktop has, such as a licensed terminal's or another process's results: pushed to the hub from that machine, then cascaded like any output.",
  },
  {
    slug: "document-search",
    group: "Connecting data",
    source: { doc: "document-search.md" },
    title: "Document search and RAG",
    summary: "Search PDFs and reports by meaning, and answer questions with the page each answer came from: reading, embedding, searching in SQL and an app to ask from.",
  },
  {
    slug: "deep-research",
    group: "Connecting data",
    source: { doc: "deep-research.md" },
    title: "Deep research",
    summary: "Research by models that you can rerun and check: when a graph of small research agents is worth building, when a single agent does better, and what one measured comparison of the two cost.",
  },
  {
    slug: "environment",
    group: "Connecting data",
    source: { doc: "environment.md" },
    title: "Environment and secrets",
    summary: "API keys, tokens and settings for your nodes: set in the workbench, kept out of code and masked in run logs, and shared by a hub group with its projects.",
  },
  {
    slug: "canvas",
    group: "Building apps",
    source: { doc: "canvas.md" },
    title: "The canvas",
    summary: "Reading a big graph: stages that fold into one card, views drawn with what they read, lineage, what is running now, and a Notebook layout that reads the graph top to bottom.",
  },
  {
    slug: "views",
    group: "Building apps",
    source: { doc: "views.md" },
    summary: "Your own interface over node outputs, written as front-end code: React and TypeScript files in a sandbox, with editable tables, embedded view chat, links into the project, declared actions, and the agent checking how it renders.",
  },
  {
    slug: "view-chat",
    group: "Building apps",
    source: { doc: "view-chat.md" },
    summary: "Give a view a chat with the agent that is part of its own design: useAgent() has the messages and a way to ask, answers come with charts and tables, and it only reads, whoever asks.",
  },
  {
    slug: "publish-views",
    group: "Building apps",
    source: { doc: "publish-views.md" },
    title: "Static / edge publishing",
    summary: "Turn a view into a folder of static files for Cloudflare, Cloud Run or any CDN, with pre-materialized SQL, data-only refreshes, and DuckDB-WASM or origin fallback. Or publish the whole workbench, read-only.",
  },
  {
    slug: "live-nodes",
    group: "Building apps",
    source: { doc: "live-nodes.md" },
    title: "Live nodes",
    summary: "Nodes that re-run whenever a view that reads them opens: the view shows what it has at once, then updates.",
  },
  {
    slug: "documents",
    group: "Building apps",
    source: { doc: "documents.md" },
    title: "Documents",
    summary: "A README, a plan, a decision log and notes kept with the project: the Docs tab, links into the graph, versions, and the agent's tools for them.",
  },
  {
    slug: "downloads",
    group: "Building apps",
    source: { doc: "downloads.md" },
    summary: "Save any table as CSV, Excel, Parquet or JSON, and the project's code as a zip.",
  },
  {
    slug: "agent",
    group: "AI and agents",
    source: { doc: "agent.md" },
    summary: "The agent's tools, model providers, project notes, sessions, and outside MCP servers for it to use.",
  },
  {
    slug: "mcp",
    group: "AI and agents",
    source: { doc: "mcp.md" },
    title: "MCP",
    summary: "Give Claude Code, Cursor or any MCP client the agent's tools with live workbench feedback, or call them with exuvia tool when MCP won't connect.",
  },
  {
    slug: "timeline",
    group: "Automation and delivery",
    source: { doc: "timeline.md" },
    title: "Timeline",
    summary: "Nodes post Markdown with exuvia.post, each with a view pinned to the data it showed then: the Timeline tab, who sees what, and the agent's read_timeline.",
  },
  {
    slug: "node-email",
    group: "Automation and delivery",
    source: { doc: "node-email.md" },
    title: "Email from nodes",
    summary: "Nodes email Markdown reports with exuvia.email: tables, charts and pictures of views drawn by a headless browser, attachments, who gets it from a scheduled run or a test, and what became of each email.",
  },
  {
    slug: "publishing",
    group: "Automation and delivery",
    source: { doc: "publishing.md" },
    title: "Publishing",
    summary: "Keep an Iceberg, Postgres or ClickHouse table up to date from a node: each run sends only the partitions whose rows changed, with the credentials kept out of node code.",
  },
  {
    slug: "deploy-free",
    group: "Deployment and administration",
    source: { doc: "deploy-free.md" },
    title: "Deploy free",
    summary: "Host a live, scheduled public data app with no server: GitHub Actions runs the pipeline, Cloudflare serves the app. The two files, the two secrets, and what the free tiers leave out.",
  },
  {
    slug: "deploying",
    group: "Deployment and administration",
    source: { doc: "deploying.md" },
    summary: "The published image, Compose, Swarm (with isolated executors) and Kubernetes hubs, native OIDC and proxy auth, signing-proxy S3 storage, SMTP email, and every environment variable.",
  },
  {
    slug: "hub",
    group: "Deployment and administration",
    source: { doc: "hub.md" },
    title: "Hub",
    summary: "Serve every project under one directory from a single process, shared with people, grouped into folders, backed up to git, with views as apps, presence, locked projects, and read-only data API keys.",
  },
  {
    slug: "isolation",
    group: "Deployment and administration",
    source: { doc: "isolation.md" },
    summary: "Keep projects on a shared hub apart: worker pools of their own, what is checked at each run, where everything runs, and what you still trust.",
  },
  {
    slug: "storage",
    group: "Deployment and administration",
    source: { doc: "storage.md" },
    title: "Storage",
    summary: "Every run's output kept as Parquet, on disk or in your bucket: histories that grow, keys, compaction, and SQL over all of it.",
  },
  {
    slug: "records",
    group: "Deployment and administration",
    source: { doc: "records.md" },
    title: "Records",
    summary: "Where run history, schedules, sessions and code revisions are stored.",
  },
  {
    slug: "command-line",
    group: "Reference",
    source: { doc: "command-line.md" },
    summary: "Every exuvia command, running a project without the UI in CI or from cron, and updating exuvia.",
  },
  {
    slug: "http-api",
    group: "Reference",
    source: { doc: "http-api.md" },
    title: "HTTP API",
    summary: "Every route the UI uses, plus Arrow streams and stored Parquet files.",
  },
  {
    slug: "architecture",
    group: "Reference",
    source: { doc: "architecture.md" },
    title: "Architecture",
    summary: "The stateful control plane, stateless executors, and the executor protocol.",
  },
  {
    slug: "execution-model",
    group: "Reference",
    source: { doc: "execution-model.md" },
    summary: "Content-addressed outputs, derived freshness, schedules, cascade, every version of the code, tags, and the history mirrored or backed up to git.",
  },
];

type Figure = {
  /** A screenshot in src/assets/shots/, without `.png`. */
  shot: string;
  /** The figure goes after the paragraph, list or heading whose first line starts with this. */
  after: string;
  alt: string;
  caption: string;
};

/**
 * Screenshots in README pages, by page slug. The build fails when a figure's
 * `after` text is no longer in its section, or its screenshot is missing.
 * In the tutorial the same thing is `![alt](shot:<name> "caption")`.
 */
const FIGURES: Record<string, Figure[]> = {
  nodes: [
    {
      shot: "data",
      after: "Download then saves the rows shown",
      alt: "rolling_vol's Data tab after a prompt filter: the words AAPL, MSFT and NVDA since July 2026 in the box, the SQL condition the model wrote under it, the chart drawing those three tickers since July, and 384 of 3,984 rows.",
      caption: "A filter in words. The model writes the SQL condition, shown under the box, and the chart and the rows follow it.",
    },
    {
      shot: "data-tab",
      after: "**Data**, in the project's bar",
      alt: "The project's Data tab: the example's six tables, Public data and Connections & OAuth catalogs, and a query named Volatility by sector down the left, and on the right that query averaging 20-day volatility by sector and date over rolling_vol and universe with its rows under it.",
      caption: "The Data tab. Every table the graph builds, external data sources, and a query of your own over local tables.",
    },
    {
      shot: "data-table",
      after: "- **A query** is any DuckDB statement",
      alt: "rolling_vol's page in the Data tab: built from returns and read by sector_summary and vol_alerts, its chart and rows, and down the right its columns, with each column's type, least and greatest value and size on disk.",
      caption: "A table's page: what it is built from and what reads it, its rows, and its columns as its Parquet footers describe them.",
    },
    {
      shot: "files",
      after: "The workbench's side panel has three tabs",
      alt: "The Code tab of the side panel: nodes/, lib/ and views/vol_board/ as one tree. lib/stats.py is open in place of the graph, used by rolling_vol.",
      caption: "The Code tab, with a helper picked. It opens in place of the graph, with the nodes that import it.",
    },
  ],
  files: [
    {
      shot: "folder",
      after: "Folders are at the top of the **Data** tab",
      alt: "The folder contracts in the Data tab: its files with their length, size and when they were added, one of them on its second version, read by contracts_text and freight_rates.",
      caption: "A folder's page: its files and their versions, what reads it, and a search over what the files say.",
    },
  ],
  "data-sources": [
    {
      shot: "data-sources",
      after: "Reach the full-width explorer from the **Data** tab's left rail",
      alt: "The Data tab showing Public S3 & Open Data under Public data: the left rail lists Tables, Public data, Connections & OAuth and Your queries; the main pane previews 20 live rows of open.media.netflix_top_10 with its DuckDB column types, a Bypass storage (-- store: view) switch, Copy SQL and a Create view node button.",
      caption: "Data sources in the Data tab: live preview of a public S3 Parquet table with one-click view node creation (-- store: view).",
    },
  ],
  canvas: [
    {
      shot: "notebook",
      after: "Graph mode has two layouts",
      alt: "The Notebook layout of the example project: its contents down the left, with the Ingest, Features and Reports stages over their nodes, and rolling_vol's cell open with its chart over its rows, the filter box and the column insights. The inspector on the right shows rolling_vol's code.",
      caption: "The notebook: the same graph read top to bottom, with its contents down the left.",
    },
  ],
  documents: [
    {
      shot: "docs-tab",
      after: "- **In the workbench** they have a mode of their own",
      alt: "The Docs tab of the example project: README and docs/plan.md down the left, and the rendered Markets monitor README on the right with live links to nodes, views and other documents, a schedule table, and a rendered formula.",
      caption: "The Docs tab. A project README and working plan rendered beside the graph, with live links into nodes and views.",
    },
  ],
  timeline: [
    {
      shot: "timeline",
      after: "- **The Timeline mode**",
      alt: "The Timeline tab of the example project: vol_alerts posted that a ticker is above its volatility threshold, with the Volatility board view embedded underneath, pinned to the exact outputs and view code from that run.",
      caption: "The Timeline tab. A node's Markdown finding beside the Volatility board pinned to the exact outputs of that run.",
    },
  ],
  storage: [
    {
      shot: "storage",
      after: "**Storage**",
      alt: "The Storage page of the example project: every node's outputs on disk, the current one and those kept from earlier runs, with rows and compression; the Parquet files' rows, row groups and codecs; the partitioned prices output against its compaction limit; and the records' counts of runs and code versions.",
      caption: "Storage: outputs by node, current and earlier, with Parquet compression and compaction.",
    },
  ],
  packages: [
    {
      shot: "packages",
      after: "**Adding a package in the workbench.**",
      alt: "The Packages dialog over the workbench: a field to add packages, scipy installed, and buttons to edit pyproject.toml and show the install log.",
      caption: "Packages, from the project's Settings page: scipy added and installed for this project alone.",
    },
  ],
  views: [
    {
      shot: "views",
      after: "A **view** is custom UI over node outputs",
      alt: "A view named Volatility board: summary tiles, a table of sectors ranked by average volatility, and a line chart for the selected sector.",
      caption: "The example project's view, Volatility board. It reads sector_summary, rolling_vol and universe, and nothing else.",
    },
    {
      shot: "view-code",
      after: "The view's **Code** tab lists its files",
      alt: "The Code tab of the Volatility board view: its five files on the left, App.tsx open in the editor with useTable and useQuery calls.",
      caption: "A view's Code tab: its files, edited in place, with a History button for the one that is open.",
    },
  ],
  downloads: [
    {
      shot: "downloads",
      after: "Anything you can see in the workbench you can save as a file.",
      alt: "The Data tab of rolling_vol, with the Download menu open under it: CSV, Excel, Parquet and JSON, each with what it is for.",
      caption: "Every row of a node's output, in the format the next tool wants.",
    },
  ],
  agent: [
    {
      shot: "agent",
      after: "The agent runs a tool loop over the live workspace",
      alt: "The workbench after an agent turn. The agent panel shows the request, its tool calls folded under set_stage, then a summary of the node it made. The new drawdown node is selected in its stage on the canvas, with its chart over 4,040 rows.",
      caption: "Asked for a drawdown node, the agent wrote it, ran it, put it in its stage, and said what it made.",
    },
  ],
  "execution-model": [
    {
      shot: "history",
      after: "Each lists the revisions newest first",
      alt: "The History tab of rolling_vol: two revisions, the newer one saved from the workbench, and a diff against the version before it that swaps an inline rolling standard deviation for an import from lib.stats.",
      caption: "A node's History tab, showing what one save changed. Restore makes a version current again.",
    },
  ],
  hub: [
    {
      shot: "hub",
      after: "`exuvia hub <dir>` serves every project under one directory",
      alt: "The hub's home page: its left nav with Home and the projects, a Risk group open as a folder on Credit risk above Customer churn and Markets, which are in no group; then the project worked on most recently, all three projects, each with its node count, owner, who can open it and its group, and Groups under them, with Risk.",
      caption: "The hub's home page, for a signed-in person: their own project and two shared with them, one in a group.",
    },
    {
      shot: "share",
      after: "Each project on a hub is one workflow, and it is shared the way a document",
      alt: "The Share dialog for the Markets project: a request for edit access with a note, the people with access and their roles, general access set to only people added here, and the address that opens a view as an app.",
      caption: "The Share dialog: an access request to answer, people and their roles, general access, and a view opened as an app.",
    },
    {
      shot: "data-keys",
      after: "Views show a project's data inside exuvia.",
      alt: "The Data API keys dialog showing a newly created read-only key scoped to Markets, alongside a ready-to-paste prompt for coding agents and a curl example.",
      caption: "Data API keys: create a read-only key scoped to chosen projects, with a ready prompt for a coding agent.",
    },
    {
      shot: "admin-keys",
      after: "- **Counted.** Each key's requests are counted by day",
      alt: "The hub Admin page's API keys section: total keys, requests today and over 30 days, failed or turned-away counts, and a table of every key on the hub with its owner, projects, usage and revoke button.",
      caption: "Admin API keys: every data API key on the hub, whose it is, what it reads, and its daily request counts.",
    },
  ],
};

type PageVideo = {
  video: VideoName;
  caption: string;
};

/**
 * Videos on README pages, by page slug, shown near the top: after the
 * section's first paragraph, or above it when that paragraph is long (over
 * ten lines) or leads into what follows (it is not prose, or it ends with a
 * colon). Several videos on one page sit side by side. The README itself
 * stays text, like FIGURES; the page's Markdown for agents gets links to the
 * videos. In the tutorial the same thing is `![title](video:<name> "caption")`.
 */
const PAGE_VIDEOS: Record<string, PageVideo[]> = {
  "agent-setup": [
    { video: "own-agent", caption: "One prompt, and Claude Code sets exuvia up. Then ask for something, and watch it build in the graph." },
  ],
  mcp: [
    { video: "own-agent", caption: "Claude Code sets exuvia up from one prompt, builds with its tools, and has them again in the next session." },
  ],
  "deep-research": [
    { video: "privacy-laws", caption: "From what exuvia is to research on fifty states that you can check, correct and run again, and when one AI agent is enough." },
  ],
  "data-sources": [
    { video: "nyc-taxi", caption: "New York's public taxi records, read by seventeen SQL and Python files and drawn as a city with no map under it." },
    { video: "climate-warming", caption: "NOAA's temperature record since 1850, fetched by eleven Python and SQL files and drawn as a globe on a page with no server." },
  ],
  canvas: [
    { video: "exploring-data", caption: "Six thousand rides in one table: sort, filter, pick rows on the chart, write a query, or say what you want in plain words." },
  ],
  "editable-tables": [
    { video: "editable-tables", caption: "Fill in a small shop's decisions, correct a cost, paste the rest from a spreadsheet, and watch the chart follow. Then someone who only has the app answers there, and two people change one row." },
  ],
  downloads: [
    { video: "exploring-data", caption: "What's in a node's table, from sorting and filters to SQL, with a download of just the rows you picked." },
  ],
  views: [
    { video: "views", caption: "The agent writes a view, you change its code by hand, and one line in a node keeps its number current. Then it opens as an app." },
    { video: "ask-why", caption: "Pick a region, ask why it grew, and the agent answers for what you picked: one line in the view's code tells it." },
  ],
  "view-chat": [
    { video: "view-chat", caption: "A shop's page with its own assistant: what it answers, the hook and the component behind it, and a viewer asking the owner for it." },
  ],
  documents: [
    { video: "project-docs", caption: "A README and a plan that link into the graph, a page of your own, and an agent that writes your decisions down." },
  ],
  timeline: [
    { video: "timeline", caption: "A node that posts when something happens, with a board pinned to that day, and an agent that reads the posts for you." },
  ],
  "run-parameters": [
    { video: "schedules", caption: "A node on a schedule, a run for any day you pick, and two weeks of missed days replayed in one go." },
  ],
  "partitioned-nodes": [
    { video: "schedules", caption: "A node that gets only the days it doesn't have yet, on a schedule, and two weeks replayed in one go." },
    { video: "sec-research", caption: "144 annual reports kept by filing day, so that a run downloads and reads only the new ones." },
  ],
  "execution-model": [
    { video: "history", caption: "Every save is kept, a tag names a version you can go back to, and one command brings it all into git." },
  ],
  agent: [
    { video: "ask-why", caption: "Ask about the view you are looking at: the answer comes with a chart, its rows and its query, and the chat can show the view itself." },
  ],
  "deploy-free": [
    { video: "deploy-free", caption: "The earthquake app from Getting started, put online with one command and refreshed every morning." },
  ],
  deploying: [
    { video: "deploy-hub", caption: "A hub from one Compose file: start it with Docker, make a project, then have people sign in as themselves." },
  ],
  hub: [
    { video: "deploy-hub", caption: "Start a hub with Docker Compose." },
    { video: "team", caption: "Ben asks for a project, Ana says yes, and a group shares its projects and a key." },
    { video: "fork", caption: "Take a copy of someone's project, and make it yours without touching theirs." },
    { video: "data-api", caption: "Read a hub's data from your own apps." },
  ],
  "http-api": [
    { video: "data-api", caption: "One key that can only read: SQL over HTTP, a table in Python, and nothing to download until the data changes." },
  ],
};

/** A section's Markdown with its PAGE_VIDEOS written in as `video:` images, in one paragraph. */
function withVideos(slug: string, markdown: string): string {
  const videos = PAGE_VIDEOS[slug];
  if (!videos) return markdown;
  for (const { video, caption } of videos) {
    if (!isVideoName(video)) throw new Error(`PAGE_VIDEOS in site/src/lib/docs.ts: "${slug}" shows ${video}, which is not in VIDEOS.`);
    if (/["\]]/.test(caption)) throw new Error(`PAGE_VIDEOS in site/src/lib/docs.ts: the ${video} caption can't hold " or ].`);
  }
  const block = videos.map(({ video, caption }) => `![${VIDEOS[video].title}](video:${video} "${caption}")`).join("\n");
  const lines = markdown.split("\n");
  let start = 0;
  while (start < lines.length && lines[start].trim() === "") start++;
  let end = start;
  while (end < lines.length && lines[end].trim() !== "") end++;
  const first = lines.slice(start, end).join(" ").trim();
  const prose = /^[\p{L}`*"[(]/u.test(first) && !/^[-*] /.test(first) && !first.endsWith(":") && end - start <= 10;
  const at = prose ? end : start;
  lines.splice(at, 0, ...(prose ? ["", block] : [block, ""]));
  return lines.join("\n");
}

const SHOTS_DIR = path.join(process.cwd(), "src", "assets", "shots");
const SHOT_IMAGE = /^!\[([^\]]*)\]\(shot:([\w-]+) "([^"]*)"\)$/;

/** A section's Markdown with its FIGURES written in as `shot:` images. */
function withFigures(slug: string, markdown: string): string {
  const lines = markdown.split("\n");
  for (const figure of FIGURES[slug] ?? []) {
    let fenced = false;
    const start = lines.findIndex((line) => {
      if (line.trimStart().startsWith("```")) fenced = !fenced;
      return !fenced && line.startsWith(figure.after);
    });
    if (start < 0) {
      throw new Error(`FIGURES in site/src/lib/docs.ts: the "${slug}" page has no paragraph starting "${figure.after}".`);
    }
    let end = start + 1;
    while (end < lines.length && lines[end].trim() !== "") end++;
    if (/["\]]/.test(figure.alt + figure.caption)) {
      throw new Error(`FIGURES in site/src/lib/docs.ts: the ${figure.shot} figure's alt and caption can't hold " or ].`);
    }
    lines.splice(end, 0, "", `![${figure.alt}](shot:${figure.shot} "${figure.caption}")`);
  }
  return lines.join("\n");
}

const VIDEO_IMAGE = /^!\[([^\]]*)\]\(video:([\w-]+) "([^"]*)"\)$/;

/** A `video:` image as the docs page shows it. The page puts the player in place of the `data-video-name` div.
 * On the Videos page each figure has the video's name as its id, so /docs/videos/#<name> goes to it. */
function videoFigure(slug: string, name: string, caption: string, small = false): string {
  if (!isVideoName(name)) throw new Error(`"${slug}" shows the video ${name}, which is not in VIDEOS in src/lib/videos.ts.`);
  const size = small ? ` data-video-size="small"` : "";
  const id = slug === "videos" ? ` id="${name}"` : "";
  return `<figure class="video-figure"${id}><div data-video-name="${name}"${size}></div><figcaption>${caption}</figcaption></figure>\n`;
}

/**
 * The Videos page's Markdown, from VIDEOS in src/lib/videos.ts: a video that
 * walks through no docs page (the overview) on top, full width, then the rest
 * under the docs group of the page each one walks through, two to a row.
 * Each caption links to that page.
 */
function videosMarkdown(docHeadings: Map<string, string>): string {
  const videos = videoList();
  const caption = (summary: string) => {
    if (/["\]]/.test(summary)) throw new Error(`VIDEOS in site/src/lib/videos.ts: a summary can't hold " or ].`);
    return summary;
  };
  const line = (name: VideoName, text: string) => `![${VIDEOS[name].title}](video:${name} "${text}")`;
  const parts = [
    "Featured films, then short walkthroughs and behind-the-scenes films of exuvia, each a few minutes long and recorded in the real app. " +
      "Each walkthrough also plays on the docs page it is about, linked under it. " +
      `They are on YouTube too, on the [@exuvia_run](${CHANNEL}) channel.`,
    ...videos.filter(([, v]) => !v.docs).map(([name, v]) => line(name, caption(v.summary))),
  ];
  const pages = new Map(PAGES.map((p) => [p.slug, p]));
  for (const group of GROUPS) {
    const shown = videos.filter(([, v]) => v.docs && pages.get(v.docs)?.group === group);
    if (!shown.length) continue;
    parts.push(`## ${group}`);
    parts.push(
      shown
        .map(([name, v]) => {
          const page = pages.get(v.docs!)!;
          const title = page.title ?? ("doc" in page.source ? docHeadings.get(page.source.doc) : undefined) ?? page.slug;
          return line(name, `${caption(v.summary)} On [${title}](/docs/${page.slug}/).`);
        })
        .join("\n"),
    );
  }
  for (const [name, v] of videos) {
    if (v.docs && !pages.has(v.docs)) {
      throw new Error(`VIDEOS in site/src/lib/videos.ts: ${name} walks through the docs page "${v.docs}", which does not exist.`);
    }
  }
  return parts.join("\n\n") + "\n";
}

/** A paragraph that is only `video:` images, one a line, or null. Two or more sit side by side;
 * on the Videos page, two to a row (`.video-grid`). */
function videoParagraph(slug: string, raw: string, inline: (text: string) => string): string | null {
  const lines = raw.trim().split("\n").map((line) => line.trim());
  const videos = lines.map((line) => VIDEO_IMAGE.exec(line));
  if (!videos.every((v) => v)) return null;
  const small = videos.length > 1;
  const figures = videos.map((v) => videoFigure(slug, v![2], inline(v![3]), small)).join("");
  const grid = slug === "videos" || videos.length >= 4 ? " video-grid" : "";
  return small ? `<div class="video-row${grid}">\n${figures}</div>\n` : figures;
}

/** A `shot:` image as the docs page shows it. The page puts the real image in place of the `data-shot` one. */
function shotFigure(slug: string, name: string, alt: string, caption: string): string {
  if (!existsSync(path.join(SHOTS_DIR, `${name}.png`))) {
    throw new Error(`"${slug}" shows the screenshot ${name}, but src/assets/shots/${name}.png does not exist.`);
  }
  return `<figure class="shot"><img data-shot="${name}" alt="${alt}"><figcaption>${caption}</figcaption></figure>\n`;
}

/**
 * A place on a page that can be linked to. The docs open most paragraphs and
 * list items with a few words in bold that name what follows, so those
 * lead-ins (`lead`) are places too: a long section with no headings still has
 * an outline, and the search can go to the passage. `level` counts from 0,
 * the page's own top level. `at` is where it starts in the page's plain text,
 * so that the search can tell which place a passage is in.
 */
export type TocEntry = { id: string; text: string; level: number; lead: boolean; at?: number };

export type DocPage = {
  slug: string;
  group: DocGroup;
  title: string;
  summary: string;
  html: string;
  toc: TocEntry[];
  /** The pages this one links to, and the pages that link to it, by slug and in the docs' order.
   * The Videos page is on neither list: it links to every page it has a video of. */
  linksTo: string[];
  linkedFrom: string[];
  /** Minutes to read it, at 220 words a minute. */
  minutes: number;
  /** Where its text is edited, on GitHub. */
  source: string;
  /** Plain text for the search index. */
  text: string;
  /** The page as standalone Markdown for agents, served at /docs/<slug>.md. */
  markdown: string;
};

const SITE_ROOT = process.cwd();
const REPO_DOCS_DIR = path.join(SITE_ROOT, "..", "docs");

/**
 * A heading's anchor, by GitHub's rule (which PyPI follows too), so a link
 * works on GitHub and on this site: lower case, punctuation dropped (letters,
 * digits, `_` and `-` stay), and each space a hyphen. "Embedding / using it"
 * is `embedding--using-it`.
 */
function slugify(text: string): string {
  return text
    .trim()
    .toLowerCase()
    .replace(/[^\p{L}\p{M}\p{N}\p{Pc} -]/gu, "")
    .replace(/ /g, "-");
}

/**
 * The site's earlier rule, which collapsed runs of spaces and dropped `_`
 * ("embedding-using-it"). Links written that way still resolve.
 */
function legacySlug(text: string): string {
  return text
    .toLowerCase()
    .replace(/[^\p{L}\p{N}\s-]/gu, "")
    .trim()
    .replace(/\s+/g, "-");
}

type RepoDoc = { heading: string; body: string };

/** Reads every top-level `docs/*.md` file (excluding subdirectories like `docs/design/`). */
function repoDocs(): Map<string, RepoDoc> {
  const docs = new Map<string, RepoDoc>();
  for (const entry of readdirSync(REPO_DOCS_DIR, { withFileTypes: true })) {
    if (!entry.isFile() || !entry.name.endsWith(".md")) continue;
    const raw = readFileSync(path.join(REPO_DOCS_DIR, entry.name), "utf8").replace(/\r\n/g, "\n");
    const m = /^# (.+?)\s*\n+([\s\S]*)$/.exec(raw);
    if (!m) throw new Error(`docs/${entry.name} must start with a "# Heading" line.`);
    docs.set(entry.name, { heading: m[1], body: m[2].trim() });
  }
  return docs;
}

/** A `docs/*.md` file's body, or one `## ` subsection of it. */
function docText(file: string, subheading?: string): string {
  const raw = readFileSync(path.join(REPO_DOCS_DIR, file), "utf8").replace(/\r\n/g, "\n");
  let text = raw.replace(/^# .+?\n+/, "");
  if (subheading) {
    const lines = text.split("\n");
    const start = lines.findIndex((line) => line.trimEnd() === `## ${subheading}`);
    text = start < 0 ? "" : lines.slice(start + 1).join("\n").split(/^## /m)[0];
  }
  return text;
}

/** The first ```text block of a docs file (`file` unset), or its ```text file=<file> block. */
function textBlock(doc: string, subheading?: string, file?: string): string {
  const where = subheading ? `docs/${doc} > "## ${subheading}"` : `docs/${doc}`;
  const info = file ? `text file=${file}` : "text";
  const open = info.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const block = new RegExp(`^\`\`\`${open}\n([\\s\\S]*?)\n\`\`\`$`, "m").exec(docText(doc, subheading));
  if (!block) throw new Error(`${where} has no \`\`\`${info} block.`);
  return block[1];
}

/**
 * The setup prompt people paste into their coding agent, read from
 * docs/agent-setup.md so the landing page and the docs page show one text.
 */
export function agentSetupPrompt(): string {
  checkPrompt(textBlock(AGENT_SETUP, "If your network blocks exuvia.run"), true);
  return checkPrompt(textBlock(AGENT_SETUP));
}

/** The same for a team's hub: /agents.md has the agent ask where it goes, and sends it to that target's steps. */
export function agentHubPrompt(): string {
  return checkPrompt(`Fetch ${SITE}/agents.md and set up a team hub.`);
}

/** The prompt that has an agent deploy a hub to a server or cluster, read from docs/deploying.md. */
export function agentDeployPrompt(): string {
  const prompt = checkPrompt(textBlock(DEPLOY.doc, DEPLOY.subheading), true);
  // The landing page fills in the reader's hostname and target by swapping these.
  if (!prompt.includes(EXAMPLE_HOSTNAME) || !prompt.includes(`${RAW}/agent/deploy/${DEPLOY_TARGETS[0].id}.txt`)) {
    throw new Error(
      `The deploy prompt in docs/${DEPLOY.doc} must name the host ${EXAMPLE_HOSTNAME} and ` +
        `${RAW}/agent/deploy/${DEPLOY_TARGETS[0].id}.txt: the landing page replaces them.`,
    );
  }
  return prompt;
}

export type AgentFile = { path: string; text: string };

/**
 * The steps the prompts send an agent to, as plain text files under /agent/:
 * the setup steps as written, and the deploy steps once per target. The
 * prompts fetch them from the repository's copy (checkAgentMirror); the site
 * serves them too, for copies of the prompt that name exuvia.run.
 */
export function agentFiles(): AgentFile[] {
  const deploy = textBlock(DEPLOY.doc, DEPLOY.subheading, "agent/deploy/<target>.txt");
  return [
    { path: "/agent/setup.txt", text: textBlock(AGENT_SETUP, undefined, "agent/setup.txt") + "\n" },
    ...DEPLOY_TARGETS.map((target) => ({
      path: `/agent/deploy/${target.id}.txt`,
      text: stepsFor(deploy, target.label).replaceAll("<target>", target.name) + "\n",
    })),
  ];
}

/**
 * The repository's copy of the agent files, under `agent/` at its root: what
 * the prompts fetch, from raw.githubusercontent.com/rlancer/exuvia/main/agent/.
 * The build fails when the copy differs from what the docs make;
 * `bun run agent-mirror` rewrites it.
 */
export function checkAgentMirror(files: AgentFile[]): void {
  const dir = path.join(SITE_ROOT, "..", "agent");
  const write = process.env.AGENT_MIRROR === "write";
  const want = new Map(files.map((f) => [f.path.replace(/^\/agent\//, ""), f.text]));
  const have = new Map<string, string>();
  const walk = (rel: string) => {
    const at = path.join(dir, rel);
    if (!existsSync(at)) return;
    for (const entry of readdirSync(at, { withFileTypes: true })) {
      const name = rel ? `${rel}/${entry.name}` : entry.name;
      if (entry.isDirectory()) walk(name);
      else if (name.endsWith(".txt")) have.set(name, readFileSync(path.join(dir, name), "utf8"));
    }
  };
  walk("");
  const stale = [
    ...[...want].filter(([name, text]) => have.get(name) !== text).map(([name]) => name),
    ...[...have.keys()].filter((name) => !want.has(name)),
  ];
  if (!stale.length) return;
  if (!write) {
    throw new Error(
      `agent/ at the repository root is out of date with docs/ (${stale.join(", ")}): ` +
        "run `bun run agent-mirror` in site/ and commit agent/.",
    );
  }
  for (const name of stale) {
    const at = path.join(dir, name);
    if (!want.has(name)) throw new Error(`agent/${name} is not made by docs/ any more: delete it by hand.`);
    mkdirSync(path.dirname(at), { recursive: true });
    writeFileSync(at, want.get(name)!);
  }
}

/**
 * Fails the build when a prompt sends the agent to an agent file the build does
 * not make, or to none; `mirror`: it has to be the repository's copy.
 */
function checkPrompt(prompt: string, mirror = false): string {
  const made = new Set([
    "/agents.md",
    "/agent/setup.txt",
    ...DEPLOY_TARGETS.map((t) => `/agent/deploy/${t.id}.txt`),
  ]);
  for (const base of [SITE, RAW]) {
    const at = base.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    for (const m of prompt.matchAll(new RegExp(`${at}(/\\S*)`, "g"))) {
      if (base === RAW && !m[1].startsWith("/agent/")) continue;
      if (!made.has(m[1])) throw new Error(`An agent prompt links to ${m[0]}, which the build does not make.`);
    }
  }
  if (mirror && ![...made].some((file) => prompt.includes(`${RAW}${file}`))) {
    throw new Error("This agent prompt must fetch its steps from the repository's copy (RAW in lib/project.ts).");
  }
  if (![...made].some((file) => prompt.includes(`${RAW}${file}`) || prompt.includes(`${SITE}${file}`))) {
    throw new Error("An agent prompt must name the page or the file that has its steps.");
  }
  return prompt;
}

const TARGET_ITEM = /^( +)- ((?:Compose|Swarm|Kubernetes)(?:(?:, | and )(?:Compose|Swarm|Kubernetes))*): (.*)$/;

/**
 * One target's copy of the deploy steps. A list item that starts with target
 * names (`- Compose: …`, `- Compose and Swarm: …`) belongs to those targets:
 * the others' items are dropped, and the target's own loses its label and
 * becomes a plain line of its step. Every run of such items has to cover each
 * target exactly once, so a step can't leave one out by mistake.
 */
function stepsFor(steps: string, label: string): string {
  const lines = steps.split("\n");
  const out: string[] = [];
  let run: string[] = [];
  const closeRun = (where: string) => {
    if (!run.length) return;
    for (const t of DEPLOY_TARGETS) {
      const n = run.filter((l) => l === t.label).length;
      if (n !== 1) {
        throw new Error(`The deploy steps in docs/${DEPLOY.doc} name ${t.label} ${n} times in the items before "${where}".`);
      }
    }
    run = [];
  };
  for (let i = 0; i < lines.length; ) {
    const m = TARGET_ITEM.exec(lines[i]);
    if (!m) {
      closeRun(lines[i].trim());
      out.push(lines[i++]);
      continue;
    }
    const [, indent, names, first] = m;
    const labels = names.split(/, | and /);
    run.push(...labels);
    const body = [indent + first];
    for (i++; i < lines.length && lines[i].trim() && lines[i].search(/\S/) > indent.length; i++) {
      body.push(lines[i].replace(/^  /, ""));
    }
    if (labels.includes(label)) out.push(...body);
  }
  closeRun("the end");
  return out.join("\n");
}

/**
 * Resolves a relative Markdown link inside `docs/*.md` (e.g. `hub.md#data-api`,
 * `nodes.md`, `../CONTRIBUTING.md`) to either a `/docs/<slug>/` path or an
 * external GitHub URL. Returns null if `href` is not a relative `.md` link.
 */
function resolveRelativeMd(
  href: string,
  fromSlug: string,
  docToSlug: Map<string, string>,
  pageAnchors: Map<string, Map<string, string>>,
): string | null {
  const rootFile = /^\.\.\/([A-Za-z0-9_.-]+\.md)(#[^)\s]+)?$/.exec(href);
  if (rootFile) {
    const [, name, hash = ""] = rootFile;
    if (!existsSync(path.join(SITE_ROOT, "..", name))) {
      throw new Error(`"${fromSlug}" links to ${href}, but ${name} does not exist at the repository root.`);
    }
    return `${GITHUB}/blob/main/${name}${hash}`;
  }
  const sibling = /^([a-z0-9-]+\.md)(#([^)\s]+))?$/.exec(href);
  if (!sibling) return null;
  const [, file, , rawHash] = sibling;
  const slug = docToSlug.get(file);
  if (!slug) {
    throw new Error(`"${fromSlug}" links to ${href}, which is not a published docs page.`);
  }
  if (!rawHash) return `/docs/${slug}/`;
  const canonical = pageAnchors.get(slug)?.get(rawHash);
  if (!canonical) {
    throw new Error(`"${fromSlug}" links to ${href}, but #${rawHash} is not a heading on /docs/${slug}/.`);
  }
  return `/docs/${slug}/#${canonical}`;
}

/**
 * The page's Markdown as an agent reads it on its own: a `# title` and the
 * summary on top, and relative `.md` or `#anchor` links pointed at the
 * Markdown page that holds them. Code fences are left exactly as written.
 */
function agentMarkdown(
  spec: PageSpec,
  title: string,
  markdown: string,
  anchors: Map<string, string>,
  docToSlug: Map<string, string>,
  pageAnchors: Map<string, Map<string, string>>,
): string {
  // Screenshots are for the HTML page: an agent reading the Markdown gets the
  // text. A video becomes a link to it on YouTube.
  markdown = markdown
    .replace(/\r\n/g, "\n")
    .replace(/^!\[[^\]]*\]\(shot:.*\)\n\n?/gm, "")
    .replace(/^!\[([^\]]*)\]\(video:([\w-]+) "([^"]*)"\)$/gm, (line, title: string, name: string, caption: string) =>
      // A blank line after each, so videos side by side stay one paragraph apiece.
      isVideoName(name) ? `Video: [${title}](${watchUrl(name)}) (${VIDEOS[name].length}). ${caption}\n` : line,
    );
  let fenced = false;
  const body = markdown
    .replace(/\r\n/g, "\n")
    .split("\n")
    .map((line) => {
      const fence = line.trimStart().startsWith("```");
      if (fence) fenced = !fenced;
      if (fenced || fence) return line;
      // The HTML renderer has already failed the build on broken links.
      line = line.replace(/\]\(((?:\.\.\/)?[A-Za-z0-9_.-]+\.md(?:#[^)\s]+)?)\)/g, (all, href: string) => {
        const target = resolveRelativeMd(href, spec.slug, docToSlug, pageAnchors);
        if (!target) return all;
        if (target.startsWith("http")) return `](${target})`;
        const [page, hash] = target.split("#");
        const slug = page.replace(/^\/docs\/|\/$/g, "");
        return `](${absolute(markdownPath(slug))}${hash ? `#${hash}` : ""})`;
      });
      line = line.replace(/\]\(\/docs\/([\w-]+)\/(#[^)\s]+)?\)/g, (_, slug: string, hash = "") => `](${absolute(markdownPath(slug))}${hash})`);
      return line.replace(/\]\(#([^)\s]+)\)/g, (_, id: string) => {
        const local = pageAnchors.get(spec.slug)?.get(id);
        if (local) return `](#${local})`;
        const [page, hash] = anchors.get(id)!.split("#");
        if (page === `/docs/${spec.slug}/`) return `](#${hash ?? id})`;
        const slug = page.replace(/^\/docs\/|\/$/g, "");
        return `](${absolute(markdownPath(slug))}${hash ? `#${hash}` : ""})`;
      });
    })
    .join("\n")
    .trim();
  return `# ${title}\n\n> ${spec.summary}\n\n${body}\n`;
}

function inlineText(tokens: Tokens.Generic[] | undefined): string {
  return (tokens ?? [])
    .map((t) => ("tokens" in t && t.tokens ? inlineText(t.tokens as Tokens.Generic[]) : "text" in t ? String(t.text) : ""))
    .join("");
}

type Outlined = Tokens.Generic & { leadId?: string };

/** The words in bold a paragraph or list item opens with, as an outline shows them, or null. */
function leadText(tokens: Tokens.Generic[] | undefined): string | null {
  const first = tokens?.[0];
  if (first?.type === "text" && first.tokens) return leadText(first.tokens as Tokens.Generic[]);
  if (first?.type === "paragraph") return leadText(first.tokens as Tokens.Generic[]);
  if (first?.type !== "strong") return null;
  const text = unescapeHtml(inlineText(first.tokens as Tokens.Generic[]))
    .replace(/\s+/g, " ")
    // `exuvia.email(to, subject, …)` is `exuvia.email()` in a list of places.
    .replace(/^([\w.]+)\(.*\)$/, "$1()")
    .replace(/[\s.:,;]+$/, "");
  return text.length > 1 ? text : null;
}

/**
 * The page's outline, from its top-level blocks: headings, and the lead-ins
 * of paragraphs and list items. A lead-in's block is given the id it is
 * linked by (`leadId`, which the renderer writes out).
 */
function outline(tokens: Tokens.Generic[]): TocEntry[] {
  const depths = tokens.filter((t) => t.type === "heading").map((t) => t.depth as number);
  const top = depths.length ? Math.min(...depths) : 0;
  // A heading keeps its id; a lead-in that would share one is numbered.
  const taken = new Set(tokens.filter((t) => t.type === "heading").map((t) => slugify(inlineText(t.tokens as Tokens.Generic[]))));
  const toc: TocEntry[] = [];
  let section = 0;
  let underLead = false;
  const lead = (block: Outlined, level: number): boolean => {
    const text = leadText(block.tokens as Tokens.Generic[]);
    if (!text) return false;
    const base = slugify(text) || "part";
    let id = base;
    for (let n = 2; taken.has(id); n++) id = `${base}-${n}`;
    taken.add(id);
    block.leadId = id;
    toc.push({ id, text, level, lead: true });
    return true;
  };
  for (const token of tokens) {
    if (token.type === "heading") {
      const text = inlineText(token.tokens as Tokens.Generic[]);
      const level = (token.depth as number) - top;
      if (token.depth <= 4) toc.push({ id: slugify(text), text, level, lead: false });
      section = level + 1;
      underLead = false;
    } else if (token.type === "paragraph") {
      underLead = lead(token, section) || underLead;
    } else if (token.type === "list") {
      for (const item of token.items as Outlined[]) lead(item, underLead ? section + 1 : section);
    }
  }
  return toc;
}

const unescapeHtml = (text: string) =>
  text.replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&amp;/g, "&");

/** The empty link beside a lead-in: a `#` drawn by the layout, shown on hover. */
const pin = (id: string) => `<a class="pin" href="#${id}" aria-hidden="true" tabindex="-1"></a>`;

let cache: Promise<DocPage[]> | undefined;

export function getDocs(): Promise<DocPage[]> {
  cache ??= build();
  return cache;
}

async function build(): Promise<DocPage[]> {
  const docs = repoDocs();
  const docHeadings = new Map([...docs].map(([name, d]) => [name, d.heading]));
  const docToSlug = new Map(PAGES.flatMap((p) => ("doc" in p.source ? [[p.source.doc, p.slug] as const] : [])));

  for (const file of docs.keys()) {
    if (!docToSlug.has(file)) {
      throw new Error(`docs/${file} is not listed in PAGES in site/src/lib/docs.ts.`);
    }
  }
  for (const file of docToSlug.keys()) {
    if (!docs.has(file)) {
      throw new Error(`site/src/lib/docs.ts names docs/${file}, which no longer exists.`);
    }
  }

  for (const [table, slugs] of [["FIGURES", Object.keys(FIGURES)], ["PAGE_VIDEOS", Object.keys(PAGE_VIDEOS)]] as const) {
    for (const slug of slugs) {
      const spec = PAGES.find((p) => p.slug === slug);
      if (!spec || !("doc" in spec.source)) {
        throw new Error(`${table} in site/src/lib/docs.ts names "${slug}", which is not a docs/ page.`);
      }
    }
  }

  // Anchor index: global `#anchor` map (for same-page links and getting-started.md)
  // plus per-page heading map (for validating `other.md#anchor` links).
  const anchors = new Map<string, string>();
  const pageAnchors = new Map<string, Map<string, string>>();
  const sources = PAGES.map((spec) => {
    const markdown =
      "doc" in spec.source
        ? docs.get(spec.source.doc)!.body
        : "file" in spec.source
          ? readFileSync(path.join(SITE_ROOT, "src", "docs", spec.source.file), "utf8")
          : videosMarkdown(docHeadings);
    const local = new Map<string, string>();
    pageAnchors.set(spec.slug, local);
    if ("doc" in spec.source) {
      const heading = docs.get(spec.source.doc)!.heading;
      anchors.set(slugify(heading), `/docs/${spec.slug}/`);
      const legacy = legacySlug(heading);
      if (!anchors.has(legacy)) anchors.set(legacy, `/docs/${spec.slug}/`);
    }
    let fenced = false;
    for (const line of markdown.split("\n")) {
      if (line.trimStart().startsWith("```")) fenced = !fenced;
      if (fenced) continue;
      const m = /^#{2,4} (.+?)\s*$/.exec(line);
      if (!m) continue;
      const text = m[1].replace(/`/g, "");
      const id = slugify(text);
      for (const alias of [id, legacySlug(text)]) {
        if (!local.has(alias)) local.set(alias, id);
        if (!anchors.has(alias)) anchors.set(alias, `/docs/${spec.slug}/#${id}`);
      }
    }
    return { spec, markdown };
  });

  const highlighter = await getHighlighter();

  // Videos go in after the screenshots, so a video and a screenshot after
  // the same paragraph show the video first.
  const parsed = sources.map(({ spec, markdown }) => {
    const shown = "doc" in spec.source ? withVideos(spec.slug, withFigures(spec.slug, markdown)) : markdown;
    const tokens = new Marked({ gfm: true }).lexer(shown);
    return { spec, markdown, tokens, toc: outline(tokens as Tokens.Generic[]) };
  });

  // The docs name other sections in quotes (`see "Keys"`), which plain Markdown
  // readers show as text. Here the quoted name of a page, a heading or a
  // lead-in is a link to it: on the same page first, then a page's title, then
  // a heading or lead-in of another page, if only one page has it.
  const pageTitles = new Map<string, string>();
  for (const { slug, title, source } of PAGES) {
    const heading = "doc" in source ? docHeadings.get(source.doc) : undefined;
    for (const name of [title, heading]) if (name) pageTitles.set(name, slug);
  }
  const places = new Map<string, Set<string>>();
  for (const { spec, toc } of parsed) {
    if ("videos" in spec.source) continue;
    for (const { id, text } of toc) {
      if (!places.has(text)) places.set(text, new Set());
      places.get(text)!.add(`/docs/${spec.slug}/#${id}`);
    }
  }
  const quoted = (slug: string, name: string): string | undefined => {
    const here = [...(places.get(name) ?? [])].filter((at) => at.startsWith(`/docs/${slug}/#`));
    if (here.length) return here[0];
    const page = pageTitles.get(name);
    if (page) return page === slug ? undefined : `/docs/${page}/`;
    const all = places.get(name);
    return all?.size === 1 ? [...all][0] : undefined;
  };

  const pages = parsed.map(({ spec, markdown, tokens, toc }) => {
    const links = new Set<string>();
    /** A link to a page of the docs, root-relative, as this page writes it. */
    const docHref = (target: string) => {
      const slug = /^\/docs\/([\w-]+)\//.exec(target)?.[1];
      if (slug && slug !== spec.slug) links.add(slug);
      return target.startsWith(`/docs/${spec.slug}/#`) ? target.slice(target.indexOf("#")) : url(target);
    };
    // Set while a link's or heading's own words are written: no link goes inside one.
    let inLink = false;
    const asLink = (write: () => string) => {
      const was = inLink;
      inLink = true;
      const out = write();
      inLink = was;
      return out;
    };
    const marked = new Marked({
      gfm: true,
      renderer: {
        heading(token) {
          const text = inlineText(token.tokens as Tokens.Generic[]);
          const id = slugify(text);
          const inner = asLink(() => this.parser.parseInline(token.tokens));
          return `<h${token.depth} id="${id}"><a class="anchor" href="#${id}">${inner}</a></h${token.depth}>\n`;
        },
        paragraph(token) {
          const videos = videoParagraph(spec.slug, token.raw, (text) => this.parser.parseInline(Lexer.lexInline(text)));
          if (videos) return videos;
          const shot = SHOT_IMAGE.exec(token.raw.trim());
          if (!shot) {
            const { leadId } = token as Outlined;
            const inner = this.parser.parseInline(token.tokens);
            return leadId ? `<p id="${leadId}" class="lead-in">${pin(leadId)}${inner}</p>\n` : `<p>${inner}</p>\n`;
          }
          const [, alt, name, caption] = shot;
          return shotFigure(spec.slug, name, escapeHtml(alt), this.parser.parseInline(Lexer.lexInline(caption)));
        },
        listitem(item) {
          const { leadId } = item as Outlined;
          const inner = this.parser.parse(item.tokens);
          return leadId ? `<li id="${leadId}" class="lead-in">${pin(leadId)}${inner}</li>\n` : `<li>${inner}</li>\n`;
        },
        text(token) {
          if ("tokens" in token && token.tokens) return this.parser.parseInline(token.tokens);
          const text = "escaped" in token && token.escaped ? token.text : escapeHtml(token.text);
          if (inLink) return text;
          return text.replace(/&quot;([A-Z](?:(?!&quot;)[^]){2,80}?)&quot;/g, (all, name: string) => {
            const target = quoted(spec.slug, unescapeHtml(name).replace(/\s+/g, " "));
            return target ? `<a href="${escapeHtml(docHref(target))}">${name}</a>` : all;
          });
        },
        image(token) {
          if (token.href.startsWith("shot:") || token.href.startsWith("video:")) {
            throw new Error(`"${spec.slug}" has a ${token.href.split(":")[0]}: image inside a paragraph. Give it a paragraph of its own.`);
          }
          // Docs point at diagrams on this site by full URL so GitHub shows
          // them too; here they load from the build itself.
          const href = token.href.startsWith(`${SITE}/`) ? url(token.href.slice(SITE.length)) : token.href;
          if (href !== token.href && !existsSync(path.join(SITE_ROOT, "public", token.href.slice(SITE.length)))) {
            throw new Error(`"${spec.slug}" shows ${token.href}, but site/public${token.href.slice(SITE.length)} does not exist.`);
          }
          return `<img class="diagram" src="${escapeHtml(href)}" alt="${escapeHtml(token.text)}">`;
        },
        code(token) {
          const [lang, ...meta] = (token.lang ?? "").split(/\s+/);
          const file = meta.find((m) => m.startsWith("file="))?.slice(5);
          return codeFigure(highlighter, token.text, lang, file);
        },
        link(token) {
          let href = token.href;
          const relTarget = resolveRelativeMd(href, spec.slug, docToSlug, pageAnchors);
          if (relTarget) {
            href = relTarget.startsWith("http") ? relTarget : docHref(relTarget);
          } else if (href.startsWith("#")) {
            const local = pageAnchors.get(spec.slug)?.get(href.slice(1));
            if (local) {
              href = `#${local}`;
            } else {
              const target = anchors.get(href.slice(1));
              if (!target) {
                throw new Error(`"${spec.slug}" links to ${href}, which is not on any published docs page.`);
              }
              href = docHref(target);
            }
          } else if (href.startsWith("/docs/")) {
            const slug = /^\/docs\/([\w-]+)\/(#.*)?$/.exec(href)?.[1];
            if (!slug || !PAGES.some((p) => p.slug === slug)) {
              throw new Error(`"${spec.slug}" links to ${href}, which is not a docs page.`);
            }
            href = docHref(href);
          }
          const external = /^https?:/.test(href);
          const inner = asLink(() => this.parser.parseInline(token.tokens));
          return `<a href="${escapeHtml(href)}"${external ? ' rel="noopener"' : ""}>${inner}</a>`;
        },
        table(token) {
          const cell = (c: Tokens.TableCell, tag: string) => `<${tag}>${this.parser.parseInline(c.tokens)}</${tag}>`;
          // A table whose header row is empty (`| | |`) is a key/value list.
          const hasHead = token.header.some((c) => c.text.trim() !== "");
          const head = hasHead ? `<thead><tr>${token.header.map((c) => cell(c, "th")).join("")}</tr></thead>` : "";
          const rows = token.rows.map((r) => `<tr>${r.map((c) => cell(c, "td")).join("")}</tr>`).join("");
          return `<div class="table-scroll" tabindex="0"><table>${head}<tbody>${rows}</tbody></table></div>\n`;
        },
      },
    });
    const html = marked.parser(tokens);
    const title = spec.title ?? ("doc" in spec.source ? docHeadings.get(spec.source.doc) : undefined) ?? spec.slug;
    // Each place leaves a mark in the text (a control character, which no page
    // holds), and the marks are taken out again as their offsets are read.
    const [head, ...parts] = unescapeHtml(
      html
        .replace(/<button[^>]*>.*?<\/button>/g, " ")
        .replace(/<(?:h[2-4]|p|li) id="([^"]+)"[^>]*>/g, " \u0001$1\u0002")
        .replace(/<[^>]+>/g, " "),
    )
      .replace(/\s+/g, " ")
      .trim()
      .split("\u0001");
    let text = head;
    for (const part of parts) {
      const [id, words] = part.split("\u0002");
      const place = toc.find((t) => t.id === id);
      if (place) place.at = text.length;
      text += words.trimStart();
    }
    const source =
      "doc" in spec.source
        ? `${GITHUB}/blob/main/docs/${spec.source.doc}`
        : `${GITHUB}/blob/main/site/${"file" in spec.source ? `src/docs/${spec.source.file}` : "src/lib/videos.ts"}`;
    return {
      slug: spec.slug,
      group: spec.group,
      title,
      summary: spec.summary,
      html,
      toc,
      linksTo: PAGES.map((p) => p.slug).filter((slug) => links.has(slug) && slug !== "videos"),
      linkedFrom: [] as string[],
      minutes: Math.max(1, Math.round(text.split(" ").length / 220)),
      source,
      text,
      markdown: agentMarkdown(
        spec,
        title,
        "doc" in spec.source ? withVideos(spec.slug, markdown) : markdown,
        anchors,
        docToSlug,
        pageAnchors,
      ),
    };
  });
  for (const page of pages) {
    page.linkedFrom = pages.filter((p) => p.slug !== "videos" && p.linksTo.includes(page.slug)).map((p) => p.slug);
  }
  return pages;
}
