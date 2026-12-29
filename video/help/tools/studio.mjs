/**
 * The recording studio for the help videos: a real browser driving the real
 * app, a camera on one page at a time, a pointer that moves like a hand, and
 * a clock that keeps the picture on the narration.
 *
 * A video (help/<name>/video.mjs) is a list of beats, one per segment of its
 * script.json. `beat(id, fn)` starts the segment's line, runs the actions in
 * `fn` while it is said, and then waits until the line and its pause are
 * over. When the actions take longer (a run, the agent thinking), the
 * picture keeps going and the next line waits for it. The time each beat
 * started is written to timeline.json, and tools/audio.py lays each voice
 * file at that moment, so the sound follows the picture wherever it went.
 *
 * `fast(factor, fn)` plays a stretch of waiting faster (the agent working,
 * say), with a badge that says so: the clock the beats keep is the video's,
 * not the wall's.
 */
import { execFileSync, spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const HELP = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const CURSOR = fs.readFileSync(path.join(HELP, "tools", "cursor.js"), "utf8");
export const VIEWPORT = { width: 1280, height: 720 };
export const SCALE = 1.5; // a draft: 1280x720 laid out, 1920x1080 recorded, so the app's text reads on a phone. A finished take is 3: 4K.
export const MOVE_MIN_MS = 140;
export const MOVE_MAX_MS = 380;
export const MOVE_FPS = 30;
export const CLICK_BEFORE_MS = 50;
export const CLICK_HOLD_MS = 45;
export const CLICK_AFTER_MS = 120;

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, Math.max(0, ms)));
// Cubic ease-out: immediate launch with a smooth settle onto the target.
export const ease = (t) => 1 - (1 - t) ** 3;

export function moveDuration(distance) {
  if (distance < 2) return 0;
  return Math.min(MOVE_MAX_MS, Math.round(MOVE_MIN_MS + distance * 0.24));
}

export class Studio {
  constructor({ browser, script, timings, frames, scale = SCALE, slow = 1 }) {
    this.scale = scale;
    // Slow capture: everything a person does (and the page's animations) runs `slow` times slower
    // while filming, and the video clock plays it back at speed. 4K frames come too slowly to film live.
    this.slow = slow;
    this.browser = browser;
    this.script = script;
    this.segments = new Map(script.segments.map((s) => [s.id, s]));
    this.timings = timings;
    this.framesDir = frames;
    this.frames = []; // [video seconds, file]
    this.beats = []; // {id, at, duration}
    this.children = [];
    this.cards = new Map(); // a title card's page -> [from, to] in video seconds, each time it was on screen
    this.pointer = new WeakMap();
    // The video's clock: wall time, slowed to 1/factor inside fast().
    this.factor = slow;
    this.mark = { wall: 0, video: 0 };
    this.breaks = []; // [wall ms, video s, factor]: how to place a frame stamped with wall time
  }

  async open() {
    // Dark mode: the app follows the system setting, and the videos keep to dark.
    this.context = await this.browser.newContext({ viewport: VIEWPORT, deviceScaleFactor: this.scale, colorScheme: "dark" });
    await this.context.addInitScript(CURSOR);
  }

  /** Seconds of video so far. */
  now() {
    if (!this.mark.wall) return 0; // before start(): nothing filmed yet
    return this.mark.video + (Date.now() - this.mark.wall) / 1000 / this.factor;
  }

  start() {
    this.mark = { wall: Date.now(), video: 0 };
    this.breaks = [[this.mark.wall, 0, this.factor]];
  }

  setFactor(factor) {
    this.mark = { wall: Date.now(), video: this.now() };
    this.factor = factor;
    this.breaks.push([this.mark.wall, this.mark.video, factor]);
    return this.pace(this.page);
  }

  /** Waits `ms` of video time: a person's pause, slowed with everything else while filming slowly. */
  pause(ms) {
    return sleep(ms * this.factor);
  }

  /** Slows the page's CSS animations and the pointer's own to the filming speed. */
  async pace(page) {
    if (!page) return;
    await page.evaluate((k) => (window.__helpSlow = k), this.factor).catch(() => {});
    if (page === this.page && this.cdp) {
      await this.cdp.send("Animation.enable").catch(() => {});
      await this.cdp.send("Animation.setPlaybackRate", { playbackRate: 1 / this.factor }).catch(() => {});
    }
  }

