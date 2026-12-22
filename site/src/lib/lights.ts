// Everything behind the pages is drawn the way the hero is (src/lib/clouds.ts):
// in dots that give light. This draws the rest of the scene with WebGL, on one
// canvas (components/Sea.astro): the water, the swell where the sky meets it,
// specks, the sea floor, and figures: the low-poly animals of src/lib/poly.ts,
// or a word, as dots spread over their surface.
//
// Every position is in CSS pixels from the top left of the window.
import { STAGES, build, extent, type P3 } from "./poly";

export type RGB = [number, number, number];
export type Box = { x: number; y: number; w: number; h: number };

/** Random numbers that come out the same on every visit. */
function dice(seed: number) {
  return () => {
    seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// ---- shapes ------------------------------------------------------------------

/** Dots on a surface: x, y, z and the way the surface faces there (0 0 0 on an edge). */
interface Shape {
  dots: Float32Array;
  /** The corners of its triangles, which hide what is behind them; none for a shape to see through. */
  solid: Float32Array;
  /** By rows, how it is turned: yaw 0 is how it was made. */
  turn: (yaw: number) => number[];
  /** The room it takes at `yaw`, y down, in its own units. */
  room: (yaw: number) => { left: number; right: number; top: number; bottom: number };
}

const DOTS = 16_000;
const LEAN = 0.62; // as poly.ts leans the animals

function animal(name: string): Shape {
  const stage = STAGES.find((s) => s.name === name);
  if (!stage) throw new Error(`No animal called "${name}" (src/lib/poly.ts).`);
  const { v, tris, edges } = build(stage);
  const random = dice(7);
  const at = (i: number): P3 => [v[i * 3], v[i * 3 + 1], v[i * 3 + 2]];
  const less = (a: P3, b: P3): P3 => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
  /** Picks one of `sizes` as often as it is big. */
  const picker = (sizes: number[]) => {
    let sum = 0;
    const upTo = sizes.map((s) => (sum += s));
    return () => {
      const want = random() * sum;
      let [low, high] = [0, upTo.length - 1];
      while (low < high) {
        const mid = (low + high) >> 1;
        if (upTo[mid] < want) low = mid + 1;
        else high = mid;
      }
      return low;
    };
  };
  const faces = Array.from({ length: tris.length / 3 }, (_, f) => {
    const [a, b, c] = [at(tris[f * 3]), at(tris[f * 3 + 1]), at(tris[f * 3 + 2])];
    const [p, q] = [less(b, a), less(c, a)];
    const n: P3 = [p[1] * q[2] - p[2] * q[1], p[2] * q[0] - p[0] * q[2], p[0] * q[1] - p[1] * q[0]];
    const size = Math.hypot(...n) || 1e-6;
    return { a, p, q, n: n.map((k) => k / size) as P3, size };
  });
  const lines = Array.from({ length: edges.length / 2 }, (_, e) => {
    const [a, b] = [at(edges[e * 2]), at(edges[e * 2 + 1])];
    return { a, p: less(b, a), size: Math.hypot(...less(b, a)) };
  });
  const [face, line] = [picker(faces.map((f) => f.size)), picker(lines.map((l) => l.size))];
  const dots = new Float32Array(DOTS * 6);
  for (let i = 0; i < DOTS; i++) {
    if (random() < 0.36) {
      const { a, p } = lines[line()];
      const k = random();
      dots.set([a[0] + p[0] * k, a[1] + p[1] * k, a[2] + p[2] * k], i * 6);
      continue;
    }
    const { a, p, q, n } = faces[face()];
    let [j, k] = [random(), random()];
    if (j + k > 1) [j, k] = [1 - j, 1 - k];
    dots.set([a[0] + p[0] * j + q[0] * k, a[1] + p[1] * j + q[1] * k, a[2] + p[2] * j + q[2] * k, ...n], i * 6);
  }
  const [tc, ts] = [Math.cos(LEAN), Math.sin(LEAN)];
  return {
    dots,
    solid: new Float32Array(tris.flatMap(at)),
    turn: (yaw) => {
      const [c, s] = [Math.cos(yaw), Math.sin(yaw)];
      return [c, -s, 0, -s * tc, -c * tc, ts, s * ts, c * ts, tc];
    },
    room: (yaw) => extent(v, [yaw]),
  };
}

/** A word, ten units high, cut out of a slab. */
function word(text: string): Shape {
  const [size, deep] = [260, 1.1];
  const sheet = document.createElement("canvas");
  const ctx = sheet.getContext("2d", { willReadFrequently: true })!;
  const font = `800 ${size}px "JetBrains Mono Variable", monospace`;
  ctx.font = font;
  const w = (sheet.width = Math.ceil(ctx.measureText(text).width) + 8);
  const h = (sheet.height = Math.ceil(size * 1.4));
  ctx.font = font;
  ctx.fillText(text, 4, size * 1.1);
  const ink = ctx.getImageData(0, 0, w, h).data;
  const on = (x: number, y: number) => x >= 0 && y >= 0 && x < w && y < h && ink[(y * w + x) * 4 + 3] > 127;
  const [all, rim]: [number, number][][] = [[], []];
  let [top, bottom] = [h, 0];
  for (let y = 0; y < h; y++)
    for (let x = 0; x < w; x++) {
      if (!on(x, y)) continue;
      [top, bottom] = [Math.min(top, y), Math.max(bottom, y)];
      all.push([x, y]);
      if (!on(x - 1, y) || !on(x + 1, y) || !on(x, y - 1) || !on(x, y + 1)) rim.push([x, y]);
    }
  const random = dice(3);
  const unit = 10 / Math.max(1, bottom - top);
  const dots = new Float32Array(all.length ? DOTS * 6 : 0);
  for (let i = 0; i < dots.length / 6; i++) {
    const edge = random() < 0.5;
    const from = edge ? rim : all;
    const [x, y] = from[Math.floor(random() * from.length)];
    const z = edge ? (random() * 2 - 1) * deep : random() < 0.75 ? deep : -deep;
    dots.set([(x + random() - w / 2) * unit, ((top + bottom) / 2 - y - random()) * unit, z, 0, 0, edge ? 0 : 0.8], i * 6);
  }
  const half = (w / 2) * unit;
  return {
    dots,
    solid: new Float32Array(),
    turn: (yaw) => {
      const [c, s, tc, ts] = [Math.cos(yaw), Math.sin(yaw), Math.cos(0.12), Math.sin(0.12)];
      return [c, 0, s, ts * s, tc, -ts * c, -tc * s, ts, tc * c];
    },
    room: () => ({ left: -half, right: half, top: -5, bottom: 5 }),
  };
}

// ---- shaders -----------------------------------------------------------------

// PCG, on whole numbers: a hash made of sines puts this many dots in rows.
const DICE = `float dice(float n) {
  uint h = uint(int(floor(n * 64.0))) * 747796405u + 2891336453u;
  h = ((h >> ((h >> 28u) + 4u)) ^ h) * 277803737u;
  return float((h >> 22u) ^ h) / 4294967295.0;
}`;

/** The water, over the whole window: lit from the line where it begins, dark below. */
const WATER_VS = `#version 300 es
void main() { gl_Position = vec4(vec2(gl_VertexID & 1, gl_VertexID >> 1) * 4.0 - 1.0, 0.0, 1.0); }`;
const WATER_FS = `#version 300 es
precision highp float;
precision highp int;
uniform vec2 uView;
uniform float uRatio, uLine, uReach, uDay, uClock, uBed;
out vec4 color;
${DICE}
void main() {
  vec2 p = vec2(gl_FragCoord.x, uView.y * uRatio - gl_FragCoord.y) / uRatio;
  float down = max(0.0, p.y - uLine);
  float day = exp(-down / uReach) * uDay;
  vec3 c = mix(vec3(0.0157, 0.0235, 0.0431), vec3(0.0863, 0.1529, 0.3529), day);
  // Shafts of light, leaning.
  float x = p.x + down * 0.34;
  float beam = 0.5 + 0.25 * sin(x * 0.0043 + uClock * 0.05) + 0.17 * sin(x * 0.0117 - uClock * 0.07) + 0.08 * sin(x * 0.0271 + uClock * 0.04);
  c += vec3(0.07, 0.12, 0.27) * beam * beam * 0.6 * day * smoothstep(0.0, 300.0, down);
  // A little of it again off the sea floor.
  float off = p.y - uBed;
  c += vec3(0.05, 0.09, 0.22) * exp(-abs(off - 40.0) / (off > 40.0 ? 160.0 : 260.0)) * 0.75;
  // Between two shades, some of each: no bands.
  color = vec4(c + (dice(gl_FragCoord.x + gl_FragCoord.y * 4099.0) - 0.5) / 255.0, 1.0);
}`;

/** Dots with no shape of their own: each finds its place from its number. */
const DRIFT_VS = `#version 300 es
precision highp float;
uniform int uKind;      // 0 the swell, 1 specks, 2 the sea floor, 3 kelp, 4 bubbles
uniform vec2 uView;
uniform float uRatio, uClock, uScroll, uLight;
uniform vec4 uBox;      // where: x, y, width, height
out vec3 vColor;
${DICE}
float ground(vec2 p) {
  return 0.5 * sin(p.x * 0.9 + 1.7 * sin(p.y * 0.8)) + 0.3 * sin(p.x * 2.1 - p.y * 1.3 + 2.0) + 0.2 * sin(p.x * 4.7 + p.y * 3.1);
}
void main() {
  float id = float(gl_VertexID);
  float a = dice(id + 1.0), b = dice(id + 2.37), c = dice(id + 5.11);
  vec2 p = vec2(0.0);
  float size = 1.4, light = 0.0;
  vec3 tone = vec3(0.44, 0.61, 1.0);
  float wide = uView.x / 900.0;
  if (uKind == 0) {
    // A plane of water that runs to the horizon: s is one over how far away.
    float s = mix(0.02, 1.0, pow(a, 1.35));
    float x = (b - 0.5) * 2.2;
    vec2 w = vec2(x * wide / s, 1.0 / s) * 2.4;
    float h = 0.45 * sin(w.x * 1.1 + w.y * 0.9 + uClock * 0.7) + 0.33 * sin(w.x * 0.45 - w.y * 1.7 + uClock * 0.5) + 0.22 * sin(w.x * 2.9 + w.y * 2.3 - uClock * 1.1);
    p = vec2(uView.x * (0.5 + x * 0.5), uBox.y + uBox.w * (s - h * 0.17 * s));
    float crest = smoothstep(-0.1, 0.85, h);
    light = mix(0.12, 1.0, crest * crest) * (1.0 - smoothstep(0.45, 1.0, s)) * mix(0.75, 1.0, c);
    size = 1.0 + 1.1 * s + 0.5 * crest;
    tone = mix(vec3(0.24, 0.40, 0.86), vec3(0.80, 0.88, 1.0), crest * crest);
  } else if (uKind == 1) {
    float near = pow(c, 3.0);
    float tall = uView.y + 40.0;
    p.x = a * uView.x + sin(uClock * 0.25 + id) * 6.0;
    p.y = mod(b * tall - uScroll * (0.08 + 0.4 * near) + uClock * (2.0 + 5.0 * near), tall) - 20.0;
    size = 1.0 + 1.3 * near;
    light = (0.16 + 0.34 * near) * (0.7 + 0.3 * sin(uClock * 0.6 + id * 1.7));
  } else if (uKind == 2) {
    float s = mix(0.05, 1.0, pow(a, 1.2));
    float x = (b - 0.5) * 2.2;
    vec2 w = vec2(x * wide / s * 1.6, 1.6 / s);
    float h = ground(w);
    float slope = h - ground(w + vec2(0.16, 0.1));
    p = vec2(uView.x * (0.5 + x * 0.5), uBox.y + uBox.w * (0.34 + 0.62 * s - (h * 0.5 + 0.35) * (0.16 + 0.14 * s)));
    float lit = smoothstep(-0.22, 0.26, slope);
    light = mix(0.08, 0.95, lit * lit) * (1.0 - smoothstep(0.55, 1.0, s)) * smoothstep(0.05, 0.12, s);
    size = 1.0 + 0.9 * s;
    tone = mix(vec3(0.20, 0.31, 0.70), vec3(0.62, 0.76, 1.0), lit);
  } else if (uKind == 3) {
    // Fronds: 160 dots to one, swaying more the higher up.
    float frond = floor(id / 160.0), up = fract(id / 160.0);
    float f = dice(frond + 0.5), g = dice(frond + 9.5);
    float x = 0.02 + 0.96 * (floor(f * 6.0) + 0.5 + (g - 0.5) * 0.5) / 6.0;
    float tall = uBox.w * mix(0.22, 0.52, dice(frond + 3.3));
    float bend = sin(uClock * 0.5 + frond * 1.3 + up * 3.0) * up * up * 22.0;
    float leaf = (a - 0.5) * 9.0 * pow(1.0 - up, 0.7) * (0.6 + 0.4 * sin(up * 30.0 + frond));
    p = vec2(uView.x * x + bend + leaf, uBox.y + uBox.w * mix(0.48, 0.62, g) - tall * up);
    light = 0.62 * (1.0 - 0.6 * up);
    size = 1.7 - 0.6 * up;
    tone = mix(vec3(0.16, 0.62, 0.62), vec3(0.36, 0.86, 0.72), up);
  } else {
    float life = fract(uClock * 0.6 + a);
    p = uBox.xy + vec2((b - 0.5) * uBox.z + sin(life * 9.0 + id) * 6.0, (c - 0.5) * uBox.z - life * 90.0);
    light = (1.0 - life) * smoothstep(0.0, 0.1, life);
    size = 1.6 + 1.6 * c;
  }
  size *= uRatio;
  gl_Position = vec4(p / uView * vec2(2.0, -2.0) + vec2(-1.0, 1.0), 0.0, 1.0);
  gl_PointSize = size + 1.0;
  vColor = tone * light * uLight;
}`;

const FIGURE_VS = `#version 300 es
precision highp float;
layout(location=0) in vec3 aAt;
layout(location=1) in vec3 aFace;
uniform mat3 uTurn;
uniform vec2 uView, uAt;
uniform vec3 uInk, uShade;
uniform float uUnit, uRatio, uSize, uLight, uShow, uClock, uThin, uBack;
out vec3 vColor;
${DICE}
void main() {
  float id = float(gl_VertexID);
  vec3 p = uTurn * aAt;
  bool edge = dot(aFace, aFace) < 0.1;
  vec3 n = uTurn * aFace;
  if (n.z < 0.0) n = -n;
  // The dots come together the way the hero's do, each in its own time.
  float t = clamp(uShow * 1.7 - dice(id) * 0.7, 0.0, 1.0);
  t = 1.0 - pow(1.0 - t, 4.0);
  p += (vec3(dice(id + 1.0), dice(id + 2.0), dice(id + 3.0)) - 0.5) * vec3(26.0, 18.0, 10.0) * (1.0 - t);
  vec2 at = uAt + vec2(p.x, -p.y) * uUnit;
  gl_Position = vec4(at / uView * vec2(2.0, -2.0) + vec2(-1.0, 1.0), (uBack - p.z) / 40.0, 1.0);
  float lit = edge ? 0.86 : clamp(dot(n, vec3(-0.42, 0.5, 0.76)), 0.0, 1.0);
  float glint = clamp((lit - 0.8) * 1.5, 0.0, 1.0);
  vec3 tone = mix(mix(uShade, uInk, lit), vec3(1.0), edge ? 0.12 : glint);
  if (!edge) tone *= uThin;
  float size = uSize * uRatio * (edge ? 1.1 : 1.0);
  gl_PointSize = max(size, 1.0) + 1.0;
  vColor = tone * uLight * t * min(1.0, size * size) * (0.86 + 0.14 * sin(uClock * 1.1 + id)) * mix(0.55, 1.0, smoothstep(-3.0, 1.5, p.z));
}`;

const DOT_FS = `#version 300 es
precision mediump float;
in vec3 vColor;
out vec4 color;
void main() {
  float r = length(gl_PointCoord - 0.5) * 2.0;
  color = vec4(vColor * (1.0 - smoothstep(0.45, 1.0, r)), 0.0);
}`;

type Program = { it: WebGLProgram; at: Record<string, WebGLUniformLocation> };
function program(gl: WebGL2RenderingContext, vs: string, fs: string): Program {
  const it = gl.createProgram()!;
  for (const [type, source] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]] as const) {
    const shader = gl.createShader(type)!;
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    gl.attachShader(it, shader);
  }
  gl.linkProgram(it);
  if (!gl.getProgramParameter(it, gl.LINK_STATUS)) {
    const why = [gl.getProgramInfoLog(it), ...(gl.getAttachedShaders(it) ?? []).map((s) => gl.getShaderInfoLog(s))];
    throw new Error(why.filter(Boolean).join("\n") || "the program does not link");
  }
  const at: Program["at"] = {};
  for (let i = 0; i < gl.getProgramParameter(it, gl.ACTIVE_UNIFORMS); i++) {
    const { name } = gl.getActiveUniform(it, i)!;
    at[name] = gl.getUniformLocation(it, name)!;
  }
  return { it, at };
}

