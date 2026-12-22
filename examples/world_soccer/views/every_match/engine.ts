import { ARC_FS, ARC_VS, DOT_FS, DOT_VS, FIELD_FS, FIELD_VS, LINE_FS, LINE_VS } from "./shaders";

/** On the field, x is time in decades since 1872 and y is a rating: 200 points to the unit, 0 at 1500. */
export interface Scene {
  cx: number;
  cy: number;
  dist: number;
  /** Degrees from straight above. */
  tilt: number;
  yaw: number;
  /** Where the middle of the shot sits on the screen, in clip units. */
  sx: number;
  sy: number;
  now: number;
  /** How long a dot takes to land, in decades. */
  drop: number;
  /** 0: on the field; 1: every match at its final score. */
  grid: number;
  era: number;
  chalk: number;
  dots: number;
  lines: number;
  arcs: number;
}
export interface Line {
  /** x, y pairs. */
  points: Float32Array;
  /** Shirt and trim, one per stretch, or one for all of it. */
  colors: [number, number, number, number, number, number][];
  width: number;
}
export interface Arc {
  x: number;
  from: number;
  to: number;
  height: number;
  tint: [number, number, number, number];
}

const FOV = (32 * Math.PI) / 180;
const HALF = Math.tan(FOV / 2);
const BACK = [0.036, 0.15, 0.09];
const ARC_STEPS = 20;
/** How fast each quantity follows its target, per second. */
const PACE: Partial<Record<keyof Scene, number>> = { grid: 1.5, drop: 8, now: 5, lines: 5, arcs: 5, era: 6 };

/** The distance and shift that put a box of the field in a part of the screen (0..1, from the top left). */
export function frame(
  box: [number, number, number, number],
  part: [number, number, number, number],
  aspect: number,
): Pick<Scene, "cx" | "cy" | "dist" | "sx" | "sy"> {
  const [x0, y0, x1, y1] = box;
  const [l, t, r, b] = part;
  return {
    cx: (x0 + x1) / 2,
    cy: (y0 + y1) / 2,
    dist: Math.max((y1 - y0) / (b - t), (x1 - x0) / (r - l) / aspect) / (2 * HALF),
    sx: l + r - 1,
    sy: 1 - (t + b),
  };
}

export class Engine {
  scene: Scene;
  target: Scene;
  /** Scenes change at once instead of moving. */
  readonly calm: boolean;
  onFrame: ((scene: Scene, dt: number) => void) | null = null;

  private gl: WebGL2RenderingContext;
  private programs: Record<"field" | "dot" | "line" | "arc", { id: WebGLProgram; at: (name: string) => WebGLUniformLocation | null }>;
  private vaos: Record<"field" | "dot" | "line" | "arc", WebGLVertexArrayObject>;
  private lineBuffer: WebGLBuffer;
  private arcBuffer: WebGLBuffer;
  private counts = { dot: 0, arc: 0 };
  private runs: { from: number; count: number; width: number }[] = [];
  private view = new Float32Array(16);
  private eye = [0, 0, 1];
  private raf = 0;
  private last = 0;
  private scale = Math.min(devicePixelRatio || 1, 2);
  private slow = 0;
  private w = 1;
  private h = 1;

