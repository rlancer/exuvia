import type { Orbit } from "./orbits";
import { FIELDS, FLOATS, SPIN, orbitAt, pointOn } from "./orbits";
import { DOT_FS, DOT_VS, SPACE_FS, SPACE_VS, STAR_FS, STAR_VS, TRACK_FS, TRACK_VS } from "./shaders";

/** One shot: where the camera is, what it looks at, and the day. Angles are in degrees. */
export interface Scene {
  /** What the camera is above. Longitude is among the stars: the Earth turns under it. */
  lon: number;
  lat: number;
  /** The natural logarithm of how high the camera is, in Earths. */
  high: number;
  /** 0 looks straight down, 90 at the horizon, more than that up. */
  tilt: number;
  /** Which way is up on the screen when looking down, and which way it looks when it does not: 0 is north, 180 south. */
  head: number;
  /** How wide the lens is, from the top of the picture to the bottom. */
  lens: number;
  /** Where the middle of the shot sits on the screen, in clip units. */
  sx: number;
  sy: number;
  /** Where the sun is, as the camera is. */
  sun: number;
  now: number;
  /** The size of a dot, how bright it is, and how bright one that is not picked is. */
  dot: number;
  gain: number;
  rest: number;
  earth: number;
  tracks: number;
}
/** An orbit drawn as a line: an object's own, or a circle at a height. */
export interface Track {
  object?: number;
  orbit?: Orbit;
  color: [number, number, number];
  size: number;
  alpha: number;
}
export interface Place {
  x: number;
  y: number;
  visible: boolean;
}
export interface Size {
  w: number;
  h: number;
}
export interface Pictures {
  day: string;
  night: string;
  galaxy: string;
}

/** Seconds of flight to a second on the screen: five minutes. */
const HURRY = 300;
const STEPS = 2600;
export const KIND_COLORS: [number, number, number][] = [
  [0.45, 0.76, 1],
  [0.72, 0.75, 0.82],
  [0.72, 0.75, 0.82],
  [1, 0.4, 0.17],
];
/** How fast each quantity follows its target, per second. */
const PACE: Partial<Record<keyof Scene, number>> = { now: 7, dot: 3, gain: 3, rest: 3, tracks: 3 };
const RAD = Math.PI / 180;

type Program = "space" | "dot" | "track" | "star";
type Vec = [number, number, number];

/** How high the camera is for the Earth to be `size` of half the picture's height, as Scene.high. */
const highFor = (size: number, lens: number) => Math.log(Math.sqrt(1 + 1 / (size * Math.tan((lens * RAD) / 2)) ** 2) - 1);

/** The Earth beside the words, or above them on a phone: `size` of 1 fills the room there is. */
export function framed(size: number, { w, h }: Size, middle?: [number, number], room?: number): Pick<Scene, "high" | "lens" | "sx" | "sy"> {
  const wide = w > 820;
  const [x, y] = middle ?? (wide ? [0.69, 0.45] : [0.5, 0.27]);
  const fits = room ?? (wide ? Math.min(w * 0.6, h * 0.88) : Math.min(w, h * 0.5));
  return { lens: 34, high: highFor((size * fits) / h, 34), sx: x * 2 - 1, sy: 1 - y * 2 };
}

export class Engine {
  scene: Scene;
  target: Scene;
  /** Scenes change at once instead of moving, and nothing flies. */
  readonly calm: boolean;
  /** Seconds of flight since the page opened. */
  clock = 84_000;
  /** Where things are is made up, so it can stand still while someone looks for one. */
  still = false;
  onFrame: ((scene: Scene, dt: number) => void) | null = null;

