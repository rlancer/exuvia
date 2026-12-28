// The dots of the hero (components/Hero.astro) and of /examples/
// (components/AppCloud.astro): one field of them that takes the shape of one
// live app after another. tools/clouds.py makes the clouds
// from the data the apps publish and says how the files are laid out.
//
// Everything is drawn in stage units: the stage is a circle of radius 1 around
// the middle of the box the page gives it, and the viewer is AWAY from it.
import facts from "../assets/clouds/clouds.json";
import satellites from "../assets/clouds/satellites.bin?url";
import climate from "../assets/clouds/climate.bin?url";
import soccer from "../assets/clouds/soccer.bin?url";
import taxi from "../assets/clouds/taxi.bin?url";
import sloppies from "../assets/clouds/sloppies.bin?url";

export type CloudName = keyof typeof facts;
const FILES: Record<CloudName, string> = { satellites, climate, soccer, taxi, sloppies };

type RGB = [number, number, number];
/** How a cloud stands on the stage. Angles are in radians. */
interface Pose {
  /** Stage units to one of the cloud's own. */
  scale: number;
  tilt: number;
  yaw: number;
  /** Turns all the way around at this pace, or else rocks this far to each side. */
  spin?: number;
  sway?: number;
  /** Up, in stage units. */
  lift: number;
  /** A globe in the middle, this big in the cloud's units, and the light around it. */
  globe: number;
  glow: RGB;
}
const POSES: Record<CloudName, Pose> = {
  satellites: { scale: 0.66, tilt: 0.38, yaw: -0.25, spin: 0.045, lift: 0, globe: 0.985, glow: [0.24, 0.42, 1] },
  climate: { scale: 0.47, tilt: 0.44, yaw: -0.6, spin: 0.07, lift: 0, globe: 0.985, glow: [0.95, 0.3, 0.1] },
  soccer: { scale: 0.4, tilt: 0.8, yaw: -0.1, sway: 0.13, lift: 0.02, globe: 0, glow: [0, 0, 0] },
  taxi: { scale: 0.47, tilt: 0.76, yaw: -0.12, sway: 0.3, lift: -0.14, globe: 0, glow: [0, 0, 0] },
  sloppies: { scale: 0.68, tilt: 0.1, yaw: -0.14, sway: 0.28, lift: -0.1, globe: 0.985, glow: [1, 0.3, 0.58] },
};
const AWAY = 6;
/** Seconds for one cloud to turn into the next. */
export const MOLT = 2.6;

interface Cloud {
  name: CloudName;
  count: number;
  points: Float32Array;
  tones: Uint8Array;
  axes: Int8Array;
}

async function load(name: CloudName): Promise<Cloud> {
  const response = await fetch(FILES[name]);
  if (!response.ok || !response.body) throw new Error(`${name}: ${response.status}`);
  const raw = new Uint8Array(await new Response(response.body.pipeThrough(new DecompressionStream("gzip"))).arrayBuffer());
  const { reach, orbits, palette } = facts[name];
  const count = raw.length / (orbits ? 10 : 7);
  const points = new Float32Array(count * 3);
  const tones = new Uint8Array(count * 4);
  const axes = new Int8Array(count * 4);
  for (let i = 0; i < count; i++) {
    for (let k = 0; k < 3; k++) {
      const whole = raw[count * 2 * k + i] * 256 + raw[count * (2 * k + 1) + i];
      points[i * 3 + k] = (whole / 65535 - 0.5) * 2 * reach;
      if (orbits) axes[i * 4 + k] = (raw[count * (7 + k) + i] << 24) >> 24;
    }
    const [r, g, b, size] = palette[raw[count * 6 + i]];
    tones.set([r, g, b, Math.round(size * 128)], i * 4);
  }
  return { name, count, points, tones, axes };
}

