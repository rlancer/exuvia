import { DOT_FS, DOT_VS, LINE_FS, LINE_VS, PAPER_FS, PAPER_VS, PRINT_FS, PRINT_VS, TRAIL_FS, TRAIL_VS } from "./shaders";
import { HEIGHTS, yOf } from "./scale";

export interface Scene {
  cx: number;
  cy: number;
  dist: number;
  /** How much wider time is drawn than height. */
  stretch: number;
  /** Degrees round the chart, toward the present, and up over it. */
  turn: number;
  lift: number;
  /** Where the middle of the shot sits on the screen, in clip units. */
  sx: number;
  sy: number;
  now: number;
  /** How strong one line is, and one that is not picked. */
  ink: number;
  rest: number;
  /** How deep the chart is: near for a tilted orbit, far for one round the equator. */
  depth: number;
  dots: number;
  dot: number;
  /** 0: on the chart; 1: round the Earth, at real scale. */
  ring: number;
  grid: number;
  lines: number;
  fadeFrom: number;
  fadeTo: number;
}
export interface Line {
  /** x, y pairs. */
  points: Float32Array;
  color: [number, number, number];
  width: number;
}
/** What the engine draws: LIFE numbers per object, in the order of the shaders' attributes. */
const FIELDS: [string, number][] = [["aLife", 2], ["aRise", 3], ["aKind", 4]];
const STRIDE = 36;

export const PAPER: [number, number, number] = [0.975, 0.98, 0.972];
const FOV = (32 * Math.PI) / 180;
const HALF = Math.tan(FOV / 2);
const MOST_STEPS = 14;
/** How fast each quantity follows its target, per second. */
const PACE: Partial<Record<keyof Scene, number>> = { now: 6, ring: 1.6, ink: 5, rest: 5, dots: 5, lines: 6, fadeFrom: 6, fadeTo: 6 };

/** What makes a box of the chart fill a part of the screen (0..1, from the top left). */
export function frame(box: [number, number, number, number], part: [number, number, number, number], aspect: number): Pick<Scene, "cx" | "cy" | "dist" | "stretch" | "sx" | "sy"> {
  const [x0, y0, x1, y1] = box;
  const [l, t, r, b] = part;
  return {
    cx: (x0 + x1) / 2,
    cy: (y0 + y1) / 2,
    dist: (y1 - y0) / (b - t) / (2 * HALF),
    stretch: (((y1 - y0) / (b - t)) * (r - l) * aspect) / (x1 - x0),
    sx: l + r - 1,
    sy: 1 - (t + b),
  };
}

type Program = "trail" | "dot" | "paper" | "print" | "line";
export class Engine {
  scene: Scene;
  target: Scene;
  /** Scenes change at once instead of moving. */
  readonly calm: boolean;
  /** The fade runs down the screen instead of across it. */
  fadeDown = false;
  onFrame: ((scene: Scene, dt: number) => void) | null = null;

  private gl: WebGL2RenderingContext;
  private programs: Record<Program, { id: WebGLProgram; at: (name: string) => WebGLUniformLocation | null }>;
  private vaos: Record<Program, WebGLVertexArrayObject>;
  private pickBuffer: WebGLBuffer;
  private lineBuffer: WebGLBuffer;
  private inks: WebGLTexture;
  private plate: WebGLFramebuffer;
  /** Bytes hold less than floats do: there, a line counts for less. */
  private unit = 1;
  private float: boolean;
  private runs: { from: number; count: number; width: number }[] = [];
  private view = new Float32Array(16);
  private raf = 0;
  private last = 0;
  private time = 0;
  private scale = Math.min(devicePixelRatio || 1, 2);
  private slow = 0;
  private dirty = true;
  private steps: number;
  private w = 1;
  private h = 1;

