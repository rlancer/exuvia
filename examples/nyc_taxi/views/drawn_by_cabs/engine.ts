import type { Rides, Skyline } from "./data";
import { APP, CAB, COS, DAY, SIN, SQUARE, begunBefore, route } from "./data";
import { DOT_FS, DOT_VS, GROUND_FS, GROUND_VS, RIDE_FS, RIDE_VS, TOWER_FS, TOWER_VS } from "./shaders";

/** One shot: where the camera is, the time, and what is out on the streets. */
export interface Scene {
  /** The spot in the middle of the shot, in meters, and how many meters of it fit from top to bottom. */
  x: number;
  y: number;
  span: number;
  /** 0 looks straight down. `head` is the compass direction that is up. Degrees. */
  pitch: number;
  head: number;
  /** Where the middle of the shot sits on the screen, in clip units. */
  sx: number;
  sy: number;
  /** Minutes since 5 a.m. */
  t: number;
  /** How dark the print of the city is. */
  print: number;
  /** The rides of the Friday: how bright, how many of them, and how bright the ones not picked are. */
  cabs: number;
  share: number;
  rest: number;
  /** The cabs and the app cars of the latest Friday, as a part of all of them. */
  nowCabs: number;
  apps: number;
  /** The skyline of rides begun: how high, and the minutes it counts. */
  rise: number;
  window: number;
  /** The rides of one corner. */
  lines: number;
}
export interface Size {
  w: number;
  h: number;
}
export interface Place {
  x: number;
  y: number;
  visible: boolean;
}
export interface Print {
  url: string;
  west: number;
  north: number;
  wide: number;
  tall: number;
}

const RAD = Math.PI / 180;
const LENS = Math.tan(17 * RAD);
/** Minutes that pass in a second while nobody scrolls, and how many before the hands go back. */
const HURRY = 1.5;
const LAP = 36;
/** How fast each quantity follows its target, per second. */
const PACE: Partial<Record<keyof Scene, number>> = { t: 3.4, print: 3, cabs: 3, share: 4, apps: 4, nowCabs: 3, rest: 3, lines: 5, rise: 2.6 };
/** A ride longer than this is a meter somebody forgot. */
const LONGEST = 100;
/** Numbers to a piece of a ride, and to a dot. */
const PIECE = 7;
const DOT = 4;
const MOST = 60_000;
/** Corners a straight piece of a ride has. */
const STRIP = new Float32Array([0, -1, 1, -1, 0, 1, 1, 1]);

type Program = "ground" | "ride" | "dot" | "tower";
type Vec = [number, number, number];

/** Whether there is room for the words beside the picture; if not, they go under it. */
export const isWide = ({ w, h }: Size) => w > 820 || w > h;

/** A shot with `wide` by `tall` meters in the part of the screen that the words leave free. */
export function framed(x: number, y: number, wide: number, tall: number, size: Size, room?: { x: number; y: number; w: number; h: number }): Pick<Scene, "x" | "y" | "span" | "sx" | "sy"> {
  const { w, h } = size;
  const free = room ?? (isWide(size) ? { x: 0.36, y: 0.08, w: 0.62, h: 0.76 } : { x: 0, y: 0.07, w: 1, h: 0.42 });
  const span = Math.max(tall / free.h, (wide / free.w) * (h / w));
  return { x, y, span, sx: (free.x + free.w / 2) * 2 - 1, sy: 1 - (free.y + free.h / 2) * 2 };
}

export class Engine {
  scene: Scene;
  target: Scene;
  /** Scenes change at once instead of moving, and the day stands still. */
  readonly calm: boolean;
  dark: boolean;
  /** Minutes the day has moved on by itself. */
  drift = 0;
  /** Set while exploring: the time is given, and nothing drifts. */
  held = false;
  onFrame: ((scene: Scene, dt: number) => void) | null = null;
  w = 1;
  h = 1;

