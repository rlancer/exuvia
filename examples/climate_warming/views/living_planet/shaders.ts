/** GLSL for engine.ts. World space is Earth-fixed: y is north, longitude 0 faces +z, radius 1. */

const COMMON = `#version 300 es
precision highp float;
precision highp sampler3D;
uniform vec3 uEye, uRight, uUp, uFwd;
uniform vec4 uView;    // focal length, aspect, centre offset in clip space
uniform vec2 uPx;      // canvas size in pixels
uniform float uTime;
uniform sampler2D uRamp;
const float PI = 3.14159265;

vec3 heat(float c) { return texture(uRamp, vec2((clamp(c, -4.0, 8.0) + 4.0) / 12.0 * (255.0 / 256.0) + 0.5 / 256.0, 0.5)).rgb; }
float hash(float n) {
  uint x = floatBitsToUint(n + 1.0) * 747796405u + 2891336453u;
  x = ((x >> ((x >> 28u) + 4u)) ^ x) * 277803737u;
  return float((x >> 22u) ^ x) / 4294967296.0;
}

vec4 project(vec3 p) {
  vec3 d = p - uEye;
  float z = dot(d, uFwd);
  return vec4(uView.x * dot(d, uRight) / uView.y + uView.z * z, uView.x * dot(d, uUp) + uView.w * z, 0.0, z);
}

// 1 where nothing is in front of p, 0 where the globe hides it, soft along the limb.
float unhidden(vec3 p) {
  vec3 d = p - uEye;
  float l = length(d);
  d /= l;
  float b = -dot(uEye, d);
  float c2 = dot(uEye, uEye) - b * b;
  if (c2 >= 1.0) return 1.0;
  return l < b - sqrt(1.0 - c2) + 0.004 ? 1.0 : 1.0 - smoothstep(1.0, 0.992, sqrt(c2));
}
`;

// Yearly maps in a 3D texture: x is longitude, y latitude (a pole row added at each end), z the year.
const FIELD = `
uniform sampler3D uField, uSince;
uniform float uYearZ, uSinceMix;

float smoothSample(sampler3D s, vec2 uv, float z) {
  // Bicubic B-spline in four bilinear reads, so 5 degree cells show no grid.
  vec2 size = vec2(72.0, 38.0);
  vec2 st = uv * size - 0.5;
  vec2 i = floor(st), f = st - i;
  vec2 w0 = (1.0 - f) * (1.0 - f) * (1.0 - f) / 6.0;
  vec2 w1 = (4.0 - 6.0 * f * f + 3.0 * f * f * f) / 6.0;
  vec2 w3 = f * f * f / 6.0;
  vec2 w2 = 1.0 - w0 - w1 - w3;
  vec2 g0 = w0 + w1, g1 = w2 + w3;
  vec2 a = (i - 0.5 + w1 / g0) / size, b = (i + 1.5 + w3 / g1) / size;
  return g0.y * (g0.x * texture(s, vec3(a.x, a.y, z)).r + g1.x * texture(s, vec3(b.x, a.y, z)).r)
       + g1.y * (g0.x * texture(s, vec3(a.x, b.y, z)).r + g1.x * texture(s, vec3(b.x, b.y, z)).r);
}

float anomaly(vec3 n) {
  vec2 uv = vec2(atan(n.x, n.z) / (2.0 * PI) + 0.5, (asin(clamp(n.y, -1.0, 1.0)) * 180.0 / PI / 5.0 + 19.0) / 38.0);
  float now = smoothSample(uField, uv, uYearZ);
  float v = uSinceMix > 0.001 ? mix(now, smoothSample(uSince, uv, 0.5), uSinceMix) : now;
  return v * 12.7;
}
`;

export const QUAD_VS = `#version 300 es
out vec2 vUv;
void main() {
  vec2 p = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);
  vUv = p;
  gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}`;

