const HEAD = `#version 300 es
precision highp float;
`;

/** The field: a stripe of mown grass per decade, and the markings, all worked out per pixel. */
export const FIELD_VS = `${HEAD}
uniform mat4 uView;
uniform vec2 uShift;
in vec2 aCorner;
out vec2 vAt;
void main() {
  vAt = aCorner * vec2(60.0, 45.0) + vec2(7.75, 0.0);
  vec4 p = uView * vec4(vAt, 0.0, 1.0);
  p.xy += uShift * p.w;
  gl_Position = p;
}`;
export const FIELD_FS = `${HEAD}
uniform vec4 uField; // x0, y0, x1, y1
uniform float uChalk;
uniform float uGrid;
uniform vec3 uBack;
uniform vec3 uEye;
in vec2 vAt;
out vec4 color;
float hash(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
float noise(vec2 p) {
  vec2 i = floor(p), f = fract(p);
  f = f * f * (3.0 - 2.0 * f);
  return mix(mix(hash(i), hash(i + vec2(1, 0)), f.x), mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), f.x), f.y);
}
float box(vec2 p, vec2 lo, vec2 hi) {
  vec2 c = (lo + hi) * 0.5, h = (hi - lo) * 0.5, d = abs(p - c) - h;
  return length(max(d, 0.0)) + min(max(d.x, d.y), 0.0);
}
void main() {
  vec2 lo = uField.xy, hi = uField.zw;
  float inside = box(vAt, lo, hi);
  // Bands lean the grass one way and then the other; the edge between them is soft.
  float w = fwidth(vAt.x) + 0.012;
  float phase = fract(vAt.x * 0.5) * 2.0;
  float band = smoothstep(0.0, w, phase) * (1.0 - smoothstep(1.0 - w * 0.5, 1.0 + w * 0.5, phase)) + smoothstep(2.0 - w, 2.0, phase);
  vec3 grass = mix(vec3(0.085, 0.365, 0.195), vec3(0.115, 0.435, 0.235), band);
  float px = max(fwidth(vAt.x), fwidth(vAt.y));
  // Blades show from close by and melt into the color from far away.
  float blades = noise(vAt * vec2(150.0, 42.0)) - 0.5;
  grass *= 1.0 + blades * 0.16 * (1.0 - smoothstep(0.004, 0.02, px));
  grass *= 1.0 + (noise(vAt * 2.3) - 0.5) * 0.09 + (noise(vAt * 0.6 + 9.0) - 0.5) * 0.08;
  grass = mix(grass, vec3(0.062, 0.262, 0.145), smoothstep(-0.01, 0.35, inside));

  // Markings, at a real field's proportions: 68 meters across.
  float m = (hi.y - lo.y) / 68.0;
  vec2 mid = (lo + hi) * 0.5;
  vec2 q = vec2(mid.x - abs(vAt.x - mid.x) - lo.x, abs(vAt.y - mid.y)); // folded into one quarter
  float d = abs(inside);
  d = min(d, max(abs(vAt.x - mid.x), inside));
  d = min(d, abs(length(vAt - mid) - 9.15 * m));
  d = min(d, abs(box(q, vec2(-0.01, -1.0), vec2(16.5 * m, 20.16 * m))));
  d = min(d, abs(box(q, vec2(-0.01, -1.0), vec2(5.5 * m, 9.16 * m))));
  d = min(d, max(abs(length(q - vec2(11.0 * m, 0.0)) - 9.15 * m), 16.5 * m - q.x));
  float line = 1.0 - smoothstep(0.012, 0.012 + px * 1.3, d);
  line *= 0.82 + 0.18 * noise(vAt * 70.0);
  grass = mix(grass, vec3(0.95, 0.97, 0.92), line * uChalk);

  float away = distance(uEye.xy, vAt);
  grass = mix(grass, uBack, smoothstep(13.0, 30.0, away) + smoothstep(0.4, 5.0, inside) * 0.75);
  color = vec4(grass * (1.0 - 0.3 * uGrid), 1.0);
}`;

