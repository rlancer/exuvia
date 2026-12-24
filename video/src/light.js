/**
 * Draws the film's dots: light on night, with a glow around what is bright.
 * main.js says where each dot is and what colour it has, every frame; this only
 * draws them. The scene is drawn in high range, blurred twice at a small size
 * for the glow, and brought down to the screen in one last pass that also paints
 * the ground, the planet's disc and a little noise, so the dark never bands.
 */
const POINT_VS = `#version 300 es
layout(location=0) in vec3 aAt;     // x, y in pixels from the middle, and the size
layout(location=1) in vec3 aTone;
uniform vec2 uHalf;
uniform float uScale;
out vec3 vTone;
void main() {
  gl_Position = vec4(aAt.xy / uHalf, 0.0, 1.0);
  float size = aAt.z * uScale;
  gl_PointSize = max(size, 1.0) + 1.0;
  float thin = min(1.0, size);
  vTone = aTone * thin * thin;     // a dot under a pixel wide is dimmer, not smaller
}`;
const POINT_FS = `#version 300 es
precision mediump float;
in vec3 vTone;
out vec4 color;
void main() {
  float r = length(gl_PointCoord - 0.5) * 2.0;
  color = vec4(vTone * (1.0 - smoothstep(0.5, 1.0, r)), 1.0);
}`;
const FULL_VS = `#version 300 es
out vec2 uv;
void main() { uv = vec2(gl_VertexID & 1, gl_VertexID >> 1) * 2.0; gl_Position = vec4(uv * 2.0 - 1.0, 0.0, 1.0); }`;
const DOWN_FS = `#version 300 es
precision highp float;
in vec2 uv; uniform sampler2D uFrom; uniform vec2 uPixel; out vec4 color;
void main() {
  vec3 c = vec3(0.0);
  for (int y = -1; y <= 1; y += 2) for (int x = -1; x <= 1; x += 2) c += texture(uFrom, uv + vec2(x, y) * uPixel).rgb;
  color = vec4(min(c * 0.25, vec3(6.0)), 1.0);
}`;
const BLUR_FS = `#version 300 es
precision highp float;
in vec2 uv; uniform sampler2D uFrom; uniform vec2 uStep; out vec4 color;
void main() {
  vec3 c = texture(uFrom, uv).rgb * 0.1964826;
  c += (texture(uFrom, uv + uStep * 1.4117647).rgb + texture(uFrom, uv - uStep * 1.4117647).rgb) * 0.2969069;
  c += (texture(uFrom, uv + uStep * 3.2941176).rgb + texture(uFrom, uv - uStep * 3.2941176).rgb) * 0.0944704;
  c += (texture(uFrom, uv + uStep * 5.1764706).rgb + texture(uFrom, uv - uStep * 5.1764706).rgb) * 0.0103814;
  color = vec4(c, 1.0);
}`;
const LAST_FS = `#version 300 es
precision highp float;
in vec2 uv;
uniform sampler2D uScene, uNear, uFar;
uniform vec2 uHalf;
uniform vec4 uGlobe;     // x, y, radius, how much of it is there
uniform vec3 uGlow;      // the planet's light
uniform vec3 uGround;    // the light behind everything
uniform vec2 uGroundAt;
uniform float uTime, uDim;
out vec4 color;
float dice(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }
void main() {
  vec2 p = (uv * 2.0 - 1.0) * uHalf;
  vec3 night = vec3(0.0196, 0.0275, 0.051);
  float far = length((p - uGroundAt) / vec2(1250.0, 820.0));
  vec3 c = night * 0.75 + uGround * exp(-far * far * 1.6);
  if (uGlobe.w > 0.001) {
    float miss = length(p - uGlobe.xy) / uGlobe.z;
    float disc = (1.0 - smoothstep(1.0 - 1.5 / uGlobe.z, 1.0 + 1.5 / uGlobe.z, miss)) * uGlobe.w;
    float edge = 1.0 - sqrt(max(0.0, 1.0 - miss * miss));
    vec3 body = vec3(0.012, 0.018, 0.034) + uGlow * (0.04 + 0.5 * pow(edge, 2.6));
    float air = 0.42 * exp(-(max(miss, 1.0) - 1.0) * 14.0) + 0.13 * exp(-(max(miss, 1.0) - 1.0) * 3.2);
    c = mix(c + uGlow * air * uGlobe.w, body, disc);
  }
  vec3 light = texture(uScene, uv).rgb + texture(uNear, uv).rgb * 0.75 + texture(uFar, uv).rgb * 0.7;
  c += 1.0 - exp(-light * 1.15);
  float corner = dot(uv - 0.5, uv - 0.5);
  c *= (1.0 - corner * 0.55) * uDim;
  c += (dice(gl_FragCoord.xy + fract(uTime) * 61.0) - 0.5) / 160.0;
  color = vec4(c, 1.0);
}`;

function program(gl, vs, fs) {
  const it = gl.createProgram();
  for (const [type, source] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]]) {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(shader));
    gl.attachShader(it, shader);
  }
  gl.linkProgram(it);
  const at = {};
  for (let i = 0; i < gl.getProgramParameter(it, gl.ACTIVE_UNIFORMS); i++) {
    const { name } = gl.getActiveUniform(it, i);
    at[name] = gl.getUniformLocation(it, name);
  }
  return { it, at };
}

