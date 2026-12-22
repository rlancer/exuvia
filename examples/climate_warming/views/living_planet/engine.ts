/** Draws the planet: WebGL2 and no library. The page sets a target scene; the engine eases towards it every frame. */
import { GLOBAL_GAIN, heatTexels } from "./ramp";
import * as glsl from "./shaders";

export type Vec3 = [number, number, number];

/** What is on screen. Every number eases to its target, so any scene can follow any other. */
export interface Scene {
  lon: number;
  lat: number;
  dist: number;
  /** Where the globe sits, in half-screens from the middle. */
  x: number;
  y: number;
  /** Years, with a fraction: 1998.5 is half way to the next map. */
  year: number;
  heat: number;
  lights: number;
  day: number;
  ring: number;
  stand: number;
  spike: number;
  stations: number;
  fly: number;
  decade: number;
  ember: number;
  since: number;
  dim: number;
}

export interface Planet {
  firstYear: number;
  years: number;
  /** 72 x 36 cells a year, tenths of a degree, south to north. */
  cells: Int8Array;
  /** The planet's mean per month, and per year. */
  months: Float32Array;
  yearly: Float32Array;
  /** x, y, z, degrees per decade. */
  stations: Float32Array;
  /** Per decade and station: degrees from normal, row in its column, 1 if it reported. */
  decades: Float32Array[];
}

export interface Plot {
  x0: number;
  perDegree: number;
  floor: number;
  perRow: number;
}

const RATE: Partial<Record<keyof Scene, number>> = { year: 7, decade: 5, fly: 2.6, stand: 2.2, spike: 2.4, x: 3, y: 3, lon: 2.4, lat: 2.4, dist: 2.4 };
/** The rings: inner radius and full width lying flat; radius at -0.5 degrees and per degree stood up. */
const RING = { inner: 1.34, width: 1.24, axis: 1.22, perDegree: 0.62 };
/** Straight pieces per month of the rings: 96 to a lap, too many to see corners. */
const SUB = 8;

export function toVec(lon: number, lat: number, r = 1): Vec3 {
  const a = (lon * Math.PI) / 180;
  const b = (lat * Math.PI) / 180;
  return [r * Math.cos(b) * Math.sin(a), r * Math.sin(b), r * Math.cos(b) * Math.cos(a)];
}
const dot = (a: Vec3, b: Vec3) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];

/** A year's map with a row added at each pole (its neighbours' mean), so the poles don't pinch. */
function withPoles(cells: ArrayLike<number>, at: number, out: Int8Array, to: number): void {
  const mean = (row: number) => {
    let sum = 0;
    for (let i = 0; i < 72; i++) sum += cells[at + row * 72 + i];
    return Math.round(sum / 72);
  };
  out.fill(mean(0), to, to + 72);
  for (let i = 0; i < 36 * 72; i++) out[to + 72 + i] = cells[at + i];
  out.fill(mean(35), to + 37 * 72, to + 38 * 72);
}

interface Target {
  tex: WebGLTexture;
  fbo: WebGLFramebuffer;
  w: number;
  h: number;
}

export class Engine {
  scene: Scene;
  target: Scene;
  /** Degrees of longitude a second; while it turns, `target.lon` is ignored. */
  spin = 0;
  /** Keep January at the top of the rings by turning them with the camera. */
  ringsFollow = true;
  plot: Plot = { x0: 0, perDegree: 0.2, floor: -0.5, perRow: 0.01 };
  /** Called each frame after easing, for the parts of the page that move with it. */
  onFrame: ((scene: Scene, seconds: number) => void) | null = null;
  readonly calm: boolean;

  private gl: WebGL2RenderingContext;
  private programs = new Map<string, { p: WebGLProgram; u: Map<string, WebGLUniformLocation | null> }>();
  private textures: Record<string, WebGLTexture> = {};
  private stationVao!: WebGLVertexArrayObject;
  private decadeBuffers: WebGLBuffer[] = [];
  private lines = new Map<string, { vao: WebGLVertexArrayObject; buffer: WebGLBuffer; count: number }>();
  private emptyVao!: WebGLVertexArrayObject;
  private hdr: Target | null = null;
  private chain: Target[] = [];
  private raf = 0;
  private last = 0;
  private clock = 0;
  private scale = 1;
  private slow = 0;
  private frames = 0;
  private ringLon = 0;
  private float: boolean;
  private cam = { eye: [0, 0, 4] as Vec3, right: [1, 0, 0] as Vec3, up: [0, 1, 0] as Vec3, fwd: [0, 0, -1] as Vec3, f: 2.2, aspect: 1, x: 0, y: 0 };
  private watch: ResizeObserver;

