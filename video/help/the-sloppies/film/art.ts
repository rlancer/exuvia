/** Our own drawings of what each project is about, 480 by 360, for the nominees' frames; and the bigger ones for the winners. */
import { GOLD, INK, LIME, PINK, ROSE } from "./cast";
import { birds, rnd, wave } from "./set";

const S = (w = 7) => `stroke="${INK}" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round"`;
const bg = (fill: string) => `<rect width="480" height="360" fill="${fill}"/>`;

export const fly = (t: number) => {
  const walk = 60 + ((t * 60) % 360), flap = wave(t, 0.16) * 10;
  const legs = [-34, 0, 34].map((x, i) => `<path d="M${x} 20l${-14 + wave(t, 0.24, i * 0.08) * 12} 40M${x} 20l${16 - wave(t, 0.24, i * 0.08) * 12} 40" ${S(6)} fill="none"/>`).join("");
  const nodes = Array.from({ length: 22 }, (_, i) => `<circle cx="${300 + rnd(i, 3) * 150}" cy="${30 + rnd(i, 4) * 100}" r="${3 + 4 * Math.max(0, wave(t, 0.7, rnd(i, 5)))}" fill="${LIME}"/>`).join("");
  return `${bg("#7fc4e8")}<rect y="300" width="480" height="60" fill="#e9eef4"/><g fill="#fff" ${S(4)}><rect x="28" y="28" width="66" height="54" rx="8"/><rect x="28" y="104" width="66" height="54" rx="8"/></g>
    <rect x="286" y="16" width="178" height="130" rx="10" fill="${INK}"/><path d="M310 60l60 30 50-46 24 66-80 20z" fill="none" stroke="${LIME}" stroke-width="2" opacity=".5"/>${nodes}
    <g transform="translate(${walk} 236)">${legs}<ellipse cx="-22" cy="0" rx="54" ry="29" fill="#8a6a4a" ${S(6)}/><path d="M-40-24v44M-20-28v54" ${S(5)}/><circle cx="34" cy="-6" r="24" fill="#a8845e" ${S(6)}/><circle cx="66" cy="-10" r="20" fill="#c23b3b" ${S(6)}/><ellipse cx="-34" cy="${-28 + flap * 0.4}" rx="60" ry="15" transform="rotate(${-12 + flap} 0 -20)" fill="#fff" opacity=".8" ${S(4)}/></g>`;
};

export const thermal = (t: number) => {
  const chips = [[90, 90, 80, 60], [250, 70, 120, 90], [120, 220, 90, 70], [300, 230, 80, 60]];
  const hot = Math.min(1, (t % 5) / 2.2);
  return `${bg("#0d3b2c")}<g fill="none" stroke="#3f9c78" stroke-width="5">${[0, 1, 2, 3, 4, 5].map((i) => `<path d="M20 ${50 + i * 52}h${70 + i * 30}l30 26h${330 - i * 30}"/>`).join("")}</g>
    ${chips.map(([x, y, w, h], i) => `<circle cx="${x + w / 2}" cy="${y + h / 2}" r="${(60 + i * 14) * hot * (i === 1 ? 1.7 : 0.8)}" fill="${i === 1 ? "#ff4a2a" : "#ffb02e"}" opacity=".55"/><circle cx="${x + w / 2}" cy="${y + h / 2}" r="${(34 + i * 8) * hot * (i === 1 ? 1.6 : 0.6)}" fill="#ffe36b" opacity=".75"/><rect x="${x}" y="${y}" width="${w}" height="${h}" rx="6" fill="#16141c" ${S(5)}/>`).join("")}`;
};

export const plate = (t: number) => `${bg("#efe3c6")}<g transform="translate(0 22) scale(.558)">${birds(t)}</g>`;

