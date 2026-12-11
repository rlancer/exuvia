// Where exuvia lives off this site, and the one-line description that
// introduces it to readers and agents who arrive without context.

export const GITHUB = "https://github.com/rlancer/exuvia";
/** The site in production. */
export const SITE = "https://exuvia.run";
export const PYPI = "https://pypi.org/project/exuvia/";
/**
 * The repository's files as served raw from main. The README prompts send
 * agents to the agent files here (agent/ in the repository) rather than to
 * this site, which some corporate web filters block as a new domain.
 */
export const RAW = "https://raw.githubusercontent.com/rlancer/exuvia/main";

export const SUMMARY =
  "exuvia turns an analysis into a graph of plain Python and SQL files, with per-node schedules, " +
  "stored outputs and an AI agent that works on the graph with you.";

/** Where a security problem is reported privately: GitHub's private vulnerability reporting. */
export const ADVISORY = `${GITHUB}/security/advisories/new`;
