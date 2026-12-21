export const products = {
  pipelines: "Data pipelines",
  apps: "Data apps and views",
  ai: "AI agents and MCP",
  storage: "Storage and history",
  teams: "Teams and deployment",
};

export const examples = {
  "climate-warming": "Global climate warming",
  "nyc-taxi": "NYC taxi geo explorer",
  markets: "Market volatility monitor",
  operations: "Operations dashboard",
  review: "AI document review",
  briefing: "Daily briefing",
  quality: "Data quality monitor",
};

type Menu = { label: string; links: [string, string][] };
export const menus: Menu[] = [
  {
    label: "Product",
    links: [
      ["Platform overview", "/product/"],
      ...Object.entries(products).map(([slug, name]): [string, string] => [name, `/product/${slug}/`]),
      ["All features", "/features/"],
    ],
  },
  {
    label: "Use cases",
    links: [
      ["All examples", "/examples/"],
      ["Live climate demo", "/demos/climate-warming/"],
      ["Live NYC taxi demo", "/demos/nyc-taxi/"],
      ...Object.entries(examples).map(([slug, name]): [string, string] => [name, `/examples/${slug}/`]),
    ],
  },
  {
    label: "Resources",
    links: [
      ["Video tutorials", "/docs/videos/"],
      ["Compare exuvia", "/compare/"],
      ["Set up with an agent", "/get-started/#agent-setup"],
      ["Changelog", "/changelog/"],
      ["About exuvia", "/about/"],
      ["Contact", "/contact/"],
    ],
  },
];
