/** What each team wears: the shirt and its trim. Teams that play in the color of the grass get their second color first. */
const SHIRTS: Record<string, [string, string]> = {
  Algeria: ["#f4f7ee", "#0b6b3a"],
  Argentina: ["#7cc0ee", "#ffffff"],
  Australia: ["#ffc72c", "#0a4a34"],
  Austria: ["#d7232e", "#ffffff"],
  Belgium: ["#c8102e", "#ffd100"],
  Brazil: ["#ffdf1b", "#1c4fa8"],
  Bulgaria: ["#f4f7ee", "#c0202c"],
  Cameroon: ["#ffcd00", "#b3122a"],
  Canada: ["#d52b1e", "#ffffff"],
  Chile: ["#d3202f", "#123a8c"],
  China: ["#d8232a", "#ffde00"],
  Colombia: ["#fcd116", "#12337a"],
  "Costa Rica": ["#ce1126", "#1d3c8f"],
  Croatia: ["#f4f7ee", "#d5202a"],
  Czechoslovakia: ["#c91d2e", "#ffffff"],
  "Czech Republic": ["#c91d2e", "#ffffff"],
  Denmark: ["#c8102e", "#ffffff"],
  Ecuador: ["#ffdd00", "#12337a"],
  Egypt: ["#c8102e", "#111111"],
  England: ["#ffffff", "#1b2c5c"],
  Finland: ["#f4f7ee", "#1d4fa0"],
  France: ["#24439c", "#ffffff"],
  Germany: ["#ffffff", "#111111"],
  Ghana: ["#f4f7ee", "#111111"],
  Greece: ["#1468b8", "#ffffff"],
  Honduras: ["#f4f7ee", "#2a7bd0"],
  Hungary: ["#b3202c", "#ffffff"],
  Iceland: ["#1a4fa3", "#ffffff"],
  Iran: ["#f4f7ee", "#c8102e"],
  Iraq: ["#f4f7ee", "#111111"],
  Italy: ["#1768c4", "#ffffff"],
  "Ivory Coast": ["#ff8a1f", "#ffffff"],
  Jamaica: ["#ffd100", "#111111"],
  Japan: ["#1f3fae", "#ffffff"],
  Mexico: ["#f4f7ee", "#8c1230"],
  Morocco: ["#c1272d", "#0b5a35"],
  Netherlands: ["#ff7a1a", "#111111"],
  "New Zealand": ["#ffffff", "#111111"],
  Nigeria: ["#f4f7ee", "#0a5c36"],
  "North Korea": ["#d3202f", "#ffffff"],
  "Northern Ireland": ["#f4f7ee", "#0a5c36"],
  Norway: ["#c8202f", "#12285c"],
  Panama: ["#d3202f", "#ffffff"],
  Paraguay: ["#d52b1e", "#ffffff"],
  Peru: ["#ffffff", "#d3202f"],
  Poland: ["#ffffff", "#d3202f"],
  Portugal: ["#b5152b", "#f3d13a"],
  Qatar: ["#7d1538", "#ffffff"],
  "Republic of Ireland": ["#ff9f3d", "#ffffff"],
  Romania: ["#ffd400", "#c8202f"],
  Russia: ["#c42b2b", "#ffffff"],
  "Saudi Arabia": ["#f4f7ee", "#0a5c36"],
  Scotland: ["#17214d", "#ffffff"],
  Senegal: ["#ffffff", "#0a5c36"],
  Serbia: ["#b8202e", "#ffffff"],
  Slovakia: ["#2456b0", "#ffffff"],
  "South Africa": ["#ffc61e", "#0a5c36"],
  "South Korea": ["#e0263c", "#111111"],
  Spain: ["#c8102e", "#ffc400"],
  Sweden: ["#ffd21f", "#1759a8"],
  Switzerland: ["#dc1f26", "#ffffff"],
  Tunisia: ["#ffffff", "#d3202f"],
  Turkey: ["#d81e2c", "#ffffff"],
  Ukraine: ["#ffd800", "#1f5fc0"],
  "United States": ["#2647a0", "#ffffff"],
  Uruguay: ["#5fb2ea", "#111111"],
  Wales: ["#cf2030", "#ffffff"],
  Yugoslavia: ["#2350a8", "#ffffff"],
};
const PLAIN: [string, string] = ["#e9efdf", "#163d26"];

export const shirt = (team: string): [string, string] => SHIRTS[team] ?? PLAIN;

/** Black or white, whichever reads better on a color. */
export function inkOn(hex: string): string {
  const [r, g, b] = rgb(hex).map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.3 ? "#0c1f14" : "#ffffff";
}
export function rgb(hex: string): [number, number, number] {
  const n = parseInt(hex.slice(1), 16);
  return [(n >> 16) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255];
}
