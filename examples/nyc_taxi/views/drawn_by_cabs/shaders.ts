/** What every shader shares: the camera, and whether it is day or night at a point of the screen. */
const COMMON = `#version 300 es
precision highp float;
uniform vec3 uEye, uRight, uUp, uFront;
uniform vec2 uShift, uScreen;
uniform float uLens;
uniform vec3 uSweep; // dark before, dark after, and how far the change has come in from the east
const vec3 PAPER = vec3(0.984, 0.733, 0.024);
const vec3 INK = vec3(0.075, 0.063, 0.047);
const vec3 NIGHT = vec3(0.043, 0.039, 0.035);
const vec3 LAMP = vec3(1.0, 0.77, 0.16);
const vec3 SCREEN = vec3(0.56, 0.75, 1.0);
vec4 place(vec3 p) {
  vec3 d = p - uEye;
  float away = dot(d, uFront);
  vec2 at = vec2(dot(d, uRight) * uScreen.y / uScreen.x, dot(d, uUp)) / uLens;
  return vec4(at + uShift * away, away * 1.0005 - 100.05, away);
}
float swept(vec2 ndc) {
  float edge = 1.45 - uSweep.z * 2.9;
  return smoothstep(edge - 0.3, edge + 0.3, ndc.x + ndc.y * 0.12);
}
float darkAt(vec2 ndc) { return mix(uSweep.x, uSweep.y, swept(ndc)); }
`;

export const GROUND_VS = `${COMMON}
in vec2 aCorner;
out vec2 vNdc;
void main() { vNdc = aCorner; gl_Position = vec4(aCorner, 0.9999, 1.0); }`;

/** The print: ink on yellow paper by day, street lights by night. */
export const GROUND_FS = `${COMMON}
in vec2 vNdc;
out vec4 color;
uniform sampler2D uCity, uCore;
uniform vec4 uCityBox, uCoreBox; // west, north, width, height
uniform float uPrint, uLoaded, uHeavy;
float ink(vec2 g) {
  vec2 a = vec2(g.x - uCityBox.x, uCityBox.y - g.y) / uCityBox.zw;
  vec2 b = vec2(g.x - uCoreBox.x, uCoreBox.y - g.y) / uCoreBox.zw;
  float city = texture(uCity, a).r;
  float core = texture(uCore, b).r;
  vec2 e = smoothstep(vec2(0.0), vec2(0.04), b) * smoothstep(vec2(0.0), vec2(0.04), 1.0 - b);
  vec2 o = smoothstep(vec2(0.0), vec2(0.02), a) * smoothstep(vec2(0.0), vec2(0.02), 1.0 - a);
  return mix(city * o.x * o.y, core, e.x * e.y * uLoaded);
}
void main() {
  vec2 at = vNdc - uShift;
  vec3 dir = uFront + uRight * at.x * uLens * uScreen.x / uScreen.y + uUp * at.y * uLens;
  float down = max(1e-4, -dir.z);
  vec2 g = uEye.xy + dir.xy * (uEye.z / down);
  float far = smoothstep(0.02, 0.22, -dir.z / length(dir));
  float m = ink(g) * far;
  float turn = swept(vNdc);
  float dark = mix(uSweep.x, uSweep.y, turn);
  float a = smoothstep(0.03, 0.92 / uHeavy, m);
  vec3 day = mix(PAPER, INK, pow(a, 0.72) * uPrint * 0.97);
  // A dim print is one with lower lights, not a gray one.
  a = smoothstep(0.03, 0.66 / uHeavy, m) * mix(0.42, 1.0, uPrint);
  vec3 low = mix(NIGHT, vec3(0.50, 0.24, 0.02), smoothstep(0.0, 0.45, a));
  vec3 night = mix(low, mix(LAMP, vec3(1.0, 0.93, 0.74), smoothstep(0.75, 1.0, a)), smoothstep(0.4, 0.95, a));
  night = mix(NIGHT, night, smoothstep(0.0, 0.4, uPrint));
  vec3 c = mix(day, night, dark);
  // Along the edge of the night the sun is low.
  float dusk = turn * (1.0 - turn) * 4.0 * abs(uSweep.x - uSweep.y);
  c = mix(c, vec3(0.93, 0.27, 0.07), dusk * 0.72 * (1.0 - a * 0.6));
  color = vec4(c, 1.0);
}`;

