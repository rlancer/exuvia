# The agent

The agent runs a tool loop over the live workspace: `list_nodes` (every
node by name; `brief: true` gives only name, kind, stage and deps, and a
listing too long for one answer comes a page at a time, as
`{"nodes", "total", "next"}`, read on with `after: next` until `next` is
null), `read_node`,
`write_node`, `edit_node`, `delete_node`, `list_files` / `read_file` /
`write_file` / `edit_file` / `delete_file` (shared helpers under `lib/`;
the `edit_` tools change part of a file by exact string replacement and
return the diff, so a one-line fix doesn't resend the whole file; a
`write_` tool is refused, as a save with a stale `base` is, when someone
saved the file since that conversation or caller last read it; a
conversation's reads are saved with it and outlast a restart, an outside
caller's are kept in memory, the latest 5,000, until the server restarts),
`list_docs` /
`read_doc` / `write_doc` / `edit_doc` / `delete_doc` / `restore_doc` (the
project's README and `docs/`, see "Documents"), `list_views` / `read_view` /
`read_view_log` (what the view wrote to the browser's console) /
`interact_view` (click, type and drag in a view, and read what it then
shows) / `screenshot_view` (a picture of the view) / `write_view` / `write_view_file` / `edit_view_file` /
`delete_view_file` / `delete_view` (see "Views"), `set_stage` /
`delete_stage` (see "The canvas"),
`list_revisions` / `read_revision` / `restore_node` / `restore_view_file`
(every saved version of a node's or a view's code) and `list_tags` /
`read_tag` / `create_tag` / `delete_tag` (see [Tags](execution-model.md#tags-a-name-for-one-version-of-the-whole-project)),
`run_node` (waits up to `wait_seconds`, default 240, then returns
the run id of a run still going), `list_runs`, `read_run` (run history: what
a schedule or a cascade ran, with each run's error and log, or the log so far
of one still going) and `cancel_run`, `read_timeline` (what the nodes
posted, see "Timeline"), `define_param` /
`delete_param`, `rename_project` (its display name; see [Renaming a project](hub.md#renaming-a-project)), `describe_project` (its description and tags; see [Describing and tagging a project](hub.md#describing-and-tagging-a-project)), `backfill` (replay a date range or list of a parameter's
values, see "Run parameters and replays"), `query_data` (DuckDB over every node's current output),
`search_data` (BM25 and exact-phrase document search over any table node that declares `search=...`, with pre-ranking filters and snippets),
`read_source_file` (what people uploaded to a folder of files: its list, a
document's text, a spreadsheet's sheets and first rows; for editors, not viewers),
`read_data_file` (a CSV, TSV or Parquet file in the project, or JSON under
`data/`: its columns, the values in each and how often, values that are one
word spelled differently, and its first rows, so that a node filters on what
the file says; for editors, not viewers),
`read_rows` and `edit_rows` (an [editable table](editable-tables.md#agents)'s rows and
their history; changing them only where the table's code lets agents; both for
editors, not viewers),
`list_packages`, `request_packages` and `add_view_packages` (see "Packages"), `list_env`,
`describe_integration` (inspecting a hub integration's API descriptor / OpenAPI spec and project connection status without exposing secrets),
`list_catalogs`, `describe_catalog` and `browse_catalog` (discovering and live-browsing bundled, host and project-local data catalog plugins — public S3, Hugging Face, BigQuery Public Data, Google Sheets, Iceberg REST — with their schemas, tables, column types, sample rows, env readiness and `-- attach:` / `-- store: view` snippets) and
`request_secret` (the project's environment variables by name, and asking
you to set one: the agent never sees a secret's value; see "Environment
variables and secrets"), `request_env` (proposing a new value for a plain
variable, which changes only when you approve it; see [When the agent wants a setting changed](environment.md#when-the-agent-wants-a-setting-changed)), `list_resources`, `request_resource` and
`withdraw_resource_request` (hub-managed secrets and database connections:
discovering names, types and access status and requesting or withdrawing
access as a project editor; for editors, not viewers; see [Project grants for secrets and databases](hub.md#project-grants-for-secrets-and-databases)),
`docs`, `version` and `report_issue` (see "MCP"). It looks at real column names before writing, runs
what it writes, reads the traceback when something fails, and fixes it. Every
tool call shows up in the chat, and nodes it touches flash on the canvas.

**Charts, tables and views in the chat.** Asked something that figures answer, it
draws them in its answer with `show`: a table from SQL, or a chart from SQL
and a Vega-Lite spec. That changes nothing in the project. A chart opens full
screen with its rows and its query, and saves as an image; a table shows up to
5,000 rows. The conversation keeps the query and the runs it read, not the
rows, so a chat opened again draws the figures the answer was about. When a
node has made another output since, the chart says so and offers the current
figures; when [retention](storage.md) has removed the output, only those.
A [view](views.md) of the project shows in the chat the same way, working, for
the parameters you asked about: at the files and the runs it had then, with
its current version one click away. As in a timeline post, its own parameters,
downloads and runs are in the current version, in Views.
`show` is for this chat alone: an MCP client draws its own answers.

**Asking about a view.** With a view open, a question is about it: the message
carries the view, its run parameters and what the view says is chosen in it
([`useAgentContext`](views.md#rendering-a-view)), so "why is this so
high?" is answered for what is filtered. The box above the message names the
view; take it away to ask about something else. What is on screen is read when
you send, and nothing is sent until you do. A view shown as an app has an
**Ask** button that opens the same chat beside it, for people who can use the
agent, on a server with a model set up. A view can also have
[a chat of its own](view-chat.md), in its own design, which only reads.

**Who can use it.** On a hub that shares projects, a project's editors, and
its viewers where the owner lets them
([What viewers can do](hub.md#sharing-projects)). For a viewer the agent has
only the tools that read: it answers from the project's outputs, code and
runs, and cannot change anything, run a node or call an MCP server. What a
person may do is checked again at each call the agent makes, so access that
is taken away ends there.

**Answering it in the chat.** Where a request can be read in ways that lead
to different work, the agent asks with `ask`: a question with up to six
answers. Click one, or write your own; either is your next message. What it
may not do by itself waits on a card in the chat: a new value for a
[variable](environment.md#when-the-agent-wants-a-setting-changed)
(**Approve**, **Decline**), a
[secret](environment.md#when-the-agent-needs-a-key), whose value you type on
the card (it goes to the project's variables, never into the conversation),
or [packages](packages.md) (**Install**, **Dismiss**). Only the click
approves; writing "yes" does not. When you approve on a card, the agent is
told and goes on from there, once nothing else it asked for still waits. A no
starts nothing: it hears of it with your next message, as it does of an
answer given on the **Settings** page, where the same requests are listed.
The card keeps what was answered, when and by whom.

The model does not carry all of this in every request. It gets the tools for
nodes, runs, queries and `docs` as they are, and the others behind two more,
`read` and `write`, as in the
[compact list](mcp.md) for MCP clients; the
chat shows each call as the tool it ran. The parts of the guide that only
some tasks need (folders, editable tables, views, documents, the timeline,
email, stages, hub connections) it reads with `guide` when it gets there.
`AGENTS.md` is in every request.

Pick the model with environment variables; the provider is auto-detected from
whichever key is set (in this order: Claude, OpenRouter, Portkey, OpenAI-compatible):

| Provider | Key | Default model |
|---|---|---|
| `anthropic` | `ANTHROPIC_API_KEY` (or `ANTHROPIC_AUTH_TOKEN`) | `claude-opus-5-5` (adaptive thinking, server-side fallback) |
| `openrouter` | `OPENROUTER_API_KEY` (or `OPEN_ROUTER_KEY`) | `deepseek/deepseek-v4-pro` |
| `portkey` | `PORTKEY_API_KEY` + `EXUVIA_MODEL` | none (must be set) |
| `openai` | `OPENAI_API_KEY` + `EXUVIA_BASE_URL` + `EXUVIA_MODEL` | none (must be set) |

```bash
# DeepSeek through OpenRouter
OPENROUTER_API_KEY=sk-or-... exuvia serve my-project
# any other OpenRouter model
EXUVIA_PROVIDER=openrouter EXUVIA_MODEL=qwen/qwen3-coder exuvia serve my-project
# a local model
EXUVIA_PROVIDER=openai EXUVIA_BASE_URL=http://localhost:11434/v1 EXUVIA_MODEL=qwen3:32b OPENAI_API_KEY=x exuvia serve .
# through a Portkey gateway: the model names a provider from your Model Catalog
PORTKEY_API_KEY=... EXUVIA_MODEL=@anthropic-prod/claude-opus-5-5 exuvia serve my-project
```

**Portkey.** The `portkey` provider sends the agent through the
[Portkey](https://portkey.ai) AI gateway, so its calls get your
organization's routing, budgets, logs and guardrails. Name the model as
`@<provider-slug>/<model>` from Portkey's Model Catalog. The calls use
Portkey's OpenAI-compatible API, so Claude through Portkey runs without the
`anthropic` provider's adaptive thinking and server-side fallback. Optional
settings, each sent as a gateway header:

- `PORTKEY_CONFIG`: a config id (`pc-...`) or JSON, for fallbacks, load
  balancing, caching or guardrails (`x-portkey-config`).
- `PORTKEY_PROVIDER`: the provider slug, when `EXUVIA_MODEL` is a bare model
  id (`x-portkey-provider`).
- `PORTKEY_VIRTUAL_KEY`: a virtual key, for accounts that still use them
  (`x-portkey-virtual-key`).
- `PORTKEY_BASE_URL`: a self-hosted gateway, such as
  `http://portkey-gateway:8787/v1`.

Each call also says who asked, in `x-portkey-metadata`, so Portkey's
analytics can group requests, tokens and cost by person and by project. The
person is whoever signed in to the request that started the agent's turn
(see "Signed-in users from a proxy"), on every call of that turn, the calls after a tool's
result included, so two people's turns at once are never mixed; the agent's
"Filter with a prompt" call carries them the same way.

- `_user`: the person's id of the kind `PORTKEY_USER_ID` names: `uid`
  (the default, their id in the hub's user list, which stays the same when
  their name or email changes), `email`, or `name`. Someone without an id of
  that kind yet is sent by their sign-in name. `user_id_type` says which kind
  it is (`uid`, `email`, `name`, or `service`).
- With nobody signed in (a local server, the API token, a share link alone)
  `_user` is `PORTKEY_SERVICE_USER` if set, and otherwise left out.
- `project`: the project's id on a hub, or its folder's name.
- `PORTKEY_METADATA`: tags of your own on every call, as a JSON object of
  strings, such as `{"app": "exuvia", "environment": "prod"}`. Portkey keeps
  128 characters of a value; `_user`, `user_id_type` and `project` are
  exuvia's to set. A mistake in it stops the server at start.

Portkey Enterprise's API-key and workspace metadata win over a call's own
when they name the same key.

A `PORTKEY_API_KEY` on its own does not turn the agent on: auto-detection
picks Portkey only once `EXUVIA_MODEL` is set as well.

The model has to support function calling. The UI's agent header shows which
model is active.

**A model from a node.** A Python node can call a model once, for text,
with `exuvia.llm.complete`. A node never gets the server's model settings or
keys (see "Execution model"), so the node's own key picks the provider: set
`ANTHROPIC_API_KEY` or `OPENROUTER_API_KEY` as a project, group or hub
variable, and it calls that provider's default model. `model=` names
another model on the same provider for one call. It raises `LLMError`
when no key is set, or when the reply is empty or cut off, so a node never
stores half an answer; a `model=` that is not a model id at all (empty, with
spaces) raises `ValueError` before any call. `timeout=` (seconds) bounds the call.

```python
from exuvia import llm

@exuvia.node
def note(figures):
    return {"summary": llm.complete(figures.to_csv(index=False), system="Summarise these figures in two sentences.")}

@exuvia.node
def short_note(figures):
    return {"summary": llm.complete(figures.to_csv(index=False), model="anthropic/claude-sonnet-5.5")}
```

**A model endpoint for every node.** A host whose nodes cannot hold a key
(a container with no secrets, whose outbound traffic goes through a gateway
that adds the key and decides which models may be used) gives them an
endpoint instead: set `EXUVIA_NODE_LLM_BASE_URL` to an OpenAI-compatible
base URL in the server's environment, and optionally `EXUVIA_NODE_LLM_MODEL`
to the model a call gets when it names none. These are the only `EXUVIA_*`
settings a node's process receives, unchanged; a project cannot set them.
A node with no model key of its own then calls that URL with the OpenAI
client and a placeholder key (`no-key`), so it needs no secret; a node
that has its own `ANTHROPIC_API_KEY` or `OPENROUTER_API_KEY` keeps using
that. Without `EXUVIA_NODE_LLM_MODEL`, every call has to name its model
(`model=`), or it raises `LLMError`. Nothing is retried on another model: a
model the endpoint refuses fails the call. On a remote executor or a
runner the setting is that machine's own environment, since it is where the
node's process starts.

```sh
EXUVIA_NODE_LLM_BASE_URL=http://model-gateway:8080/v1 EXUVIA_NODE_LLM_MODEL=vendor/small-model exuvia hub ...
```

**A model that calls functions.** `llm.run_tools` lets the same model call
Python functions from a node until it answers: for a model that has to look
things up before it decides. `tools` maps a name to a function; its schema
is built from the signature (`str`, `int`, `float`, `bool`, `list`, `dict`,
`Optional`, `Literal`, a dataclass or a pydantic model; a parameter without
a default is required) and its description is the docstring's first
paragraph, or give `{"function": fn, "description": ..., "input_schema":
{...}}`. An annotation it can't map raises `TypeError` before the model is
called. `finish` names the tool whose arguments are the answer; the model
is made to call it on the last of `max_turns` turns (10), or asked to
in words on a model that takes no forced tool call (Claude Opus 5.5 is one). It works on
Claude (a plain call, without the agent's thinking or effort) and on
OpenAI-compatible endpoints, the host's included, and takes `model=` as
`complete()` does.

```python
import json
from typing import Literal

import pandas as pd
from exuvia import llm

def closes(ticker: str, days: int = 30) -> list[float]:
    """Closing prices of a ticker, newest first."""
    ...

def submit(decision: Literal["keep", "drop"], reason: str) -> None:
    """Submit the decision about this trade."""

@exuvia.node
def vetted(trades):
    rows = []
    for t in trades.to_dict("records"):
        run = llm.run_tools(f"Keep or drop this trade? {t}", tools={"closes": closes, "submit": submit}, finish="submit")
        rows.append({**t, **(run.answer or {}), "stopped": run.stopped, "calls": json.dumps(run.calls, default=str), **run.usage})
    return pd.DataFrame(rows)
```

It returns a `ToolRun`: `answer` (the finish tool's arguments, or the
model's final text when there is no `finish`), `calls` (each call's tool,
arguments, the start of its result and whether it worked), `usage`
(`input_tokens`, `output_tokens`, and `cost` where the provider reports it,
as OpenRouter does), `turns`, and `stopped`. Running out of turns, 3 tool
errors in a row (`max_tool_errors=`), a text reply where the finish call
was due, or a reply cut off at `max_tokens` (per turn) leave `answer`
`None` and say why in `stopped`, so a node can record it per row; what
`complete()` raises for (no key, the API failing, `timeout=` per call)
still raises `LLMError`, whose `run` holds the calls and usage so far. A
function that raises sends the model the error to react to. A result goes
to the model as text (anything but a string as JSON) cut to 8,000
characters (`max_result_chars=`), JSON at whole items. A re-run can call
other tools and answer differently: keep `calls` and `usage` in the output
so a run can be audited. `parallel=4` runs up to four of the calls a model
makes in one turn at once, for tools that wait on a network and are safe to
call from threads.

**What a run may spend.** `llm.limit(cost=2.00)`, or `tokens=`, at the start of
a node caps all its model calls and searches together, on all its threads. The
call after the cap is reached is not made and raises `llm.LimitReached`; calls
already under way finish, so a run can go over by those. Each retry starts a
new count. `llm.spent()` says what was used so far. A cap in dollars needs an
endpoint that says what a call cost, as OpenRouter does: on Anthropic's own API
and most gateways it raises, and `tokens=` is the one to use.

**Web research.** `exuvia.web` gives a model from a node a search and a page
reader, and checks its quotes:

```python
from exuvia import llm, web

reader = web.Reader()
run = llm.run_tools(question, tools={**reader.tools(), "submit": submit}, finish="submit", parallel=4)
reader.check(run.answer["url"], run.answer["quote"]).status   # "on the page", "not on the page", "page did not open"
```

- `web.search(query)` uses the node's own model key: OpenRouter's web plugin, or
  Claude's web search on Anthropic's API. Each search is charged for, by
  OpenRouter about $0.007 and by Anthropic $0.01, beside the tokens. On another endpoint
  pass a search of your own: `web.Reader(search=mine)`.
- `Reader` fetches pages and PDFs from where the node runs, and keeps the text
  of each, so a quote is checked against what the model was shown. It reads
  plain HTTP: a page built by JavaScript, or behind a wall against robots, does
  not open. It refuses addresses on this machine and on private networks.
- A model that searches by itself (`model="openai/gpt-5.2:online"` on
  OpenRouter) says which pages it used in `citations`, on what `complete()`
  and `run_tools` return.

[Deep research](deep-research.md) says when a graph of these is worth building,
and what a single agent does better.

**Project notes.** Put an `AGENTS.md` next to `exuvia.json` (or an `instructions`
string in it) to tell the agent about this project's data sources, helpers
and conventions. It is appended to the system prompt on every turn, which is
how a host app teaches the agent its own data without changing exuvia.
What is for people (what the project is for, the plan, the decisions) goes
in the project's README and `docs/` instead (see "Documents"): the guide
holds the README and lists the rest.

**Sessions.** A conversation is stored with the project
(`GET /api/agent/{session_id}` returns its transcript and whether a turn is
running). A turn keeps running if the client disconnects, and its events are
also published on `/api/events`, so a UI can reload and re-attach. The chat
does: a reload brings back the conversation that was open, and follows its
turn if one is still running. **New chat** keeps the one before, and a new
chat lists the latest under **Recent chats**, titled by what was first asked,
to pick up again. `GET /api/agent` lists them. A conversation belongs to
whoever started it: on a server where people sign in, nobody else can list,
read, follow, go on with, stop or delete it, whatever their role on the
project, and a share link alone opens none.
With an OpenAI-compatible provider (OpenRouter, Portkey, `openai`), a
conversation whose history passes 300,000 characters has all of it replaced
by a summary the model writes, followed by the person's latest message and
the tool results the model has not read yet, word for word (so neither of
those counts towards the 300,000); the chat shows the whole conversation as
before. With Claude, the API does it
on the server: once a request's input reaches 150,000 tokens, Claude writes a
summary of the conversation into the answer (a `compaction` block, stored with
the history), and later requests start from that summary. The chat shows
"thinking" while it is written. In the same requests the API clears old
`screenshot_view` pictures: past 50,000 tokens, all but the latest two, and
only when that takes out at least 10,000 tokens, so the prompt cache is not
redone for each picture. The results of the other tools are not cleared.
Where the model or a gateway in front of it refuses either (older models
such as `claude-haiku-4-5` have no compaction), the server notes it on
stderr and its conversations go on without both; one that was compacted
before goes on from its latest summary, sent as text.

**What it used.** A line under the conversation gives the tokens it has used
and, when the provider reports one (OpenRouter does), what they cost. Open it
for the tokens the model read, how many of those came from the provider's
prompt cache, and the tokens it wrote. The counts are the provider's own,
kept in the transcript as one `usage` entry for each message, so a reload
brings them back. A conversation from an exuvia without this line
shows it from its next message on.

**Outside MCP servers.** The agent can use other tools as well as exuvia's
own: your tracker, your docs, or your company's tools behind
[Portkey's MCP gateway](https://portkey.ai/docs/product/mcp-gateway). Open
**MCP servers** (in the account menu, or the plug in the agent panel's
header) and add a remote MCP server (Streamable HTTP) with a name, its URL
and the headers that sign you in: `Authorization: Bearer ...` for most servers, or `x-portkey-api-key` for
a Portkey gateway URL such as `https://mcp.portkey.ai/<server>/mcp`. **Test**
connects and lists its tools. The servers are connected for each message you
send, and their tools reach the model as `<name>__<tool>`. A server that
fails to connect is left out of that turn, and the agent tells you why.

- **Each person has their own list.** On a server where people sign in, your
  servers are used only in your chats, and nobody else sees them (an agent
  token reads its owner's list but cannot change it). On a hub the list is
  your account's: connect a server once and your chats have it in every
  project. On a server nobody
  signs in to, such as a local `exuvia serve`, there is one list for
  everyone who can open it. A share link alone has none.
- **Servers on offer.** An admin can offer servers to everyone on the
  server: on a hub, **MCP servers** on the admin page (`/admin`). Bundled
  servers (such as **Kalshi**, plus any third-party packages exposing the
  `exuvia.mcp_plugins` entry point) appear under **Ready to offer** for
  one-click enablement, and admins can also offer any custom server by URL.
  Each has a name, a URL, a line on what it is and the names of the headers
  each person fills in (none for an OAuth server). Nobody's agent uses one
  until they press **Connect** under "On offer here" in the agent's MCP
  servers menu, which puts a copy on their own list with the values they type;
  from then on it is theirs. Changing an offer, or taking it back, leaves the
  copies alone. An offer holds no secret. The API: `GET /api/mcp/presets` for
  anyone (returning `presets`, `catalog` and `can_edit`), `PUT` and `DELETE
  /api/mcp/presets/{name}` for an admin (`{"url", "description",
  "headers": [names]}`), and `POST /api/me/mcp/presets/{name}/connect` with
  `{"headers": {name: value}}`.
- **Header values are write-only.** The API (`GET`, `PUT` and `DELETE
  /api/me/mcp/{name}`, `POST /api/me/mcp/{name}/test`) never returns them:
  a listing shows each header's name and its value's last 4 characters. They
  are kept in clear in the server's database, beside the user list (the
  hub's `.exuvia/hub.db`, the project's database, or the shared
  `EXUVIA_DB`), so anyone who can read that database can read them. A hub
  export leaves them out.
- **OAuth sign-in.** A server that signs you in with OAuth (MCP's
  authorization spec) needs no header: add it with its URL alone, and when
  **Test** finds it asking for or offering a sign-in (including optional-auth
  servers such as Kalshi whose public tools work without auth while account
  tools use OAuth), **Sign in** opens its sign-in page in a popup. On HTTPS
  servers, exuvia publishes its OAuth Client ID Metadata Document (CIMD) at
  `/api/me/mcp/oauth/client-metadata.json` (public, no login required) and
  uses it automatically when the authorization server advertises CIMD,
  falling back to dynamic client registration otherwise. The page sends you
  back to `/api/me/mcp/oauth/callback` on this exuvia server, and the tokens
  are kept beside your headers, as secret as they are. Each message sends the
  access token and refreshes it when it runs out; when that no longer works
  the agent says to sign in again. **Sign out** forgets the tokens, and so
  does changing the server's URL. The API: `POST /api/me/mcp/{name}/oauth`
  with `{"origin": "<this page's origin>"}` answers `{url}` to open,
  `DELETE` signs out. A sign-in in progress lives in the exuvia process that
  started it, so behind several replicas the callback must reach the same one
  (sticky sessions). Behind an external sign-in proxy (such as
  `oauth2-proxy`), allow `/api/me/mcp/oauth/client-metadata.json` through so
  CIMD authorization servers can fetch it.
- **Where a server may point.** Any public address. On a server that needs
  a sign-in or a token, addresses on the machine itself, the private network
  or a cloud's metadata service are refused unless
  `EXUVIA_AGENT_MCP_PRIVATE=1`, for the MCP server and for the OAuth
  endpoints it names alike. Each connection goes to an address that was
  checked: the name is looked up once, every address it gives is checked,
  and the connection dials one of those. (Through an `HTTPS_PROXY`, the
  proxy looks the name up.) A local server with no auth allows them, so an
  MCP server on your own machine works. `EXUVIA_AGENT_MCP=off` turns the
  feature off.
- **Not yet:** local servers started as a command (stdio).

Things to ask it:

- "Pull in daily prices and add a 60-day rolling correlation to SPY"
- "Why did `returns` fail?" (with the node selected)
- "Schedule `prices` every 30 minutes during market hours"
- "Chart the drawdown for each ticker"