const DOT_VS = `#version 300 es
precision highp float;
layout(location=0) in vec3 aFrom;
layout(location=1) in vec4 aFromTone;
layout(location=2) in vec4 aFromAxis;
layout(location=3) in vec3 aTo;
layout(location=4) in vec4 aToTone;
layout(location=5) in vec4 aToAxis;
uniform mat3 uFrom, uTo;
uniform vec2 uLift;
uniform vec2 uGlobe;     // the globe's radius and height
uniform vec2 uMiddle;    // of the stage, in clip units
uniform vec2 uUnit;      // clip units to a stage unit
uniform float uMolt, uClock, uCount, uSize, uRise;
out vec3 vColor;

float dice(float n) { return fract(sin(n * 12.9898) * 43758.5453); }
vec3 orbit(vec3 p, vec3 axis) {
  float l = length(axis);
  if (l < 0.5) return p;
  axis /= l;
  float turn = uClock * 0.16 * pow(max(1.0, length(p)), -1.5);
  return p * cos(turn) + cross(axis, p) * sin(turn) + axis * dot(axis, p) * (1.0 - cos(turn));
}
void main() {
  float id = float(gl_VertexID);
  // The change runs across the field like a shell coming off, one end first.
  float wait = id / uCount * 0.5 + dice(id) * 0.12;
  float t = clamp((uMolt - wait) / 0.38, 0.0, 1.0);
  t = t * t * t * (t * (t * 6.0 - 15.0) + 10.0);

  vec3 from = orbit(aFrom, aFromAxis.xyz);
  // The first time, what flies comes up from the ground.
  bool flies = length(aFromAxis.xyz) > 0.5;
  float up = clamp(uRise * 1.7 - dice(id + 0.5) * 0.7, 0.0, 1.0);
  up = 1.0 - pow(1.0 - up, 4.0);
  if (flies) from *= mix(1.0 / length(from), 1.0, up);
  vec3 a = uFrom * from + vec3(0.0, uLift.x, 0.0);
  vec3 b = uTo * orbit(aTo, aToAxis.xyz) + vec3(0.0, uLift.y, 0.0);
  vec3 p = mix(a, b, t);
  vec3 stray = vec3(dice(id + 1.0), dice(id + 2.0), dice(id + 3.0)) - 0.5;
  p += stray * vec3(0.3, 0.9, 0.9) * sin(3.14159 * t);

  float near = AWAY / max(0.4, AWAY - p.z);
  gl_Position = vec4(uMiddle + p.xy * uUnit * near, 0.0, 1.0);
  vec4 tone = mix(aFromTone, aToTone, t);
  float size = uSize * tone.a * 1.992 * near;
  gl_PointSize = max(size, 1.0) + 1.0;

  // Behind the globe, or behind the viewer: not there.
  vec3 ray = p - vec3(0.0, 0.0, AWAY);
  vec3 middle = vec3(0.0, uGlobe.y, -AWAY);
  float along = dot(middle, normalize(ray));
  float miss = dot(middle, middle) - along * along;
  float inside = uGlobe.x * uGlobe.x - miss;
  bool hidden = inside > 0.0 && length(ray) > along - sqrt(inside) + 0.03;
  float light = hidden || AWAY - p.z < 0.5 ? 0.0 : mix(0.4, 1.0, smoothstep(-1.3, 0.7, p.z));
  // A dot under a pixel wide is dimmer, not smaller.
  light *= min(1.0, size * size);
  if (flies) light *= mix(smoothstep(0.0, 0.25, up), 1.0, t);
  vColor = tone.rgb * light;
}`.replaceAll("AWAY", AWAY.toFixed(1));

const DOT_FS = `#version 300 es
precision mediump float;
in vec3 vColor;
out vec4 color;
void main() {
  float r = length(gl_PointCoord - 0.5) * 2.0;
  // Light on light: it adds to what is behind it, the page too.
  color = vec4(vColor * (1.0 - smoothstep(0.45, 1.0, r)), 0.0);
}`;

const GLOBE_VS = `#version 300 es
void main() { gl_Position = vec4(vec2(gl_VertexID & 1, gl_VertexID >> 1) * 4.0 - 1.0, 0.0, 1.0); }`;
const GLOBE_FS = `#version 300 es
precision highp float;
uniform vec2 uGlobe, uMiddle, uUnit, uView;
uniform vec3 uGlow;
out vec4 color;
void main() {
  if (uGlobe.x < 0.01) discard;
  vec2 q = (gl_FragCoord.xy / uView * 2.0 - 1.0 - uMiddle) / uUnit;
  vec3 ray = normalize(vec3(q, -AWAY));
  vec3 middle = vec3(0.0, uGlobe.y, -AWAY);
  float along = dot(middle, ray);
  float miss = sqrt(max(0.0, dot(middle, middle) - along * along)) / uGlobe.x;
  float pixel = 2.0 / (uView.x * uUnit.x * uGlobe.x);
  float disc = 1.0 - smoothstep(1.0 - pixel, 1.0 + pixel, miss);
  float edge = 1.0 - sqrt(max(0.0, 1.0 - miss * miss));
  vec3 body = vec3(0.012, 0.018, 0.034) + uGlow * (0.04 + 0.5 * pow(edge, 2.6));
  float air = (0.42 * exp(-(miss - 1.0) * 14.0) + 0.13 * exp(-(miss - 1.0) * 3.2)) * smoothstep(0.0, 0.3, uGlobe.x);
  color = vec4(mix(uGlow * air, body, disc), disc);
}`.replaceAll("AWAY", AWAY.toFixed(1));

