# agent/

The steps the README's agent prompts send a coding agent to, as plain text:
the same files as https://exuvia.run/agent/, for networks that block that
site. Fetch them raw, for example
https://raw.githubusercontent.com/rlancer/exuvia/main/agent/setup.txt.

They are made from README.md and not edited here: after changing the README's
agent prompts or steps, run `bun run agent-mirror` in `site/` and commit this
folder. The site's build (`.github/workflows/deploy-site.yml`) fails while
these files differ from what the README makes.
