/**
 * exuvia's videos on YouTube (channel @exuvia_run), made in `video/` at the
 * root of the repo, and the player the site shows them in.
 *
 * The player is light: a poster and a play button that link to the video on
 * YouTube. A click swaps them for YouTube's player from youtube-nocookie.com
 * (the script in layouts/Base.astro), so a visitor who never presses play
 * loads nothing from YouTube. Without JavaScript the link opens YouTube.
 *
 * Each poster is `src/assets/videos/<name>.jpg`, 1280x720. The films have
 * their own. A walkthrough's is its subject beside its title (POSTERS, drawn
 * by pages/card/[...name].astro and photographed by `bun tools/capture.mjs
 * cards`): fifteen title cards in a row all look like the same video.
 */
import type { ImageMetadata } from "astro";
import { getImage } from "astro:assets";
import { escapeHtml } from "./highlight";
import type { Crop } from "./shots";

export type Video = {
  /** The YouTube video ID. */
  id: string;
  title: string;
  /** As YouTube's player shows it. */
  length: string;
  /** What it shows, for the docs Videos page. */
  summary: string;
  /** The docs page it walks through, which plays it near the top (see PAGE_VIDEOS in lib/docs.ts). The docs
   * Videos page shows it under that page's group; one with none (the overview, and a film of an analysis) goes on top. */
  docs?: string;
};