  private gl: WebGL2RenderingContext;
  private programs: Record<Program, { id: WebGLProgram; at: (name: string) => WebGLUniformLocation | null }>;
  private vaos: Record<Program | "line", WebGLVertexArrayObject>;
  private textures: WebGLTexture[] = [];
  private shown = [0, 0];
  private ready = [false, false];
  private pieces = new Float32Array(MOST * PIECE);
  private dots = new Float32Array(MOST * DOT);
  private pieceBuffer: WebGLBuffer;
  private dotBuffer: WebGLBuffer;
  private lineBuffer: WebGLBuffer;
  private lineCount = 0;
  private lineLight = 1;
  private tallBuffer: WebGLBuffer;
  private atBuffer: WebGLBuffer;
  private tall = new Float32Array(0);
  private friday: Rides | null = null;
  private latest: Rides | null = null;
  private city: Skyline | null = null;
  private picks: Uint8Array | null = null;
  private px = new Float32Array(256);
  private py = new Float32Array(256);
  private sweep: Vec = [0, 0, 1];
  private raf = 0;
  private last = 0;
  private speed = 0;
  private scale = Math.min(devicePixelRatio || 1, 2);
  private slow = 0;
  private dirty = true;
  private gone = false;
  private eye: Vec = [0, 0, 1];
  private right: Vec = [1, 0, 0];
  private up: Vec = [0, 1, 0];
  private front: Vec = [0, 0, -1];

