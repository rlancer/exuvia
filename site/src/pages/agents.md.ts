import type { APIRoute } from "astro";
import { DEPLOY_TARGETS, agentFiles } from "../lib/docs";
import { absolute } from "../lib/paths";
import { GITHUB, RAW, SUMMARY } from "../lib/project";

// /agents.md: one address to give a coding agent ("fetch exuvia.run/agents.md
// to get set up"). It has the setup steps themselves, the same text as
// /agent/setup.txt (docs/agent-setup.md), and says where to go for a hub or
// for the docs. public/_redirects sends /AGENTS.md and /agents here.
export const GET: APIRoute = () => {
  const setup = agentFiles().find((file) => file.path === "/agent/setup.txt")!;
  const body = [
    "# exuvia, for coding agents",
    `> ${SUMMARY}`,
    [
      "If your fetch tool gave you a summary of this page, read it again with",
      `\`curl -fsSL ${absolute("/agents.md")}\`: the commands matter word for word.`,
    ].join("\n"),
    [
      "What were you asked for?",
      "",
      "- To set exuvia up, and nothing more specific: follow the steps under \"Set up on this machine\".",
      "- To run it on a server or for a team (a hub): find out which of these it goes on (ask, unless you were told),",
      "  fetch that file with curl and follow its steps instead. They need a hostname for the hub: ask for that too.",
      ...DEPLOY_TARGETS.map((t) => `  - ${t.name}: ${absolute(`/agent/deploy/${t.id}.txt`)}`),
      `- To use or explain it: ${absolute("/llms.txt")} lists every docs page as Markdown.`,
    ].join("\n"),
    `## Set up on this machine\n\nIn these steps, "me" is the person you are working for.\n\n${setup.text.trimEnd()}`,
    [
      "## Links",
      "",
      `- Source code: ${GITHUB}`,
      `- These setup steps on GitHub: ${RAW}/agent/setup.txt`,
      `- Every docs page in one file: ${absolute("/llms-full.txt")}`,
    ].join("\n"),
  ];
  return new Response(body.join("\n\n") + "\n", { headers: { "Content-Type": "text/markdown; charset=utf-8" } });
};