export const trail = (t: number) => {
  const d = (t * 34) % 400;
  return `${bg("#bfe0c4")}<path d="M0 250q120-110 240-40t240-60v210H0z" fill="#8fbf8a"/><path d="M0 330h480" ${S(30)}/>
    <rect x="108" y="26" width="264" height="292" rx="28" fill="#3a3540" ${S(8)}/><rect x="132" y="52" width="216" height="216" rx="6" fill="#e6e6dc"/><g transform="translate(132 52)"><svg width="216" height="216" viewBox="0 0 216 216"><g fill="none" stroke="#8b8b82" stroke-width="3">${[0, 1, 2, 3, 4].map((i) => `<path d="M-20 ${40 + i * 40}q70-${50 - i * 8} 130-6t130-22"/>`).join("")}</g><path d="M20 230Q50 130 110 118T190-20" fill="none" stroke="#1c1c1c" stroke-width="9" stroke-dasharray="${d} 600"/><path d="M110 104l14 30-14-8-14 8z" fill="#1c1c1c"/></svg></g><circle cx="180" cy="294" r="9" fill="#8a8592"/><circle cx="240" cy="294" r="9" fill="#8a8592"/><circle cx="300" cy="294" r="9" fill="#8a8592"/>`;
};

export const ghostchip = (t: number) => `${bg("#d9d2f3")}<rect x="40" y="36" width="400" height="288" rx="16" fill="#fff" ${S(7)}/><path d="M40 84h400" ${S(6)}/><g fill="${ROSE}"><circle cx="70" cy="61" r="8"/><circle cx="96" cy="61" r="8" fill="${GOLD}"/><circle cx="122" cy="61" r="8" fill="${LIME}"/></g>
    <g fill="none" stroke="#9f70f2" stroke-width="5" stroke-dasharray="11 10" stroke-dashoffset="${-t * 22}"><rect x="168" y="124" width="144" height="150" rx="10"/>${[0, 1, 2, 3, 4].map((i) => `<path d="M168 ${144 + i * 27}h-34M312 ${144 + i * 27}h34"/>`).join("")}</g>
    <rect x="198" y="156" width="84" height="58" rx="6" fill="${INK}"/><g fill="${LIME}">${[0, 1, 2, 3, 4].map((i) => `<rect x="${208 + i * 13}" y="${204 - 12 - 24 * Math.abs(wave(t, 0.8, i * 0.13))}" width="8" height="${12 + 24 * Math.abs(wave(t, 0.8, i * 0.13))}"/>`).join("")}</g>`;

/** An old smart speaker: `on` 0 asleep, 1 awake. */
export function puck(t: number, on: number, s = 1) {
  const eye = (x: number) => (on > 0.5 ? `<rect x="${x - 9}" y="4" width="18" height="${32 * Math.min(1, on)}" rx="7" fill="${LIME}"/>` : `<path d="M${x - 16} 22q16 12 32 0" fill="none" stroke="#6d5a70" stroke-width="6" stroke-linecap="round"/>`);
  return `<g transform="scale(${s})"><path d="M-130-44v104q0 46 130 46T130 60V-44z" fill="#3a3540" ${S(8)}/><g fill="#1c1820">${Array.from({ length: 24 }, (_, i) => `<circle cx="${-104 + (i % 12) * 19}" cy="${64 + Math.floor(i / 12) * 16}" r="3.500"/>`).join("")}</g><ellipse cy="-44" rx="130" ry="46" fill="#4b4452" ${S(8)}/>
    <ellipse cy="-46" rx="108" ry="35" fill="none" stroke="${on > 0 ? LIME : "#2b2630"}" stroke-width="10" stroke-dasharray="${on * 480} 800" opacity="${0.8 + 0.2 * wave(t, 0.9)}"/><g fill="#1c1820"><circle cx="-30" cy="-46" r="5"/><circle cx="30" cy="-46" r="5"/></g>${eye(-38)}${eye(38)}${on > 0.5 ? `<path d="M-18 48q18 14 36 0" fill="none" stroke="${LIME}" stroke-width="6" stroke-linecap="round"/>` : ""}</g>`;
}
export const echo = (t: number) => `${bg("#ffd98a")}<rect y="260" width="480" height="100" fill="#b9793f"/><g transform="translate(240 210)">${puck(t, Math.min(1, (t % 5) / 1.2), 1.15)}</g>`;

