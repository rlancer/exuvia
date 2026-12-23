// The soccer example's graph as the home page's story draws it: where each
// node stands, and what it reads. Rows and descriptions are the project's.

export const CARD = { w: 212, h: 78 };

export type Node = { name: string; title?: string; kind: "sql" | "py" | "view"; x: number; y: number; rows: string; about: string };

export const NODES: Node[] = [
  { name: "matches", kind: "sql", x: 300, y: 0, rows: "50,093 rows", about: "Every full international" },
  { name: "scorelines", kind: "sql", x: 40, y: 142, rows: "1,003 rows", about: "How often each score happened" },
  { name: "ratings", kind: "py", x: 430, y: 142, rows: "50,093 rows", about: "An Elo rating after every match" },
  { name: "teams", kind: "sql", x: 210, y: 284, rows: "337 rows", about: "Each team’s whole record" },
  { name: "world_cup", kind: "sql", x: 600, y: 284, rows: "1,068 rows", about: "Every World Cup match" },
  { name: "match_pack", kind: "py", x: 60, y: 426, rows: "1 row", about: "All the matches, packed" },
  { name: "number_one", kind: "py", x: 400, y: 426, rows: "183 rows", about: "Every spell at the top" },
  { name: "number_one_days", kind: "sql", x: 520, y: 584, rows: "15 rows", about: "Days at number one, by team" },
  { name: "board", title: "Best in the world", kind: "view", x: 330, y: 742, rows: "reads 2 nodes", about: "A React app" },
];

export const EDGES: [from: string, to: string][] = [
  ["matches", "scorelines"],
  ["matches", "ratings"],
  ["matches", "teams"],
  ["matches", "world_cup"],
  ["matches", "match_pack"],
  ["ratings", "teams"],
  ["ratings", "world_cup"],
  ["ratings", "match_pack"],
  ["ratings", "number_one"],
  ["teams", "match_pack"],
  ["number_one", "number_one_days"],
  ["number_one", "board"],
  ["number_one_days", "board"],
];