/** A ride: the last stretch of its way, thin at the tail. One instance is one straight piece. */
export const RIDE_VS = `${COMMON}
in vec2 aCorner;   // 0 or 1 along, -1 or 1 across
in vec4 aPiece;
in vec3 aLight;    // how bright at each end, and what kind of car
uniform float uWidth;
out float vAcross, vLight, vKind;
void main() {
  vec4 a = place(vec3(aPiece.xy, 0.0)), b = place(vec3(aPiece.zw, 0.0));
  vec2 way = (b.xy / b.w - a.xy / a.w) * uScreen;
  float run = length(way);
  way = run > 1e-3 ? way / run : vec2(1.0, 0.0);
  vec4 p = mix(a, b, aCorner.x);
  vec2 push = vec2(-way.y, way.x) * aCorner.y * uWidth + way * (aCorner.x * 2.0 - 1.0) * uWidth * 0.5;
  p.xy += push / uScreen * p.w * 2.0;
  vAcross = aCorner.y;
  vLight = mix(aLight.x, aLight.y, aCorner.x);
  vKind = aLight.z;
  gl_Position = a.w < 10.0 || b.w < 10.0 ? vec4(2.0) : p;
}`;
const LIT = `
vec4 lit(float kind, float a, vec2 ndc) {
  float dark = darkAt(ndc);
  vec3 c = mix(mix(INK, vec3(1.0), kind), mix(LAMP, SCREEN, kind), dark);
  return vec4(c * a, a * mix(1.0, 0.35, dark));
}`;
export const RIDE_FS = `${COMMON}${LIT}
in float vAcross, vLight, vKind;
out vec4 color;
uniform float uDim;
void main() {
  color = lit(vKind, uDim * vLight * smoothstep(1.0, 0.35, abs(vAcross)), gl_FragCoord.xy / uScreen * 2.0 - 1.0);
}`;

/** The front of a ride, or a spot. */
export const DOT_VS = `${COMMON}
in vec4 aDot;      // where, how bright, what kind
uniform float uSize;
out float vLight, vKind;
void main() {
  gl_Position = place(vec3(aDot.xy, 0.0));
  gl_PointSize = uSize;
  vLight = aDot.z;
  vKind = aDot.w;
}`;
export const DOT_FS = `${COMMON}${LIT}
in float vLight, vKind;
out vec4 color;
void main() {
  float r = length(gl_PointCoord - 0.5) * 2.0;
  color = lit(vKind, vLight * smoothstep(1.0, 0.55, r), gl_FragCoord.xy / uScreen * 2.0 - 1.0);
}`;

/** Towers as tall as the rides that began under them. */
export const TOWER_VS = `${COMMON}
in vec3 aCube;
in vec3 aFace;
in vec2 aAt;
in float aTall;
uniform float uSquare, uRise;
uniform vec2 uGrid; // the sine and cosine of the streets
out vec3 vFace;
out float vUp, vTall;
void main() {
  vec2 q = (aAt + 0.5 + (aCube.xy - 0.5) * 0.8) * uSquare;
  float tall = aTall * uRise;
  vec3 p = vec3(q.x * uGrid.y + q.y * uGrid.x, q.y * uGrid.y - q.x * uGrid.x, aCube.z * tall);
  vFace = aFace;
  vUp = aCube.z;
  vTall = tall;
  gl_Position = tall < 40.0 ? vec4(2.0) : place(p);
}`;
export const TOWER_FS = `${COMMON}
in vec3 vFace;
in float vUp, vTall;
out vec4 color;
uniform float uSolid;
void main() {
  float dark = darkAt(gl_FragCoord.xy / uScreen * 2.0 - 1.0);
  float side = vFace.x < -0.5 ? 0.30 : vFace.x > 0.5 ? 0.0 : vFace.y < -0.5 ? 0.12 : 0.05;
  // Low ones are pale by day, so that the tall ones stand out.
  float pale = 1.0 - smoothstep(150.0, 1500.0, vTall);
  vec3 day = mix(INK, PAPER, vFace.z > 0.5 ? 0.42 + 0.42 * pale : side * (0.6 + 0.4 * vUp) + 0.42 * pale);
  float high = clamp(vUp * vTall / 1500.0, 0.0, 1.0);
  vec3 glow = mix(vec3(0.30, 0.13, 0.01), LAMP, pow(high, 0.6));
  vec3 night = vFace.z > 0.5 ? mix(glow, vec3(1.0, 0.94, 0.78), 0.5) : glow * (0.62 + side * 1.2);
  color = vec4(mix(day, night, dark), 1.0) * uSolid;
}`;
