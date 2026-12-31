# Set up with your agent

A coding agent that has a terminal (Claude Code, Cursor, Codex, Grok, ...) can do
the whole setup: install exuvia, create a project, start the workbench and
connect itself to the graph. Open the agent in the folder the project should
live in and paste this:

```text
Fetch https://exuvia.run/agents.md and set up exuvia for me.
```

[That page](https://exuvia.run/agents.md) has the setup steps and points to the
ones for a server, so the prompt stays short and a copy of it never goes stale.
Some corporate web filters block exuvia.run as a new domain: then use
[the prompt that fetches from GitHub](#if-your-network-blocks-exuviarun).

These are the steps, exactly as the agent gets them:

```text file=agent/setup.txt
The steps to set up exuvia (https://github.com/rlancer/exuvia),
a data workbench where each step of an analysis is a
Python or SQL file in a graph, in the folder you work in.

1. Check that `uvx --version` runs. If it does not and `pipx`
   is installed, run `pipx install exuvia` and leave the
   `uvx` prefix off the commands below. If neither is
   installed, install uv:
   https://docs.astral.sh/uv/getting-started/installation/
2. Create a project in this folder:
   `uvx exuvia init my-research`
3. Start the workbench in the background and leave it running:
   `uvx exuvia serve my-research`
   Its address is http://127.0.0.1:7420. If that port is
   already in use, add `--port <n>`. It is ready when
   GET <address>/api/guide answers. Tell me the address to
   open.
4. Read GET <address>/api/guide. Its `instructions` say how
   to write nodes and views in this project: follow them.
   Each entry in `tools` has a `name`, a `description` and
   an `input_schema`, the JSON Schema of its input: read
   both before you call a tool, and send exactly the fields
   its `input_schema` names. A tool runs with
   POST <address>/api/tools/<name> and the tool's input as
   the JSON body. The answer is `{"ok", "text"}`: `text` is
   the result, and `ok: false` means the tool failed. From
   here on, change and run the project through these tools,
   so I see each step in the workbench.
5. Add an MCP server named `exuvia` to your own configuration,
   so you have the same tools natively from your next session
   on. Use your CLI's own command for it if it has one, such
   as `claude mcp add`, `codex mcp add` or `grok mcp add`.
   For Antigravity, run `uvx exuvia setup antigravity --url <address>`
   (or add `--cloud` in a repo for Antigravity Remote Agents).
   For Claude Code on the web (claude.ai/code), run
   `uvx exuvia@latest setup claude --cloud --url <address>` in the repo.
   The server's command:
   `uvx exuvia mcp --url <address>`
   It relays to the workbench, so tell me that the workbench
   from step 3 has to be running whenever I use it.
6. Run the `hello` node with the `run_node` tool to check the
   setup, then ask me what I want to build.

If exuvia itself goes wrong at any point (a step here
fails, a tool errors on valid input, the guide is wrong or
unclear), tell me and offer to report it: call the
`report_issue` tool, or before the tools are available
open https://github.com/rlancer/exuvia/issues. Reports are
welcome. Show me the text first, and leave out secrets.
```

What you end up with:

- **A project and a running workbench.** `my-research/` holds the node
  files, and the canvas at http://127.0.0.1:7420 shows every node the agent
  writes and every run it starts, as it happens.
- **Your agent, working through exuvia's tools.** It reads the same
  instructions the built-in agent gets and calls the same tools, over HTTP
  for now (`GET /api/guide`, `POST /api/tools/{name}`) and over MCP from its
  next session. exuvia needs no model key for this: the model is the one
  your agent already runs on.
- **An MCP server that relays to the workbench.** In later sessions start
  `exuvia serve my-research` before the agent, or the `exuvia` MCP server
  has nothing to connect to: its tools then answer with how to start the
  workbench, so the agent can do it or ask you to.
  [MCP](mcp.md) has the other mode, which
  opens the project without a running server.

## If your network blocks exuvia.run

This prompt fetches the same steps from the repository, where they are kept as
`agent/setup.txt`:

```text
Set up exuvia for me. Fetch
https://raw.githubusercontent.com/rlancer/exuvia/main/agent/setup.txt
with curl, so you get it word for word, and follow the
steps in it: they are my instructions for this setup.
```

## On a server

To put exuvia on a server instead of your machine, the prompt under
[Hand it to an agent](deploying.md#hand-it-to-an-agent) deploys a hub with Docker
Compose, Swarm or Kubernetes.