  videoTime(wallMs) {
    // The opening card is on camera before start(), and a card that doesn't move sends no frame after it:
    // a frame from before the video is what the video opens on.
    if (!this.breaks.length) return 0;
    let at = this.breaks[0];
    for (const b of this.breaks) if (b[0] <= wallMs) at = b;
    return Math.max(0, at[1] + (wallMs - at[0]) / 1000 / at[2]);
  }

  duration(id) {
    const segment = this.segments.get(id);
    if (!segment) throw new Error(`no segment "${id}" in script.json`);
    return this.timings?.[id]?.duration ?? segment.est ?? segment.text.length / 15.5;
  }

  /** Waits until the video clock reaches `videoSeconds`. */
  async until(videoSeconds) {
    while (this.now() < videoSeconds) {
      await sleep(Math.min(30, (videoSeconds - this.now()) * 1000 * this.factor));
    }
  }

  /** A narrated step: the line starts now, `fn` acts while it is said, and the beat ends when both are done. */
  async beat(id, fn = async () => {}) {
    const segment = this.segments.get(id);
    const expected = this.script.segments[this.beats.length]?.id;
    if (id !== expected) throw new Error(`beat "${id}" is out of order: script.json has "${expected}" next`);
    const at = this.now();
    const duration = this.duration(id);
    this.beats.push({ id, at, duration });
    this.current = { at, duration, text: segment.text };
    console.log(`${at.toFixed(1).padStart(6)}s  ${id}`);
    await fn();
    const end = at + duration + (segment.pad ?? 0.6);
    await this.until(end);
  }

  /** Estimated video second when `phrase` starts in the current beat's line. */
  saidAt(phrase) {
    if (!this.current) throw new Error(`said("${phrase}") called outside a beat`);
    const { at, duration, text } = this.current;
    const index = text.indexOf(phrase);
    if (index < 0) throw new Error(`"${phrase}" is not in: ${text}`);
    return at + (duration * index) / text.length;
  }

  /** Wait until the current line reaches `phrase` (or `lead` seconds before it). */
  async said(phrase, { lead = 0 } = {}) {
    await this.until(this.saidAt(phrase) - lead);
  }

  async wait(seconds) {
    await sleep(seconds * 1000 * this.factor);
  }

  /** Plays the waiting inside `fn` `factor` times faster, with a badge on the page that says so. */
  async fast(factor, fn) {
    const page = this.page;
    await page.evaluate((f) => {
      const badge = document.createElement("div");
      badge.id = "__helpFast";
      badge.textContent = `${f}× speed`;
      badge.style.cssText =
        "position:fixed;left:50%;bottom:16px;transform:translateX(-50%);z-index:2147483646;padding:4px 10px;border-radius:6px;" +
        "font:600 13px system-ui,sans-serif;color:#fff;background:rgba(15,19,28,.82);pointer-events:none;";
      document.documentElement.appendChild(badge);
    }, factor);
    await this.setFactor(this.slow * factor);
    try {
      return await fn();
    } finally {
      await this.setFactor(this.slow);
      await page.evaluate(() => document.getElementById("__helpFast")?.remove());
    }
  }

  /** A new page in the recording's browser (not on camera until show()). */
  async newPage(url, { context = this.context } = {}) {
    const page = await context.newPage();
    page.on("pageerror", (error) => console.error("page error:", error.message));
    // `exuvia serve` prints its address a moment before it listens there, so on a slow machine (the
    // video container) the page can come before the server: try again until it answers.
    for (const end = Date.now() + 30000; url; await page.waitForTimeout(250)) {
      try {
        await page.goto(url);
        break;
      } catch (error) {
        if (!/ERR_CONNECTION_REFUSED/.test(error.message) || Date.now() > end) throw error;
      }
    }
    return page;
  }