function program(gl: WebGL2RenderingContext, vs: string, fs: string) {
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
  const uniforms: Record<string, WebGLUniformLocation> = {};
  for (let i = 0; i < gl.getProgramParameter(it, gl.ACTIVE_UNIFORMS); i++) {
    const { name } = gl.getActiveUniform(it, i)!;
    uniforms[name] = gl.getUniformLocation(it, name)!;
  }
  return { it, uniforms };
}

/** By rows: turned by yaw around up, then tipped toward the viewer, then scaled. */
function turn({ scale }: Pose, yaw: number, tilt: number): number[] {
  const [cy, sy, ct, st] = [Math.cos(yaw), Math.sin(yaw), Math.cos(tilt), Math.sin(tilt)];
  return [cy, 0, sy, st * sy, ct, -st * cy, -ct * sy, st, ct * cy].map((v) => v * scale);
}

export interface Label {
  text: string;
  x: number;
  y: number;
}

export class Field {
  private gl: WebGL2RenderingContext;
  private dots: ReturnType<typeof program>;
  private ball: ReturnType<typeof program>;
  private loaded = new Map<CloudName, Promise<{ cloud: Cloud; buffers: WebGLBuffer[] }>>();
  private vao: WebGLVertexArrayObject;
  private from: CloudName | null = null;
  private to: CloudName | null = null;
  private count = 0;
  private molt = 1;
  private rise = 0;
  private clock = 0;
  private wanted: CloudName | null = null;
  /** How far each cloud has been turned, by itself and by hand. */
  private turned = Object.fromEntries(Object.keys(POSES).map((k) => [k, { yaw: 0, tilt: 0 }])) as Record<CloudName, { yaw: number; tilt: number }>;
  private box = { x: 0, y: 0, r: 1, w: 1, h: 1 };

  constructor(private canvas: HTMLCanvasElement, private calm: boolean) {
    const gl = canvas.getContext("webgl2", { antialias: false, depth: false, powerPreference: "low-power" });
    if (!gl) throw new Error("no WebGL 2");
    this.gl = gl;
    this.dots = program(gl, DOT_VS, DOT_FS);
    this.ball = program(gl, GLOBE_VS, GLOBE_FS);
    this.vao = gl.createVertexArray()!;
    if (calm) this.rise = 1;
  }

  fetch(name: CloudName) {
    let it = this.loaded.get(name);
    if (!it) {
      it = load(name).then((cloud) => {
        const { gl } = this;
        const buffers = [cloud.points, cloud.tones, cloud.axes].map((data) => {
          const buffer = gl.createBuffer()!;
          gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
          gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
          return buffer;
        });
        return { cloud, buffers };
      });
      // One that failed may be asked for again.
      it.catch(() => this.loaded.delete(name));
      this.loaded.set(name, it);
    }
    return it;
  }

  /** Turns the field into another cloud, from whichever it is now. */
  async show(name: CloudName) {
    this.wanted = name;
    const next = await this.fetch(name);
    // A change that is under way is finished first, only faster, so nothing jumps.
    while (this.molt < 1 && this.wanted === name) await new Promise((done) => setTimeout(done, 80));
    if (this.wanted !== name || this.to === name) return;
    this.from = this.to ?? name;
    this.to = name;
    this.molt = this.from === name || this.calm ? 1 : 0;
    this.count = next.cloud.count;
    const { gl } = this;
    const last = await this.fetch(this.from);
    gl.bindVertexArray(this.vao);
    [last, next].forEach(({ buffers }, side) => {
      const at = side * 3;
      const read = (k: number, size: number, type: number, normal: boolean) => {
        gl.bindBuffer(gl.ARRAY_BUFFER, buffers[k]);
        gl.enableVertexAttribArray(at + k);
        gl.vertexAttribPointer(at + k, size, type, normal, 0, 0);
      };
      read(0, 3, gl.FLOAT, false);
      read(1, 4, gl.UNSIGNED_BYTE, true);
      read(2, 4, gl.BYTE, true);
    });
  }

  /** The canvas's size and the box in it for the stage, in CSS pixels. */
  place(w: number, h: number, stage: { x: number; y: number; w: number; h: number }) {
    const ratio = Math.min(2, devicePixelRatio || 1, Math.sqrt(4_500_000 / Math.max(1, w * h)));
    const [cw, ch] = [Math.round(w * ratio), Math.round(h * ratio)];
    if (this.canvas.width !== cw) this.canvas.width = cw;
    if (this.canvas.height !== ch) this.canvas.height = ch;
    this.box = { x: stage.x + stage.w / 2, y: stage.y + stage.h / 2, r: Math.min(stage.w / 2, stage.h / 2), w, h };
  }

  drag(dx: number, dy: number) {
    if (!this.to) return;
    const turned = this.turned[this.to];
    const pose = POSES[this.to];
    turned.yaw += dx / this.box.r;
    turned.tilt = Math.max(0.05 - pose.tilt, Math.min(1.45 - pose.tilt, turned.tilt + dy / this.box.r));
  }

