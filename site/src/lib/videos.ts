/**
 * exuvia's videos on YouTube (channel @lobstermp), made in `video/` at the
 * root of the repo, and the player the site shows them in.
 *
 * The player is light: a poster and a play button that link to the video on
 * YouTube. A click swaps them for YouTube's player from youtube-nocookie.com
 * (the script in layouts/Base.astro), so a visitor who never presses play
 * loads nothing from YouTube. Without JavaScript the link opens YouTube.
 *
 * Each poster is `src/assets/videos/<name>.jpg`, 1280x720: a frame of the
 * video's own title card, the same picture as its thumbnail on YouTube.
 */
import type { ImageMetadata } from "astro";
import { getImage } from "astro:assets";
import { escapeHtml } from "./highlight";

export type Video = {
  /** The YouTube video ID. */
  id: string;
  title: string;
  /** As YouTube's player shows it. */
  length: string;
  /** What it shows, for the docs Videos page. */
  summary: string;
  /** The docs page it walks through, which plays it near the top (see PAGE_VIDEOS in lib/docs.ts). The docs
   * Videos page shows it under that page's group; one with none (the overview) goes on top. */
  docs?: string;
};

export const VIDEOS = {
  "exuvia-overview": {
    id: "umKwE1bLPIU",
    title: "exuvia: the notebook for the AI era",
    length: "2:22",
    summary: "Why a graph of steps and views beats cells that do both, and what comes with it: plain Python and SQL files, every output kept, schedules per node and an agent that works in the graph.",
  },
  "getting-started": {
    id: "8K_UnMj2qSo",
    title: "Getting started with exuvia",
    length: "5:30",
    summary: "The tutorial as a video: install exuvia, build a three-node graph, put a view on it and turn on the agent.",
    docs: "getting-started",
  },
  "own-agent": {
    id: "n7oHYUviErw",
    title: "Build with your own agent: Claude Code and MCP",
    length: "2:26",
    summary: "Claude Code sets exuvia up from one prompt, builds in the workbench and connects over MCP.",
    docs: "agent-setup",
  },
  "exploring-data": {
    id: "gNZc5SuTq50",
    title: "Exploring a node's data",
    length: "3:10",
    summary: "A node's data: quick insights, sorting and filtering, the chart, SQL, a filter in plain words and downloads.",
    docs: "canvas",
  },
  views: {
    id: "cWMWF9QFfLo",
    title: "Building a view",
    length: "3:04",
    summary: "The agent writes a view, it is edited by hand, reads a live node and opens as an app.",
    docs: "views",
  },
  schedules: {
    id: "HVYO4pXs7nU",
    title: "Schedules and backfills",
    length: "2:58",
    summary: "A schedule, a partitioned node, run parameters and replaying a range of dates.",
    docs: "run-parameters",
  },
  history: {
    id: "vGsrCefQ6oI",
    title: "History and versions",
    length: "1:59",
    summary: "Every save kept, a version named with a tag, going back, and the history mirrored into git.",
    docs: "execution-model",
  },
  "deploy-hub": {
    id: "f-HWV5B7a8o",
    title: "Deploy an exuvia hub with Docker Compose",
    length: "3:09",
    summary: "A hub from the Compose file: start it, open it and sign in.",
    docs: "deploying",
  },
  team: {
    id: "VY_DhVtJ8SA",
    title: "Share exuvia with your team",
    length: "3:01",
    summary: "Share projects, groups and the admin pages.",
    docs: "hub",
  },
  "data-api": {
    id: "VaXhQBbXBvo",
    title: "Read exuvia data from your own apps",
    length: "2:38",
    summary: "A data API key, queries over HTTP, Arrow from Python and caching.",
    docs: "hub",
  },
} satisfies Record<string, Video>;

export type VideoName = keyof typeof VIDEOS;

/** The YouTube channel the videos are on. */
export const CHANNEL = "https://www.youtube.com/@lobstermp";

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