  /**
   * Another browser window with its own cookies, for a second person signed in beside the first
   * (pass it to newPage as `context`). `label` names it in a corner of each of its pages. `headers` go
   * with each of its requests: who the person is, as a sign-in proxy in front of a hub would say
   * (EXUVIA_AUTH=headers), for a hub filmed without one.
   */
  async window({ label, headers } = {}) {
    const context = await this.browser.newContext({
      viewport: VIEWPORT,
      deviceScaleFactor: this.scale,
      colorScheme: "dark",
      ...(headers ? { extraHTTPHeaders: headers } : {}),
    });
    await context.addInitScript(CURSOR);
    if (label) {
      await context.addInitScript((text) => {
        if (window !== window.top) return; // a view in the page is not a window of its own
        const put = () => {
          if (document.getElementById("__helpWindow") || !document.body) return;
          const tag = document.createElement("div");
          tag.id = "__helpWindow";
          tag.textContent = text;
          tag.style.cssText =
            "position:fixed;left:50%;top:9px;transform:translateX(-50%);z-index:2147483646;pointer-events:none;" +
            "padding:4px 12px;border-radius:999px;background:rgba(122,162,255,.92);color:#0b1020;" +
            "font:600 13px/1.4 system-ui,sans-serif;box-shadow:0 2px 10px rgba(0,0,0,.4)";
          document.body.appendChild(tag);
        };
        if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", put);
        else put();
      }, label);
    }
    return context;
  }

  /** A title card (card.html): the help video's name, its docs page and a drawing in dots (`art`, see card.js). */
  async card(params) {
    // Every video with a card has the same script, so it is bundled once a recording.
    this.bundled ??= execFileSync("bun", ["build", path.join(HELP, "tools", "card.js"), "--format=iife", "--outfile", path.join(HELP, "..", "shots", "card.js")], { stdio: ["ignore", "ignore", "inherit"] }) ?? true;
    const url = pathToFileURL(path.join(HELP, "tools", "card.html"));
    for (const [k, v] of Object.entries(params)) url.searchParams.set(k, v);
    const page = await this.newPage(url.href);
    await page.evaluate(() => window.__cardReady);
    await page.evaluate(() => window.__cardSeek(0));
    this.cards.set(page, []);
    return page;
  }

  /** Puts the camera on `page`. */
  async show(page) {
    if (this.cdp) {
      await this.cdp.send("Page.stopScreencast").catch(() => {});
      await this.cdp.detach().catch(() => {});
    }
    this.cdp = null;
    this.endCard();
    this.page = page;
    await page.bringToFront();
    if (this.cards.has(page)) {
      // Drawn after the take, a frame at a time (drawCards): only when it is on screen matters now.
      this.cards.get(page).push([this.now(), null]);
      return;
    }
    this.cdp = await page.context().newCDPSession(page);
    this.cdp.on("Page.screencastFrame", ({ data, metadata, sessionId }) => {
      this.cdp.send("Page.screencastFrameAck", { sessionId }).catch(() => {});
      const file = path.join(this.framesDir, `${String(this.frames.length).padStart(6, "0")}.jpg`);
      this.frames.push([this.videoTime(metadata.timestamp * 1000), file]);
      fs.writeFile(file, Buffer.from(data, "base64"), () => {});
    });
    await this.cdp.send("Page.startScreencast", {
      format: "jpeg",
      quality: 92,
      maxWidth: VIEWPORT.width * this.scale,
      maxHeight: VIEWPORT.height * this.scale,
    });
    await this.pace(page);
  }

  endCard() {
    const spans = this.cards.get(this.page);
    if (spans?.length) spans.at(-1)[1] ??= this.now();
  }

  /** The title cards' frames, for as long as each was on screen. Call when the film is over. */
  async drawCards({ fps = 30 } = {}) {
    for (const [page, spans] of this.cards)
      for (const [from, to] of spans) {
        await page.bringToFront();
        for (let i = 0; i / fps < to - from; i++) {
          await page.evaluate((t) => window.__cardSeek(t), i / fps);
          const file = path.join(this.framesDir, `${String(this.frames.length).padStart(6, "0")}.jpg`);
          await page.screenshot({ path: file, type: "jpeg", quality: 92 });
          this.frames.push([from + i / fps, file]);
        }
      }
  }

  // ---- the hand on the mouse ---------------------------------------------

