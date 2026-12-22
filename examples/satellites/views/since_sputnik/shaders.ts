import { CLIMB, EARTH, FALL, GROUND, KM_PER_UNIT, OCTAVE, RING, SCATTER } from "./scale";

const f = (n: number) => (Number.isInteger(n) ? `${n}.0` : String(n));
const HEAD = `#version 300 es
precision highp float;
`;
const FADE = `
uniform vec3 uFade; // from, to (0..1 across or down the screen), and 1 for down
uniform vec2 uScreen;
float kept(vec2 px) {
  float at = mix(px.x / uScreen.x, 1.0 - px.y / uScreen.y, uFade.z);
  float t = clamp((at - uFade.x) / (uFade.y - uFade.x), 0.0, 1.0); // from may be the larger
  return t * t * (3.0 - 2.0 * t);
}
`;

/** Height through time, as data.ts works it out too: the same curve, or the labels would not sit on the lines. */
const CURVE = `
uniform float uNow, uEnd, uDepth;
in vec2 aLife; // start, end (0: none)
in vec3 aRise; // where it broke off, its first height, its latest
in vec4 aKind; // kind, fate, lean, random
in float aPick;
float heightAt(float t) {
  float age = t - aLife.x;
  float span = max((aLife.y > 0.0 ? aLife.y : uEnd) - aLife.x, 1e-5);
  float y = mix(aRise.x, aRise.y, smoothstep(0.0, ${f(SCATTER)}, age));
  if (aKind.y == 1.0) return mix(${f(GROUND)}, y, pow(max(1.0 - age / span, 0.0), ${f(FALL)}));
  if (aKind.y == 3.0) return mix(aRise.y, aRise.z, clamp(age / span, 0.0, 1.0));
  return mix(y, aRise.z, aKind.x == 0.0 ? smoothstep(0.0, ${f(CLIMB)}, age) : clamp(age / span, 0.0, 1.0));
}
vec4 ink(float kind) { return kind == 0.0 ? vec4(1, 0, 0, 0) : kind == 3.0 ? vec4(0, 0, 1, 0) : vec4(0, 1, 0, 0); }
`;

/** One object: a ribbon along its height through time. */
export const TRAIL_VS = `${HEAD}
uniform mat4 uView;
uniform vec2 uShift, uScreen;
uniform float uWidth, uInk, uRest, uSteps;
${CURVE}
out float vAcross;
out vec4 vInk;
vec4 place(float s, float from, float to) {
  // Steps crowd at both ends, where the climbing and the falling is.
  s = s < 0.5 ? 4.0 * s * s * s : 1.0 - 4.0 * pow(1.0 - s, 3.0);
  float t = mix(from, to, s);
  return uView * vec4(t, heightAt(t), aKind.z * uDepth, 1.0);
}
void main() {
  gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
  float strength = mix(uRest, uInk, aPick);
  float to = min(aLife.y > 0.0 ? aLife.y : uEnd, uNow);
  if (to <= aLife.x || strength < 0.002) return;
  float step = float(gl_VertexID / 2) / uSteps;
  float p0 = aKind.y == 3.0 ? mix(aRise.y, aRise.z, step) : 0.0;
  vec4 p = place(step, aLife.x, to);
  float ahead = step < 1.0 ? 0.02 : -0.02;
  vec4 q = place(step + ahead, aLife.x, to);
  if (p.w < 0.05) return;
  vec2 along = (q.xy / max(q.w, 0.05) - p.xy / p.w) * uScreen * sign(ahead);
  float len = length(along);
  along = len > 1e-4 ? along / len : vec2(1.0, 0.0);
  float half_ = uWidth * 0.5 + 0.75;
  vAcross = float(gl_VertexID % 2) * 2.0 - 1.0;
  p.xy += uShift * p.w + vec2(-along.y, along.x) * vAcross * half_ / (uScreen * 0.5) * p.w;
  vAcross *= half_;
  // What left for good fades out on the way.
  vInk = ink(aKind.x) * strength * (1.0 - smoothstep(4.2, 5.2, p0));
  gl_Position = p;
}`;
export const TRAIL_FS = `${HEAD}
uniform float uWidth, uUnit;
in float vAcross;
in vec4 vInk;
out vec4 color;
void main() { color = vInk * clamp(uWidth * 0.5 + 0.5 - abs(vAcross), 0.0, 1.0) * uUnit; }`;