export const ham = (t: number) => `${bg("#0b1530")}<circle cx="240" cy="180" r="138" fill="#12306a" stroke="#4f78d8" stroke-width="4"/><g fill="#4fa56f"><path d="M150 120q40-40 76-18t10 62-50 20-36-64zM250 190q50-14 64 26t-40 60-40-50z"/><path d="M270 96q44 0 60 40t-40 10z"/></g>
    ${[0, 1, 2, 3].map((i) => { const p = (t * 0.6 + i / 4) % 1; return `<path d="M${170 + i * 14} ${130 + i * 10}q70-${120 - i * 16} ${130 - i * 6} ${70 + i * 8}" fill="none" stroke="${LIME}" stroke-width="4" stroke-dasharray="26 400" stroke-dashoffset="${-p * 230}"/>`; }).join("")}
    <g transform="translate(84 300)" stroke="${GOLD}" stroke-width="6" fill="none" stroke-linecap="round"><path d="M0 40V-70M-34-70h68M-22-48h44"/>${[0, 1, 2].map((i) => `<path d="M${40 + i * 15}-${84 + i * 8}q${12 + i * 3} 20 0 ${36 + i * 14}" opacity="${0.4 + 0.6 * Math.max(0, wave(t, 1, -i * 0.2))}"/>`).join("")}</g>`;

export const ascii = (t: number) => {
  let s = "";
  for (let y = 0; y < 17; y++) for (let x = 0; x < 34; x++) {
    const dx = (x - 16.5) / 9.2, dy = (y - 8) / 6.2, r = dx * dx + dy * dy, ring = Math.abs((dx * 0.93 + dy * 0.6) ** 2 * 0.26 + (dy - dx * 0.35) ** 2 * 5.5 - 1) < 0.22;
    const ch = r < 1 ? "@#%*+=-:."[Math.min(8, Math.floor((1 - (Math.sqrt(1 - r) * 0.8 + 0.2 * Math.sin(dx * 5 + t * 1.6 + dy * 3))) * 8.5))] : ring ? "~" : rnd(x * 41 + y, 2) > 0.93 ? (wave(t, 2, rnd(x + y * 9, 1) * 2) > 0 ? "+" : ".") : "";
    if (ch) s += `<text x="${8 + x * 14}" y="${28 + y * 20}" fill="${r < 1 ? LIME : ring ? GOLD : "#8d9be0"}">${ch}</text>`;
  }
  return `${bg("#05071a")}<g font-family="monospace" font-weight="700" font-size="21">${s}</g>`;
};

export const orogen = (t: number) => {
  const grow = Math.min(1, (t % 6) / 3);
  const land = [[-70, -40, 60], [50, -60, 44], [30, 50, 66], [-90, 60, 30]];
  return `${bg("#241545")}<clipPath id="orb"><circle cx="240" cy="180" r="140"/></clipPath><circle cx="240" cy="180" r="140" fill="#2f6fb8"/><g clip-path="url(#orb)">${land.map(([x, y, r], i) => { const q = r * (0.35 + 0.75 * grow), cx = 240 + ((x + t * 9 + 170) % 340) - 170, cy = 180 + y; return `<path d="M${cx - q} ${cy}q${q * 0.3}-${q} ${q}-${q * 0.8}t${q} ${q * 0.8}-${q * 0.8} ${q * 0.7}-${q * 1.2}-${q * 0.7}z" fill="#6fae5a" stroke="#d8c27a" stroke-width="5"/><path d="M${cx - q * 0.5} ${cy + 6}l${q * 0.25}-${q * 0.6 * grow} ${q * 0.2} ${q * 0.35 * grow} ${q * 0.25}-${q * 0.7 * grow} ${q * 0.4} ${q * 0.9 * grow}z" fill="#8a6a55"/><path d="M${cx + q * 0.12} ${cy - q * 0.12 * grow}l${q * 0.1}-${q * 0.3 * grow} ${q * 0.12} ${q * 0.3 * grow}z" fill="#fff"/><title>${i}</title>`; }).join("")}</g><circle cx="240" cy="180" r="140" fill="none" ${S(8)}/><path d="M150 100q30-46 80-54" stroke="#fff" stroke-width="9" opacity=".45" fill="none" stroke-linecap="round"/>`;
};

