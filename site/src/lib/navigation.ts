export const products = {
  pipelines: "Data pipelines",
  apps: "Data apps and views",
  documents: "Documents and search",
  ai: "AI agents and MCP",
  storage: "Storage and history",
  teams: "Teams and deployment",
};

export const examples = {
  "climate-warming": "Global climate warming",
  "world-soccer": "International soccer since 1872",
  satellites: "Everything in orbit since 1957",
  "nyc-taxi": "New York, drawn by its cabs",
  "sec-research": "What could go wrong: 10-K risk factors",
  "inflation-forecast": "Wall Street or Kalshi?",
  "privacy-laws": "State privacy laws",
  slopdex: "The Sloppies",
};

type Menu = { label: string; links: [string, string][] };
export const menus: Menu[] = [
  {
    label: "Product",
    links: [
      ["Platform overview", "/product/"],
      ...Object.entries(products).map(([slug, name]): [string, string] => [name, `/product/${slug}/`]),
      ["Move an app to a hub", "/product/teams/#move"],
      ["Deploy without a server", "/docs/deploy-free/"],
      ["All features", "/features/"],
    ],
  },
  {
    label: "Examples",
    links: [
      ["All examples", "/examples/"],
      ...Object.entries(examples).map(([slug, name]): [string, string] => [name, `/examples/${slug}/`]),
    ],
  },
  {
    label: "Resources",
    links: [
      ["Video tutorials", "/docs/videos/"],
      ["Compare exuvia", "/compare/"],
      ["Set up with your agent", "/get-started/#agent-setup"],
      ["Changelog", "/changelog/"],
      ["About exuvia", "/about/"],
      ["Built on", "/built-on/"],
      ["Contact", "/contact/"],
    ],
  },
];