/** Space, the globe and its air, traced per pixel: a perfect limb at any size. */
export const GLOBE_FS = `${COMMON}${FIELD}
in vec2 vUv;
out vec4 frag;
uniform sampler2D uEarth;    // r elevation, g city lights, b land
uniform vec3 uSun;
uniform float uHeat, uLights, uDay, uWarmth, uIso;

float star(vec3 d) {
  vec3 q = d * 210.0;
  vec3 c = floor(q);
  float h = fract(sin(dot(c, vec3(12.9898, 78.233, 37.719))) * 43758.5453);
  if (h < 0.9965) return 0.0;
  float r = length(fract(q) - 0.5);
  return smoothstep(0.42, 0.0, r) * (h - 0.9965) / 0.0035;
}

void main() {
  vec2 ndc = vUv * 2.0 - 1.0 - uView.zw;
  vec3 rd = normalize(uFwd * uView.x + uRight * ndc.x * uView.y + uUp * ndc.y);
  float b = -dot(uEye, rd);
  float c2 = dot(uEye, uEye) - b * b;
  float miss = sqrt(max(c2, 0.0));                 // how near the ray passes to the centre
  float pixel = b * 2.0 / (uView.x * uPx.y);       // a pixel's size at the globe
  float cover = 1.0 - smoothstep(1.0 - pixel, 1.0 + pixel, miss);

  vec3 airCool = vec3(0.10, 0.30, 0.85), airWarm = vec3(0.95, 0.20, 0.06);
  vec3 air = mix(airCool, airWarm, uWarmth * 0.85);
  vec3 near = normalize(uEye + rd * b);
  float sunSide = 0.35 + 0.65 * smoothstep(-0.5, 0.7, dot(near, uSun)) * uDay + 0.3 * (1.0 - uDay);

  vec3 col = vec3(star(rd)) * 0.55 * vec3(0.85, 0.92, 1.0);
  float h = max(miss - 1.0, 0.0);
  if (b > 0.0) col += air * sunSide * (0.55 * exp(-h * 26.0) + 0.10 * exp(-h * 5.0));

  if (cover > 0.0 && b > 0.0) {
    vec3 n = normalize(uEye + rd * (b - sqrt(max(1.0 - c2, 0.0))));
    float facing = max(-dot(n, rd), 0.0);
    vec2 uv = vec2(atan(n.x, n.z) / (2.0 * PI) + 0.5, 0.5 - asin(clamp(n.y, -1.0, 1.0)) / PI);
    float lod = log2(max(pixel * 326.0 / max(facing, 0.12), 1.0));
    vec4 e = textureLod(uEarth, uv, lod);
    float s = exp2(lod);
    vec2 px = vec2(1.3 / 2048.0, 1.3 / 1024.0) * s;
    float cosLat = max(sqrt(1.0 - n.y * n.y), 0.05);
    float dx = textureLod(uEarth, uv + vec2(px.x, 0.0), lod).r - textureLod(uEarth, uv - vec2(px.x, 0.0), lod).r;
    float dy = textureLod(uEarth, uv - vec2(0.0, px.y), lod).r - textureLod(uEarth, uv + vec2(0.0, px.y), lod).r;
    vec3 east = normalize(vec3(n.z, 0.0, -n.x) + 1e-5);
    vec3 north = cross(n, east);
    vec3 bump = normalize(n - (east * dx / cosLat + north * dy) * 1.7 / sqrt(s));

    float land = e.b;
    float day = smoothstep(-0.12, 0.35, dot(n, uSun)) * uDay;
    float light = max(dot(bump, uSun), 0.0) * uDay;
    float moon = 0.35 + 0.65 * max(dot(bump, normalize(uUp * 0.75 - uRight * 0.65 + n * 0.8)), 0.0);
    vec3 ground = mix(vec3(0.0045, 0.0105, 0.026), mix(vec3(0.030, 0.036, 0.048), vec3(0.13, 0.15, 0.18), e.r * e.r), land);
    vec3 surf = ground * moon * 1.15;
    surf += mix(vec3(0.010, 0.040, 0.115), mix(vec3(0.115, 0.115, 0.095), vec3(0.42, 0.42, 0.42), e.r), land) * light * 1.5;

    float a = anomaly(n);
    float amount = abs(a);
    float relief = mix(0.86, mix(0.55, 1.25, moon) * (0.9 + 0.5 * e.r), land);
    vec3 glow = heat(a) * uHeat * relief;
    // A line at every whole degree, thinning away where they would crowd.
    float w = max(fwidth(a), 1e-4);
    float iso = (1.0 - smoothstep(0.6 * w, 1.5 * w, abs(fract(a - 0.5) - 0.5))) * (1.0 - smoothstep(0.1, 0.35, w)) * step(0.5, amount);
    glow *= 1.0 + iso * 0.65 * uIso;

    float coast = 1.0 - smoothstep(0.0, 0.42, abs(land - 0.5));
    surf += coast * mix(vec3(0.05, 0.075, 0.12), vec3(0.16, 0.10, 0.07), clamp(uHeat * amount * 0.6, 0.0, 1.0)) * (1.0 - 0.5 * day);
    surf += vec3(1.0, 0.62, 0.27) * e.g * e.g * 1.5 * uLights * (1.0 - 0.92 * day);
    surf *= 1.0 - 0.45 * clamp(uHeat * amount * 0.35, 0.0, 1.0);
    surf += glow * (1.0 - 0.35 * day);

    float rim = pow(1.0 - facing, 3.2);
    surf = surf * (1.0 - 0.55 * rim) + air * sunSide * rim * 0.75;
    col = mix(col, surf, cover);
  }
  frag = vec4(col, 1.0);
}`;