export const VIDEOS = {
  "exuvia-overview": {
    id: "IqUeOYIP2Zg",
    title: "Build and ship data apps with AI",
    length: "1:57",
    summary: "One number in a live app, traced back through its graph to the Python and SQL files behind it. Then an agent adds to it, each run is kept, and it ships.",
  },
  "inflation-forecast": {
    id: "tdXf_jkmRy0",
    title: "Who's best at forecasting inflation: Wall Street or Kalshi?",
    length: "2:10",
    summary: "Nearly 400 bank forecasts of US inflation against the prediction market Kalshi, over twenty reports, and how much of the winner's lead is luck. Then the project behind it: ten Python and SQL files, and an app.",
  },
  "privacy-laws": {
    id: "RysbMaHEcAk",
    title: "Deep research you can check: one AI agent, or a graph?",
    length: "2:11",
    summary: "Research you can check, correct and run again: a graph asks about fifty states, code finds each quote on its page, and a person's correction lasts. Put beside one agent, which was as accurate and cheaper, and is enough for a quick answer. exuvia runs both.",
    docs: "deep-research",
  },
  "getting-started": {
    id: "qojcQ0HxkF8",
    title: "Getting started with exuvia",
    length: "2:18",
    summary: "One question to a live data app: the agent charts this week's earthquakes and builds an app on them, you change it by hand, and it is ready to host for free.",
    docs: "getting-started",
  },
  "own-agent": {
    id: "9iewuQJB9Hw",
    title: "Build with your own agent: Claude Code and MCP",
    length: "1:38",
    summary: "One prompt to Claude Code and it sets exuvia up, then builds a pipeline while you watch the graph. Its next session starts with exuvia's tools in hand.",
    docs: "agent-setup",
  },
  "nyc-taxi": {
    id: "PGrkNXM9spk",
    title: "New York, drawn by its cabs: how it was made",
    length: "2:16",
    summary: "How the city's own taxi records become a map nobody drew: one Friday of 2010 ride by ride, the years since, and the seventeen SQL and Python files behind a page published as static files.",
    docs: "data-sources",
  },
  "sec-research": {
    id: "U6KtvDqFpbA",
    title: "What could go wrong: how it was made",
    length: "2:49",
    summary: "How 144 annual reports become a page, step by step in one graph: Python fetches them from the SEC, a model sorts the risks into twelve themes, code drops any quote that is not in the report, and a React view shows the rest.",
    docs: "partitioned-nodes",
  },
  "climate-warming": {
    id: "xyVGri4ct10",
    title: "Every month since 1850: how it was made",
    length: "1:53",
    summary: "How NOAA's whole temperature record becomes a globe you can turn: eleven Python and SQL files, a WebGL view with no graphics library, and a page published as static files.",
    docs: "data-sources",
  },
  "exploring-data": {
    id: "oiSNayy-t-E",
    title: "Exploring your data",
    length: "1:50",
    summary: "Six thousand rides in one table, and what's in them: sort and filter the columns, pick rows on the chart, write a query, or just say what you want.",
    docs: "canvas",
  },
  "editable-tables": {
    id: "dKm8MDi35gk",
    title: "Editable tables",
    length: "2:13",
    summary: "What people know, next to what the data says: fill in a table by hand, correct a model's number, paste from a spreadsheet, and let someone answer right in the app. The chart built on it follows.",
    docs: "editable-tables",
  },
  views: {
    id: "5Uz-pxUz0Y8",
    title: "Building a view",
    length: "1:53",
    summary: "A page of your own on top of your data: the agent writes it, you change one word of its code, one line keeps its number current, and it opens as an app at its own address.",
    docs: "views",
  },
  "ask-why": {
    id: "PGySGUM8OuY",
    title: "Ask your dashboard why",
    length: "2:10",
    summary: "A number jumps out, so you ask why. The agent knows which view you are on and what you picked in it, and answers with a chart you can check, in the workbench or beside an app.",
    docs: "agent",
  },
  "view-chat": {
    id: "dh526n1PxCM",
    title: "An assistant in your app",
    length: "1:20",
    summary: "A shop's page with an assistant of its own, in the shop's colours. It answers with a chart and can't change a thing, it takes one hook and one component, and a viewer asks the owner to be let in.",
    docs: "view-chat",
  },
  "project-docs": {
    id: "pz9sH3OY2Ms",
    title: "Project documents",
    length: "2:10",
    summary: "Why the project is the way it is, kept next to the code: a README and a plan that link into the graph, a page you write, and one the agent keeps up to date.",
    docs: "documents",
  },
  timeline: {
    id: "-rLcVlrXmwE",
    title: "The timeline",
    length: "1:36",
    summary: "Data that tells you when something happened: a node posts a few lines when a stock gets jumpy, each with a board that shows how things looked that day.",
    docs: "timeline",
  },
  schedules: {
    id: "PqYiTl0o5Gs",
    title: "Schedules and backfills",
    length: "1:32",
    summary: "Data that's ready when you are: a node on a schedule that gets only the days it doesn't have, and two weeks of missed days caught up in one go.",
    docs: "run-parameters",
  },
  history: {
    id: "jVJt6Oq3owo",
    title: "History and versions",
    length: "1:31",
    summary: "Change anything, and come back: every save is kept, a tag names a version of the whole project, and one command brings the history into git.",
    docs: "execution-model",
  },
  "deploy-free": {
    id: "0U9PKNj4s34",
    title: "Deploy a data app for free",
    length: "2:04",
    summary: "An app from your machine to its own public address with one command: GitHub refreshes the data every morning, Cloudflare serves it, and there is no server to keep.",
    docs: "deploy-free",
  },
  "deploy-hub": {
    id: "eZQIxda3syY",
    title: "Deploy an exuvia hub with Docker Compose",
    length: "1:51",
    summary: "exuvia for your whole team, from one Compose file: start it with Docker, make a project, then have people sign in as themselves.",
    docs: "deploying",
  },
  team: {
    id: "iDjfYmibAiE",
    title: "Share exuvia with your team",
    length: "1:46",
    summary: "Two people on one hub: Ben asks for a project and Ana says yes, a group shares its projects and a key, and the admin sees who is on it.",
    docs: "hub",
  },
  fork: {
    id: "HrOltxf5kx4",
    title: "Make a copy",
    length: "1:24",
    summary: "Someone on your hub built almost what you need. Take a copy with its code, views and docs, give it its own key, and change it without touching theirs.",
    docs: "hub",
  },
  "data-api": {
    id: "l2KokJ5YysQ",
    title: "Read exuvia data from your own apps",
    length: "1:33",
    summary: "One key, and a hub's data goes to work anywhere: ask in SQL over HTTP, read a table into Python, and download only when something changed.",
    docs: "hub",
  },
} satisfies Record<string, Video>;

export type VideoName = keyof typeof VIDEOS;

/** The YouTube channel the videos are on. */
export const CHANNEL = "https://www.youtube.com/@exuvia_run";

export function isVideoName(name: string): name is VideoName {
  return name in VIDEOS;
}

