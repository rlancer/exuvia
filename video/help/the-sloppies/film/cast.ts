/** The hosts, the statuette and the crowd: everything on stage that has a face. All of it is SVG, as text. */
export const INK = "#2b0b22";
export const PINK = "#ff9fc5";
export const ROSE = "#f4699f";
export const LIME = "#c6ff4a";
export const GOLD = "#ffc933";
export const BLUSH = "#ffe3ee";
const line = (w = 7) => `stroke="${INK}" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round"`;

/** How a host is standing. `mouth` 0 to 1, `lids` 0 (wide awake) to 1 (shut), arms in degrees from hanging down. */
export interface Pose {
  mouth?: number;
  lids?: number;
  look?: number;
  tilt?: number;
  left?: number;
  right?: number;
  hat?: boolean;
  holds?: string;
}

function sleeve(x: number, y: number, deg: number, cloth: string, hand: string, side: 1 | -1, holds = "") {
  return `<g transform="translate(${x} ${y}) rotate(${-side * deg})">
    <path d="M0 0q${side * 22} 62 ${side * 6} 128" fill="none" stroke="${INK}" stroke-width="66" stroke-linecap="round"/>
    <path d="M0 0q${side * 22} 62 ${side * 6} 128" fill="none" stroke="${cloth}" stroke-width="52" stroke-linecap="round"/>
    <path d="M${side * 6 - 26} 136h52v18h-52z" fill="#fff" ${line(6)}/>
    ${hand}${holds}
  </g>`;
}

const trotter = (side: number) =>
  `<path d="M${side * 6 - 25} 154h50l4 34q-14 18-27 4q-16 14-31-4z" fill="#8c2f5c" ${line(6)}/>`;
const glove = (side: number) =>
  `<path d="M${side * 6 - 24} 154h48q12 24 0 44q-24 16-48 0q-12-20 0-44z" fill="#fff" ${line(6)}/><path d="M${side * 6 - 8} 200v-20M${side * 6 + 9} 200v-20" ${line(5)}/>`;

const bow = (y: number, fill: string, knot: string) =>
  `<path d="M0 ${y}l-58-30q-8 30 0 60zM0 ${y}l58-30q8 30 0 60z" fill="${fill}" ${line(6)}/><rect x="-13" y="${y - 15}" width="26" height="30" rx="7" fill="${knot}" ${line(6)}/>`;

const topper = (x: number, y: number, deg: number, band: string) =>
  `<g transform="translate(${x} ${y}) rotate(${deg})"><path d="M-46-2l-8-92q54-16 108 0l-8 92z" fill="#3a1531" ${line(7)}/><path d="M-48-26h96l2 24h-100z" fill="${band}" ${line(5)}/><path d="M-84 0q84 22 168 0q4 16-14 20q-70 14-140 0q-18-4-14-20z" fill="#3a1531" ${line(7)}/><path d="M-36-80l3 44" stroke="#7a4a6c" stroke-width="7" stroke-linecap="round"/></g>`;

