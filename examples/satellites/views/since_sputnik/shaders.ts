import { ALONG, AROUND, FALL, ROUND } from "./orbits";

const HEAD = `#version 300 es
precision highp float;
precision highp int;
const float PI = 3.14159265;
uniform vec3 uEye, uRight, uUp, uFront;
uniform vec2 uShift, uScreen;
/** How much the lens takes in: half the screen's height, one Earth away. */
uniform float uLens;
`;
const CAMERA = `
vec4 onScreen(vec3 p, out float away) {
  vec3 d = p - uEye;
  away = dot(d, uFront);
  vec2 q = vec2(dot(d, uRight) * uScreen.y / uScreen.x, dot(d, uUp)) / uLens + uShift * away;
  return away > 0.001 ? vec4(q, 0.0, away) : vec4(3.0, 3.0, 0.0, 1.0);
}
/** 1 where the Earth is not in the way. */
float seen(vec3 p) {
  vec3 d = p - uEye;
  float far = length(d);
  d /= far;
  float b = dot(uEye, d);
  float h = b * b - dot(uEye, uEye) + 1.0;
  if (h < 0.0) return 1.0;
  float hit = -b - sqrt(h);
  return hit > 0.0 && hit < far ? 0.0 : 1.0;
}
vec3 pointOn(float a, float e, float lean, float node, float arg, float e0) {
  vec2 f = vec2(a * (cos(e0) - e), a * sqrt(1.0 - e * e) * sin(e0));
  vec2 q = vec2(f.x * cos(arg) - f.y * sin(arg), f.x * sin(arg) + f.y * cos(arg));
  return vec3(q.x * cos(node) - q.y * cos(lean) * sin(node), q.y * sin(lean), -(q.x * sin(node) + q.y * cos(lean) * cos(node)));
}
`;

/** Every object as a dot of light on its orbit. */
export const DOT_VS = `${HEAD}
in vec4 aLife, aOrbit, aMore;
in vec2 aDice;
in float aPick;
/** The day, the moment on the orbits in seconds, how many days count as new, and the last day of the catalog. */
uniform float uNow, uClock, uFresh, uToday;
uniform float uDot, uNear, uGain, uRest, uHigh;
uniform vec3 uKind[4];
out vec4 vColor;
out float vSize;
${CAMERA}
void main() {
  gl_Position = vec4(3.0, 3.0, 0.0, 1.0);
  gl_PointSize = 1.0;
  vColor = vec4(0.0);
  vSize = 1.0;
  float age = uNow - aLife.x;
  float kind = aMore.z, fate = aMore.w, e = aMore.x;
  float over = aLife.y > 0.0 ? (uNow - aLife.y) / uFresh : 0.0;
  bool away = fate > 2.5;
  if (age < 0.0 || over >= 1.0 || (fate > 1.5 && !away) || (away && age > 60.0)) return;

  float share = clamp(age / max(1.0, (aLife.y > 0.0 ? aLife.y : uToday) - aLife.x), 0.0, 1.0);
  float h = mix(aLife.z, aLife.w, kind < 0.5 ? smoothstep(0.0, 150.0, age) : share);
  if (fate > 0.5 && fate < 1.5 && e < ${ROUND}) h = aLife.z * pow(1.0 - share, ${FALL});
  if (away) h = aLife.z + age * 0.4;
  float m = mod(aOrbit.w + mod(aMore.y * uClock, 2.0 * PI) + aDice.x * PI * smoothstep(0.0, ${ALONG}.0, age), 2.0 * PI);
  float e0 = m + e * sin(m);
  if (e > 0.004) for (int k = 0; k < 5; k++) e0 -= (e0 - e * sin(e0) - m) / (1.0 - e * cos(e0));
  float node = aOrbit.y + aDice.y * PI * smoothstep(0.0, ${AROUND}.0, age);
  vec3 p = pointOn(1.0 + max(h, 0.012), e, aOrbit.x, node, aOrbit.z, e0);

  // New ones flash, and what comes down burns.
  float fresh = 1.0 - clamp(age / uFresh, 0.0, 1.0);
  vec3 color = mix(uKind[int(kind)], vec3(1.0), fresh * 0.75);
  float light = mix(uRest, uGain, aPick) * (1.0 + 1.3 * fresh) * (away ? 1.0 - age / 60.0 : 1.0);
  float size = uDot * (1.0 + 0.7 * fresh) * (0.86 + 0.3 * fract(aDice.x * 91.7));
  if (over > 0.0) {
    p *= mix(1.0, 1.004 / length(p), min(1.0, over * 1.6));
    color = mix(vec3(1.0, 0.75, 0.35), vec3(1.0, 0.25, 0.05), over);
    light *= (1.0 - over) * 1.2;
  }
  float d;
  gl_Position = onScreen(p, d);
  light *= seen(p);
  // Behind the hills.
  if (uHigh < 0.01) light *= smoothstep(0.05, 0.08, dot(normalize(p - uEye), normalize(uEye)));
  if (light < 0.004) { gl_Position = vec4(3.0, 3.0, 0.0, 1.0); return; }
  size *= clamp(sqrt(uNear / d), 0.62, 2.4);
  // Smaller than a pixel is fainter, not smaller.
  float drawn = max(size, 2.2);
  gl_PointSize = drawn;
  vSize = drawn;
  vColor = vec4(color, min(light, 2.0) * (size / drawn) * (size / drawn));
}`;
export const DOT_FS = `${HEAD}
in vec4 vColor;
in float vSize;
out vec4 color;
void main() {
  float d = length(gl_PointCoord * 2.0 - 1.0);
  float edge = 1.6 / vSize;
  float core = 1.0 - smoothstep(0.42 - edge * 0.5, 0.42 + edge, d);
  float glow = 0.42 * pow(max(0.0, 1.0 - d), 2.0);
  float a = min(1.0, vColor.a);
  // The heart of a dot covers what is behind it, and the glow only adds to it.
  color = vec4(vColor.rgb * (core * a + glow * vColor.a), core * a * 0.75);
}`;

