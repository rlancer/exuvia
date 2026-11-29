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
  /** The docs page it walks through, which plays it near the top (see PAGE_VIDEOS in lib/docs.ts). */
  docs?: string;
};

export const VIDEOS = {
  "exuvia-overview": { id: "umKwE1bLPIU", title: "exuvia: the notebook for the AI era", length: "2:22" },
  "getting-started": { id: "8K_UnMj2qSo", title: "Getting started with exuvia", length: "5:30", docs: "getting-started" },
  "own-agent": { id: "n7oHYUviErw", title: "Build with your own agent: Claude Code and MCP", length: "2:26", docs: "agent-setup" },
  "exploring-data": { id: "gNZc5SuTq50", title: "Exploring a node's data", length: "3:10", docs: "canvas" },
  views: { id: "cWMWF9QFfLo", title: "Building a view", length: "3:04", docs: "views" },
  schedules: { id: "HVYO4pXs7nU", title: "Schedules and backfills", length: "2:58", docs: "run-parameters" },
  history: { id: "vGsrCefQ6oI", title: "History and versions", length: "1:59", docs: "execution-model" },
  "deploy-hub": { id: "f-HWV5B7a8o", title: "Deploy an exuvia hub with Docker Compose", length: "3:09", docs: "deploying" },
  team: { id: "VY_DhVtJ8SA", title: "Share exuvia with your team", length: "3:01", docs: "hub" },
  "data-api": { id: "VaXhQBbXBvo", title: "Read exuvia data from your own apps", length: "2:38", docs: "hub" },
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
