# MCP: the agent's tools in your own agent

`exuvia mcp` serves a project's agent tools over the Model Context Protocol,
so Claude Code, Claude Desktop, Cursor or any other MCP client can build and
run pipelines with the model you already use; exuvia needs no API key of its
own. The client gets exactly the tools the built-in agent has (listed under
[The agent](agent.md): nodes, helpers, views, stages, runs, revisions and
tags, parameters, packages, secrets, `docs`, `version` and `report_issue`)
and a `guide` tool. `guide` returns how exuvia works with this project's
parameters, packages and `AGENTS.md`: all of it, or one part with `topic`
(`nodes`, `sql`, `folders`, `tables`, `views`, `params`, `env`, `hub`,
`catalogs`, `timeline`, `email`, `documents`, `history`, `stages`, `exuvia`),
and with `tool` one tool's exact input schema. The server's own instructions,
which a client reads as it connects, are a few lines: what exuvia is, those
topics, and as much of `AGENTS.md` as fits in the 4,096 characters that
clients keep. Each tool carries MCP's `readOnlyHint`: true for those that only
read (`guide`, `list_*`, `read_*`, `query_data`, `search_data`,
`describe_integration`, `describe_catalog`, `browse_catalog`,
`screenshot_view`, `docs`, `version`, `report_issue`, and the hub's
`list_projects`, `list_people`, `list_groups`, `get_group` and
`get_project_sharing`), false for the rest, so a client can let the reads
through without asking you.

```bash
exuvia mcp my-project                                # open the project in this process
exuvia mcp --url http://127.0.0.1:7420               # relay to a running `exuvia serve`, or every project of a hub
exuvia mcp --url http://127.0.0.1:7420/p/my-project  # ...or to one project of a hub
```

Add it to Claude Code (or any client's MCP config) with `uvx`, so nothing
has to be installed first:

```bash
claude mcp add exuvia -- uvx exuvia mcp /path/to/my-project
```

```json
{"mcpServers": {"exuvia": {"command": "uvx", "args": ["exuvia", "mcp", "/path/to/my-project"]}}}
```

With pipx the command is `pipx run exuvia mcp ...`, or plain `exuvia mcp ...`
after `pipx install exuvia`. (Older commands with `exuvia[mcp]` still work:
the MCP SDK used to be an extra and is now always installed.) To have your agent
install exuvia and add the server itself, see
[Set up with your agent](agent-setup.md).

**Fewer tokens: the compact list.** Every tool's schema is some 10,000
tokens. Claude Code looks tools up as it needs them, so there the full list
costs little and is the better choice. A client that puts every schema in
each request can ask for a compact list instead: the tools nearly every task
uses (nodes, runs, queries, `guide` and `docs`) as they are, and the rest
behind two tools, `read` (changes nothing) and `write`, which list the
others with their arguments. It is `--compact` on the command line and
`?mode=compact` at the end of an HTTP address:

```bash
exuvia mcp --compact my-project
```

```json
{"mcpServers": {"exuvia": {"type": "http", "url": "https://hub.example.com/mcp?mode=compact", "headers": {"Authorization": "Bearer exv_..."}}}}
```

It does everything the full list does. What it gives up is the client's own
view of each tool: a client that asks before a call shows `write`, not
`delete_view`, and allowing `write` once allows everything under it.

**Which mode.** With a directory, `exuvia mcp` opens the project itself and
needs nothing else running; its schedules don't fire (that is `exuvia serve`'s
job; set `EXUVIA_SCHEDULER=internal` to have them fire anyway), and
`--executor` runs nodes remotely as with `serve`. The directory must already
be a project (`exuvia init` makes one). While `exuvia serve` has the project
open, use `--url` instead: the server stays the only process that owns the
project, its UI shows every change and run as it happens, and the tools reach
it through `POST /api/tools/{name}`. `EXUVIA_API_TOKEN` is sent as a bearer
token when set; `EXUVIA_API_TOKEN_FILE` (a path; `~` is your home directory)
keeps the token itself out of the MCP client's configuration. A server with
`EXUVIA_AUTH=headers` turns away callers without the sign-in proxy's headers:
there, each person's own agent token goes in `EXUVIA_API_TOKEN` (see "Agent
tokens" under [auth](deploying.md#schedules-auth-and-settings)), and the agent works as
them.