export const roads = (t: number) => `${bg("#8fd0f0")}<circle cx="240" cy="560" r="380" fill="#6fae5a" ${S(8)}/><path d="M60 236l70-96 46 60 60-110 70 100 44-50 76 100" fill="#8a9a6a" ${S(7)}/><circle cx="240" cy="560" r="352" fill="#6fae5a"/><circle cx="240" cy="560" r="330" fill="none" stroke="#4a4550" stroke-width="40"/><circle cx="240" cy="560" r="330" fill="none" stroke="#fff" stroke-width="4" stroke-dasharray="22 20" stroke-dashoffset="${t * 90}"/><g transform="translate(240 ${208 + wave(t, 0.3) * 2}) scale(.55)">${car(t)}</g>`;

/** A small red car, its wheels at y 0. `inside` goes behind the door. */
export const car = (t: number, inside = "") => {
  const wheel = (x: number) => `<g transform="translate(${x} 0) rotate(${t * 400})"><circle r="38" fill="#241c28" ${S(7)}/><circle r="16" fill="#d8d0dc" ${S(4)}/><path d="M0-14v28M-14 0h28" ${S(4)}/></g>`;
  return `${inside}<path d="M-190-20v-62q4-18 30-22l300 0q52 8 58 40v44z" fill="#e2384a" ${S(8)}/><path d="M118-104l-34-74" ${S(10)}/><path d="M-190-54h388" stroke="#fff" stroke-width="9"/><circle cx="184" cy="-70" r="14" fill="#fff6d8" ${S(5)}/>${wheel(-112)}${wheel(118)}`;
};

export const disc = (t: number) => `${bg("#1a1030")}<ellipse cx="240" cy="258" rx="176" ry="66" fill="#c9c2dd" ${S(8)}/><g fill="none" stroke-width="5" opacity=".8">${[150, 122, 94, 66].map((r, i) => `<ellipse cx="240" cy="258" rx="${r}" ry="${r * 0.37}" stroke="${["#f4699f", "#ffc933", "#c6ff4a", "#7fc4e8"][i]}" stroke-dasharray="${70 + i * 20} 60" stroke-dashoffset="${t * 120}"/>`).join("")}</g><ellipse cx="240" cy="258" rx="28" ry="11" fill="#1a1030" ${S(5)}/>
    <path d="M214 256L132 60h216L266 256z" fill="#7fe8ff" opacity=".16"/><g transform="translate(240 130) scale(${Math.cos(t * 1.7)} 1)" fill="none" stroke="#9ff3ff" stroke-width="6" stroke-linejoin="round"><path d="M0-66l58 32v66L0 64l-58-32v-66z"/><path d="M-58-34L0 0l58-34M0 0v64"/></g>`;

export const nano = (t: number) => {
  const k = Math.floor(t / 0.9) % 3;
  const face = [`<g>${Array.from({ length: 12 }, (_, i) => `<rect x="${16 + (i % 3) * 32}" y="${14 + Math.floor(i / 3) * 34}" width="24" height="24" rx="7" fill="${[LIME, PINK, GOLD, "#7fc4e8", ROSE][i % 5]}"/>`).join("")}</g>`, `<g fill="#6aa8ff">${[0, 1, 2].map((i) => `<rect x="${14 + i * 20}" y="${38 + i * 14}" width="52" height="82" rx="6" opacity="${0.5 + i * 0.25}"/>`).join("")}</g>`, `<g fill="#ffe14a"><path d="M60 22l44 34H16z"/><rect x="24" y="64" width="12" height="54"/><rect x="54" y="64" width="12" height="54"/><rect x="84" y="64" width="12" height="54"/><rect x="14" y="122" width="92" height="12"/></g>`][k];
  return `${bg("#ffb9d6")}<g transform="translate(162 24)"><rect width="156" height="312" rx="24" fill="#58c7c0" ${S(8)}/><rect x="18" y="40" width="120" height="196" fill="#101226" ${S(5)}/><g transform="translate(18 62)">${face}</g><circle cx="78" cy="272" r="20" fill="#e9f7f6" ${S(5)}/></g><text class="b" x="400" y="70" font-size="30" fill="${INK}" text-anchor="middle" transform="rotate(12 400 70)">31 g</text>`;
};

/** A browser tab with a small machine living in it. */
export function tab(x: number, y: number, w: number, t: number, busy: number, tone: string, name: string, open = 1) {
  const h = w * 0.66;
  return `<g transform="translate(${x + w / 2} ${y + h / 2}) scale(${open}) translate(${-w / 2} ${-h / 2})"><path d="M0 26q0-26 18-26h${w * 0.42}q18 0 20 26h${w * 0.58 - 38}v${h - 26}H0z" fill="${tone}" ${S(6)}/><rect x="12" y="40" width="${w - 24}" height="${h - 54}" fill="${INK}"/><text class="h" x="16" y="21" font-size="16" font-weight="700" fill="${INK}">${name}</text><circle cx="${w * 0.42 + 4}" cy="14" r="5" fill="${INK}"/>
    <g fill="${busy > 0 ? LIME : "#5a4654"}" transform="translate(${w / 2} ${h * 0.5 + 13 + wave(t, 1.1, x * 0.013 + y * 0.007) * w * 0.012}) scale(${w / 200})">${Math.floor(t * 3 + x * 0.031 + y * 0.017) % 9 === 0 ? `<rect x="-36" y="-14" width="18" height="5"/><rect x="18" y="-14" width="18" height="5"/>` : `<rect x="-35" y="-27" width="16" height="27"/><rect x="19" y="-27" width="16" height="27"/>`}${[0, 1, 2, 3, 4].map((i) => { const k = 5 + 15 * Math.abs(wave(t, 0.62, i * 0.13 + x * 0.011 + y * 0.023)) * busy; return `<rect x="${-31 + i * 13}" y="${22 - k / 2}" width="10" height="${k}"/>`; }).join("")}</g></g>`;
}
export const tabsmall = (t: number) => `${bg("#3a6ad8")}${tab(30, 40, 200, t, 1, "#fff", "node-1")}${tab(250, 40, 200, t, 1, "#ffe3ee", "node-2")}${tab(30, 196, 200, t, 1, "#fff6d8", "node-3")}${tab(250, 196, 200, t, 1, "#e6ffc0", "node-4")}`;