// ---- drawing -----------------------------------------------------------------

const KINDS = { swell: 0, specks: 1, floor: 2, kelp: 3, bubbles: 4 };
/** The lobster's blue, and its shadow. */
export const INK: RGB = [0.435, 0.608, 1];
const SHADE: RGB = [0.05, 0.085, 0.22];

export interface Figure {
  /** An animal's name, or a word in quotation marks. */
  shape: string;
  x: number;
  y: number;
  /** Pixels to one of the shape's units. */
  unit: number;
  yaw: number;
  /** From 0, all over the place, to 1, together. */
  show?: number;
  /** An empty shell: its edges, and what is behind them. */
  shell?: boolean;
  light?: number;
  dots?: number;
  ink?: RGB;
}

export class Lights {
  private gl: WebGL2RenderingContext;
  private water: Program;
  private drift: Program;
  private figures: Program;
  private bare: WebGLVertexArrayObject;
  private shapes = new Map<string, Shape & { vao: WebGLVertexArrayObject; body: WebGLVertexArrayObject }>();
  private ratio = 1;
  w = 0;
  h = 0;
  clock = 0;

  constructor(private canvas: HTMLCanvasElement) {
    const gl = canvas.getContext("webgl2", { alpha: false, antialias: false, depth: true, powerPreference: "low-power" });
    if (!gl) throw new Error("no WebGL 2");
    this.gl = gl;
    this.water = program(gl, WATER_VS, WATER_FS);
    this.drift = program(gl, DRIFT_VS, DOT_FS);
    this.figures = program(gl, FIGURE_VS, DOT_FS);
    this.bare = gl.createVertexArray()!;
  }