/**
 * Every month as one ribbon. uStand 0: a spiral groove round the equator, a lap a year.
 * uStand 1: the same months climbing the axis, their distance from it the anomaly.
 */
export const RIBBON_VS = `${COMMON}
uniform sampler2D uMonths;    // anomaly per month, 256 to a row
uniform float uCount, uHead, uStand, uRingLon, uSub, uWidth, uReveal;
uniform vec4 uRing;           // inner radius, growth per year, stand radius at -0.5, radius per degree
out float vAnom, vSide, vAge;
out vec3 vPos;

float month(float i) {
  int k = int(clamp(i, 0.0, uCount - 1.0));
  return texelFetch(uMonths, ivec2(k & 255, k >> 8), 0).r;
}
float curve(float t) {
  float i = floor(t), f = t - i;
  float a = month(i - 1.0), b = month(i), c = month(i + 1.0), d = month(i + 2.0);
  return b + 0.5 * f * (c - a + f * (2.0 * a - 5.0 * b + 4.0 * c - d + f * (3.0 * (b - c) + d - a)));
}
vec3 radial(float t) {
  float lon = uRingLon + PI - 2.0 * PI * t / 12.0;
  return vec3(sin(lon), 0.0, cos(lon));
}
vec3 place(float t, float a) {
  float flat_ = uRing.x + t / 12.0 * uRing.y;
  float up = uRing.z + (a + 0.5) * uRing.w;
  vec3 p = radial(t) * mix(flat_, up, uStand);
  p.y = mix(0.0, mix(-1.45, 1.45, t / uCount), uStand);
  return p;
}
void main() {
  int corner = gl_VertexID % 6;
  float end = float(corner == 1 || corner == 2 || corner == 4);
  float side = (corner == 2 || corner == 4 || corner == 5) ? 1.0 : -1.0;
  float k = float(gl_VertexID / 6);
  float t = min((k + end) / uSub, uHead);
  float a = curve(t);
  vec3 p = place(t, a);
  vAnom = a; vSide = side; vPos = p;
  vAge = uHead - t;
  if (k / uSub > uHead) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
  vec4 flat_ = project(p + radial(t) * side * uRing.y * 0.5 * (1.0 - uStand));
  vec4 q = project(place(t + 0.05, curve(t + 0.05)));
  vec4 o = project(p);
  vec2 dir = (q.xy / q.w - o.xy / o.w) * uPx;
  vec2 nrm = normalize(vec2(-dir.y, dir.x) + 1e-6);
  float px = uWidth * (1.0 + 1.2 * smoothstep(24.0, 0.0, vAge));
  flat_.xy += nrm * side * px / uPx * 2.0 * flat_.w * uStand;
  gl_Position = flat_;
}`;

export const RIBBON_FS = `${COMMON}
in float vAnom, vSide, vAge;
in vec3 vPos;
out vec4 frag;
uniform float uStand, uAlpha, uGain;
void main() {
  float edge = mix(1.0, 1.0 - smoothstep(0.35, 1.0, abs(vSide)), uStand);
  vec3 dust = vec3(0.020, 0.028, 0.045);
  vec3 c = dust + heat(vAnom * uGain) * mix(0.80, 1.15, uStand);
  float a = mix(0.80, 1.0, smoothstep(0.0, 0.8, abs(vAnom))) * edge;
  c *= 1.0 + 2.2 * exp(-max(vAge, 0.0) / 5.0);
  a *= uAlpha * unhidden(vPos);
  frag = vec4(c * a, a);
}`;

