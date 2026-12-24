/**
 * Renders the film: opens src/index.html in the Chrome (or Edge) already on
 * the machine, calls its `seek(t)` once per frame, and pipes the screenshots
 * into ffmpeg. Several pages render at once, each its own stretch of the film.
 *
 *   node tools/render.mjs                    -> out/exuvia-overview_4k.mp4 and _4k.srt, 3840x2160 (with out/../audio/mix.wav if it exists)
 *   node tools/render.mjs --fps 60 --workers 2
 *   node tools/render.mjs --draft            -> out/exuvia-overview.mp4: the same 1920x1080 layout at 1920x1080, to look at, not to publish
 *   node tools/render.mjs --stills 2,8.5,31  -> out/stills/<t>.png, to look at single frames (--dir names another folder in out/)
 *   node tools/render.mjs --film climate-warming ...   -> a film in help/: help/<name>/film/index.html, bundled from film.ts with
 *                                               bun, to out/help/<name>_4k.mp4, its captions and its chapters
 *   node tools/render.mjs --film climate-warming --clip loop --fps 30 -> only the page's CLIPS.loop, silent: out/help/<name>-loop.mp4
 *   node tools/render.mjs --serve            -> serves the page to open in a browser (it plays itself; ?t=12 holds a frame)
 */
import { execFileSync, spawn } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { launch } from "./browser.mjs";

const VIDEO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const REPO = path.resolve(VIDEO, "..");
const args = process.argv.slice(2);
const flag = (name, fallback) => (args.includes(`--${name}`) ? args[args.indexOf(`--${name}`) + 1] : fallback);
const fps = +flag("fps", 30);
const workers = +flag("workers", 4);
// The page is laid out at 1920x1080 whatever the output. A film is 4K, 3840x2160 (scale 2), unless it is
// only a draft; single frames and a silent clip for a page are 1920x1080 unless --scale says otherwise.
const small = ["draft", "stills", "clip", "serve"].some((name) => args.includes(`--${name}`));
const scale = +flag("scale", small ? 1 : 2);

// The overview, or a film of its own folder in help/.
const film_name = flag("film", null);
// Another shape of the same film, one of its script's `cuts`: `--cut short` -> out/help/<name>-short_4k.mp4.
const cut = flag("cut", null);
const NAME = (film_name ?? "exuvia-overview") + (cut ? `-${cut}` : "");
const HOME = film_name ? path.join(VIDEO, "help", film_name) : VIDEO;
const OUT = path.join(VIDEO, "out", ...(film_name ? ["help"] : []));
const clip = flag("clip", null);
// A film is 1920x1080 unless its script says otherwise: `"size": [1080, 1350]` is an upright one, for a feed.
const film_script = JSON.parse(fs.readFileSync(path.join(HOME, "script.json"), "utf8"));
if (cut && !film_script.cuts?.[cut]) throw new Error(`script.json has no cut called ${cut}`);
const [WIDE, HIGH] = (cut ? film_script.cuts[cut] : film_script.size) ?? [1920, 1080];
// The overview draws the site's own animals and dots, so it is bundled with them.
if (!film_name) execFileSync("bun", ["build", path.join(HOME, "src", "main.js"), "--outfile", path.join(HOME, "shots", "overview.js")], { stdio: ["ignore", "ignore", "inherit"] });
if (film_name) execFileSync("bun", ["build", path.join(HOME, "film", "film.ts"), "--outfile", path.join(HOME, "shots", "film.js")], { stdio: ["ignore", "ignore", "inherit"] });

const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".json": "application/json", ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".woff2": "font/woff2", ".mp3": "audio/mpeg", ".wav": "audio/wav" };
const server = http.createServer((request, response) => {
  const file = path.join(REPO, decodeURIComponent(new URL(request.url, "http://x").pathname));
  if (!file.startsWith(REPO) || !fs.existsSync(file) || fs.statSync(file).isDirectory()) return response.writeHead(404).end();
  response.writeHead(200, { "content-type": TYPES[path.extname(file)] ?? "application/octet-stream", "cache-control": "no-store" });
  fs.createReadStream(file).pipe(response);
});
await new Promise((resolve) => server.listen(+flag("port", 0), "127.0.0.1", resolve));
const page_url = `http://127.0.0.1:${server.address().port}/video/${film_name ? `help/${film_name}/film` : "src"}/index.html`;

