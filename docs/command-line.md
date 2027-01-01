# Command line

Every `exuvia` command, with or without an install (`uvx exuvia …` runs the
same commands). `exuvia <command> --help` prints a command's options; the
section named after each one has the details.

| Command | What it does | More |
| --- | --- | --- |
| `exuvia init DIR` | scaffold a project: `nodes/` with a first node, `lib/`, `views/`, `docs/` and `pyproject.toml` | Quick start |
| `exuvia serve [DIR]` | the workbench for one project: UI, API, MCP at `/mcp`, scheduler. `--host`, `--port` (7420), `--executor URL`, `--scheduler` | Quick start, Deploying |
| `exuvia hub DIR` | every project under `DIR` from one process. `--templates DIR`, and the options of `serve` | Hub |
| `exuvia run [DIR] [NODE…]` | run stale nodes (or the named ones and their stale upstream) without the UI; non-zero exit when one fails. `--force`, `--full-refresh` (rebuild named partitioned nodes from empty), `--param NAME=VALUE` | below |
| `exuvia status [DIR]` | each node's freshness. `--json`, `--param NAME=VALUE` | below |
| `exuvia publish-view DIR VIEW [--out OUT]` | pre-bundle an unmodified view and its content-addressed data into a static/edge directory (default `<dir>/dist/<view>`). `--data-only`, `--server`, `--query-mode auto\|static\|duckdb-wasm\|origin\|hybrid`, `--origin-url URL`, `--public-url URL`, `--duckdb-url URL`, `--format auto\|columnar\|arrow`, `--inline-limit BYTES`, `--chrome minimal\|none`, `--precompress`/`--no-precompress`, `--param`, `--param-set`, `--all-params`, `--json` | Views |
| `exuvia publish-workbench [DIR] --out OUT` | the project's whole workbench as static files, to look around in without a server; everything in it becomes public. `--docs-url URL`, `--json` | Views |
| `exuvia backfill [DIR] [NODE…] --param NAME` | replay the graph (or the named nodes) once per value: `--from` / `--to` for a date range (weekdays unless `--every-day`) or `--values A,B`; non-zero exit when a run fails. `--force`, `--with NAME=VALUE` | Run parameters and replays |
| `exuvia mcp [DIR]` | the agent's tools over MCP on stdio: the project in `DIR`, or `--url URL` to relay to a running server or hub. `--compact` (a shorter tool list), `--executor URL` | MCP |
| `exuvia tool [NAME] [INPUT]` | call one of the agent's tools and print its answer, for agents without a working MCP connection: `--url URL` (or `EXUVIA_URL`) or `--project DIR` (default `.`); no `NAME` lists them. `-a`/`--arg KEY=VALUE`, `--schema`, `--json`, `--allow-http` | When MCP doesn't connect |
| `exuvia setup antigravity --url URL` | configure Antigravity: merges `exuvia` into `~/.gemini/config/mcp_config.json` (with `--token` / `--token-stdin` / `--token-prompt` / `--token-file`), or with `--cloud` / `--workspace` scaffolds `.agents/skills/exuvia/SKILL.md` for Antigravity Remote Agents and prints the Network secret settings; `--dir`, `--name`, `--config`, `--check`, `--allow-http` | When MCP doesn't connect |
| `exuvia setup claude --cloud --url URL` | configure Claude Code cloud sessions (claude.ai/code): writes or merges the repository's `.mcp.json` with an HTTP server whose `Authorization` is `Bearer ${EXUVIA_API_TOKEN:-}` (never a literal token), approves it in `.claude/settings.json` when there is one, and prints the steps left in claude.ai/code. `--dir`, `--name`, `--env-var`, `--check`, `--allow-http` | When MCP doesn't connect |
| `exuvia setup codex --url URL` | configure Codex (`~/.codex/config.toml`) with a hub-specific token in the OS credential store and `http_headers_helper` (`exuvia mcp-headers`), migrating away from `bearer_token_env_var` so token rotation works without restarting Codex. `--name`, `--config`, `--helper`, `--token-stdin`, `--token-prompt`, `--no-auth`, `--check`, `--allow-http` | MCP |
| `exuvia setup claude\|codex\|antigravity --cli` | write a skill into the repository that has the agent use `exuvia tool` from its shell, with no MCP server. `--dir`, `--url URL`, `--check`, `--allow-http` | Without MCP: a skill and the command line |
| `exuvia setup cloudflare [DIR]` | write the GitHub Actions workflow and `wrangler.jsonc` that host a view as a free public app. `--publish` also makes the GitHub repository, saves the secrets and pushes. `--view`, `--name`, `--cron`, `--force`, `--repo`, `--public-repo`, `--yes` | Deploy free |
| `exuvia mcp-headers --url URL` | print `{"Authorization": "Bearer <token>"}` from the OS credential store for the hub's origin (Codex `http_headers_helper`) | MCP |
| `exuvia push NODE [FILE] [NODE FILE…] --url URL` | upload push nodes' outputs (`.parquet`, `.csv`, `.json`) or retract keys from the machine that has the data; several are pushed, then cascaded once. Calls `POST <url>/api/nodes/<node>/push` (or `/api/push-batches` with `--atomic`), and `POST <url>/api/cascade` for several. `--retract FILE`, `--retract-key COL=VAL,…`, `--atomic`, `--idempotency-key KEY`, `--param`, `--note`, `--no-cascade`, `--allow-http` | Push nodes |
| `exuvia runner --url URL --label LABEL` | take the hub's runs of `runs_on` nodes with that label and run them on this machine, once you approve their code; `exuvia runner approve` approves code waiting for it. `--name`, `--once`, `--allow-http` | Runners |
| `exuvia cancel RUN_ID --url URL` | stop a queued or running run of a running exuvia (a hub project or `exuvia serve`); sends `EXUVIA_API_TOKEN`. Calls `POST <url>/api/runs/<id>/cancel`. `--allow-http` | Stopping a run |
| `exuvia mirror DEST` | the project's code history as git commits on branch `exuvia` in `DEST`, from `--url URL` or `--project DIR` (default `.`); `--remote REMOTE` or `--github OWNER/NAME` pushes it; `--prefix DIR` puts it under a folder, so one branch holds several projects; `--json` prints what it did as one line of JSON. Under `--url` it only reads `GET <url>/api/code/revisions`, `/api/code/blobs/<hash>` and `/api/code/tags`. `--branch`, `--allow-http` | The history in git |
| `exuvia env list`, `set`, `rm` | a project's (or, with `--group`, a hub group's; with `--hub`, the hub's) environment variables and secrets, in a folder or over `--url` (`GET <url>/api/env`, `PUT` and `DELETE <url>/api/env/<name>`; `/api/groups/<id>/env…` with `--group`, `/api/hub/env…` with `--hub`). `--plain`, `--from-file PATH`, `--stdin`, `--allow-http` | Environment variables and secrets |
| `exuvia users link-oidc DIR --claim CLAIM` | map existing proxy-auth hub users to OIDC identities before switching to `EXUVIA_AUTH=oidc`: `--from subject\|name\|email`, `--strip-domain`, `--apply`, `--json` | Sign-in with OIDC |
| `exuvia executor` | serve node execution over HTTP for a control plane. `--host`, `--port` (8080) | Architecture |
| `exuvia secrets-key` | print a new key for `EXUVIA_SECRETS_KEY` | Encryption |
| `exuvia --version` | print the installed version (`exuvia <version>`) and exit 0, with no command or settings needed | Updating exuvia |