/** Weather stations: spikes on the globe, whose tips can leave it and settle into a histogram. */
export const STATION_VS = `${COMMON}
layout(location = 0) in vec4 aStation;     // position, trend in degrees per decade
layout(location = 1) in vec3 aFrom;        // histogram: degrees, row, 1 if it has this decade
layout(location = 2) in vec3 aTo;
uniform float uSpike, uFly, uDecadeMix, uDot, uTips;
uniform vec4 uPlot;                        // clip x at 0 degrees, per degree, clip y of the floor, per row
out vec2 vQ;
out vec3 vPos;
out float vHeat, vFade, vOnGlobe;
void main() {
  float id = float(gl_InstanceID);
  vec2 q = vec2(gl_VertexID & 1, gl_VertexID >> 1);
  float delay = hash(id) * 0.45;
  float fly = smoothstep(delay, delay + 0.55, uFly);
  float tall = max(aStation.w, 0.004) * uSpike * (1.0 - smoothstep(0.0, 0.25, uFly));
  vec3 tip = aStation.xyz * (1.0 + tall);
  vHeat = aStation.w * 8.0;
  vFade = 1.0; vOnGlobe = 1.0; vPos = tip;

  if (uTips < 0.5) {
    vec4 a = project(aStation.xyz), b = project(tip);
    vec2 dir = (b.xy / b.w - a.xy / a.w) * uPx;
    vec2 n = normalize(vec2(-dir.y, dir.x) + 1e-5);
    vec4 p = mix(a, b, q.y);
    p.xy += n * (q.x * 2.0 - 1.0) * uDot * 0.42 / uPx * 2.0 * p.w;
    vPos = mix(aStation.xyz * 1.002, tip, q.y);
    vQ = vec2(q.x * 2.0 - 1.0, q.y);
    vFade = 1.0 - smoothstep(0.0, 0.2, uFly);
    gl_Position = p;
    return;
  }

  float stagger = smoothstep(hash(id + 7.0) * 0.5, hash(id + 7.0) * 0.5 + 0.5, uDecadeMix);
  vec3 bin = mix(aFrom, aTo, stagger);
  if (aFrom.z < 0.5) bin.xy = aTo.xy;
  if (aTo.z < 0.5) bin.xy = aFrom.xy;
  vec4 g = project(tip);
  vec2 from = g.xy / g.w;
  vec2 to = vec2(uPlot.x + bin.x * uPlot.y, uPlot.z + (bin.y + 0.5) * uPlot.w);
  vec2 out_ = normalize(from - uView.zw + vec2(hash(id + 3.0) - 0.5, hash(id + 5.0) - 0.5) * 0.4);
  vec2 at = mix(from, to, fly) + out_ * sin(PI * fly) * (0.12 + 0.34 * hash(id + 11.0));
  vHeat = mix(vHeat, bin.x * 1.5, fly);
  vOnGlobe = 1.0 - smoothstep(0.0, 0.05, fly);
  vFade = mix(1.0, bin.z, fly);
  vQ = q * 2.0 - 1.0;
  gl_Position = vec4(at + vQ * uDot * mix(0.8, 1.0, fly) / uPx * 2.0, 0.0, 1.0);
  if (g.w < 0.0) gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
}`;

export const STATION_FS = `${COMMON}
in vec2 vQ;
in vec3 vPos;
in float vHeat, vFade, vOnGlobe;
out vec4 frag;
uniform float uTips, uAlpha;
void main() {
  float a = uTips < 0.5 ? (1.0 - smoothstep(0.3, 1.0, abs(vQ.x))) * mix(0.10, 0.85, vQ.y) : 1.0 - smoothstep(0.55, 1.0, length(vQ));
  a *= uAlpha * vFade * mix(1.0, unhidden(vPos), vOnGlobe);
  vec3 c = heat(vHeat) * mix(1.0, 0.8, uTips) + vec3(0.035, 0.05, 0.08);
  frag = vec4(c * a, a * 0.6);
}`;

/** Sparks off the ground. A place gives off as many, and as high, as it has warmed. */
export const EMBER_VS = `${COMMON}${FIELD}
uniform float uDot;
out float vHeat, vLife;
out vec3 vPos;
void main() {
  float id = float(gl_VertexID);
  float period = 3.5 + 4.0 * hash(id + 0.5);
  float clock = uTime / period + hash(id);
  float life = fract(clock), turn = floor(clock);
  float y = hash(id * 1.7 + turn * 3.1) * 2.0 - 1.0;
  float lon = hash(id * 2.3 + turn * 5.7) * 2.0 * PI;
  vec3 n = vec3(sqrt(1.0 - y * y) * sin(lon), y, sqrt(1.0 - y * y) * cos(lon));
  float a = anomaly(n);
  float up = max(a - 0.7, 0.0);
  vHeat = a; vLife = life;
  vPos = n * (1.0 + life * 0.05 * up + 0.002);
  gl_Position = project(vPos);
  gl_PointSize = uDot * (1.0 - 0.6 * life);
  if (up <= 0.0 || hash(id * 3.3 + turn) > up / 3.0) gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
}`;