/** One orbit as a fine line, brightest just behind the object. */
export const TRACK_VS = `${HEAD}
in float aAt;
uniform float uSteps, uHead, uTail, uSize, uAlpha;
/** Size, shape and lean; node and argument. */
uniform vec3 uShape;
uniform vec2 uTurn;
uniform vec3 uInk;
out vec4 vColor;
${CAMERA}
void main() {
  float behind = aAt / uSteps;
  vec3 p = pointOn(uShape.x, uShape.y, uShape.z, uTurn.x, uTurn.y, uHead - behind * 2.0 * PI);
  float d;
  gl_Position = onScreen(p, d);
  gl_PointSize = uSize;
  vColor = vec4(uInk, uAlpha * mix(0.3, 1.0, exp(-behind * uTail)) * mix(0.08, 1.0, seen(p)));
}`;
export const TRACK_FS = `${HEAD}
in vec4 vColor;
out vec4 color;
void main() {
  color = vec4(vColor.rgb * vColor.a, vColor.a) * (1.0 - smoothstep(0.5, 1.0, length(gl_PointCoord * 2.0 - 1.0)));
}`;

/** The brightest stars are dots as well, so that they stay sharp. */
export const STAR_VS = `${HEAD}
in vec4 aStar;
uniform float uScale, uShine;
out float vLight;
${CAMERA}
void main() {
  float d;
  gl_Position = onScreen(uEye + aStar.xyz * 50.0, d);
  vLight = aStar.w * uShine * seen(uEye + aStar.xyz * 50.0);
  gl_PointSize = (1.3 + 1.7 * aStar.w) * uScale;
}`;
export const STAR_FS = `${HEAD}
in float vLight;
out vec4 color;
void main() {
  float a = (1.0 - smoothstep(0.2, 1.0, length(gl_PointCoord * 2.0 - 1.0))) * vLight;
  color = vec4(vec3(0.82, 0.88, 1.0) * a, 0.0);
}`;

