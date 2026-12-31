// Where exuvia lives off this site, and the one-line description that
// introduces it to readers and agents who arrive without context.

export const GITHUB = "https://github.com/rlancer/exuvia";
/** The site in production. */
export const SITE = "https://exuvia.run";
export const PYPI = "https://pypi.org/project/exuvia/";
/**
 * The repository's files as served raw from main. The deploy prompt, and the
 * setup prompt for a network that blocks this site (as some corporate web
 * filters do a new domain), send agents to the agent files here (agent/ in the
 * repository). The setup prompt everyone sees names /agents.md.
 */
export const RAW = "https://raw.githubusercontent.com/rlancer/exuvia/main";

export const SUMMARY =
  "exuvia is an open-source AI data app development platform: plain Python and SQL pipelines, " +
  "stored Parquet outputs, React views served as standalone apps, and AI agents that build and test them alongside you.";

/** Where a security problem is reported privately: GitHub's private vulnerability reporting. */
export const ADVISORY = `${GITHUB}/security/advisories/new`;
