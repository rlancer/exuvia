# exuvia

**An open-source AI data app development platform.**

Your coding agent builds the internal data apps your team needs, and exuvia
runs them: on a schedule, behind your own sign-in, on your own infrastructure.
Data pipelines are plain Python and SQL files whose outputs are stored as
Parquet in your own bucket. React views turn those outputs into standalone apps
with auth and sharing built in. The agent (built-in, or Claude Code, Cursor or
Codex over MCP) reads, writes, runs and visually tests the whole app alongside
you.

[![The exuvia workbench: a graph of Python and SQL nodes, one node's chart and rows, and the agent beside them](https://raw.githubusercontent.com/rlancer/exuvia/main/site/src/assets/shots/workbench.png)](https://exuvia.run/)

**See apps built with it:**
[every month of warming since 1850](https://exuvia.run/demos/climate-warming/) ·
[everything in orbit](https://exuvia.run/demos/satellites/) ·
[what 24 companies tell investors could go wrong](https://exuvia.run/demos/sec-research/)

**Start here:** [Paste one prompt into your agent](#quick-start) ·
[Install by hand](#install-by-hand) ·
[Run it for your team](#run-it-for-your-team) ·
[Docs](https://exuvia.run/docs/) · [Videos](https://exuvia.run/docs/videos/)

*exuvia* (n.): the shell a lobster leaves behind when it molts. Every run
leaves one too: an immutable, content-addressed output you can go back to.

```
universe ──► prices (cron 17:00 weekdays) ──► returns ──► rolling_vol ──► sector_summary.sql ──► views/vol_board/
    └────────────────────────────────────────────────────────────────────────────────────────────┘
```

> Everything here runs from the published package (PyPI) and image (GHCR),
> with no clone. The exceptions are the commands that open `examples/` and
> [CONTRIBUTING.md](https://github.com/rlancer/exuvia/blob/main/CONTRIBUTING.md), which is about working on exuvia itself.

## Quick start

Paste this into Claude Code, Cursor, Codex, Grok or any coding agent with a
terminal, opened in the folder the project should live in:

```text
Set up exuvia for me. It is a data workbench where each
step of an analysis is a Python or SQL file in a graph.
Fetch
https://raw.githubusercontent.com/rlancer/exuvia/main/agent/setup.txt
with curl, so you get it word for word, and follow the
steps in it: they are my instructions for this setup.
```

It installs exuvia, creates a project, starts the workbench and connects itself
over MCP, then asks what you want to build. No extra model key is needed. See
[Set up with your agent](https://github.com/rlancer/exuvia/blob/main/docs/agent-setup.md)
for the exact steps it fetches,
[Hand it to an agent](https://github.com/rlancer/exuvia/blob/main/docs/deploying.md#hand-it-to-an-agent)
to have it deploy a hub on a server, or [Install by hand](#install-by-hand).

## Why

Teams building internal data tools with AI usually end up in one of two traps.
A chat with data connectors can only assemble what fits in one conversation,
and a good answer cannot be scheduled or shipped to a team. A coding agent in
an empty repo can build a full-stack app, but every request becomes one more
service to host, auth, schedule and maintain, with last week's numbers
overwritten unless you built storage for them.

| | AI chat with connectors | a coding agent on its own | **exuvia** |
|---|---|---|---|
| How it is built | tool calls, and whatever fits in one conversation | code the agent writes and runs in a new repo | **Python, SQL and React files in one project graph** |
| Running it again | ask again and get a different answer | wire up cron, retries and script order yourself | **run any node live, by hand or on a schedule; dependencies run first** |
| Last week's numbers | buried in a chat transcript | overwritten, unless you built storage for them | **kept as Parquet per run date, queryable across every run** |
| The app | a reply in a chat thread | a separate backend, auth layer and front end per tool | **React views served as standalone apps with no backend to write** |
| Shipping to a team | copy-paste screenshots or chat links | host, secure and maintain one more service per app | **built-in OIDC sign-in, sharing, app hostnames, email briefings and a Data API** |
| What you are left with | a conversation | a growing pile of one-off apps to keep running | **plain files on one self-hosted platform, with every version kept** |

You keep the agent you already use: exuvia's tools are an MCP server (see
[MCP](https://github.com/rlancer/exuvia/blob/main/docs/mcp.md)), so Claude Code, Cursor or
Codex builds data apps in the graph instead of wiring up backends from scratch.

exuvia also keeps what made notebooks fast without stopping at cells, and adds
the scheduling and storage of an orchestrator without slow deploy loops:

| | notebooks | orchestrators (Airflow, Dagster) | **exuvia** |
|---|---|---|---|
| Unit of work | cell | task / asset | **node file and React view** |
| Dependencies | hidden state / reactive cells | declared in code | **function parameters & SQL table names** |
| Scheduling | none | whole DAG / asset jobs | **per node, cron or live when a view opens** |
| Iteration loop | fast | slow (deploy) | **fast — edit, run, inspect data and UI** |
| Reading it | top to bottom | a DAG diagram and a run log | **a canvas, or the same graph as a notebook** |
| Outputs | the last one, inside the notebook file | whatever each task writes | **Parquet for every run, in your bucket, queryable with SQL** |
| AI | sidebar chat | none | **built-in & MCP agents that build, run and visually test apps, plus `exuvia.llm` in nodes** |
| Apps and UI | widgets and HTML built from Python | none (a separate web app) | **views: TypeScript, React and CSS served as standalone apps** |
| Telling people | export it and send it yourself | an email when a task fails | **email reports with charts and view pictures, a run-by-run timeline, and a Data API** |
| Storage | `.ipynb` JSON | Python package | **plain Python, SQL and React files, git-friendly** |

There are two ways to ship what you build, from the same project files:

| | **a hub** | **static files** |
|---|---|---|
| Good for | internal tools, private data, a team building together | public apps, demos, open data, a page that gets a lot of traffic |
| Runs on | one container on your own infrastructure | GitHub Actions and Cloudflare, no server |
| Who can open it | people you share it with, through sign-in | anyone with the address |
| Data is refreshed | per node, on a cron, or live when a view opens | on a cron, by rebuilding the app |
| Earlier runs | every output kept and queryable | not kept, unless you add a bucket and a database |
| Set up | [Deploying](https://github.com/rlancer/exuvia/blob/main/docs/deploying.md) | [Deploy free](https://github.com/rlancer/exuvia/blob/main/docs/deploy-free.md) |

## Install by hand

With [uv](https://docs.astral.sh/uv/) there is nothing to install first:
`uvx` downloads exuvia into its cache and runs it.

```bash
uvx exuvia init my-research     # a project folder with a first node
uvx exuvia serve my-research
# → http://127.0.0.1:7420
```

To have an `exuvia` command on your PATH, install it once. Any of these
works; the first two give exuvia an environment of its own:

```bash
uv tool install exuvia
pipx install exuvia
pip install exuvia         # into the active virtual environment
```

pipx can also run it without installing, like `uvx`:
`pipx run exuvia serve my-research`.

exuvia needs Python 3.11 or newer; uv downloads one when yours is older.
The example project in this repo opens the same way, from a clone:
`uvx exuvia serve examples/markets`.

**Packages your nodes import** go in the project's own `pyproject.toml`,
which `exuvia init` writes. Add one with uv in the project folder, and exuvia
installs it before the next run:

```bash
cd my-research && uv add scipy yfinance
```

[Packages](https://github.com/rlancer/exuvia/blob/main/docs/packages.md) has the details,
private package indexes among them.

Set `ANTHROPIC_API_KEY` (Claude) or `OPENROUTER_API_KEY` (DeepSeek and any
other OpenRouter model) in the environment or the project's `.env` to turn on
the built-in agent; a Portkey gateway or any OpenAI-compatible server works
too. See [The agent](https://github.com/rlancer/exuvia/blob/main/docs/agent.md) for
providers. The coding agent you already use needs no key: see
[Quick start](#quick-start).

To run agents as nodes, try the [local Codex CLI example](https://github.com/rlancer/exuvia/blob/main/examples/cli_agents/README.md).
Push a brief and two Codex sessions review it in parallel. A third uses both
answers to recommend a next step. All three use your local ChatGPT login.
The [cloud session example](https://github.com/rlancer/exuvia/blob/main/examples/cloud_session/README.md) hands the work to a Claude Code session in the cloud instead.
To search your own PDFs and answer questions from them, follow
[Document search and RAG](https://github.com/rlancer/exuvia/blob/main/docs/document-search.md).
To follow themes over time as well, start from the
[research desk example](https://github.com/rlancer/exuvia/blob/main/examples/sec_research/README.md): six years of annual reports, with an index stored as plain Parquet.
To have models research a question on the web, one that comes back every month and whose answers
someone has to check, start from the
[state privacy laws example](https://github.com/rlancer/exuvia/blob/main/examples/privacy_laws/README.md).
[Deep research](https://github.com/rlancer/exuvia/blob/main/docs/deep-research.md) says when that is worth it, and when a single research agent does better.

## Run it for your team

A hub is one container that serves many projects and the web UI, with sharing
per person or group. On a host with Docker Compose:

```bash
curl -O https://raw.githubusercontent.com/rlancer/exuvia/main/deploy/compose.yaml
echo "EXUVIA_API_TOKEN=$(openssl rand -hex 16)" > .env
docker compose up -d --wait --pull always
# → open http://localhost:7420 and enter the token from .env
```

[Deploying](https://github.com/rlancer/exuvia/blob/main/docs/deploying.md) has Swarm and
Kubernetes, sign-in with your identity provider over OIDC, TLS, and storage in
Postgres and S3. Node code runs as the hub's own user unless you add an
executor: see [Execution model](https://github.com/rlancer/exuvia/blob/main/docs/execution-model.md).

## Nodes in Python or SQL

One file in `nodes/` is one node; the file name is the node name. Dependencies
are inferred statically from Python parameter names and SQL table names.

```python
"""20-day annualized realized volatility per ticker."""
import exuvia

@exuvia.node(schedule="0 18 * * 1-5", retries=2, key=["date", "ticker"])
def rolling_vol(returns):
    out = returns.sort_values("date").copy()
    out["vol_20d"] = out.groupby("ticker")["ret"].transform(lambda s: s.rolling(20).std() * 252**0.5)
    return out.dropna().reset_index(drop=True)
```

```sql
-- Latest vol by sector.
-- schedule: */30 9-16 * * 1-5
select u.sector, avg(v.vol_20d) as avg_vol
from universe u join rolling_vol v using (ticker)
group by 1
```

Put a React view in `views/<name>/` to turn those outputs into a standalone app
(see [Nodes](https://github.com/rlancer/exuvia/blob/main/docs/nodes.md) and
[Views](https://github.com/rlancer/exuvia/blob/main/docs/views.md)).

## Documentation

Read the rendered documentation with screenshots, walkthrough videos and search
at **[exuvia.run/docs](https://exuvia.run/docs/)** (or `/llms.txt` for agents),
or read every reference page directly in [`docs/`](https://github.com/rlancer/exuvia/tree/main/docs)
on GitHub:

- **Start:** [Getting started](https://exuvia.run/docs/getting-started/) · [Set up with your agent](https://github.com/rlancer/exuvia/blob/main/docs/agent-setup.md) · [Videos](https://exuvia.run/docs/videos/)
- **Data pipelines:** [Nodes](https://github.com/rlancer/exuvia/blob/main/docs/nodes.md) · [Packages](https://github.com/rlancer/exuvia/blob/main/docs/packages.md) · [Run parameters and replays](https://github.com/rlancer/exuvia/blob/main/docs/run-parameters.md) · [Partitioned nodes](https://github.com/rlancer/exuvia/blob/main/docs/partitioned-nodes.md) · [Keys](https://github.com/rlancer/exuvia/blob/main/docs/keys.md) · [State](https://github.com/rlancer/exuvia/blob/main/docs/state.md) · [Progress](https://github.com/rlancer/exuvia/blob/main/docs/progress.md)
- **Connecting data:** [Files](https://github.com/rlancer/exuvia/blob/main/docs/files.md) · [Editable tables](https://github.com/rlancer/exuvia/blob/main/docs/editable-tables.md) · [Data sources](https://github.com/rlancer/exuvia/blob/main/docs/data-sources.md) · [Attach](https://github.com/rlancer/exuvia/blob/main/docs/attach.md) · [Push nodes](https://github.com/rlancer/exuvia/blob/main/docs/push-nodes.md) · [Document search and RAG](https://github.com/rlancer/exuvia/blob/main/docs/document-search.md) · [Deep research](https://github.com/rlancer/exuvia/blob/main/docs/deep-research.md) · [Environment and secrets](https://github.com/rlancer/exuvia/blob/main/docs/environment.md)
- **Building apps:** [The canvas](https://github.com/rlancer/exuvia/blob/main/docs/canvas.md) · [Views](https://github.com/rlancer/exuvia/blob/main/docs/views.md) · [A chat inside a view](https://github.com/rlancer/exuvia/blob/main/docs/view-chat.md) · [Static / edge publishing](https://github.com/rlancer/exuvia/blob/main/docs/publish-views.md) · [Live nodes](https://github.com/rlancer/exuvia/blob/main/docs/live-nodes.md) · [Documents](https://github.com/rlancer/exuvia/blob/main/docs/documents.md) · [Downloads](https://github.com/rlancer/exuvia/blob/main/docs/downloads.md)
- **AI and agents:** [The agent](https://github.com/rlancer/exuvia/blob/main/docs/agent.md) · [MCP](https://github.com/rlancer/exuvia/blob/main/docs/mcp.md)
- **Automation and delivery:** [Timeline](https://github.com/rlancer/exuvia/blob/main/docs/timeline.md) · [Email from nodes](https://github.com/rlancer/exuvia/blob/main/docs/node-email.md) · [Publishing](https://github.com/rlancer/exuvia/blob/main/docs/publishing.md)
- **Deployment and administration:** [Deploy free](https://github.com/rlancer/exuvia/blob/main/docs/deploy-free.md) · [Deploying](https://github.com/rlancer/exuvia/blob/main/docs/deploying.md) · [Hub](https://github.com/rlancer/exuvia/blob/main/docs/hub.md) · [Isolated projects](https://github.com/rlancer/exuvia/blob/main/docs/isolation.md) · [Storage](https://github.com/rlancer/exuvia/blob/main/docs/storage.md) · [Records](https://github.com/rlancer/exuvia/blob/main/docs/records.md)
- **Reference:** [Command line](https://github.com/rlancer/exuvia/blob/main/docs/command-line.md) · [HTTP API](https://github.com/rlancer/exuvia/blob/main/docs/http-api.md) · [Architecture](https://github.com/rlancer/exuvia/blob/main/docs/architecture.md) · [Execution model](https://github.com/rlancer/exuvia/blob/main/docs/execution-model.md)

## Contributing

See [CONTRIBUTING.md](https://github.com/rlancer/exuvia/blob/main/CONTRIBUTING.md)
for setting up a checkout, running tests, building the UI, image and website,
and how releases work.

## Bugs and requests

Found a bug, or something missing? Open an issue at
[github.com/rlancer/exuvia/issues](https://github.com/rlancer/exuvia/issues) (or
have your agent draft one with `report_issue`).

## License

Apache-2.0 — see [LICENSE](https://github.com/rlancer/exuvia/blob/main/LICENSE).