  resize() {
    [this.w, this.h] = [this.canvas.clientWidth, this.canvas.clientHeight];
    this.ratio = Math.min(2, devicePixelRatio || 1, Math.sqrt(4_000_000 / Math.max(1, this.w * this.h)));
    this.canvas.width = Math.round(this.w * this.ratio);
    this.canvas.height = Math.round(this.h * this.ratio);
  }

  private use({ it, at }: Program) {
    const { gl } = this;
    gl.useProgram(it);
    gl.uniform2f(at.uView, this.w, this.h);
    gl.uniform1f(at.uRatio, this.ratio);
    gl.uniform1f(at.uClock, this.clock);
    return at;
  }

  /** The ground of the frame. `line` is where the water begins and `bed` where the sea floor does. */
  begin(line: number, reach: number, day: number, bed: number) {
    const { gl } = this;
    gl.viewport(0, 0, this.canvas.width, this.canvas.height);
    gl.disable(gl.BLEND);
    gl.disable(gl.DEPTH_TEST);
    const at = this.use(this.water);
    gl.uniform1f(at.uLine, line);
    gl.uniform1f(at.uReach, reach);
    gl.uniform1f(at.uDay, day);
    gl.uniform1f(at.uBed, bed);
    gl.bindVertexArray(this.bare);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE);
  }

  loose(kind: keyof typeof KINDS, count: number, { box = { x: 0, y: 0, w: 0, h: 0 }, scroll = 0, light = 1 }: { box?: Box; scroll?: number; light?: number } = {}) {
    const { gl } = this;
    const at = this.use(this.drift);
    gl.uniform1i(at.uKind, KINDS[kind]);
    gl.uniform1f(at.uScroll, scroll);
    gl.uniform1f(at.uLight, light);
    gl.uniform4f(at.uBox, box.x, box.y, box.w, box.h);
    gl.bindVertexArray(this.bare);
    gl.drawArrays(gl.POINTS, 0, Math.round(count));
  }

  private shape(name: string) {
    let it = this.shapes.get(name);
    if (!it) {
      const { gl } = this;
      const shape = name.startsWith('"') ? word(name.slice(1, -1)) : animal(name);
      const hold = (data: Float32Array, parts: number[]) => {
        const vao = gl.createVertexArray()!;
        gl.bindVertexArray(vao);
        gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
        gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
        const stride = parts.length * 12;
        parts.forEach((at, i) => {
          gl.enableVertexAttribArray(at);
          gl.vertexAttribPointer(at, 3, gl.FLOAT, false, stride, i * 12);
        });
        return vao;
      };
      it = { ...shape, vao: hold(shape.dots, [0, 1]), body: hold(shape.solid, [0]) };
      this.shapes.set(name, it);
    }
    return it;
  }

  /** Where to put a shape, and how big, for it to fill a box. */
  fit(name: string, yaw: number, box: Box) {
    const { left, right, top, bottom } = this.shape(name).room(yaw);
    const unit = Math.min(box.w / (right - left), box.h / (bottom - top));
    return { unit, x: box.x + box.w / 2 - ((left + right) / 2) * unit, y: box.y + box.h / 2 - ((top + bottom) / 2) * unit };
  }

  figure({ shape: name, x, y, unit, yaw, show = 1, shell = false, light = 1, dots = DOTS, ink = INK }: Figure) {
    const { gl } = this;
    const shape = this.shape(name);
    const at = this.use(this.figures);
    gl.uniformMatrix3fv(at.uTurn, true, shape.turn(yaw));
    gl.uniform2f(at.uAt, x, y);
    gl.uniform1f(at.uUnit, unit);
    gl.uniform1f(at.uShow, show);
    gl.uniform1f(at.uLight, light);
    gl.uniform1f(at.uThin, shell ? 0.16 : 1);
    gl.uniform1f(at.uSize, Math.max(0.8, Math.min(2, 0.75 + unit * 0.022)));
    gl.uniform3f(at.uInk, ...ink);
    gl.uniform3f(at.uShade, ...SHADE);
    if (!shell && shape.solid.length && show > 0.75) {
      // Its body first, unseen: it hides the dots on the far side.
      gl.enable(gl.DEPTH_TEST);
      gl.clear(gl.DEPTH_BUFFER_BIT);
      gl.colorMask(false, false, false, false);
      gl.uniform1f(at.uBack, 0.12);
      gl.uniform1f(at.uShow, 1);
      gl.bindVertexArray(shape.body);
      gl.drawArrays(gl.TRIANGLES, 0, shape.solid.length / 3);
      gl.colorMask(true, true, true, true);
      gl.depthMask(false);
      gl.uniform1f(at.uShow, show);
    }
    gl.uniform1f(at.uBack, 0);
    gl.bindVertexArray(shape.vao);
    gl.drawArrays(gl.POINTS, 0, Math.min(dots, shape.dots.length / 6));
    gl.depthMask(true);
    gl.disable(gl.DEPTH_TEST);
  }
}