  constructor(private canvas: HTMLCanvasElement, private prints: Print[], scene: Scene, dark: boolean, calm: boolean) {
    const gl = canvas.getContext("webgl2", { antialias: true, alpha: false, powerPreference: "high-performance" });
    if (!gl) throw new Error("no WebGL2 context");
    this.gl = gl;
    this.scene = { ...scene };
    this.target = { ...scene };
    this.dark = dark;
    this.sweep = [dark ? 1 : 0, dark ? 1 : 0, 1];
    this.calm = calm;
    this.programs = {
      ground: this.program(GROUND_VS, GROUND_FS),
      ride: this.program(RIDE_VS, RIDE_FS),
      dot: this.program(DOT_VS, DOT_FS),
      tower: this.program(TOWER_VS, TOWER_FS),
    };
    this.vaos = { ground: gl.createVertexArray()!, ride: gl.createVertexArray()!, line: gl.createVertexArray()!, dot: gl.createVertexArray()!, tower: gl.createVertexArray()! };
    this.point("ground", "ground", this.buffer(new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1])), 8, [["aCorner", 2]]);
    const strip = this.buffer(STRIP);
    this.pieceBuffer = this.buffer(new Float32Array(0));
    this.lineBuffer = this.buffer(new Float32Array(0));
    for (const [vao, buffer] of [["ride", this.pieceBuffer], ["line", this.lineBuffer]] as const) {
      this.point("ride", vao, strip, 8, [["aCorner", 2]]);
      this.point("ride", vao, buffer, PIECE * 4, [["aPiece", 4], ["aLight", 3]], 1);
    }
    this.dotBuffer = this.buffer(new Float32Array(0));
    this.point("dot", "dot", this.dotBuffer, DOT * 4, [["aDot", 4]]);
    this.point("tower", "tower", this.buffer(cube()), 24, [["aCube", 3], ["aFace", 3]]);
    this.atBuffer = this.buffer(new Float32Array(0));
    this.tallBuffer = this.buffer(new Float32Array(0));
    this.point("tower", "tower", this.atBuffer, 8, [["aAt", 2]], 1);
    this.point("tower", "tower", this.tallBuffer, 4, [["aTall", 1]], 1);
    gl.bindVertexArray(null);
    prints.forEach((print, n) => this.picture(print.url, n));
    this.raf = requestAnimationFrame(this.tick);
  }

  dispose(): void {
    this.gone = true;
    cancelAnimationFrame(this.raf);
    this.onFrame = null;
  }

  setFriday(rides: Rides, city: Skyline): void {
    const { gl } = this;
    this.friday = rides;
    this.city = city;
    this.tall = new Float32Array(city.count);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.atBuffer);
    gl.bufferData(gl.ARRAY_BUFFER, city.at, gl.STATIC_DRAW);
    this.dirty = true;
  }

  setLatest(rides: Rides): void {
    this.latest = rides;
    this.dirty = true;
  }

  /** The Friday's rides that are drawn in full: 1 for those, 0 for the rest, or null for all of them. */
  setPicks(picks: Uint8Array | null): void {
    this.picks = picks;
    this.dirty = true;
  }

  /** The whole ways of these rides, as lines on the ground. */
  setLines(which: number[]): void {
    const { gl, friday, px, py } = this;
    const out: number[] = [];
    if (friday)
      for (const i of which) {
        const n = route(friday, i, px, py);
        for (let k = 1; k < n; k++) out.push(px[k - 1], py[k - 1], px[k], py[k], 1, 1, CAB);
      }
    gl.bindBuffer(gl.ARRAY_BUFFER, this.lineBuffer);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(out), gl.STATIC_DRAW);
    this.lineCount = out.length / PIECE;
    // A thousand lines on top of each other are as bright as ten beside each other.
    this.lineLight = Math.max(0.035, Math.min(0.6, 2.4 / Math.sqrt(which.length || 1)));
    this.dirty = true;
  }

  /** Go to a scene without the trip. */
  jump(scene: Partial<Scene>): void {
    Object.assign(this.target, scene);
    Object.assign(this.scene, scene);
    this.dirty = true;
  }

  /** The time on the clock, with what has gone by on its own. */
  get time(): number {
    return Math.max(0, Math.min(DAY, this.scene.t + (this.held ? 0 : this.drift)));
  }

  /** Where a spot is on the page, in CSS pixels. */
  project(x: number, y: number, z = 0): Place {
    const { eye, right, up, front, scene } = this;
    const d: Vec = [x - eye[0], y - eye[1], z - eye[2]];
    const dot = (v: Vec) => d[0] * v[0] + d[1] * v[1] + d[2] * v[2];
    const away = dot(front);
    const px = (dot(right) * this.h) / this.w / LENS / away + scene.sx;
    const py = dot(up) / LENS / away + scene.sy;
    return { x: ((px + 1) / 2) * this.w, y: ((1 - py) / 2) * this.h, visible: away > 0 && Math.abs(px) < 1.02 && Math.abs(py) < 1.02 };
  }

  /** How high the tallest tower at a spot is, in meters. */
  topAt(x: number, y: number): number {
    const { city, tall, scene } = this;
    if (!city || scene.rise < 0.01) return 0;
    const [u, v] = [(x * COS - y * SIN) / SQUARE - 0.5, (x * SIN + y * COS) / SQUARE - 0.5];
    let most = 0;
    for (let n = 0; n < city.count; n++) if (tall[n] > most && Math.abs(city.at[n * 2] - u) < 1.2 && Math.abs(city.at[n * 2 + 1] - v) < 1.2) most = tall[n];
    return most * scene.rise;
  }

  /** The spot under a point of the page, or null for the sky. */
  ground(px: number, py: number): [number, number] | null {
    const { eye, right, up, front, scene } = this;
    const x = (((px / this.w) * 2 - 1 - scene.sx) * LENS * this.w) / this.h;
    const y = (1 - (py / this.h) * 2 - scene.sy) * LENS;
    const dir = [0, 1, 2].map((k) => front[k] + right[k] * x + up[k] * y);
    if (dir[2] > -0.02) return null;
    const far = -eye[2] / dir[2];
    return [eye[0] + dir[0] * far, eye[1] + dir[1] * far];
  }

  private tick = (time: number) => {
    this.raf = requestAnimationFrame(this.tick);
    const dt = Math.min(0.1, (time - this.last) / 1000 || 0.016);
    this.last = time;
    const { scene, target } = this;
    let moved = this.dirty || this.canvas.clientWidth !== this.w || this.canvas.clientHeight !== this.h;
    const was = this.time;
    for (const key of Object.keys(target) as (keyof Scene)[]) {
      const gap = target[key] - scene[key];
      if (gap === 0) continue;
      moved = true;
      const near = this.calm || Math.abs(gap) < 1e-4 * Math.max(1, Math.abs(target[key]));
      // How much a shot takes in changes by the factor, or coming close would brake hard at the end.
      if (key === "span") scene.span = near ? target.span : scene.span * (target.span / scene.span) ** (1 - Math.exp(-dt * 2.3));
      else scene[key] = near ? target[key] : scene[key] + gap * (1 - Math.exp(-dt * (PACE[key] ?? 2.3)));
    }
    const out = (scene.cabs > 0.01 && this.friday) || ((scene.apps > 0.01 || scene.nowCabs > 0.01) && this.latest);
    if (out && !this.calm && !this.held) {
      this.drift += dt * HURRY;
      if (this.drift > LAP) this.drift = 0;
      moved = true;
    }
    this.speed += (Math.min(400, Math.abs(this.time - was) / dt) - this.speed) * (1 - Math.exp(-dt * 6));
    // Night comes from the east, and so does the day.
    const s = this.sweep;
    const now = this.dark ? 1 : 0;
    if (s[1] !== now) {
      [s[0], s[1], s[2]] = s[2] >= 1 ? [s[1], now, 0] : [s[1], now, 1 - s[2]];
      if (this.calm) s[2] = 1;
    }
    if (s[2] < 1) {
      s[2] = Math.min(1, s[2] + dt / 1.7);
      moved = true;
    }
    this.ready.forEach((ready, n) => {
      if (!ready || this.shown[n] >= 1) return;
      this.shown[n] = this.calm ? 1 : Math.min(1, this.shown[n] + dt * 1.4);
      moved = true;
    });
    if (moved) {
      this.dirty = false;
      // A machine that cannot keep up gets fewer pixels, not fewer frames.
      this.slow = this.slow * 0.96 + (dt > 0.034 ? 0.04 : 0);
      if (this.slow > 0.7 && this.scale > 0.8) {
        this.scale = Math.max(0.8, this.scale * 0.8);
        this.slow = 0;
      }
      this.draw();
    }
    this.onFrame?.(scene, dt);
  };

  /** How dark it is at a point of the page across, 0 to 1. */
  darkAt(x: number, y: number): number {
    const [from, to, k] = this.sweep;
    const at = (x / this.w) * 2 - 1 + (1 - (y / this.h) * 2) * 0.12;
    const edge = 1.45 - k * 2.9;
    const m = Math.max(0, Math.min(1, (at - edge + 0.3) / 0.6));
    return from + (to - from) * m * m * (3 - 2 * m);
  }

  private look(): void {
    const { x, y, span, pitch, head } = this.scene;
    const [p, a] = [pitch * RAD, head * RAD];
    const way: Vec = [Math.sin(a), Math.cos(a), 0];
    const far = span / 2 / LENS;
    this.front = [way[0] * Math.sin(p), way[1] * Math.sin(p), -Math.cos(p)];
    this.up = [way[0] * Math.cos(p), way[1] * Math.cos(p), Math.sin(p)];
    this.right = [Math.cos(a), -Math.sin(a), 0];
    this.eye = [x - this.front[0] * far, y - this.front[1] * far, -this.front[2] * far];
  }

  /** The rides under way at a minute, as pieces and dots. */
  private gather(): { pieces: number; dots: number } {
    const { scene, pieces, dots, px, py, picks } = this;
    const t = this.time;
    let [n, m] = [0, 0];
    // Before the hands go back, everyone fades.
    const lap = this.held || this.calm ? 1 : Math.min(1, this.drift * 1.2, (LAP - this.drift) * 0.7);
    const tail = Math.min(9, 0.75 + this.speed * 0.05);
    const add = (r: Rides, i: number, light: number, kind: number) => {
      const gone = t - r.start[i];
      const mins = r.mins[i];
      if (gone <= 0 || gone >= mins || n >= MOST - 40 || m >= MOST - 1) return;
      const k = route(r, i, px, py);
      let whole = 0;
      for (let j = 1; j < k; j++) whole += Math.hypot(px[j] - px[j - 1], py[j] - py[j - 1]);
      const to = (whole * gone) / mins;
      const from = Math.max(0, (whole * (gone - tail)) / mins);
      const bright = light * Math.min(1, gone * 3, (mins - gone) * 3);
      const lit = (s: number) => (bright * (s - from)) / Math.max(1, to - from);
      let past = 0;
      for (let j = 1; j < k && past < to; j++) {
        const long = Math.hypot(px[j] - px[j - 1], py[j] - py[j - 1]);
        const [a, b] = [Math.max(from, past), Math.min(to, past + long)];
        if (b > a) {
          const [dx, dy] = [(px[j] - px[j - 1]) / long, (py[j] - py[j - 1]) / long];
          const o = n++ * PIECE;
          pieces[o] = px[j - 1] + dx * (a - past);
          pieces[o + 1] = py[j - 1] + dy * (a - past);
          pieces[o + 2] = px[j - 1] + dx * (b - past);
          pieces[o + 3] = py[j - 1] + dy * (b - past);
          pieces[o + 4] = lit(a);
          pieces[o + 5] = lit(b);
          pieces[o + 6] = kind;
          if (b === to) {
            const d = m++ * DOT;
            dots[d] = pieces[o + 2];
            dots[d + 1] = pieces[o + 3];
            dots[d + 2] = bright;
            dots[d + 3] = kind;
          }
        }
        past += long;
      }
    };
    const first = (run: Int32Array, minute: number) => run[Math.max(0, Math.min(DAY, Math.floor(minute)))];
    if (this.friday && scene.cabs > 0.01) {
      const r = this.friday;
      const most = scene.share >= 0.999 ? 256 : scene.share * 256;
      const to = first(r.runs[0], t + 1);
      for (let i = first(r.runs[0], t - LONGEST); i < to; i++) if (r.seed[i] < most) add(r, i, scene.cabs * lap * (picks && !picks[i] ? scene.rest : 1), CAB);
    }
    if (this.latest)
      for (const kind of [CAB, APP]) {
        const part = kind === CAB ? scene.nowCabs : scene.apps;
        if (part <= 0.004) continue;
        const r = this.latest;
        const to = first(r.runs[kind], t + 1);
        // Cabs come in together; app cars month by month.
        const most = kind === APP ? part * 256 : 256;
        for (let i = first(r.runs[kind], t - LONGEST); i < to; i++) if (r.seed[i] < most) add(r, i, (kind === CAB ? part : 1) * lap, kind);
      }
    return { pieces: n, dots: m };
  }

  private draw(): void {
    const { gl, canvas, scene } = this;
    this.w = canvas.clientWidth || 1;
    this.h = canvas.clientHeight || 1;
    const [W, H] = [Math.max(1, Math.round(this.w * this.scale)), Math.max(1, Math.round(this.h * this.scale))];
    if (canvas.width !== W || canvas.height !== H) {
      canvas.width = W;
      canvas.height = H;
    }
    this.look();
    gl.viewport(0, 0, W, H);
    gl.clear(gl.DEPTH_BUFFER_BIT);
    gl.disable(gl.BLEND);
    gl.disable(gl.DEPTH_TEST);
    let at = this.use("ground", "ground", W, H);
    ["uCity", "uCore"].forEach((name, n) => {
      gl.activeTexture(gl.TEXTURE0 + n);
      gl.bindTexture(gl.TEXTURE_2D, this.textures[n]);
      gl.uniform1i(at(name), n);
      const p = this.prints[n];
      gl.uniform4f(at(`${name}Box`), p.west, p.north, p.wide, p.tall);
    });
    gl.uniform1f(at("uPrint"), scene.print * this.shown[0]);
    gl.uniform1f(at("uLoaded"), this.shown[1]);
    // From far away a street is thinner than a pixel, and needs the ink of its neighbors.
    gl.uniform1f(at("uHeavy"), Math.max(0.85, Math.min(1.45, 0.62 + (scene.span / H) * 0.045)));
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);

    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    if (scene.lines > 0.01 && this.lineCount) {
      at = this.use("ride", "line", W, H);
      gl.uniform1f(at("uWidth"), 1.1 * this.scale);
      gl.uniform1f(at("uDim"), this.lineLight * scene.lines);
      gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, this.lineCount);
    }

    if (scene.rise > 0.01 && this.city) {
      const { city, tall } = this;
      const t = this.time;
      const [from, to] = [Math.max(0, t - scene.window), Math.min(DAY, t + scene.window)];
      for (let n = 0; n < city.count; n++) tall[n] = ((begunBefore(city, n, to) - begunBefore(city, n, from)) * 60) / Math.max(20, to - from);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.tallBuffer);
      gl.bufferData(gl.ARRAY_BUFFER, tall, gl.DYNAMIC_DRAW);
      gl.enable(gl.DEPTH_TEST);
      at = this.use("tower", "tower", W, H);
      gl.uniform1f(at("uSquare"), SQUARE);
      gl.uniform1f(at("uRise"), scene.rise);
      gl.uniform2f(at("uGrid"), SIN, COS);
      gl.uniform1f(at("uSolid"), Math.min(1, scene.rise * 2));
      gl.drawArraysInstanced(gl.TRIANGLES, 0, 36, city.count);
    }

    const { pieces, dots } = this.gather();
    if (pieces) {
      const near = Math.max(0.75, Math.min(2.1, (9500 / scene.span) ** 0.5));
      gl.depthMask(false);
      at = this.use("ride", "ride", W, H);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.pieceBuffer);
      gl.bufferData(gl.ARRAY_BUFFER, this.pieces.subarray(0, pieces * PIECE), gl.DYNAMIC_DRAW);
      gl.uniform1f(at("uWidth"), 0.95 * near * this.scale);
      gl.uniform1f(at("uDim"), 1);
      gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, pieces);
      at = this.use("dot", "dot", W, H);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.dotBuffer);
      gl.bufferData(gl.ARRAY_BUFFER, this.dots.subarray(0, dots * DOT), gl.DYNAMIC_DRAW);
      gl.uniform1f(at("uSize"), 3.1 * near * this.scale);
      gl.drawArrays(gl.POINTS, 0, dots);
      gl.depthMask(true);
    }
    gl.bindVertexArray(null);
  }

  private use(name: Program, vao: Program | "line", W: number, H: number) {
    const { gl, scene } = this;
    const { id, at } = this.programs[name];
    gl.useProgram(id);
    gl.bindVertexArray(this.vaos[vao]);
    gl.uniform3f(at("uEye"), ...this.eye);
    gl.uniform3f(at("uRight"), ...this.right);
    gl.uniform3f(at("uUp"), ...this.up);
    gl.uniform3f(at("uFront"), ...this.front);
    gl.uniform2f(at("uShift"), scene.sx, scene.sy);
    gl.uniform2f(at("uScreen"), W, H);
    gl.uniform1f(at("uLens"), LENS);
    gl.uniform3f(at("uSweep"), ...this.sweep);
    return at;
  }

  private picture(url: string, n: number): void {
    const { gl } = this;
    const texture = (this.textures[n] = gl.createTexture()!);
    gl.bindTexture(gl.TEXTURE_2D, texture);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.R8, 1, 1, 0, gl.RED, gl.UNSIGNED_BYTE, new Uint8Array([0]));
    const image = new Image();
    image.src = url;
    image.decode().then(
      () => {
        if (this.gone) return;
        gl.bindTexture(gl.TEXTURE_2D, texture);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.R8, gl.RED, gl.UNSIGNED_BYTE, image);
        gl.generateMipmap(gl.TEXTURE_2D);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
        const sharp = gl.getExtension("EXT_texture_filter_anisotropic");
        if (sharp) gl.texParameterf(gl.TEXTURE_2D, sharp.TEXTURE_MAX_ANISOTROPY_EXT, 8);
        this.ready[n] = true;
      },
      () => {},
    );
  }

  private program(vs: string, fs: string) {
    const { gl } = this;
    const id = gl.createProgram()!;
    for (const [type, source] of [
      [gl.VERTEX_SHADER, vs],
      [gl.FRAGMENT_SHADER, fs],
    ] as const) {
      const shader = gl.createShader(type)!;
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(shader) ?? "a shader did not compile");
      gl.attachShader(id, shader);
    }
    gl.linkProgram(id);
    if (!gl.getProgramParameter(id, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(id) ?? "a program did not link");
    const known = new Map<string, WebGLUniformLocation | null>();
    const at = (name: string) => {
      if (!known.has(name)) known.set(name, gl.getUniformLocation(id, name));
      return known.get(name)!;
    };
    return { id, at };
  }

  private buffer(data: Float32Array): WebGLBuffer {
    const made = this.gl.createBuffer()!;
    this.gl.bindBuffer(this.gl.ARRAY_BUFFER, made);
    this.gl.bufferData(this.gl.ARRAY_BUFFER, data, this.gl.STATIC_DRAW);
    return made;
  }
  private point(program: Program, vao: Program | "line", buffer: WebGLBuffer, stride: number, fields: [string, number][], each = 0): void {
    const { gl } = this;
    gl.bindVertexArray(this.vaos[vao]);
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    let offset = 0;
    for (const [name, size] of fields) {
      const at = gl.getAttribLocation(this.programs[program].id, name);
      if (at >= 0) {
        gl.enableVertexAttribArray(at);
        gl.vertexAttribPointer(at, size, gl.FLOAT, false, stride, offset);
        gl.vertexAttribDivisor(at, each);
      }
      offset += size * 4;
    }
  }
}

/** A box from 0 to 1, each corner with the way its side faces. */
function cube(): Float32Array {
  const out: number[] = [];
  for (let axis = 0; axis < 3; axis++)
    for (const side of [0, 1])
      for (const [a, b] of [[0, 0], [1, 0], [1, 1], [0, 0], [1, 1], [0, 1]]) {
        const p = [0, 0, 0];
        p[axis] = side;
        p[(axis + 1) % 3] = a;
        p[(axis + 2) % 3] = b;
        const face = [0, 0, 0];
        face[axis] = side ? 1 : -1;
        out.push(...p, ...face);
      }
  return new Float32Array(out);
}