**Over HTTP, with nothing installed.** `exuvia serve` and `exuvia hub` are
MCP servers themselves, over Streamable HTTP: a client needs only the
address. `<hub>/mcp` serves every project on a hub (the tools described
under "A whole hub" below), `<hub>/p/<project>/mcp` just that one, and
`<server>/mcp` an `exuvia serve`'s project. The tools run in the server, as
`POST /api/tools/{name}` does, behind the same auth as the API: send the
API token or your agent token as `Authorization: Bearer`, and the agent
works as you. The hub's **Connect an agent** writes these commands out with
your token in them:

```bash
claude mcp add --transport http --scope user exuvia https://hub.example.com/mcp --header "Authorization: Bearer exv_..."
uvx exuvia@latest setup codex --url https://hub.example.com
```

```json
{"mcpServers": {"exuvia": {"type": "http", "url": "https://hub.example.com/mcp", "headers": {"Authorization": "Bearer exv_..."}}}}
```

For Codex over HTTP, `exuvia setup codex` stores the token in your OS
credential store (Windows Credential Manager, macOS Keychain, or Linux
keyring/private file) keyed to the hub's origin and writes an
`http_headers_helper` entry (`exuvia mcp-headers`) into
`~/.codex/config.toml` (removing any legacy `bearer_token_env_var`). Re-run
it to rotate the token while Codex is running: Codex refreshes headers on
401/403 without restarting. For automation or older Codex builds,
`codex mcp add exuvia --url https://hub.example.com/mcp --bearer-token-env-var EXUVIA_API_TOKEN`
still works — fully quit and relaunch Codex from an updated environment
whenever `EXUVIA_API_TOKEN` changes. Behind a sign-in proxy, the proxy has to let `/mcp` and
`/p/<project>/mcp` through without signing in (see "Agent tokens" under
[auth](deploying.md#schedules-auth-and-settings)). The endpoint is stateless: every
request stands alone, so any replica can answer it. It can't ask the client
anything back, so when the agent asks for a secret (`request_secret`) or
proposes a change to a variable (`request_env`), the link to set or approve
it comes in the tool's answer rather than as a prompt in the client (see [When the agent needs a key](environment.md#when-the-agent-needs-a-key)). The links the endpoint
gives the agent (the hub's address, a project's workbench, where to set a
secret) start at `EXUVIA_PUBLIC_URL` when it is set; otherwise at the
address the client used, as a TLS proxy names it in `X-Forwarded-Proto` and
`X-Forwarded-Host`. Behind a proxy that speaks plain http to exuvia and
drops those headers, set `EXUVIA_PUBLIC_URL`. On an unauthenticated loopback server
(the default `--host 127.0.0.1`), `/mcp` validates the `Host` and `Origin` headers
against loopback addresses (plus `EXUVIA_PUBLIC_URL` and `EXUVIA_CORS_ORIGINS` when
set) to block DNS-rebinding and cross-origin browser requests. `exuvia mcp --url` (the
local relay, below) still works, and is how a client reads the shared API
token from a file (`EXUVIA_API_TOKEN_FILE`).

**A whole hub.** Given a hub's own address (its `/healthz` says `"mode":
"hub"`), `exuvia mcp --url` serves every project on it: `list_projects`,
`create_project`, `fork_project` (a [copy](hub.md#copying-a-project) of one you
can open), `export_project` (a link to its export, for `create_project`'s
`from_export` on another hub or a backup; see "To another hub: export and
import"), and each project tool with a required `project` argument
(the project's id); `guide` with `project` returns that project's
instructions, and without it describes the hub and lists its projects.
`docs` and `version` are about exuvia rather than a project, so they take no
`project`. One
MCP server then covers all of them, including ones created later.

The agent can also organize the hub, as the person its token signs in as and
with the same checks as the hub's own pages: `list_groups`, `get_group`,
`create_group`, `update_group` (rename it or hand it over), `delete_group`
and `set_group_member` for [groups](hub.md#groups-shared-access-and-secrets);
`set_project_group` to put a project in a group, move it or take it out
(`create_project` takes a `group` too); and `get_project_sharing`,
`set_project_member` and `set_project_access` for [sharing a
project](hub.md#sharing-projects), with `list_people` to find someone's user id.
A role of `none` takes someone off. The hub's `/mcp` endpoint has them, and
so does `exuvia mcp --url` given the hub's address. On a hub where people sign
in, the account menu's **Connect an agent…** writes this setup out with your
own agent token already in it (on a hub without sign-in, **Connect agent** is
in the home page's top bar). For an agent that should
see only one project, give `<hub>/p/<project>` instead.

**Confirming the project.** An agent connected to a whole hub picks the
project itself, so before its first change to one it has to say which
project that is. Reading needs nothing, but the first call that would change
a project (writing, deleting or running anything in it, or its group or
sharing) is refused with `CONFIRM_PROJECT` and the project's name, id and
workbench link. Nothing changes. The agent tells you that project and asks
whether it is the one you mean, and once you say yes it calls
`confirm_project` with it. To work across a specific set of projects in one
step (for example, rerunning checks after an upgrade), the agent shows each
project's name, id and link together, lets you narrow the list, and calls
`confirm_projects` with only the explicit ids you approved (no wildcards or
implicit selection of every project). Neither tool is marked read-only, so a
client that asks before such calls asks you too. Each confirmed project keeps
its own 30-minute inactivity timer—activity in one does not extend another—and
normal permission checks still apply on every call. A project the agent made
itself (`create_project`,
`fork_project`) needs none. The local relay keeps confirmations for its one
session. The hub's `/mcp` is stateless, so it keeps one list per person, in
the process. An endpoint bound to one project (`<hub>/p/<project>/mcp`,
`exuvia serve`, `exuvia mcp DIR`) asks nothing, and neither does
`exuvia tool`: each of its commands is a process of its own and names its
project.

**The workbench lights up while an agent works.** Every call from an MCP
client (or `exuvia tool`) shows in that project's workbench as it happens.
A glow runs around the window, and a pill at its foot says whose agent is
working in which project and what it is doing ("Writing prices",
"Running forecast"). An "Agent working" badge pulses beside the project's
name, the tab's title starts with ●, and each node a call is on flashes on
the canvas. The hub's list of projects marks each project an agent is
working in. The agent counts as working while a call goes on and for 20
seconds after its last one, while its model thinks. A tab opened mid-work
sees it at once. The state goes out on the project's event stream as
`agent_work` (`GET /api/events`), and the hub's `GET /api/working` lists the
projects you can open that an agent is in. Like presence, it lives in the
process and is never written anywhere.

This needs exuvia 0.3.11 or newer on the agent's machine, so the hub's
commands say `uvx exuvia@latest`: a plain `uvx exuvia` runs the `exuvia`
installed with `uv tool install` when there is one, however old. An older
exuvia given a hub's address doesn't start, and says to upgrade
(`uv tool upgrade exuvia` or `pipx upgrade exuvia`).

Code the client changes is recorded with the origin `mcp`, and nodes it runs
with the trigger `mcp`, so the history shows which changes came from your
agent. A tool that fails returns its error (a traceback's last lines, an
invalid input) as the tool result, for the model to read and fix.

**Docs.** The `guide` covers building in a project; for everything else
(the `exuvia` command line, updating exuvia, deploying a hub, auth and agent
tokens, package indexes, executors, the HTTP API, setting up MCP itself) the
agent has a `docs` tool. It reads these docs
as the installed version ships them, so the answer matches the exuvia that is
running and needs no network: with no input it returns the table of
contents, with `topic` one section (`Kerberos`, `Deploying > Kerberos` or an
anchor such as `#kerberos`; a section too long to send at once comes back as
its opening and a list of its subsections), and with `query` the passages
that best match some words. The agent's instructions tell it to look there
rather than answer such questions from memory. Clients that can fetch web
pages also have [llms.txt](https://exuvia.run/llms.txt), which
describes the latest release.

**Version.** The `version` tool tells the agent which exuvia is running, how
it was installed, whether a newer release is out and the command that
updates it (see [Updating exuvia](command-line.md#updating-exuvia)), so it can update
exuvia when you ask without a separate skill. Through `exuvia mcp --url` it
answers for both the server and the `exuvia` on your machine. The agent
updates nothing unless you ask.

**Reporting problems.** When the problem is exuvia's rather than your
project's (a tool fails on valid input, the instructions are wrong or
unclear, something you need is missing), your agent can say so with the
`report_issue` tool. It takes a `title`, the `details` (what it did, the exact
error, what it expected) and a `kind` (`bug`, `idea` or `feedback`), and it
**sends nothing**: it returns a draft issue, with the exuvia, Python and OS
versions added, and a link that opens it prefilled at
[github.com/rlancer/exuvia/issues](https://github.com/rlancer/exuvia/issues).
You read it and press Submit, or tell the agent to file it with `gh`. The
agent's instructions ask it to offer this whenever exuvia is at fault, and to
leave secrets and your data out. Issues from anyone are welcome, with or
without an agent.

## Without MCP: a skill and the command line

A coding agent with a shell needs no MCP server. `exuvia setup` with `--cli`
writes a short skill into the repository, which the agent reads only when a
task is about exuvia:

```bash
uvx exuvia@latest setup claude --cli                                     # the project in this folder
uvx exuvia@latest setup codex --cli --url https://hub.example.com/p/research   # one on a server or a hub
```

Claude Code's goes to `.claude/skills/exuvia/SKILL.md`; Codex's and
Antigravity's to `.agents/skills/exuvia/SKILL.md`. `--dir` names another
repository. With `--url` the commands read the token from `EXUVIA_API_TOKEN`
(or `EXUVIA_API_TOKEN_FILE`), which the skill names and never holds.

The skill does not repeat what exuvia can say itself, so there is little in
it to go out of date: it names the commands, and `exuvia tool guide -a
topic=views` and `exuvia tool <name> --schema` answer from the exuvia they
reach. When a newer exuvia would write the skill differently, `exuvia tool
guide` says so and gives the command that rewrites it. Your own edits to the
file don't count as out of date, but rewriting it replaces them.

## When MCP doesn't connect

Some setups never get an MCP connection working: a client without MCP, a
remote MCP connector that a corporate network blocks, a proxy that inspects
HTTPS and breaks the client's own connection. Any agent that can run shell
commands can still use every tool, one command per call, with `exuvia tool`:

```bash
export EXUVIA_URL=https://hub.example.com/p/research   # or http://127.0.0.1:7420, or a whole hub
export EXUVIA_API_TOKEN_FILE=~/.exuvia-token          # or EXUVIA_API_TOKEN=exv_...
exuvia tool                                           # list the tools
exuvia tool guide                                     # how to work in this project: read it first
exuvia tool guide -a topic=views                      # ...or the part your task needs
exuvia tool run_node --schema                         # a tool's description and input schema
exuvia tool run_node -a name=prices -a wait_seconds=120
echo '{"name": "x", "kind": "sql", "source": "select 1"}' | exuvia tool write_node -
```

The input is a JSON object (an argument, or `-` for stdin), and each
`-a KEY=VALUE` sets one field: `VALUE` is read as JSON when it is JSON (`42`,
`true`, `{"as_of": "2026-03-02"}`) and as text otherwise. The tool's answer
goes to stdout. A tool that fails prints its error to stderr and exits 1;
an exuvia that cannot be reached, or that turns the token away, exits 2,
with what to check. `--json`
prints `{"ok", "text"}` instead. `--url` can stand in for `EXUVIA_URL`;
with neither, `exuvia tool` opens the project in the current folder (or
`--project DIR`) itself, as `exuvia mcp DIR` does. On a whole hub, each
project tool takes `-a project=<id>`, as over MCP. Calls are recorded with
the origin `mcp`.

Each call is an ordinary HTTPS request (`POST …/api/tools/{name}`, the same
route the relay uses), so it works wherever `curl` does. `exuvia tool`,
`exuvia mcp --url` and the other commands that call a server (`push`,
`cancel`, `mirror`, `env --url`) work behind a corporate proxy:

- They use `HTTPS_PROXY`, `HTTP_PROXY`, `ALL_PROXY` and `NO_PROXY` as set.
- An exuvia on this machine (`localhost`, `127.0.0.1`, `::1`) is reached
  directly, never through the proxy, even when `NO_PROXY` leaves it out.
- TLS is checked against the operating system's trust store, which is where
  IT installs the certificate of a proxy that inspects HTTPS. Set
  `SSL_CERT_FILE` to a PEM bundle to use that instead.
- When a server cannot be reached, the error names the proxy in use (without
  its password), or says that the certificate was not trusted.
- A reverse proxy in front of a hub that passes on only some paths: each
  command's row in the [command line reference](command-line.md) names the
  routes it calls under `--url` (`mirror` only reads three). `exuvia tool`
  and `exuvia mcp --url` reach every tool, so they need the whole of
  `<url>/api/`, and on a hub's own address its `/healthz` too.

To tell an agent about it, add a line like this to its instructions
(`AGENTS.md`, `CLAUDE.md`): *"exuvia's tools: run `uvx exuvia@latest tool
guide` first, then `uvx exuvia@latest tool <name> -a key=value`;
`uvx exuvia@latest tool` lists them. EXUVIA_URL and EXUVIA_API_TOKEN_FILE
are set."*

**Antigravity (local and Remote Agents).** Local Antigravity (App, CLI, IDE)
reads `~/.gemini/config/mcp_config.json`; run `uvx exuvia@latest setup
antigravity --url <hub>` (with `--token` / `EXUVIA_API_TOKEN` for direct
`serverUrl`, or `--token-file` for the local relay) to merge the `exuvia`
entry without printing secrets. Antigravity Remote Agents ignore repo-scoped
`.agents/mcp_config.json` and auto-load `.agents/skills/` instead: run
`uvx exuvia@latest setup antigravity --cloud --url <hub>` in your repository
to scaffold `.agents/skills/exuvia/SKILL.md`, and add a **Network secret** in
Antigravity Project Settings → Environment (`Env var`: `EXUVIA_API_TOKEN`,
`Allowed host`: the hub's host, `Auth`: `Bearer`, `Value`: your `exv_...`
agent token). If `Allowed host` points to another hostname, the proxy sends an
unswapped placeholder and exuvia returns a 401 pointing to the host it expects.

**Claude Code cloud sessions (claude.ai/code).** `claude mcp add --scope user`
saves the server in Claude Code's settings on your own computer, which cloud
sessions don't see. A cloud session reads the repository's committed
`.mcp.json` instead (a claude.ai connector would need OAuth sign-in on `/mcp`,
which exuvia doesn't offer yet), so the secret comes from the cloud
environment, never from the file. In your repository run
`uvx exuvia@latest setup claude --cloud --url <hub or project>`: it writes or
merges `.mcp.json` with

```json
{"mcpServers": {"exuvia": {"type": "http",
  "url": "https://exuvia.example.com/mcp",
  "headers": {"Authorization": "Bearer ${EXUVIA_API_TOKEN:-}"}}}}
```

adds `"enabledMcpjsonServers": ["exuvia"]` to `.claude/settings.json` when the
repository has one (so sessions use the server without asking), and prints
what is left: in claude.ai/code open the environment menu, choose **Edit**,
add the environment variable `EXUVIA_API_TOKEN` set to an `exv_...` value
from Connect an agent, commit `.mcp.json`, and start a new session (servers
are read when a session starts). The hub's Connect dialog has the same file
and steps under **Claude Code** → **Cloud**. `--env-var` names another variable,
`--name` another server name, and `--check` verifies the connection.

- **One `exv_...` just for cloud sessions.** Anyone who uses a cloud
  environment, and every command run in its sessions, can read its
  environment variables. Make a separate one for it (named e.g. "Claude Code
  cloud"), so you can revoke it on its own.
- **An environment variable, not a network secret.** It isn't confirmed that
  Claude Code's own connection to an MCP server goes through the proxy that
  adds network secrets.
- **"No token was sent".** When the variable isn't set, `${EXUVIA_API_TOKEN:-}`
  expands to nothing and Claude Code sends an empty `Authorization: Bearer`;
  exuvia answers 401 *"No token was sent (Authorization: Bearer was empty).
  Is EXUVIA_API_TOKEN set in this environment?"* (or names the literal
  `${...}` when a client doesn't expand it). Set the variable and start a new
  session.
