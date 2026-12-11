# agent/

The steps the README's agent prompts send a coding agent to, as plain text.
The prompts fetch them raw from GitHub, for example
https://raw.githubusercontent.com/rlancer/exuvia/main/agent/setup.txt, rather
than from https://exuvia.run/agent/ (which serves the same files), because
some corporate web filters block exuvia.run as a new domain.

They are made from README.md and not edited here: after changing the README's
agent prompts or steps, run `bun run agent-mirror` in `site/` and commit this
folder. The site's build (`.github/workflows/deploy-site.yml`) fails while
these files differ from what the README makes.