/** One of the people: a commit somebody stayed up for. */
export const person = (t: number) => `<g><path d="M-150 220q0-150 150-150t150 150z" fill="#5a7ad0" ${S(8)}/><path d="M-34 40h68v50q-34 26-68 0z" fill="#c98f6b" ${S(7)}/><path d="M-90-40q0-100 90-100t90 100q0 100-90 100t-90-100z" fill="#dba37e" ${S(8)}/><path d="M-96-50q-20-120 96-120t96 120q-22-50-50-56-60 20-110-6-20 20-32 62z" fill="#4a2f28" ${S(7)}/>
    <g fill="#fff" ${S(5)}><ellipse cx="-34" cy="-30" rx="19" ry="17"/><ellipse cx="34" cy="-30" rx="19" ry="17"/></g><circle cx="-33" cy="-24" r="6" fill="${INK}"/><circle cx="35" cy="-24" r="6" fill="${INK}"/><path d="M-54-${32 - 5 * Math.max(0, wave(t, 2.6))}h40M14-${32 - 5 * Math.max(0, wave(t, 2.6))}h40" ${S(9)}/><path d="M-50-4q16 12 32 0M18-4q16 12 32 0" fill="none" stroke="#a86f50" stroke-width="7" stroke-linecap="round"/><path d="M-20 30h40" ${S(6)}/>
    <g transform="translate(120 130)"><path d="M-34-34h68l-6 80h-56z" fill="#fff" ${S(7)}/><path d="M34-18q34 0 26 26t-30 14" fill="none" ${S(8)}/><g fill="none" stroke="#fff" stroke-width="6" stroke-linecap="round" opacity=".7"><path d="M-12-52q-10-14 0-28t0-28M12-52q-10-14 0-28t0-28" transform="translate(0 ${wave(t, 2) * 4})"/></g></g></g>`;