  constructor(private canvas: HTMLCanvasElement, private data: Planet, earth: ImageData, scene: Scene, calm: boolean) {
    const gl = canvas.getContext("webgl2", { antialias: false, alpha: false, depth: false, powerPreference: "high-performance" });
    if (!gl) throw new Error("This browser has no WebGL2.");
    this.gl = gl;
    this.calm = calm;
    this.scene = { ...scene };
    this.target = { ...scene };
    this.float = !!(gl.getExtension("EXT_color_buffer_float") ?? gl.getExtension("EXT_color_buffer_half_float"));
    const { QUAD_VS } = glsl;
    this.program("globe", QUAD_VS, glsl.GLOBE_FS);
    this.program("ribbon", glsl.RIBBON_VS, glsl.RIBBON_FS);
    this.program("station", glsl.STATION_VS, glsl.STATION_FS);
    this.program("ember", glsl.EMBER_VS, glsl.EMBER_FS);
    this.program("line", glsl.LINE_VS, glsl.LINE_FS);
    this.program("down", QUAD_VS, glsl.DOWN_FS);
    this.program("up", QUAD_VS, glsl.UP_FS);
    this.program("finish", QUAD_VS, glsl.FINISH_FS);
    this.upload(earth);
    const circle: number[] = [];
    const r = RING.axis + 2 * RING.perDegree;
    for (let i = 0; i < 180; i++) {
      if (i % 3 === 2) continue;
      circle.push(...toVec(i * 2, 0, r), ...toVec(i * 2 + 2, 0, r));
    }
    for (let i = 1; i < circle.length; i += 3) circle[i] = 1.62;
    this.setLine("limit", new Float32Array(circle));
    this.watch = new ResizeObserver(() => this.resize());
    this.watch.observe(canvas);
    this.resize();
    this.raf = requestAnimationFrame(this.tick);
  }

  dispose(): void {
    cancelAnimationFrame(this.raf);
    this.watch.disconnect();
    this.gl.getExtension("WEBGL_lose_context")?.loseContext();
  }

  /** Segments (pairs of points) drawn over the globe under `name`; null takes them away. */
  setLine(name: string, points: Float32Array | null): void {
    const { gl } = this;
    let line = this.lines.get(name);
    if (!line) {
      line = { vao: gl.createVertexArray()!, buffer: gl.createBuffer()!, count: 0 };
      gl.bindVertexArray(line.vao);
      gl.bindBuffer(gl.ARRAY_BUFFER, line.buffer);
      for (const i of [0, 1]) {
        gl.enableVertexAttribArray(i);
        gl.vertexAttribPointer(i, 3, gl.FLOAT, false, 24, i * 12);
        gl.vertexAttribDivisor(i, 1);
      }
      this.lines.set(name, line);
    }
    gl.bindBuffer(gl.ARRAY_BUFFER, line.buffer);
    gl.bufferData(gl.ARRAY_BUFFER, points ?? new Float32Array(0), gl.DYNAMIC_DRAW);
    line.count = points ? points.length / 6 : 0;
  }

  /** The map shown while `since` is 1. */
  setSince(cells: Int8Array): void {
    const { gl } = this;
    const out = new Int8Array(72 * 38);
    withPoles(cells, 0, out, 0);
    gl.bindTexture(gl.TEXTURE_3D, this.textures.since);
    gl.texSubImage3D(gl.TEXTURE_3D, 0, 0, 0, 0, 72, 38, 1, gl.RED, gl.BYTE, out);
  }