/** A match is two dots, one where each team stood after it. They drop in as time passes, and can fly to their score. */
export const DOT_VS = `${HEAD}
uniform mat4 uView;
uniform vec2 uShift;
uniform float uNow, uGrid, uEra, uPixels, uDots, uDrop;
in vec2 aAt;
in vec2 aScore;
in vec2 aSeed; // side, random
out float vAlpha;
out float vLit;
void main() {
  float age = uNow - aAt.x;
  if (age < 0.0) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); gl_PointSize = 0.0; return; }
  float fall = 1.0 - clamp(age / max(uDrop, 1e-5), 0.0, 1.0);
  float t = clamp(uGrid * 1.6 - aSeed.y * 0.6, 0.0, 1.0);
  t = t * t * (3.0 - 2.0 * t);
  vec3 at = vec3(mix(aAt, aScore, t), 0.01 + fall * fall * uDrop * 7.0 + sin(t * 3.14159) * (0.5 + aSeed.y));
  vec4 p = uView * vec4(at, 1.0);
  p.xy += uShift * p.w;
  gl_Position = p;
  vLit = step(aAt.x, uEra + 1.0) * step(uEra, aAt.x) * t;
  float size = mix(0.024, 0.0135 + vLit * 0.006, t) * uPixels / p.w;
  float shown = max(size, 1.5) * (1.0 + fall * 1.6);
  gl_PointSize = shown + 1.0;
  // A dot smaller than it can be drawn is drawn fainter instead.
  vAlpha = mix(uDots * mix(0.5, 1.0, smoothstep(1.5, 6.0, size)) + fall * 0.6, mix(0.34, 1.0, vLit) * (1.0 - aSeed.x), t);
}`;
export const DOT_FS = `${HEAD}
in float vAlpha;
in float vLit;
out vec4 color;
void main() {
  float d = length(gl_PointCoord - 0.5) * 2.0;
  float a = (1.0 - smoothstep(0.65, 1.0, d)) * min(vAlpha, 1.0);
  color = vec4(mix(vec3(0.96, 0.98, 0.93), vec3(1.0, 0.86, 0.1), vLit) * a, a);
}`;

/** One stretch of a team's line: a capsule of constant width on screen, so the stretches join round. */
export const LINE_VS = `${HEAD}
uniform mat4 uView;
uniform vec2 uShift, uScreen;
uniform float uNow, uWidth, uTrim;
in vec2 aCorner;
in vec4 aEnds;
in vec3 aShirt;
in vec3 aEdge;
out vec2 vPx;
flat out vec2 vA;
flat out vec2 vB;
flat out vec3 vColor;
void main() {
  vec4 e = aEnds;
  if (e.x > uNow) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
  if (e.z > uNow) e.zw = mix(e.xy, e.zw, (uNow - e.x) / max(e.z - e.x, 1e-6));
  vec4 a = uView * vec4(e.xy, 0.03, 1.0), b = uView * vec4(e.zw, 0.03, 1.0);
  if (a.w < 0.05 || b.w < 0.05) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
  vA = (a.xy / a.w + uShift) * uScreen * 0.5;
  vB = (b.xy / b.w + uShift) * uScreen * 0.5;
  vec2 along = vB - vA;
  float len = length(along);
  along = len > 1e-4 ? along / len : vec2(1.0, 0.0);
  float r = uWidth * 0.5 + 1.0;
  vPx = mix(vA - along * r, vB + along * r, aCorner.x) + vec2(-along.y, along.x) * r * (aCorner.y * 2.0 - 1.0);
  vColor = mix(aShirt, aEdge, uTrim);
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
  float d = length(ap - ab * h) - uWidth * 0.5;
  float a = (1.0 - smoothstep(-0.7, 0.7, d)) * uAlpha;
  if (a <= 0.0) discard;
  color = vec4(vColor * a, a);
}`;

/** A match as a ball kicked from the opponent's height to the team's own. */
export const ARC_VS = `${HEAD}
uniform mat4 uView;
uniform vec2 uShift;
uniform float uNow, uDrop;
in float aStep;
in vec4 aArc; // x, from, to, height
in vec4 aTint;
out vec4 vTint;
void main() {
  if (aArc.x > uNow) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
  float grown = clamp((uNow - aArc.x) / max(uDrop, 1e-5), 0.0, 1.0);
  float s = aStep * grown;
  vec4 p = uView * vec4(aArc.x, mix(aArc.y, aArc.z, s), 0.03 + aArc.w * 4.0 * s * (1.0 - s), 1.0);
  p.xy += uShift * p.w;
  gl_Position = p;
  vTint = aTint * (0.45 + 0.55 * aStep);
}`;
export const ARC_FS = `${HEAD}
uniform float uAlpha;
in vec4 vTint;
out vec4 color;
void main() { color = vec4(vTint.rgb * vTint.a, vTint.a) * uAlpha; }`;