export function watchUrl(name: VideoName): string {
  return `https://www.youtube.com/watch?v=${VIDEOS[name].id}`;
}

const posters = import.meta.glob<{ default: ImageMetadata }>("../assets/videos/*.jpg", { eager: true });

/** The video's poster, `src/assets/videos/<name>.jpg`. Fails the build if it is missing. */
export function poster(name: VideoName): ImageMetadata {
  const src = posters[`../assets/videos/${name}.jpg`]?.default;
  if (!src) throw new Error(`No poster src/assets/videos/${name}.jpg for the video "${name}".`);
  return src;
}

/** The player's HTML: the poster, a play button and the title, as a link to the video. */
export async function videoPlayer(name: VideoName, sizes: string): Promise<string> {
  const video = VIDEOS[name];
  const src = poster(name);
  const image = await getImage({ src, widths: [640, 960, 1280], sizes, format: "webp", quality: 82 });
  const title = escapeHtml(video.title);
  return (
    `<div class="video" data-video="${video.id}" data-title="${title}">` +
    `<a class="video-poster" href="${watchUrl(name)}" rel="noopener" aria-label="Play ${title} (${video.length})">` +
    `<img src="${image.src}" srcset="${image.srcSet.attribute}" sizes="${sizes}" width="${src.width}" height="${src.height}" ` +
    `alt="" loading="lazy" decoding="async">` +
    `<span class="video-play" aria-hidden="true">` +
    `<svg viewBox="0 0 24 24" width="20" height="20"><path d="M7 4.5v15l12.5-7.5z" fill="currentColor"/></svg>` +
    `Play<span class="video-length">${video.length}</span></span>` +
    `</a></div>`
  );
}

/** Every video with its name, in the order of VIDEOS. */
export function videoList(): [VideoName, Video][] {
  return Object.entries(VIDEOS) as [VideoName, Video][];
}

/** What a walkthrough's poster says, and the part of a screenshot in src/assets/shots/ it shows.
 * tutorial-app.png is the app the agent made in the take of getting-started that is on YouTube, and
 * deploy-free-app.png that app online (examples/quakes), with its address as deploy-free shows it.
 * view-app.png is likewise the view in the take of views that is on YouTube, and ask-why.png,
 * editable-tables.png and view-chat.png a frame of their videos. */
export const POSTERS: Partial<Record<VideoName, { title: string; shot: string; crop: Crop }>> = {
  "getting-started": { title: "Getting started", shot: "tutorial-app.png", crop: [40, 10, 700, 525] },
  "own-agent": { title: "Build with your own agent", shot: "own-agent-graph.png", crop: [84, 200, 600, 450] },
  "exploring-data": { title: "Exploring your data", shot: "rides-data.png", crop: [12, 96, 560, 420] },
  "editable-tables": { title: "Editable tables", shot: "editable-tables.png", crop: [308, 88, 620, 465] },
  views: { title: "Building a view", shot: "view-app.png", crop: [96, 14, 560, 420] },
  "ask-why": { title: "Ask your dashboard why", shot: "ask-why.png", crop: [848, 44, 432, 324] },
  "view-chat": { title: "An assistant in your app", shot: "view-chat.png", crop: [808, 20, 472, 354] },
  "project-docs": { title: "Project documents", shot: "project-docs-readme.png", crop: [0, 0, 960, 720] },
  timeline: { title: "The timeline", shot: "timeline-posts.png", crop: [296, 85, 840, 630] },
  schedules: { title: "Schedules and backfills", shot: "schedules-replay.png", crop: [402, 184, 472, 354] },
  history: { title: "History and versions", shot: "history-diff.png", crop: [0, 0, 940, 705] },
  "deploy-free": { title: "Deploy free", shot: "deploy-free-app.png", crop: [790, 6, 490, 367] },
  "deploy-hub": { title: "Deploy a hub", shot: "hub-signed-in.png", crop: [505, 60, 600, 450] },
  team: { title: "Share it with your team", shot: "team-share.png", crop: [368, 74, 548, 411] },
  fork: { title: "Make a copy", shot: "fork-dialog.png", crop: [402, 162, 472, 354] },
  "data-api": { title: "Read your data from your own apps", shot: "data-api-query.png", crop: [24, 24, 700, 525] },
};