  /** The place under a point of the page, or null for the sky. */
  pick(clientX: number, clientY: number): { lon: number; lat: number } | null {
    const box = this.canvas.getBoundingClientRect();
    const c = this.cam;
    const nx = (((clientX - box.left) / box.width) * 2 - 1 - c.x) * c.aspect;
    const ny = 1 - ((clientY - box.top) / box.height) * 2 - c.y;
    const d = [0, 1, 2].map((i) => c.fwd[i] * c.f + c.right[i] * nx + c.up[i] * ny) as Vec3;
    const l = Math.hypot(...d);
    const rd = d.map((v) => v / l) as Vec3;
    const b = -dot(c.eye, rd);
    const c2 = dot(c.eye, c.eye) - b * b;
    if (b < 0 || c2 > 1) return null;
    const t = b - Math.sqrt(1 - c2);
    const n = [0, 1, 2].map((i) => c.eye[i] + rd[i] * t);
    return { lon: (Math.atan2(n[0], n[2]) * 180) / Math.PI, lat: (Math.asin(Math.max(-1, Math.min(1, n[1]))) * 180) / Math.PI };
  }

  /** Where a point in space is on the canvas, in CSS pixels, and whether the globe hides it. */
  project(p: Vec3): { x: number; y: number; visible: boolean } {
    const c = this.cam;
    const d = [p[0] - c.eye[0], p[1] - c.eye[1], p[2] - c.eye[2]] as Vec3;
    const z = dot(d, c.fwd);
    const x = (c.f * dot(d, c.right)) / c.aspect / z + c.x;
    const y = (c.f * dot(d, c.up)) / z + c.y;
    const l = Math.hypot(...d);
    const b = -dot(c.eye, d) / l;
    const c2 = dot(c.eye, c.eye) - b * b;
    return {
      x: ((x + 1) / 2) * this.canvas.clientWidth,
      y: ((1 - y) / 2) * this.canvas.clientHeight,
      visible: z > 0 && (c2 >= 1 || l < b - Math.sqrt(1 - c2) + 0.01),
    };
  }

  /** The radius the globe is drawn at, in CSS pixels. */
  get radius(): number {
    return ((this.cam.f / Math.sqrt(this.scene.dist ** 2 - 1)) * this.canvas.clientHeight) / 2;
  }

  /** The point of the rings, flat or stood up, for a month counted from the first and an anomaly. */
  ringPoint(month: number, anomaly: number): Vec3 {
    const s = this.scene.stand;
    const flat = RING.inner + (month / this.data.months.length) * RING.width;
    const up = RING.axis + (anomaly + 0.5) * RING.perDegree;
    const p = toVec(this.ringLon + 180 - month * 30, 0, flat + (up - flat) * s);
    p[1] = (-1.45 + (2.9 * month) / this.data.months.length) * s;
    return p;
  }