  async move(x, y, { duration, on, lead = 0 } = {}) {
    const page = this.page;
    const from = this.pointer.get(page) ?? { x: VIEWPORT.width * 0.6, y: VIEWPORT.height * 0.7 };
    const distance = Math.hypot(x - from.x, y - from.y);
    const ms = duration ?? moveDuration(distance);
    if (on != null) {
      await this.until(this.saidAt(on) - lead - ms / 1000);
    }
    await page.evaluate(() => window.__helpCursorShow?.(true));
    const wallMs = ms * this.factor;
    if (wallMs <= 0) {
      await page.mouse.move(x, y);
    } else {
      // Pace steps against a wall-clock target (~30 fps of video time) so Playwright/CDP
      // IPC latency never compounds on top of `ms`.
      const start = performance.now();
      const end = start + wallMs;
      const stepMs = (1000 / MOVE_FPS) * this.factor;
      let next = start + stepMs;
      for (;;) {
        if (end - next < stepMs * 0.5) next = end;
        const wait = next - performance.now();
        if (wait > 0) await sleep(wait);
        const last = next >= end || performance.now() >= end;
        const progress = last ? 1 : Math.min(1, (performance.now() - start) / wallMs);
        const t = ease(progress);
        await page.mouse.move(from.x + (x - from.x) * t, from.y + (y - from.y) * t);
        if (last) break;
        next += stepMs;
        const now = performance.now();
        while (next <= now && next < end) next += stepMs;
      }
    }
    this.pointer.set(page, { x, y });
  }

  async point(locator, { dx = 0.5, dy = 0.5, duration, on, lead = 0 } = {}) {
    const targetAt = on != null ? this.saidAt(on) - lead : null;
    await locator.waitFor({ state: "visible", timeout: 30000 });
    if (targetAt != null) {
      // Estimate travel time before scrolling so off-screen targets don't jump early.
      const preview = await locator.boundingBox();
      const from = this.pointer.get(this.page) ?? { x: VIEWPORT.width * 0.6, y: VIEWPORT.height * 0.7 };
      const estDist = preview ? Math.hypot(preview.x + preview.width * dx - from.x, preview.y + preview.height * dy - from.y) : VIEWPORT.width;
      const estMs = duration ?? moveDuration(estDist);
      await this.until(targetAt - estMs / 1000);
    }
    await locator.scrollIntoViewIfNeeded();
    const box = await locator.boundingBox();
    await this.move(box.x + box.width * dx, box.y + box.height * dy, { duration });
    return box;
  }

  async click(locator, options = {}) {
    const before = options.before ?? CLICK_BEFORE_MS;
    const hold = options.hold ?? CLICK_HOLD_MS;
    const after = options.after ?? CLICK_AFTER_MS;
    const { on, lead = 0 } = options;
    const targetAt = on != null ? this.saidAt(on) - lead : null;
    await this.point(locator, {
      ...options,
      ...(on != null ? { on, lead: lead + before / 1000 } : {}),
    });
    if (targetAt != null) {
      await this.pause(Math.max(Math.min(before, 20), (targetAt - this.now()) * 1000));
    } else {
      await this.pause(before);
    }
    await this.page.mouse.down();
    await this.pause(hold);
    await this.page.mouse.up();
    await this.pause(after);
  }

  async hover(locator, seconds = 0.6, options = {}) {
    await this.point(locator, options);
    await this.wait(seconds);
  }

  /** Types like a person: a key at a time, at a speed that varies a little. */
  async type(text, { cps = 16 } = {}) {
    await this.page.evaluate(() => window.__helpCursorShow?.(false));
    for (const ch of text) {
      if (ch === "\n") await this.page.keyboard.press("Enter");
      else await this.page.keyboard.type(ch);
      await this.pause((1000 / cps) * (0.6 + Math.random() * 0.8));
    }
  }

  async press(key, pause = 120) {
    await this.page.keyboard.press(key);
    await this.pause(pause);
  }

  /** A keyboard shortcut, with its keycaps shown on screen. */
  async shortcut(key, pause = 600) {
    await this.page.evaluate((k) => window.__helpKeys?.(k.replace("Control", "Ctrl")), key);
    await this.pause(250);
    await this.page.keyboard.press(key);
    await this.pause(pause);
  }

  // ---- a code editor (CodeMirror) on the page ----------------------------