export class Light {
  /** `size` is the picture's, in the film's pixels: the overview's unless a film has its own. */
  constructor(canvas, count, scale, size = [1920, 1080]) {
    const [w, h] = size.map((side) => side * scale);
    [canvas.width, canvas.height] = [w, h];
    const gl = canvas.getContext("webgl2", { antialias: false, depth: false, alpha: false, preserveDrawingBuffer: true });
    if (!gl || !gl.getExtension("EXT_color_buffer_float")) throw new Error("the film needs WebGL 2 with float targets");
    gl.getExtension("OES_texture_float_linear");
    Object.assign(this, { gl, w, h, scale, count, half: size.map((side) => side / 2) });
    this.points = program(gl, POINT_VS, POINT_FS);
    this.down = program(gl, FULL_VS, DOWN_FS);
    this.blur = program(gl, FULL_VS, BLUR_FS);
    this.last = program(gl, FULL_VS, LAST_FS);
    this.data = new Float32Array(count * 6);
    this.vao = gl.createVertexArray();
    gl.bindVertexArray(this.vao);
    this.buffer = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, this.buffer);
    gl.bufferData(gl.ARRAY_BUFFER, this.data.byteLength, gl.DYNAMIC_DRAW);
    for (const k of [0, 1]) {
      gl.enableVertexAttribArray(k);
      gl.vertexAttribPointer(k, 3, gl.FLOAT, false, 24, k * 12);
    }
    this.empty = gl.createVertexArray();
    const target = (tw, th) => {
      const texture = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, texture);
      gl.texStorage2D(gl.TEXTURE_2D, 1, gl.RGBA16F, tw, th);
      for (const f of [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER]) gl.texParameteri(gl.TEXTURE_2D, f, gl.LINEAR);
      for (const f of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T]) gl.texParameteri(gl.TEXTURE_2D, f, gl.CLAMP_TO_EDGE);
      const frame = gl.createFramebuffer();
      gl.bindFramebuffer(gl.FRAMEBUFFER, frame);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, texture, 0);
      return { texture, frame, w: tw, h: th };
    };
    this.scene = target(w, h);
    // The glow is as wide in the picture at any scale.
    const soft = (share) => target(...size.map((side) => Math.round(side / share)));
    this.near = [soft(4), soft(4)];
    this.far = [soft(12), soft(12)];
  }

  pass({ it, at }, to, from, set) {
    const { gl } = this;
    gl.bindFramebuffer(gl.FRAMEBUFFER, to?.frame ?? null);
    gl.viewport(0, 0, to?.w ?? this.w, to?.h ?? this.h);
    gl.useProgram(it);
    from.forEach(([name, texture], unit) => {
      gl.activeTexture(gl.TEXTURE0 + unit);
      gl.bindTexture(gl.TEXTURE_2D, texture.texture);
      gl.uniform1i(at[name], unit);
    });
    set?.(at);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }

  draw({ globe, glow, ground, groundAt, time, dim }) {
    const { gl } = this;
    gl.bindBuffer(gl.ARRAY_BUFFER, this.buffer);
    gl.bufferSubData(gl.ARRAY_BUFFER, 0, this.data);
    gl.bindFramebuffer(gl.FRAMEBUFFER, this.scene.frame);
    gl.viewport(0, 0, this.w, this.h);
    gl.clearColor(0, 0, 0, 1);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE);
    gl.useProgram(this.points.it);
    gl.uniform2f(this.points.at.uHalf, ...this.half);
    gl.uniform1f(this.points.at.uScale, this.scale);
    gl.bindVertexArray(this.vao);
    gl.drawArrays(gl.POINTS, 0, this.count);
    gl.disable(gl.BLEND);
    gl.bindVertexArray(this.empty);
    const smear = ([a, b], from) => {
      this.pass(this.down, a, [["uFrom", from]], (at) => gl.uniform2f(at.uPixel, 0.25 / a.w, 0.25 / a.h));
      for (let i = 0; i < 2; i++) {
        this.pass(this.blur, b, [["uFrom", a]], (at) => gl.uniform2f(at.uStep, 1 / a.w, 0));
        this.pass(this.blur, a, [["uFrom", b]], (at) => gl.uniform2f(at.uStep, 0, 1 / a.h));
      }
    };
    smear(this.near, this.scene);
    smear(this.far, this.near[0]);
    this.pass(this.last, null, [["uScene", this.scene], ["uNear", this.near[0]], ["uFar", this.far[0]]], (at) => {
      gl.uniform2f(at.uHalf, ...this.half);
      gl.uniform4f(at.uGlobe, ...globe);
      gl.uniform3f(at.uGlow, ...glow);
      gl.uniform3f(at.uGround, ...ground);
      gl.uniform2f(at.uGroundAt, ...groundAt);
      gl.uniform1f(at.uTime, time);
      gl.uniform1f(at.uDim, dim);
    });
  }
}