## Headless runs

```bash
exuvia run examples/markets                 # run everything stale
exuvia run examples/markets returns --force # force one node (+ stale upstream)
exuvia status examples/markets
```

`exuvia run` exits non-zero when any node fails, so it drops straight into CI
or a system cron.

## Updating exuvia

How to update depends on how exuvia was installed:

| Installed with | Update with |
| --- | --- |
| `uv tool install exuvia` | `uv tool upgrade exuvia` |
| `pipx install exuvia` | `pipx upgrade exuvia` |
| `pip install exuvia` | `pip install -U exuvia` (in the same environment) |
| `uvx exuvia …` (no install) | `uvx exuvia@latest …`: a plain `uvx exuvia` keeps running the copy it cached, or the `uv tool` install when there is one |
| a clone (`uv sync`) | `git pull && uv sync` |
| the image (`ghcr.io/rlancer/exuvia`) | deploy the new tag; whoever runs the server does this |

A running exuvia keeps its version until it restarts: restart `exuvia serve`
or `exuvia hub` after updating, and restart the MCP client (or its exuvia
server) for `exuvia mcp`. A project's records database written by an older
exuvia is upgraded in place when it opens. The workbench's **?** menu says
when a newer release is out (see "Version and updates" under
[Schedules, auth and settings](deploying.md#schedules-auth-and-settings)), and the agent's
`version` tool answers the same for an agent: the running version, how it was
installed, the latest release and the command that updates it. Through
`exuvia mcp --url` it answers for both the server and the `exuvia` on the
agent's machine, which can differ.