/** The pig, in black tie. It has been at it for some time. Its feet are at 0,0 and it is about 760 tall. */
export function pig(p: Pose = {}) {
  const { mouth = 0, lids = 0.5, look = 0, tilt = 0, left = 8, right = 8, hat = false, holds = "" } = p;
  const eye = (x: number) => {
    if (lids > 0.94) return `<path d="M${x - 25}-602q25 22 50 0" fill="none" ${line(8)}/>`;
    const lid = -24 + 48 * lids;
    return `<g><circle cx="${x}" cy="-600" r="24" fill="#fff"/><circle cx="${x + look * 9}" cy="-592" r="9.5" fill="${INK}"/>
      <clipPath id="e${x}"><circle cx="${x}" cy="-600" r="24"/></clipPath><rect clip-path="url(#e${x})" x="${x - 26}" y="-626" width="52" height="${lid + 26}" fill="#ff8fbb"/>
      <path clip-path="url(#e${x})" d="M${x - 24} ${-600 + lid}h48" ${line(7)}/><circle cx="${x}" cy="-600" r="24" fill="none" ${line(6)}/></g>`;
  };
  return `<g>
    <path d="M118-190c50 14 72-20 48-36-18-10-32 14-10 26 20 10 40 0 44-20" fill="none" stroke="${INK}" stroke-width="22" stroke-linecap="round"/><path d="M118-190c50 14 72-20 48-36-18-10-32 14-10 26 20 10 40 0 44-20" fill="none" stroke="${PINK}" stroke-width="9" stroke-linecap="round"/>
    <path d="M-104-200L-92-26h78L0-150 14-26h78l12-174z" fill="#241019" ${line()}/>
    <path d="M-100-30q-14 30 4 30h84v-30zM100-30q14 30-4 30h-84v-30z" fill="#110509" ${line(6)}/><path d="M-84-16q14-8 30-6M56-16q14-8 30-6" stroke="#8d6d83" stroke-width="6" stroke-linecap="round" fill="none"/>
    ${sleeve(-122, -372, left, "#3a1f30", trotter(-1), -1)}
    <path d="M-86-420C-176-392-164-250-140-168q140 34 280 0C164-250 176-392 86-420z" fill="#3a1f30" ${line()}/>
    <path d="M-52-428L0-206 52-428z" fill="#fff" ${line(6)}/><g fill="${GOLD}" stroke="${INK}" stroke-width="4"><circle cx="0" cy="-324" r="7"/><circle cx="0" cy="-286" r="7"/></g>
    <path d="M-58-430L-108-352l30 14-22 24L0-196l0-14L-46-392zM58-430L108-352l-30 14 22 24L0-196l0-14L46-392z" fill="#1a0812" ${line(6)}/>
    <path d="M-26-176v-1M26-176v-1" ${line(12)}/><path d="M78-300l34-8 2 16-32 8z" fill="${PINK}" ${line(4)}/>
    ${sleeve(122, -372, right, "#3a1f30", trotter(1), 1, holds)}
    <g transform="rotate(${tilt} 0 -430)">
      <path d="M-92-668c-26-44-26-80-10-86 22-8 58 18 72 52zM92-668c26-44 26-80 10-86-22-8-58 18-72 52z" fill="${ROSE}" ${line()}/>
      <path d="M-136-580c0-76 56-122 136-122s136 46 136 122-58 122-136 122-136-46-136-122z" fill="${PINK}" ${line()}/>
      <path d="M-112-604c6-34 24-56 52-70" fill="none" stroke="#ffd3e4" stroke-width="13" stroke-linecap="round"/>
      <ellipse cx="-96" cy="-546" rx="20" ry="13" fill="${ROSE}" opacity=".6"/><ellipse cx="96" cy="-546" rx="20" ry="13" fill="${ROSE}" opacity=".6"/>
      ${eye(-56)}${eye(56)}
      ${mouth > 0.06 ? `<ellipse cx="0" cy="-484" rx="${26 - mouth * 4}" ry="${3 + mouth * 15}" fill="#7a1d4b" ${line(6)}/>` : `<path d="M-26-486q26 9 52 0" fill="none" ${line(6)}/>`}
      <ellipse cx="0" cy="-540" rx="56" ry="38" fill="${ROSE}" ${line()}/><ellipse cx="-20" cy="-541" rx="8.5" ry="14" fill="${INK}"/><ellipse cx="20" cy="-541" rx="8.5" ry="14" fill="${INK}"/>
      ${hat ? topper(52, -694, 14, ROSE) : ""}
    </g>
    ${bow(-438, ROSE, "#c93c78")}
  </g>`;
}