  private program(name: string, vs: string, fs: string): void {
    const { gl } = this;
    const p = gl.createProgram()!;
    for (const [type, source] of [
      [gl.VERTEX_SHADER, vs],
      [gl.FRAGMENT_SHADER, fs],
    ] as const) {
      const s = gl.createShader(type)!;
      gl.shaderSource(s, source);
      gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS) && !gl.isContextLost()) throw new Error(`${name}: ${gl.getShaderInfoLog(s)}`);
      gl.attachShader(p, s);
    }
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS) && !gl.isContextLost()) throw new Error(`${name}: ${gl.getProgramInfoLog(p)}`);
    this.programs.set(name, { p, u: new Map() });
  }

  private use(name: string, uniforms: Record<string, number | readonly number[]>): void {
    const { gl } = this;
    const { p, u } = this.programs.get(name)!;
    gl.useProgram(p);
    const at = (n: string) => {
      if (!u.has(n)) u.set(n, gl.getUniformLocation(p, n));
      return u.get(n)!;
    };
    ["uRamp", "uEarth", "uField", "uSince", "uMonths", "uSrc", "uScene", "uBloom"].forEach((n, unit) => {
      const l = at(n);
      if (l) gl.uniform1i(l, unit);
    });
    for (const [n, v] of Object.entries(uniforms)) {
      const l = at(n);
      if (!l) continue;
      if (typeof v === "number") gl.uniform1f(l, v);
      else if (v.length === 2) gl.uniform2fv(l, v);
      else if (v.length === 3) gl.uniform3fv(l, v);
      else gl.uniform4fv(l, v);
    }
  }

  private bind(unit: number, tex: WebGLTexture, kind: number = this.gl.TEXTURE_2D): void {
    this.gl.activeTexture(this.gl.TEXTURE0 + unit);
    this.gl.bindTexture(kind, tex);
  }

  private upload(earth: ImageData): void {
    const { gl, data } = this;
    const make = (name: string, kind: number, filter: number, wrapX: number) => {
      const t = gl.createTexture()!;
      this.textures[name] = t;
      gl.bindTexture(kind, t);
      gl.texParameteri(kind, gl.TEXTURE_MIN_FILTER, filter);
      gl.texParameteri(kind, gl.TEXTURE_MAG_FILTER, filter === gl.NEAREST ? gl.NEAREST : gl.LINEAR);
      gl.texParameteri(kind, gl.TEXTURE_WRAP_S, wrapX);
      gl.texParameteri(kind, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      if (kind === gl.TEXTURE_3D) gl.texParameteri(kind, gl.TEXTURE_WRAP_R, gl.CLAMP_TO_EDGE);
    };
    gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
    make("ramp", gl.TEXTURE_2D, gl.LINEAR, gl.CLAMP_TO_EDGE);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA16F, 256, 1, 0, gl.RGBA, gl.FLOAT, heatTexels(256));
    make("earth", gl.TEXTURE_2D, gl.LINEAR_MIPMAP_LINEAR, gl.REPEAT);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE, earth);
    gl.generateMipmap(gl.TEXTURE_2D);
    make("field", gl.TEXTURE_3D, gl.LINEAR, gl.REPEAT);
    const cells = new Int8Array(72 * 38 * data.years);
    for (let y = 0; y < data.years; y++) withPoles(data.cells, y * 2592, cells, y * 72 * 38);
    gl.texImage3D(gl.TEXTURE_3D, 0, gl.R8_SNORM, 72, 38, data.years, 0, gl.RED, gl.BYTE, cells);
    make("since", gl.TEXTURE_3D, gl.LINEAR, gl.REPEAT);
    gl.texImage3D(gl.TEXTURE_3D, 0, gl.R8_SNORM, 72, 38, 1, 0, gl.RED, gl.BYTE, new Int8Array(72 * 38));
    make("months", gl.TEXTURE_2D, gl.NEAREST, gl.CLAMP_TO_EDGE);
    const rows = Math.ceil(data.months.length / 256);
    const months = new Float32Array(rows * 256);
    months.set(data.months);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.R32F, 256, rows, 0, gl.RED, gl.FLOAT, months);

    this.emptyVao = gl.createVertexArray()!;
    this.stationVao = gl.createVertexArray()!;
    gl.bindVertexArray(this.stationVao);
    const buffer = (values: Float32Array) => {
      const b = gl.createBuffer()!;
      gl.bindBuffer(gl.ARRAY_BUFFER, b);
      gl.bufferData(gl.ARRAY_BUFFER, values, gl.STATIC_DRAW);
      return b;
    };
    buffer(data.stations);
    gl.vertexAttribPointer(0, 4, gl.FLOAT, false, 0, 0);
    this.decadeBuffers = data.decades.map(buffer);
    for (const i of [0, 1, 2]) {
      gl.enableVertexAttribArray(i);
      gl.vertexAttribDivisor(i, 1);
    }
  }

  private makeTarget(w: number, h: number): Target {
    const { gl } = this;
    const tex = gl.createTexture()!;
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, tex);
    if (this.float) gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA16F, w, h, 0, gl.RGBA, gl.HALF_FLOAT, null);
    else gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
    for (const [k, v] of [
      [gl.TEXTURE_MIN_FILTER, gl.LINEAR],
      [gl.TEXTURE_MAG_FILTER, gl.LINEAR],
      [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE],
      [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE],
    ])
      gl.texParameteri(gl.TEXTURE_2D, k, v);
    const fbo = gl.createFramebuffer()!;
    gl.bindFramebuffer(gl.FRAMEBUFFER, fbo);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
    return { tex, fbo, w, h };
  }

  private resize(): void {
    const { gl, canvas } = this;
    // At most about 4.5 million pixels, and fewer where frames come slowly.
    const css = Math.max(1, canvas.clientWidth * canvas.clientHeight);
    const ratio = Math.min(window.devicePixelRatio || 1, 2, Math.sqrt(4.5e6 / css)) * this.scale;
    const w = Math.max(2, Math.round(canvas.clientWidth * ratio));
    const h = Math.max(2, Math.round(canvas.clientHeight * ratio));
    if (this.hdr && this.hdr.w === w && this.hdr.h === h) return;
    canvas.width = w;
    canvas.height = h;
    for (const t of [this.hdr, ...this.chain]) {
      if (!t) continue;
      gl.deleteTexture(t.tex);
      gl.deleteFramebuffer(t.fbo);
    }
    this.hdr = this.makeTarget(w, h);
    this.chain = [];
    for (let i = 1, cw = w >> 1, ch = h >> 1; i <= 6 && Math.min(cw, ch) > 8; i++, cw >>= 1, ch >>= 1) this.chain.push(this.makeTarget(cw, ch));
  }

  private tick = (now: number): void => {
    this.raf = requestAnimationFrame(this.tick);
    if (this.gl.isContextLost() || !this.canvas.clientWidth) return;
    const raw = this.last ? (now - this.last) / 1000 : 0.016;
    this.last = now;
    // Below about 35 frames a second for a while, draw fewer pixels.
    this.frames++;
    if (raw < 0.5 && this.frames > 20) {
      this.slow = this.slow * 0.95 + (raw > 0.028 ? 0.05 : 0);
      if (this.slow > 0.8 && this.scale > 0.45) {
        this.scale *= 0.8;
        this.slow = 0;
        this.resize();
      }
    }
    const dt = Math.min(raw, 0.1);
    this.clock += this.calm ? 0 : dt;
    this.ease(dt);
    this.onFrame?.(this.scene, dt);
    this.draw();
  };

  private ease(dt: number): void {
    const { scene, target } = this;
    if (this.spin && !this.calm) target.lon = scene.lon + this.spin * 0.42;
    else target.lon = scene.lon + ((((target.lon - scene.lon) % 360) + 540) % 360) - 180;
    for (const key of Object.keys(target) as (keyof Scene)[]) {
      const d = target[key] - scene[key];
      scene[key] = Math.abs(d) < 1e-4 ? target[key] : scene[key] + d * (1 - Math.exp(-dt * (RATE[key] ?? 3.5)));
    }
    if (this.ringsFollow) this.ringLon = scene.lon;
  }

  private draw(): void {
    const { gl, scene: s, data, hdr } = this;
    if (!hdr) return;
    const cam = this.cam;
    const a = (s.lon * Math.PI) / 180;
    const b = (s.lat * Math.PI) / 180;
    const out = toVec(s.lon, s.lat);
    cam.eye = out.map((v) => v * s.dist) as Vec3;
    cam.fwd = out.map((v) => -v) as Vec3;
    cam.right = [Math.cos(a), 0, -Math.sin(a)];
    cam.up = [-Math.sin(b) * Math.sin(a), Math.cos(b), -Math.sin(b) * Math.cos(a)];
    cam.aspect = hdr.w / hdr.h;
    // On a narrow screen the width is what the globe has to fit.
    cam.f = 2.2 * Math.min(1, cam.aspect * 1.05);
    cam.x = s.x;
    cam.y = s.y;
    // The sun stays over the camera's shoulder, so the lit edge is always part of the picture.
    const mix = (r: number, u: number, f: number) => [0, 1, 2].map((i) => cam.right[i] * r + cam.up[i] * u + out[i] * f);
    const sun = mix(-0.78, 0.5, -0.12);
    const l = Math.hypot(...sun);
    const at = Math.max(0, Math.min(data.years - 1, s.year - data.firstYear));
    const i = Math.floor(at);
    const mean = data.yearly[i] + (data.yearly[Math.min(i + 1, data.years - 1)] - data.yearly[i]) * (at - i);
    const dpr = hdr.h / this.canvas.clientHeight;
    const shared = {
      uEye: cam.eye,
      uRight: cam.right,
      uUp: cam.up,
      uFwd: cam.fwd,
      uView: [cam.f, cam.aspect, cam.x, cam.y],
      uPx: [hdr.w, hdr.h],
      uTime: this.clock,
      uYearZ: (at + 0.5) / data.years,
      uSinceMix: s.since,
    };

    gl.bindFramebuffer(gl.FRAMEBUFFER, hdr.fbo);
    gl.viewport(0, 0, hdr.w, hdr.h);
    gl.disable(gl.BLEND);
    this.bind(0, this.textures.ramp);
    this.bind(1, this.textures.earth);
    this.bind(2, this.textures.field, gl.TEXTURE_3D);
    this.bind(3, this.textures.since, gl.TEXTURE_3D);
    this.bind(4, this.textures.months);
    gl.bindVertexArray(this.emptyVao);
    this.use("globe", {
      ...shared,
      uSun: sun.map((v) => v / l),
      uHeat: s.heat,
      uLights: s.lights,
      uDay: s.day,
      uWarmth: Math.max(0, Math.min(1, mean / 1.4)) * Math.min(1, s.heat),
      uIso: s.heat,
    });
    gl.drawArrays(gl.TRIANGLES, 0, 3);

    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    if (s.ring > 0.004) {
      const head = Math.min(data.months.length - 1.001, (s.year - data.firstYear + 1) * 12 - 0.5);
      this.use("ribbon", {
        ...shared,
        uCount: data.months.length,
        uHead: Math.max(1, head),
        uStand: s.stand,
        uRingLon: (this.ringLon * Math.PI) / 180,
        uSub: SUB,
        uWidth: 1.7 * dpr,
        uRing: [RING.inner, (RING.width * 12) / data.months.length, RING.axis, RING.perDegree],
        uAlpha: s.ring,
        uGain: GLOBAL_GAIN,
      });
      gl.drawArrays(gl.TRIANGLES, 0, Math.min(Math.ceil(head * SUB), (data.months.length - 1) * SUB) * 6);
    }
    const line = (name: string, color: number[], width: number) => {
      const v = this.lines.get(name);
      if (!v?.count || color[3] < 0.004) return;
      gl.bindVertexArray(v.vao);
      this.use("line", { ...shared, uColor: color, uDot: width * dpr });
      gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, v.count);
    };
    line("limit", [0.9, 0.95, 1.1, s.ring * Math.max(0, s.stand * 1.6 - 0.6)], 1.1);
    line("borders", [0.35, 0.42, 0.55, 0.3 * Math.max(0, 1 - s.fly * 3)], 0.8);
    line("hover", [0.8, 0.9, 1.1, 0.7], 1.1);
    line("chosen", [1.6, 1.7, 1.9, 1], 1.6);
    if (s.ember > 0.004 && !this.calm) {
      gl.bindVertexArray(this.emptyVao);
      this.use("ember", { ...shared, uAlpha: s.ember, uDot: 3 * dpr });
      gl.drawArrays(gl.POINTS, 0, 14000);
    }
    if (s.stations > 0.004) {
      const last = data.decades.length - 1;
      const d = Math.max(0, Math.min(last, s.decade));
      const from = Math.min(last, Math.floor(d));
      gl.bindVertexArray(this.stationVao);
      [from, Math.min(last, from + 1)].forEach((k, n) => {
        gl.bindBuffer(gl.ARRAY_BUFFER, this.decadeBuffers[k]);
        gl.vertexAttribPointer(1 + n, 3, gl.FLOAT, false, 0, 0);
      });
      const p = this.plot;
      const station = { ...shared, uSpike: s.spike, uFly: s.fly, uDecadeMix: d - from, uAlpha: s.stations, uPlot: [p.x0, p.perDegree, p.floor, p.perRow] };
      const count = data.stations.length / 4;
      for (const tips of [0, 1]) {
        if (!tips && s.fly > 0.3) continue;
        this.use("station", { ...station, uTips: tips, uDot: (tips ? 1.7 : 2.6) * dpr });
        gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, count);
      }
    }

    // Bloom: down through ever smaller copies of what is bright, then back up, adding.
    gl.disable(gl.BLEND);
    gl.bindVertexArray(this.emptyVao);
    let src = hdr;
    this.chain.forEach((t, k) => {
      gl.bindFramebuffer(gl.FRAMEBUFFER, t.fbo);
      gl.viewport(0, 0, t.w, t.h);
      this.bind(5, src.tex);
      this.use("down", { uTexel: [0.5 / src.w, 0.5 / src.h], uFirst: k ? 0 : 1 });
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      src = t;
    });
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE);
    for (let k = this.chain.length - 1; k > 0; k--) {
      const t = this.chain[k - 1];
      gl.bindFramebuffer(gl.FRAMEBUFFER, t.fbo);
      gl.viewport(0, 0, t.w, t.h);
      this.bind(5, this.chain[k].tex);
      this.use("up", { uTexel: [1 / this.chain[k].w, 1 / this.chain[k].h] });
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    }
    gl.disable(gl.BLEND);
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.viewport(0, 0, hdr.w, hdr.h);
    this.bind(6, hdr.tex);
    this.bind(7, (this.chain[0] ?? hdr).tex);
    this.use("finish", { uTime: this.clock, uDim: s.dim });
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }
}