  constructor(private canvas: HTMLCanvasElement, objects: Float32Array, private count: number, private end: number, scene: Scene, calm: boolean) {
    const gl = canvas.getContext("webgl2", { antialias: true, alpha: false, powerPreference: "high-performance" });
    if (!gl) throw new Error("no WebGL2 context");
    this.gl = gl;
    this.scene = { ...scene };
    this.target = { ...scene };
    this.calm = calm;
    this.steps = innerWidth < 820 ? 9 : MOST_STEPS;
    this.float = !!gl.getExtension("EXT_color_buffer_float");
    this.unit = this.float ? 1 : 1 / 12;
    this.programs = {
      trail: this.program(TRAIL_VS, TRAIL_FS),
      dot: this.program(DOT_VS, DOT_FS),
      paper: this.program(PAPER_VS, PAPER_FS),
      print: this.program(PRINT_VS, PRINT_FS),
      line: this.program(LINE_VS, LINE_FS),
    };
    const corners = this.buffer(new Float32Array([0, 0, 1, 0, 0, 1, 1, 1]));
    const wide = this.buffer(new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]));
    const all = this.buffer(objects);
    this.pickBuffer = this.buffer(new Uint8Array(count).fill(255));
    this.lineBuffer = this.buffer(new Float32Array(0));
    this.vaos = { trail: gl.createVertexArray()!, dot: gl.createVertexArray()!, paper: gl.createVertexArray()!, print: gl.createVertexArray()!, line: gl.createVertexArray()! };
    for (const [name, divisor] of [["trail", 1], ["dot", 0]] as const) {
      this.point(name, all, STRIDE, divisor, FIELDS, 0);
      const at = gl.getAttribLocation(this.programs[name].id, "aPick");
      gl.bindBuffer(gl.ARRAY_BUFFER, this.pickBuffer);
      gl.enableVertexAttribArray(at);
      gl.vertexAttribPointer(at, 1, gl.UNSIGNED_BYTE, true, 1, 0);
      gl.vertexAttribDivisor(at, divisor);
    }
    this.point("paper", wide, 8, 0, [["aCorner", 2]], 0);
    this.point("print", wide, 8, 0, [["aCorner", 2]], 0);
    this.point("line", corners, 8, 0, [["aCorner", 2]], 0);
    gl.bindVertexArray(null);
    this.inks = gl.createTexture()!;
    this.plate = gl.createFramebuffer()!;
    this.raf = requestAnimationFrame(this.tick);
  }

  dispose(): void {
    cancelAnimationFrame(this.raf);
    this.onFrame = null;
  }

  /** Which objects are drawn in full: 255 for those, 0 for the rest, or null for all of them. */
  setPicks(picks: Uint8Array | null): void {
    const { gl } = this;
    gl.bindBuffer(gl.ARRAY_BUFFER, this.pickBuffer);
    gl.bufferData(gl.ARRAY_BUFFER, picks ?? new Uint8Array(this.count).fill(255), gl.STATIC_DRAW);
    this.dirty = true;
  }

  setLines(lines: Line[]): void {
    this.runs = [];
    const out: number[] = [];
    for (const { points, color, width } of lines) {
      const from = out.length / 7;
      for (let i = 0; i + 3 < points.length; i += 2) out.push(points[i], points[i + 1], points[i + 2], points[i + 3], ...color);
      this.runs.push({ from, count: out.length / 7 - from, width });
    }
    this.gl.bindBuffer(this.gl.ARRAY_BUFFER, this.lineBuffer);
    this.gl.bufferData(this.gl.ARRAY_BUFFER, new Float32Array(out), this.gl.STATIC_DRAW);
    this.dirty = true;
  }

  /** Where a point of the chart is on the page, in CSS pixels. */
  project(x: number, y: number): { x: number; y: number; visible: boolean } {
    const m = this.view;
    const w = m[3] * x + m[7] * y + m[15];
    const px = (m[0] * x + m[4] * y + m[12]) / w + this.scene.sx;
    const py = (m[1] * x + m[5] * y + m[13]) / w + this.scene.sy;
    return { x: ((px + 1) / 2) * this.w, y: ((1 - py) / 2) * this.h, visible: w > 0.05 && Math.abs(px) < 1.05 && Math.abs(py) < 1.05 };
  }

  /** The point of the chart under a point of the page, looking straight at it. */
  under(clientX: number, clientY: number): { x: number; y: number } {
    const { cx, cy, dist, stretch, sx, sy } = this.scene;
    return {
      x: cx + (((clientX / this.w) * 2 - 1 - sx) * HALF * dist * (this.w / this.h)) / stretch,
      y: cy + (1 - (clientY / this.h) * 2 - sy) * HALF * dist,
    };
  }

  private tick = (time: number) => {
    this.raf = requestAnimationFrame(this.tick);
    const dt = Math.min(0.1, (time - this.last) / 1000 || 0.016);
    this.last = time;
    let moved = this.dirty || this.canvas.clientWidth !== this.w || this.canvas.clientHeight !== this.h;
    for (const key of Object.keys(this.target) as (keyof Scene)[]) {
      const gap = this.target[key] - this.scene[key];
      if (gap === 0) continue;
      moved = true;
      this.scene[key] = this.calm || Math.abs(gap) < 1e-4 * Math.max(1e-2, Math.min(1, Math.abs(this.target[key]))) ? this.target[key] : this.scene[key] + gap * (1 - Math.exp(-dt * (PACE[key] ?? 3.2)));
    }
    if (this.scene.ring > 0.01 && !this.calm) {
      this.time += dt;
      moved = true;
    }
    // A still picture is not drawn again.
    if (moved) {
      this.dirty = false;
      // A machine that cannot keep up gets fewer pixels, not fewer frames.
      this.slow = this.slow * 0.96 + (dt > 0.034 ? 0.04 : 0);
      if (this.slow > 0.7 && this.scale > 0.75) {
        this.scale = Math.max(0.75, this.scale * 0.8);
        this.slow = 0;
      } else if (this.slow > 0.7) {
        this.steps = 6;
      }
      this.draw();
    }
    this.onFrame?.(this.scene, dt);
  };

  private look(): void {
    const { cx, cy, dist, stretch, turn, lift } = this.scene;
    const a = (turn * Math.PI) / 180;
    const l = (lift * Math.PI) / 180;
    const back = [Math.sin(a) * Math.cos(l), Math.sin(l), Math.cos(a) * Math.cos(l)];
    const right = [Math.cos(a), 0, -Math.sin(a)];
    const up = [back[1] * right[2], back[2] * right[0] - back[0] * right[2], -back[1] * right[0]];
    const eye = [cx + back[0] * dist, cy + back[1] * dist, back[2] * dist];
    const dot = (v: number[]) => -(v[0] * eye[0] + v[1] * eye[1] + v[2] * eye[2]);
    const fy = 1 / HALF;
    const fx = fy / (this.w / this.h);
    const near = 0.01;
    const far = 200;
    const c = (far + near) / (near - far);
    const d = (2 * far * near) / (near - far);
    for (let i = 0; i < 3; i++) {
      this.view[i * 4] = right[i] * fx;
      this.view[i * 4 + 1] = up[i] * fy;
      this.view[i * 4 + 2] = back[i] * c;
      this.view[i * 4 + 3] = -back[i];
    }
    this.view[12] = dot(right) * fx;
    this.view[13] = dot(up) * fy;
    this.view[14] = dot(back) * c + d;
    this.view[15] = -dot(back);
    // Time is stretched around the middle of the shot.
    for (let i = 0; i < 4; i++) {
      this.view[12 + i] += this.view[i] * cx * (1 - stretch);
      this.view[i] *= stretch;
    }
  }

  private draw(): void {
    const { gl, canvas, scene } = this;
    this.w = canvas.clientWidth || 1;
    this.h = canvas.clientHeight || 1;
    const W = Math.max(1, Math.round(this.w * this.scale));
    const H = Math.max(1, Math.round(this.h * this.scale));
    if (canvas.width !== W || canvas.height !== H || !this.sized) {
      canvas.width = W;
      canvas.height = H;
      this.sized = true;
      gl.bindTexture(gl.TEXTURE_2D, this.inks);
      if (this.float) gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA16F, W, H, 0, gl.RGBA, gl.HALF_FLOAT, null);
      else gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, W, H, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
      gl.bindFramebuffer(gl.FRAMEBUFFER, this.plate);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, this.inks, 0);
    }
    this.look();
    gl.viewport(0, 0, W, H);
    gl.enable(gl.BLEND);

    // Every line adds its ink to the plate.
    gl.bindFramebuffer(gl.FRAMEBUFFER, this.plate);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.blendFunc(gl.ONE, gl.ONE);
    const drawn = 1 - Math.min(1, scene.ring * 2.5);
    if (drawn > 0) {
      const at = this.use("trail", W, H);
      gl.uniform1f(at("uInk"), scene.ink * drawn);
      gl.uniform1f(at("uRest"), scene.rest * drawn);
      gl.uniform1f(at("uWidth"), 1.1 * this.scale);
      gl.uniform1f(at("uSteps"), this.steps);
      gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, (this.steps + 1) * 2, this.count);
    }
    if (scene.dots > 0.01) {
      const at = this.use("dot", W, H);
      gl.uniform1f(at("uRing"), scene.ring);
      gl.uniform1f(at("uTime"), this.time);
      gl.uniform1f(at("uDot"), scene.dot * this.scale);
      gl.uniform1f(at("uDotInk"), scene.dots);
      gl.uniform1f(at("uRest"), scene.rest);
      gl.drawArrays(gl.POINTS, 0, this.count);
    }

    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.clearColor(...PAPER, 1);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.disable(gl.BLEND);
    let at = this.use("paper", W, H);
    gl.uniform1f(at("uGrid"), scene.grid);
    gl.uniform1f(at("uRing"), Math.max(0, Math.min(1, scene.ring * 1.6 - 0.4)));
    gl.uniform1fv(at("uHeights[0]"), HEIGHTS.map(yOf));
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    // Then the plate is printed on the paper.
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    at = this.use("print", W, H);
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, this.inks);
    gl.uniform1i(at("uInks"), 0);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);

    if (scene.lines > 0.01 && this.runs.length) {
      at = this.use("line", W, H);
      gl.uniform1f(at("uAlpha"), scene.lines);
      for (const { from, count, width } of this.runs) {
        this.point("line", this.lineBuffer, 28, 1, [["aEnds", 4], ["aColor", 3]], from * 28);
        gl.uniform1f(at("uWidth"), width * this.scale);
        gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, count);
      }
    }
    gl.bindVertexArray(null);
  }
  private sized = false;

  private use(name: Program, W: number, H: number) {
    const { gl, scene } = this;
    const { id, at } = this.programs[name];
    gl.useProgram(id);
    gl.bindVertexArray(this.vaos[name]);
    gl.uniformMatrix4fv(at("uView"), false, this.view);
    gl.uniform2f(at("uShift"), scene.sx, scene.sy);
    gl.uniform2f(at("uScreen"), W, H);
    gl.uniform1f(at("uNow"), scene.now);
    gl.uniform1f(at("uEnd"), this.end);
    gl.uniform1f(at("uDepth"), scene.depth);
    gl.uniform1f(at("uUnit"), this.unit);
    gl.uniform3f(at("uPaper"), ...PAPER);
    gl.uniform3f(at("uFade"), scene.fadeFrom, scene.fadeTo, this.fadeDown ? 1 : 0);
    return at;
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

  private buffer(data: Float32Array | Uint8Array): WebGLBuffer {
    const made = this.gl.createBuffer()!;
    this.gl.bindBuffer(this.gl.ARRAY_BUFFER, made);
    this.gl.bufferData(this.gl.ARRAY_BUFFER, data, this.gl.STATIC_DRAW);
    return made;
  }
  private point(program: Program, buffer: WebGLBuffer, stride: number, divisor: number, fields: [string, number][], start: number): void {
    const { gl } = this;
    gl.bindVertexArray(this.vaos[program]);
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    let offset = start;
    for (const [name, size] of fields) {
      const at = gl.getAttribLocation(this.programs[program].id, name);
      if (at >= 0) {
        gl.enableVertexAttribArray(at);
        gl.vertexAttribPointer(at, size, gl.FLOAT, false, stride, offset);
        gl.vertexAttribDivisor(at, divisor);
      }
      offset += size * 4;
    }
  }
}