/** Where each object in orbit is now: at the end of its line, or around the Earth at its real height. */
export const DOT_VS = `${HEAD}
uniform mat4 uView;
uniform vec2 uShift;
uniform float uRing, uTime, uDot, uDotInk, uRest;
${CURVE}
flat out vec4 vInk;
out float vSize;
void main() {
  gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
  gl_PointSize = 0.0;
  if (aKind.y > 1.0 || aLife.x > uNow || (aLife.y > 0.0 && aLife.y <= uNow)) return;
  float y = heightAt(uNow);
  float a = 6378.0 + 100.0 * exp2(y / ${f(OCTAVE)});
  // Kepler: 84.5 minutes at the ground, 24 hours in the belt. Five minutes pass each second.
  float turn = uTime * 5.0 / (84.5 * pow(a / 6378.0, 1.5));
  float angle = 6.28318 * fract(aKind.w * 61.7 + turn);
  float t = clamp(uRing * 1.5 - aKind.w * 0.5, 0.0, 1.0);
  t = t * t * (3.0 - 2.0 * t);
  vec3 at = mix(vec3(uNow, y, aKind.z * uDepth), vec3(vec2(${f(RING[0])}, ${f(RING[1])}) + a / ${f(KM_PER_UNIT)} * vec2(cos(angle), sin(angle)), 0.0), t);
  vec4 p = uView * vec4(at, 1.0);
  p.xy += uShift * p.w;
  gl_Position = p;
  vSize = uDot * mix(1.0, 1.25, t);
  gl_PointSize = vSize + 1.0;
  vInk = ink(aKind.x) * uDotInk * mix(uRest > 0.0 ? 1.0 : 0.0, 1.0, max(aPick, t));
}`;
export const DOT_FS = `${HEAD}
uniform float uUnit;
flat in vec4 vInk;
in float vSize;
out vec4 color;
void main() {
  float d = length(gl_PointCoord - 0.5) * (vSize + 1.0);
  color = vInk * clamp(vSize * 0.5 + 0.5 - d, 0.0, 1.0) * uUnit;
}`;

/** The paper: the air along the bottom, a hairline for every decade and height, or the Earth in the middle of its rings. */
export const PAPER_VS = `${HEAD}
uniform mat4 uView;
uniform vec2 uShift;
in vec2 aCorner;
out vec2 vAt;
void main() {
  vAt = vec2(aCorner.x > 0.0 ? 40.0 : -60.0, aCorner.y > 0.0 ? 12.0 : -14.0);
  vec4 p = uView * vec4(vAt, 0.0, 1.0);
  p.xy += uShift * p.w;
  gl_Position = p;
}`;
export const PAPER_FS = `${HEAD}
uniform vec3 uPaper;
uniform float uGrid, uRing, uEnd;
uniform float uHeights[9];
${FADE}
in vec2 vAt;
out vec4 color;
float hair(float d, float px) { return 1.0 - smoothstep(px * 0.5, px * 1.5, abs(d)); }
void main() {
  vec3 c = uPaper;
  vec2 px = fwidth(vAt);
  float lines = hair(vAt.x - floor(vAt.x + 0.5), px.x) * step(vAt.x, uEnd + 0.4) * step(0.4, vAt.x);
  for (int i = 0; i < 9; i++) lines = max(lines, hair(vAt.y - uHeights[i], px.y));
  float flat_ = (1.0 - uRing);
  c = mix(c, vec3(0.07, 0.1, 0.3), lines * 0.1 * uGrid * flat_ * step(0.0, vAt.y) * (1.0 - smoothstep(0.02, 0.12, max(px.x, px.y))));
  // The air thins out quickly above the hundred kilometers where space begins.
  vec3 air = mix(vec3(0.10, 0.33, 0.93), vec3(0.24, 0.56, 1.0), smoothstep(-0.7, 0.0, vAt.y));
  float thin = vAt.y < 0.0 ? 1.0 : 0.62 * exp(-vAt.y * 9.0);
  c = mix(c, air, thin * flat_);
  float r = length(vAt - vec2(${f(RING[0])}, ${f(RING[1])}));
  float e = fwidth(r);
  float disc = 1.0 - smoothstep(${f(EARTH)} - e, ${f(EARTH)} + e, r);
  c = mix(c, mix(vec3(0.10, 0.33, 0.93), vec3(0.24, 0.56, 1.0), smoothstep(0.0, ${f(EARTH)}, r)), disc * uRing);
  color = vec4(mix(uPaper, c, kept(gl_FragCoord.xy)), 1.0);
}`;