  /** `dots` holds x, y, score x, score y, side and a random number for each. */
  constructor(private canvas: HTMLCanvasElement, dots: Float32Array, private field: [number, number, number, number], scene: Scene, calm: boolean) {
    const gl = canvas.getContext("webgl2", { antialias: true, alpha: false, powerPreference: "high-performance" });
    if (!gl) throw new Error("no WebGL2 context");
    this.gl = gl;
    this.scene = { ...scene };
    this.target = { ...scene };
    this.calm = calm;
    this.programs = {
      field: this.program(FIELD_VS, FIELD_FS),
      dot: this.program(DOT_VS, DOT_FS),
      line: this.program(LINE_VS, LINE_FS),
      arc: this.program(ARC_VS, ARC_FS),
    };
    const corners = this.buffer(new Float32Array([0, 0, 1, 0, 0, 1, 1, 1]));
    const wide = this.buffer(new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]));
    const steps = this.buffer(Float32Array.from({ length: ARC_STEPS + 1 }, (_, i) => i / ARC_STEPS));
    this.lineBuffer = this.buffer(new Float32Array(0));
    this.arcBuffer = this.buffer(new Float32Array(0));
    this.counts.dot = dots.length / 6;
    this.vaos = {
      field: this.vao("field", [[wide, 8, 0, [["aCorner", 2]]]]),
      dot: this.vao("dot", [[this.buffer(dots), 24, 0, [["aAt", 2], ["aScore", 2], ["aSeed", 2]]]]),
      line: this.vao("line", [
        [corners, 8, 0, [["aCorner", 2]]],
        [this.lineBuffer, 40, 1, [["aEnds", 4], ["aShirt", 3], ["aEdge", 3]]],
      ]),
      arc: this.vao("arc", [
        [steps, 4, 0, [["aStep", 1]]],
        [this.arcBuffer, 32, 1, [["aArc", 4], ["aTint", 4]]],
      ]),
    };
    this.raf = requestAnimationFrame(this.tick);
  }

  dispose(): void {
    cancelAnimationFrame(this.raf);
    this.onFrame = null;
  }

  setLines(lines: Line[]): void {
    this.runs = [];
    const out: number[] = [];
    for (const { points, colors, width } of lines) {
      const from = out.length / 10;
      for (let i = 0; i + 3 < points.length; i += 2) out.push(points[i], points[i + 1], points[i + 2], points[i + 3], ...colors[Math.min(i / 2, colors.length - 1)]);
      this.runs.push({ from, count: out.length / 10 - from, width });
    }
    this.fill(this.lineBuffer, new Float32Array(out));
  }

  setArcs(arcs: Arc[]): void {
    this.counts.arc = arcs.length;
    this.fill(this.arcBuffer, Float32Array.from(arcs.flatMap((a) => [a.x, a.from, a.to, a.height, ...a.tint])));
  }

  /** Where a point of the field is on the page, in CSS pixels. */
  project(x: number, y: number, z = 0.03): { x: number; y: number; visible: boolean } {
    const m = this.view;
    const w = m[3] * x + m[7] * y + m[11] * z + m[15];
    const px = (m[0] * x + m[4] * y + m[8] * z + m[12]) / w + this.scene.sx;
    const py = (m[1] * x + m[5] * y + m[9] * z + m[13]) / w + this.scene.sy;
    return { x: ((px + 1) / 2) * this.w, y: ((1 - py) / 2) * this.h, visible: w > 0.05 && Math.abs(px) < 1.1 && Math.abs(py) < 1.1 };
  }

  /** The time under a point of the page, looking straight down. */
  timeAt(clientX: number): number {
    return this.scene.cx + ((clientX / this.w) * 2 - 1 - this.scene.sx) * HALF * this.scene.dist * (this.w / this.h);
  }

  private tick = (time: number) => {
    this.raf = requestAnimationFrame(this.tick);
    const dt = Math.min(0.1, (time - this.last) / 1000 || 0.016);
    this.last = time;
    // A machine that cannot keep up gets fewer pixels, not fewer frames.
    this.slow = this.slow * 0.96 + (dt > 0.034 ? 0.04 : 0);
    if (this.slow > 0.7 && this.scale > 0.75) {
      this.scale = Math.max(0.75, this.scale * 0.8);
      this.slow = 0;
    }
    for (const key of Object.keys(this.target) as (keyof Scene)[]) {
      const gap = this.target[key] - this.scene[key];
      this.scene[key] = this.calm || Math.abs(gap) < 1e-5 ? this.target[key] : this.scene[key] + gap * (1 - Math.exp(-dt * (PACE[key] ?? 3.2)));
    }
    this.draw();
    this.onFrame?.(this.scene, dt);
  };

  private look(): void {
    const { cx, cy, dist, tilt, yaw } = this.scene;
    const t = (tilt * Math.PI) / 180;
    const a = (yaw * Math.PI) / 180;
    // Back from the target, up, and to the right, for a camera that swings round the field's own upright.
    const back = [Math.sin(t) * Math.sin(a), -Math.sin(t) * Math.cos(a), Math.cos(t)];
    const right = [Math.cos(a), Math.sin(a), 0];
    const up = [-Math.cos(t) * Math.sin(a), Math.cos(t) * Math.cos(a), Math.sin(t)];
    const eye = [cx + back[0] * dist, cy + back[1] * dist, back[2] * dist];
    this.eye = eye;
    const dot = (v: number[]) => -(v[0] * eye[0] + v[1] * eye[1] + v[2] * eye[2]);
    const fy = 1 / HALF;
    const fx = fy / (this.w / this.h);
    const near = 0.05;
    const far = 120;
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
  }

  private draw(): void {
    const { gl, canvas, scene } = this;
    this.w = canvas.clientWidth || 1;
    this.h = canvas.clientHeight || 1;
    const W = Math.max(1, Math.round(this.w * this.scale));
    const H = Math.max(1, Math.round(this.h * this.scale));
    if (canvas.width !== W || canvas.height !== H) {
      canvas.width = W;
      canvas.height = H;
    }
    this.look();
    gl.viewport(0, 0, W, H);
    gl.clearColor(BACK[0], BACK[1], BACK[2], 1);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);

    let at = this.use("field");
    gl.uniform4f(at("uField"), ...this.field);
    gl.uniform1f(at("uChalk"), scene.chalk);
    gl.uniform1f(at("uGrid"), scene.grid);
    gl.uniform3f(at("uBack"), BACK[0], BACK[1], BACK[2]);
    gl.uniform3f(at("uEye"), this.eye[0], this.eye[1], this.eye[2]);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);

    if (scene.arcs > 0.01 && this.counts.arc) {
      at = this.use("arc");
      gl.uniform1f(at("uNow"), scene.now);
      gl.uniform1f(at("uDrop"), this.calm ? 0 : scene.drop);
      gl.uniform1f(at("uAlpha"), scene.arcs);
      gl.drawArraysInstanced(gl.LINE_STRIP, 0, ARC_STEPS + 1, this.counts.arc);
    }

    at = this.use("dot");
    gl.uniform1f(at("uNow"), scene.now);
    gl.uniform1f(at("uGrid"), scene.grid);
    gl.uniform1f(at("uEra"), scene.era);
    gl.uniform1f(at("uDots"), scene.dots);
    gl.uniform1f(at("uDrop"), this.calm ? 0 : scene.drop);
    gl.uniform1f(at("uPixels"), H / HALF / 2);
    gl.drawArrays(gl.POINTS, 0, this.counts.dot);

    if (scene.lines > 0.01) {
      at = this.use("line");
      gl.uniform2f(at("uScreen"), W, H);
      gl.uniform1f(at("uNow"), scene.now);
      gl.uniform1f(at("uAlpha"), scene.lines);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.lineBuffer);
      for (const { from, count, width } of this.runs) {
        this.point("line", this.lineBuffer, 40, 1, [["aEnds", 4], ["aShirt", 3], ["aEdge", 3]], from * 40);
        for (const trim of [1, 0]) {
          gl.uniform1f(at("uTrim"), trim);
          gl.uniform1f(at("uWidth"), (width + trim * 3) * this.scale);
          gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, count);
        }
      }
    }
    gl.bindVertexArray(null);
  }

  private use(name: keyof Engine["programs"]) {
    const { gl } = this;
    const { id, at } = this.programs[name];
    gl.useProgram(id);
    gl.bindVertexArray(this.vaos[name]);
    gl.uniformMatrix4fv(at("uView"), false, this.view);
    gl.uniform2f(at("uShift"), this.scene.sx, this.scene.sy);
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

  private buffer(data: Float32Array): WebGLBuffer {
    const made = this.gl.createBuffer()!;
    this.fill(made, data);
    return made;
  }
  private fill(buffer: WebGLBuffer, data: Float32Array): void {
    this.gl.bindBuffer(this.gl.ARRAY_BUFFER, buffer);
    this.gl.bufferData(this.gl.ARRAY_BUFFER, data, this.gl.STATIC_DRAW);
  }

  private vao(program: keyof Engine["programs"], sources: [WebGLBuffer, number, number, [string, number][]][]): WebGLVertexArrayObject {
    const made = this.gl.createVertexArray()!;
    this.gl.bindVertexArray(made);
    for (const [buffer, stride, divisor, fields] of sources) this.point(program, buffer, stride, divisor, fields, 0);
    this.gl.bindVertexArray(null);
    return made;
  }
  private point(program: keyof Engine["programs"], buffer: WebGLBuffer, stride: number, divisor: number, fields: [string, number][], start: number): void {
    const { gl } = this;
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