  private gl: WebGL2RenderingContext;
  private programs: Record<Program, { id: WebGLProgram; at: (name: string) => WebGLUniformLocation | null }>;
  private vaos: Record<Program, WebGLVertexArrayObject>;
  private pickBuffer: WebGLBuffer;
  private pictures: { texture: WebGLTexture; shown: number; ready: boolean }[] = [];
  private tracks: Track[] = [];
  private eye: Vec = [0, 0, 3];
  private right: Vec = [1, 0, 0];
  private up: Vec = [0, 1, 0];
  private front: Vec = [0, 0, -1];
  private lens = 1;
  private raf = 0;
  private last = 0;
  private scale = Math.min(devicePixelRatio || 1, 2);
  private slow = 0;
  private dirty = true;
  private fresh = 20;
  private stars = 0;
  private gone = false;
  w = 1;
  h = 1;

  constructor(private canvas: HTMLCanvasElement, private objects: Float32Array, private today: number, pictures: Pictures, scene: Scene, calm: boolean) {
    const gl = canvas.getContext("webgl2", { antialias: false, alpha: false, powerPreference: "high-performance" });
    if (!gl) throw new Error("no WebGL2 context");
    this.gl = gl;
    this.scene = { ...scene };
    this.target = { ...scene };
    this.calm = calm;
    this.programs = {
      space: this.program(SPACE_VS, SPACE_FS),
      dot: this.program(DOT_VS, DOT_FS),
      track: this.program(TRACK_VS, TRACK_FS),
      star: this.program(STAR_VS, STAR_FS),
    };
    this.vaos = { space: gl.createVertexArray()!, dot: gl.createVertexArray()!, track: gl.createVertexArray()!, star: gl.createVertexArray()! };
    this.point("space", this.buffer(new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1])), 8, [["aCorner", 2]]);
    this.point("dot", this.buffer(objects), FLOATS * 4, FIELDS);
    this.pickBuffer = this.buffer(new Uint8Array(objects.length / FLOATS).fill(255));
    const at = gl.getAttribLocation(this.programs.dot.id, "aPick");
    gl.enableVertexAttribArray(at);
    gl.vertexAttribPointer(at, 1, gl.UNSIGNED_BYTE, true, 1, 0);
    this.point("track", this.buffer(Float32Array.from({ length: STEPS }, (_, i) => i)), 4, [["aAt", 1]]);
    const stars = starfield();
    this.stars = stars.length / 4;
    this.point("star", this.buffer(stars), 16, [["aStar", 4]]);
    gl.bindVertexArray(null);
    for (const url of [pictures.day, pictures.night, pictures.galaxy]) this.pictures.push(this.picture(url));
    this.raf = requestAnimationFrame(this.tick);
  }

  dispose(): void {
    this.gone = true;
    cancelAnimationFrame(this.raf);
    this.onFrame = null;
  }

  /** Draw again, though no scene has changed. */
  touch(): void {
    this.dirty = true;
  }

  /** Which objects are drawn in full: 255 for those, 0 for the rest, or null for all of them. */
  setPicks(picks: Uint8Array | null): void {
    const { gl } = this;
    gl.bindBuffer(gl.ARRAY_BUFFER, this.pickBuffer);
    gl.bufferData(gl.ARRAY_BUFFER, picks ?? new Uint8Array(this.objects.length / FLOATS).fill(255), gl.STATIC_DRAW);
    this.dirty = true;
  }

  setTracks(tracks: Track[]): void {
    this.tracks = tracks;
    this.dirty = true;
  }

  /** Go to a scene without the trip. */
  jump(scene: Partial<Scene>): void {
    Object.assign(this.target, scene);
    Object.assign(this.scene, scene);
    this.dirty = true;
  }

  orbitOf(i: number): Orbit | null {
    return orbitAt(this.objects, i, this.scene.now, this.clock, this.today);
  }

  /** What an object is above on a day, in the camera's degrees. */
  above(i: number, day: number): { lon: number; lat: number } | null {
    const orbit = orbitAt(this.objects, i, day, this.clock, this.today);
    if (!orbit) return null;
    const [x, y, z] = pointOn(orbit, orbit.e0, [0, 0, 0]);
    return { lon: Math.atan2(-z, x) / RAD, lat: Math.asin(y / Math.hypot(x, y, z)) / RAD };
  }

  /** Where an object is on the page, in CSS pixels, or null if it is not up. */
  find(i: number, spare: Vec = [0, 0, 0]): Place | null {
    const orbit = this.orbitOf(i);
    return orbit && this.project(pointOn(orbit, orbit.e0, spare));
  }

  project(p: Vec): Place {
    const { eye, right, up, front, lens, scene } = this;
    const d: Vec = [p[0] - eye[0], p[1] - eye[1], p[2] - eye[2]];
    const dot = (v: Vec) => d[0] * v[0] + d[1] * v[1] + d[2] * v[2];
    const away = dot(front);
    const px = (dot(right) * this.h) / this.w / lens / away + scene.sx;
    const py = dot(up) / lens / away + scene.sy;
    const far = Math.hypot(...d);
    const b = dot(eye) / far;
    const h = b * b - (eye[0] ** 2 + eye[1] ** 2 + eye[2] ** 2) + 1;
    const hidden = h > 0 && -b - Math.sqrt(h) > 0 && -b - Math.sqrt(h) < far;
    return { x: ((px + 1) / 2) * this.w, y: ((1 - py) / 2) * this.h, visible: away > 0 && !hidden && Math.abs(px) < 1 && Math.abs(py) < 1 };
  }

  /** The object closest to a point of the page, among those that count. */
  nearest(x: number, y: number, counts: (i: number) => boolean, reach: number): number {
    let best = -1;
    let closest = reach;
    const spare: Vec = [0, 0, 0];
    for (let i = 0; i < this.objects.length / FLOATS; i++) {
      if (!counts(i)) continue;
      const p = this.find(i, spare);
      if (!p?.visible) continue;
      const d = Math.hypot(p.x - x, p.y - y);
      if (d < closest) [closest, best] = [d, i];
    }
    return best;
  }

  /**
   * How many objects are above the horizon of someone standing under the camera. Counting takes a dozen calls,
   * one a frame, so that no frame waits for it: until the last of them this is null.
   */
  overhead(): number | null {
    const { lon, lat, now } = this.scene;
    const [a, l] = [lon * RAD, lat * RAD];
    const top: Vec = [Math.cos(l) * Math.cos(a), Math.sin(l), -Math.cos(l) * Math.sin(a)];
    const p: Vec = [0, 0, 0];
    const all = this.objects.length / FLOATS;
    const to = Math.min(all, this.counted + Math.ceil(all / 12));
    for (; this.counted < to; this.counted++) {
      const orbit = orbitAt(this.objects, this.counted, now, this.clock, this.today);
      if (!orbit || this.objects[this.counted * FLOATS + 11] > 1) continue;
      pointOn(orbit, orbit.e0, p);
      if (p[0] * top[0] + p[1] * top[1] + p[2] * top[2] > 1) this.tallied++;
    }
    if (to < all) return null;
    const found = this.tallied;
    this.counted = this.tallied = 0;
    return found;
  }
  private counted = 0;
  private tallied = 0;

  private tick = (time: number) => {
    this.raf = requestAnimationFrame(this.tick);
    const dt = Math.min(0.1, (time - this.last) / 1000 || 0.016);
    this.last = time;
    let moved = this.dirty || this.canvas.clientWidth !== this.w || this.canvas.clientHeight !== this.h;
    const was = this.scene.now;
    for (const key of Object.keys(this.target) as (keyof Scene)[]) {
      const gap = this.target[key] - this.scene[key];
      if (gap === 0) continue;
      moved = true;
      this.scene[key] = this.calm || Math.abs(gap) < 1e-4 * Math.max(1, Math.abs(this.target[key])) ? this.target[key] : this.scene[key] + gap * (1 - Math.exp(-dt * (PACE[key] ?? 2.2)));
    }
    // What is new stays bright for about half a second, however fast the years go by.
    const speed = Math.abs(this.scene.now - was) / dt;
    this.fresh += (Math.max(6, Math.min(700, speed * 0.55)) - this.fresh) * (1 - Math.exp(-dt * 4));
    for (const picture of this.pictures)
      if (picture.ready && picture.shown < 1) {
        picture.shown = this.calm ? 1 : Math.min(1, picture.shown + dt * 1.6);
        moved = true;
      }
    if (!this.calm && !this.still) {
      this.clock += dt * HURRY;
      moved = true;
    }
    if (moved) {
      this.dirty = false;
      // A machine that cannot keep up gets fewer pixels, not fewer frames.
      this.slow = this.slow * 0.96 + (dt > 0.034 ? 0.04 : 0);
      if (this.slow > 0.7 && this.scale > 0.75) {
        this.scale = Math.max(0.75, this.scale * 0.8);
        this.slow = 0;
      }
      this.draw();
    }
    this.onFrame?.(this.scene, dt);
  };

  private look(): void {
    const { lon, lat, high, tilt, head, lens } = this.scene;
    const [a, l, t, k] = [lon * RAD, lat * RAD, tilt * RAD, head * RAD];
    const top: Vec = [Math.cos(l) * Math.cos(a), Math.sin(l), -Math.cos(l) * Math.sin(a)];
    const east: Vec = [-Math.sin(a), 0, -Math.cos(a)];
    const north: Vec = [-Math.sin(l) * Math.cos(a), Math.cos(l), Math.sin(l) * Math.sin(a)];
    const way = top.map((_, i) => north[i] * Math.cos(k) + east[i] * Math.sin(k)) as Vec;
    this.eye = top.map((v) => v * (1 + Math.exp(high))) as Vec;
    this.front = top.map((v, i) => -v * Math.cos(t) + way[i] * Math.sin(t)) as Vec;
    this.up = top.map((v, i) => v * Math.sin(t) + way[i] * Math.cos(t)) as Vec;
    const [f, u] = [this.front, this.up];
    this.right = [f[1] * u[2] - f[2] * u[1], f[2] * u[0] - f[0] * u[2], f[0] * u[1] - f[1] * u[0]];
    this.lens = Math.tan((lens * RAD) / 2);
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

    gl.disable(gl.BLEND);
    let at = this.use("space", W, H);
    ["uDay", "uNight", "uGalaxy"].forEach((name, i) => {
      gl.activeTexture(gl.TEXTURE0 + i);
      gl.bindTexture(gl.TEXTURE_2D, this.pictures[i].texture);
      gl.uniform1i(at(name), i);
    });
    const sun = scene.sun * RAD;
    gl.uniform3f(at("uSun"), Math.cos(sun) * 0.96, 0.28, -Math.sin(sun) * 0.96);
    gl.uniform3f(at("uLoaded"), this.pictures[0].shown, this.pictures[1].shown, this.pictures[2].shown);
    gl.uniform1f(at("uTurned"), (this.clock * SPIN) % (Math.PI * 2));
    gl.uniform1f(at("uEarth"), scene.earth);
    gl.uniform1f(at("uHigh"), Math.exp(scene.high));
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);

    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    at = this.use("star", W, H);
    gl.uniform1f(at("uScale"), this.scale);
    // On the ground, dots and stars are easy to take for each other.
    gl.uniform1f(at("uShine"), Math.exp(scene.high) < 0.05 ? 0.45 : 1);
    gl.drawArrays(gl.POINTS, 0, this.stars);

    if (scene.tracks > 0.01 && this.tracks.length) {
      at = this.use("track", W, H);
      gl.uniform1f(at("uSteps"), STEPS);
      for (const { object, orbit: fixed, color, size, alpha } of this.tracks) {
        const orbit = fixed ?? this.orbitOf(object!);
        if (!orbit) continue;
        gl.uniform3f(at("uShape"), orbit.a, orbit.e, orbit.lean);
        gl.uniform2f(at("uTurn"), orbit.node, orbit.arg);
        gl.uniform1f(at("uHead"), orbit.e0);
        gl.uniform1f(at("uTail"), fixed ? 0 : 5);
        gl.uniform1f(at("uSize"), size * this.scale);
        gl.uniform1f(at("uAlpha"), alpha * scene.tracks);
        gl.uniform3f(at("uInk"), ...color);
        gl.drawArrays(gl.POINTS, 0, STEPS);
      }
    }

    at = this.use("dot", W, H);
    gl.uniform1f(at("uNow"), scene.now);
    gl.uniform1f(at("uClock"), this.clock);
    gl.uniform1f(at("uFresh"), this.fresh);
    gl.uniform1f(at("uToday"), this.today);
    gl.uniform1f(at("uDot"), scene.dot * this.scale);
    // A dot over the middle of the Earth is its real size; on the ground, one that is straight up.
    gl.uniform1f(at("uNear"), Math.max(0.12, Math.exp(scene.high)));
    gl.uniform1f(at("uGain"), scene.gain);
    gl.uniform1f(at("uHigh"), Math.exp(scene.high));
    gl.uniform1f(at("uRest"), scene.rest);
    gl.uniform3fv(at("uKind[0]"), KIND_COLORS.flat());
    gl.drawArrays(gl.POINTS, 0, this.objects.length / FLOATS);
    gl.bindVertexArray(null);
  }

  private use(name: Program, W: number, H: number) {
    const { gl, scene } = this;
    const { id, at } = this.programs[name];
    gl.useProgram(id);
    gl.bindVertexArray(this.vaos[name]);
    gl.uniform3f(at("uEye"), ...this.eye);
    gl.uniform3f(at("uRight"), ...this.right);
    gl.uniform3f(at("uUp"), ...this.up);
    gl.uniform3f(at("uFront"), ...this.front);
    gl.uniform2f(at("uShift"), scene.sx, scene.sy);
    gl.uniform2f(at("uScreen"), W, H);
    gl.uniform1f(at("uLens"), this.lens);
    return at;
  }

  private picture(url: string) {
    const { gl } = this;
    const made = { texture: gl.createTexture()!, shown: 0, ready: false };
    gl.bindTexture(gl.TEXTURE_2D, made.texture);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 1, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array([0, 0, 0, 255]));
    const image = new Image();
    image.src = url;
    // Without its picture the Earth is a plain blue.
    image.decode().then(
      () => {
        if (this.gone) return;
        gl.bindTexture(gl.TEXTURE_2D, made.texture);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, image);
        gl.generateMipmap(gl.TEXTURE_2D);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
        const sharp = gl.getExtension("EXT_texture_filter_anisotropic");
        if (sharp) gl.texParameterf(gl.TEXTURE_2D, sharp.TEXTURE_MAX_ANISOTROPY_EXT, 4);
        made.ready = true;
      },
      () => {},
    );
    return made;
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
  private point(program: Program, buffer: WebGLBuffer, stride: number, fields: [string, number][]): void {
    const { gl } = this;
    gl.bindVertexArray(this.vaos[program]);
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    let offset = 0;
    for (const [name, size] of fields) {
      const at = gl.getAttribLocation(this.programs[program].id, name);
      if (at >= 0) {
        gl.enableVertexAttribArray(at);
        gl.vertexAttribPointer(at, size, gl.FLOAT, false, stride, offset);
      }
      offset += size * 4;
    }
  }
}

/** Stars all around, a few of them bright: a direction and a light each. They are not real ones. */
function starfield(): Float32Array {
  const out = new Float32Array(2600 * 4);
  let seed = 11;
  const next = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  for (let i = 0; i < out.length; i += 4) {
    const y = next() * 2 - 1;
    const a = next() * Math.PI * 2;
    const r = Math.sqrt(1 - y * y);
    out.set([r * Math.cos(a), y, r * Math.sin(a), 0.3 + 0.7 * next() ** 7], i);
  }
  return out;
}