/** Terry, the terminal: a white dinner jacket and no volume control. The mouth is what is being typed. */
export function terry(p: Pose = {}) {
  const { mouth = 0, look = 0, lids = 0, tilt = 0, left = 8, right = 8, hat = false, holds = "" } = p;
  const eye = (x: number) =>
    lids > 0.9 ? `<rect x="${x - 26}" y="-618" width="52" height="11"/>` : lids < 0 ? `<path d="M${x - 24}-594l24-32 24 32" fill="none" stroke="${LIME}" stroke-width="12"/>` : `<rect x="${x - 15 + look * 12}" y="-640" width="30" height="50"/>`;
  const teeth = Array.from({ length: 7 }, (_, i) => {
    const h = 9 + mouth * 46 * (1 - Math.abs(i - 3) / 5) * (i % 2 ? 1 : 0.8);
    return `<rect x="${-68 + i * 20}" y="${-540 - h / 2}" width="15" height="${h}"/>`;
  }).join("");
  const sequins = Array.from({ length: 70 }, (_, i) => {
    const x = -130 + ((i * 67) % 260), y = -400 + ((i * 41) % 220);
    return `<circle cx="${x}" cy="${y}" r="3.4" fill="${i % 3 ? "#fff" : "#ffd3e4"}" opacity="${0.35 + ((i * 7) % 6) / 10}"/>`;
  }).join("");
  return `<g>
    <path d="M-98-200L-88-26h76L0-150 12-26h76l10-174z" fill="#241019" ${line()}/>
    <path d="M-98-30q-14 30 4 30h84v-30zM98-30q14 30-4 30h-84v-30z" fill="#fff" ${line(6)}/>
    ${sleeve(-116, -372, left, "#ee4a90", glove(-1), -1)}
    <path d="M-80-420C-166-392-156-250-134-168q134 34 268 0C156-250 166-392 80-420z" fill="#ee4a90" ${line()}/>
    <clipPath id="coat"><path d="M-80-420C-166-392-156-250-134-168q134 34 268 0C156-250 166-392 80-420z"/></clipPath><g clip-path="url(#coat)">${sequins}</g>
    <path d="M-50-428L0-206 50-428z" fill="#fff" ${line(6)}/><g fill="${INK}"><circle cx="0" cy="-324" r="6"/><circle cx="0" cy="-286" r="6"/></g>
    <path d="M-56-430L-104-340 0-196 0-214-44-392zM56-430L104-340 0-196 0-214 44-392z" fill="#241019" ${line(6)}/>
    ${sleeve(116, -372, right, "#ee4a90", glove(1), 1, holds)}
    <g transform="rotate(${tilt} 0 -430)">
      <path d="M-34-470h68l10 40h-88z" fill="#ffc0d8" ${line()}/>
      <path d="M-160-704q0-24 24-24h272q24 0 24 24v214q0 24-24 24h-272q-24 0-24-24z" fill="#fff" ${line()}/>
      <path d="M136-728q24 0 24 24v214q0 24-24 24h-20q18-10 18-34v-196q0-24-18-32z" fill="#f3c9da"/><path d="M-160-704q0-24 24-24h272q24 0 24 24v214q0 24-24 24h-272q-24 0-24-24z" fill="none" ${line()}/>
      <rect x="-130" y="-700" width="260" height="196" rx="18" fill="${INK}" ${line(6)}/>
      <g fill="${LIME}">${eye(-48)}${eye(48)}${teeth}</g>
      <path d="M-112-680q50-14 96-10" stroke="#fff" stroke-width="7" stroke-linecap="round" opacity=".28" fill="none"/>
      <circle cx="118" cy="-485" r="7" fill="${LIME}" ${line(4)}/><path d="M-122-485h52" ${line(6)}/>
      ${hat ? topper(-74, -728, -10, LIME) : ""}
    </g>
    ${bow(-438, LIME, "#8fce1c")}
  </g>`;
}

/** A guest seen from behind, for the front rows. */
export const guest = (x: number, y: number, s: number, up: number, tone: string) =>
  `<g transform="translate(${x} ${y - up}) scale(${s})" fill="${tone}"><path d="M-46-44q-22-40-8-50 20-4 38 26zM46-44q22-40 8-50-20-4-38 26z"/><circle cy="0" r="66"/><path d="M-118 170q0-118 118-118t118 118z"/></g>`;

/** One of the herd, side on. `step` is where it is in its stride. */
export function runner(x: number, y: number, s: number, step: number, fill = PINK) {
  const a = Math.sin(step * 6.283) * 28;
  const leg = (at: number, d: number) => `<path d="M${at}-22l${d * 0.55} 22" stroke="${INK}" stroke-width="13" stroke-linecap="round"/>`;
  return `<g transform="translate(${x} ${y - Math.abs(a) * 0.3 * s}) scale(${s})">${leg(-26, a)}${leg(-14, -a)}${leg(20, -a)}${leg(32, a)}
    <ellipse cx="0" cy="-46" rx="54" ry="34" fill="${fill}" ${line(6)}/><path d="M-52-52q-20-2-16-16t16 0" fill="none" ${line(6)}/>
    <circle cx="52" cy="-62" r="27" fill="${fill}" ${line(6)}/><path d="M38-84l-2-20 22 12z" fill="${ROSE}" ${line(5)}/><rect x="70" y="-68" width="17" height="21" rx="7" fill="${ROSE}" ${line(5)}/><circle cx="57" cy="-67" r="4.5" fill="${INK}"/></g>`;
}
