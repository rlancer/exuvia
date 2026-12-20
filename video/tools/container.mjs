/**
 * Runs a command in the video container (../Containerfile): Linux, with a
 * Chromium, ffmpeg, Python, uv, bun and Claude Code, for recording the help
 * videos that film a terminal on a machine that can't (Windows). README,
 * "Recording in a container".
 *
 *   node tools/container.mjs [--build] [command ...]     # default: bash
 *
 * video/ is mounted at /video, so what a take writes lands in out/ here. Two
 * volumes outlive the container: exuvia-video-modules (its node_modules, kept
 * apart from this machine's) and exuvia-video-claude (/root/.claude, the
 * sign-in `claude /login` makes once). ELEVENLABS_API_KEY and
 * OPENROUTER_API_KEY go in when they are set here. The image is built on
 * first use; --build builds it again (a newer Claude Code, say). Podman, or
 * Docker where there is no Podman; CONTAINER_ENGINE names either.
 */
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const VIDEO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const IMAGE = "exuvia-video";
const ENV = ["ELEVENLABS_API_KEY", "OPENROUTER_API_KEY"];

const has = (cmd) => spawnSync(cmd, ["--version"], { stdio: "ignore" }).status === 0;
const engine = process.env.CONTAINER_ENGINE || ["podman", "docker"].find(has);
if (!engine) {
  console.error("Neither podman nor docker is on the PATH (or set CONTAINER_ENGINE).");
  process.exit(1);
}
const run = (args, options = {}) => spawnSync(engine, args, { stdio: "inherit", ...options }).status ?? 1;

let args = process.argv.slice(2);
const rebuild = args[0] === "--build";
if (rebuild) args = args.slice(1);

if (rebuild || run(["image", "inspect", IMAGE], { stdio: "ignore" }) !== 0) {
  // An empty context: the image copies nothing from here, and video/ holds gigabytes of takes.
  const context = fs.mkdtempSync(path.join(os.tmpdir(), "exuvia-video-build-"));
  const status = run(["build", "--pull", "-t", IMAGE, "-f", path.join(VIDEO, "Containerfile"), context]);
  fs.rmSync(context, { recursive: true, force: true });
  if (status !== 0) process.exit(status);
  if (rebuild && !args.length) process.exit(0);
}

const command = args.length ? args : ["bash"];
const status = run([
  "run", "--rm", "-i", ...(process.stdin.isTTY ? ["-t"] : []),
  "--shm-size=2g", // Chromium's shared memory: the default 64 MB is too little for it
  "--mount", `type=bind,source=${VIDEO},target=/video`,
  "-v", "exuvia-video-modules:/video/node_modules",
  "-v", "exuvia-video-claude:/root/.claude",
  ...ENV.filter((name) => process.env[name]).flatMap((name) => ["-e", name]),
  IMAGE,
  "sh", "-c", 'bun install --frozen-lockfile --silent && exec "$@"', "sh", ...command,
]);
process.exit(status);