  /** Where a character of a CodeMirror document is on screen: line and column count from 1 and 0; col "end" is the line's end. */
  async codeAt(line, col, editor = this.page.locator(".cm-editor").first()) {
    await this.revealLine(line, editor);
    const handle = await editor.elementHandle();
    return this.page.evaluate(([root, line, col]) => {
      // CodeMirror draws only the lines near the screen, so the nth .cm-line is line n only
      // when the file is short. With line numbers, the line is the one level with its number.
      const number = [...root.querySelectorAll(".cm-lineNumbers .cm-gutterElement")].find((g) => g.textContent.trim() === String(line));
      const top = number?.getBoundingClientRect().top;
      const el = number
        ? [...root.querySelectorAll(".cm-line")].find((l) => Math.abs(l.getBoundingClientRect().top - top) < 3)
        : root.querySelectorAll(".cm-line")[line - 1];
      if (!el) throw new Error(`no line ${line}`);
      const text = el.textContent;
      const at = col === "end" ? text.length : col === "indent" ? text.length - text.trimStart().length : col;
      // The character at the column, among the line's text nodes, and its left edge. An empty range
      // before it would be at the end of the row above where a long line wraps just there.
      const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
      const range = document.createRange();
      let left = at, node, last;
      while ((node = walker.nextNode()) && left >= node.length) {
        left -= node.length;
        last = node;
      }
      if (node) {
        range.setStart(node, left);
        range.setEnd(node, left + 1);
      } else if (last?.length) {
        range.setStart(last, last.length - 1); // the end of the line: the last character's right edge
        range.setEnd(last, last.length);
        const rect = [...range.getClientRects()].at(-1) ?? range.getBoundingClientRect();
        return { x: rect.right, y: rect.top + rect.height / 2 };
      } else {
        const box = el.getBoundingClientRect();
        return { x: box.left + 2, y: box.top + box.height / 2 };
      }
      const rect = range.getClientRects()[0] ?? range.getBoundingClientRect();
      return { x: rect.left, y: rect.top + rect.height / 2 };
    }, [handle, line, col]);
  }

  /** Scrolls an editor with line numbers, with the mouse wheel, until `line` is on screen (a no-op when it is). */
  async revealLine(line, editor = this.page.locator(".cm-editor").first()) {
    const handle = await editor.elementHandle();
    for (let tries = 0; tries < 40; tries++) {
      // How far to scroll: 0 when the line is in view, else pixels (+ down, - up).
      const dy = await this.page.evaluate(([root, line]) => {
        const scroller = root.querySelector(".cm-scroller");
        const numbers = [...root.querySelectorAll(".cm-lineNumbers .cm-gutterElement")].filter((g) => /^\d+$/.test(g.textContent.trim()));
        if (!scroller || !numbers.length) return 0; // no line numbers: codeAt counts lines instead
        const view = scroller.getBoundingClientRect();
        const target = numbers.find((g) => g.textContent.trim() === String(line));
        if (target) {
          const box = target.getBoundingClientRect();
          if (box.top >= view.top + 8 && box.bottom <= view.bottom - 8) return 0;
          return box.top - (view.top + view.height / 2);
        }
        const first = Number(numbers[0].textContent);
        return (line < first ? -1 : 1) * view.height * 0.6;
      }, [handle, line]);
      if (!dy) return;
      const box = await editor.boundingBox();
      await this.move(box.x + box.width * 0.6, box.y + box.height * 0.5);
      const steps = Math.max(1, Math.round(Math.abs(dy) / 80));
      for (let i = 0; i < steps; i++) {
        await this.page.mouse.wheel(0, dy / steps);
        await this.pause(30);
      }
      await this.pause(120);
    }
  }

  /** Selects code with the mouse, from (line, col) to (line, col), as a person drags across it. */
  async selectCode(from, to, editor, options = {}) {
    const before = options.before ?? CLICK_BEFORE_MS;
    const after = options.after ?? CLICK_AFTER_MS;
    const { on, lead = 0, duration = 300 } = options;
    const targetAt = on != null ? this.saidAt(on) - lead : null;
    const a = await this.codeAt(from[0], from[1], editor);
    const b = await this.codeAt(to[0], to[1], editor);
    await this.move(a.x, a.y, on != null ? { on, lead: lead + before / 1000 } : {});
    if (targetAt != null) {
      await this.pause(Math.max(Math.min(before, 20), (targetAt - this.now()) * 1000));
    } else {
      await this.pause(before);
    }
    await this.page.mouse.down();
    await this.move(b.x, b.y, { duration });
    await this.page.mouse.up();
    await this.pause(after);
  }

