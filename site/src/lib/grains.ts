// A word of the hero's headline that breaks into dots and comes together as
// another (components/Hero.astro). It moves the way the field of dots beside it
// does (clouds.ts): as long, swept from one end, and in the colours of the app
// the field is turning into. The dots are gone once they have landed, and the
// word is text again.
import { MOLT } from "./clouds";

interface Grain {
  from: [number, number];
  to: [number, number];
  /** When it leaves, as a share of the change. */
  wait: number;
  stray: [number, number];
  tone: number[];
}
/** The headline's own colour (--text). */
const TEXT = [232, 234, 240];
const clamp = (t: number) => Math.min(1, Math.max(0, t));
const ease = (t: number) => t * t * t * (t * (t * 6 - 15) + 10);

export class Grains {
  private canvas = document.createElement("canvas");
  private pen = this.canvas.getContext("2d");
  private grains: Grain[] = [];
  private size = 2;
  private t = 1;

  /** `word` holds the text, alone on the line `line`, which places the dots. */
  constructor(private line: HTMLElement, private word: HTMLElement) {
    this.canvas.setAttribute("aria-hidden", "true");
  }

  get busy() {
    return this.t < 1;
  }

  /** Where a dot is, `t` of the way through the change. */
  private at({ from, to, wait, stray }: Grain, t: number) {
    const k = ease(clamp((t - wait) / 0.38));
    const off = Math.sin(Math.PI * k);
    return { off, x: from[0] + (to[0] - from[0]) * k + stray[0] * off, y: from[1] + (to[1] - from[1]) * k + stray[1] * off };
  }

  /** The points of the word that is there now, from its line's top left, from left to right. */
  private ink(w: number, h: number): [number, number][] {
    const sheet = document.createElement("canvas");
    [sheet.width, sheet.height] = [w, h];
    const pen = sheet.getContext("2d", { willReadFrequently: true })!;
    const { fontWeight, fontSize, fontFamily } = getComputedStyle(this.word);
    pen.font = `${fontWeight} ${fontSize} ${fontFamily}`;
    const { fontBoundingBoxAscent: up, fontBoundingBoxDescent: down } = pen.measureText("x");
    // Letter by letter, where the page sets them: not every browser can space a canvas's text.
    const { left } = this.line.getBoundingClientRect();
    const range = document.createRange();
    const text = this.word.firstChild!;
    [...this.word.textContent!].forEach((letter, i) => {
      range.setStart(text, i);
      range.setEnd(text, i + 1);
      pen.fillText(letter, range.getBoundingClientRect().left - left, h / 2 + (up - down) / 2);
    });
    const { data } = pen.getImageData(0, 0, w, h);
    const points: [number, number][] = [];
    for (let x = 0; x < w; x += this.size)
      for (let y = 0; y < h; y += this.size) if (data[(y * w + x) * 4 + 3] > 110) points.push([x, y]);
    return points;
  }

  /** Turns the word into `next`, from wherever its dots are. */
  change(next: string, palette: number[][]) {
    const em = parseFloat(getComputedStyle(this.word).fontSize);
    const [w, h] = [Math.ceil(em * 9), Math.round(this.line.offsetHeight)];
    this.size = Math.max(1, Math.round(em / 34));
    const from = this.busy
      ? this.grains.map((g): [number, number] => [this.at(g, this.t).x, this.at(g, this.t).y]).sort((a, b) => a[0] - b[0])
      : this.ink(w, h);
    this.word.textContent = next;
    const to = this.ink(w, h);
    if (!this.pen || !from.length || !to.length) return this.settle();

    const count = Math.max(from.length, to.length);
    this.grains = Array.from({ length: count }, (_, i) => ({
      from: from[Math.floor((i * from.length) / count)],
      to: to[Math.floor((i * to.length) / count)],
      wait: (i / count) * 0.5 + Math.random() * 0.12,
      stray: [(Math.random() - 0.3) * em, (Math.random() - 0.5) * 1.7 * em],
      tone: palette[Math.floor(Math.random() * palette.length)],
    }));
    // The dots fly past the edges of the line, so the canvas is larger than it.
    const room = Math.ceil(em * 1.3);
    const ratio = Math.min(2, devicePixelRatio || 1);
    [this.canvas.width, this.canvas.height] = [(w + room * 2) * ratio, (h + room * 2) * ratio];
    this.canvas.style.cssText = `left:${-room}px;top:${-room}px;width:${w + room * 2}px;height:${h + room * 2}px`;
    this.pen.setTransform(ratio, 0, 0, ratio, room * ratio, room * ratio);
    this.line.append(this.canvas);
    this.t = 0;
    this.draw(0);
  }

  /** One frame, `dt` seconds after the last. */
  draw(dt: number) {
    if (!this.busy || !this.pen) return;
    this.t += dt / (MOLT * 1.06);
    if (!this.busy) return this.settle();
    const { pen, canvas, size } = this;
    pen.save();
    pen.resetTransform();
    pen.clearRect(0, 0, canvas.width, canvas.height);
    pen.restore();
    // The text takes over from the dots as the last of them land.
    this.word.style.opacity = String(clamp((this.t - 0.9) / 0.08));
    pen.globalAlpha = 1 - clamp((this.t - 0.94) / 0.06);
    for (const grain of this.grains) {
      const { off, x, y } = this.at(grain, this.t * 1.06);
      const lit = Math.min(1, off * 1.6);
      const [r, g, b] = TEXT.map((v, k) => Math.round(v + (grain.tone[k] - v) * lit));
      pen.fillStyle = `rgb(${r},${g},${b})`;
      pen.fillRect(x, y, size, size);
    }
  }

  /** The word as text, at once. */
  settle() {
    this.t = 1;
    this.grains = [];
    this.word.style.removeProperty("opacity");
    this.canvas.remove();
  }
}