  get settled() {
    return this.molt >= 1;
  }

  private stand(name: CloudName) {
    const pose = POSES[name];
    const turned = this.turned[name];
    const sway = pose.sway ? Math.sin(this.clock * 0.22) * pose.sway : 0;
    return { pose, yaw: pose.yaw + sway + turned.yaw, tilt: pose.tilt + turned.tilt };
  }

  /** One frame, `dt` seconds after the last. */
  draw(dt: number) {
    const { gl, box } = this;
    if (!this.from || !this.to) return;
    const step = this.calm ? 0 : dt;
    this.clock += step;
    this.rise = Math.min(1, this.rise + step / 3.2);
    this.molt = this.calm ? 1 : Math.min(1, this.molt + (dt / MOLT) * (this.wanted === this.to ? 1 : 4));
    for (const name of new Set([this.from, this.to])) this.turned[name].yaw += (POSES[name].spin ?? 0) * step;

    const [a, b] = [this.stand(this.from), this.stand(this.to)];
    const t = this.molt * this.molt * (3 - 2 * this.molt);
    const mix = (p: number, q: number) => p + (q - p) * t;
    // A globe that is going shrinks to nothing in the first half; one that comes grows in the second.
    const size = (p: Pose, share: number) => p.globe * p.scale * Math.max(0, Math.min(1, share));
    const both = a.pose.globe > 0 && b.pose.globe > 0;
    const globe = both ? mix(size(a.pose, 1), size(b.pose, 1)) : Math.max(size(a.pose, 1 - t * 2.2), size(b.pose, t * 2.2 - 1.2));
    const glow = a.pose.glow.map((v, k) => (both ? mix(v, b.pose.glow[k]) : a.pose.globe && t < 0.5 ? v : b.pose.glow[k]));

    const { width, height } = this.canvas;
    const ratio = width / box.w;
    const middle = [(box.x / box.w) * 2 - 1, 1 - (box.y / box.h) * 2];
    const unit = [(box.r / box.w) * 2, (box.r / box.h) * 2];
    gl.viewport(0, 0, width, height);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);

    gl.disable(gl.BLEND);
    gl.useProgram(this.ball.it);
    gl.bindVertexArray(null);
    let u = this.ball.uniforms;
    gl.uniform2f(u.uGlobe, globe, mix(a.pose.lift, b.pose.lift));
    gl.uniform2f(u.uMiddle, middle[0], middle[1]);
    gl.uniform2f(u.uUnit, unit[0], unit[1]);
    gl.uniform2f(u.uView, width, height);
    gl.uniform3f(u.uGlow, glow[0], glow[1], glow[2]);
    gl.drawArrays(gl.TRIANGLES, 0, 3);

    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE);
    gl.useProgram(this.dots.it);
    gl.bindVertexArray(this.vao);
    u = this.dots.uniforms;
    gl.uniformMatrix3fv(u.uFrom, true, turn(a.pose, a.yaw, a.tilt));
    gl.uniformMatrix3fv(u.uTo, true, turn(b.pose, b.yaw, b.tilt));
    gl.uniform2f(u.uLift, a.pose.lift, b.pose.lift);
    gl.uniform2f(u.uGlobe, globe, mix(a.pose.lift, b.pose.lift));
    gl.uniform2f(u.uMiddle, middle[0], middle[1]);
    gl.uniform2f(u.uUnit, unit[0], unit[1]);
    gl.uniform1f(u.uMolt, this.molt);
    gl.uniform1f(u.uRise, this.rise);
    gl.uniform1f(u.uClock, this.clock);
    gl.uniform1f(u.uCount, this.count);
    gl.uniform1f(u.uSize, Math.max(0.95, Math.min(2.1, box.r * 0.0056)) * ratio);
    gl.drawArrays(gl.POINTS, 0, this.count);
  }

  /** Where the cloud's labels are, in CSS pixels: none while it changes. */
  labels(): Label[] {
    if (!this.to || this.molt < 1) return [];
    const { pose, yaw, tilt } = this.stand(this.to);
    // What spins turns under its labels: they mark a ring, not a place on it.
    const m = turn(pose, pose.spin ? 0 : yaw, tilt);
    return (facts[this.to].labels as { text: string; at: number[] }[]).map(({ text, at }) => {
      const [x, y, z] = [0, 3, 6].map((r) => m[r] * at[0] + m[r + 1] * at[1] + m[r + 2] * at[2]);
      const near = AWAY / (AWAY - z);
      return { text, x: this.box.x + x * near * this.box.r, y: this.box.y - (y + pose.lift) * near * this.box.r };
    });
  }
}