/** The plate printed on the paper: where the lines crowd, the ink deepens, and keeps the color of what there is most of. */
export const PRINT_VS = `${HEAD}
in vec2 aCorner;
void main() { gl_Position = vec4(aCorner, 0.0, 1.0); }`;
export const PRINT_FS = `${HEAD}
uniform sampler2D uInks;
uniform float uUnit;
${FADE}
out vec4 color;
void main() {
  vec3 d = texelFetch(uInks, ivec2(gl_FragCoord.xy), 0).rgb / uUnit;
  float all = d.r + d.g + d.b;
  if (all <= 0.0) discard;
  vec3 w = pow(d, vec3(1.5)) + 1e-9;
  vec3 c = (w.r * vec3(0.08, 0.16, 0.78) + w.g * vec3(0.43, 0.48, 0.57) + w.b * vec3(0.95, 0.27, 0.10)) / (w.r + w.g + w.b);
  float a = 1.0 - pow(1.0 + all * 1.4, -0.75);
  c *= mix(1.0, 0.42, smoothstep(0.80, 1.0, a));
  a *= kept(gl_FragCoord.xy);
  color = vec4(c * a, a);
}`;

/** A line with a name: a capsule of constant width on screen, so its stretches join round. */
export const LINE_VS = `${HEAD}
uniform mat4 uView;
uniform vec2 uShift, uScreen;
uniform float uNow, uWidth;
in vec2 aCorner;
in vec4 aEnds;
in vec3 aColor;
out vec2 vPx;
flat out vec2 vA;
flat out vec2 vB;
flat out vec3 vColor;
void main() {
  gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
  vec4 e = aEnds;
  if (e.x > uNow) return;
  if (e.z > uNow) e.zw = mix(e.xy, e.zw, (uNow - e.x) / max(e.z - e.x, 1e-6));
  vec4 a = uView * vec4(e.xy, 0.0, 1.0), b = uView * vec4(e.zw, 0.0, 1.0);
  if (a.w < 0.05 || b.w < 0.05) return;
  vA = (a.xy / a.w + uShift) * uScreen * 0.5;
  vB = (b.xy / b.w + uShift) * uScreen * 0.5;
  vec2 along = vB - vA;
  float len = length(along);
  along = len > 1e-4 ? along / len : vec2(1.0, 0.0);
  float r = uWidth * 0.5 + 1.0;
  vPx = mix(vA - along * r, vB + along * r, aCorner.x) + vec2(-along.y, along.x) * r * (aCorner.y * 2.0 - 1.0);
  vColor = aColor;
  gl_Position = vec4(vPx / (uScreen * 0.5), 0.0, 1.0);
}`;
export const LINE_FS = `${HEAD}
uniform float uWidth, uAlpha;
in vec2 vPx;
flat in vec2 vA;
flat in vec2 vB;
flat in vec3 vColor;
out vec4 color;
void main() {
  vec2 ab = vB - vA, ap = vPx - vA;
  float h = clamp(dot(ap, ab) / max(dot(ab, ab), 1e-6), 0.0, 1.0);
  float a = (1.0 - smoothstep(-0.7, 0.7, length(ap - ab * h) - uWidth * 0.5)) * uAlpha;
  if (a <= 0.0) discard;
  color = vec4(vColor * a, a);
}`;