export const SPACE_VS = `${HEAD}
in vec2 aCorner;
void main() { gl_Position = vec4(aCorner, 0.0, 1.0); }`;
/** What is behind the dots: the galaxy, the Earth with its day and night, and the air around it. */
export const SPACE_FS = `${HEAD}
uniform sampler2D uDay, uNight, uGalaxy;
uniform vec3 uSun;
/** How far each picture has faded in. */
uniform vec3 uLoaded;
/** How far the Earth has turned, how bright it is, and how high the eye is. */
uniform float uTurned, uEarth, uHigh;
out vec4 color;
float hash(vec2 p) { return fract(sin(dot(p, vec2(41.3, 289.1))) * 43758.5453); }
float noise(float x) { float i = floor(x), f = fract(x); return mix(hash(vec2(i, 3.0)), hash(vec2(i + 1.0, 3.0)), f * f * (3.0 - 2.0 * f)); }
vec2 around(vec3 n, float turned) { return vec2(fract((atan(-n.z, n.x) - turned) / (2.0 * PI) + 0.5), acos(clamp(n.y, -1.0, 1.0)) / PI); }
/** The picture's edges meet on the far side of the world, where the step from one pixel to the next must not be the whole width. */
vec3 wrap(sampler2D t, vec2 uv, float blur) {
  vec2 dx = dFdx(uv), dy = dFdy(uv);
  dx.x -= round(dx.x);
  dy.x -= round(dy.x);
  return textureGrad(t, uv, dx * blur, dy * blur).rgb;
}
void main() {
  vec2 q = gl_FragCoord.xy / uScreen * 2.0 - 1.0 - uShift;
  vec3 ray = normalize(uFront + uLens * (q.x * uScreen.x / uScreen.y * uRight + q.y * uUp));
  float b = dot(uEye, ray);
  float c = dot(uEye, uEye) - 1.0;
  float h = b * b - c;
  bool hit = h > 0.0 && b < 0.0;
  // On the ground the picture is another: a dark horizon, and the night above it.
  float ground = 1.0 - smoothstep(0.002, 0.06, uHigh);

  vec2 there = around(ray, 0.0);
  // Taken in both branches, because a step between pixels is only known where all of them take it.
  vec3 sky = wrap(uGalaxy, there, 1.0) * uLoaded.z;
  sky = mix(vec3(dot(sky, vec3(0.33))), sky, 0.45);
  sky = sky * vec3(0.8, 0.88, 1.1) * mix(0.2, 0.42, ground) + vec3(0.004, 0.006, 0.014);
  vec3 n = normalize(uEye + ray * (hit ? -b - sqrt(h) : max(0.0, -b)));
  vec2 uv = around(n, uTurned);
  vec3 day = mix(vec3(0.03, 0.07, 0.17), wrap(uDay, uv, 0.8), uLoaded.x);
  vec3 night = wrap(uNight, uv, 0.8) * uLoaded.y;
  float sun = dot(n, uSun);
  float lit = smoothstep(-0.12, 0.42, sun);

  if (hit) {
    float face = max(0.0, dot(n, -ray));
    float rim = pow(1.0 - face, 3.2);
    vec3 lights = max(vec3(0.0), night - vec3(0.055, 0.05, 0.12)) * vec3(3.0, 2.3, 1.45);
    vec3 land = day * (0.1 + 0.95 * max(0.0, sun)) * lit * 0.86;
    // The sun on the water.
    float wet = smoothstep(0.02, 0.16, day.b - max(day.r, day.g) * 0.75);
    land += vec3(1.0, 0.86, 0.66) * 0.13 * wet * pow(max(0.0, dot(reflect(ray, n), uSun)), 18.0);
    vec3 dark = day * vec3(0.016, 0.022, 0.05) + lights * (1.0 - lit);
    color.rgb = (land + dark) * uEarth;
    color.rgb += rim * mix(vec3(0.012, 0.03, 0.09), vec3(0.2, 0.46, 0.95), lit) * 0.85;
    color.rgb = mix(color.rgb, vec3(0.004, 0.007, 0.014), ground);
  } else {
    color.rgb = sky;
    // The air, seen edge on: thick near the ground, gone a little way up.
    float near = length(uEye + ray * max(0.0, -b)) - 1.0;
    float air = b < 0.0 ? exp(-near / 0.017) * 0.75 + exp(-near / 0.06) * 0.2 : 0.0;
    color.rgb += air * (1.0 - ground) * mix(vec3(0.01, 0.025, 0.08), vec3(0.24, 0.52, 1.0), smoothstep(-0.25, 0.5, sun));
    float up = dot(ray, normalize(uEye));
    color.rgb += ground * (vec3(0.03, 0.06, 0.12) * exp(-max(0.0, up) * 3.0) + vec3(0.1, 0.075, 0.05) * exp(-max(0.0, up) * 16.0));
  }
  if (ground > 0.0) {
    // Hills.
    vec3 top = normalize(uEye);
    vec3 side = normalize(cross(vec3(0.0, 1.0, 0.0), top));
    // Its ends meet in the north, behind the camera.
    float way = atan(dot(ray, side), dot(ray, cross(side, top)));
    float hill = 0.012 + 0.05 * noise(way * 5.0) + 0.018 * noise(way * 17.0) + 0.005 * noise(way * 61.0);
    float up = asin(clamp(dot(ray, top), -1.0, 1.0));
    color.rgb = mix(color.rgb, vec3(0.004, 0.007, 0.014), ground * (1.0 - smoothstep(hill - 0.002, hill + 0.002, up)));
  }
  // Dither, or the dark comes out in bands.
  color.rgb += (hash(gl_FragCoord.xy) - 0.5) / 200.0;
  color.a = 1.0;
}`;