export const EMBER_FS = `${COMMON}
in float vHeat, vLife;
in vec3 vPos;
out vec4 frag;
uniform float uAlpha;
void main() {
  float a = (1.0 - smoothstep(0.2, 0.5, length(gl_PointCoord - 0.5))) * sin(PI * vLife) * uAlpha * unhidden(vPos);
  frag = vec4((heat(vHeat + 1.2) + 0.05) * a * 0.9, 0.0);
}`;

/** Thin lines in space: borders, the 1.5 degree circle. One instance per segment. */
export const LINE_VS = `${COMMON}
layout(location = 0) in vec3 aA;
layout(location = 1) in vec3 aB;
uniform float uDot;
out vec3 vPos;
out float vSide;
void main() {
  vec2 q = vec2(gl_VertexID & 1, gl_VertexID >> 1);
  vec4 a = project(aA), b = project(aB);
  vec2 dir = (b.xy / b.w - a.xy / a.w) * uPx;
  vec4 p = mix(a, b, q.y);
  vSide = q.x * 2.0 - 1.0;
  p.xy += normalize(vec2(-dir.y, dir.x) + 1e-6) * vSide * uDot / uPx * 2.0 * p.w;
  vPos = mix(aA, aB, q.y);
  gl_Position = p;
}`;

export const LINE_FS = `${COMMON}
in vec3 vPos;
in float vSide;
out vec4 frag;
uniform vec4 uColor;
void main() {
  float a = uColor.a * (1.0 - smoothstep(0.3, 1.0, abs(vSide))) * unhidden(vPos);
  frag = vec4(uColor.rgb * a, a);
}`;

export const DOWN_FS = `#version 300 es
precision highp float;
in vec2 vUv;
out vec4 frag;
uniform sampler2D uSrc;
uniform vec2 uTexel;
uniform float uFirst;
vec3 s(vec2 o) {
  vec3 c = min(texture(uSrc, vUv + o * uTexel).rgb, vec3(12.0));
  if (uFirst > 0.5) { float m = max(c.r, max(c.g, c.b)); c *= max(m - 0.55, 0.0) / max(m, 1e-4); }
  return c;
}
void main() { frag = vec4((s(vec2(-1, -1)) + s(vec2(1, -1)) + s(vec2(-1, 1)) + s(vec2(1, 1))) * 0.25, 1.0); }`;

export const UP_FS = `#version 300 es
precision highp float;
in vec2 vUv;
out vec4 frag;
uniform sampler2D uSrc;
uniform vec2 uTexel;
vec3 s(float x, float y) { return texture(uSrc, vUv + vec2(x, y) * uTexel).rgb; }
void main() {
  vec3 c = s(0.0, 0.0) * 4.0 + (s(-1.0, 0.0) + s(1.0, 0.0) + s(0.0, -1.0) + s(0.0, 1.0)) * 2.0 + s(-1.0, -1.0) + s(1.0, -1.0) + s(-1.0, 1.0) + s(1.0, 1.0);
  frag = vec4(c / 16.0, 1.0);
}`;

export const FINISH_FS = `#version 300 es
precision highp float;
in vec2 vUv;
out vec4 frag;
uniform sampler2D uScene, uBloom;
uniform float uTime, uDim;
void main() {
  vec3 c = texture(uScene, vUv).rgb + texture(uBloom, vUv).rgb * 0.25;
  vec2 q = vUv - 0.5;
  c *= (1.0 - dot(q, q) * 0.55) * uDim;
  c = pow(1.0 - exp(-1.35 * c), vec3(1.0 / 2.2));
  // A little noise, so the long dark gradients don't band in 8 bits.
  c += (fract(sin(dot(gl_FragCoord.xy + fract(uTime) * 61.0, vec2(12.9898, 78.233))) * 43758.5453) - 0.5) / 160.0;
  frag = vec4(c, 1.0);
}`;