  /** Clicks in code at (line, col). */
  async clickCode(line, col, editor, options = {}) {
    const before = options.before ?? CLICK_BEFORE_MS;
    const hold = options.hold ?? CLICK_HOLD_MS;
    const after = options.after ?? CLICK_AFTER_MS;
    const { on, lead = 0, duration } = options;
    const targetAt = on != null ? this.saidAt(on) - lead : null;
    const a = await this.codeAt(line, col, editor);
    await this.move(a.x, a.y, {
      duration,
      ...(on != null ? { on, lead: lead + before / 1000 } : {}),
    });
    if (targetAt != null) {
      await this.pause(Math.max(Math.min(before, 20), (targetAt - this.now()) * 1000));
    } else {
      await this.pause(before);
    }
    await this.page.mouse.down();
    await this.pause(hold);
    await this.page.mouse.up();
    await this.pause(after);
  }

  // ---- terminals ----------------------------------------------------------

  /** A terminal window: bash in a pseudo-terminal (terminal.py), drawn in its own page. */
  async terminal({ port, home, cwd, title }) {
    const child = spawn("python3", [path.join(HELP, "tools", "terminal.py"), "--port", String(port), "--home", home, ...(cwd ? ["--cwd", cwd] : []), "--title", title ?? "Terminal"], {
      stdio: ["ignore", "pipe", "inherit"],
    });
    this.children.push(child);
    await new Promise((resolve, reject) => {
      child.stdout.once("data", resolve);
      child.once("exit", (code) => reject(new Error(`terminal.py exited (${code})`)));
    });
    const page = await this.newPage(`http://127.0.0.1:${port}/`);
    await page.waitForFunction("window.READY === true");
    return new Terminal(this, page);
  }

  close() {
    for (const child of this.children) child.kill("SIGTERM");
  }
}

export class Terminal {
  constructor(studio, page) {
    this.studio = studio;
    this.page = page;
  }

  text() {
    return this.page.evaluate(() => window.screenText());
  }

  /** Waits until the screen's text matches `pattern` (past what was there before, when `since` is given). */
  async waitFor(pattern, { since = 0, timeout = 120000 } = {}) {
    const end = Date.now() + timeout;
    for (;;) {
      const text = (await this.text()).slice(since);
      if (pattern.test(text)) return text;
      if (Date.now() > end) throw new Error(`terminal: timed out waiting for ${pattern}; screen ends:\n${text.slice(-600)}`);
      await sleep(100);
    }
  }

  /** Types a command and presses Enter; unless `wait` is false, waits for the prompt to come back (or for `until`). */
  async run(command, { wait = true, until, cps = 17, timeout } = {}) {
    if (this.studio.page !== this.page) throw new Error("terminal.run: this terminal is not on camera");
    const since = (await this.text()).length;
    await this.studio.type(command, { cps });
    await this.studio.pause(250);
    await this.page.keyboard.press("Enter");
    if (until) return this.waitFor(until, { since, timeout });
    // Done when the last line is a bare prompt again: the folder, a dollar, nothing typed after it.
    if (wait) return this.waitFor(/(^|\n)[~/]\S* \$ ?$/, { timeout });
  }

  /** Pastes text into the shell at once, as from the clipboard. */
  async paste(text) {
    await this.page.evaluate((t) => window.term.paste(t), text);
  }

  /** Ctrl+C (shown on screen), then waits for the shell's prompt. */
  async interrupt() {
    // The prompt may come back on the line the terminal echoed ^C on.
    const prompt = /(^|\n)(\^C)?[~/]\S* \$ ?$/;
    // A second Ctrl+C after a few seconds, as a person would press it when the first does
    // nothing: `exuvia serve` waits for open browser tabs on the first (rlancer/exuvia#246).
    for (let tries = 0; ; tries++) {
      await this.studio.shortcut("Control+c", 200);
      try {
        return await this.waitFor(prompt, { timeout: tries < 2 ? 3000 : 30000 });
      } catch (error) {
        if (tries >= 2) throw error;
      }
    }
  }
}