if (args.includes("--serve")) {
  console.log(cut ? `${page_url}?cut=${cut}` : page_url);
  await new Promise(() => {});
}

// The films draw with WebGL, so each page gets a browser: a browser draws all its pages' WebGL in one process, one at a time.
const browsers = [];
async function browser() {
  browsers.push(await launch({ args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"] }));
  return browsers.at(-1);
}
const close = () => Promise.all(browsers.map((b) => b.close()));
async function open() {
  const context = await (await browser()).newContext({ viewport: { width: WIDE, height: HIGH }, deviceScaleFactor: scale });
  const page = await context.newPage();
  page.on("pageerror", (error) => console.error("page error:", error.message));
  await page.goto(`${page_url}?render${cut ? `&cut=${cut}` : ""}`);
  // Polled: a page that draws only when asked (a film's globe) has no animation frames to wait on.
  await page.waitForFunction("window.READY === true", null, { timeout: 60000, polling: 100 });
  const cdp = await context.newCDPSession(page);
  const shot = async (t, format = "png") => {
    await page.evaluate((at) => window.seek(at), t);
    // Without a clip, the screenshot is taken at CSS pixels whatever the device scale: the clip's scale asks for every pixel.
    const clip = { x: 0, y: 0, width: WIDE, height: HIGH, scale };
    const params = format === "jpeg" ? { format: "jpeg", quality: 96, clip } : { format: "png", optimizeForSpeed: true, clip };
    const { data } = await cdp.send("Page.captureScreenshot", params);
    return Buffer.from(data, "base64");
  };
  return { page, shot };
}

const run = (command, argv, options = {}) =>
  new Promise((resolve, reject) => {
    const child = spawn(command, argv, { stdio: ["ignore", "inherit", "inherit"], ...options });
    child.on("exit", (code) => (code === 0 ? resolve() : reject(new Error(`${command} exited with ${code}`))));
  });

fs.mkdirSync(OUT, { recursive: true });

if (args.includes("--stills")) {
  const dir = path.join(OUT, flag("dir", "stills"));
  fs.mkdirSync(dir, { recursive: true });
  const { page, shot } = await open();
  const film = await page.evaluate(() => window.FILM);
  if (clip) await page.evaluate((name) => window.play(name), clip);
  const wanted = flag("stills") === "scenes"
    ? Object.values(film.scenes).flatMap((scene) => [0.3, 0.75].map((k) => +(scene.start + scene.dur * k).toFixed(2)))
    : flag("stills").split(",").map(Number);
  for (const t of wanted) fs.writeFileSync(path.join(dir, `${t.toFixed(2).padStart(6, "0")}.png`), await shot(t));
  console.log(JSON.stringify(film.scenes, null, 1));
  await close();
  server.close();
  process.exit(0);
}

const first = await open();
if (clip) await first.page.evaluate((name) => window.play(name), clip);
const film = await first.page.evaluate(() => window.FILM);
const frames = Math.ceil(film.total * fps);
const chunks = +flag("chunks", Math.max(workers, 12));
const resume = args.includes("--resume");
const partsDir = path.join(OUT, `parts-${NAME}-${clip ?? "all"}-${fps}-${scale}`);
if (!resume) fs.rmSync(partsDir, { recursive: true, force: true });
fs.mkdirSync(partsDir, { recursive: true });
console.log(`${film.total.toFixed(2)} s, ${frames} frames at ${fps} fps, ${WIDE * scale}x${HIGH * scale}, ${workers} workers, ${chunks} chunks`);

const started = Date.now();
let done = 0;
const queue = Array.from({ length: chunks }, (_, c) => c);
const parts = queue.map((c) => path.join(partsDir, `chunk-${String(c).padStart(3, "0")}.mp4`));

await Promise.all(
  Array.from({ length: workers }, async (_, w) => {
    const { page, shot } = w === 0 ? first : await open();
    if (clip && w) await page.evaluate((name) => window.play(name), clip);
    while (queue.length) {
      const c = queue.shift();
      const part = parts[c];
      const [from, to] = [Math.floor((frames * c) / chunks), Math.floor((frames * (c + 1)) / chunks)];
      if (resume && fs.existsSync(part) && fs.statSync(part).size > 1024) {
        done += to - from;
        console.log(`chunk ${c + 1}/${chunks}: reused (${done}/${frames})`);
        continue;
      }
      const tmp = `${part}.tmp.mp4`;
      const ffmpeg = spawn(
        "ffmpeg",
        ["-v", "error", "-y", "-f", "image2pipe", "-framerate", String(fps), "-c:v", "mjpeg", "-i", "-", "-c:v", "libx264", "-preset", "fast", "-crf", "14", "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-vf", "scale=out_color_matrix=bt709:out_range=tv", tmp],
        { stdio: ["pipe", "inherit", "inherit"] },
      );
      const closed = new Promise((resolve, reject) => ffmpeg.on("exit", (code) => (code === 0 ? resolve() : reject(new Error(`ffmpeg exited with ${code}`)))));
      for (let f = from; f < to; f++) {
        const jpg = await shot(f / fps, "jpeg");
        if (!ffmpeg.stdin.write(jpg)) await new Promise((resolve) => ffmpeg.stdin.once("drain", resolve));
        if (++done % 150 === 0) console.log(`${done}/${frames} frames, ${((Date.now() - started) / 1000).toFixed(0)} s`);
      }
      ffmpeg.stdin.end();
      await closed;
      fs.renameSync(tmp, part);
      console.log(`chunk ${c + 1}/${chunks} done (${done}/${frames}, ${((Date.now() - started) / 1000).toFixed(0)} s)`);
    }
  }),
);
await close();
server.close();

const list = path.join(partsDir, "parts.txt");
fs.writeFileSync(list, parts.map((part) => `file '${part.replace(/\\/g, "/")}'`).join("\n"));
const silent = path.join(OUT, `${NAME}-${clip ?? "silent"}.mp4`);
await run("ffmpeg", ["-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", list, "-c", "copy", silent]);
fs.rmSync(list, { force: true });
fs.rmSync(partsDir, { recursive: true, force: true });

if (clip) {
  console.log(silent);
  process.exit(0);
}
const mix = path.join(HOME, "audio", "mix.wav");
// 1080p keeps the plain names; any other scale is named for its size, so the two are never mixed up.
const suffix = scale === 1 ? "" : scale === 2 ? "_4k" : `_${HIGH * scale}p`;
const final = path.join(OUT, `${NAME}${suffix}.mp4`);
// The captions are the same at every size (audio.py writes them); a copy under the same name goes with the video.
const captions = path.join(OUT, `${NAME}.srt`);
if (suffix && fs.existsSync(captions)) fs.copyFileSync(captions, path.join(OUT, `${NAME}${suffix}.srt`));
const chapters = JSON.parse(fs.readFileSync(path.join(HOME, "script.json"), "utf8")).segments.filter((s) => s.chapter);
if (chapters.length) {
  const stamp = (t) => `${Math.floor(t / 60)}:${String(Math.floor(t) % 60).padStart(2, "0")}`;
  fs.writeFileSync(path.join(OUT, `${NAME}${suffix}-chapters.txt`), chapters.map((s) => `${stamp(film.scenes[s.id].start)} ${s.chapter}`).join("\n") + "\n");
}
if (fs.existsSync(mix)) {
  await run("ffmpeg", ["-v", "error", "-y", "-i", silent, "-i", mix, "-c:v", "copy", "-c:a", "aac", "-b:a", "320k", "-ar", "48000", "-shortest", "-movflags", "+faststart", final]);
  fs.rmSync(silent);
  console.log(final);
} else {
  console.log(`${silent} (no audio/mix.wav yet: run tools/audio.py, then render again)`);
}
if (args.includes("--poster")) {
  const source = fs.existsSync(final) ? final : silent;
  const at = film.poster ?? Math.max(0, Math.min(film.total - 1.2, film.scenes.end.start + 3.0));
  const poster = path.join(REPO, "site", "src", "assets", "videos", `${NAME}.jpg`);
  await run("ffmpeg", ["-v", "error", "-y", "-ss", at.toFixed(2), "-i", source, "-frames:v", "1", "-vf", "scale=1280:720:flags=lanczos", "-q:v", "2", poster]);
  console.log(`poster: ${poster}`);
}
