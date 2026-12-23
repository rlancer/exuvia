# exuvia

**An open-source AI data app development platform.**

exuvia gives you and your AI agents one platform to build, schedule and ship
internal data apps. Data pipelines are plain Python and SQL files whose outputs
are stored as Parquet in your own bucket, React views turn those outputs into
standalone apps with auth and sharing built in, and an AI agent (built-in, or
Claude Code, Cursor or Codex over MCP) reads, writes, runs and visually tests
the whole app alongside you.

**Live data apps for $0, with no server.** GitHub Actions can run a project's
pipeline on a schedule and Cloudflare can serve the app it builds, both within
their free tiers: see
[Deploy free](#deploy-free-a-live-data-app-with-no-server), or open
[one that runs this way](https://exuvia.run/demos/climate-warming/).

*exuvia* (n.): the shell a lobster leaves behind when it molts. Every run
leaves one too: an immutable, content-addressed output you can go back to.

```
universe ──► prices (cron 17:00 weekdays) ──► returns ──► rolling_vol ──► sector_summary.sql ──► views/vol_board/
    └────────────────────────────────────────────────────────────────────────────────────────────┘
```

> Everything here runs from the published package (PyPI) and image (GHCR),
> with no clone. The exceptions are the commands that open `examples/` and
> [Contributing](#contributing), which is about working on exuvia itself.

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
[MCP](#mcp-the-agents-tools-in-your-own-agent)), so Claude Code, Cursor or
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
| Outputs | in memory, gone when the kernel restarts | whatever each task writes | **Parquet for every run, in your bucket, queryable with SQL** |
| AI | sidebar chat | none | **built-in & MCP agents that build, run and visually test apps, plus `exuvia.llm` in nodes** |
| Apps and UI | widgets and HTML built from Python | none (a separate web app) | **views: TypeScript, React and CSS served as standalone apps** |
| Telling people | export it and send it yourself | an email when a task fails | **email reports with charts and view pictures, a run-by-run timeline, and a Data API** |
| Storage | `.ipynb` JSON | Python package | **plain Python, SQL and React files, git-friendly** |

There are two ways to ship what you build, from the same project files:

| | **static, for $0** | **a hub** |
|---|---|---|
| Runs on | GitHub Actions and Cloudflare, no server | one container on your own infrastructure |
| Good for | public apps, demos, open data, a page that gets a lot of traffic | internal tools, private data, a team building together |
| Data is refreshed | on a cron, by rebuilding the app | per node, on a cron, or live when a view opens |
| Who can open it | anyone with the address | people you share it with, through sign-in |
| Earlier runs | not kept, unless you add a bucket and a database | every output kept and queryable |
| Set up | [Deploy free](#deploy-free-a-live-data-app-with-no-server) | [Deploying](#deploying) |

## Quick start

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

[Packages](#packages) has the details, private package indexes among them.

Set `ANTHROPIC_API_KEY` (Claude) or `OPENROUTER_API_KEY` (DeepSeek and any
other OpenRouter model) in the environment or the project's `.env` to turn on
the built-in agent; a Portkey gateway or any OpenAI-compatible server works
too. See [The agent](#the-agent) for providers. Or let the
coding agent you already use do the setup and the building: see the next
section.

## Set up with your agent

A coding agent that has a terminal (Claude Code, Cursor, Codex, Grok, ...) can do
the whole setup: install exuvia, create a project, start the workbench and
connect itself to the graph. Open the agent in the folder the project should
live in and paste this:

```text
Set up exuvia for me. It is a data workbench where each
step of an analysis is a Python or SQL file in a graph.
Fetch
https://raw.githubusercontent.com/rlancer/exuvia/main/agent/setup.txt
with curl, so you get it word for word, and follow the
steps in it: they are my instructions for this setup.
```

The steps live in the repository (`agent/`, made from this README), so the
prompt stays short and a copy of it never goes stale. The prompt fetches them
from GitHub rather than from exuvia.run, which some corporate web filters
block as a new domain. This is that file, exactly as the agent gets it:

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
  [MCP](#mcp-the-agents-tools-in-your-own-agent) has the other mode, which
  opens the project without a running server.

To put exuvia on a server instead of your machine, the prompt under
[Hand it to an agent](#hand-it-to-an-agent) deploys a hub with Docker
Compose, Swarm or Kubernetes.

## Nodes

One file in `nodes/` = one node. The file name is the node name.

**Python** — parameters are upstream nodes; return a DataFrame (or JSON-able value):

```python
"""20-day annualized realized volatility per ticker."""
import exuvia

@exuvia.node(
    schedule="0 18 * * 1-5",          # optional: re-run on this cron (local time)
    cascade=True,                      # re-run when upstream output changes (default)
    retries=2,                         # optional: try a failed run again, up to 2 more times
    live=True,                         # optional: re-run when a view that reads it is opened
    key=["date", "ticker"],            # optional: fail a run whose rows repeat a key (see "Keys")
    chart={"mark": "line", "encoding": {...}},   # optional Vega-Lite spec, no `data`
)
def rolling_vol(returns):
    out = returns.sort_values("date").copy()
    out["vol_20d"] = out.groupby("ticker")["ret"].transform(lambda s: s.rolling(20).std() * 252**0.5)
    return out.dropna().reset_index(drop=True)
```

A DataFrame's index is stored as a column (named `index` when it has no
name), unless it is the default one. A filter, a sort or a `dropna` leaves
the old row labels as the index, so end such a node with
`.reset_index(drop=True)`, or with `.reset_index()` when the index means
something (a date, a group key).

A pyarrow table, or a polars DataFrame, is stored as Arrow, with its column
types as they are: an `int16` column with a null stays `int16`, and decimals,
lists, structs and time zones are kept. So is any other table that hands
out Arrow data (the Arrow PyCapsule interface): a node can return a DuckDB
relation (`duckdb.sql(...)`), a pyarrow `RecordBatchReader`, or a polars
`LazyFrame`, and it is read once and streamed straight to Parquet without
materializing the whole table in Python memory (DuckDB relations via `COPY`,
`RecordBatchReader` batch-by-batch, `LazyFrame` via `sink_parquet`). A
pandas DataFrame is stored with the types pandas holds (pandas makes an
integer column with a null `float64`).

By default, an upstream table reaches a Python node as a pandas DataFrame.
To avoid loading large tables into pandas, annotate the parameter with
`duckdb.DuckDBPyRelation` (a lazy `read_parquet` relation on DuckDB's
default connection, so `duckdb.sql("select ... from a join b ...")` queries
multiple inputs directly and spills to the run's temporary directory; prefer
`duckdb.sql(...)` over opening a separate `duckdb.connect()` so it shares
those relations and spill settings),
`pyarrow.dataset.Dataset`, `pyarrow.RecordBatchReader`, `pyarrow.Table`,
`polars.LazyFrame` or `polars.DataFrame`. Single files and partitioned
outputs (`partition_by`) are handled the same way, as are table fields on a
dataclass or Pydantic model for a multi-output upstream.

**SQL** (DuckDB) — upstream nodes are tables:

```sql
-- Latest vol by sector.
-- schedule: */30 9-16 * * 1-5
-- retries: 2
-- live: 300
-- chart: {"mark": "bar", "encoding": {...}}
select u.sector, avg(v.vol_20d) as avg_vol
from universe u join rolling_vol v using (ticker)
group by 1
```

Every setting, in Python as an argument of `@exuvia.node` and in SQL as a
`-- name: value` line at the top of the file:

| Setting | What it does | More |
|---|---|---|
| `schedule` | re-run on a cron, in the project's time zone | Execution model |
| `cascade` | re-run when an upstream output changes (default on) | Execution model |
| `params` | the run parameters the node reads with `exuvia.param` | Run parameters and replays |
| `retries`, `retry_delay` | try a failed run again, and how long to wait first | Execution model |
| `overlap` | a scheduled fire while the last run is going: `queue` (default) or `skip` | Execution model |
| `timeout` | seconds before a run is stopped (default `EXUVIA_RUN_TIMEOUT`) | Execution model |
| `live` | re-run when a view that reads it opens (`true`, or the seconds an output stays recent enough not to) | Live nodes |
| `chart` | a Vega-Lite spec drawn over the output (below) | here |
| `tags` | labels (SQL: comma-separated) the command menu finds the node by | The command menu |
| `partition_by` | each run adds rows instead of replacing the output | Partitioned nodes |
| `key`, `on_duplicate`, `merge` | a key no two rows share, what to do when they do, and updating rows by it | Keys, Partitioned nodes |
| `runs_on` | run on a desktop runner with this label | Runners |
| `publish` | after each new output, write it to a table in a lake or warehouse (`"lake:options.ohlc"`) | Publishing |
| `push` | Python only: the output is uploaded, never computed | Push nodes |
| `attach` | SQL only: another database or data catalog to read (`-- attach: name = source`) | [Attach](#attach-other-databases-in-a-sql-node), [Data sources](#data-sources-public-catalogs-oauth-and-live-views) |
| `store` | SQL only: `parquet` (default) or `view` to bypass full storage and push filters into attached catalogs | [Data sources](#data-sources-public-catalogs-oauth-and-live-views) |
| `connection` | SQL only, a PostgreSQL or Oracle query run by the hub (`-- connection: warehouse`) | [Project grants for secrets and databases](#project-grants-for-secrets-and-databases) |

**A chart** (`chart`) shows in the node's Data tab, and in its notebook cell,
over the output's rows. It draws every row of an output up to 50,000, and a
random sample of 50,000 drawn from all of them past that (it says so under
the chart). On a chart of one view whose x is a column (not aggregated,
binned or by time unit) the two are linked: drag across a continuous x (and
y, for points) or click a category, and the rows under it show only what was
picked, out of the whole output, not only the rows drawn: the count is every
row in the selection, read with SQL once the selection stops moving. Clear
shows them all again. A chart that sets its own `params`, or layers, facets
or concatenates views, is drawn as written, without the link. A chart
draws the output's rows and loads nothing else: a `url` in its spec (a
layer's `data`, a lookup, an image) is not fetched, here or in an email,
as a view fetches nothing. A node
with several outputs opens on the one its chart draws (its first table).
A filter on the rows (below) narrows the chart too: it draws the rows that
pass it, and says how many. Pointed at, the chart shows its tools in its top
corner: save it as PNG or SVG, or open it full screen, where it fills the
window and its rows fold away under it until asked for.

**The Data tab** shows every row of a table output, whether it has ten or
ten million. A node's first run, started with **Run** in its inspector,
opens this tab once it succeeds; later runs leave the tab you are on. Only the rows in view are drawn, and they are read from the
server 500 at a time as you scroll, each page from the same run as the
first, so a run that finishes meanwhile never mixes two outputs on screen.
A row that is still on its way shows as `…`. Past about 370,000 rows the
scrollbar is a share of the way through the output rather than a row
count, because a browser lays out only so tall a page. Over the rows, each
column's header says how many values are missing and its smallest and
largest, and a line gives the output's shape and size: these come from the
output's Parquet footers, so they cost the same for any number of rows. A
notebook cell and a chart opened full screen hold the same table, with all
of what follows.

The rows can be asked for another way, and each way reads the whole output
with SQL, a page at a time like the rest:

- **Filter.** The box over the rows takes a SQL condition
  (`ticker = 'AAPL' and close > 100`), applied with Enter. What is picked
  on the chart narrows the rows the same way, and the two add up.
- **Filter with a prompt.** With a model set up (see "The agent"), a
  SQL / Prompt switch stands before the box. On Prompt the box takes the
  rows in words (`apple above 100 this year`, `the ten largest closes`), and
  Enter has the model write the condition, which becomes the filter and is
  shown under the box. Switch back to SQL to read it whole and change it.
  The model is sent the table's column names and types, its first five
  rows and the values of text columns that hold only a few; it never runs
  anything itself, and its condition runs where a typed one does. A request
  that is no filter (a total, a grouping) is refused with the reason. The
  browser remembers which of the two was last used. Like the agent, a
  prompt is for editors: a viewer has the SQL box alone.
- **Filter a column.** The funnel in a column's header filters the rows by
  that column: a test fit for its type (`contains`, `≥`, `is before`, `is
  missing`…) and a value, applied with Enter. One filter a column; they add
  up with each other and with the box, show as removable tokens over the
  rows, and a filtered column's funnel is filled.
- **Sort.** Press a column's header (the arrows after its name say it can
  be): smallest first, then largest first, then the order stored, and the
  arrow shows which. Rows that tie are ordered by every other column, so
  the pages agree with each other.
- **SQL.** The `</>` button at the box's end turns it into an editor with
  the query the table is showing, to rewrite as any DuckDB query over this
  output and every other table node (`select ticker, avg(close) from prices
  group by 1`). Its result is the table, sortable like any other. Up to
  10,000 rows are one read; a longer result whose order is not fixed should
  be sorted, by an `order by` of its own or by a column's name.
- **Completion.** Everywhere SQL is typed (the filter box, this editor,
  Query outputs, a SQL node's code, a `.sql` file) completes from DuckDB,
  as the DuckDB UI does: the filter box this output's columns first, tables
  after `from` and `join`, the columns of the tables the statement reads
  first in an expression (`p.` offers the columns of the table `from prices
  p` names), types after `::`, and DuckDB's functions with their signatures
  and documentation beside the list. Ctrl-Space opens it anywhere.

Download then saves the rows shown, all of them, not the output.

**Data**, in the project's bar between Views and Docs (`#data`), is the
database the graph builds and the external data sources it connects to, in
one place. Down its left are the graph's **Tables** (with their state and row
count), **Public data** and **Connections & OAuth** (external catalogs and
OAuth accounts; `#sources`, see
[Data sources](#data-sources-public-catalogs-oauth-and-live-views)), and
**Your queries**. A table is listed by its name in SQL: a node whose output
is a table by the node's (`returns`), and a node with several outputs once
for each table among them (`fit.coefs`, `fit.preds`).

- **A query** is any DuckDB statement over the table nodes, each a view by
  its name (`select ticker, avg(ret) from returns group by 1`), run with
  **Run query** or Ctrl/⌘Enter. Its result is a table like a node's Data
  tab: every row, read a page at a time, sorted by a column's header, with
  **Download**. Queries are kept by your browser, for each project: their
  names, their text and the text they last ran, so leaving the tab and
  coming back shows the same rows. **+** starts another, **Delete** removes
  one. **Save as node** makes the query a SQL node of the graph
  (`nodes/<name>.sql`, its description as its first `--` line): it keeps
  its rows from then on, and other nodes and views read it by its name.
- **A table** (`#data/<node>`, `#data/<node>.<output>`; a node's name
  alone opens its first table) says what it is (its description, whether
  Python or SQL makes it, its rows, when it ran), the nodes it is built
  from and those that read it (each opens that table, or the node when it
  has no table), and shows its rows as the node's Data tab does, filter,
  chart and all. Down its right, **Columns** gives each column's type,
  missing values, least and greatest value and size on disk, from the
  output's Parquet footers, so no row is read; its chevron folds it away to
  give the rows the width, and the page remembers which. A table of a node with several outputs names
  the node's outputs that are JSON ("fit also returns metrics"), which are
  not tables and not in SQL: each opens its value. **Query this table**
  starts a query of its first rows; **Show in graph** selects the node.

**The description** is the node function's docstring (the module
docstring when the function has none), or a SQL node's first `--` lines
other than settings such as `-- schedule:`. It is Markdown: the notebook
renders it as a cell's text. Start with a one-sentence paragraph, which is
all a card on the canvas shows (as plain text), then put any detail in
paragraphs, `-` lists or tables (GitHub-style, `| a | b |` rows under a
`|---|---|` line). An indented line is a code block in Markdown, so Google-
or NumPy-style `Args:` sections show as code; write them as a list instead.

Rewriting a description doesn't make the node stale. Freshness compares the
code with its descriptions taken out (every docstring in a Python node and
in the `lib/` helpers it imports, a SQL node's description lines), so an
edit that only changes them keeps the node and everything below it fresh.
The edit is still saved as a code revision. Any other change, comments and
blank lines included, is a code change.

Maths is LaTeX, typeset by [KaTeX](https://katex.org): `$…$` inside a
sentence, `$$…$$` on lines of its own for a displayed formula. A dollar
that isn't maths stays as written: a price ("$5 to $10"), a SQL parameter
(`$as_of`), anything in backticks. In Python, write a docstring with maths
as a raw string (`r"""…"""`): in a plain one, `\frac`, `\times` or `\beta`
reach the notebook as a form feed, a tab or a backspace. Keep maths out of the
first sentence, which the canvas shows as plain text.

```python
r"""Daily excess return of the index over SOFR, compounded from 100.

$$
r_t = \frac{E_t}{E_{t-1}} - 1 - r^{\text{SOFR}}_{t-1}\,\delta_t,
\qquad \delta_t = \frac{\text{days}_t}{360}
$$
"""
```

The graph is read **statically** (`ast` for Python, identifier matching for
SQL), so a broken node still shows up in the graph with its error, and nothing
runs until you ask.

**JSON outputs.** A dict, list or scalar is stored as JSON. numpy values,
pandas missing values, dates and times, decimals, sets, dataclasses and
pydantic models are converted; any other object (a fitted model, a class of
your own) fails the run, so return the numbers you need from it. NaN and
±Infinity, which JSON cannot write, are stored as `null`, and a JSON output
an older exuvia stored with them reads the same way. A DataFrame keeps its
NaN, since Parquet can hold it.

**Several outputs from one node.** When one step yields several results of
different shapes (a model fit's predictions, coefficients and metrics, or one
API call that returns two tables), return them together instead of redoing
the work in separate nodes. A dict, dataclass or pydantic model whose values
include a DataFrame is stored as named outputs: each DataFrame is a table,
anything else is JSON. Names are lowercase identifiers.

```python
@exuvia.node()
def fit(returns):
    ...
    return {"preds": preds, "coefs": coefs, "metrics": {"r2": r2}}
```

```sql
-- a table of a node with several outputs is <node>.<name> ("fit.coefs" works too)
select term, value from fit.coefs order by abs(value) desc
```

A Python node that takes `fit` gets a dict, `{"preds": DataFrame, "coefs":
DataFrame, "metrics": {...}}`. The node is still one node: one run, one
schedule, one freshness state, and the outputs downstream nodes read are
stale or fresh together. A Data tab with a picker shows each one.

**Typed outputs.** Dataclasses and pydantic models are JSON outputs too (or
several outputs, above, when a field holds a DataFrame). Annotate a
parameter with the class and it arrives as that class, built from the
upstream's output, rather than as a dict. Put the class in a `lib/` helper so
both nodes import it:

```python
from lib.models import Fit, Settings   # @dataclass Fit: preds, coefs; pydantic Settings

@exuvia.node()
def report(fit: Fit, settings: Settings):
    return fit.preds.tail(settings.window)
```

A pydantic model is validated (`model_validate`, nested models included); a
dataclass is called with the fields as keywords, one level deep. When the
output does not fit the class, the run fails and says which parameter it
could not build.

**Shared helpers** — code several nodes need lives in Python modules under
`lib/` (`lib/stats.py`, `lib/vol/surface.py`; no `__init__.py` needed), and
nodes import it with plain import statements:

```python
@exuvia.node()
def basket_corr(returns):
    from lib.stats import weighted_corr
    return weighted_corr(returns)
```

A node's code hash covers every `lib/` file it imports, directly or through
other helpers, so editing a helper marks exactly those nodes stale. Only
static `import` / `from … import` statements are tracked. Open a helper from
the workbench's **Files** tab (below) to edit it and see which nodes use it.
Besides `nodes/`,
`lib/**/*.py` and view folders (see "Views") are the only places the API and
the agent can write.

The workbench's side panel has four tabs: **Agent**, **Files**,
**History** and **Settings** (the project's packages, data sources,
environment, schedule and storage: see below). **Files** shows those files as one tree: `nodes/`, `lib/` and
each view's folder under `views/`, with each node's and view's state. It only
finds files; picking one opens it where it is edited. A node file selects the
node on the graph and opens the inspector's Code tab, a view file opens that
view's Code tab, and a helper opens in an editor in place of the graph, with
the nodes that import it and its saved versions. A helper's address is
`#files/lib/stats.py`, and `#files/<path>` opens any of these files from a
link. The chat keeps running while another tab is showing; a dot on the
Agent tab means it has something new.

## Run parameters and replays

A project can declare **run parameters** in `exuvia.json`. A node that reads
one says so, and its output is then stored once per value:

```json
{
  "name": "put-selling",
  "timezone": "America/New_York",
  "params": { "as_of": { "type": "date", "default": "today", "description": "Run date" } },
  "schedules": { "screen": "30 16 * * 1-5" }
}
```

```python
@exuvia.node(params=["as_of"])
def screen():
    day = exuvia.param("as_of")        # "2026-11-06": dates arrive as ISO strings
    ...
```

```sql
-- params: as_of
select * from screen where as_of_date <= $as_of
```

- Types are `date`, `string`, `number` and `boolean`. A `date` default of
  `today` resolves to the run date in the project `timezone`.
- **One output per parameter set.** Running for `as_of=2026-11-06` does not
  overwrite today's output; running it again is a cache hit. A node that
  declares no parameter and reads none upstream is computed once and shared.
- **On the graph.** **Parameters** in the project's bar picks the values the
  graph is shown and run at: the canvas's states, **Run stale**, a node's
  **Run** and its Data tab all follow it, so a past day can be looked at and
  run without a view. A value other than the default is marked on the button.
- **Replays.** **Replay…** under **Parameters** (for editors), `POST
  /api/backfill`, `exuvia backfill` or the agent's `backfill` tool runs the
  graph for each value in a list or date range (weekdays only by default),
  skipping values that are already fresh. Progress shows under
  **Parameters**, with a way to stop it, and is on `GET /api/backfill` and the
  event stream.
- **Time series for free.** In `query_data` and `POST /api/query`,
  `<node>__runs` unions a node's output across every parameter set that has
  run, with a `_<param>` column each (`select _as_of, count(*) from screen__runs group by 1`).
  For a node with several outputs it is `<node>.<name>__runs`. It is for
  comparing runs in SQL and views; a node that should read a growing history
  is better [partitioned](#partitioned-nodes-a-history-that-grows-each-run).
- `timezone` also sets the clock for cron schedules. `schedules` overrides or
  adds a per-node cron without editing the node file (this is what the
  schedule API writes), so an embedding app can let people schedule nodes.
  `failure_webhook` tells Slack or any URL when a scheduled run fails, and
  `failure_email` emails it (see
  [Failure notifications](#schedules-auth-and-settings)).

```bash
exuvia run my-project --param as_of=2026-11-06
exuvia status my-project --param as_of=2026-11-06
exuvia backfill my-project --param as_of --from 2026-11-02 --to 2026-11-13
```

## Partitioned nodes: a history that grows each run

Some data arrives a little at a time: a closing price a day, a reading an
hour. Returning the whole history from every run refetches it and stores a
new full copy each time; one output per `as_of` stores each day once but
gives downstream nodes only that day. A **partitioned** node keeps one
output that each run adds to:

```python
@exuvia.node(partition_by="date", schedule="0 17 * * 1-5")
def prices(universe):
    have = exuvia.partitions()             # dates already stored, oldest first; [] the first time
    start = next_day(have[-1]) if have else "2006-01-01"
    return fetch_closes(universe, start)   # rows for any number of dates
```

```sql
-- partition_by: date
select * from source where $last_partition is null or date > $last_partition
```

- **A run replaces the partitions it returns.** Each value of the
  `partition_by` column in the rows a run returns (a date) is a partition:
  those rows replace whatever that partition held, and every partition the
  run leaves out is kept. A daily run returns today's rows, a backfill ten
  years of them in one call, a correction the day it fixes. `None` or no rows
  changes nothing (a holiday). Every row needs a value in the column.
- **What it already has.** `exuvia.partitions()` lists the stored values as
  text, in order (dates and numbers sort as such); a SQL node gets the newest
  as `$last_partition` (null when there is none).
- **Downstream nodes read the whole history** as their input table, and
  `<node>` in `query_data`, views and `/api/query` is all of it.
- **Identical rows change nothing.** A partition is identified by a hash of
  its rows, so a run that returns the same rows for a day writes nothing, the
  output keeps its `artifact_id`, and downstream nodes don't run again. When
  a day does change, they do.
- **Late corrections: fetch a few days back.** The examples above fetch only
  days after the newest stored one, so a source that revises a day after
  sending it is never asked again. Since unchanged days write nothing,
  refetching a short window costs little: start from a few days before
  `have[-1]` (SQL: `date > cast($last_partition as date) - 5`), and only the
  days that changed are rewritten.
- **Parameters.** A partitioned node may read `as_of` (`params=["as_of"]`)
  to know which day to fetch, but its own parameters don't split its output:
  each `as_of` run, and a backfill over `as_of` (`POST /api/backfill`), fills
  the same history, and downstream nodes don't inherit `as_of` from it. Each
  value is still a run of its own: the node is fresh for an `as_of` only once
  it has run for it (else it is stale, "never run for as_of=…"), so a
  backfill, `exuvia run --param as_of=…` or **Run stale** runs it for each
  day it hasn't, and what reads it after. Its runs record the value they ran
  with.
- **Full refresh.** A code change marks the node stale, but its next run still
  adds to what is there: a source that only reports "now" never loses its
  history by accident. The same holds when an upstream node's output changes:
  the node runs again, but `exuvia.partitions()` still lists every stored
  day, so a node that fetches only new days leaves the old ones as they were
  built from the old input. A partitioned node that transforms an upstream
  table doesn't pick up a correction to a past day that way, and one that
  reads a list (of tickers, say) doesn't fill in history for an entry added
  to it. To rebuild from nothing, run it with a full refresh
  (`POST /api/nodes/{name}/run` with `"full_refresh": true`, `exuvia run
  my-project prices --full-refresh`, or `run_node` with `full_refresh`):
  `exuvia.partitions()` is empty for that run, and what it returns becomes
  the whole output, so a full refresh that returns no rows empties it.
  Changing `partition_by` itself needs one.
- **Sources that send part of a day: `merge=True`.** With a `key` (see
  [Keys](#keys-no-row-twice)), `merge=True` (SQL: `-- merge: true`) makes a
  run update or insert rows by key into the partitions it returns instead of
  replacing them: a run's row replaces the stored row with its key, a new key
  is added, and a stored row whose key the run didn't return stays. A feed
  that sends the morning's trades, then the afternoon's, then one corrected
  trade, keeps all of them. `on_duplicate="last"` applies to the run's own
  rows before they merge. A merged partition is digested like any other, so a
  merge that changes nothing writes nothing and runs nothing downstream; only
  the files holding the partitions a run returns are read. **A merge never
  removes a row**: to delete rows, or to move a row to another partition, run
  a full refresh, which doesn't merge: what that run returns becomes the
  whole output.
- **Columns that change.** The files are read together by column name, so a
  column added in a later run reads as null in the partitions stored before
  it, until a run rewrites them or a full refresh. A column whose type
  changes is read as a type both fit (a number and text become text) or, when
  there is none, fails to read: rebuild with a full refresh.
- **Pick a coarse partition column.** Each distinct value (cast to text) is
  a partition, so partitioning by a timestamp makes one partition per
  instant: use its date. Date-like values compact by year; any other values
  (tickers, ids) compact into a single file, and once they have, a change
  to any one partition rewrites that whole file.
- One partition column per node, and one table: a node with several outputs
  can't be partitioned. A push node can (`push=True, partition_by="date"`):
  each push replaces the partitions it holds (or, with `merge=True`, merges
  into them).

**How it is stored.** The output is a manifest of Parquet files: one per
partition as it is written, in `.exuvia/artifacts/<node>/` like every output
and uploaded to `EXUVIA_ARTIFACT_STORE` under the same keys. Every file costs a
reader a little, so exuvia compacts: once a node has more than 30 files
beyond one per year, each year's files are merged into one (dates group by
year; other values are merged together). A correction to a day inside a
merged year rewrites that year's file without it. Readers get exactly the
manifest's files, the query sandbox can open no other, and compaction never
changes the output's id, so it never makes anything stale. Each run's version
of the manifest is kept in the records database, so an earlier run's output
stays readable (`?run_id=`). Nothing deletes files no manifest uses anymore:
exuvia never deletes outputs.

**Reading it from outside.**

- `GET /api/nodes/{name}/data` and `/export` take `partitions=lo..hi`
  (either end may be left out) or one value, and read only the files that
  hold those partitions: `?partitions=2026-11-01..` is this month so far.
- `GET /api/nodes/{name}/partitions` lists the manifest: every partition with
  its row count and digest, and the Parquet files with the partitions each
  holds. Each file is `GET /api/artifacts/{name}/{artifact_id}.parquet`.

## Keys: no row twice

A duplicate row doesn't fail anything by itself: it doubles a sum, skews an
average, and the analysis is quietly wrong. Declare the columns that
identify a row and exuvia checks every output against them before storing
it:

```python
@exuvia.node(partition_by="date", key=["date", "ticker"])
def prices(universe): ...
```

```sql
-- key: sector
select sector, avg(vol_20d) as avg_vol from rolling_vol join universe using (ticker) group by 1
```

- **A run that breaks the key fails.** No row may have a null in a key
  column, and no two rows may share a key. Otherwise the run fails with how
  many rows repeat a key and the worst examples (`3 rows repeat a key (date,
  ticker), e.g. (2026-11-03, AAPL) ×2, ...`), and the node's previous output
  stays: nothing downstream sees the duplicates. A failed key isn't retried.
- **`on_duplicate="last"`** (SQL: `-- on_duplicate: last`) keeps, for each
  key, the last row in the order the node returned them, for a source known
  to send a row twice (overlapping pages, a re-sent file). The log says how
  many rows were dropped. Nulls in a key column still fail.
- **A partitioned node's key holds across its whole output**, not only the
  rows one run returns. Take a trade re-dated from the 3rd to the 4th: a run
  that returns only the 4th would leave the old copy in the 3rd, so it fails
  and names both. Return the 3rd as well, without the trade, and the run
  succeeds. `on_duplicate="last"` doesn't apply here: exuvia can't tell which
  copy is right. A node with `merge=True` can't move a row that way, since a
  merge never removes one: that takes a full refresh. A run checks its own rows against the partitions it keeps
  (only for a key without the partition column; with it, a key can't repeat
  across partitions). When the key is first declared or changes, the next run
  checks the whole stored output instead, even if it changes nothing, so an
  output that already has duplicates says so (fix it with a
  [full refresh](#partitioned-nodes-a-history-that-grows-each-run)). That is
  a scan of the key columns, under a second for five million rows.
- **A partitioned node with a key can merge** (`merge=True`): its runs update
  or insert rows by key instead of replacing whole partitions, for sources
  that send part of a day at a time. See
  [Partitioned nodes](#partitioned-nodes-a-history-that-grows-each-run).
- It works on any node that returns one table, pushed outputs included. The
  check runs in DuckDB on the control plane, over what the run wrote, so it
  is the same for Python and SQL nodes and for local and remote executors.

## Publishing: a node's output in a lake or warehouse

A node can keep a table somewhere else up to date: an Iceberg table in a
lake (R2 Data Catalog, a REST catalog over S3 or MinIO, ...) or a Postgres
table. Name the table with `publish`, and after every run that stores a
new output exuvia writes it there:

```python
@exuvia.node(partition_by="date", key=["date", "series_id"], schedule="15 18 * * 1-5",
             publish="lake:options.yields")
def yields():
    have = exuvia.partitions()
    return fetch_yields(since=have[-5] if len(have) >= 5 else "2016-01-01")
```

```sql
-- partition_by: date
-- publish: wh:analytics.daily_sales
select order_date as date, sum(amount) as sales from orders group by 1
```

`lake` and `wh` are destinations, set up by name in the project's
`exuvia.json`, or in the server's environment for every project on it. A
destination holds the credentials; node code never sees them:

```json
{
  "destinations": {
    "lake": {"kind": "iceberg", "uri": "https://catalog.cloudflarestorage.com/<account>/<bucket>",
             "warehouse": "<account>_<bucket>", "token": "${LAKE_TOKEN}"},
    "wh": {"kind": "postgres", "url": "postgresql://loader:${WH_PASSWORD}@db.internal/analytics"}
  }
}
```

```bash
# the server's, for every project on a hub (a project's own of the same name wins)
EXUVIA_DESTINATIONS='{"lake": {"kind": "iceberg", "uri": "https://catalog.example.com", "warehouse": "main", "token": "${EXUVIA_LAKE_TOKEN}"}}'
```

- **What a run sends.** A partitioned node sends only the partitions whose
  rows changed since they were last published there (each has a digest of
  its rows, see [Partitioned nodes](#partitioned-nodes-a-history-that-grows-each-run)):
  one commit deletes those partitions from the table and writes them
  again, and every other partition stays as it is. A correction to one day
  rewrites that day; a run that changes nothing sends nothing. Partitions
  the node never wrote, such as history another loader put in the table,
  are never touched; a partition it published and no longer holds (after a
  full refresh) is deleted. Any other table output replaces the whole
  table when it changes. With `merge=True` the merged partition is sent
  whole.
- **Nothing twice, nothing missed.** What reached the table is recorded per
  partition only once the destination's commit has worked, so a publish
  that fails sends the same partitions next time, and one that worked is
  never sent again. Duplicate rows can't reach it either: a `key` is
  checked before the output is stored.
- **The table.** Made on the first publish from the output's columns,
  partitioned by the `partition_by` column; a column a later output adds
  is added to it. Timestamps are written in microseconds and unsigned
  integers as signed ones. A column whose type changes so the table can't
  hold it fails the publish: change the table, or publish to a new one.
- **When it fails.** A publish is tried three times (5 then 10 seconds
  apart). If it still fails, the run stays a success (its output is
  stored, and nodes downstream read that, not the table); the error is in
  the run's log and the node's publish status, and it is reported as a
  failed run is: the [failure webhook](#failure-notifications) (with
  `"event": "publish.failed"`) and the failure email. The next run sends
  what the table is missing, or send it now with
  `POST /api/nodes/{name}/publish` (`{"full": true}` sends the whole output
  again, for a table emptied or rebuilt outside exuvia).
  `GET /api/nodes/{name}/publish` shows where it publishes, where the
  destination is set up (never its settings), and how each publish went.
- **Run parameters.** A node whose output is kept per value of its
  parameters can't publish (one table can't hold them all); a partitioned
  node fills one history over `as_of` and publishes it.
- **Downstream nodes run after the publish**, so a cascade sees the table
  as it is.
- **A copy of the project publishes to the same tables**, and starts with
  no record of what is in them: its first runs rewrite the partitions they
  hold. Point the copy's `publish` at other tables first.

Destinations:

| `kind` | Settings | Table | Install |
|---|---|---|---|
| `iceberg` | every setting but `kind`, `projects` and `catalog` is a [pyiceberg catalog property](https://py.iceberg.apache.org/configuration/): `uri`, `warehouse`, `token`, `type` (`rest` by default, `sql`, `glue`, ...), `s3.endpoint`, `s3.access-key-id`, ...; `catalog` is the catalog's name (default: the destination's), which a SQL catalog keeps with each table | `<namespace>.<table>` | `pip install 'exuvia[iceberg]'` |
| `postgres` | `url`: a `postgresql://` URL | `<schema>.<table>`, or `<table>` in `public` | `pip install 'exuvia[postgres]'` |

**Where the credentials come from.** In `exuvia.json`, `${NAME}` is one of
the project's [variables or secrets](#environment-variables-and-secrets).
In `EXUVIA_DESTINATIONS`, `${NAME}` reads only the server's `EXUVIA_*`
variables, which node processes never get, so a hub's lake credentials
stay out of every node's reach; a server destination may also list the
`"projects"` (ids) that may publish to it. A project's own destination
uses its own secrets, which its nodes can read like any variable: use the
server's for credentials node code must not have.

## State: what a node keeps between runs

Some loaders carry a little from one run to the next that isn't their
output: a cursor through a source too big to read in one run, a short
queue of items to check again later, when each item was last fetched.
`exuvia.state()` keeps it:

```python
@exuvia.node(partition_by="date", key=["date", "market"], schedule="0 */6 * * *")
def markets():
    st = exuvia.state()                      # what the last good run left, {} the first time
    page = st.get("cursor", 0)
    rows, page = sweep_catalog(start=page, pages=60)
    st["cursor"] = page                      # saved only if this run succeeds
    st["recheck"] = sorted(set(st.get("recheck", [])) | still_open(rows))[:20000]
    return rows
```

- **A dict of JSON values**: text, numbers, booleans, None, and lists and
  dicts of those, read and set like a dict (`st["k"]`, `st.get`, `del`,
  `st.update`, `st.clear()`). A value that isn't JSON fails at once.
- **Saved with a run that succeeds, and only then.** A run that fails, or
  an attempt that is retried, saves nothing, so the retry and the next run
  start from where the last good run left off. It is saved after the run's
  output is stored: should the server stop between the two, the next run
  repeats a page rather than skipping one (a partitioned node with a `key`
  stores the repeat once).
- **One per node**, whatever parameters a run has, at most 1 MB as JSON (a
  run that leaves more fails). The data itself belongs in the output.
- **A full refresh starts from an empty state**, and what that run leaves
  replaces it.
- `GET /api/nodes/{name}/state` shows it, with the run that saved it, and
  `PUT /api/nodes/{name}/state` (`{"state": {...}}`) replaces it: set a
  cursor back, or `{}` to start over. Python nodes only, wherever they run
  (the project's executor, a remote one, or a runner); outside a run (a
  notebook, a test) `exuvia.state()` is an empty state that is never saved.

## Progress: reporting work inside a running node

When a single node does most of a run's work, it can report structured
progress directly with `exuvia.progress(...)` instead of printing counters
to stdout:

```python
@exuvia.node()
def ingest():
    files = list_files()
    for i, path in enumerate(files, 1):
        process(path)
        exuvia.progress(completed=i, total=len(files), unit="files", phase="Parsing")
    return build_table()
```

- **`total` is optional** (`total=None` for streaming or unknown totals);
  `unit` and `phase` are short optional labels.
- **Shown in views and the workbench.** Views following a `run()` request
  read the latest update per authorized read node via `tracked.nodeProgress[node]`
  on `useRun(requestId)`, `runStatus(requestId)`, and `onRun(fn)`, alongside
  the batch node counts (`tracked.progress`). The workbench displays it on
  the canvas card, Activity panel, Notebook cell, and Inspector.
- **Out-of-band, attempt-keyed, and private.** Updates work across local
  execution, remote executors (`exuvia executor`), and `runs_on` runners;
  bursts are rate-limited and coalesced automatically, preserved across
  reconnects, cleared on retry/cancellation/failure/completion, and never
  leak raw logs or undeclared upstream nodes to views.

## Data sources: public catalogs, OAuth and live views

External datasets and connected accounts live in one place inside the
project's **Data** tab, alongside the tables the graph builds and your saved
queries:

- **Public data** (`Data → Public data`) holds zero-credential data catalogs
  ready to browse and query immediately: **Public S3 & Open Data**
  (`public_s3`), **Hugging Face Datasets** (`huggingface`), and any custom
  declarative JSON catalog with `"auth": "none"`.
- **Connections & OAuth** (`Data → Connections & OAuth`) holds authenticated
  cloud catalogs (**BigQuery Public Data**, **Iceberg REST Catalog**) and
  hub OAuth 2.0 integrations configured under **Admin → Integrations** or
  `EXUVIA_INTEGRATIONS`. When a catalog pairs with a hub OAuth provider (such
  as `bigquery_public` and the bundled `bigquery` OAuth plugin), both appear
  together as one entry with connect/reconnect actions and live schema
  browsing.

Reach the full-width explorer from the **Data** tab's left rail, directly at
`#sources` (overview) or `#sources/<id>` (one source open), from
**+ New node → From a data source…** on the canvas, or from the compact
**Settings → Data sources** summary in the side panel.

### Bundled data catalogs

Every bundled catalog attaches in a SQL node with one `-- attach:` line,
without hand-wiring remote URLs or DuckDB secrets:

| Catalog | Header | Auth & environment | What it reads |
|---|---|---|---|
| **Public S3 & Open Data** | `-- attach: open = public_s3` | None | Public Parquet, CSV, JSON and GeoJSON datasets on S3 and HTTPS (NYC TLC taxi trips, `open.nyc_taxi.zones`, `open.nyc_taxi.zone_geometries`, NOAA GHCN-Daily weather `open.climate.noaa_tmax_2025` & `open.climate.noaa_stations`, Natural Earth `open.geo.world_countries` WGS84 polygons, Netflix Top 10 on S3, Overture Maps STAC) plus macros like `open.nyc_taxi.yellow('2024-02')` and `open.climate.noaa_daily('2025', 'TMAX')`. Scoped anonymous S3 secrets never collide with hub credentials; lazy view binding means unreferenced tables incur zero network calls. Run `select * from open._tables` to list every table and template, or try `examples/nyc_taxi` and `examples/climate_warming`. |
| **Hugging Face Datasets** | `-- attach: hf = huggingface` | None (optional `HF_TOKEN` for gated or private repos) | Parquet, CSV and JSONL datasets streamed over `hf://` through table macros: `hf.parquet(repo, path)`, `hf.csv(repo, path)` and `hf.json(repo, path)` (for example `hf.parquet('stanfordnlp/imdb', 'plain_text/train-00000-of-00001.parquet')`). Run `select * from hf._tables` for examples. |
| **BigQuery Public Data** | `-- attach: bq = bigquery_public` | `BIGQUERY_BILLING_PROJECT` (or `GOOGLE_CLOUD_PROJECT`; 1 TiB/month free tier) + bundled `bigquery` OAuth plugin (`BIGQUERY_ACCESS_TOKEN`), `BIGQUERY_SERVICE_ACCOUNT_JSON`, or ADC | Google Cloud `bigquery-public-data` via DuckDB's `bigquery` community extension. Use `-- attach: bq = bigquery` (or set `BIGQUERY_PROJECT`) for your own GCP project, with optional `BIGQUERY_DATASET` and `BIGQUERY_LOCATION` (default `US`). In Python nodes, `exuvia.connectors.bigquery.dry_run(sql)` estimates scanned bytes at zero cost and `exuvia.connectors.bigquery.query(sql, max_bytes_billed=...)` enforces a dry-run byte cap (`BIGQUERY_MAX_BYTES_BILLED`, default 1 GiB) before executing. |
| **Iceberg REST Catalog** | `-- attach: lake = iceberg_rest` | `ICEBERG_ENDPOINT`, `ICEBERG_WAREHOUSE`, optional `ICEBERG_TOKEN` and `ICEBERG_S3_*` (`ENDPOINT`, `REGION`, `KEY_ID`, `SECRET`, `URL_STYLE`, `USE_SSL`) | Any Iceberg REST catalog (Cloudflare R2 Data Catalog, Lakekeeper, Apache Polaris, Tabular, AWS Glue Iceberg REST), attached read-only. |

Hub OAuth 2.0 integrations that are not paired with a SQL catalog (such as
the bundled **Moomoo** OpenAPI plugin or custom providers from **Admin →
Integrations** / `EXUVIA_INTEGRATIONS`) also live in **Data → Connections &
OAuth**. Connecting an account seals its token per project and exposes it as
`os.environ["<ENV_VAR>"]` to every node and schedule in the project (see
[Admin-configured integrations (OAuth 2.0)](#admin-configured-integrations-oauth-20)).

### Live catalog browsing and agent tools

Opening any catalog in **Data → Public data** or **Data → Connections &
OAuth** drills down live without writing SQL first:

1. **Schemas** — lists namespaces, datasets, or sample Hugging Face repos
   alongside any parameterized dataset templates.
2. **Tables** — lists tables and macros inside a schema with format,
   qualified SQL name and **Copy SQL**. Connector catalogs whose required
   variables are not set yet still list curated example tables with a direct
   **Set `<VAR>`** button to **Settings → Environment**.
3. **Preview** — fetches up to 20 sample rows with column names and DuckDB
   types, a **Copy SQL** button, a **Bypass storage (`-- store: view`)**
   switch (on by default), and one-click **Create view node** / **Create SQL
   node** to add the table to the graph.

The same read-only browser is available over HTTP and to the agent (and MCP
clients):

- **HTTP API:** `GET /api/catalogs` lists every discovered catalog with its
  readiness and missing environment variables; `GET /api/catalogs/{id}`
  returns one catalog's manifest, tables, templates and env status;
  `GET /api/catalogs/{id}/browse` (`?schema=`, `?table=`, `?limit=20`,
  clamped 1–100) returns schemas, tables, or a bounded live preview with
  ready-to-use `sql` (`-- store: view`) and `materialized_sql` snippets.
  Browsing is strictly read-only and never returns secret values.
- **Agent and MCP tools:** `list_catalogs` discovers available catalogs and
  their readiness, `describe_catalog` inspects a catalog's tables, templates,
  env vars and setup notes, and `browse_catalog` drills into schemas, tables,
  column types and sample rows before writing a node.

### Bypassing storage for big data

By default (`-- store: parquet`), a SQL node writes every row it returns into
Exuvia's Parquet store. For large external datasets where copying gigabytes
into Exuvia makes no sense, add `-- store: view` to the SQL header:

```sql
-- NYC yellow taxi trips for January 2024, queried live on demand.
-- attach: open = public_s3
-- store: view
select * from open.nyc_taxi.yellow_2024_01
```

- **Preview sample + full schema.** Running a `-- store: view` node describes
  the full schema and stores only a **200-row preview sample** in Exuvia so
  the node's Data tab still shows its columns, types and sample rows (with a
  banner noting full output is not stored and a `sql · view` badge in the
  inspector).
- **Live pushdown to downstream SQL and Python nodes.** When any downstream
  node runs — on either the local executor or a remote executor — Exuvia
  expands upstream `-- store: view` nodes transitively in topological order
  as DuckDB `TEMP VIEW`s, re-attaching their declared catalogs and binding
  their parameters. Filters, limits, aggregations and column projections push
  straight into S3, Hugging Face, BigQuery or Iceberg before the downstream
  node materializes its smaller output:

```sql
-- Hourly trip totals materialized in Exuvia from the live view above.
select date_trunc('hour', tpep_pickup_datetime) as pickup_hour,
       count(*) as trips,
       avg(fare_amount) as avg_fare
from nyc_taxi_yellow
where passenger_count >= 2
group by 1
order by 1
```

```python
"""Python downstream node reading a -- store: view lazily via DuckDB."""
import duckdb
import exuvia


@exuvia.node()
def airport_summary(nyc_taxi_yellow: duckdb.DuckDBPyRelation):
    return duckdb.sql(
        "select RatecodeID, count(*) as trips, avg(total_amount) as avg_total "
        "from nyc_taxi_yellow where RatecodeID in (2, 3) group by 1"
    )
```

  Annotate the Python parameter with `duckdb.DuckDBPyRelation` to keep it
  lazy and push filters down through `duckdb.sql(...)` (other table input
  annotations in [Nodes](#nodes), as well as default pandas DataFrames, work
  too and materialize the view when loaded).
- **Incompatible SQL headers.** Because `-- store: view` does not store the
  full output, it cannot be combined with `-- partition_by:`, `-- key:`,
  `-- merge:`, `-- publish:`, `-- runs_on:`, or `-- connection:`.

### Custom catalogs: project JSON, `EXUVIA_CATALOGS` and entry points

Catalogs are secret-free JSON manifests (`schema_version: 1`) discovered in
this order, where later sources override earlier ones with the same `id`:

1. **Bundled manifests** in `exuvia/catalog_plugins/*.json`.
2. **Python package entry points** in the `exuvia.catalogs` group (each entry
   point resolves to a manifest dict, JSON string, `Path` or zero-arg
   callable returning one).
3. **Host-wide catalogs** configured in the `EXUVIA_CATALOGS` environment
   variable as a JSON list of up to 50 manifests.
4. **Project-local manifests** saved under `catalogs/<id>.json` in the
   project folder.

To install a declarative catalog into a project from the workbench, click
**+** next to **Public data** (or **Install catalog** on `#sources`) and
paste its manifest JSON (`POST /api/catalogs/install`; remove it later with
**Remove** or `DELETE /api/catalogs/{id}`). Only `kind: "declarative"`
manifests can be installed into a project through the UI or API;
`kind: "connector"` catalogs come from bundled plugins, installed Python
packages or `EXUVIA_CATALOGS`.

```json
{
  "schema_version": 1,
  "id": "acme_open",
  "name": "Acme Public Parquet",
  "description": "Quarterly market snapshots on S3.",
  "kind": "declarative",
  "auth": "none",
  "default_alias": "acme",
  "extensions": ["httpfs"],
  "secrets": [
    {
      "type": "s3",
      "region": "us-east-1",
      "scope": "s3://acme-public-data"
    }
  ],
  "tables": [
    {
      "schema": "markets",
      "name": "snapshots",
      "uri": "s3://acme-public-data/snapshots/*.parquet",
      "format": "parquet",
      "options": {"hive_partitioning": true},
      "description": "Partitioned quarterly snapshots."
    }
  ],
  "templates": [
    {
      "schema": "markets",
      "name": "snapshot_month",
      "uri_template": "s3://acme-public-data/snapshots/{year_month}.parquet",
      "params": {"year_month": "2026-01"},
      "format": "parquet",
      "description": "Single month snapshot: acme.markets.snapshot_month('2026-02')."
    }
  ],
  "setup_notes": "Attach with `-- attach: acme = acme_open`."
}
```

Manifests never hold credentials. Authenticated declarative catalogs set
`"auth": "env"` (or `"oauth"`), list their required variables in `env_vars`,
and reference those variable names inside `secrets` (`type` of `s3`, `gcs`,
`r2`, `huggingface` or `http`, with `token_env`, `key_id_env` and
`secret_env` resolved from the run's environment). With `"auth": "none"`
buckets are read anonymously, whatever AWS credentials the machine has. Supported table formats
are `parquet`, `csv`, `json`, `geojson` and `iceberg`, with optional DuckDB reader
`options` (`hive_partitioning`, `union_by_name`, `filename`,
`binary_as_string`, `ignore_errors`, `compression`). A `csv` table also takes
the options that describe the file's layout:

| Option | Value |
| --- | --- |
| `header` | whether the first line names the columns |
| `delim` | what separates the columns: `"\t"` for a tab-separated file |
| `skip` | how many lines to skip at the top of the file |
| `comment` | the character that starts a comment line, such as `"#"` |
| `names` | the column names, as a list, in the file's order |
| `quote` | the character around a quoted value; `""` for none |
| `nullstr` | the text that means no value, such as `"NA"`, or a list of them |
| `all_varchar` | `true` reads every column as text |
| `types` | DuckDB types for some columns, by name: `{"mass": "DOUBLE"}`. Scalar types only; the other columns are detected |

So a tab-separated file that writes its header and its date as comments
(`#JCAT`, `Satcat`, `Name`, then `# Updated 2026 Dec 21`) becomes a table
with named columns:

```json
{
  "schema": "main",
  "name": "satcat",
  "uri": "https://example.com/satcat.tsv",
  "format": "csv",
  "options": {
    "delim": "\t",
    "quote": "",
    "skip": 2,
    "header": false,
    "names": ["JCAT", "Satcat", "Name"],
    "nullstr": "-",
    "types": {"Satcat": "VARCHAR"}
  }
}
```

A file in `catalogs/` that is not a valid manifest is left out of the list,
and the others still work. A node that attaches its `id` fails with the
file's name and what is wrong with it; the file's name stands for the `id`
when that cannot be read. This holds too when the `id` is that of a bundled or
host catalog, which is not read in its place. `GET /api/catalogs` and the
`list_catalogs` tool give the same under `invalid`.

## Attach: other databases in a SQL node

A SQL node reads more than other nodes' outputs: anything DuckDB can
attach. Name each database in the header, and it is attached under that
name, read-only unless the node says otherwise, before the SQL runs:

```sql
-- Revenue by customer: the CRM in Postgres, orders in a DuckDB file.
-- attach: crm = postgres:host=db dbname=crm user=reader password=${CRM_PASSWORD}
-- attach: shop = data/shop.duckdb
select c.name, sum(o.amount) as revenue
from crm.public.customers c join shop.main.orders o on o.customer_id = c.id
group by 1
```

- **What can be attached.** Whatever `ATTACH` takes: a DuckDB or SQLite
  file, a path on S3 or over HTTP, `postgres:`, `mysql:`, `sqlite:`,
  `ducklake:` and `md:` (MotherDuck) strings. A target with options gives
  them in parentheses, as `ATTACH` does:
  `-- attach: wh = 'warehouse' (TYPE iceberg, ENDPOINT 'https://catalog.example.com')`.
  DuckDB loads the extension a type needs. Several `attach` lines attach
  several databases.
- **Read-only by default.** The options go into `ATTACH` as written, and
  `READ_ONLY` is added unless they say `READ_ONLY` or `READ_WRITE`. It is a
  default, not a guard: the node's own SQL can attach the same database
  again `READ_WRITE`, as it can run any SQL.
- **Secrets stay out of the file.** `${NAME}` is filled in when the node
  runs, from the run's environment: the project's variable or secret `NAME`
  (see
  [Environment variables and secrets](#environment-variables-and-secrets)),
  or any other variable that environment has. Only the project's secrets
  are masked in the log and in errors.
- **Its tables are not nodes.** `crm.public.orders` is the CRM's table even
  when a node is called `orders`. An attached name can't be a node's name.
- **Connectors**, for a source that needs code to set up: a module that
  defines `CONNECTOR`, an `exuvia.attach.Connector` whose `attach(con,
  alias)` attaches it. `-- attach: lake = lobster` is the Lobster lake
  (`exuvia.connectors.lobster`, configured by its `LOBSTER_ICEBERG_*`
  variables); `lib.<module>` is one of the project's:

```python
# lib/minio_lake.py
import os

from exuvia.attach import Connector

class MinioLake(Connector):
    def attach(self, con, alias):        # a DuckDB connection, and the name from the header
        con.execute("LOAD iceberg")
        con.execute(
            "CREATE SECRET (TYPE S3, ENDPOINT 'minio:9000', URL_STYLE 'path', USE_SSL false, "
            "KEY_ID $key, SECRET $secret)",
            {"key": os.environ["MINIO_KEY"], "secret": os.environ["MINIO_SECRET"]},
        )
        con.execute(f"ATTACH 'warehouse' AS {alias} (TYPE ICEBERG, ENDPOINT 'http://catalog:8181', "
                    "AUTHORIZATION_TYPE 'none', READ_ONLY)")

CONNECTOR = MinioLake()
```

- **Data catalog plugins.** Bundled and custom catalogs (`public_s3`,
  `huggingface`, `bigquery_public`, `iceberg_rest`, project `catalogs/*.json`,
  `EXUVIA_CATALOGS` and `exuvia.catalogs` entry points) attach by name the
  same way and can be browsed live in **Data → Public data** and **Data →
  Connections & OAuth**; see
  [Data sources](#data-sources-public-catalogs-oauth-and-live-views).
- **Bypassing storage for big data (`-- store: view`).** To avoid copying
  large external tables into Exuvia's Parquet store, add `-- store: view` to
  the SQL header so Exuvia keeps a 200-row preview sample and pushes
  downstream filters and column projections directly into the attached
  source; see [Bypassing storage for big data](#bypassing-storage-for-big-data).

A node stores what it reads from an attached database like any other
output (unless it sets `-- store: view`), so the nodes below it, the Data
tab and views read the stored rows, never the database. Data there can
change without the node knowing: give the node a `schedule` or
`live=<seconds>` to read it again. `ATTACH` statements before the node's
query work too, but the header adds read-only by default, secrets and
connectors. Python nodes attach with DuckDB themselves.

## Push nodes: data from someone's desktop

Some data only exists on one person's machine, or can only be read
there:

- a licensed data terminal or desktop app whose API answers on that
  machine's `localhost`, signed in as that person;
- the output of another analysis process that runs on a desktop (a model,
  a spreadsheet, a vendor tool) and writes its results locally;
- a file share or database only the office network reaches.

Neither the hub nor an executor can pull from it. A **push node** stands for
that data in the graph, and a script on the machine that has it uploads each
new version:

```python
"""Overnight scores from the risk model on the quant desk's workstation."""
import exuvia


@exuvia.node(push=True)
def model_scores():
    ...  # never run: the output is pushed
```

On the desktop, from Python:

```python
import exuvia

df = ...  # read it with the vendor's SDK, Excel, whatever that machine has
exuvia.push("https://exuvia.example.com/p/research", "model_scores", df, note="desk 4")
```

or with the CLI, from a `.parquet`, `.csv` or `.json` file:

```bash
exuvia push model_scores scores.csv --url https://exuvia.example.com/p/research --note "desk 4"
```

- **Each push is a run** of the node, triggered `push`, with who pushed it
  and the note in its log. Freshness, history, views and downloads treat
  it like a computed output, and a new output cascades to the nodes that
  read it. Pushing the same data again makes the same output, which stops
  the cascade.
- **Nothing on the hub runs it.** Runs leave push nodes out, and running one
  by name (from the workbench, the API or the agent) says it is pushed. Until
  the first push it shows `new`, "waiting for a push", and a node reading it
  fails with "has not been pushed yet". A push node takes no upstream nodes
  and has no schedule: schedule the script on the desktop (Task Scheduler,
  cron) instead. Editing the node file doesn't make the pushed output stale.
- **Parameters.** A push node may declare run parameters
  (`push=True, params=["as_of"]`); each push is for one set of values
  (`params={"as_of": "2026-11-20"}`, `--param as_of=2026-11-20`), so a
  day's snapshot can be pushed late without replacing today's.
- **What it sends.** A DataFrame (pandas, polars or pyarrow) or a `.csv` goes
  as Parquet, stored exactly as a node's returned DataFrame is; a JSON-able
  value or a `.json` file as JSON. One push is one output: several tables are
  several push nodes. The hub takes uploads up to 1 GB
  (`EXUVIA_PUSH_MAX_MB`).
- **Who may push.** Pushing changes the project, so it needs edit access.
  The token is `EXUVIA_API_TOKEN` (or the file `EXUVIA_API_TOKEN_FILE`
  names), or `token=`: your own agent token from the workbench's account
  menu, or the server's. As with `exuvia env`, plain http is refused unless
  the server is on the same machine (`--allow-http`, `allow_http=True`).
  Over HTTP it is `POST /api/nodes/{name}/push` with the Parquet
  (`Content-Type: application/vnd.apache.parquet`) or JSON
  (`application/json`) as the body, `?params=` a JSON object and `?note=` a
  line for the log. Another content type needs `?format=parquet|json`; a
  body sent as a form or as `text/plain`, which any web page can send, is
  refused (415).
- **Several related tables.** When one node joins several push nodes (a
  fact table and its lookups), push them together, so nothing downstream
  is built from new lookups and old facts, and the join is rebuilt once
  rather than once per push:

  ```python
  exuvia.push_many(url, {"lookup_a": a, "lookup_b": b, "facts": facts})
  ```

  ```bash
  exuvia push lookup_a a.parquet lookup_b b.parquet facts facts.parquet --url ...
  ```

  Each is pushed with its cascade held (`cascade=False`, `?cascade=false`
  over HTTP, `--no-cascade` on the CLI), and then one cascade runs from all
  of them: `POST /api/cascade` with `{"nodes": [...], "params": {...}}`
  (`"wait": <seconds>` waits and reports as `POST /api/run` does). A push
  that fails stops the batch before the cascade; push again, since unchanged
  data makes the same output and costs nothing. Until the cascade, the
  nodes downstream show `stale` and keep their last output, all built from
  the earlier inputs. A push's answer lists the nodes downstream it started
  (`cascade`), and those it left alone: the ones already up to date
  (`up_to_date`), and the ones a run already going on the same inputs will
  bring up to date (`already_running`, `{node: that run's id}`).
  `POST /api/cascade` and `push_many` answer the same way, so pushing
  unchanged data starts nothing and says so: `exuvia push` prints
  `already up to date: side` and `already running: joined (run 3f9c2a1b7d4e)`.
  (Before `already_running`, `up_to_date` held both kinds; it now holds only
  the nodes that are up to date, and an older `exuvia push` leaves the others
  out.)
  `POST /api/run` names, for each node it found `cached`,
  the run that made its output (`cached: {node: {output_from, trigger,
  finished}}`): a cascade that has just rebuilt it, say.
- **Licences.** Licensed data usually comes with limits on who else may see
  it. A hub that others can read, or a share link, may take it past them:
  check the terms before pushing it somewhere shared.

To have the hub schedule the node and keep its code, and the desktop only
run it, use a runner instead (below).

### Runners: nodes that run on someone's desktop

A push node needs a script of your own on the desktop. A **runner** runs
the node itself there: the hub keeps its code, schedule, history and the
graph around it, and hands each run to the desktop. Use one to read data
only that desktop has, or to spread heavy runs over people's workstations
instead of the hub's own executors.

```python
"""Daily closes from the licensed data terminal on the trading desk."""
import vendor_feed  # the vendor's SDK, listed in the project's pyproject.toml
import exuvia


@exuvia.node(runs_on="desk", schedule="15 17 * * 1-5")
def desk_closes():
    ...  # runs on the desktop, against that person's terminal login
```

(SQL: `-- runs_on: desk`.) On the desktop, signed in with your own agent
token from the workbench's account menu:

```bash
EXUVIA_API_TOKEN=... exuvia runner --url https://exuvia.example.com --label desk
```

- **It dials out.** The runner long-polls the hub over HTTPS for runs of
  nodes with its labels (`--label`, repeatable), runs each one with the
  usual subprocess runner, streams the log back and uploads the output,
  which the hub checks by its hash. Nothing has to reach the desktop, so it
  works behind NAT or a corporate firewall. Runners on several machines
  can share a label: each run goes to whichever of them claims it first, so
  starting more of them spreads the load.
- **Bound to a person.** A runner takes runs only from projects its owner
  (the agent token's person) can edit, and only it can answer for a run it
  took. `GET /api/runners` lists your runners, online or not, and the runs
  waiting for one.
- **Code approval.** Anyone who can edit the project, the agent included,
  could otherwise run code on your desktop. So a runner runs only code you
  have approved on that machine: the node's file, the `lib/` files it
  imports and the project's `pyproject.toml`, `uv.lock` and `exuvia.json`,
  by their hash. New or changed code shows its diff from the version you
  last approved and waits for a yes when the runner is in a terminal. In the
  background, the run fails saying so, the code is kept, and
  `exuvia runner approve` shows it and approves it; the next run (a retry,
  the next schedule) goes ahead. Approvals live on the desktop
  (`EXUVIA_RUNNER_HOME`, default `~/.exuvia/runner`): the hub can't grant one.
- **Only what it needs.** The runner gets that node's code, not the whole
  project, and only the project variables its files name (`FEED_KEY` in
  `os.environ["FEED_KEY"]`), not every secret. The hub's and the runner's
  own settings (`EXUVIA_*`) never reach the node, save the runner's own
  `EXUVIA_NODE_LLM_*` model endpoint (the hub's is not sent). Packages in the
  project's `pyproject.toml` are installed on the desktop with `uv`, as the
  hub's installer does.
- **Offline desktops.** A run waits ("waiting for a runner labelled
  desk", and whether one is online) until a runner takes it, for
  `EXUVIA_RUNNER_WAIT` seconds (default 3600), then fails; a runner that goes
  quiet for `EXUVIA_RUNNER_SILENCE` seconds (default 120) fails the run it
  held. Nodes downstream keep reading the last good output, as after any
  failed run, and `retries` tries again. A run waiting for a desktop takes
  none of the hub's run slots (`EXUVIA_MAX_PARALLEL`). Cancelling it on the
  hub stops it on the desktop too.
- **Sources only, for now.** A `runs_on` node takes no upstream nodes, so no
  large output is shipped down to a laptop; it can't be live either. Read
  its output from nodes downstream, which run on the hub as usual.
- **Licences.** The same as for push nodes: check the data's terms before
  its output lands where others can read it.

`exuvia runner --once` waits for one run and stops; `--name` names the
runner on the hub (default: the machine's name). A run needs `exuvia serve`
or `exuvia hub`: `exuvia run` has nothing to hand it to.

## Views

A **view** is custom UI over node outputs, kept apart from the graph's
code (the canvas still draws each one under the nodes it reads). In a
notebook the UI lives in each cell and is built from Python: widget calls, or
HTML and JavaScript held in strings. Here the nodes compute outputs in Python
and SQL, and a view is front-end code that only reads them: TypeScript, React
and CSS in files of their own, with components, imports and types. The
canvas, inspector and SQL box stay as they are.

How a view works, in short ("Rendering a view" below has the detail):

1. Nodes run and store their outputs. A view never runs anything; opening
   one re-runs only the nodes marked live (see [Live nodes](#live-nodes-current-data-when-a-view-opens)).
2. The view's `view.json` names the nodes it reads. Those are the only
   outputs it can reach, and they are its edges on the graph.
3. The workbench loads the view's files into a sandboxed frame, compiles them
   in the browser (there is no build step and no `npm install`) and renders
   the entry file's default export.
4. The code asks for data through the `exuvia` module: `useTable("node")` for
   a whole output, `useQuery("select …")` for DuckDB SQL over the nodes it
   reads. Tables arrive as typed Arrow data, not as HTML or JSON text.
5. When a run replaces an output the view reads, its hooks reload. When one
   of its files is saved, the frame is rebuilt.

The agent writes views with the same kind of tools it has for nodes. Whoever
wrote it, a view runs in the sandbox and can only read. What it may ask the
page to do for the person looking (copy its link, open the Share dialog, run
the nodes it reads) is listed in its `view.json`, and the page does it in its
own dialogs, after a click (see [Who is looking, and what a view can ask for](#who-is-looking-and-what-a-view-can-ask-for)).

Views are React, rendered inside the workbench. An app written in anything
else reads the same outputs over HTTP, as Arrow streams or Parquet files (see
[Binary data](#binary-data-arrow-and-parquet)).

A view is a folder `views/<name>/` next to `nodes/` and `lib/`, holding a
`view.json` manifest and its source files:

```
views/vol_board/
  view.json
  App.tsx
  components/Chart.tsx
  styles.css
```

```json
{
  "title": "Vol board",
  "description": "Realized vol per ticker, as of the selected date",
  "runtime": "react",
  "entry": "App.tsx",
  "reads": ["rolling_vol", "universe"]
}
```

- **`reads` is the whole of what a view can see**: the outputs of those nodes,
  nothing else. Like a node's upstreams it gives the graph edges, a state, and
  the list of outputs a view depends on.
- **Rendering never runs compute.** A view reads outputs that exist; it does
  not trigger runs. Work a view needs belongs in a node it reads. The one
  exception is a node its author marked live: opening the view re-runs it
  while the view shows the output it has (see
  [Live nodes](#live-nodes-current-data-when-a-view-opens)). A view that
  lists `run` in `actions` can also offer a button that asks an editor to
  run what it reads, which they confirm in the page's dialog.
- `runtime` is `react` (the default and, for now, the only one) and `entry`
  is the component file (`App.tsx` by default; `.tsx`, `.ts`, `.jsx` or
  `.js`). `title` defaults to the folder name.
- `docs` lists the project documents whose Markdown the view shows with
  `useDoc` (`["README", "backtest", "research/notes"]`, named as
  `[[doc:…]]` names them). A view can *link* to any document, node or view
  without listing it (`<Link to="doc:backtest">`, below).
- `actions` lists what the view may ask the page to do: `copyLink`,
  `share` and `run` (see [Who is looking, and what a view can ask for](#who-is-looking-and-what-a-view-can-ask-for)).
  A view that lists none can ask for none.
- `canvas` pins the view on the graph's canvas, rendered live: `true` (a
  card 560 by 360 pixels) or `{"width": 800, "height": 400}` (280 to 1600
  wide, 180 to 1200 high). Without it the canvas shows the view as a small
  card under the nodes it reads (see [The canvas](#the-canvas-stages-views-and-activity)).
- `card` names the picture among its files that a link to the published view
  shows (see [The card a link shows](#the-card-a-link-shows)).
- View names follow the node-name rule (snake_case). Files are text with one
  of `.tsx .ts .jsx .js .css .json .html .md .svg`, at most 512 KB each, or
  a picture, font, sound or 3D model (`.png .jpg .jpeg .webp .avif .gif
  .woff2 .mp3 .glb`), at most 5 MB each and 20 MB for the view's together,
  in plain relative paths (up to 8 levels); other files in the folder are not
  part of the view and `node_modules/` is ignored. A picture over the limit
  is an error on the view that names the file.
- Views are read **statically**, like nodes: a missing or broken `view.json`,
  an unknown key, a missing entry file or a `reads` entry naming a node that
  does not exist still lists the view, with a `parse_error`.
- Every file of a view is **versioned** like node files (see "Execution
  model"), so any version can be restored and a deleted view brought back.
  The file watcher picks up edits made on disk.
- Views are not shipped to a remote executor: no node can read them, so
  editing a view never ships a new project bundle.

`GET /api/project` (and `GET /api/views`) list each view with its `state` for
the requested parameter set, derived from the nodes it reads:

| `state` | |
|---|---|
| `ready` | every read node has a fresh output for this parameter set |
| `missing` | a read node has no output for it yet (`reason` names them) |
| `stale` | every read node has an output, but one is out of date or being refreshed (`reason` names them and their state) |
| `error` | the view itself is broken; `reason` is its `parse_error` |

Each view also carries `outputs`: per read node, its state, `kind` and the
`artifact_id` of the output the view would show now. Artifact ids name their
content, so a client can fetch `/api/artifacts/{node}/{artifact_id}.parquet`
once and cache it for good. For a node with several outputs, `kind` is
`multi` and `parts` lists them (`name`, `kind`, `rows`). `live` lists the
live nodes it depends on, those it reads and those upstream of them. `hash` covers
every file of the view and the project's npm packages, so a client can tell
when what the view runs changed.

### Rendering a view

The UI's **Views** mode (next to the graph) lists the views with their state
and reason, shows the nodes each one reads (click one to open it on the
canvas), lets you pick the run parameters, and renders the selected view.
Compile and runtime errors from the view are listed under it with the file
and line they came from; click the file to open it. `examples/markets` ships one
(`views/vol_board`).

**What the agent learns of it.** A view's code runs only in the browser, so
the page tells the server what each version did
(`POST /api/views/{name}/report`): that it rendered, or a compile or runtime
error with its file and line. The view's entry carries the last report for its current
version as `browser`, and the agent's view tools say it: `write_view_file`
waits a few seconds for it, so the agent sees its view crash and fixes it
instead of calling it done. For that, the workbench renders each new version
of a view once out of sight, for someone who can edit, whether or not it is
open in Views; a view nobody has rendered since it changed says so.

A view that rendered can still draw nothing, so the page sends its console
as well (`POST /api/views/{name}/log`): every `console.debug`, `log`,
`info`, `warn` and `error` of the view and of the libraries it uses (Vega
warns there about a field it did not find or an encoding it dropped), and
every error thrown, in order, each with the seconds since the view loaded
and the view file and line it came from when the stack names one.
`GET /api/views/{name}/log` returns the console of the current version, from
the page heard from last; a line repeated is counted, not kept twice, and a
console holds 300 lines. The agent gets the warnings and errors with the
result of a write (`console`) and the whole of it with `read_view_log`, so a
`console.log` it adds to a view is a way to see a value. Like the report,
the console is kept in memory, for the version that is current.

**Seeing a view.** The agent's `screenshot_view` returns a picture of the
view as a browser draws it (`width`, `height`, `dark`, `params`), so an
empty chart or a table cut off shows; it needs the headless browser of
[Pictures of views](#pictures-of-views-a-headless-browser).

**Trying a view's controls.** Rendering without an error does not show that
a brush selects anything, so the agent can try a view as a person would.
`interact_view` takes a list of steps: an open workbench loads the view's
current version in a frame of its own, out of sight (1024 by 720 unless
`width` and `height` say otherwise, `dark` for the theme), replays them and
sends back what each did, the requests the view made meanwhile (its queries,
with their SQL) and that frame's console.

| Step | What it does |
| --- | --- |
| `{"click": sel}`, `{"hover": sel}` | in the element's middle, or `at` a place |
| `{"fill": sel, "value": text}` | type into a field, or pick a select's option |
| `{"press": "Enter", "on": sel}` | a key (`Shift+Tab` for a chord), by default on what has the focus |
| `{"drag": sel, "from": [x, y], "to": [x, y]}` | press, move in `moves` steps (8), release: a brush, a slider |
| `{"wait_for": sel}`, `{"wait_ms": 300}` | until it is there (`timeout` ms, default 5000), or a pause |
| `{"read": sel}` | the element's text, box and value, and how many match |
| `{"eval": "expression"}` | JavaScript in the view's frame, awaited, answered as JSON |

A selector is CSS, or `text=Run` for the innermost element that says so; a
place is `[x, y]` within the element, in pixels or as a share (`"25%"`).
The first step that fails ends the script, and the steps have 40 seconds
in all (past that the tool answers with no step results). `eval` sees `charts`, each Vega
chart on the page as `{el, view, spec, vgSpec}`:

```json
{ "name": "board", "steps": [
  { "drag": ".overview canvas", "from": ["25%", "50%"], "to": ["60%", "50%"] },
  { "eval": "charts[0].view.signal('brush')" },
  { "read": ".period" }
] }
```

The events are sent as a browser sends a person's: each in a task of its
own, a pointer event then its mouse event, and no mouse events after a
`pointerdown` the page cancelled (Vega cancels those its charts handle, so
code waiting for a `mouseup` there never hears one). The browser still does
not count them as a click, so a script cannot set off the view's actions
(`copyLink`, `share`, `run`); it runs in the view's sandbox and changes
nothing in the project. It needs a workbench open for someone who can edit
(the first page to claim the script runs it; a tab in the background is
slower); with none open the tool says the controls are untested. There is
no screenshot.

**A view as an app.** The view's expand button (or `?app=<view>` on the
project's address: `/?app=vol_board`, or `/p/<project>/?app=vol_board` on a
hub) opens the view on its own, full screen, with none of the workbench
around it. One floating **Tools** button in its corner holds what the
workbench offered around the view: the run parameters, a switch to the
project's other views, Run for read nodes that are missing or stale (for
editors), Copy link, Share (on a hub), Download, the colour theme and the way
back to the workbench. Parameters other than their defaults ride along in the
address as `p.<name>=<value>` (`?app=vol_board&p.as_of=2026-11-06`), so a
copied link opens the view as it was shown; a value the project refuses is
left out, with a note under Tools. `#views/<view>` opens a view in the
workbench's Views mode instead. On a hub, the Share dialog gives every view's
app address, and a share link lands on one when `?app=<view>` is added to it
(the dialog offers that when it shows a new link).

The view's **Code** tab lists its files (`view.json` first, then the entry)
and edits them in place, with TypeScript, JSX, CSS and JSON highlighting.
Ctrl+S (⌘S on a Mac) or **Save** writes the open file
(`PUT /api/views/{name}/files/{path}`), which versions it like any other edit
and rebuilds the view; compile errors from the new version show up under the
editor. Drop pictures, fonts,
sounds or 3D models on the tab, or pick them with **Add files**, to add them
to the view's folder; a picture is shown where a text file has its editor,
with the line of code that imports it, and **Delete** removes it (History
brings it back). Unsaved edits are kept per
file while you move between files, views and the graph, and a file the agent
or an editor on disk changes reloads unless you have unsaved edits to it.
The **History** tab (or **History** in the Code tab's bar, which opens it on
the file you are editing) lists every saved version of the view's files,
deleted files included, and restores one (see "Browsing and restoring code"
under "Execution model").

A view runs in an `<iframe sandbox="allow-scripts">` built from a `srcdoc`:
an opaque origin, so no cookies, no API token and no access to the page. The
frame fetches nothing at all: its Content-Security-Policy names no address
(`default-src 'none'`; images, fonts, media and `fetch` only from
`data:`/`blob:`, bytes the frame already holds) and lets only its own bootstrap script run (by nonce), plus
code that script evaluates. Nor can its code send the frame to another
address (`location.href = "https://…"`, which would carry data out in the
URL): the workbench's own policy (`frame-src 'none'`) lets the frame hold
only its `srcdoc`. The page fetches the runtime once and posts its
source to the bootstrap. (Chromium does not let an opaque-origin frame load
scripts from a local server anyway, so `<script src>` from the frame would
fail for `exuvia serve` on localhost.) The view's only way to data is asking
the page, and the page answers only for the nodes in `reads`.

The runtime (`ui/src/views/runtime.tsx`, built to
`exuvia/static/view-runtime/runtime.js` and served at
`GET /api/view-runtime/runtime.js`) is bundled with exuvia; nothing is
fetched from a CDN, so views work where exuvia has no internet. It compiles
each file in the browser with [Sucrase](https://github.com/alangpierce/sucrase)
(TypeScript + JSX to CommonJS) the first time it is imported, then renders the
entry file's `export default` with React 19. A view can import:

- its own files by relative path, with or without the extension (`./Chart`,
  `../lib/format.ts`; `./dir` finds `dir/index.tsx`), never outside its folder;
- `.css` files (added to the page), `.json` (the parsed value), `.svg` (a
  `data:` URL);
- its pictures, fonts, sounds and 3D models (`.png .jpg .jpeg .webp .avif
  .gif .woff2 .mp3 .glb`), each as a URL: `import earth from "./earth.webp"`
  for an `<img src={earth}>`, a WebGL texture, `new Audio(…)` or
  `fetch(…)`. A `.css` file names them as `url("./jost.woff2")`, relative to
  itself. In the workbench the URL is a `data:` URL of the file's bytes; in a
  published view it is a file of its own (see
  [Static / edge publishing](#static--edge-publishing-for-views));
- by bare name, what the runtime ships: `react` (+ `react/jsx-runtime`),
  `react-dom` (+ `/client`), `apache-arrow`, `vega-embed` (Vega-Lite charts)
  and `exuvia`;
- by bare name, the npm packages in the project's `package.json`
  (`recharts`, `date-fns`, `lodash-es/debounce`, `leaflet/dist/leaflet.css`;
  see [npm packages for views](#npm-packages-for-views)). Anything else is a
  compile error naming the file and the package, which the error offers to
  add (**Add recharts**).

`exuvia` is the view's API:

```tsx
import { rows, useParams, useQuery, useTable } from "exuvia";

export default function App() {
  const vol = useTable("rolling_vol");              // {data, error, loading}; data is an Arrow Table
  const top = useQuery("select * from sector_summary order by avg_vol desc limit 3");
  const [params, setParams, declared] = useParams();
  if (vol.error) return <p>{vol.error}</p>;
  return <pre>{JSON.stringify(rows(top.data), null, 2)}</pre>;
}
```

| | |
|---|---|
| `useTable(node)`, `table(node)` | a read node's current table output, as an Arrow `Table`; `useTable("fit.coefs")` for one output of a node with several |
| `useJson(node)`, `json(node)` | a read node's current JSON output (`useJson("fit.metrics")`) |
| `useQuery(sql)`, `query(sql)` | DuckDB SQL that sees only the read nodes (`<node>` and `<node>__runs`; `<node>.<name>` for several outputs), as an Arrow `Table` |
| `useParams()`, `getParams()`, `setParams(values)` | the run parameters the view shows; setting them changes which outputs it reads, never runs anything |
| `onChange(fn)` | called with the nodes whose output was replaced |
| `rows(table)` | Arrow rows as plain objects: a wide number (BIGINT, UBIGINT, HUGEINT such as a `sum` over a BIGINT column, DECIMAL) is a number when it is one exactly (an integer within ±2^53, a decimal a double gives back), else a string of its digits (`"18446744073709551615"`), a date column gives `"YYYY-MM-DD"` strings and a timestamp ISO strings (`"2024-09-25T13:05:07.123"`, ending in `Z` when the column has a time zone) |
| `useView()`, `useDark()` | the view's name, title and reads; whether the page is in dark mode |
| `useRefreshing(node?)` | true while a node the view reads (or `node`) is being re-run, such as a live node refreshing as the view opened; the hooks keep the data they have until the new output lands |
| `useRun(requestId)`, `runStatus(id)`, `onRun(fn)`, `waitForRun(id)` | follow a `run()` request by its `requestId` through `queued`, `running`, `succeeded`, `failed` or `cancelled`, with batch counts in `progress` (`completed`, `total`, `queued`, `running`, `succeeded`, `failed`, `cancelled`), per-read-node `nodes`, latest application progress per running read node in `nodeProgress` (`{completed, total, unit, phase, attempt, updatedAt}` from `exuvia.progress()`), `error`, and the `params` submitted when `run()` was called |
| `download(node \| {sql}, format, filename?)` | save a read node's whole output (`download("prices", "xlsx")`) or a query's whole result (`download({sql: "select …"}, "csv")`) as a file: `csv`, `xlsx`, `parquet` or `json`, for the parameters the view shows. The frame cannot save files itself, so the page does |
| `<Link to="doc:backtest">`, `open(to)` | a link out of the view to a project document, a node (`node:risk_model`) or another view (`view:status_board`); `open` also takes `{doc: "backtest"}` and the like. It does what a `[[doc:…]]` link in a document does: the workbench switches to it. In a view shown as an app, another view replaces this one and a node or document opens the workbench there. A plain `<a href>` leads nowhere, since the sandbox may not navigate the page and the frame may not leave its view; `open` rejects when the project has no such thing |
| `useDoc(name)`, `doc(name)` | a project document's Markdown, `{name, title, text}`, for a document listed in `docs` in the view.json; read when the view opens |
| `useSession()`, `session()` | who is looking and where: `user`, `role`, `link`, `project`, `hub`, `surface`, `address` and `actions` (below) |
| `copyLink()`, `share()`, `run(nodes?, opts?)` | ask the page to copy the view's link, open the Share dialog, or run read nodes once the person confirms; each needs its name in `actions` in the view.json and a click (below) |

The hooks reload by themselves when an output they read is replaced (a run
finished, or the parameters changed) and keep the previous data while
reloading. The page's CSS variables (`--bg`, `--panel`, `--line`, `--text`,
`--muted`, `--accent`, `--fresh`, `--failed`, `--mono`, `--sans`) are set in
the frame and follow light and dark mode.

### Who is looking, and what a view can ask for

A view can adapt to the person looking at it, and offer buttons that do
something with the project, without being able to change anything itself.

`useSession()` (or `session()`) says who is looking and where:

| | |
|---|---|
| `user` | `{id, name}` for someone signed in (`id` their user id, `name` a user name or what comes before the `@` of their email); null when nobody signed in, as with a share link or `exuvia serve` |
| `role` | `viewer`, `editor` or `owner` (see [Sharing projects](#sharing-projects)); `owner` on a server without sharing |
| `link` | a share link let them in |
| `project` | `{id, name}`: the project's id on a hub (null on `exuvia serve`) and its name |
| `hub` | the project is on a hub |
| `surface` | where the view is shown: `workbench` (Views mode), `app` (`?app=`), `canvas` (pinned on the canvas or in the notebook) or `timeline` (a post) |
| `address` | the view's address as an app, with the parameters it shows |
| `actions` | `{copyLink, share, run}`: whether each would be done here, now |

It never carries an email address or a token. What a view is told can reach
node code, since it can set parameters and opening it re-runs live nodes, so
it gets only what it would show. Hiding a button from a viewer is for the
person's sake, not a lock: the server decides what each role may do.

**Actions.** A view asks the page, and the page does it in its own UI:

```tsx
import { useState } from "react";
import { run, share, useRun, useSession } from "exuvia";

export default function Toolbar() {
  const { user, actions } = useSession();
  const [note, setNote] = useState<string | null>(null);
  const [requestId, setRequestId] = useState<string | null>(null);
  const tracked = useRun(requestId);

  async function trigger(refresh = false) {
    const res = await run(["rolling_vol"], { refresh });
    if (res.outcome === "declined") setNote("Cancelled.");
    else if (res.outcome === "already_fresh") setNote("Already up to date.");
    else if (res.outcome === "already_running") setNote("Already running.");
    else {
      setNote(null);
      setRequestId(res.requestId);
    }
  }

  return (
    <div>
      {user && <span>Hi {user.name}</span>}
      {actions.run && <button onClick={() => trigger(false)}>Run missing/stale</button>}
      {actions.run && <button onClick={() => trigger(true)}>Refresh upstream</button>}
      {actions.share && <button onClick={() => share()}>Share</button>}
      {note && <span>{note}</span>}
      {tracked && <span>{tracked.status} ({tracked.progress.completed}/{tracked.progress.total})</span>}
    </div>
  );
}
```

```json
{ "reads": ["prices", "rolling_vol"], "actions": ["run", "share"] }
```

| | |
|---|---|
| `copyLink()` | copies `address` to the clipboard; resolves with it |
| `share()` | opens the project's Share dialog, where the person picks who can open it (the dialog offers this view's app address). On a hub that shares projects, for someone signed in |
| `run(nodes?, opts?)` | asks the person, in a dialog, to run `nodes` (each one the view reads) or, with none, the read nodes that are missing or stale, for the parameters the view shows; what they depend on that is out of date runs first. Pass `{refresh: true}` (or `run({nodes?, refresh: true})`) to re-run declared targets and their required upstream sources even when cached outputs are fresh; the confirmation dialog shows the refresh scope. Resolves with `{outcome, started, requestId, params}`: `outcome` is `"started"`, `"declined"`, `"already_fresh"`, or `"already_running"`; `started` lists the read nodes started (kept for compatibility, empty unless `"started"`); `requestId` identifies the batch when `"started"` (else `null`) and can be followed with `useRun(requestId)`, `runStatus(requestId)`, `onRun(fn)` or `waitForRun(requestId)` through `queued`, `running`, `succeeded`, `failed` and `cancelled` with `progress` and bound `params` (switching parameters mid-run never misattributes completion). For editors, and not in a timeline post, which shows one moment |

Three checks stand between a view and an action. The view must list it in
`actions` in its view.json, so what a view can do is read from its manifest,
not its code. A person must have just clicked or typed in the view (the
browser's user activation, with the focus in the view's frame), so a view
cannot open a dialog or start runs as it loads or on a timer: call actions
from an event handler. And the page does
it only for someone allowed to, in the page's own dialog; anything else
rejects with the reason. `useSession().actions` gives the result of the
first and last checks ahead of time, so a view shows a button only to
someone who can use it.

**The protocol** between the frame and the page is `postMessage`, defined in
one typed module, `ui/src/views/protocol.ts`. Every message carries
`channel: "exuvia-view/1"`, and each side also checks the sender (the frame's
origin is `"null"`, so the origin says nothing):

| direction | message | |
|---|---|---|
| frame → page | `boot` | the bootstrap is listening |
| page → frame | `runtime {source}` | the runtime script, evaluated by the bootstrap |
| frame → page | `ready` | the runtime loaded |
| page → frame | `load {view, params, dark, refreshing, session}` | the view's files (`{path: source}`), entry, reads, docs and actions, the parameter set, the read nodes being re-run, and who is looking |
| frame → page | `request {id, method, args}` | `table {node}`, `json {node}`, `query {sql}`, `params {}`, `setParams {params}`, `download {node \| sql, format, filename}`, `doc {name}`, `open {kind, target}`, `copyLink {}`, `share {}`, `run {nodes?, refresh?}` |
| page → frame | `response {id, ok, result \| error}` | Arrow IPC bytes for `table`/`query` (transferred, not copied), the value for `json`, `{params, specs}` for the parameter calls, `{outcome, started, requestId, params}` for `run` |
| page → frame | `changed {nodes, params}` | outputs the view reads were replaced; driven by `/api/events` |
| page → frame | `refreshing {nodes}` | the read nodes being re-run now (empty when none) |
| page → frame | `runUpdate {run}` | live status, progress, per-read-node states, error, and bound params of a tracked `run()` request |
| page → frame | `theme {dark}` | |
| page → frame | `session {session}` | who is looking, or what the view may ask for, changed |
| frame → page | `status {phase}` | `compiled`, `rendered`, or `compile`/`runtime` with `error`, `file`, `stack` |

The page refuses `table`/`json` for a node not in `reads` and sends every
data request to the view-scoped routes below, which refuse it again on the
server. It answers `doc` only for a document in `docs`, and `open` only for a
node, view or document the project has. It passes on `copyLink`, `share` and
`run` only when the view lists them in `actions` and a click asked for them,
and `run` only for nodes in `reads`.
It caches table answers by `artifact_id` (an id names its content). When the
view's files change (its `hash`), the frame is rebuilt.

**View-scoped data routes.** `GET /api/views/{name}/data/{node}` is
`/api/nodes/{node}/data` (JSON or Arrow, `?params=`) that answers 403 unless
the view reads `node`. `POST /api/views/{name}/query` is `/api/query` over a
DuckDB connection that holds only the views of the nodes in `reads` (and
their `__runs`) and is then locked: external access is off except for those
exact output files, extensions cannot load, and the configuration cannot be
changed back, so the SQL cannot `read_parquet` another node's file, `COPY`
out, `ATTACH` a file or `INSTALL` anything. `GET
/api/views/{name}/data/{node}/export` and `POST /api/views/{name}/query/export`
are the same two routes as downloads (see "Downloads").

## Static / edge publishing for views

To serve a view to high or viral traffic without keeping a Python server
running for every visitor, `exuvia publish-view <project> <view> --out <dir>`
turns an unmodified Exuvia view into a small folder of static files:

```bash
exuvia run examples/climate_warming
exuvia publish-view examples/climate_warming living_planet --out dist
```

At build time, `publish-view`:

- Pre-bundles the view once against a lightweight standalone `exuvia` edge SDK,
  tree-shaking out the workbench UI, Sucrase, and unused builtins like
  `vega-embed` or `apache-arrow`.
- Pre-materializes static `useQuery("SELECT ...")` SQL literals in DuckDB and
  writes content-addressed columnar artifacts (`data/<hash>.col.json`) plus
  `manifest.json`.
- Writes each picture, font, sound and 3D model the view imports to
  `assets/` under a name that holds its content's hash
  (`assets/earth.K3J7Q2ZD.webp`), so it is cached for good.
- Inlines CSS, favicon, the manifest, and small tables (up to `--inline-limit`,
  default 16 KiB) directly into `index.html` to minimize cold-load requests.

At request time, there is no Python process, no database server, and no backend
compute — every filter, sort, chart, and map interaction runs in the browser
over the pre-built assets. See the live
[Every month since 1850](https://exuvia.run/demos/climate-warming/)
for an example published this way (6 static files, about 750 KiB over the
wire, refreshed weekly from NOAA).

### The card a link shows

A link to a published view unfurls in chat apps and on social sites with the
view's `title` and `description` from its `view.json`. For a picture, put one
in the view's folder, name it in `view.json`, and say where the bundle will be
served:

```json
{
  "title": "Every month since 1850",
  "card": "card.png"
}
```

```bash
exuvia publish-view . my_view --out dist --public-url https://example.com/my-app/
```

- **The picture** is a PNG or JPEG. 1200x630 suits every site; WhatsApp shows
  none of 600 KB or more, and `publish-view` warns about one it would not
  show. It is copied to `assets/` under a name that holds its content's hash,
  and the one of an earlier publish is removed. A card that is missing or is
  not a picture stops the publish with an error that names the file.
- **`--public-url`** is the address of the folder, with or without the last
  slash. The sites fetch the picture by its whole address, which the bundle
  cannot know by itself: without the flag there is no picture (and no
  `og:url` or canonical link), and `publish-view` says so if the view has a
  card.
- **`--data-only`** brings the title, description and picture up to date with
  `view.json` too, and keeps the address of the publish it refreshes unless
  `--public-url` gives another. An automatic post-run publish does the same.
- The sites keep what they fetched for a while, so a changed card can take
  some days to show on links they have already seen.

### Free scheduled data apps on Cloudflare Workers

GitHub Actions can run the pipeline and `publish-view` on a cron, and
Cloudflare can serve the result, for $0. The workflow, the Cloudflare
configuration and what the free tiers leave out are in
[Deploy free: a live data app with no server](#deploy-free-a-live-data-app-with-no-server).

### Data-only refreshes and multi-parameter builds

- **Data-only refresh (`--data-only`)**: when only node outputs changed and the
  view's React/CSS files did not, pass `--data-only` to regenerate only the
  content-addressed data artifacts, `manifest.json` and the page's title and
  [card](#the-card-a-link-shows) without re-running esbuild. It keeps the
  addresses, query mode and `--chrome` of the publish it refreshes, unless you
  give others.
- **Automatic post-run publish (`view.json`)**: set
  `"publish": {"out": "/path/to/dist"}` in `views/<name>/view.json` to have a
  hub or scheduled run automatically trigger a `--data-only` refresh whenever
  an upstream node finishes.
- **Parameterized views (`useParams`)**: pass `--param key=value` to set the
  default snapshot, repeatable `--param-set k1=v1,k2=v2` to pre-export multiple
  parameter combinations, or `--all-params` to export every historical
  parameter set stored for the view's read nodes.

### Dynamic SQL: DuckDB-WASM or an edge-cached origin

When a view builds SQL dynamically from user state (`useQuery(\`SELECT ... WHERE
region = '${r}'\`)`), `--query-mode auto` detects the non-literal call at build
time and switches automatically:

- **Client-side DuckDB-WASM (`--query-mode duckdb-wasm`, default for dynamic
  views)**: exports the view's read tables as Parquet and lazily loads
  DuckDB-WASM in the browser. Still requires **zero backend** — works directly
  on Cloudflare Workers Static Assets, GCS, S3, or GitHub Pages.
- **Origin fallback (`--query-mode origin` or `hybrid` with `--origin-url`)**:
  keeps static assets on the CDN and routes dynamic SQL queries to a read-only
  Exuvia origin at
  `GET /api/views/{name}/query?v=<outputs_fingerprint>&sql=...`. Set
  `EXUVIA_PUBLIC_VIEW_CACHE=1` on a public unauthenticated origin so query
  responses return `Cache-Control: public, max-age=31536000, immutable` keyed
  by the data fingerprint.

### The whole workbench, read-only

`publish-view` puts one view online. To show the project behind it as well,
`exuvia publish-workbench` writes the workbench itself as static files: the
graph, each node's code and output, the notebook, the views, the docs, the
runs and the versions, with no server behind them.

```bash
exuvia run examples/climate_warming
exuvia publish-workbench examples/climate_warming --out dist
```

It is what
[the project behind Every month since 1850](https://exuvia.run/demos/climate-warming/workbench/)
is: look around, open a node, read its code. Nothing is hidden. What only a
server can do (run a node, save a change, write SQL, sort or filter a table,
download, ask the agent) says that this is a read-only demo, with a link to
how to run the whole thing.

- **Everything in the project is public then**: the code and its earlier
  versions, every node's output, the logs of its runs, the docs and the
  timeline. Publish a project only if all of that may be read by anyone. Left
  out are the environment variables, the agent's sessions, who did what, and
  the folder the project is in.
- **`--docs-url`** is where the message's button leads: your own page about
  the project, or by default
  [Getting started](https://exuvia.run/docs/getting-started/).
- **Big tables**, over 50,000 rows, have their first 2,000. Their chart is
  drawn from a sample of 50,000, as in the workbench, and what a view reads
  is there in full.
- **What a view asks for** is on file for the SQL that is written out in its
  code. SQL a view builds as it goes (`where region = '${r}'`) needs a
  server, and so do a live node and other values of the run parameters.
- The addresses are relative, so the folder works anywhere on any static host.
  Publishing to the same `--out` again replaces what the last publish wrote.

### Other hosting targets (Cloud Run, GCS/S3 + CDN, Firebase Hosting)

- **Cloud Run (`--server`)**: pass `--server` to emit a zero-dependency
  Node.js 22 static server (`server.mjs` + `package.json`, serving
  pre-compressed `.br`/`.gz` sidecars with `immutable` cache headers) ready for
  `gcloud run deploy <service> --source <dir> --no-build --base-image=nodejs22 --min-instances=0 --concurrency=1000`.
- **Any static host**: without `--server`, `<dir>` is plain static files that
  drop straight onto Cloudflare Pages/R2, GCS + Cloud CDN, S3 + CloudFront,
  Firebase Hosting, or GitHub Pages.

## Live nodes: current data when a view opens

Most outputs only change when their inputs or code do, or on a schedule.
Some are worth fetching again whenever someone looks: quotes, a queue's
depth, today's sign-ups. Mark such a node **live**, and opening a view that
depends on it re-runs it:

```python
@exuvia.node(live=True)          # every time a view that reads it opens
def quotes():
    ...

@exuvia.node(live=300)           # only when its output is over 5 minutes old
def queue_depth():
    ...
```

```sql
-- Open orders, as of now.
-- live: true
select * from orders where status = 'open'
```

- **The view opens at once.** It renders the outputs that are stored, as
  always, and says **Refreshing** (next to its state in the workbench, in
  the top corner as an app) while the live nodes run. When the new outputs
  land, its hooks reload and the indicator goes. A view's code can show its
  own with `useRefreshing()` (`useRefreshing("quotes")` for one node).
- **What runs.** The live nodes the view reads, and those upstream of what
  it reads, for the parameters the view shows; then the nodes between them
  and the view, each re-run only if the live node's output changed (cached
  otherwise), so what the view reads is current in the same batch. Changing
  the view's parameters refreshes again at the new values.
- **`live=True` or seconds.** `True` re-runs on every open; a number of
  seconds (up to a week) re-runs only when the output is older than that,
  which bounds how often a busy view re-runs a slow or rate-limited source.
  A live node that is already running for those parameters is not started
  again: every viewer waits for the same run.
- **Each refresh is a run** of the node, triggered `live`, with who opened
  the view as who started it, so it shows in the history like any other run,
  and a new output cascades as usual. A live node can still have a
  schedule, and runs by hand like any node.
- **Anyone who can open the view refreshes it,** viewers and share links
  included: making a node live says it may run whenever its view is looked
  at. Over HTTP it is `POST /api/views/{name}/refresh` with
  `{"params": {...}}`; it answers at once with `live` (the view's live
  nodes), `started` and `skipped` (node → why not: already running, or
  refreshed within its seconds).
- A push node can't be live: nothing on the hub runs it.

## The canvas: stages, views and activity

The graph is the interface, so the canvas says more than which node feeds
which. As a graph grows past what fits on a screen, three things keep it
readable: stages, the views drawn with the nodes they read, and Activity.

**Stages.** A stage is one step of the graph (ingest, features, models,
reports), drawn as a labelled region around its nodes with their states
along its top. Fold a stage and it becomes one card that stands for all its
nodes: coloured by the one that most needs attention, with the count in
each state, and the edges in and out of it rerouted to the card. A
forty-node graph folds into a handful of steps you can read at a glance;
open the one you're working on. The canvas's controls fold or open every
stage at once, and the browser remembers which are folded, per project.

Stages live in `exuvia.json`, not in the node files, so arranging nodes in
stages never changes a node's code and never makes an output stale:

```json
{
  "stages": {
    "ingest": {"title": "Ingest", "description": "The tickers and their daily closes", "nodes": ["universe", "prices"]},
    "features": {"title": "Features", "nodes": ["returns", "rolling_vol"]},
    "reports": ["sector_summary"]
  }
}
```

- A stage's name is snake_case; `title` (the label, default the name) and
  `description` are optional, and a list of nodes alone is the short form.
  Stages are drawn in the order written.
- A node is in at most one stage. A node named by two is in the first, and
  the second reports it (`problem`). Nodes a stage names that do not exist
  are listed as `missing` and otherwise ignored; nodes in no stage are drawn
  on their own.
- The agent has `set_stage` (a stage's whole list of nodes; a node moves out
  of any other stage) and `delete_stage` (the nodes stay). Over HTTP:
  `GET /api/stages`, `PUT /api/stages/{name}` with
  `{"nodes", "title", "description"}`, `DELETE /api/stages/{name}`.
  `GET /api/project` lists `stages`, and each node's `stage`.

**Views on the canvas.** Each view is a card under the nodes it reads, with
a dashed edge from each: what the view shows, and whether it is current
(`ready`, `missing`, `stale` or `error`). Click it to open the view. A view
whose manifest sets `canvas` is drawn as the view itself, rendered live in
a card of that size, so the graph carries its own overview: a status board,
the latest numbers, a chart of what the pipeline produces. It behaves as it
does in Views mode: it only reads, it refreshes its live nodes when the
canvas shows it, and its header opens it in Views. A control on the canvas
hides the plain view cards; pinned views always show.

**Lineage.** Select a node and the canvas lights up what flows into it and
everything it flows on to, views included, and dims the rest: what a change
to it touches, and where its data comes from.

**Activity.** A panel over the canvas says what the graph is doing now: the
nodes running (and for how long) and queued, those that failed and why,
what the schedule runs next and what finished in the last hour. A row brings
its node into view, opening its stage if it is folded. It is open by default
on a graph of more than eight nodes on a wide screen; closed, it is one
button that counts what is running and what failed.

**Contents.** A button at the canvas's top left opens its table of contents:
the stages, each foldable, over their nodes, in the notebook's reading order.
A node brings it into view (opening its stage if it is folded) and selects
it; a stage fits its frame or card in the view. The canvas remembers per
project whether it is open.

### Notebook: the same graph, read top to bottom

Graph mode has two layouts, switched in the project's bar: **Canvas** draws
the graph, **Notebook** reads it as a document, top to bottom. It is the
same graph and the same selection: pick a cell and the inspector shows that
node; switch layouts and the node stays selected and in view. The browser
remembers the layout per project, and `#notebook/<node>` is the address of a
node's cell.

- **The README** (see "Documents") comes first, when the project has one,
  in a card with **Open** to its page, and first in the contents.
- **Sections** are the stages, in the order written: each a heading with
  its description and how many of its nodes are in each state. Nodes in no
  stage come in an untitled section, placed by what they read.
- **Each node is a cell**: its state, what it is for (its docstring or
  description, rendered as Markdown: see "Nodes"), what it reads (each a
  link to that cell), its code (folded;
  a click opens it in the inspector's editor), its output's rows under its
  chart when it has one (the Data tab's table: every row, filtered, sorted
  or queried the same way, with the column insights), and Run.
- **Views** come right after the last node they read: a pinned view
  (`canvas` in its view.json) rendered live, as on the canvas; any other
  view a line that opens it.
- **Reading order is not run order.** A node still runs when what it reads
  changes, wherever its cell is; there is no "run everything above". The
  order follows four rules: a node comes after what it reads; within a stage
  its nodes keep the stage's order, and a stage that reads a later one comes
  after it; chains of nodes in no stage are followed depth first, so
  `prices → returns → rolling_vol` read together instead of interleaving with
  unrelated branches; and a new node goes after its last upstream (or where
  its stage lists it) without moving any other.
- **Contents** run down the notebook's left edge: the stages, each
  foldable, over their nodes and views, with the entry being read marked as
  you scroll. A click goes to that cell (and selects a node). They fold to a
  rail with one button; the browser remembers which, and on a notebook
  wider than 1000px they start open. Where the notebook is narrower than
  600px they open over it and close after a pick.
- **Folding.** The README, every cell and every pinned view has a chevron
  that folds it to its head; a folded cell loads nothing (no output, no
  live view). A stage folds to its title. **Fold all** over the page folds
  every cell and the README, so the graph reads as a list; **Unfold all**
  opens everything, stages too. Going to a cell (from the contents, the
  canvas, the inspector or a "reads" link) opens it. The browser keeps what
  is folded, per project, and the contents show folded entries dimmed.
- Cells load as they scroll into view, each output's rows with them.
  A viewer of a shared project reads the notebook without Run and Edit.

### The command menu: Ctrl+K

Ctrl+K (⌘K on a Mac) opens a search box over the workbench from anywhere,
even while typing in an editor. Type part of a name and press Enter to go
to a node, a view, a document or a shared helper, or to do what the bars
and the side panel do: New node, Run stale, Run all, run the node picked,
Packages, Environment variables, Share, the theme, the notebook or canvas,
Views, Data, Docs, Timeline, Code history, Schedule, Storage, and each tab of the
side panel. Nodes are found by their description and tags as well, with
their state's dot beside them. With the agent on, the last line sends what
was typed to the agent as a message. **Search** in the app bar, beside
Help, opens it too and shows the shortcut (on a narrow window it is the
icon alone), as does the Help menu.

## Documents: the project's README and its plan

A project keeps its own Markdown for people, beside its code: a
`README.md` next to `exuvia.json` (what the project is for, who owns it, its
data sources, which views to open first) and any number of files under
`docs/` (the working plan, a decision log, open caveats, research notes,
in folders if you like: `docs/research/notes.md`). They are the project's
plan and history in one place, which teammates and agents read and update,
instead of a file on someone's laptop that drifts from the graph.

| File | For | Changes |
|---|---|---|
| `README.md` | people: what the project is, where to start | rarely |
| `docs/*.md` | people: the plan, decisions, caveats | often |
| `AGENTS.md` | the agent: conventions and instructions, appended to its system prompt (see "The agent") | as needed |

- **In the workbench** they have a mode of their own, **Docs**, beside
  Graph, Views and Data in the project's bar (`#docs`, `#docs/plan`): the list
  (the README first, then `docs/` by path) and the one picked beside it,
  the README until you pick another. **Read** renders it with the same
  Markdown and maths as node docstrings (tables, task lists, `$…$`),
  **Edit** is its Markdown in an editor (Ctrl/⌘S saves), **History** its
  saved versions. **+** makes a new one: name it (`plan`,
  `research/notes`, or `README`) and it opens on Edit; the first save
  creates the file. A project with none offers **Write a README**. They
  are in the side panel's **Files** tab too (the README first, `docs/`
  after the views), with the same **+**. A viewer of a shared project
  reads them and can't edit.
- **The README comes first in the Notebook layout**, above the first stage,
  and the hub's home page shows its first paragraph under the project's
  name.
- **Links to the graph:** `[[node:risk_model]]`, `[[view:status_board]]` and
  `[[doc:plan]]` in a document open that node (selected, in the inspector),
  view or document; `[[node:risk_model|the risk model]]` shows other words.
  A link that names nothing reads as plain text and says so on hover, and
  a save reports it (`broken_links`), so a plan can name a node before it
  is built.
- **Versioned like code:** every save is a revision, a deletion too, with
  who saved it; a tag holds them, any version can be restored (from the
  document's History tab, or `restore_doc`), the code `.zip` includes them,
  and `exuvia mirror` writes them at the same paths, so a mirror on GitHub
  renders the README.
- **The agent** reads and writes them with `list_docs`, `read_doc`,
  `write_doc`, `edit_doc` (exact string replacement, to tick off a step or
  add a decision without resending the file), `delete_doc` and
  `restore_doc`. Its guide holds the README (or, over 6000 characters, its
  first paragraph) and lists the documents under `docs/`, and tells it to
  read the plan before a change and keep it current.
- Each is a `.md` file of at most 512 KB, under `docs/` (letters, digits,
  `_`, `-` and `.`; no hidden files, nothing outside the folder) or the
  `README.md` at the root. An edit made on disk shows up at once, recorded as
  one made on disk: `docs/` is watched like the code folders, and the
  README, `AGENTS.md` and `exuvia.json` at the root are watched too.

## Timeline: what the analysis said, run by run

Every run keeps its output, but an output is numbers: it doesn't say that
a ticker crossed a threshold today, or that the vendor sent seven tickers
out of eight. A node says so by posting to the project's **timeline**:

```python
"""Tickers whose 20-day vol crossed 60%."""
import exuvia


@exuvia.node(schedule="0 18 * * 1-5")
def vol_alerts(rolling_vol, sector_summary):  # every node vol_board reads: it runs after them
    latest = rolling_vol[rolling_vol.date == rolling_vol.date.max()]
    spikes = latest[latest.vol_20d > 0.6]
    if len(spikes):
        lines = "\n".join(f"- `{r.ticker}` {r.vol_20d:.1%}" for r in spikes.itertuples())
        exuvia.post(f"**{len(spikes)} tickers** crossed 60% vol today:\n\n{lines}", view="vol_board")
    return spikes
```

- **`exuvia.post(markdown, view=None)`** publishes Markdown (the same as
  documents: maths, and `[[node:…]]`, `[[view:…]]`, `[[doc:…]]` links)
  from a Python node while it runs. SQL nodes can't post. Post when there
  is something to say, behind an `if`: a node that posts on every run
  fills the timeline with noise. At most 10 posts per run, 64 KB each;
  outside a run (a REPL, a test) the post is printed and nothing else.
- **A post belongs to its run.** The runner hands the posts back with the
  run's result and they are kept only when the run succeeds: a failed or
  cancelled run posts nothing, and a node served from cache, which doesn't
  run, posts nothing new. Runs on a remote executor or a runner (`runs_on`)
  post the same way.
- **`view=` keeps the view as it was.** The post pins the view to the run
  each node it reads had current, for the run's parameters, when the run
  ended, and to the view's code at that moment. Opening the post renders
  that, however the outputs and the view change later: a post from March
  shows March's board. Its `useQuery` sees the same runs, and `__runs`
  history up to the post. A read node that was out of date or had no
  output then is named under the post, so have the posting node read
  every node its view reads (as parameters, even ones it doesn't use
  much): it then runs after them, and the view it posts is that run's
  whole picture. The view's npm packages are the project's current ones.
- **The Timeline mode** (`#timeline`, `#timeline/<node>`), beside Graph,
  Views, Data and Docs, lists the posts newest first, grouped by day, each with
  its node, the time, what started its run, the run's parameters
  (`as_of=2026-11-25`: a replay posts once per value, moments apart) and
  its view (the newest shown, the others on **Show**; **Current version**
  opens the view as it is now). The filters pick a node or a stage. Posts
  from runs someone asked for (by hand, the agent, `exuvia run`, the API)
  are kept but hidden unless **Runs started by someone too** is ticked, so
  trying a node out doesn't post to everyone; those from a schedule, a
  cascade, a live refresh or a replay (a backfill) always show. A cascade
  set off by someone's run posts as that run does: hidden, under its
  trigger. The tab
  counts the posts this browser hasn't seen, and on the canvas a node that
  has posted says when on its card, a link to its posts. A viewer of a
  shared project reads the timeline too.
- **The agent** reads it with `read_timeline` (by node, stage or time,
  and back a page at a time with `before`), so "what changed this week?" is answered from what the project said,
  not guessed from today's outputs. Its guide tells it how to post and
  to post only when there is something to say.
- **Over HTTP:** `GET /api/timeline` (`node`, repeatable, or `stage`;
  `by_hand=true`; `before` and `limit` to page; `since`, in Unix seconds,
  for posts from then on; `run` for one run's posts)
  answers `posts`, `more` and `counts`. `GET /api/timeline/{id}` is one
  post; `GET /api/timeline/{id}/view` its view's pinned files and runs;
  `GET /api/timeline/{id}/data/{node}` and `POST /api/timeline/{id}/query`
  read that view's data as it was, only for the nodes it reads, like a
  view's own routes. `GET /api/project` gives each node's `posted` (the
  time of its newest post from a run exuvia started, and how many such
  posts it has). Posts live in the
  project's records database, in a `posts` table beside `runs`.


## Email: reports and alerts from a node

A node can email what it found, as the timeline holds a post: a daily
report, an alert, a table of what changed. Email has to be on (see "Email"
under [Schedules, auth and settings](#schedules-auth-and-settings)).

```python
"""The desk's morning report."""
import exuvia


@exuvia.node(schedule="30 7 * * 1-5", params=["as_of"])
def morning_report(rolling_vol, sector_summary):
    movers = rolling_vol.nlargest(10, "vol_20d")[["ticker", "vol_20d"]]
    exuvia.email(
        ["Desk <desk@example.com>", "risk@example.com"],
        f"Morning report {exuvia.param('as_of')}",
        f"## Top 10 by 20-day vol\n\n{exuvia.table(movers)}\n\nThe whole picture: [[view:vol_board]].",
        view="vol_board",
        attach={"sectors.xlsx": sector_summary, "movers.csv": movers},
    )
    return movers
```

- **`exuvia.email(to, subject, markdown, view=None, attach=None, picture=False)`** sends
  Markdown (tables, `[[node:…]]`, `[[view:…]]` and `[[doc:…]]` links) as an
  HTML email with the plain text beside it, from a Python node while it
  runs. `to` is an address or a list (`"Desk <desk@example.com>"` works),
  at most 50. HTML written in the Markdown shows as text.
- **`view=`** adds a button that opens the view as an app at the run's
  parameters (`?app=vol_board&p.as_of=2026-12-04`), so the email links to
  the day it reports on. Links need `EXUVIA_PUBLIC_URL`; without it the
  email names the view.
- **`picture=True`** also draws the view into the email, as it is once the
  run has succeeded, above its button (the picture links to the view too).
  A view is React in a page, so only a browser can draw it; that is the
  [headless browser](#pictures-of-views-a-headless-browser) beside the server.
  Without one, or when it can't draw the view, the email goes with the
  link alone and the run's log says why.
- **`exuvia.chart(df, spec, alt=None, width=None, height=None)`** draws a
  Vega-Lite chart (the spec as `@exuvia.node(chart=...)` takes it, without
  `data`) of a table as a picture, and returns the Markdown that shows it:
  put it in the email's text. The headless browser draws it as the email is sent,
  with the Vega the views use. A node that has
  [vl-convert](https://github.com/vega/vl-convert) (the project lists
  `"vl-convert-python"` in its `pyproject.toml`, or `pip install
  'exuvia[charts]'`; about 85 MB, so exuvia leaves it out) draws it itself,
  no browser needed. With neither, the email shows the chart's `alt` and
  the run's log says why. Without its own width a chart fills the email,
  drawn at twice the size for sharp screens, on white.
  **`exuvia.image(value, alt=..., width=None)`** does the same for PNG, JPEG
  or GIF bytes, a matplotlib figure or a PIL image. Pictures travel inside
  the email (`cid:` parts beside the HTML), which Gmail, Outlook and Apple
  Mail all show; not as `data:` URLs or SVG, which Gmail and Outlook don't.
  `alt` is what shows where a mail app blocks pictures (Outlook does, for a
  new sender). At most 10 pictures and 5 MB an email.
- **The HTML is laid out for mail apps**: tables and inline styles, a
  640-pixel column that narrows to a phone's width, a button Outlook on
  Windows draws, and a light colour scheme. `scripts/email_preview.py`
  writes sample emails as `.eml` and screenshots them as a desktop and a
  phone show them, approximately as Outlook on Windows does, in a mail
  app's dark mode and with pictures blocked.
- **`attach=`** maps file names to what goes in them: a table (pandas,
  polars, pyarrow) as `.csv`, `.xlsx`, `.parquet` or `.json` by its name,
  text, bytes, or a JSON-able value as `.json`. At most 10 files and 10 MB
  together. They are made in the node's own process, before it returns.
- **`exuvia.table(df, limit=20)`** writes a table as Markdown, its first
  `limit` rows with numbers aligned right, and says how many rows are
  left out. It works in `exuvia.post` too.
- **An email belongs to its run**, like a post: it is sent only when the
  run succeeds, so a failed or cancelled run sends nothing and a node
  served from cache sends nothing new. At most 10 emails per run, 64 KB
  of Markdown each; outside a run (a REPL, a test) the email is checked
  and printed, and nothing is sent.
- **Who gets it depends on what started the run.** A schedule, a cascade
  and `exuvia run` (the way to run a project from cron) send to `to`. A
  run someone started in the workbench, through the agent or the API sends
  a `[test]` copy to that person alone, saying who a scheduled run would
  send it to, so trying a node out shows what the email looks like without
  mailing the team; nobody signed in, nothing sent. A cascade sends as
  the run that set it off: the nodes downstream of a run started by hand
  rerun as a cascade (with that person's name on their runs) and send
  them `[test]` copies too, while a cascade after a schedule, a push or
  `exuvia run` sends to `to`. A live refresh and a
  backfill send nothing: a view being opened, or a year replayed, is not
  news. The run's log says what went where, and why anything didn't.
- **What became of each email is kept on its run**, apart from the run's
  own result: an email that fails never fails the run. `emails` on the run
  (`GET /api/runs/{id}`, the agent's `read_run`, `list_runs` and
  `run_node`) lists
  each one's `subject`, `to` and `status`: `queued` once it is handed off,
  then `accepted` when the relay has taken it (any addresses it refused
  are in `refused`) or `failed` with the `error`; `not_sent`, with the
  reason, for one that was never sent. Addresses `EXUVIA_MAIL_DOMAINS`
  left out are in `left_out`. The log says the same as it
  happens. `exuvia run` waits for the relay and prints a line for each
  under its node; it still exits 0 when every node succeeded:

  ```text
   success  report
     email  accepted  "Daily report 2026-03-02" to desk@example.com
  ```
- **`EXUVIA_MAIL_DOMAINS`** (`example.com,partner.org`) limits the
  addresses nodes may email to those domains, on a hub where many people
  write nodes. Addresses outside them are left out, and the run's log
  names them. It holds a project's `failure_email` to the same domains
  (the server's log names what it leaves out); `EXUVIA_FAILURE_EMAIL` is
  the admin's and is not limited.
### Pictures of views: a headless browser

A view runs in a browser, so a picture of one (`picture=True`) takes a
browser. exuvia carries none: it drives a headless Chrome it is pointed at,
over the Chrome DevTools Protocol, as Lightdash does with browserless and
Grafana with its image renderer. Any of these will do:

- **`chromedp/headless-shell`**, a small image of Chrome's headless shell
  (about 160 MB to download): the `browser` service in
  `deploy/compose.yaml`, off until started with
  `docker compose --profile browser up -d`. Point at it with
  `EXUVIA_RENDER_URL=http://browser:9222`.
- **browserless** (`ghcr.io/browserless/chromium`), which adds a token and
  limits: `EXUVIA_RENDER_URL=ws://browserless:3000?token=...`.
- **A Chrome on the same machine**, started with
  `--headless --remote-debugging-port=9222`:
  `EXUVIA_RENDER_URL=http://127.0.0.1:9222`.

| Variable | |
|---|---|
| `EXUVIA_RENDER_URL` | the browser: `http://` for a Chrome's DevTools port (`https://` for a TLS proxy in front of one, which passes on `localhost` as the Host), `ws://` or `wss://` for a CDP endpoint |
| `EXUVIA_RENDER_SOURCE_URL` | where that browser finds the server (default `EXUVIA_PUBLIC_URL`): `http://hub:7420` beside it in compose |

For each picture the server opens a fresh browser context, loads the view
as an app (`?app=<view>` at the run's parameters) and waits until the view
says it rendered, its queries are answered and it has drawn them, then takes the whole view,
592 pixels wide at twice the resolution and at most 4000 high, without the
Tools button: about 2 to 3 seconds a view, after the run, on the thread that
sends the email, so the run never waits. A chart takes a fraction of a
second. On a hub the browser gets in with a share link to that one project,
read-only, that lasts five minutes and is revoked once the picture is taken
(it shows among the project's links meanwhile, as "picture (headless
browser)", for an email's picture and the agent's `screenshot_view` alike). A single project
with any auth (`EXUVIA_AUTH=headers`, `EXUVIA_API_TOKEN` or both) gives
the browser a pass of its own, never the API token, since the view's own
code runs in that browser: random, made by the server for one picture and
kept in its memory only, revoked once the picture is taken and good for
five minutes at most (`exuvia run`, which is not the server and holds no
pass it knows, lets the browser in with its `EXUVIA_API_TOKEN`). It lets
the browser read the view's page and what the view reads, as a share link lets a viewer (the page, the project, the
live updates, the view, its npm modules, its outputs and SQL, the
project's documents, and the re-run of its live nodes), and nothing else. A view that draws nothing
has no picture: the email goes with its link, and the run's log says the
view drew nothing (it is given 3 seconds to start). What a view places with `position: absolute` or
`fixed` is in the picture too. A DevTools port has no
password of its own: keep it on a private network, reachable from the
server only. A view's npm packages come from the server too (see
[npm packages for views](#npm-packages-for-views)), so the browser needs to
reach the server and nothing else. Opening a view re-runs the live nodes
it reads, as anyone's opening it does. Text in a view is set in the fonts
the browser has (the headless shell has DejaVu), so it can differ a little
from the workbench.

The same browser takes the agent's pictures of views (`screenshot_view`):
the view's current version, the whole of it up to 2000 pixels tall or one
screen of `height`, `width` pixels wide (1024; 390 for a phone), in light or
`dark` mode, at the run parameters in `params`; at most 2000 pixels a side
and 3.75 MB, what the model API takes for each of many pictures in one
conversation (with Claude, old ones are cleared from it: see "Sessions" under
[The agent](#the-agent)). Claude in the built-in agent
and MCP clients get it as an image; `POST /api/tools/screenshot_view`
answers with `images: [{type, data}]`, the PNG in base64, and `exuvia tool
screenshot_view` saves it to a file and prints the path. A model behind an
OpenAI-compatible endpoint is told it was not sent, since not all of them
read images.

## Downloads

Anything you can see in the workbench you can save as a file. Every table
offers four formats: **CSV**, **Excel** (`.xlsx`: typed cells, a frozen
header row; text that starts with `=` stays text, never a formula),
**Parquet** (typed columns, for pandas, DuckDB or Spark; written like a
stored output, with zstd: see "Storage") and **JSON** (an array of rows). A
JSON output downloads as `.json`.

- **A node's output**, every row, not just what the table shows: the
  download button in the node's header and under its Data tab. For a node
  with several outputs, each one on its own, or all of them as the stored
  `.zip`.
- **A past run's output:** the Runs tab, on any successful run.
- **A SQL result:** the button beside "Run query" saves the whole result.
- **What a view reads**, for the parameters it shows: the button in the
  view's header. A view can add its own buttons with `download()` (see
  "Rendering a view").
- **Code, as a .zip:** the whole project (the download button in the top bar,
  or the one beside the Files tab's filter), one node with the `lib/`
  helpers it imports (the node's header), or one view (the view's header).
  The archive holds the nodes, helpers, views and documents (`docs/`) with `exuvia.json`,
  `pyproject.toml`, `uv.lock`, `package.json`, `AGENTS.md` and `README.md` when present;
  never `.env`, run history or outputs. The whole project's also holds
  `exuvia-export.json`, which makes it an export another hub can make a
  project from (see "To another hub: export and import").

The same routes serve scripts:

```bash
curl -OJ 'http://127.0.0.1:7420/api/nodes/prices/export?format=parquet'
curl -OJ 'http://127.0.0.1:7420/api/code/archive'
curl -OJ http://127.0.0.1:7420/api/query/export \
  -H 'Content-Type: application/json' \
  -d '{"sql": "select * from prices where close > 100", "format": "xlsx"}'
```

The file is named after the node and the run's parameter values
(`prices-2026-11-20.csv`); `filename` (without the extension) names it
otherwise. CSV and JSON stream as they are written, so a big table never sits
in memory. One Excel sheet holds 1,048,575 rows: a bigger table is refused
(413), so download it as CSV or Parquet. Lists, structs and maps become JSON
text in CSV and Excel cells. A viewer of a shared project can download
everything they can read.

## Packages

A project lists the packages its nodes import, beyond those exuvia comes
with, in the standard place: `[project] dependencies` in the project's
`pyproject.toml`. The packages travel with the project, so the same list
works on a laptop, in every project on a hub (each with its own list) and on
a remote executor, which installs from the copy in the bundle it receives.

```toml
[project]
name = "my-research"
version = "0"
requires-python = ">=3.11"
dependencies = ["scikit-learn==1.9.1", "acme-models>=2.3"]
```

**Adding a package in the workbench.** **Packages**, in the side panel's
**Settings** tab, lists the project's packages and what is installed for
them; **Manage packages** opens the dialog that adds packages
(`scikit-learn`, `acme-models>=2`) and removes them, edits `pyproject.toml`
directly, and shows the install's status and log. A package added without a
version is pinned to the exact version installed, so the project stays
reproducible. When a node fails on an import of something not installed,
its error offers the package (**Install scikit-learn** for `import
sklearn`): one click adds it, installs it and re-runs the node.

**From a terminal.** `exuvia init` writes a `pyproject.toml`, and `uv add
<package>` in the project folder adds to it, as does editing the list by
hand. exuvia picks the change up on the next run.

**The agent asks; a person approves.** The agent has `list_packages` and
`request_packages`. `list_packages` shows the project's list and its install;
with `environment: true` it also lists every package installed where nodes
import from, with its version, so the agent can check before it asks. On a
node that fails for want of a package it asks for
it, and the request waits under Packages in the Settings tab (a count on
the tab), with the agent's reason, for someone to install or dismiss it. Set `EXUVIA_AGENT_PACKAGES=install` to
let the agent add packages itself, or `off` to keep it from asking. MCP
clients get the same tools and the same rule.

**Installed ahead of time.** A change to the list starts its install in the
background right away, and a hub checks every project's list when it
starts, so a project restored from an export or moved to a new exuvia
version is ready before anyone runs it. A run that starts during an install
waits for it. An install that fails (a package that doesn't exist, a
registry that refuses the credentials) shows uv's explanation in the panel,
and runs fail at once with the same error until the list changes or
someone retries. Every change to `pyproject.toml` is kept as a code
revision.

**Installed once, kept across restarts and upgrades.** An install is named
after what it holds: the packages and versions the list resolved to, the
index each came from, the Python version and the platform. So:

- A restart reuses it without resolving anything.
- When the list or exuvia's version changes, the list is resolved again
  (seconds, nothing installed), preferring the versions installed before.
  If that gives the same packages, which is usual after an exuvia upgrade,
  the install is reused. Only packages that changed, a new Python, or a new
  NumPy major version (compiled packages are built against it) install
  again.
- On a hub, projects whose lists resolve to the same packages share one
  install, kept in the hub's `.exuvia/packages/` beside the projects. A
  project on its own keeps its installs in its own `.exuvia/packages/`.
- uv's download cache sits in the hub's `.exuvia/packages/.uv-cache/`, on
  the hub's volume, so an install that does run after a restart copies files
  instead of downloading and building them again. A `UV_CACHE_DIR` set on
  the server wins. Deleting the cache is safe; it fills again as needed.
- An install no project uses any more is removed, at the earliest an hour
  after it was made. Hub exports leave installs out; a restored project
  installs from its `pyproject.toml`.

**They sit on top of exuvia's own packages.** Nodes keep using the pandas,
pyarrow and DuckDB that exuvia runs with, so the project's list is resolved
against those versions, and packages exuvia already has are not installed
again. A package that needs, say, `pandas<2` is refused with uv's
explanation and leaves `pyproject.toml` as it was. exuvia does not read
`uv.lock`; pins in the list are what make an install repeatable.

**When a package conflicts with exuvia's versions.** The conflict is often
a few levels down: `acme-grpc` needs `acme-proto==0.2.3`, which needs
`python-dateutil<3`, while exuvia runs `python-dateutil==4.0.0`. uv then
tries the package's older releases, and can stop at a different error in one
of them (a Git URL dependency, a build that fails). When that happens exuvia
resolves the list again without its own versions. If the newest releases
need other versions of exuvia's packages, the error shows that conflict
first (the `==` versions in it are exuvia's), then the error uv stopped at.
What to do about it:

- Pin a release of the package that works with exuvia's versions
  (`acme-grpc==1.8`), if there is one.
- Use an exuvia version that runs the version the package needs, or ask the
  package's maintainers to widen the requirement.
- If the requirement is narrower than it needs to be (the package works
  with the newer version), override it in the project's `pyproject.toml`.
  uv then takes exuvia's version and ignores what the package asked for:

  ```toml
  [tool.uv]
  override-dependencies = ["python-dateutil"]
  ```

  Nodes then import the package with a version it never asked for, so run
  them to check that it works.

**Private package indexes.** On a hub, set the index once for every project,
on the server:

```text
UV_INDEX=internal=https://pypi.example.com/simple
UV_INDEX_INTERNAL_USERNAME=deploy
UV_INDEX_INTERNAL_PASSWORD_FILE=/run/secrets/pypi_token
```

uv then looks for packages there, ahead of PyPI, so people add `acme-models`
by name and never see the URL or the credentials. `UV_INDEX_<NAME>_USERNAME`
and `_PASSWORD` (the index name in capitals) can each come from a file with
`_FILE`, for a Docker or Kubernetes secret. Any other uv setting works the
same way (`UV_DEFAULT_INDEX` to replace PyPI with a mirror, for one).

A single project can also name an index of its own in its `pyproject.toml`,
where uv reads it. `uv add --index internal=https://pypi.example.com/simple
acme-models` writes both parts:

```toml
[[tool.uv.index]]
name = "internal"
url = "https://pypi.example.com/simple"
explicit = true   # only the packages in tool.uv.sources come from it

[tool.uv.sources]
acme-models = { index = "internal" }
```

Its credentials go in the environment as above, or in the project's `.env`.
A remote executor installs the packages itself, so it needs the index
settings in its own environment.

**The installer needs a route to the index.** uv runs on the server, in the
hub's container (or the executor's), not on the machine of whoever clicks
**Install**, so that container has to reach the index and every host that
serves its package files. Those are not always the same host: PyPI's index
is `pypi.org`, and its files come from `files.pythonhosted.org`. uv takes
`HTTPS_PROXY`, `HTTP_PROXY` and `NO_PROXY` from the server's environment, so
a hub with no direct route out installs through a proxy once those are set
on it. An install that fails with `error resolving DNS` or `failed to lookup
address information` never reached the index: run the check from inside the
running hub, as in
[Package installs on an isolated network](#package-installs-on-an-isolated-network).

**Packages for every project.** A project's install is its own: projects
that list the same packages each install them. What every project on a
server should have without waiting for an install (your team's internal
libraries, a standard stack, packages that need system libraries) belongs
in the image, listed in a `pyproject.toml` of its own and installed with
`uv pip install` (not `uv add` or `uv sync`): see
[Packages your nodes import](#packages-your-nodes-import) under Deploying.

### npm packages for views

Views import npm packages the same way nodes import Python ones: the project
lists them in the standard place, `dependencies` in a `package.json` at its
root, and a view imports them by name.

```json
{
  "private": true,
  "dependencies": { "recharts": "3.11.1", "date-fns": "^4.1.0" }
}
```

```tsx
import { LineChart, Line, XAxis, YAxis } from "recharts";
import { format } from "date-fns";
```

Nothing is installed and no build step runs. When a view loads, the server
fetches the modules each package it imports is made of from an
[esm.sh](https://esm.sh) CDN, already built for the browser: one bundle per
package with its own dependencies inside, and with the packages every view
has (`react`, `react-dom`, `apache-arrow`, `vega-embed`) left out, so a
package and the view share one React. The page posts those modules into the
view's frame with its files, so the frame still fetches nothing and has no
network (see "Rendering a view"). A package therefore runs only inside that
sandbox, never on the server. One that fetches anything itself (map tiles,
web fonts, an API) will not work there.

- **Adding one.** The Packages dialog's **npm, for views** tab lists the
  packages, adds them (`recharts`, `date-fns@^4`, `@tanstack/react-table`)
  and removes them. Each is checked on the CDN first; one added without a
  version is pinned to its newest release, so the view shows the same thing
  tomorrow. A view that imports a package the list does not have fails with
  an error that offers to add it. Editing `package.json` by hand works too.
  The packages every view has can't be added: views always get the
  runtime's copy.
- **The agent** adds them itself with `add_view_packages`: they run only in
  the sandbox, so they need no approval. `EXUVIA_AGENT_PACKAGES=off` turns
  that off as well. `list_packages` lists them under `view_packages`.
- **Fetched once.** Fetched modules are kept in the project's `.exuvia/npm/`
  (on a hub, one `.exuvia/npm/` beside the projects, shared by them). A
  module whose address names an exact version never changes and is never
  fetched again; one named by a range (`^4.1.0`) is fetched again after an
  hour, and the copy kept is used while the CDN can't be reached. Exports,
  backups and code archives carry `package.json`, not the cache.
- **Your own CDN.** `EXUVIA_NPM_CDN` points at another esm.sh, such as one you
  host yourself. Every change to `package.json` is kept as a code revision.

## Environment variables and secrets

API keys, tokens and settings your nodes read go in the project's
**Environment** (in the side panel's **Settings** tab, where **Manage
variables** opens the dialog), not in the code. Every node gets them in `os.environ`:

```python
import os

import exuvia


@exuvia.node(schedule="0 18 * * 1-5")
def rates():
    import requests

    key = os.environ["FRED_API_KEY"]
    ...
```

- **Secret or plain.** A variable is secret unless you untick **Secret**.
  Once a secret is saved its value is never shown again, to you, to anyone
  the project is shared with or to the agent: the workbench, the API and the
  agent's `list_env` tool give its name only. To change it, type a new value.
  A plain variable (a region, a base URL) shows its value to anyone who can
  open the project.
- **Secrets stay out of run logs.** Wherever a secret's value shows up in
  what a node prints, or in a run's error, it is replaced with `***` before
  the log is saved, streamed or read by the agent. A multi-line secret (a PEM
  key) is masked line by line. A value shorter than 4 characters is not
  looked for, a secret a node transforms (encodes, slices) is not
  recognized, and a node's output is never masked, so don't print a secret
  or return it.
- **Where they apply.** Every run started after a change, on the local
  executor or a remote one (they travel with each run; a `.env` never
  reaches a remote executor). A project's variable wins over the server's
  variable of the same name, and over the project's `.env`. Changing one
  doesn't make nodes stale: run the nodes that read it to use the new value.
- **A model key for a node.** The server's `ANTHROPIC_API_KEY` and other
  model keys are the agent's, and no node gets them (see "Execution model"). A
  node that calls a model itself reads the key from a variable set here,
  which can hold the same key.
- **Shared by a group.** On a hub, a project in a group also gets the
  group's variables (see [Groups](#groups-shared-access-and-secrets)). When a
  name is set in more than one place, the project's own variable wins, then
  the group's, then the hub's, then the server's environment. The
  Environment dialog lists what the group gives, read-only and marked with
  the group's name (and *overridden* where the project sets the same name),
  and `GET /api/env` returns them as `inherited`, beside the project's own
  `variables`.
- **Shared by the whole hub.** A hub's admins can also set variables every
  project on the hub gets (see
  [Variables for every project](#variables-for-every-project)). The
  Environment dialog lists them under **From the hub**, and `inherited`
  carries them with `source: "hub"`.
- **Who can change them.** Anyone who can edit the project. Viewers of a
  shared project can read the names and the plain values (`GET /api/env`,
  `list_env`), never a secret.
- **What a project cannot set.** exuvia's own settings, which nodes never
  get (`EXUVIA_*`, `PORTKEY_*`, package index credentials
  `UV_INDEX_<NAME>_USERNAME` / `_PASSWORD`), and the variables that decide
  how a run starts (`PATH`, `PYTHONPATH`, `PYTHONHOME`, `PYTHONSAFEPATH`,
  `PYTHONUSERBASE`, `VIRTUAL_ENV`). A name is letters, digits and
  underscores; a value is up to 32,768 characters; a project holds up to 200.
- **Several lines are fine.** A PEM key, a certificate chain or a service
  account's JSON goes in as it is: paste it, or load the file with **Or
  load it from a file**. When a value is saved its line endings become
  `\n` (a key pasted or loaded from Windows works) and surrounding
  whitespace and blank lines are dropped; a value of several lines then
  ends with exactly one newline, as PEM parsers and OpenSSH expect. JSON
  escapes such as `\n` inside a string are left as they are.
- **Where they are kept.** In the project's records database (see
  [Records](#records-sqlite-postgres-or-your-own-adapter)): `.exuvia/exuvia.db`,
  or the shared `EXUVIA_DB` on a hub, each project with its own. The code
  download never includes them.

### Encryption

Secrets are encrypted before they are saved, and decrypted only to start a
run: the database, its backups and a Postgres dump hold
`enc:v1:<key id>:<token>`, never a value. Plain variables are stored as
they are. The encryption is Fernet (AES-128 in CBC mode with an
HMAC-SHA256, from the `cryptography` package).

**The key.** With nothing set up, exuvia makes a key for each project the
first time it saves a secret, in `.exuvia/secrets.key` (readable only by
its owner), apart from the database. That keeps secrets out of a shared
`EXUVIA_DB` and out of database dumps, but anyone who has the project's
folder has its key too, and a hub's exports carry each project's key so
that a restore keeps its secrets.

For real protection, give the server its own key, kept outside the data
(a Docker or Kubernetes secret, a secret manager):

```bash
exuvia secrets-key              # prints a new key
EXUVIA_SECRETS_KEY=<that key>   # or EXUVIA_SECRETS_KEY_FILE=/run/secrets/exuvia_secrets_key
```

With `EXUVIA_SECRETS_KEY` set, every project's secrets are encrypted with
it, no key file is made, and a hub's export holds only encrypted values:
it needs the same key to be read. A malformed key stops exuvia at start.
Remote executors never need the key, since a run arrives with its values
decrypted (over the executor's authenticated connection).

**Changing keys.** List several keys, comma-separated, newest first:
`EXUVIA_SECRETS_KEY=<new>,<old>`. The first encrypts and all of them
decrypt; when a project loads, its secrets are encrypted again with the
first, after which the old key can go. Setting `EXUVIA_SECRETS_KEY` on a
server whose projects have their own key files works the same way: the
files still decrypt, and each project's secrets move to the server's key
when it loads. Secrets saved before encryption existed are encrypted the
same way, on load.

**A lost key.** A secret no key on the server can decrypt is never
guessed at: the workbench marks it *Can't be decrypted*, the API and
`list_env` give it `readable: false`, and runs go without it, with a line
at the top of their log saying so. Put the key back (`EXUVIA_SECRETS_KEY`,
or the project's `.exuvia/secrets.key`), or enter the value again.

### When the agent needs a key

The agent (the built-in one, or yours over MCP) can see which variables
exist, and writes nodes that read them by name. It never sees or sends a
secret's value, and it has no tool to set one. When a node needs a key that
isn't set, it calls `request_secret` with the name and why, and you enter
the value yourself:

- **In the workbench.** The request waits under **Environment** in the
  side panel's **Settings** tab (a count on the tab, and a banner with
  **Set it** and **Dismiss**), and the agent
  passes on a link that opens the dialog on it: `<project>/#env=FRED_API_KEY`.
- **Through your MCP client.** Over `exuvia mcp --url`, a client that
  supports MCP's URL elicitation asks you directly whether to open that
  link. The value is typed in the workbench, never in the client, which is
  what URL elicitation is for. Both the 2025-11-25 protocol
  (`elicitation/create`) and the 2026-07-28 one (an `input_required`
  result) work. Clients without it, and the built-in `/mcp` endpoint
  (stateless, so it can't ask the client anything), get the link and the
  terminal command in the tool's answer instead.
- **From your own terminal,** with `exuvia env set` (below).

Setting the variable, from anywhere, answers the request. A request lives
in the server's memory: a restart drops it, and the agent asks again.

### When the agent wants a setting changed

A plain variable is often a switch a node reads, and a switch is often a
safety gate (`AUTO_PUBLISH_ENABLED`, say, that lets a node publish
publicly). The agent can read it with `list_env` but never sets it: it
calls `request_env` with the name, the new value and why, and you approve
or decline it:

- **In the workbench.** The proposal waits under **Environment** in the
  side panel's **Settings** tab, and in the Environment dialog, with the
  value now, the value proposed and the reason, and **Approve** and
  **Decline**. Nothing changes until you approve. The agent passes on the
  link to it (`<project>/#env=AUTO_PUBLISH_ENABLED`), and over
  `exuvia mcp --url` a client with URL elicitation asks you whether to open
  it, as for a secret. Approving sets the project's own plain variable to
  the value you were shown: if the agent proposed another one in between,
  nothing is set and you look again. A value the project gets from its
  group or the hub is replaced by the project's own.
- **On a project folder** (`exuvia mcp` with no workbench), the agent
  gives you the command, `exuvia env set NAME --plain`, and the value to
  type.

The agent calls `request_env` again with the same value to learn the
answer: `pending`, `approved` (or `set`, when it already has the value) or
`declined`, which it is told not to ask again unless you tell it to. A
secret is refused (a value proposed here is shown and kept in the clear;
`request_secret` is for those). A proposal, like a request, lives in the
server's memory.

### From a terminal: `exuvia env`

```bash
exuvia env set FRED_API_KEY --url https://exuvia.example.com/p/research   # asks for it, not shown
exuvia env set SIGNING_KEY --from-file signing.pem                         # the project in this folder
exuvia env set REGION --plain --stdin <<< eu-west-1
exuvia env list --url https://exuvia.example.com/p/research
exuvia env rm OLD_KEY
```

- **The value is never an argument,** where your shell's history and `ps`
  would keep it: `exuvia env set NAME=value` is refused. It is asked for
  without being shown, or read from `--from-file` (a PEM key, which a
  one-line prompt can't take) or `--stdin`. With no terminal to ask on and
  neither of those, it refuses, so a script or an agent driving the
  command can't send one by accident.
- **`--url`** is a running exuvia: an `exuvia serve`, or a hub project at
  `<hub>/p/<project>`. The request carries `EXUVIA_API_TOKEN` (or
  `_FILE`): the server's token, or your own agent token, which acts as you.
  Only HTTPS is used for another machine; plain `http` is for this one
  (`localhost`), unless you pass `--allow-http` for a private network.
- **Without `--url`** it opens the project folder (default `.`) the way
  the server does, reading `EXUVIA_SECRETS_KEY` from the environment or the
  project's `.env`. It is safe while a server runs the same project: it
  changes the variables and nothing else, and the server uses them on the
  next run.
- `list` shows names and plain values, never a secret, and the requests
  waiting to be set. For a hub project it also lists what its group and the
  hub give.
- **`--group <id>`** works on a hub group's variables instead: `--url` is
  then the hub's address (`exuvia env set SHARED_TOKEN --url
  https://exuvia.example.com --group g1a2b3c4d5e6`). The group's id is on
  its page in the hub and in `/api/groups`.
- **`--hub`** works on the hub's own variables, which every project on it
  gets: `--url` is the hub's address (`exuvia env set LLM_GATEWAY_KEY --url
  https://exuvia.example.com --hub`). Only an admin's agent token or the
  hub's API token can change them.

A `.env` in the project folder still works for `exuvia serve`, which reads
it at start.

## Execution model

- **Content-addressed outputs.** Each run writes its result to
  `.exuvia/artifacts/<node>/<sha>.parquet` (or `.json`, or `.zip` for
  several outputs: one member per output, written so the same outputs make
  the same bytes), keyed by the
  node's parameter set (see "Run parameters and replays"). Paths are stored
  relative to the project, so a project directory can be moved or restored
  elsewhere with its outputs intact.
- **Outputs in object storage (optional).** Set `EXUVIA_ARTIFACT_STORE` to an
  S3 URL and the bucket becomes the durable copy of every output (AWS S3,
  Cloudflare R2, MinIO, anything S3-compatible). Each output is uploaded when
  its run finishes; SQL queries and previews stream Parquet directly from S3
  into DuckDB's in-memory file cache (and small JSON/manifests into a bounded
  in-memory cache), and hub exports leave uploaded outputs out. Outputs
  recorded before the store was set (or whose upload failed) are uploaded in
  the background when the project loads, and stay in exports until they are.
  Deleting a project deletes its objects. Uploaded local scratch copies under
  `.exuvia/artifacts/` are swept automatically every 10 minutes once they have
  been idle for 15 minutes; outputs not yet uploaded are never dropped, and
  without a bucket nothing is ever swept because the local folder is the only
  copy.
- **Freshness is derived, not flagged.** A node is *fresh* when its code
  (descriptions aside) matches its last successful run's and each upstream's
  current artifact is the one that run consumed. Otherwise it is *stale*, and the reason says why.
- **Run = target + stale ancestors**, in dependency order, in parallel where
  the graph allows (`EXUVIA_MAX_PARALLEL`, default 4).
- **A failed refresh doesn't block what reads it.** When an ancestor's latest
  run failed but its last good output is still current (same code, same
  inputs), runs below it read that output instead of retrying it. A monthly
  source whose API is down doesn't stop the node that runs every 5 minutes on
  top of it; the source retries on its own schedule or when you run it. An
  ancestor whose code or inputs changed since its last good output still runs
  first.
- **A failure stands until the node runs again.** A node is *failed* while
  its latest attempt (a run that succeeded or failed) failed; runs that were
  cached or skipped don't clear it. Refreshing everything stale
  (`POST /api/run-stale`, `exuvia run`) retries failed nodes.
- **Run stale or Run all.** **Run stale** in the top bar, beside download, runs what is
  stale, new or failed. Its chevron opens a menu with **Run all**, which
  re-runs every node, fresh ones too (`POST /api/run` with
  `{"force": true}`, `exuvia run --force`). When every node is fresh, Run
  stale is greyed out and the chevron still reaches Run all.
- **Subprocess isolation.** Every node runs in its own Python process: crash
  isolation, clean per-run logs (stdout and stderr in the order printed,
  streamed live to the UI and readable with `read_run` while the run goes
  on), killable timeouts (`EXUVIA_RUN_TIMEOUT`, default 1800 s; per node,
  `timeout=<seconds>`, SQL `-- timeout: 300`). A run that times out fails
  with `timed out after ...`; a runner killed from outside says so (a
  SIGKILL exuvia did not send is usually the out-of-memory killer). A timeout
  or a stop also ends the processes the node started. A run ends with its
  node: a process the node leaves running may go on for as long as the run
  could have taken, but what it prints is no longer kept, so wait for it in
  the node. A run's
  log is capped (`EXUVIA_MAX_LOG_KB`, default 1024, per attempt): past the
  cap, a marker line says so, the middle is dropped, and the end, where a
  traceback lands, is kept.
- **Stopping a run.** A queued or running run can be stopped from the
  workbench (Stop), the MCP `cancel_run` tool, `exuvia cancel <run id> --url
  <project>` or `POST /api/runs/{id}/cancel`: a running attempt is killed, a
  queued one (waiting behind another run of the node, or for its upstream
  nodes) ends at once. It ends failed with the error `cancelled`, is not
  retried, sends no failure webhook, and the runs downstream of it in its
  batch are skipped. Queued runs run the node's code as it is when they
  start, not as it was when they were queued.
- **Nodes don't get exuvia's own settings.** A node's process starts from the
  server's environment minus every `EXUVIA_*` and `PORTKEY_*` variable and
  package index credentials (`UV_INDEX_<NAME>_USERNAME` / `_PASSWORD`), with
  their `_FILE` forms. So node code, which the agent may have written, is
  not handed the API or executor token, the database URL or the failure webhook.
  Nor do the keys exuvia spends itself: the agent's model keys
  (`ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `OPENROUTER_API_KEY`,
  `OPEN_ROUTER_KEY`, `OPENAI_API_KEY`) and, when outputs go to a bucket
  (`EXUVIA_ARTIFACT_STORE`), every variable that leads to its credentials:
  the `AWS_*` keys, the profile and its files, web identity and the
  container endpoint, each with its `_FILE` form (the full list is in
  [Storage](#storage-every-output-kept-as-parquet), "Kept from node code").
  Without a bucket those `AWS_*` settings are not exuvia's, and they stay.
  Everything else still reaches every node (`PATH`, proxies, a project's
  `.env`), and the project's own variables are set on top (see
  [Environment variables and secrets](#environment-variables-and-secrets)):
  a node that calls a model or the bucket itself gets its key there, as a
  secret of the project, its group or the hub. The installer keeps the
  index credentials, because uv needs them. The one exception is the model
  endpoint a host gives every node, `EXUVIA_NODE_LLM_BASE_URL` and
  `EXUVIA_NODE_LLM_MODEL`, which hold no key and reach nodes as they are
  (see "A model from a node" under [The agent](#the-agent)).
- **That guards against accidents; it is not a sandbox.** With the local
  executor a node runs as the same operating-system user as the server, so
  code that goes looking can read what that user can: the server's own
  environment (on Linux, through `/proc`), exuvia's database and, on a hub,
  what the hub keeps for every project, secrets included. Anyone who can
  edit a project can write a node. So on a hub with the local executor,
  everyone who can edit a project is trusted with the hub's machine: let in
  only people you would give a shell there. For anyone else, run nodes on a
  [remote executor](#architecture-control-plane--executors): a node there
  can read what that container holds (the executor's token, and the code
  and inputs of the projects it runs) and nothing on the control plane.
- **Ad-hoc SQL reads outputs only.** `query_data` and `POST /api/query` run
  DuckDB in the server's process, on a connection locked like a view's (see
  "Rendering a view"). It can read every node's outputs, but no other file
  (the server's environment through `/proc/self/environ`, the project's
  files, exuvia's database), no network and no extensions. Code that needs
  another file reads it in a node.
- **Per-node schedules + cascade.** A scheduled node is forced to re-run on its
  cron. If it produces *different* output, downstream nodes with
  `cascade=True` refresh automatically; identical output stops the cascade.
  Schedules can be paused from the UI without editing code.
- **Schedule**, in the side panel's **Settings** tab, lists the scheduled
  nodes and when each runs next; **Open schedule** (`#schedule`) shows when
  the graph runs by itself in the main area: every scheduled node, soonest first, with its cron,
  its next run (its next few in a tooltip) on the project's clock, its last
  scheduled run, the nodes a new output from it re-runs, and Pause/Resume;
  the next dozen fires across the project; and the live nodes with the views
  that refresh them. `GET /api/schedule` is the same as JSON (times in Unix
  seconds).
- **Storage**, in the same tab (**Open storage**, `#storage`), shows what
  the project keeps on disk, by node, with Parquet compression and compaction: see
  [Storage](#storage-every-output-kept-as-parquet).
- **A scheduled run is for its cron slot.** A `date` run parameter whose
  default is `today` gets the date of the slot the run was due at, in the
  project `timezone`, not the date it happened to start. A run delayed past
  midnight, or a catch-up run on Monday for Friday's missed 16:30, computes
  the day it was due for.
- **Overlapping fires.** A fire that comes while the node is still running
  waits and runs once that run ends (`overlap="queue"`, the default; at most
  one waits), or is dropped with `overlap="skip"` (SQL: `-- overlap: skip`).
- **Retries.** `retries=N` (0 to 10; SQL: `-- retries: N`) tries a failed run
  again up to N more times, `retry_delay` seconds after the failure (default
  30, SQL `-- retry_delay: 60`), twice as long before each further retry. The
  attempts share one run and one log, the run waits as `queued` between them,
  and a failure is reported (webhook, downstream skipped) only once the last
  attempt fails. Cancelling the run ends its wait and stops the retries.
- **Run history** lives in a database: status, trigger (manual / schedule /
  cascade / backfill / live / agent / mcp / cli / push), timings, logs, schema. Schedule state (last fire
  per node) is persisted too, so restarts neither drop nor double-fire
  schedules. By default that is `.exuvia/exuvia.db` (SQLite) inside the
  project; see "Records: SQLite, Postgres, or your own adapter".
- **Every version of the code is kept.** Each time a node file, a `lib/` helper,
  a view file, a document (`README.md`, `docs/`), `exuvia.json`, `AGENTS.md` or `pyproject.toml` changes, by any
  route (UI, API, agent, an editor, a template), the new text is saved as a
  revision with who saved it (`agent`, `ui` for the workbench, `api` or the
  caller's `X-Exuvia-Origin`, `file`,
  `template`, `import`, `restore`, `load`, `fork`). A deletion is a revision too.
  Revisions are keyed by the same hash each run records, so every output can
  show the exact code that produced it, and any version can be restored (a
  restore is itself a revision). The agent has `list_revisions`,
  `read_revision`, `restore_node`, `restore_view_file` and `restore_doc`. A
  [tag](#tags-a-name-for-one-version-of-the-whole-project) names the whole
  project's code at one save.

**Browsing and restoring code.** The workbench shows the same history in
three places:

- a node's **History** tab in the inspector, next to Code, Data and Runs;
- a view's **History** tab (also reached from **History** in its Code tab);
- the side panel's **History** tab: the project's latest saves, and a
  **Deleted** list of deleted nodes, view files and other files by the last
  version saved before the deletion. Picking one opens the project's whole
  history in place of the graph (`#history`), on that file and version.

Each lists the revisions newest first with when, who (the signed-in
`author`, `—` without sign-in), how it was saved (`origin`) and, where
several files are listed, the path; a file picker narrows the list to one
file. Picking a version shows its text as a diff against the version before
it (**vs previous**: what that save changed) or against the file now (**vs
current**: what restoring it would change). **Restore** (with a
confirmation) makes a node's, a view file's or a document's version current
again through `POST /api/nodes/{name}/restore`, `POST /api/views/{name}/restore`
or `POST /api/docs-restore/{path}`, which also brings back a deleted node,
file, view or document. Other files (`lib/`, `exuvia.json`, `AGENTS.md`,
`pyproject.toml`) can be read and compared there but not restored from the
workbench.

### Tags: a name for one version of the whole project

Revisions are kept per file, so "the code as it was when we showed the Q3
numbers" is many versions of many files. A **tag** names all of them at once,
as a git tag names a commit: every node, view, `lib/` helper and config file
as it was at one save. Tag before a big change, or for the version behind
numbers someone was shown, then find it and compare it by name later.

- **Making one.** **New tag** in the side panel's **History** tab, under
  **Tags**, tags the code as it is now. A name is letters, digits, `.`, `_`
  and `-` (up to 64): `v1`, `v1.2.0`, `q3-review`. A message is optional. The
  agent has `create_tag`, and `POST /api/code/tags` takes
  `{"name", "message", "revision"}`, where `revision` (an id from
  `GET /api/code/revisions`) tags an earlier save instead of now.
- **A name never moves.** Tagging a taken name fails; delete the tag and make
  it again to point the name elsewhere. Deleting a tag removes only the name:
  the code it named stays in the history.
- **Comparing.** Picking a tag opens it next to the graph: the files that
  differ from the code now (`changed`, `deleted` since, or `new` since), or all
  of them, and each one's diff from the tag to now. **Restore this version**
  makes a node's or a view file's version at the tag current again (a restore,
  recorded like any other). The agent has `list_tags` and `read_tag` (the
  same comparison, or one file's text at the tag with `path`).
- **In git.** `exuvia mirror` makes each tag an annotated git tag of the same
  name on the commit of that save, and pushes it with the branch (see below).
- Tags are code only. A tag does not keep outputs: a run records the code it
  ran (`code_hash`), so the runs behind a tag's version of a node are the ones
  with that file's hash.

### The history in git: `exuvia mirror`, for code backups

`exuvia mirror` copies that history into a git repository, one commit per
save, so it can be cloned, diffed and blamed with ordinary tools, kept on
GitHub, or backed up off the server: a git backup of the project's code. It runs on your machine with your own `git`, and pushes with
whatever git already uses there (SSH keys, a credential helper, `gh auth`):
exuvia never holds a git credential, and nothing runs on the server.

```bash
# a hub project (or an `exuvia serve` address), pushed to a remote
exuvia mirror ./sales-code --url https://exuvia.example.com/p/sales --remote git@github.com:me/sales-code.git
# the same through the GitHub CLI, which creates the repository (private) the first time
exuvia mirror ./sales-code --url https://exuvia.example.com/p/sales --github me/sales-code
# a project folder on this machine (default: the current one); no push
exuvia mirror ../sales-code --project .
```

- `--url` sends `EXUVIA_API_TOKEN` (or `EXUVIA_API_TOKEN_FILE`), as `exuvia
  push` does: your own agent token from the workbench's account menu, or the
  server's. `--project DIR` reads the folder's records directly (`EXUVIA_DB`
  included) without starting a server. It mirrors what exuvia has recorded:
  a file edited while no server was running is recorded when one next opens
  the project.
- `--url` is the project's address, and under it `exuvia mirror` only reads,
  from three routes: `GET <url>/api/code/revisions?after=<id>&limit=1000`
  (every revision, oldest first, a page at a time), `GET
  <url>/api/code/blobs/<hash>` (a saved version's text) and `GET
  <url>/api/code/tags`, with `Authorization: Bearer <token>` and
  `X-Exuvia-Origin: mirror`. A proxy in front of a hub need pass on only
  those. A 404 names the address asked (`GET
  https://exuvia.example.com/sales/api/code/revisions answered 404`), so a
  `--url` without its `/p/` or a path the proxy drops shows; without the
  tags route, a run mirrors no tags and says so.
- `--json` prints one line of JSON on stdout instead of the sentence, for a
  script that mirrors many projects:
  `{"commits": 2, "tip": "<commit>", "revision": "<revision id>", "prefix":
  "sales", "pushed": true, "remote": "origin", "tags": 1, "tags_pushed": 1}`.
  `commits` is how many it added, `tip` the branch's commit now (null when
  it has none), `revision` the newest code revision the branch holds (under
  `prefix`), added by this run or an earlier one: the project's last
  `Exuvia-Revision:`. `prefix` is the `--prefix` folder (or null),
  `pushed` whether it pushed the branch (false when the remote had it
  already), `remote` where (the address `--github` found), and `tags` and
  `tags_pushed` the git tags it made and pushed. A project with no code
  revisions yet gives `commits` 0 and `revision` null. An error prints
  `{"error": "<why>"}` and exits 1; what a run says on the way (a tag left
  out) goes to stderr.
- The destination is made (`git init`) when it is missing or an empty
  folder, with the branch checked out, so the files are there to read. In a
  repository that already exists, the branch's files are updated only if it
  is the one checked out (and never over a change made there).
- History goes on one branch, `exuvia` (`--branch` for another). Each commit's
  author is the signed-in person who saved it, or how it was saved (`agent`,
  `ui`, `api`, `file`, `template`, ...), at an `@exuvia.invalid` address; its
  date is the save's. Files saved together (a template, a view's files) are
  one commit. Each message ends in `Exuvia-Origin:` and `Exuvia-Revision:
  <id>` trailers.
- Run it again and it carries on from the last revision the branch holds:
  the repository is the cursor, so there is no state file, and a fresh
  folder with `--remote` picks up from the remote's branch. The committer is
  always `exuvia` and every date comes from the revisions, so mirroring the
  same history again makes the same commit hashes.
- Each [tag](#tags-a-name-for-one-version-of-the-whole-project) becomes an
  annotated git tag of the same name on the commit of the save it was made
  at, tagged by whoever made it, on its date, with an `Exuvia-Revision:`
  trailer, and is pushed along with the branch. Mirroring again makes the
  same tag objects. A git tag of that name already on another commit (a tag
  deleted and made again in exuvia) is left as it is, here and on the
  remote, with a line saying so: delete it in git to have it made again.
- It is one way: it never force-pushes, and it stops when the branch holds a
  commit it did not make. Edit the code in exuvia, not in the mirror.

To keep a GitHub mirror current without a machine of your own, run it on a
schedule in the mirror repository itself. The workflow file is a commit the
mirror did not make, so keep it off the `exuvia` branch: leave it on the
repository's default branch (`main`). The job checks out `main`, and
`mirror .` fetches `exuvia` from `origin`, adds the new commits to it and
pushes it; the files of `main` aren't touched.

```yaml
# .github/workflows/mirror.yml on the main branch of me/sales-code
on:
  schedule: [{cron: "17 * * * *"}]
  workflow_dispatch:
permissions:
  contents: write
jobs:
  mirror:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v6
      - run: uvx exuvia mirror . --url https://exuvia.example.com/p/sales --remote origin
        env:
          EXUVIA_API_TOKEN: ${{ secrets.EXUVIA_API_TOKEN }}
```

#### Or the hub backs itself up: Admin → Backup to git

A hub can run that mirror itself, for every project, with no machine or
workflow of your own. A hub admin gives it a repository and a branch on
the admin page, and from then on:

- **A while after code changes** (a save, a code tag made or removed) the
  hub backs it up: `EXUVIA_BACKUP_DELAY` seconds (default 300) after the
  first save not backed up yet, so a burst of edits is one run. A failed
  run is tried again after 5, 10, 20, 40, then every 60 minutes, and three
  failures in a row show on the panel. "Back up now" runs it at once.
- **Each project in a folder of its own** on the one branch (`--prefix`),
  named from its name when it is first backed up (`-2` on a clash) and kept
  after a rename. A deleted project's folder is never given to another.
  A project can be left out.
- **Deleting a project backs it up one last time first**; when that fails
  the project is kept, and the error says why. Leave it out of the backup
  to delete it anyway.
- **The credential** is a token saved on the panel (a GitHub fine-grained
  token with Contents: read and write on that one repository, a GitLab
  project token, ...), sealed with the hub's secrets key; or
  `EXUVIA_BACKUP_TOKEN` (`_FILE`); or none, for git's own (SSH keys, a
  credential helper) on the hub's machine. It reaches git as a header in
  the git process's environment, never on disk, and a node's run never
  sees it.
- **A host can decide where backups go**: `EXUVIA_BACKUP_REMOTE` fixes the
  repository (the panel can't change it). A host that keeps credentials out
  of the hub points it at a proxy of its own that adds them
  (`http://git.internal/repo.git`), and `EXUVIA_BACKUP_MANAGE_URL` links
  the panel to the host's own page for it. `GET /api/hub/state` gives
  `backup_due_at` and `backing_up`, for a host that stops idle hubs to wake
  this one for a backup and keep it up while one runs.

What is backed up is the saved code: a file changed on disk while its
project was closed is saved, and backed up, when the project next opens.
The settings and each project's last backup live beside the hub's groups
(`.exuvia/hub.db` or `EXUVIA_DB`) and don't travel in hub exports. The local
repository is only a cache (`EXUVIA_BACKUP_WORK`, default `.exuvia/backup`):
delete it any time. The same panel downloads every project's history as one
`git bundle` (`git clone -b exuvia exuvia-code.bundle`), with or without a
repository set up.

| Route | What |
| --- | --- |
| `GET /api/admin/backup` | Settings (never the token), run state, each project's folder and last backup |
| `PUT /api/admin/backup` | `{remote, branch, username, token, enabled}`, each optional |
| `DELETE /api/admin/backup` | Forget the repository and the token |
| `POST /api/admin/backup/run` | Back up now (`{"wait": true}` answers how it went) |
| `PATCH /api/admin/backup/projects/<id>` | `{included, folder}`; the folder only before its first backup |
| `GET /api/admin/backup/bundle` | Every project's history as a `git bundle` |

Admins only; changing the settings also needs a signed-in admin, not an
agent's token.

#### Or each person mirrors their own: Mirror my code

The backup above is the admin's, of the whole hub. Each person on a hub can
also pick where *their* projects' code goes: account menu → Mirror my code.
A mirror is one repository, one branch and the person's own token, and it
runs the same way as the backup (each project in a folder of its own, a
while after a save, the same retries, one last push before a project is
deleted).

- **Which projects**: any the person can edit (owner or editor; for an
  admin too, only those they own or were given, not the whole hub). The ones they own are in it from the start (on
  a hub without sharing, all of them); one they can only edit is theirs to
  add. Edit access is checked at every run: a project they can no longer
  edit is skipped, and its folder stays.
- **The credential is theirs**: an `https://` repository and a token that
  can push to it, sealed with the hub's secrets key. Never the hub
  machine's own: SSH URLs are refused, and git runs with no system or
  global configuration and no credential helper, so one person's mirror
  can't push with the operator's keys. (On the local executor a node runs
  as the hub's OS user, so treat the hub as holding these tokens.)
- **Deleting a project** pushes it to every mirror that has it first. When
  the deleting person's own mirror fails, the project is kept; someone
  else's failure shows only on their mirror.
- **A host that keeps credentials out of the hub** sets
  `EXUVIA_MIRROR_REMOTE` to a proxy of its own
  (`http://git.internal/repo.git`) on a hub of one person's projects: every
  mirror goes there, on the branch `exuvia`, and the person chooses the
  repository on the host's page (`EXUVIA_MIRROR_MANAGE_URL`, shown as a
  link; the host's page can link back to the hub with `/#mirror`, which
  opens Mirror my code). `GET /api/hub/state` gives `mirror_due_at` and
  `mirroring`, as for the backup.
- `EXUVIA_MIRRORS=off` turns people's mirrors off. On a hub nobody signs in
  to there is one mirror, the operator's (the API has it; the page is the
  admin's backup). Admin → Backup to git lists everyone's mirror.

| Route | What |
| --- | --- |
| `GET /api/mirror` | Your mirror: settings (never the token), run state, each project you can edit |
| `PUT /api/mirror` | `{remote, branch, username, token, enabled}`, each optional |
| `DELETE /api/mirror` | Forget the repository and the token |
| `POST /api/mirror/run` | Push now (`{"wait": true}` answers how it went) |
| `PATCH /api/mirror/projects/<id>` | `{included, folder}`; only projects you can edit go in |
| `GET /api/mirror/bundle` | The history of every project you can edit as one `git bundle`, set up or not |
| `GET /api/admin/mirrors` | Everyone's mirror, for an admin |

An agent's token can read a mirror and push it now, but not change it.

### Several projects in one git repository: `exuvia mirror --prefix`

`--prefix DIR` puts a project's files under `DIR/` and leaves the rest of
the branch alone, so one branch can hold several projects side by side
(`sales/nodes/...`, `marketing/nodes/...`), next to files of your own such
as a README or the workflow:

```bash
exuvia mirror ./code --url https://exuvia.example.com/p/sales --prefix sales --branch main --remote origin
exuvia mirror ./code --url https://exuvia.example.com/p/marketing --prefix marketing --branch main --remote origin
```

- Each commit also carries an `Exuvia-Prefix: DIR` trailer. A project
  carries on from the last commit with its own prefix, whatever was
  committed to the branch since (another project's saves, a README).
- Only a commit that changed `DIR/` and wasn't the mirror's stops it, and
  only for that project. Another project's folder, or a `DIR/` already
  holding another project, is refused as without a prefix.
- Its tags are named `DIR/<tag>` (`sales/v1`, `marketing/v1`), so the same
  tag name in two projects doesn't clash.
- A branch holding prefixed projects is refused without `--prefix`, rather
  than read as one project's mirror.

The scheduled workflow for several projects loops over them, on the branch
it lives on:

```yaml
# .github/workflows/mirror.yml on the main branch of me/exuvia-code
on:
  schedule: [{cron: "17 * * * *"}]
  workflow_dispatch:
permissions:
  contents: write
concurrency: mirror
jobs:
  mirror:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v6
      - run: |
          for p in sales marketing; do
            uvx exuvia mirror . --url "https://exuvia.example.com/p/$p" --prefix "$p" --branch main --remote origin
          done
        env:
          EXUVIA_API_TOKEN: ${{ secrets.EXUVIA_API_TOKEN }}
```

With `main` checked out, its files move along with each project's commits.
One branch per project (`--branch sales`) still works too, without a prefix.

## Storage: every output kept, as Parquet

A project is its own small data lake. Every run of every node stores what it
returned as a Parquet file, beside a record of the code and the inputs that
made it, on the project's disk or in a bucket of yours, and all of it can be
read with SQL: from the workbench, by the agent, from your own apps, or by
anything that reads Parquet. There is nothing to set up first: no table
format to pick, no catalog to run, no query engine to host, and no job that
copies results somewhere they can be queried.

**What is kept**

- **Every output, as a file named by its content.** A run writes its result
  to `.exuvia/artifacts/<node>/<digest>.parquet` (a JSON value as `.json`,
  several outputs as one `.zip` with a member each). The name is a hash of
  the bytes, so a file never changes once written, and a run that returns
  the same rows in the same order writes the same file: nothing new is
  stored, and nothing downstream runs again (see "Execution model").
- **Nothing is overwritten, and exuvia never deletes an output.** A new
  run's output is a new file beside the last, and every earlier one stays
  readable: `?run_id=` on `GET /api/nodes/{name}/data` and `/export`, a
  run's Download in the Runs tab, or the file itself (below). Outputs go
  only when their project is deleted.
- **Each output knows its code.** A run records the hash of the code it ran
  and the outputs it read, and every saved version of the code is kept
  under the same hash, so any number in any output can be traced to the
  file that made it (see "Execution model").
- **One output per run date.** A node that reads a run parameter keeps one
  output per value, and `<node>__runs` reads all of them as one table, with
  a column per parameter (see "Run parameters and replays").
- **A history that grows each run.** A partitioned node keeps one output
  that each run adds to, a day (or any value) at a time: a run replaces the
  partitions it returns and keeps the rest, or, with `merge=True`, updates
  and inserts rows by key. Rows identical to what is stored write nothing
  (see "Partitioned nodes").
- **No row twice.** A `key` is checked on every output before it is stored,
  across the whole history of a partitioned node; a run that would store a
  duplicate fails and the previous output stays (see "Keys").
- **Compacted as it grows.** Each file costs a reader a little, so once a
  partitioned output has more than `EXUVIA_COMPACT_AFTER` (default 30)
  files beyond one per year, each year's files are merged into one.
  Compaction moves rows between files and nothing else: the output keeps
  its id, nothing goes stale, and every earlier version of the file list
  stays in the records, so an earlier run's output still reads as it was.

**The files.** Tables are written as current Parquet: format version 2.6,
v2 data pages, zstd compression, page indexes (readers skip pages they
don't need) and page checksums. pyarrow, pandas and DuckDB read them as
they are, and so does DuckDB-Wasm in a browser. Paths are stored
relative to the project, so a project folder can be moved or restored with
its outputs. A push node's uploads and a runner's outputs land here like
any other run's.

**Sort by what you filter on.** Exuvia stores a DataFrame's rows in the
order the node returns them. Readers skip the row groups and pages whose
min and max can't match a filter, which works only when the rows they
want sit together. So return the frame sorted by the column most queries
filter on, usually the date (`df.sort_values("date")`). On 5 million rows
in a test, a filter on one day ran 7 times faster against a sorted file
than an unsorted one, and the sorted file was 30% smaller.

**Where they live.** By default, in the project's `.exuvia/` folder. Set
`EXUVIA_ARTIFACT_STORE=s3://bucket/prefix` and an S3-compatible bucket (AWS
S3, Cloudflare R2, MinIO, ...) becomes the durable copy: each output is
uploaded when its run finishes, under
`<prefix>/<project>/<node>/<digest>.<ext>`, queries stream Parquet directly
from the bucket into DuckDB's in-memory cache, and uploaded local scratch
copies are swept automatically after 15 minutes idle. The bucket can be one you
already use: [Outputs in an existing bucket](#outputs-in-an-existing-bucket)
says what exuvia touches in it and how to limit its credentials to its
prefix, and the [Settings](#settings) table under Deploying
lists the `EXUVIA_S3_*` settings. Downloads are checked: an output is read
in ranged GETs of at most 8 MiB, four at a time, each answer must be
exactly the range asked for, and the file must hash to the digest in its
name, or the download fails and leaves nothing behind. A part whose
connection drops, or that the store answers with a 5xx, is asked for up
to twice more first. The small rows beside the files (runs,
schedules, code versions, conversations) go to SQLite or Postgres: see
"Records".

**The bucket's credentials.** exuvia finds them the way the AWS CLI and
boto3 do, with botocore's standard chain, in this order:
`AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` / `AWS_SESSION_TOKEN`; the
profile in `AWS_PROFILE` (or `default`) in the shared `~/.aws/credentials`
and `~/.aws/config` files, including its `credential_process`, SSO
(IAM Identity Center) or assume-role settings; web identity, `AWS_ROLE_ARN`
with `AWS_WEB_IDENTITY_TOKEN_FILE`, which EKS sets for IRSA; the container
endpoint, which ECS sets for a task role and EKS for Pod Identity; and EC2
instance metadata (IMDSv2) for an instance profile.

- **Refreshed while the hub runs.** The chain runs when the bucket is first
  used, not at start. Temporary credentials (a role, web identity, the
  container endpoint, instance metadata, SSO) are fetched again before they
  expire, and every request is signed with the keys of that moment, so a
  hub runs for weeks on credentials that last an hour. If S3 refuses a
  request's keys anyway (`ExpiredToken`, `InvalidToken`,
  `TokenRefreshRequired`, `InvalidAccessKeyId`), the chain runs again and
  the request is sent once more with what it finds.
- **None found.** A hub with a bucket and no credentials anywhere runs, but
  each upload fails with `no AWS credentials found for the artifact store`,
  naming where botocore looked; the outputs stay on local disk, a hub export
  carries them, and the project uploads them when it next loads (after a
  restart, say) with credentials in place. Off EC2, the
  instance metadata step waits up to `AWS_METADATA_SERVICE_TIMEOUT`
  (1 second) for an answer; `AWS_EC2_METADATA_DISABLED=true` skips it.
- **Region.** `EXUVIA_S3_REGION`, then `AWS_REGION`, then botocore's
  (`AWS_DEFAULT_REGION`, the profile's `region`), then `us-east-1`.
- **Other S3-compatible stores** (R2, Google Cloud Storage, MinIO, ...) usually
  take an access key and secret in `AWS_ACCESS_KEY_ID` and
  `AWS_SECRET_ACCESS_KEY`, with `EXUVIA_S3_ENDPOINT` set (`https://storage.googleapis.com`
  for GCS with a service account HMAC key) and, for R2 and GCS,
  `EXUVIA_S3_REGION=auto`.
- **A signing proxy that holds the credentials.** With
  `EXUVIA_S3_SIGNING=proxy`, `EXUVIA_S3_ENDPOINT` is a proxy of yours that
  keeps the bucket's credentials, limits requests to the prefix and signs
  each one before passing it on to S3. The hub then has no AWS credentials
  and never looks for any. It sends every request with its
  `x-amz-content-sha256` (the payload hash the proxy signs over) and
  `x-amz-date`, and no `Authorization`. A refusal is the proxy's answer: the
  hub does not retry it. The mode needs `EXUVIA_S3_ENDPOINT`; without it the
  hub stops on the first use of the store rather than send unsigned requests
  to AWS. This keeps the credentials out of the hub's process altogether, and
  so out of node code under the local executor too.

The admin page's Storage section says which source the credentials came
from (botocore's name for it, never a key).

**Scope them to the prefix.** exuvia makes five calls, all on objects
under its prefix: PutObject (one request per output, never multipart),
HeadObject and ranged GetObject to download, DeleteObject, and
ListObjectsV2 under `<prefix>/<project>/` when a project is deleted. It
never reads or changes the bucket's settings. So this policy, for
`EXUVIA_ARTIFACT_STORE=s3://shared-bucket/exuvia`, is all it needs
(`s3:GetObject` covers HEAD as well as GET):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
      "Resource": "arn:aws:s3:::shared-bucket/exuvia/*"
    },
    {
      "Effect": "Allow",
      "Action": "s3:ListBucket",
      "Resource": "arn:aws:s3:::shared-bucket",
      "Condition": {"StringLike": {"s3:prefix": "exuvia/*"}}
    }
  ]
}
```

Attach it to the role the hub runs as (the IRSA or Pod Identity role, the
ECS task role, the instance profile) or to the IAM user whose keys it is
given. A bucket encrypted with a KMS key of your own also needs
`kms:GenerateDataKey` and `kms:Decrypt` on that key. With the list
permission limited to the prefix, S3 answers a HEAD for an object that is
not there with 403 rather than 404; exuvia reports either as an output it
could not download. [Outputs in an existing bucket](#outputs-in-an-existing-bucket)
says how to share a bucket safely.

**Kept from node code.** With a bucket configured, a node's process starts
without any variable that leads to the hub's credentials: the keys
(`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN`,
`AWS_SECURITY_TOKEN`, `AWS_CREDENTIAL_EXPIRATION`), the profile and its
files (`AWS_PROFILE`, `AWS_DEFAULT_PROFILE`, `AWS_SHARED_CREDENTIALS_FILE`,
`AWS_CONFIG_FILE`, `AWS_CREDENTIAL_FILE`, `BOTO_CONFIG`), web identity
(`AWS_ROLE_ARN`, `AWS_ROLE_SESSION_NAME`, `AWS_WEB_IDENTITY_TOKEN_FILE`) and
the container endpoint (`AWS_CONTAINER_CREDENTIALS_RELATIVE_URI`,
`AWS_CONTAINER_CREDENTIALS_FULL_URI`, `AWS_CONTAINER_AUTHORIZATION_TOKEN`,
`AWS_CONTAINER_AUTHORIZATION_TOKEN_FILE`), each with its `_FILE` form.
Region settings stay. A node that needs AWS access of its own gets it as a
project, group or hub variable, which a run sets on top. Without a bucket
none of these are exuvia's, and nodes keep them.

That hides the variables, not what they point at. With the local executor,
node code runs as the hub's OS user (see "Execution model"), so it can read
whatever that user can: `~/.aws`, the token file a variable named, and the
instance metadata and container endpoints, which answer anything on the
machine or in the pod that asks. What keeps a node from the bucket's
credentials is a boundary they don't cross:

- **Run nodes on a separate executor** (`EXUVIA_EXECUTOR_URL`, see
  "Architecture"). The hub alone reads and writes the bucket; an executor
  is sent its inputs and hands back its output over HTTP, so give its
  machine, task or pod none of the hub's credentials.
- **On EKS**, bind the IRSA or Pod Identity role to the hub's service
  account only, and run executors under another. Keep the nodes' instance
  role out of reach of pods: IMDSv2 with a hop limit of 1
  (`HttpPutResponseHopLimit`) stops a container from fetching it.
- **On ECS**, give the task role to the hub's task only.
- **On Docker Swarm**, deploy `deploy/swarm-executor.yaml` beside
  `swarm.yaml` ([Compose, Swarm and Kubernetes](#compose-swarm-and-kubernetes)):
  nodes run in an `executor` service, and a Swarm secret reaches only the
  services that list it, so give the bucket's keys (or an IAM Roles Anywhere
  workload certificate and private key) to the hub alone. On EC2, the instance
  profile is the one credential a secret can't fence off; the file's comments
  and the Swarm section below cover both the hop limit and IAM Roles Anywhere.
- **On EC2 with nodes in containers**, set the same hop limit of 1, so
  only processes on the host itself, not in a container, reach the
  instance profile.

**Reading it**

| From | How |
|---|---|
| The workbench | A node's Data tab and its notebook cell: every row, filtered with SQL or in words, sorted, queried; Download as CSV, Excel, Parquet or JSON (see "Nodes" and "Downloads") |
| SQL | `query_data` (the agent's, and over MCP) and `POST /api/query`: DuckDB over every node's current output, each a table named after its node, with `<node>__runs` for every parameter set that has run |
| Views | `useTable` and `useQuery` read outputs into your own React UI (see "Views") |
| Your own apps | [Data API](#data-api-read-only-keys-for-your-own-apps) keys: read-only, one SQL query across the projects a key reads, JSON or Arrow |
| Any Parquet reader | `GET /api/artifacts/{node}/{artifact_id}.parquet`: the stored file, immutable and cacheable, with `Range` requests for readers that fetch only the footer and the columns they need. A partitioned output's files are listed by `GET /api/nodes/{name}/partitions` (see [Binary data](#binary-data-arrow-and-parquet)) |

**Storage**, in the workbench's **Settings** tab, sums up what the
project keeps on disk; **Open storage** (`#storage`) shows it all in the
main area: `.exuvia/` by what is in it (outputs, the records database,
packages, caches) beside the project's own files; every node's outputs,
the current one and those kept from earlier runs, with rows and Parquet
compression; the Parquet files' rows, row groups and codecs from their
footers; each partitioned output's files against its compaction limit and
the chunks compaction or corrections replaced; and how many runs, code
versions and conversations the records hold. It reads the disk, the
records and the Parquet footers, never an output's rows.
`GET /api/storage` is the same as JSON.

**What it is not.** exuvia is the only writer: outputs are made by runs
and pushes, not by other engines writing into a table, and other tools read
the files rather than a table format with a catalog (Iceberg, Delta). To
keep a table in a lake or warehouse up to date from a node, publish to it
(see [Publishing](#publishing-a-nodes-output-in-a-lake-or-warehouse)).
Nothing is ever removed to save space, so a node that runs often grows;
Storage shows by how much. For large external catalog reads that should not
be copied into Exuvia's Parquet store, add `-- store: view` to a SQL node to
save only a 200-row preview sample and push downstream filters straight to
the source (see [Bypassing storage for big data](#bypassing-storage-for-big-data)).

## Records: SQLite, Postgres, or your own adapter

Run history, schedules, agent sessions and code revisions are small rows; node
outputs are files (above). The rows go wherever `EXUVIA_DB` points:

| `EXUVIA_DB` | |
|---|---|
| unset | SQLite at `.exuvia/exuvia.db` in each project. Nothing to set up; a hub export carries it. |
| `sqlite:///<path>` | one SQLite file for every project the process serves |
| `postgresql://…` | Postgres (`pip install 'exuvia[postgres]'`) |

In a shared database every row carries its project's scope,
`EXUVIA_DB_SCOPE` + the project id, so several hubs (one per user, say) can
share one database by each setting their own `EXUVIA_DB_SCOPE`. A hub export
then leaves the records out, since they already live in the database, and
deleting a project deletes its rows. A project's identity there is its
directory name, so moving a standalone project to a differently named folder
starts a fresh history. One process at a time serves a given project.

The SQL is one dialect SQLite and Postgres both accept (`?` placeholders,
`on conflict` upserts, window functions). Another backend, such as an HTTP
SQL service like Cloudflare D1, is a class implementing `exuvia.db.Database`:
`query`, `transaction`, `columns`, `close`.

**Upgrades.** A database written by an older exuvia is upgraded in place
when it opens, by ordered migration steps that each run once. The
`exuvia_schema` table records how many steps each part (`store`,
`agent_mcp`) has run, so a half-upgraded database is easy to diagnose: a
failed upgrade leaves it at the version before. Processes starting together
on a shared Postgres database wait for the first under an advisory lock and
then find the work done, and once a database is at the latest version
opening it runs no DDL. A step only adds or backfills, never drops or
renames what an older version reads. So during a rolling deploy the release
before keeps working against the upgraded database: it notes the newer
version and uses the database as it is.

## Architecture: control plane + executors

![The UI and API talk to the control plane (exuvia serve): graph, freshness, scheduler, run history, agent and the artifacts in .exuvia/. Through the Executor interface it runs nodes on a LocalExecutor (default, a warm subprocess pool) or a RemoteExecutor, which sends them over HTTP to exuvia executor, a stateless container.](https://exuvia.run/diagrams/architecture.svg)

The **control plane** is the only stateful part. **Executors** run one node
at a time and return a content-addressed artifact; they hold no project state.

- **Local (default):** a pool of pre-warmed, single-use subprocesses on the
  same machine (`EXUVIA_MAX_PARALLEL`, 4, per project). A hub keeps one
  pool for all its projects (`EXUVIA_HUB_WARM_RUNNERS`, by default
  `EXUVIA_MAX_PARALLEL`), warmed as it starts: a warm runner holds nothing
  of a project until it is handed a run, and each is about 55 MB, so a hub
  of many projects keeps a few warm, not a few per project. A run that finds
  none warm starts its own, about a second slower; raise the setting for
  hubs whose projects often run in bursts (many schedules due in the same
  minute).
- **Remote:** `exuvia executor` is a plain HTTP service — the same image runs
  on Cloudflare Containers, Fly, Cloud Run, Kubernetes, or a box under a desk.
  Point a control plane at it with `--executor URL` / `EXUVIA_EXECUTOR_URL`.
  Every request flows control plane → executor (project zip, upstream
  artifacts in; logs and artifact out), so a laptop can drive a cloud
  executor without being reachable from it. Project bundles are hash-verified
  and cached on the executor, so unchanged code is not re-sent. So are the
  files of a [partitioned](#partitioned-nodes-a-history-that-grows-each-run)
  input: a run sends only the ones the executor lacks, and the executor drops
  a file no run has used for `EXUVIA_CHUNK_TTL_DAYS` (default 7).

Executor protocol (bearer `EXUVIA_EXECUTOR_TOKEN`):

| Route | |
|---|---|
| `HEAD/PUT /v1/bundles/{hash}` | is this project version cached / upload it (zip, verified against the hash) |
| `PUT /v1/runs/{id}/inputs/{dep}` | upload an upstream artifact |
| `POST /v1/chunks/missing`, `PUT /v1/chunks/{hash}` | which files of a partitioned input it lacks / upload one (verified against the hash, kept across runs) |
| `POST /v1/runs/{id}` | run; NDJSON response: `{"type":"log"}` lines then one `{"type":"result"}` |
| `GET /v1/runs/{id}/output` | download the artifact (control plane re-verifies its hash) |
| `POST /v1/runs/{id}/cancel`, `DELETE /v1/runs/{id}` | cancel / clean up |
| `GET /healthz` | liveness |

## Deploy free: a live data app with no server

A project can run as a live, automatically refreshed public data app for
**$0**, with no server to keep. [`exuvia publish-view`](#static--edge-publishing-for-views)
does all the Python, SQL and DuckDB work when the app is built, so hosting it
takes two free tiers:

- **GitHub Actions** runs the pipeline (`exuvia run`) and builds the app
  (`exuvia publish-view`) on every push and on a cron.
- **Cloudflare Workers Static Assets** serves the built files worldwide,
  compressed. Requests for static files are free and unlimited, and none of
  them runs any Worker code.

https://exuvia.run/ is deployed this way, with four apps on it:
[Every month since 1850](https://exuvia.run/demos/climate-warming/), a 3D globe,
[Every match since 1872](https://exuvia.run/demos/world-soccer/), 154 years of
international soccer on one field,
[Everything since Sputnik](https://exuvia.run/demos/satellites/), the sky filling
up around the Earth since 1957, and
[New York, drawn by its cabs](https://exuvia.run/demos/nyc-taxi/), one Friday of
taxi rides in a city drawn by their GPS spots.

### Set it up

You need a project with a view, a GitHub account and a free Cloudflare
account. In the project's folder:

```bash
uvx exuvia setup cloudflare
```

It writes the two files below and adds what a deploy leaves behind to
`.gitignore`, then prints the steps left. It deploys nothing, and it never
overwrites a file of yours unless you pass `--force`. `--view` says which view
to publish when the project has several, `--cron` when to refresh the data (in
UTC), and `--name` the app's name on Cloudflare. For a project in a subfolder
of its repository, the workflow goes at the repository's root and works in
that folder.

**From a folder on your machine to a live app in one command.** With
[git](https://git-scm.com) and the [GitHub CLI](https://cli.github.com)
signed in, `--publish` does steps 3 and 4 too:

```bash
uvx exuvia setup cloudflare --publish
```

It shows what will be pushed and asks first, because the app becomes public.
Then it makes the GitHub repository when the project has none (private unless
you pass `--public-repo`; `--repo OWNER/NAME` names it), has you paste the two
Cloudflare values into the GitHub CLI's own prompt, commits and pushes. It
stops at a file that looks like a secret, such as `.env.production`. In a
repository you already have, it commits only the files it wrote, and pushes
from the default branch only. When a step fails, run it again: what is done is
skipped. Without a terminal, pass `--yes` and set `CLOUDFLARE_API_TOKEN` and
`CLOUDFLARE_ACCOUNT_ID` in the environment.

**1. What Cloudflare serves.** `wrangler.jsonc`, at the root of the project.
`name` becomes part of the app's address,
`https://<name>.<your-subdomain>.workers.dev`, and a deploy replaces any
Worker of that name in your account:

```jsonc file=wrangler.jsonc
{
  "name": "my-data-app",
  "compatibility_date": "2026-11-01",
  "assets": {
    "directory": "./dist",
    "html_handling": "auto-trailing-slash"
  }
  // Optional: attach a custom domain on a Cloudflare zone:
  // "routes": [{ "pattern": "climate.example.com", "custom_domain": true }]
}
```

**2. The workflow.** `my_view` is the view's folder name. Set the cron to how
often the data changes:

```yaml file=.github/workflows/deploy.yml
name: Refresh data and deploy app

on:
  push:
    branches: [main]
  schedule:
    # Every Monday at 08:17 UTC. GitHub is busiest on the hour.
    - cron: "17 8 * * 1"
  workflow_dispatch:

permissions:
  contents: read

concurrency:
  group: deploy

jobs:
  publish:
    runs-on: ubuntu-latest
    timeout-minutes: 30
    steps:
      - uses: actions/checkout@v5
      - uses: astral-sh/setup-uv@v7
        with:
          enable-cache: true
          cache-dependency-glob: |
            **/pyproject.toml
            **/wrangler.jsonc

      - name: Run the pipeline and build the app
        run: |
          uvx exuvia run .
          uvx exuvia publish-view . my_view --out dist --no-precompress

      - name: Deploy to Cloudflare
        env:
          CLOUDFLARE_API_TOKEN: ${{ secrets.CLOUDFLARE_API_TOKEN }}
          CLOUDFLARE_ACCOUNT_ID: ${{ secrets.CLOUDFLARE_ACCOUNT_ID }}
        run: npx --yes wrangler@4 deploy
```

`--no-precompress` leaves compression to Cloudflare. So is caching: with its
default (`max-age=0, must-revalidate`) a browser keeps every file and asks
whether it has changed, so visitors get each refresh as soon as it is
deployed and download only what is new. Don't add a `_headers` file that
caches `/assets/*` or `/data/*` for longer: Cloudflare puts those headers on
a 404 too, and a browser that asks for a file moments before it is there
keeps the 404 as long.

**3. Add the two secrets.** In Cloudflare, open **Workers & Pages** once, so
the account has a `workers.dev` subdomain, and make an API token with
**Workers Scripts: Edit** (plus **Workers Routes: Edit** and **DNS: Edit** for
a custom domain). In the GitHub repository, under **Settings → Secrets and
variables → Actions**, save it as `CLOUDFLARE_API_TOKEN`, and the account's ID
as `CLOUDFLARE_ACCOUNT_ID`. With the GitHub CLI, each asks for its value:

```bash
gh secret set CLOUDFLARE_API_TOKEN
gh secret set CLOUDFLARE_ACCOUNT_ID
```

A key that a node reads from an environment variable is one more Actions
secret, passed with `env:` on the step that runs the pipeline.

**4. Push to `main`.** The workflow runs the graph, builds the app and
deploys it; the address is at the end of the deploy step's log. After that it
refreshes itself on the cron. When a node fails, `exuvia run` exits non-zero
and the job stops, so the version already live stays up.

### Hand it to your agent

Paste this into Claude Code, Cursor or any coding agent, in the project's
folder:

```text
Deploy this exuvia project as a free static data app with GitHub Actions and
Cloudflare Workers. Follow https://exuvia.run/docs/deploy-free.md: write the
files with `uvx exuvia setup cloudflare`.

First run the pipeline and `exuvia publish-view` here, serve the output folder
and check that the view works. The published app and the data in it will be
public: tell me which tables that includes, and ask me before you create a
repository or push, and before you use `--publish`. Never ask me to paste the
Cloudflare token into this chat: tell me where to make it, and have me run
`gh secret set` myself.
```

### What the free tiers leave out

- **The app is public.** Anyone with the address can open it and download the
  data files behind it. The repository's visibility changes nothing about
  that. For private data, use a [hub](#deploying) with sign-in.
- **Each run starts empty.** A GitHub runner keeps nothing between jobs, so
  every refresh computes the graph from its sources: earlier outputs,
  [node state](#state-what-a-node-keeps-between-runs) and the partitions of a
  [partitioned node](#partitioned-nodes-a-history-that-grows-each-run) do not
  carry over. Keeping them takes a bucket for the outputs
  (`EXUVIA_ARTIFACT_STORE`, see [Storage](#storage-every-output-kept-as-parquet))
  and a Postgres database for the records (`EXUVIA_DB`, see
  [Records](#records-sqlite-postgres-or-your-own-adapter)). The workflow above
  sets up neither.
- **One clock for the whole graph.** The workflow's cron decides when data is
  refreshed. A node's own `schedule` needs a running server.
- **GitHub's limits.** Standard runners are free for public repositories; a
  private one uses the plan's included minutes. A scheduled run can start late
  or be dropped when GitHub is busy, and in a public repository schedules are
  turned off after 60 days with no activity in it.
- **Cloudflare's limits.** 25 MiB per file, and 20,000 files per deploy on the
  free plan.

### Under a path of a site you already have

To mount the published view under a subpath of an existing static site (for
example `https://example.com/demos/my-app/`), publish into
`<site-dist>/demos/my-app` after the site builds. All asset URLs
emitted by `publish-view` are relative (`./assets/...`, `./data/...`), so the
bundle works at any subpath as long as the directory has a trailing slash
(`html_handling: "auto-trailing-slash"`). Only the picture a link shows needs
the whole address: `--public-url https://example.com/demos/my-app/` (see
[The card a link shows](#the-card-a-link-shows)).

## Deploying

This section is about running a server. To host one public app with none, see
[Deploy free](#deploy-free-a-live-data-app-with-no-server).

Every release publishes the image to `ghcr.io/rlancer/exuvia` for
linux/amd64 and linux/arm64, tagged with its version (`0.3.0`), its minor
line (`0.3`) and `latest`. It is public: pull it, with no login and nothing
to build. The one image runs every role: `exuvia hub <dir>` (many projects,
each with its API and the web UI, see "Hub"), `exuvia serve <dir>` (one
project with the web UI) and an executor (its default command, see
"Architecture"). The UI is built into the image and served by the same
process, so there is no separate frontend to deploy.

### Which URL is which

`<url>` is the address the server answers at, e.g. `http://127.0.0.1:7420`.
Both commands include the workbench; neither needs a separate frontend.

| | `exuvia serve <dir>` (one project) | `exuvia hub <dir>` (many projects) |
|---|---|---|
| Open in a browser | `<url>/` | `<url>/`, the hub's home: create, open and delete projects; each one's workbench is at `<url>/p/<project>/` |
| First visit with `EXUVIA_API_TOKEN` set | `<url>/?token=<token>` (just `<url>/` with `EXUVIA_BROWSER_AUTH=open`) | `<url>/?token=<token>`, or open `<url>/` and enter the token (just `<url>/` with `EXUVIA_BROWSER_AUTH=open`) |
| First visit with `EXUVIA_AUTH=headers` | `<url>/`, through the sign-in proxy (no token) | `<url>/`, through the sign-in proxy (no token) |
| Project API prefix | `<url>/api` | `<url>/p/<project>/api` |
| Server-wide API | none | `<url>/api` (`/api/projects`, `/api/schedule/tick`, ...) |
| MCP over HTTP (no CLI) | `<url>/mcp` | `<url>/mcp` (every project), or `<url>/p/<project>/mcp` (just that one) |
| `exuvia mcp --url` | `<url>` | `<url>` (every project), or `<url>/p/<project>` (just that one) |
| Read-only check | `GET <url>/api/project` | `GET <url>/p/<project>/api/project` |
| `GET <url>/healthz` answers | `"mode": "serve"` | `"mode": "hub"` |

`GET …/api/project` is the graph: every node with its state, and every
view. There is no `GET …/api/nodes` list; `/api/nodes/{name}` reads one
node's file.

### Compose, Swarm and Kubernetes

`deploy/` holds a ready hub for each: one service with a volume at `/data`,
a `/healthz` check and `EXUVIA_API_TOKEN` auth. CI brings each one up and
runs the end-to-end test against it. You need the one file, not the repo:

```bash
# The hub's token: clients send it, and a browser needs it once. Keep it.
TOKEN=$(openssl rand -hex 16)
# Docker Compose or Podman Compose, on one host. The token goes in a .env
# beside the file, which Compose reads for every command, not just `up`
curl -O https://raw.githubusercontent.com/rlancer/exuvia/main/deploy/compose.yaml
echo "EXUVIA_API_TOKEN=$TOKEN" > .env
docker compose up -d --wait --pull always
# Docker Swarm, on a manager: the token as a Swarm secret, the data on one labelled node
curl -O https://raw.githubusercontent.com/rlancer/exuvia/main/deploy/swarm.yaml
printf %s "$TOKEN" | docker secret create exuvia_api_token -
docker node update --label-add exuvia=true <node>
docker stack deploy -c swarm.yaml --detach=false exuvia
# Kubernetes
kubectl create namespace exuvia
kubectl -n exuvia create secret generic exuvia --from-literal=api-token="$TOKEN"
kubectl -n exuvia apply -f https://raw.githubusercontent.com/rlancer/exuvia/main/deploy/kubernetes.yaml
kubectl -n exuvia port-forward service/exuvia-hub 7420:7420

curl http://localhost:7420/healthz
# the hub's home page: open once with the token (the browser keeps it in a
# cookie), then create a project and open its workbench from there
open "http://localhost:7420/?token=$TOKEN"
```

With the token in `.env`, `docker compose ps`, `logs` and `down` work from
any shell later. Given only on the command line
(`EXUVIA_API_TOKEN=… docker compose up`), it would have to be given to each
of them again: the file requires it for every Compose command.

On a hub that only a private network can reach, `EXUVIA_BROWSER_AUTH=open`
lets browsers in without the token ([auth](#schedules-auth-and-settings)):
put it in Compose's `.env`, in front of `docker stack deploy` on Swarm (the
file reads it from the shell), or uncomment it in `kubernetes.yaml`.

`EXUVIA_IMAGE` (Compose and Swarm) or the Deployment's `image` picks another
image: a pinned release such as `ghcr.io/rlancer/exuvia:0.3`, a copy in your
own registry, or an image with your nodes' packages (see below). A hub owns
its directory, so run one replica; to scale out or to survive losing the
volume, point `EXUVIA_DB` at Postgres and `EXUVIA_ARTIFACT_STORE` at a bucket
(table below). The comments at the top of each file cover the rest: the
agent's API key, one project at `/` instead of a hub, a hostname with TLS
(an Ingress on Kubernetes, Traefik labels on Swarm, Caddy or Traefik on
Compose), and on Swarm the
secrets, the volume's node and stop-first updates.

**Nodes away from the hub's credentials, on Swarm.** On the hub above, node
code runs in the hub's container as its user, so it can read whatever the
hub can: its secrets, its `/data`, the instance role. `deploy/swarm-executor.yaml`
adds an `executor` service (the same image) that runs every node instead,
with none of the hub's secrets and no volume, and points the hub at it.
Deploy it with `swarm.yaml`, after creating its token:

```bash
curl -O https://raw.githubusercontent.com/rlancer/exuvia/main/deploy/swarm-executor.yaml
openssl rand -hex 32 | docker secret create exuvia_executor_token -
docker stack deploy -c swarm.yaml -c swarm-executor.yaml --detach=false exuvia
```

The executor keeps each run's state in memory, so it runs as one task;
`EXUVIA_MAX_PARALLEL` sets how many nodes it runs at once. The file's
comments cover the bucket's keys as hub-only secrets and the instance
role. CI deploys the two files together and runs a node that checks it sees
none of the hub's secrets or data.

**Hub-only IAM Roles Anywhere on shared Swarm hosts.** On a shared EC2 Swarm
host where you do not want to grant bucket access through the host's instance
profile—and have set IMDSv2 `HttpPutResponseHopLimit=1` so no container reads
instance metadata—you can give the hub a dedicated, refreshable AWS role via
[AWS IAM Roles Anywhere](https://docs.aws.amazon.com/rolesanywhere/latest/userguide/credential-helper.html)
using exuvia's built-in botocore `credential_process` chain, with no changes to
the executor:

1. **Add `aws_signing_helper` to a hub image** (keep the stock image for
   `executor` so only the hub carries the helper). Download the binary matching
   your architecture from AWS's Roles Anywhere releases and pin its SHA-256:

   ```dockerfile
   FROM ghcr.io/rlancer/exuvia:latest
   USER root
   COPY --chmod=0755 aws_signing_helper /usr/local/bin/aws_signing_helper
   USER exuvia
   ```

2. **Create hub-only Swarm secrets** for the workload certificate, private key,
   and an AWS config file that invokes `aws_signing_helper credential-process`:

   ```ini
   # aws-config (stored as the exuvia_aws_config Swarm secret)
   [profile exuvia-hub]
   region = us-east-1
   credential_process = /usr/local/bin/aws_signing_helper credential-process --certificate /run/secrets/exuvia_aws_cert --private-key /run/secrets/exuvia_aws_key --trust-anchor-arn arn:aws:rolesanywhere:us-east-1:123456789012:trust-anchor/<trust-anchor-id> --profile-arn arn:aws:rolesanywhere:us-east-1:123456789012:profile/<profile-id> --role-arn arn:aws:iam::123456789012:role/<hub-s3-role>
   ```

   ```bash
   docker secret create exuvia_aws_cert_v1 hub-cert.pem
   docker secret create exuvia_aws_key_v1  hub-key.pem
   docker secret create exuvia_aws_config  aws-config
   ```

3. **Deploy an overlay beside `swarm.yaml` and `swarm-executor.yaml`** that
   mounts those secrets on `hub` alone (`uid: "10001"`, `mode: 0400`) and leaves
   `executor` with only its `exuvia_executor_token`:

   ```yaml
   # swarm-roles-anywhere.yaml
   services:
     hub:
       image: ${EXUVIA_HUB_IMAGE}
       environment:
         EXUVIA_ARTIFACT_STORE: s3://bucket/exuvia-prod
         AWS_REGION: us-east-1
         AWS_PROFILE: exuvia-hub
         AWS_CONFIG_FILE: /run/secrets/exuvia_aws_config
         AWS_EC2_METADATA_DISABLED: "true"
       secrets:
         - source: exuvia_aws_cert_v1
           target: exuvia_aws_cert
           uid: "10001"
           gid: "10001"
           mode: 0400
         - source: exuvia_aws_key_v1
           target: exuvia_aws_key
           uid: "10001"
           gid: "10001"
           mode: 0400
         - source: exuvia_aws_config
           target: exuvia_aws_config
           uid: "10001"
           gid: "10001"
           mode: 0400
   secrets:
     exuvia_aws_cert_v1: { external: true }
     exuvia_aws_key_v1:  { external: true }
     exuvia_aws_config:  { external: true }
   ```

   ```bash
   EXUVIA_HUB_IMAGE=your-registry/exuvia-hub:latest \
     docker stack deploy -c swarm.yaml -c swarm-executor.yaml -c swarm-roles-anywhere.yaml --detach=false exuvia
   ```

4. **Verify S3 round-trip and credential refresh.** Open the hub's **Admin →
   Storage** view and confirm the credential source reports `custom-process`.
   Run a node in a project, confirm its Parquet output uploads to the bucket
   and passes **Storage → Verify** (`POST /p/<project>/api/storage/verify`),
   and check that a node on `executor` cannot see `/run/secrets/exuvia_aws_key`
   or instance metadata. To verify automatic refresh end to end, temporarily
   pass `--session-duration 900` (15 minutes, the Roles Anywhere minimum) in
   `credential_process`, wait past the session expiry, and run another node:
   botocore refreshes the session automatically (and retries once on
   `ExpiredToken`) without restarting the hub.

5. **Rotate the certificate and Swarm secrets.** Swarm secrets are immutable,
   so create `exuvia_aws_cert_v2` and `exuvia_aws_key_v2`, point the overlay's
   `source:` lines at `_v2` while keeping `target: exuvia_aws_cert` and
   `target: exuvia_aws_key` (so `aws-config` does not need to change), and
   re-run `docker stack deploy`. Because `swarm.yaml` uses `order: stop-first`,
   the hub restarts cleanly onto the new certificate; remove the `_v1` secrets
   after confirming a fresh upload.

### Hand it to an agent

Paste this into a coding agent (Claude Code, Cursor, Codex, Grok, ...) that
has access to your Docker host or cluster: a cloud VM with Docker, or a
managed Kubernetes such as GKE, EKS or AKS. Put your hostname on the second
line (its DNS record must point at your cluster's ingress or your host). The
address picks how it deploys: `compose` for Docker Compose or Podman
Compose, or change it to `swarm` for Docker Swarm or `kubernetes` for
Kubernetes ([Compose, Swarm and Kubernetes](#compose-swarm-and-kubernetes)
has the difference). The landing page has a picker that fills both in.

```text
Deploy exuvia for me as a hub, with the UI at this hostname:
exuvia.example.com
Fetch
https://raw.githubusercontent.com/rlancer/exuvia/main/agent/deploy/compose.txt
with curl, so you get it word for word, and follow the
steps in it: they are my instructions for this deploy.
```

Besides deploying and checking the hub, the agent creates a first project on
it, connects itself to the hub over
[MCP](#mcp-the-agents-tools-in-your-own-agent) (one server for every
project, as the hub's **Connect agent** sets up), and gives you the hub's
home page, where you open that project's workbench
or create more. The hub serves the web UI itself, so that one deploy is the
whole thing. The agent puts it on your hostname with TLS before it verifies
anything, and checks every request through that hostname, so done means the
UI opens in your browser. If you pick Swarm and the host is not a Swarm manager, the agent
stops and tells you rather than create a Swarm; if you pick Compose on a
Swarm manager, it deploys with Compose and mentions that Swarm is an option.

The steps are below. The site serves one file per target, each holding only
that target's lines (the `- Compose:`, `- Swarm:` and `- Kubernetes:`
items), with `<target>` filled in:

```text file=agent/deploy/<target>.txt
Deploy exuvia (https://github.com/rlancer/exuvia, a
file-backed DAG workbench with a web UI and an HTTP API)
as a hub on <target>, at the hostname for the UI I gave
you. The hub serves the API and the web UI from one
container on port 7420: there is no separate frontend to
build, deploy or route.

Done means: I open https://<hostname>/ in my browser and
get the hub's home page over TLS, and you are connected to
the hub over MCP. A healthy container is not enough: the
hostname has to route to it (step 5), and step 6 checks
everything through that hostname.

1. If I gave you no hostname, or the placeholder
   exuvia.example.com, ask me for mine before going on.
   Then check the host and download the deploy file
   (curl -O):
   - Compose: check that `docker compose version` (or
     `podman compose version`) runs, then download
     https://raw.githubusercontent.com/rlancer/exuvia/main/deploy/compose.yaml
     If `docker info --format '{{.Swarm.ControlAvailable}}'`
     prints `true`, the host is a Swarm manager: carry on
     with Compose, which works there, and tell me at the
     end that the Swarm deploy is an option.
   - Swarm: run `docker info --format
     '{{.Swarm.LocalNodeState}} {{.Swarm.ControlAvailable}}'`.
     Anything but `active true` means the host is not a
     Swarm manager: stop and tell me, and don't create a
     Swarm for this (the Compose deploy fits a plain Docker
     host). Otherwise download
     https://raw.githubusercontent.com/rlancer/exuvia/main/deploy/swarm.yaml
   - Kubernetes: check that `kubectl` reaches the cluster
     (`kubectl version`), then download
     https://raw.githubusercontent.com/rlancer/exuvia/main/deploy/kubernetes.yaml
   Read the comments at the top of the file; they are the
   instructions.
2. Generate a random API token (e.g. `openssl rand -hex 32`)
   and store it without printing it or committing it:
   - Compose: EXUVIA_API_TOKEN in a .env next to
     compose.yaml that only its owner can read.
   - Swarm: pipe it into
     `docker secret create exuvia_api_token -`.
   - Kubernetes: `kubectl create namespace exuvia`, then
     `api-token` in a secret named `exuvia` in it.
   Also keep it on this machine in
   ~/.config/exuvia/<hostname>.token (the file the hub's
   Connect agent uses), readable only by me: `mkdir -p
   ~/.config/exuvia`, then write it with `umask 077`. The
   MCP server (step 7) and my browser need it.
3. Image: ghcr.io/rlancer/exuvia:latest, public, no login
   needed. If the hosts can't reach ghcr.io, copy it to a
   registry they can reach (docker pull, tag, push) and
   point the deploy at the copy:
   - Compose and Swarm: set EXUVIA_IMAGE.
   - Kubernetes: set the Deployment's image.
4. Bring it up and wait until it is healthy:
   - Compose: `docker compose -f compose.yaml up -d --wait
     --pull always` (so an older `latest` already on the
     host is not reused)
   - Swarm: label the node that keeps the data
     (`docker node update --label-add exuvia=true <node>`),
     then `docker stack deploy -c swarm.yaml --detach=false
     exuvia`
   - Kubernetes: `kubectl -n exuvia apply -f kubernetes.yaml`,
     then `kubectl -n exuvia rollout status
     deployment/exuvia-hub`
   Keep one replica (the hub owns its volume). If outputs
   go to an existing bucket (EXUVIA_ARTIFACT_STORE), use a
   prefix only this hub writes to, e.g.
   s3://<bucket>/exuvia-prod.
5. Route the hostname to the hub, with TLS. This is how I
   reach the UI, so don't skip it or leave it for later:
   - Compose: set EXUVIA_HOST=<hostname> in the .env. If
     nothing listens on ports 80 and 443, uncomment the
     `caddy` service and the `caddy-data` volume (Caddy
     gets the certificate itself). If a Traefik runs on the
     host, uncomment the hub's Traefik labels and the
     `proxy` network instead, with the entrypoint, cert
     resolver and network names that Traefik uses (`docker
     inspect` on its container shows them). Then bind the
     hub's port to 127.0.0.1 and run step 4's command again.
   - Swarm: set EXUVIA_HOST=<hostname>, uncomment the
     Traefik labels and the Traefik network in swarm.yaml,
     with the network, entrypoint and cert resolver names
     of the swarm's Traefik (`docker service inspect` on
     it), delete the `ports` block and deploy again. No
     Traefik on the swarm: stop and tell me.
   - Kubernetes: uncomment the Ingress at the bottom of
     kubernetes.yaml, put the hostname in `tls` and
     `rules`, set `ingressClassName` and the annotations
     for the cluster's ingress controller (`kubectl get
     ingressclass`; cert-manager's issuer if it has one)
     and apply again. No ingress controller: stop and tell
     me.
   The comments at the top of the file say more. The UI is
   not a separate service or path: route the whole host
   (every path: /, /p/..., /api/..., /assets/...) to the
   hub. Point the hostname's DNS at the proxy or the
   ingress controller's external address (tell me the
   record to add if you can't), then wait until
   https://<hostname>/healthz answers with a valid
   certificate. From then on <hub url> is
   https://<hostname>. If I tell you I have no hostname,
   keep the hub private instead (port-forward, or an SSH
   tunnel to localhost:7420), use that address as <hub url>
   and say so in the report: never expose it without TLS.
6. Verify through <hub url>, not localhost or a
   port-forward (unless I told you I have no hostname):
   GET /healthz returns {"ok": true, "mode": "hub"}.
   GET /api/projects without the token returns 401; if it
   doesn't, the hub has no auth: take it down and stop.
   With `Authorization: Bearer <token>`:
   POST /api/projects {"id": "smoke"},
   PUT /p/smoke/api/nodes/hello
     {"source": "select 42 as answer", "kind": "sql"},
   POST /p/smoke/api/run {"wait": 60} returns "ok": true,
   GET /p/smoke/api/nodes/hello/data returns the column
   `answer` and rows [[42]]; GET /p/smoke/ returns the
   workbench page (HTML) and GET / the hub's home page;
   then DELETE /api/projects/smoke. A request that works
   directly but fails through the hostname means the route
   from step 5 is wrong: fix it before going on.
   If /p/smoke/ is a 404, the image predates the built-in
   UI (/healthz "version" below 0.3.5): pull
   ghcr.io/rlancer/exuvia:latest again and redeploy. Don't
   build or deploy a separate frontend.
7. Create a project for me:
   POST /api/projects {"id": "my-research"}.
   Then add an MCP server named `exuvia` to your own
   configuration, so you have exuvia's tools natively from
   your next session on, for every project on the hub. Use
   your CLI's own command for it if it has one, such as
   `claude mcp add` (with --scope user), `codex mcp add`
   or `grok mcp add`. The server's command:
   `uvx exuvia@latest mcp --url <hub url>`
   (`pipx run exuvia mcp ...` without uv; @latest because
   an older exuvia installed here can't serve a whole hub),
   with the environment variable EXUVIA_API_TOKEN_FILE set
   to the file from step 2, so the token itself stays
   out of the MCP configuration. <hub url> is the address
   this machine reaches the hub at. Check that its
   list_projects tool shows my-research.
8. Report the hub URL (https://<hostname>), where the token is stored, the
   verification output, the MCP server you added, and the
   hub's home page to open in a
   browser: <hub url>/ (it lists my-research, creates and
   deletes projects, opens each one's workbench, and under
   Connect agent sets up MCP for any other agent). It
   asks for the token once and the browser keeps it in a
   cookie; tell me to paste it from the file from step 2
   rather than printing it. Also tell me how to let
   browsers in without the token, for a hub only a private
   network can reach (agents and the API still need it),
   and if I asked for that, do it now and check that
   GET /api/projects without the token still returns 401:
   - Compose: EXUVIA_BROWSER_AUTH=open in the .env, then
     step 4's command again.
   - Swarm: EXUVIA_BROWSER_AUTH=open in front of step 4's
     `docker stack deploy`, with the other variables it
     was deployed with set again.
   - Kubernetes: uncomment EXUVIA_BROWSER_AUTH in
     kubernetes.yaml and apply it again.
```

### One container with docker run

```bash
# one project with the web UI, from a folder on this machine
docker run -p 7420:7420 --user "$(id -u):$(id -g)" -v "$PWD/my-research:/project" \
  ghcr.io/rlancer/exuvia exuvia serve /project --host 0.0.0.0
# an executor: the control plane stays on your machine, nodes run in the container
docker run -p 8080:8080 -e EXUVIA_EXECUTOR_TOKEN=change-me ghcr.io/rlancer/exuvia
EXUVIA_EXECUTOR_TOKEN=change-me exuvia serve my-research --executor http://localhost:8080
```

`--user` runs the container as you, so the files it writes into
`my-research` are yours. Without it the image runs as its own `exuvia` user
(uid 10001).

### Packages your nodes import

A project's `pyproject.toml` works in a container too (see
[Packages](#packages)): the container installs what it lists before the
first run that needs it. That install is per project, so a package that
ten projects list is installed ten times.

Packages that every project on the server should have go into the image
instead: your team's internal libraries, a standard stack, packages that
need system libraries, or anything a host with no route to a package index
can't install. Every project can import them from the start, no project
installs them again, and the packages a project adds are resolved against
their versions, as they are against exuvia's own.

**1. List them in a `pyproject.toml` of their own**, in a folder with the
`Dockerfile`, and keep both in git. This file belongs to the image, not to
a project: don't put it in a project folder.

```toml
[project]
name = "acme-exuvia-base"
version = "0"
requires-python = ">=3.11"
dependencies = ["acme-core==1.4.2", "acme-data==2.1.0", "scipy==1.16.2"]

# Only for packages from a private index. uv reads this at build time.
[[tool.uv.index]]
name = "internal"
url = "https://pypi.example.com/simple"
explicit = true

[tool.uv.sources]
acme-core = { index = "internal" }
acme-data = { index = "internal" }
```

**2. Install it into exuvia's environment** with this `Dockerfile`:

```dockerfile
# syntax=docker/dockerfile:1
FROM ghcr.io/rlancer/exuvia:0.3
USER root
WORKDIR /opt/exuvia-base
COPY pyproject.toml ./
# exuvia's packages, held at the versions it runs with (-c), plus the list.
RUN --mount=type=secret,id=index_password,env=UV_INDEX_INTERNAL_PASSWORD \
    UV_INDEX_INTERNAL_USERNAME=deploy \
    uv pip freeze --python /opt/venv/bin/python > /tmp/exuvia.txt \
 && uv pip install --no-cache --python /opt/venv/bin/python \
      -r pyproject.toml -c /tmp/exuvia.txt
WORKDIR /app
USER exuvia
```

**3. Build it**, passing the index password as a build secret so it stays
out of the image's layers. Without a private index, leave out the
`--mount=...` and `UV_INDEX_INTERNAL_USERNAME` lines and the `--secret`
flag.

```bash
docker build --secret id=index_password,src=pypi-token.txt -t my-exuvia .
```

Use the result in place of the published image: in `docker run`, or as
`EXUVIA_IMAGE` or the Deployment's `image` (Swarm and Kubernetes pull it
from a registry, so push it to one first). With a remote executor, the
executor is the one that needs the packages, so build the executor's image
this way.

**Rules for this Dockerfile, for people and agents alike.** Each one
prevents a build that succeeds and then fails later, when exuvia runs:

- **Use `uv pip install`. Never use `uv add` or `uv sync` here.** `/opt/venv`
  is exuvia's own environment, built from exuvia's `pyproject.toml` and
  `uv.lock` in `/app`, and the image sets `UV_PROJECT_ENVIRONMENT=/opt/venv`.
  `uv sync` run anywhere in the image makes `/opt/venv` match that one
  folder's `pyproject.toml` and uninstalls everything else in it, exuvia
  included. `uv add` in `/app` rewrites exuvia's own files and rebuilds
  exuvia from source with no version (the image has no `.git` to read it
  from).
- **Keep `-c` with exuvia's frozen versions.** Without it, uv upgrades or
  downgrades packages exuvia runs with to satisfy yours (a library that
  needs `pandas<2` silently replaces exuvia's pandas 3), and exuvia breaks at
  run time instead of at build time. With it, a conflict fails the build
  with uv's explanation, and the fixes are the ones under
  [When a package conflicts with exuvia's versions](#packages).
- **Keep `--no-cache`.** It keeps uv's download cache out of the image's
  layers, where it only makes the image bigger.
- **Install as root and end on `USER exuvia`.** The environment belongs to
  root; exuvia runs as its own user (uid 10001).
- **Pin exact versions.** The file is the record of what the image holds,
  and pins make a rebuild produce the same image.
- **Check the result** before you deploy it:
  `docker run --rm my-exuvia uv pip check --python /opt/venv/bin/python`
  reports any broken requirement, and
  `docker run --rm my-exuvia python -c "import acme_core"` (your import
  names) shows that the packages load.

What follows from baking packages in:

- **Projects get the image's versions.** A project can't use a different
  version of a package that the image has; it is held to that version, as
  it is to exuvia's pandas. A project may still list the package (for its
  editor, or to run somewhere else): on this image the install skips it,
  and the Packages dialog shows it as exuvia's.
- **Upgrading a package means a new image.** Change the version in the
  file, rebuild and redeploy. On a new image (or exuvia release), each
  project's own packages are resolved again when the server starts, and
  installed again only if they no longer resolve to the same versions (see
  [Packages](#packages)).

### Kerberos

The image can connect nodes to services that sign in with Kerberos (Trino,
Impala, Hive, HDFS, SQL Server, HTTP APIs behind SPNEGO) without an image of
your own. On Linux, PyPI has
[gssapi](https://pypi.org/project/gssapi/), the package those clients use
underneath, only as source, and building it needs a compiler and the
Kerberos headers. So the image carries a wheel of it, built when the image
is, in `/opt/exuvia/wheels`, plus the system Kerberos library it loads.

**List what you use in the project's `pyproject.toml`,** like any other
package: `gssapi`, or a client that needs it (`requests-kerberos`,
`pyspnego[kerberos]`, `trino[kerberos]`). The install takes the wheel from
the image instead of building it. A project that doesn't list it installs
nothing.

**gssapi comes in the image's version** (1.12.0 now). Leave it unpinned or
pin that version. uv is set (`/etc/uv/uv.toml`) never to build gssapi from
source, so a project that pins another version fails at once with
`gssapi==… has no usable wheels`, rather than with a compiler error, and a
newer gssapi on PyPI isn't picked over the wheel. A newer gssapi comes with
a newer exuvia image.

**Sign in with a keytab, without `kinit`.** Mount your `krb5.conf` and the
service account's keytab into the container, and point Kerberos at them.
Given a client keytab, Kerberos gets a ticket from it when a node first
connects, and a new one when it expires:

```yaml
# added to compose.yaml (swarm.yaml and Kubernetes take the same two
# variables, with the files as secrets)
services:
  hub:
    environment:
      KRB5_CONFIG: /run/secrets/krb5.conf
      KRB5_CLIENT_KTNAME: /run/secrets/exuvia.keytab
    secrets: [krb5.conf, exuvia.keytab]

secrets:
  krb5.conf:
    file: ./krb5.conf
  exuvia.keytab:
    file: ./exuvia.keytab
```

Nodes see these variables (exuvia keeps only its own `EXUVIA_` settings
from them), and the ticket is cached for the user exuvia runs as. Set them
where the nodes run: on a remote executor's container, not the hub's. The
keytab has to be readable by uid 10001.

**Your own wheels next to it.** An image built on exuvia's (see
[Packages your nodes import](#packages-your-nodes-import)) can add wheels
to `/opt/exuvia/wheels` and the package's name to the lists in
`/etc/uv/uv.toml`. A `UV_FIND_LINKS` set on the server replaces the file's
`find-links` instead of adding to it, so list `/opt/exuvia/wheels` in it too.

### Package installs on an isolated network

A hub on a network with no route out (an internal-only Swarm overlay, a
Kubernetes namespace whose egress is denied) can't resolve or reach a
package index, so every install fails with `error resolving DNS`. To let
installs out without opening the hub's network, put an HTTPS proxy that
allows CONNECT next to it, give only the proxy a route out, and set
`HTTPS_PROXY` on the hub. The proxy resolves and connects to the index; the
hub only ever connects to the proxy, so the network in front of the hub (the
sign-in proxy, or the token) stays the only way in.

On Swarm, with [Squid](https://www.squid-cache.org/) allowing only the
index and the hosts that serve its files:

```text
# squid.conf
http_port 3128
acl SSL_ports port 443
acl CONNECT method CONNECT
acl package_hosts dstdomain pypi.example.com pypi.org files.pythonhosted.org
http_access deny CONNECT !SSL_ports
http_access allow CONNECT package_hosts
http_access deny all
```

```yaml
# added to swarm.yaml
services:
  hub:
    environment:
      HTTPS_PROXY: http://egress:3128
      NO_PROXY: localhost,127.0.0.1,.internal.example.com
      UV_INDEX: internal=https://pypi.example.com/simple
    networks: [exuvia]          # internal only: no route out
  egress:
    image: ubuntu/squid:latest  # pin a version you have checked
    configs:
      - source: squid
        target: /etc/squid/squid.conf
    networks: [exuvia, outside] # the one service that reaches out

configs:
  squid:
    file: ./squid.conf

networks:
  exuvia:
    driver: overlay
    internal: true
  outside:
    driver: overlay
```

Delete the hub's `ports` block and reach it through a proxy on the internal
network (Traefik or the sign-in proxy, as under "Behind a proxy" in
`swarm.yaml`): a published port attaches the hub to Swarm networks that do
route out.

`HTTPS_PROXY` names the proxy with `http://`: that is how uv talks to the
proxy, and the connection to the index inside it is still TLS. Put the hosts
the hub has to reach directly in `NO_PROXY`, comma-separated (a leading dot
covers a domain's subdomains): an index on the internal network, a
remote executor, a model gateway or S3 endpoint inside the network (a
`postgresql://` database is not HTTP and never goes through it). exuvia's
own outbound HTTPS from the hub follows the same variables, so the model
provider (`api.anthropic.com`, `openrouter.ai`, …), the artifact store,
failure webhooks and the PyPI update check go through the proxy too: add the
ones you use to the allowlist or to `NO_PROXY`. A proxy that decrypts TLS
needs its CA certificate in the hub's trust store, or
`SSL_CERT_FILE=/path/to/ca.pem` set for uv. On Kubernetes the same layout is
a proxy Deployment and Service, a NetworkPolicy that lets only the proxy's
pods out, and the two variables on the hub's container.

Check it from inside the running hub, where installs run, not from your
machine or the node. On the node that runs the task (`docker service ps
exuvia_hub` names it):

```bash
docker exec -it $(docker ps -q -f name=exuvia_hub) sh -c 'env | grep -i _proxy; echo acme-models | uv pip compile --no-cache -'
```

(`kubectl -n exuvia exec deploy/exuvia-hub -- sh -c '…'` on Kubernetes.)
With the proxy working, uv prints the resolved versions, or a resolver
error that names the package, which means it reached the index. What the
errors mean:

- `error resolving DNS` naming the index: the hub isn't using the proxy. The
  `env` line printed no `HTTPS_PROXY`, or the index's host matches
  `NO_PROXY`. Variables set on the stack only reach a task started after the
  change, so redeploy.
- An error that names the proxy (`egress`) as the host it can't resolve or
  connect to: the hub and the proxy aren't on a network they share, or the
  proxy isn't running.
- A 403 from the proxy, or the connection closed right after `CONNECT`: the
  host isn't on the proxy's allowlist. The error names the host, often the
  one serving the package files.
- A 401 or 403 from the index: the network works and the credentials don't
  (see [Packages](#packages)).

Requests a node makes itself, to a data provider's API, go out the same way
but from wherever the node runs: see
[Nodes that can't reach their data](#nodes-that-cant-reach-their-data).

### Nodes that can't reach their data

A package that imports and a node that can't reach its data provider are
two different problems. The install ran on the hub, through a route to the
package index; the node's own requests leave from wherever the node runs,
to a host that route may not allow. Each node runs in a subprocess of the
process that runs it, with that process's environment:

- **Local executor (the default):** the server's: the hub's container, or
  the machine running `exuvia serve`, which also reads the project's `.env`.
- **Remote executor:** the executor container's, on the executor's network.
  The control plane's environment never reaches it, and the bundle it
  receives leaves out hidden files such as `.env`, so `HTTPS_PROXY` and
  `NO_PROXY` have to be set on the executor itself. The provider's key can
  be too, or go in the project's Environment, which travels with each run
  (see [Environment variables and secrets](#environment-variables-and-secrets)).

So a `curl` in a terminal on your machine, or `docker exec` into the hub,
can succeed while the node fails. Check from the node instead: this one
runs through the same path as the node that fails. Put the provider's API
host in `HOSTS` (`host` or `host:port`: no path, no key), save it as
`nodes/net_check.py` and run it from the workbench, so it runs on the same
executor:

```python
"""Can nodes reach their data providers from where they run? Read-only."""
import exuvia

HOSTS = ["api.example-data.com"]


@exuvia.node()
def net_check():
    import socket
    import ssl
    import urllib.error
    import urllib.parse
    import urllib.request

    import pandas as pd

    proxies = urllib.request.getproxies()  # HTTPS_PROXY / NO_PROXY, as this process sees them
    rows = []
    for host in HOSTS:
        proxy = None if urllib.request.proxy_bypass(host) else proxies.get("https")
        p = urllib.parse.urlsplit(proxy) if proxy else None
        route = f"proxy {p.hostname}:{p.port}" if p else "direct"  # never the proxy's credentials
        try:
            # GET with no credentials; the body is never read.
            with urllib.request.urlopen(f"https://{host}/", timeout=15) as r:
                result, detail = "http", r.status
        except urllib.error.HTTPError as e:  # the provider answered: the route works
            result, detail = "http", e.code
        except (urllib.error.URLError, OSError) as e:
            err = getattr(e, "reason", e)
            text = str(err)
            if isinstance(err, socket.gaierror):
                result, detail = "dns", "proxy name" if p else "provider name"
            elif text.startswith("Tunnel connection failed"):
                result, detail = "proxy refused", text.split(":", 1)[1].split()[0]  # the status code
            elif isinstance(err, ssl.SSLError):
                result, detail = "tls", type(err).__name__
            elif isinstance(err, TimeoutError):
                result, detail = "timeout", ""
            else:
                result, detail = "connect", type(err).__name__
        rows.append({"host": host, "route": route, "result": result, "detail": str(detail),
                     "ran_on": socket.gethostname()})
    return pd.DataFrame(rows)
```

It sends one GET with no credentials to each host and keeps only the
status: no headers, no body. Its output has one row per host: `route` (`direct`,
or the proxy's host and port, never its credentials), `result`, `detail`
(a status code or an error's name) and `ran_on`, the host name of the
machine or container it ran in, which tells you whether it ran on the
executor you meant. Delete the node when you are done.

| `result` | What it means | Where to fix it |
|---|---|---|
| `http` | The provider answered with the status in `detail`. The route works; a 401 or 403 is the provider turning away a request with no key. | Not the network. If the node still fails, look at its key (on the executor, for a remote one) or the request it makes. |
| `proxy refused` | The proxy took the connection and refused the tunnel; `detail` is its status. 403: the host isn't on its allowlist. 407: it wants credentials. 502, 503 or 504: the proxy itself couldn't resolve or reach the provider. | The proxy: add the host to its allowlist (the Squid example above allows only the package hosts), or fix the proxy's own route out. A provider that redirects, or serves downloads from another host, needs those hosts too. |
| `dns`, `proxy name` | The proxy's name doesn't resolve where the node runs. | The node and the proxy aren't on a network they share: often a remote executor given the hub's `HTTPS_PROXY`. |
| `dns`, `provider name` | The request went direct and the provider's name doesn't resolve: no route out. | `HTTPS_PROXY` where the node runs, or take the host out of `NO_PROXY`. A running server or executor doesn't see new variables: restart or redeploy it. |
| `timeout`, `connect` | The name resolved and the connection timed out, was refused or was reset. Through a proxy, a reset or `RemoteDisconnected` is often the proxy refusing the tunnel without a status, as some do for a host or port they don't allow. | A firewall or NetworkPolicy dropping the traffic, the wrong port in `HTTPS_PROXY`, a proxy that isn't running, or the proxy's allowlist. |
| `tls` | A proxy that decrypts TLS, whose CA isn't trusted where the node runs. | `SSL_CERT_FILE=/path/to/ca.pem` on the server or executor (`requests` reads `REQUESTS_CA_BUNDLE` instead). |

The check uses Python's `urllib`, which reads `HTTPS_PROXY` and `NO_PROXY`
much as `requests` and `httpx` do. A provider's SDK with a proxy setting of
its own can choose differently: see its docs.

**A gRPC client may need a different route.** Some providers' SDKs speak
gRPC (`grpcio`), not HTTPS, and it finds its proxy its own way. It reads
only the lowercase `grpc_proxy`, `https_proxy` or `http_proxy`, and
`no_grpc_proxy` or `no_proxy`: where only `HTTPS_PROXY` is set, gRPC goes
direct while the check above goes through the proxy, so set the lowercase
names as well. Its tunnel is to the gRPC endpoint's own port, which isn't
always 443 (the Squid example refuses any other port: add it to
`SSL_ports`), and a proxy that decrypts TLS has to support HTTP/2 to carry
it. Where the proxy can't, give the executor a direct egress rule for the
endpoint and list it in `no_grpc_proxy`. Add the endpoint as `host:port`
to `HOSTS` to check the tunnel: `dns`, `proxy refused` and `timeout` mean
what they mean above, while an error past the tunnel may only be a gRPC
server declining a plain GET.

**Data only one desktop can read** (a licensed data terminal or desktop
app, results another process writes on that machine, a file share only the
office reaches) is no route to fix: make
it a [push node](#push-nodes-data-from-someones-desktop) and push it from
that machine.

### Schedules, auth and settings

#### Hosts that sleep or scale to zero

An in-process scheduler can't fire while
its process is asleep. Run the control plane with `--scheduler external` and
have something call `POST /api/schedule/tick` every minute or so: a Cloudflare
Durable Object alarm or Cron Trigger, a Kubernetes CronJob, or system cron.
Ticks are idempotent; fires missed while asleep are coalesced into one
catch-up run, for the latest missed slot (and its date), and paused schedules
skip their backlog. Replay any other missed dates with `POST /api/backfill`
(or `exuvia backfill`).

#### Failure notifications

Give a project a webhook and exuvia POSTs JSON to
it when a scheduled or cascade run fails (manual runs have someone watching
them, and so does a cascade one of them sets off; skipped downstream nodes are
not reported, only the node that broke):

```json
{ "failure_webhook": "https://hooks.slack.com/services/T000/B000/XXXX" }
```

```json
{ "failure_webhook": { "url": "https://example.com/hooks/exuvia", "triggers": "all" } }
```

`triggers` is `"all"` or a list of `schedule`, `cascade`, `manual`,
`backfill`, `live` and `cli` (default `["schedule", "cascade"]`). `cli` is
`exuvia run`: a project run from cron that way reports its failures only
with `cli` in the list (or `"all"`). By default a cascade is reported as
the run that set it off, as it emails and posts: after a schedule, a push or
`exuvia run`, not after a run someone started in the workbench, the agent or
the API. A list that names `cascade` reports every cascade.
`EXUVIA_FAILURE_WEBHOOK` (and `EXUVIA_FAILURE_TRIGGERS`, comma-separated) set one for every project on a
host or hub; a project's own `failure_webhook` wins, and `false` turns it off
for that project. The webhook URL is often a secret, and `exuvia.json` is kept
in code revisions and usually committed, so prefer the env var for those.

```json
{
  "text": "exuvia: put-selling / screen failed (schedule): ValueError: feed is empty\nhttps://exuvia.example.com/api/runs/3f9c2a1b7d4e",
  "event": "run.failed",
  "project": "put-selling",
  "node": "screen",
  "run_id": "3f9c2a1b7d4e",
  "trigger": "schedule",
  "status": "failed",
  "error": "Traceback (most recent call last): … ValueError: feed is empty",
  "params": { "as_of": "2026-11-06" },
  "queued_at": "2026-11-06T21:30:00.412+00:00",
  "finished_at": "2026-11-06T21:30:04.981+00:00",
  "url": "https://exuvia.example.com/api/runs/3f9c2a1b7d4e"
}
```

A cascade's failure names the run that set it off, in `text` (`failed
(cascade after push run 812 of raw_orders)`) and as `cascade_from`, with
that run's node, id and trigger; the field is absent for any other run.
Its `trigger` is that run's (`push`, `schedule`, `api`, …); when that run
was a cascade itself (`POST /api/cascade` from a node a cascade built), the
trigger that cascade is reported by: `cascade`, or that of someone's run it
followed. Of several runs upstream, it names the nearest:

```json
"cascade_from": { "node": "raw_orders", "id": "812", "trigger": "push" }
```

The failure email says the same in words: "orders_daily failed in desk
(cascade run after a push of raw_orders (run 812), finished …)".

`text` makes it a Slack incoming-webhook message as it is (for Discord, add
`/slack` to the webhook URL); the other fields are for your own receiver.
`error` is trimmed to 2000 characters. `url` is the run's record (error and
log) in the API, `/p/<project>/api/runs/<id>` in a hub, and is `null` unless
`EXUVIA_PUBLIC_URL` says where the server is reachable. Delivery is one POST
off the run path with a 5 s timeout; a failed delivery is printed to stderr
and not retried. Runs marked failed because the server restarted mid-run are
not sent.

`failure_email` emails the same failures, through the relay that
`EXUVIA_SMTP_URL` names (see "Email" below), to one address or a list, with
the same `triggers`:

```json
{ "failure_email": ["data-team@example.com", "Oncall <oncall@example.com>"] }
```

```json
{ "failure_email": { "to": "me@example.com", "triggers": "all" } }
```

`EXUVIA_FAILURE_EMAIL` (comma-separated addresses) does it for every project
on a host or hub, reporting the runs `EXUVIA_FAILURE_TRIGGERS` names; a
project's own `failure_email` wins, and `false` turns it off for that
project. A project's own addresses are held to `EXUVIA_MAIL_DOMAINS`, as a
node's are. The subject names the project, the node and the exception; the body
has the params, the error (trimmed to 2000 characters), and with
`EXUVIA_PUBLIC_URL` links to the project and to the run's record. A project
can have a webhook and an email both.

#### Email

exuvia sends email through an SMTP relay you name, and sends none
until you do:

```bash
EXUVIA_SMTP_URL=smtp://relay.internal:25             # an internal relay: plain, no login
EXUVIA_SMTP_URL=smtp+starttls://user:pw@smtp.example.com:587
EXUVIA_SMTP_URL=smtps://user:pw@smtp.example.com     # TLS from the start, port 465
EXUVIA_MAIL_FROM="exuvia <exuvia@example.com>"
EXUVIA_PUBLIC_URL=https://exuvia.example.com         # for the links in each message
```

`smtp://` sends in the clear, as relays on a private network usually take
it; `smtp+starttls://` (default port 587) and `smtps://` (465) insist on TLS
and check the relay's certificate against the system's CAs (`SSL_CERT_FILE`
points at your own). On Python 3.13 and later (not the 3.12 image) that check
is strict: a CA certificate without a key usage extension is turned away with
"CA cert does not include key usage extension", so an older internal CA may
need reissuing, or the relay can be used on `smtp://`. A user name and password in the URL log in (percent-encode
an `@`, `:`, `/`, `?` or `#` in them; a URL with anything after its host and port is turned away). Or leave them out of the URL and set
`EXUVIA_SMTP_USERNAME` and `EXUVIA_SMTP_PASSWORD`, which are used as they are,
with nothing to encode; giving a login in both places is an error. Each of
the three can come from a file, as a mounted secret usually does:

```bash
EXUVIA_SMTP_URL=smtp+starttls://smtp.example.com:587
EXUVIA_SMTP_USERNAME_FILE=/run/secrets/smtp_username
EXUVIA_SMTP_PASSWORD_FILE=/run/secrets/smtp_password
```

The admin page shows the relay without its login, and where the login comes
from. A message about these settings names the setting and the file, never
what is in them. Without
`EXUVIA_MAIL_FROM`, or with a URL exuvia can't use, nothing is sent and stderr
says why once. What is sent:

- **Failed runs**, to `failure_email` or `EXUVIA_FAILURE_EMAIL` (above).
- **What a node sends** with `exuvia.email` (see
  [Email: reports and alerts from a node](#email-reports-and-alerts-from-a-node)).
- **Shared with you**, on a hub: someone shares a project or adds you to a
  group, changes your role on it, or approves your access request. A person
  named by an email who has never signed in gets it at that address.
- **You own it now**: a project or group is handed to you.
- **Access requested**: to the project's owner, or to the hub's admins when
  it has none (their link goes to the project on the admin page). Asking
  again for the same role sends nothing new.

Nobody gets email about a change they made themselves, and a disabled user
gets none. Each message is one try off the request or run that caused it,
with a 10 s timeout; a failed delivery is printed to stderr and not retried.

#### Version and updates

The **?** button in the workbench's top bar shows
the running version and whether a newer release is out (`GET /api/about`).
A new release is never a toast or a banner: the button gets a small dot until
someone opens the menu, and the menu says how to update. On someone's own
install that is the command for how it was installed (`uv tool upgrade
exuvia`, `pipx upgrade exuvia`, `uvx exuvia@latest …`, ...). On a deployed
server it says that whoever runs the server updates it by deploying the new
image, since the person looking at the workbench usually can't. The image
sets `EXUVIA_DEPLOYED=1` to mark a deployed server; set it yourself on one
installed another way. The server asks PyPI at most every 6 hours, and only
while someone has the workbench open; `EXUVIA_UPDATE_CHECK=off` turns the
check off, for a server that should not reach the internet.

#### Auth

Set `EXUVIA_API_TOKEN` on a hosted control plane: API clients send
`Authorization: Bearer <token>`; browsers open `/?token=<token>` once and get
an HttpOnly cookie. On a hub that only a private network can reach, set
`EXUVIA_BROWSER_AUTH=open` so people never handle the token: every page load
hands the browser that cookie (`SameSite=Lax`, so other websites can't send
requests with it), while API calls without the cookie or the token still get
a 401, so agents and MCP clients keep using the token. It lets in anyone who
can load the page, so use it only behind a VPN or an internal-only address. Always set `EXUVIA_EXECUTOR_TOKEN` on a networked executor
— it runs arbitrary code by design. To know who each person is, let a
sign-in proxy name them ("Signed-in users from a proxy") or have exuvia
sign them in through an OIDC provider ("Sign-in with OIDC").

#### Signed-in users from a proxy

When something in front of exuvia
already signs people in (a company SSO gateway, oauth2-proxy, an ingress
with an auth step) and passes who they are in request headers, set
`EXUVIA_AUTH=headers`. exuvia reads the user name from
`X-Forwarded-User` and the email from `X-Forwarded-Email`; set
`EXUVIA_AUTH_USER_HEADER` and `EXUVIA_AUTH_EMAIL_HEADER` to read other
headers (say `Remote-User`). Either header is enough to be signed in. A
request without them gets a 401, the page and the API alike; `/healthz`
stays open. The signed-in person is named in the account menu (the profile
icon at the end of the top bar), on each
run they start (`started_by`; a cascade it sets off names them too, a
scheduled run names nobody) and on each code revision they save (`author`).
`GET /api/me` says who a request is from.

exuvia takes the headers as given, so nothing but the proxy may reach it:
anyone who can talk to exuvia directly can claim to be anyone. Set
`EXUVIA_AUTH_TRUSTED_PROXIES` to the proxy's addresses (IPs or CIDRs,
comma-separated) and exuvia ignores the headers on requests from anywhere
else. The proxy must also drop any of these headers a client sends itself.
`EXUVIA_API_TOKEN` still works alongside: agents and MCP clients that
cannot pass through the proxy send the token instead, and are recorded as
nobody. `EXUVIA_BROWSER_AUTH` has no effect in this mode.

#### Sign-in with OIDC

exuvia can sign people in itself, through an OpenID Connect provider
(Keycloak, Entra ID, Okta, Authentik, ...), with nothing but an ordinary
HTTPS ingress in front: no login proxy, and no proxy passing identity
headers. Set `EXUVIA_AUTH=oidc` and:

| Env | Default | |
|---|---|---|
| `EXUVIA_OIDC_ISSUER` | — | the provider's issuer URL, exactly as its discovery document gives it, a trailing slash included (Keycloak: `https://sso.example.com/realms/<realm>`; Auth0: `https://<tenant>.auth0.com/`); exuvia reads `<issuer>/.well-known/openid-configuration` |
| `EXUVIA_OIDC_CLIENT_ID` | — | the client exuvia is registered as |
| `EXUVIA_OIDC_CLIENT_SECRET` | — | a confidential client's secret (also `_FILE`); without it exuvia is a public client, which PKCE alone protects |
| `EXUVIA_PUBLIC_URL` | — | required: the address browsers open exuvia at. The provider sends them back to `<it>/auth/callback` |
| `EXUVIA_OIDC_SCOPES` | `openid profile email` | the scopes asked for |
| `EXUVIA_OIDC_USERNAME_CLAIM` | `preferred_username` | the claim that names a person in records and the account menu, such as `windows_username`; without it, `preferred_username`, then the verified email, then `sub` |
| `EXUVIA_OIDC_REQUIRE_VERIFIED_EMAIL` | `off` | `on` turns away a sign-in whose email the provider has not verified |
| `EXUVIA_OIDC_SESSION_HOURS` | `12` | how long a sign-in lasts, from when it happened |

A missing or malformed setting stops the server when it starts, naming
the setting. A browser that opens a page without a session is sent to
the provider (the authorization code flow with PKCE, `state` and
`nonce`) and back to the page it asked for; only a path on exuvia's own
host is ever a way back. exuvia checks the ID token itself: its signature
against the provider's published keys (RS256, PS256, ES256 and their
longer variants; never `none` or a shared-secret HS256), its issuer,
audience, `azp`, expiry and nonce. It reaches the provider through the
system trust store, so a company CA works, and fetches the keys again
when a token names a key it doesn't have, so the provider can rotate
them. A claim the ID token lacks (the username claim, the email) is read
from the provider's userinfo endpoint.

Anyone the provider lets in becomes a member on their first sign-in, so
decide who may sign in at the provider (in Keycloak, the client's or the
realm's access settings). An account is the provider's `iss` and `sub`,
so a renamed user keeps theirs. The email is kept only when the provider
says it is verified (`email_verified`); an unverified one is not stored
and nothing is mailed to it. `EXUVIA_ADMINS` matches the user name or a
verified email.

Each sign-in is a session in exuvia's database (the user list's, so any
replica answers it): the browser holds a random id in an HttpOnly,
`SameSite=Lax` cookie (`Secure`, and `__Host-` prefixed, when
`EXUVIA_PUBLIC_URL` is https), and exuvia keeps only its hash. It lasts
`EXUVIA_OIDC_SESSION_HOURS` whatever happens meanwhile; disabling a user
ends theirs at once. **Sign out**, in the account menu, ends the session
and the provider's own (its `end_session_endpoint`, with `id_token_hint`,
`client_id` and `post_logout_redirect_uri`), then shows
`/auth/signed-out`, which stays put, with a **Sign in again** button. A
page that loses its session asks the person to sign in again, as behind a
proxy. With several replicas, another replica can take up to a minute to
notice a sign-out, as with a disabled user.

API and MCP calls are never redirected: without valid credentials they
get a 401 (JSON). Everything that is not a browser's session keeps
working beside it: agent tokens (`exv_...`, "Agent tokens" below; MCP at
`<hub>/mcp`), `EXUVIA_API_TOKEN` (as a bearer token, or a browser's
`/?token=`), data API keys, share links and render passes. On a hub with
app addresses (`EXUVIA_APPS_DOMAIN`), an app's own host is signed in
through the hub: a browser there without a session gets a cookie of that
host's and goes to the hub, which signs it in if need be and hands it a
one-time code for that one host, which only the browser holding that
cookie can use; signing out of the hub signs the app's host out too.

**Keycloak.** In the realm, create a client:

- Client ID `exuvia`, OpenID Connect, **Standard flow** on (and direct
  access grants off). **Client authentication** on for a confidential
  client (copy the secret from its Credentials tab into
  `EXUVIA_OIDC_CLIENT_SECRET`), or off for a public one.
- **Valid redirect URIs**: `https://exuvia.example.com/auth/callback`.
  **Valid post logout redirect URIs**:
  `https://exuvia.example.com/auth/signed-out`. **Web origins**:
  `https://exuvia.example.com`. Under Advanced, **Proof Key for Code
  Exchange Code Challenge Method**: `S256`.
- For a username claim of your own, such as a `windows_username` user
  attribute: in **Realm settings → User profile** add the attribute (or
  allow unmanaged attributes), then in the client's dedicated scope
  (**Client scopes → exuvia-dedicated → Add mapper → By configuration →
  User Attribute**) map the user attribute `windows_username` to the
  token claim `windows_username`, with **Add to ID token** on, and set
  `EXUVIA_OIDC_USERNAME_CLAIM=windows_username`. Let only admins edit
  the attribute (in the user profile, its edit permission; or unmanaged
  attributes that only administrators can write): whoever can set the
  claim can take a link made for that value, or a name in
  `EXUVIA_ADMINS`. The same goes for `preferred_username`, so leave
  **Edit username** off in the realm.

Then `EXUVIA_OIDC_ISSUER=https://sso.example.com/realms/<realm>`,
`EXUVIA_OIDC_CLIENT_ID=exuvia` and
`EXUVIA_PUBLIC_URL=https://exuvia.example.com`.

**Moving from a sign-in proxy.** A new OIDC account never joins an
existing user by email: an admin links it beforehand. A link names a
user and the value a claim will have on their first OIDC sign-in; that
sign-in consumes it and becomes that user, with their projects, sharing,
runs, revisions and agent tokens. The first OIDC sign-in that matches no
link is a new user. Make the links while still on the proxy, then switch:

```bash
# Which users would be linked: each user who signed in through the proxy and
# never with OIDC, to the claim with the value the proxy's user header gave.
exuvia users link-oidc /srv/hub --claim windows_username --strip-domain
# The same, written.
exuvia users link-oidc /srv/hub --claim windows_username --strip-domain --apply
```

It is a dry run unless `--apply`, and lists who it leaves out and why
(already on OIDC, already linked, or two users who would get the same
value). `--from name` or `--from email` takes the user's name or email
instead of the header's value, and `--strip-domain` drops a `DOMAIN\`
prefix or an `@REALM` suffix; values match in any case. It reads the
hub's `.exuvia/hub.db`, or the shared `EXUVIA_DB` under
`EXUVIA_DB_SCOPE` (a project's folder for `exuvia serve`). An admin links
one person through the API: `POST /api/users/{id}/links` with
`{"claim": "preferred_username", "value": "jdoe"}`, `GET
/api/users/links` lists the links not used yet, and `DELETE
/api/users/{id}/links?claim=...&value=...` removes one. A sign-in that
links of two different users match is turned away until an admin removes
one. Link on a claim the provider controls, such as the user name, not
on an email it doesn't verify. Hub exports carry the links with the user
list.

#### Agent tokens

Signed-in people connect their own agents with a token of
their own, so nobody has to handle the shared `EXUVIA_API_TOKEN`. In the
account menu (the profile icon in the top bar) on a hub, **Connect an
agent** asks which agent it is for (Claude Code, Codex, Antigravity, any
other client's JSON, or a prompt for any agent), makes the token, named after
that agent unless you say otherwise, and lists the steps for it with the
token already in them. The last step says **Connected** once an agent has
reached the hub with the token. Agents connect to the hub's own MCP
endpoint, `<hub>/mcp`, so most need nothing installed. Where a step does run
exuvia's command line (`uvx exuvia@latest …`: Codex's credential store,
Antigravity's setup), the dialog has a step before it that installs
[uv](https://docs.astral.sh/uv/) on macOS, Linux or Windows; exuvia itself
is never installed by hand. The token (`exv_...`) is
sent as `Authorization: Bearer` (with `exuvia mcp --url`, through
`EXUVIA_API_TOKEN` in its environment), and signs the agent in as the person
who made it, whatever its address: runs and revisions name them, an admin's token is an admin and a
member's is a member, and disabling the person shuts out their tokens too.
It is shown once (exuvia keeps only a hash), and the same dialog lists each
person's tokens, with when each was last used, and revokes them. A request
made with a token cannot make or revoke tokens, so a leaked one cannot mint
more. Scripts use the routes behind it: `GET`/`POST /api/me/tokens` and
`DELETE /api/me/tokens/{id}`, signed in through the proxy. If the agents
reach exuvia through the sign-in proxy, the proxy has to pass their requests
through to exuvia untouched, since exuvia checks the token itself: at least
the MCP endpoints, `/mcp` and `/p/<project>/mcp` (oauth2-proxy:
`--skip-auth-route='^/mcp/?$' --skip-auth-route='^/p/[^/]+/mcp/?$'`; or an
ingress rule that routes those paths around the auth step), and for scripts
and `exuvia mcp --url`, requests that carry an `Authorization: Bearer`
header. That is safe: exuvia turns away a request to those paths without a
valid token (401), whatever the proxy did. Behind such a proxy, a client
that the proxy stops gets the proxy's answer (a redirect to sign in, or its
own 401), not exuvia's. A hub that nobody signs in to keeps the
**Connect agent** button in its top bar, for the shared token. Hub exports carry the tokens' hashes with the user
list, so tokens keep working after an import.

#### Users and admins

Everyone who signs in is recorded in a user list on
their first request, with no approval step: the sign-in proxy already
decides who gets in. Each user has a stable id, the name and email their
latest sign-in gave, a role (`admin` or `member`), whether they are
disabled, and when they were first and last seen. Runs and revisions link to
that id as well as the name (`started_by_user`, `author_user`), so a renamed
person keeps their history. A user can have several *identities*, one per
way of signing in (the headers, OIDC); a new header identity whose email
an existing user already has joins that user, so adding a sign-in method
later does not split anyone in two. A new OIDC identity joins a user only
through a link an admin made (see "Sign-in with OIDC"), never by email, so
two users can share an email.

`EXUVIA_ADMINS` (user names or emails, comma-separated) names the first
admins. They are admins whenever they sign in, and nobody can demote or
disable them through exuvia, so the hub always has a way back in. On a
hub, an admin finds **Users** on the admin page (`/admin`: **Admin** in
the hub's left nav, or in the account menu), which is also where they reach
projects that aren't theirs (see "What an admin sees" under
[Sharing projects](#sharing-projects)); on
`exuvia serve` it is **Users…** in the account menu. There, everyone who has signed in is listed, and an admin
can make others admins or members and disable or re-enable them. A
disabled user gets a 403 even though the proxy or the OIDC provider lets
them through (and their OIDC sessions end), which locks them out of exuvia
without touching the company sign-in. Nobody can
demote or disable themselves. A caller with the API token counts as an
admin for the user routes (`GET /api/users`, `PATCH /api/users/{id}`), so a
script can manage users too.

The list belongs to the server, not to a project: a hub keeps one list for
all its projects, in `.exuvia/hub.db` under the hub's directory (hub exports
carry it, and an import restores it with roles and disabled users), or in
the shared `EXUVIA_DB` under `EXUVIA_DB_SCOPE` when one is set. `exuvia
serve` keeps it in the project's database. Each server remembers a sign-in
for a minute, so with several replicas on one database a disabled user can
take up to a minute to be turned away by the others. Without `EXUVIA_AUTH`,
there is no user list.

#### Hosting exuvia in another app

An app can give its own users exuvia:
one hub per person (or per team) behind the app's sign-in, on an address of
the app's, with the app's proxy setting `X-Forwarded-User` /
`X-Forwarded-Email` (`EXUVIA_AUTH=headers`). The hub's own UI is then the
app's workflow UI, and these settings let the host decide what exuvia
otherwise decides itself (`exuvia/hosting.py`):

- `EXUVIA_SHARING=off`: no sharing, though people sign in. Every project is
  everyone's who gets in, as on a hub nobody signs in to, and the Share
  button, share links and access requests are gone. For a hub that holds one
  person's projects, with nobody to share with.
- `EXUVIA_TOKENS=off`: nobody makes credentials of their own: no agent
  tokens (**Connect an agent** leaves the account menu) and no data API keys,
  and the ones made before stop working. For a host whose proxy lets no
  request through without its sign-in, so a token would never reach exuvia.
  The host can still offer MCP of its own in front of the hub.
- `EXUVIA_HOME_URL` and `EXUVIA_HOME_LABEL` (default: the URL's host name):
  a link back to the app at the start of the top bar's right-hand side, on
  every page.
- `EXUVIA_ACTIONS`: links the app adds to each project's top bar, beside
  Share, as JSON: `[{"label": "Post to the feed", "url":
  "https://app.example.com/w/{project}/post?params={params}", "description":
  "Post this run"}]` (at most 4; `description` is the tooltip). `{project}`
  is the project's id and `{params}` the run parameters in view that differ
  from their defaults, as a JSON object, each URL-encoded. The link opens the
  app's page in place of the workbench; exuvia sends the app nothing itself.
- `EXUVIA_LOCKED_PROJECTS`: projects whose code is managed outside the hub,
  as JSON from project id to where the code comes from: `{"etl": "git:
  acme/pipelines, folder etl"}`, or `{"etl": {"source": "...", "run_confirm":
  "Runs here write the production warehouse."}}` (`exuvia/locks.py`). For a
  project a deploy keeps in line with a repository by applying it as a
  template (`PUT /api/projects/{id}/template`), where an edit on the hub would
  be overwritten. The hub then refuses every change to its code and settings
  (nodes, helpers, documents, views, parameters, stages, schedules, packages,
  variables, node state, tags, restores, rename, delete, its group), for
  everyone, owners, admins and the operator's token included, over HTTP, the
  agent's tools and MCP, with a 403 that says where the code comes from. Its
  workbench says the same in place of the editing controls, and its agent is
  offered only the tools that read and run. Reading, runs, backfills,
  publishing, queries and views work as before; with `run_confirm` the
  workbench asks, with that text, before every run it starts. Only the
  template route changes the code.
- `EXUVIA_PROJECT_IDS=generated`: the server picks each new project's id
  (its name in lower case with dashes, then a random part), so New project
  and Make a copy ask for a name only. `POST /api/projects` and `POST
  /api/projects/{project}/fork` take no `id` then, on any hub; a proxy that
  keeps ids of its own fills one in, and the dialogs open whatever id the
  answer names.

`GET /api/me` carries the link, the actions and how ids are picked
(`host`), which is how the UI knows; the admin page lists all five under
**Hosting app**. A value that is not what it should be stops the server as it
starts, with the reason.

A tab nobody is using lets go of the server, so a host that stops a person's
hub when it is idle can: once a tab has been hidden for a minute, or has had
no input for ten, its project page and app pages close their event stream and
stop refreshing (`ui/src/awake.ts`). Clicking, typing or scrolling in a
view counts as input. Any input, or the tab coming back into view,
reconnects and catches up. This is on for every hub.

### Admin-configured integrations (OAuth 2.0)

Hub admins can configure OAuth 2.0 providers under **Admin → Integrations**
(`/api/admin/integrations`, `exuvia/integrations.py`) so project editors can
connect an account directly from **Data → Connections & OAuth** (alongside
Public data catalogs) and let project nodes fetch data on their behalf:

- **OAuth 2.0 (`mode: "oauth"`):** Configure Authorize URL, Token URL, Client
  ID, optional Client Secret (encrypted with the hub keyring), Scopes, PKCE
  (S256), and an optional Account info URL. Clicking **Connect** opens the
  provider's login page in a popup; Exuvia exchanges the authorization code
  server-side at `/api/integrations/{id}/callback`, stores the access and
  refresh tokens encrypted per project, and transparently refreshes expiring
  tokens before node runs. Pending OAuth states are stored in the hub database
  so multi-replica hubs handle callbacks cleanly. For non-OAuth or custom
  provider logins, keep credentials in a host gateway linked via
  `EXUVIA_ACTIONS` and verify runs with hub-signed run identity assertions
  below.
- **Installable integration plugins (manifests & RFC 7591):** Hub admins can
  install reusable integration plugins from **Admin → Integrations → Install
  plugin** (`GET /api/admin/integrations/plugins`,
  `POST /api/admin/integrations/preview`, `POST /api/admin/integrations/install`)
  or share any configured integration with **Copy manifest**
  (`GET /api/admin/integrations/{id}/manifest`, which strips `client_id` and
  `client_secret`). A manifest is a secret-free JSON object with
  `schema_version: 1`, `id`, `name`, `env_var`, and `config` (including optional
  non-secret companion variables in `config.env`, `config.spec` /
  `config.spec_url`, `config.setup_notes`, `config.packages`, and an optional
  RFC 7591 `config.registration_url`). When `config.registration_url` is set and
  no `client_id` is supplied, Exuvia automatically registers an OAuth client for
  the hub's callback URL on install. Exuvia bundles read-only **Moomoo**
  (`exuvia/plugins/moomoo.json`, OAuth 2.1 + PKCE with automatic RFC 7591
  registration, `MOOMOO_ACCESS_TOKEN` + `MOOMOO_API`) and **Google BigQuery**
  (`exuvia/plugins/bigquery.json`, OAuth 2.0 + PKCE, `BIGQUERY_ACCESS_TOKEN`,
  paired with `bigquery_public` in **Data → Connections & OAuth**) plugins,
  and discovers third-party Python packages exposing `exuvia.integrations`
  (manifests), `exuvia.catalogs` (data catalog manifests), or
  `exuvia.connectors` (SQL `-- attach:` connectors) entry points.
- **Host-provided integrations (`EXUVIA_INTEGRATIONS`):** A host app running
  Exuvia hubs for its users can also declare OAuth 2.0 integrations in the
  `EXUVIA_INTEGRATIONS` environment variable as a JSON array of
  `{"id", "name", "env_var", "config", "description"?, "client_secret"?}`
  objects (with optional `${EXUVIA_*}` expansion in `client_secret`, optional
  `config.env` non-secret companion variables exposed alongside the token when
  connected, optional `config.refresh_skew` in seconds, and optional
  `config.spec` inline OpenAPI / JSON descriptor or `config.spec_url` fetched on
  demand by the read-only `describe_integration` agent/MCP tool (`project`
  optional on a hub) and `GET /api/integrations/{id}/spec` or
  `GET /api/projects/{project}/integrations/{id}/spec`). Host-provided
  integrations appear in every project's **Data → Connections & OAuth** panel
  (marked read-only in Admin) so project editors connect their own accounts per
  project without manual Admin setup per hub.
- **Encrypted per-project secrets and expiry handling.** Stored tokens are
  sealed with the hub keyring, exposed to the project's nodes and schedules as
  `os.environ[<env_var>]`, automatically redacted as `***` in logs and errors,
  excluded from project exports and forks, and removed when disconnected or
  when the project is deleted. Before manual and scheduled runs, Exuvia
  attempts to refresh expiring OAuth connections and records any refresh error
  in the connection status. If a credential is expired and cannot be renewed,
  its variable is withheld from the run environment while keeping its name
  reserved so lower-priority group or hub variables cannot silently substitute
  another account; unrelated nodes continue to run and editors see a
  **Reconnect** action in **Data → Connections & OAuth**.

### Connecting external services: delegated schedules and run identity

When a node needs to call a private external API on a user's behalf (an OAuth
provider, an internal gateway, a brokerage), storing a personal API token in a
project secret would expose it to every editor of the project. Instead, a host
can keep provider credentials in its own gateway (linked from Exuvia's top bar
with `EXUVIA_ACTIONS`, where the user finishes OAuth or any custom web sign-in
flow) and verify each running node attempt with short-lived hub-signed
assertions (`exuvia/run_identity.py`, `exuvia/delegation.py`):

- **Enable run identity (opt-in).** Set `EXUVIA_RUN_IDENTITY_AUDIENCES` to a
  comma-separated list of service audiences (for example
  `https://gateway.example.com`). Optional: `EXUVIA_RUN_IDENTITY_ISSUER`
  (defaults to `EXUVIA_PUBLIC_URL` or `exuvia`), `EXUVIA_RUN_IDENTITY_TTL`
  (seconds, default `300`, 1–3600), and `EXUVIA_RUN_IDENTITY_KEY` /
  `EXUVIA_RUN_IDENTITY_KEY_FILE` (one or more ECDSA P-256 PEM private keys;
  when unset, a mode-0600 keypair is created once in `.exuvia/run-identity.pem`).
- **Node API and stable project instance IDs.** Inside a Python node, call
  `token = exuvia.identity_token("https://gateway.example.com")` and send it to
  the gateway (`Authorization: Bearer <token>`). The hub mints a fresh ES256
  JWT per attempt carrying trusted hub state (`sub`, `user`, `project`,
  `project_instance`, `node`, `run_id`, `attempt`, `trigger`, `delegated`,
  `authorized_by_user`, `iss`, `aud`, `iat`, `nbf`, `exp`, `jti`). Each project
  instance has an opaque, hub-managed `project_instance` ID stored in the hub
  database (outside editable files and archives) and exposed in authenticated
  project metadata (`GET /p/{project}/api/project`, `/api/projects`,
  `/p/{project}/api/access`, never to share-link-only callers). It stays stable
  across restarts, evictions, display-name changes and replicas, while newly
  created, forked, imported, or deleted-and-recreated projects always receive a
  fresh ID. **Backup restores:** restoring a hub export (`POST /api/hub/import`
  or `Hub.restore`) assigns a fresh `project_instance` to each restored project,
  so external services keyed by `(iss, sub, project_instance)` will treat
  restored projects as new instances and require users to re-confirm or
  re-link their external grants.
- **Verifying proofs (offline JWKS or live attempt check).** External services
  verify tokens offline using the hub's public JWKS (`GET /.well-known/jwks.json`
  or `GET /api/identity/jwks`, or `exuvia.run_identity.verify_token`), or online
  via `POST /api/identity/verify` (`{"token", "audience"}`). Passing
  `"check_active": true` performs a fail-closed live hub check backed by the
  shared hub database (`EXUVIA_DB`) so multi-replica hubs verify attempts even
  on a replica that has not loaded the project in memory. It confirms the same
  run attempt is currently running, has not completed, been cancelled, or been
  superseded by a retry, and that the subject still has edit access (and, for
  schedules, that the original approval and covered code/dependencies/env remain
  active — revoking and re-granting approval does not revive an earlier
  attempt). Reject expired, altered, inactive, or wrong-audience tokens, and
  derive the user and project strictly from verified claims.
- **User-confirmed project identity handoff (`EXUVIA_ACTIONS`, hub mode).**
  Alongside ordinary link actions, a hub admin can register a handoff action in
  `EXUVIA_ACTIONS` with a `handoff` object (`{"callback", "audience",
  "action"?, "origin"?, "ttl"?}` where `callback` shares the action URL's fixed
  origin). Handoff is available in hub mode (`exuvia hub`) only. Clicking the
  action opens a confirmation dialog showing the destination, signed-in user,
  project (`project` and `project_instance`), and requested action. Only after
  explicit confirmation (`POST /api/projects/{project}/actions/handoff` with
  `confirmed: true`) does Exuvia mint a short-lived, single-use handoff code
  bound to the audience, fixed destination origin/callback, browser transaction
  nonce (`tx`), stable hub `sub`, and `project_instance`. The external service
  redeems it server-to-server at `POST /api/identity/handoff/redeem`, which
  atomically consumes the code and rechecks live user status, project instance,
  and edit access, returning `(iss, aud, sub, user, project, project_instance,
  action, tx)` so grants correlate with signed run identities while keeping hub
  session cookies and provider tokens strictly isolated per origin.
- **Delegated schedules and output visibility policy.** Ordinary cron schedules
  run with no signed-in caller. In **Settings → Schedule** (or
  `POST /api/nodes/{name}/schedule/authorization`), a signed-in editor can
  explicitly authorize one scheduled node to run with their identity. Exuvia
  shows who authorized it, which code, dependency, and environment settings are
  covered, and who can see saved outputs (including hub admin access, warning
  whenever shared). Set `EXUVIA_DELEGATED_OUTPUT_POLICY=private` (default
  `off`) to enforce a strict project-sharing boundary for delegated schedules:
  Exuvia refuses schedule authorization when the project is shared or sharing
  is disabled, rechecks visibility before executing and before saving/publishing
  a result (pausing with `policy_violation` and discarding unpublished
  in-flight output if access broadens), and **blocks wider sharing** (direct
  members, general access, ownership transfer, access request approvals, share
  links, moving to a shared group, or adding members/changing owner on a group
  holding the project) while a delegated run is active or while restricted
  delegated results or derived downstream state/posts exist — even after the
  schedule is revoked. To share the project later, revoke any active delegated
  schedules and clear the restricted results and derived state via **Settings →
  Schedule** (or `POST /api/delegation/clear-outputs`).
- **Executor isolation requirements.** Run-identity signing keys never leave
  the hub control plane and are never sent to executors. However, each attempt
  receives a short-lived assertion for the running user:
  - With the default local executor (`LocalExecutor`), node code runs as the
    hub's OS user (see [Execution model](#execution-model)); do not run
    untrusted multi-tenant code on a shared local executor if another user's
    concurrent process could inspect `/proc`, shared temp directories, or the
    hub's `.exuvia/run-identity.pem`.
  - For untrusted or multi-user hubs, run nodes on an isolated remote executor
    (`EXUVIA_EXECUTOR_URL`, with `EXUVIA_EXECUTOR_TOKEN` over TLS) in separate
    containers/sandboxes with no filesystem access to the hub's `.exuvia/`
    directory and no shared process namespace between concurrent runs.
  - Desktop runners (`runs_on`) never receive hub run-identity assertions.
  - See `examples/run_identity/` for a complete two-user example with a mock
    external gateway, live attempt verification, project-instance-scoped grants,
    and confirmed identity handoff.

#### Secrets from files

Each setting that holds a secret can come from a file
instead: set `<NAME>_FILE` to its path, such as
`EXUVIA_API_TOKEN_FILE=/run/secrets/exuvia_api_token` for a Docker or Swarm
secret, or a file in a Kubernetes secret volume. Surrounding whitespace is
dropped. This works for `EXUVIA_API_TOKEN`, `EXUVIA_EXECUTOR_TOKEN`,
`EXUVIA_DB`, `EXUVIA_FAILURE_WEBHOOK`, `EXUVIA_SMTP_URL`, `EXUVIA_SMTP_USERNAME`, `EXUVIA_SMTP_PASSWORD`, `EXUVIA_SECRETS_KEY`, `EXUVIA_OIDC_CLIENT_SECRET`, `EXUVIA_RUN_IDENTITY_KEY`, `ANTHROPIC_API_KEY`,
`ANTHROPIC_AUTH_TOKEN`, `OPENROUTER_API_KEY`, `PORTKEY_API_KEY`, `OPENAI_API_KEY`, the
`AWS_*` keys, and the package index credentials `UV_INDEX_<NAME>_USERNAME`
and `UV_INDEX_<NAME>_PASSWORD` (see "Packages"). Setting both forms to different values, or naming a missing or
empty file, stops exuvia with an error.

### Settings

| Env | Default | |
|---|---|---|
| `EXUVIA_EXECUTOR_URL` / `EXUVIA_EXECUTOR_TOKEN` | local pool | remote executor + its token |
| `EXUVIA_SCHEDULER` | `internal` | `external` = only `POST /api/schedule/tick` advances schedules |
| `EXUVIA_API_TOKEN` | off | shared-secret auth for the control plane API |
| `EXUVIA_AUTH` | `token` | `headers` = a sign-in proxy in front says who each request is from (see "Signed-in users from a proxy" above); `oidc` = exuvia signs people in through an OIDC provider (see "Sign-in with OIDC" above, with its `EXUVIA_OIDC_*` settings) |
| `EXUVIA_AUTH_USER_HEADER` / `EXUVIA_AUTH_EMAIL_HEADER` | `X-Forwarded-User` / `X-Forwarded-Email` | the headers that carry the user name and email with `EXUVIA_AUTH=headers` |
| `EXUVIA_AUTH_TRUSTED_PROXIES` | any peer | IPs or CIDRs (comma-separated) whose identity headers are trusted; others are ignored |
| `EXUVIA_ADMINS` | — | user names or emails (comma-separated) who are always admins of the user list, or `*` to make every signed-in user an admin on a single-tenant hub (see "Users and admins" above) |
| `EXUVIA_DEFAULT_ACCESS` | `view` | on a hub: what everyone signed in gets on a new project unless its creator picks otherwise (`private`, `view` or `edit`). Unset, a project nobody owns, or with no settings of its own, gets `edit`; set, it applies to those too (see "Sharing projects" under [Hub](#hub-many-projects-from-one-process)) |
| `EXUVIA_SHARING` | `on` | `off` = no sharing on a hub where people sign in: every project is everyone's (see "Hosting exuvia in another app" above) |
| `EXUVIA_TOKENS` | `on` | `off` = nobody makes agent tokens or data API keys, and those made before stop working |
| `EXUVIA_HOME_URL` / `EXUVIA_HOME_LABEL` | — | a link back to the app hosting exuvia, in every page's top bar |
| `EXUVIA_ACCOUNT_LINKS` | — | JSON list of host-supplied links appended to the top-right user profile menu (`label`, `url`, optional `description`) |
| `EXUVIA_ACTIONS` | — | JSON list of the hosting app's links on each project (`label`, `url` with `{project}` and `{params}`, `description`, optional `handoff` for user-confirmed project identity handoffs in hub mode) |
| `EXUVIA_INTEGRATIONS` | — | JSON list of host-provided OAuth 2.0 integrations (`id`, `name`, `env_var`, `config`, optional `description`, `client_secret` with `${EXUVIA_*}` expansion) available in every project's **Data → Connections & OAuth** |
| `EXUVIA_PLUGINS` | — | JSON list of host-supplied installable integration plugin manifests (`schema_version: 1`) shown in **Admin → Integrations → Install plugin** (overrides bundled or entry-point plugins with the same `id`, e.g. to route endpoints through a host egress gateway) |
| `EXUVIA_CATALOGS` | — | JSON list of host-wide data catalog plugin manifests (`schema_version: 1`, up to 50) shown in every project's **Data → Public data** or **Data → Connections & OAuth** (overrides bundled and `exuvia.catalogs` entry-point catalogs with the same `id`; see [Data sources](#data-sources-public-catalogs-oauth-and-live-views)) |
| `EXUVIA_RUN_IDENTITY_AUDIENCES` | off | comma-separated audiences for opt-in ES256-signed per-attempt run identity assertions (`exuvia.identity_token(audience)`); see "Connecting external services" above |
| `EXUVIA_RUN_IDENTITY_ISSUER` / `EXUVIA_RUN_IDENTITY_TTL` | `EXUVIA_PUBLIC_URL` or `exuvia` / `300` | JWT `iss` claim and lifetime in seconds (1–3600) for run identity assertions |
| `EXUVIA_RUN_IDENTITY_KEY` / `EXUVIA_RUN_IDENTITY_KEY_FILE` | `.exuvia/run-identity.pem` | ECDSA P-256 PEM private key(s) used to sign run identity assertions (first signs, all public keys published in `/.well-known/jwks.json`) |
| `EXUVIA_DELEGATED_OUTPUT_POLICY` | `off` | `private` = require private projects for delegated schedules and block wider sharing until restricted delegated results and derived state are cleared |
| `EXUVIA_LOCKED_PROJECTS` | — | JSON of project id to where its code comes from (or `{source, run_confirm}`): those projects' code and settings can't be changed on the hub, only run (see "Hosting exuvia in another app" above) |
| `EXUVIA_IMPORT_MAX_MB` / `EXUVIA_IMPORT_FULL_MAX_MB` | 100 / 4096 | the largest code export and full export a hub makes a project from (see "To another hub: export and import") |
| `EXUVIA_IMPORT_PRIVATE` | off | `1`: `from_export` may name a private address on a hub that needs a sign-in |
| `EXUVIA_PROJECT_IDS` | `chosen` | `generated` = the server picks new projects' ids; the dialogs ask for a name only |
| `EXUVIA_BROWSER_AUTH` | `token` | `open` = every page load gives the browser the auth cookie, so people never enter the token (private networks only; see "Auth" above) |
| `EXUVIA_CORS_ORIGINS` | — | origins (comma-separated, e.g. `https://app.example.com`) whose browser pages may call the API, for an app on another origin (see "Embedding / using it inside another app") |
| `EXUVIA_TEMPLATES_DIR` | — | on a hub: the folder of project templates, as `--templates` (see [Hub](#hub-many-projects-from-one-process)) |
| `EXUVIA_DEPLOYED` | off | `1` = a deployed server (the image sets it): the **?** menu says the server is updated by deploying a new image rather than giving an install command (see "Version and updates" above) |
| `EXUVIA_UPDATE_CHECK` | `on` | `off` = never ask PyPI whether a newer release is out |
| `<NAME>_FILE` | — | read a secret setting from a file, e.g. `EXUVIA_API_TOKEN_FILE=/run/secrets/exuvia_api_token` (see "Secrets from files" above) |
| `EXUVIA_SECRETS_KEY` | a key per project | the key (or `new,old` keys) that encrypts the projects' secrets; make one with `exuvia secrets-key` (see "Environment variables and secrets") |
| `EXUVIA_FAILURE_WEBHOOK` | off | URL that failed runs are POSTed to, for projects without their own `failure_webhook` |
| `EXUVIA_FAILURE_EMAIL` | off | addresses (comma-separated) that failed runs are emailed to, for projects without their own `failure_email`; needs `EXUVIA_SMTP_URL` |
| `EXUVIA_FAILURE_TRIGGERS` | `schedule,cascade` | which failed runs the env webhook and env email report (`all`, or any of `schedule`, `cascade`, `manual`, `backfill`, `live`, `cli`) |
| `EXUVIA_SMTP_URL` | off | the SMTP relay exuvia sends email through: `smtp://host[:port]`, `smtp+starttls://…` or `smtps://…`, with `user:password@` to log in (see "Email" above) |
| `EXUVIA_SMTP_USERNAME`, `EXUVIA_SMTP_PASSWORD` | — | the relay's login, as an alternative to putting it in `EXUVIA_SMTP_URL`; used as they are (no percent-encoding), each also as `_FILE` |
| `EXUVIA_MAIL_FROM` | — | the sender of exuvia's email (e.g. `exuvia <exuvia@example.com>`); needed with `EXUVIA_SMTP_URL` |
| `EXUVIA_MAIL_DOMAINS` | any | the domains (comma-separated) that nodes may email with `exuvia.email`, and a project's `failure_email` may name; other addresses are left out |
| `EXUVIA_RENDER_URL` | off | the headless Chrome that draws email pictures of views and charts and the agent's `screenshot_view`: `http://` for its DevTools port (`https://` through a TLS proxy), `ws://` or `wss://` for a CDP endpoint (see "Pictures of views: a headless browser" under [Email](#email-reports-and-alerts-from-a-node)) |
| `EXUVIA_RENDER_SOURCE_URL` | `EXUVIA_PUBLIC_URL` | where that browser finds this server, e.g. `http://hub:7420` beside it in compose |
| `EXUVIA_PUBLIC_URL` | — | where this server is reachable (e.g. `https://exuvia.example.com`), for links in failure webhooks and emails and in what the `/mcp` endpoints tell agents; on a hub with `EXUVIA_APPS_DOMAIN`, where its apps link back to the workbench |
| `EXUVIA_APPS_DOMAIN` | off | on a hub: the domain whose subdomains open views as apps (`apps.example.com` gives `https://<name>.apps.example.com/`); needs `EXUVIA_PUBLIC_URL` (see "Apps at addresses of their own" under [Hub](#hub-many-projects-from-one-process)) |
| `EXUVIA_MAX_PARALLEL` | 4 | concurrent node runs (control plane and executor) |
| `EXUVIA_HUB_WARM_RUNNERS` | `EXUVIA_MAX_PARALLEL` | on a hub: runners kept warm for all its projects together (about 55 MB each; see "Architecture: control plane + executors") |
| `EXUVIA_SOURCE_WARM_READERS` | 2 | on a hub with database connections: pre-warmed, single-use SQL source reader processes kept ready (`0` disables) |
| `EXUVIA_SOURCE_REUSE_SESSIONS` | off | set `1` to opt into per-project, credential-keyed PostgreSQL session reuse across source runs (resets with `ROLLBACK` and `DISCARD ALL`, discards on any error, timeout, cancel, revocation or rotation; see [Project grants for secrets and databases](#project-grants-for-secrets-and-databases)) |
| `EXUVIA_RUN_TIMEOUT` | 1800 | seconds before a node run is killed |
| `EXUVIA_DUCKDB_MEMORY_LIMIT` | DuckDB default | per-connection DuckDB `memory_limit` (e.g. `2GB`) for node runs, `key=`/`partition_by` commits, and hub queries; runs and commits spill to a temporary directory past this |
| `EXUVIA_MAX_LOG_KB` | 1024 | log kept per run attempt: the first ¾ as it streams, the last ¼ when the attempt ends, the middle dropped (`0` = no cap); exuvia's own lines are kept whole |
| `EXUVIA_RUNNER_WAIT` | 3600 | seconds a run of a `runs_on` node waits for a runner to take it before it fails (see "Runners") |
| `EXUVIA_RUNNER_SILENCE` | 120 | seconds without a heartbeat after which a run a runner took fails |
| `EXUVIA_BUNDLE_MAX_MB` | 50 | max project size shipped to a remote executor |
| `EXUVIA_PUSH_MAX_MB` | 1024 | the largest upload a push node takes (see [Push nodes](#push-nodes-data-from-someones-desktop)) |
| `EXUVIA_AGENT_PACKAGES` | `ask` | what the agent may do with packages: `ask` (requests wait for a person to approve them), `install`, or `off` (see "Packages") |
| `EXUVIA_PACKAGES_CONCURRENCY` | 2 | package installs that run at once (a hub starting with many projects to install) |
| `EXUVIA_PACKAGES_TIMEOUT` | 900 | seconds before a package install is stopped |
| `EXUVIA_NPM_CDN` | `https://esm.sh` | where the npm packages views import are fetched from: an esm.sh, such as one you host (see "npm packages for views") |
| `UV_INDEX`, `UV_INDEX_<NAME>_USERNAME` / `_PASSWORD` | PyPI only | a package index for every project, and its credentials (see "Packages") |
| `HTTPS_PROXY` / `NO_PROXY` | direct | the proxy that package installs, exuvia's other outbound HTTPS and nodes' own requests go through, and the hosts reached without it (see "Package installs on an isolated network" and "Nodes that can't reach their data" above) |
| `EXUVIA_EXECUTOR_DIR` | temp | executor scratch space |
| `EXUVIA_CHUNK_TTL_DAYS` | 7 | days an executor keeps a partitioned input's file that no run has used |
| `EXUVIA_DESTINATIONS` | — | JSON object of the destinations nodes may `publish` to, by name, for every project on the server; `${NAME}` in it reads the server's `EXUVIA_*` variables (see [Publishing](#publishing-a-nodes-output-in-a-lake-or-warehouse)) |
| `EXUVIA_COMPACT_AFTER` | 30 | files a partitioned output may have beyond one per year before each year's files are merged into one (see "Storage") |
| `EXUVIA_PROVIDER` | auto | `anthropic`, `openrouter`, `portkey`, or `openai` (any OpenAI-compatible server) |
| `EXUVIA_MODEL` | per provider | agent model (see below) |
| `EXUVIA_EFFORT` | `medium` | Claude effort level |
| `EXUVIA_BASE_URL` | OpenRouter | base URL for the `openai` provider (Ollama, vLLM, LiteLLM, …) |
| `EXUVIA_NODE_LLM_BASE_URL` | off | an OpenAI-compatible base URL that nodes' `llm.complete` and `llm.run_tools` call without a key, when a node has no key of its own: a gateway that adds the key itself. Passed to node processes as it is (see "A model from a node") |
| `EXUVIA_NODE_LLM_MODEL` | — | the model a node's call gets on `EXUVIA_NODE_LLM_BASE_URL` when it names none with `model=` |
| `PORTKEY_BASE_URL` | `https://api.portkey.ai/v1` | a self-hosted Portkey gateway, for the `portkey` provider |
| `PORTKEY_CONFIG` / `PORTKEY_PROVIDER` / `PORTKEY_VIRTUAL_KEY` | — | sent as `x-portkey-config`, `x-portkey-provider` and `x-portkey-virtual-key` (see "The agent") |
| `PORTKEY_USER_ID` | `uid` | which id of the person signed in each Portkey call carries as `_user` in `x-portkey-metadata`: `uid` (their id in the user list), `email` or `name` (see "The agent") |
| `PORTKEY_SERVICE_USER` | — | the `_user` of Portkey calls made with nobody signed in (a local server, the API token); unset, they carry no user |
| `PORTKEY_METADATA` | — | JSON object of string tags every Portkey call carries, such as `{"app": "exuvia", "environment": "prod"}` |
| `EXUVIA_AGENT_MCP` | `on` | `off`: the agent uses no outside MCP servers, and `/api/me/mcp` answers 404 (see "The agent") |
| `EXUVIA_AGENT_MCP_PRIVATE` | off | `1`: the agent's MCP servers may be on private addresses on a server that needs a sign-in or a token |
| `EXUVIA_DATA_KEY_CONCURRENCY` | 4 | data API queries and node reads one key may have running at once; more answer 429 (`0`: no limit) |
| `EXUVIA_DATA_WORKERS` | 2 × cores, at least 16 | threads the data API's queries and reads run on, apart from the rest of the hub's |
| `EXUVIA_DATA_QUERY_TIMEOUT` | 60 | seconds a data API query may run before it is stopped (as Arrow: until its first rows; `0`: no limit) |
| `EXUVIA_DATA_RESULT_CACHE_MB` | 64 | MiB of JSON query answers the hub keeps in memory, the least recently used dropped first (`0`: none). An answer is kept while nothing it read has changed, for at most 5 seconds, and only if it took 10 ms or more and is at most 2 MiB |
| `EXUVIA_DATA_CACHE_SECONDS` | 0 | seconds a browser or proxy may use a data API answer without asking the hub again (`Cache-Control: public, max-age=N, stale-while-revalidate=N`: an answer is then at most about 2 × N seconds old). `0`: `no-cache`, every use is checked with the answer's ETag first |
| `EXUVIA_DB` | per-project SQLite | where run history, schedules, sessions and code revisions live: `sqlite:///<path>` or `postgresql://…` |
| `EXUVIA_DB_SCOPE` | — | prefix for project scopes in a shared `EXUVIA_DB` (e.g. a user id) |
| `EXUVIA_ARTIFACT_STORE` | local disk | `s3://bucket/prefix`: keep node outputs in an S3-compatible bucket, keyed `<prefix>/<project>/<node>/<sha>.<ext>` |
| `EXUVIA_S3_ENDPOINT` | AWS | e.g. `https://<account>.r2.cloudflarestorage.com`, `https://storage.googleapis.com`, or a MinIO URL |
| `EXUVIA_S3_REGION` | `AWS_REGION`, then botocore's region (`AWS_DEFAULT_REGION`, the profile's), then `us-east-1` | signing region (`auto` for R2 and GCS) |
| `EXUVIA_S3_ADDRESSING` | `path` | `virtual` puts the bucket in the host name |
| `EXUVIA_S3_SIGNING` | `hub` | `proxy`: `EXUVIA_S3_ENDPOINT` is a signing proxy that holds the bucket's credentials, and the hub sends its requests unsigned (see [Storage](#storage-every-output-kept-as-parquet)) |
| `EXUVIA_STORAGE_SHOW_URIS` | `project` | who sees copyable S3 prefixes and object URIs on a project's Storage page: `project` (signed-in project members, never share links), `admin` (hub admins/operator only), or `off` |
| `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` / `AWS_SESSION_TOKEN`, `AWS_PROFILE`, web identity, the container endpoint, instance metadata | — | bucket credentials, found by botocore's standard chain and refreshed while the hub runs (see [Storage](#storage-every-output-kept-as-parquet)); requests are SigV4-signed |

### Outputs in an existing bucket

`EXUVIA_ARTIFACT_STORE` does not need a bucket of its own. exuvia only reads
and writes objects under the prefix in the URL, with GetObject, HeadObject,
PutObject, DeleteObject and ListObjectsV2. It never reads or changes bucket
settings (lifecycle rules, policies, CORS, versioning). Its only bulk delete
runs when a project is deleted, and it removes `<prefix>/<project>/`. Two rules
keep it away from everything else in the bucket:

- **Always give a prefix**, e.g. `s3://shared-bucket/exuvia`. With a bare
  `s3://shared-bucket`, project folders sit at the bucket root, and deleting
  a project named `logs` deletes whatever else is under `logs/`.
- **One prefix per deployment**, e.g. `s3://shared-bucket/exuvia-prod` and
  `s3://shared-bucket/exuvia-staging`. Object keys use the project id and not
  `EXUVIA_DB_SCOPE`, so two hubs on the same prefix that both have a project
  `demo` overwrite each other's outputs, and deleting `demo` on one deletes
  the other's outputs too.

Credentials can then be limited to the prefix: [Storage](#storage-every-output-kept-as-parquet)
has an IAM policy that allows exactly the calls exuvia makes there.

## The agent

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
`read_tag` / `create_tag` / `delete_tag` (see [Tags](#tags-a-name-for-one-version-of-the-whole-project)),
`run_node` (waits up to `wait_seconds`, default 240, then returns
the run id of a run still going), `list_runs`, `read_run` (run history: what
a schedule or a cascade ran, with each run's error and log, or the log so far
of one still going) and `cancel_run`, `read_timeline` (what the nodes
posted, see "Timeline"), `define_param` /
`delete_param`, `rename_project` (its display name; see [Renaming a project](#renaming-a-project)), `backfill` (replay a date range or list of a parameter's
values, see "Run parameters and replays"), `query_data` (DuckDB over every node's current output),
`list_packages`, `request_packages` and `add_view_packages` (see "Packages"), `list_env`,
`describe_integration` (inspecting a hub integration's API descriptor / OpenAPI spec and project connection status without exposing secrets),
`list_catalogs`, `describe_catalog` and `browse_catalog` (discovering and live-browsing bundled, host and project-local data catalog plugins — public S3, Hugging Face, BigQuery Public Data, Iceberg REST — with their schemas, tables, column types, sample rows, env readiness and `-- attach:` / `-- store: view` snippets) and
`request_secret` (the project's environment variables by name, and asking
you to set one: the agent never sees a secret's value; see "Environment
variables and secrets"), `request_env` (proposing a new value for a plain
variable, which changes only when you approve it; see [When the agent wants a setting changed](#when-the-agent-wants-a-setting-changed)), `list_resources`, `request_resource` and
`withdraw_resource_request` (hub-managed secrets and database connections:
discovering names, types and access status and requesting or withdrawing
access as a project editor; see [Project grants for secrets and databases](#project-grants-for-secrets-and-databases)),
`docs`, `version` and `report_issue` (see "MCP"). It looks at real column names before writing, runs
what it writes, reads the traceback when something fails, and fixes it. Every
tool call shows up in the chat, and nodes it touches flash on the canvas.

The model does not carry all of this in every request. It gets the tools for
nodes, runs, queries and `docs` as they are, and the others behind two more,
`read` and `write`, as in the
[compact list](#mcp-the-agents-tools-in-your-own-agent) for MCP clients; the
chat shows each call as the tool it ran. The parts of the guide that only
some tasks need (views, documents, the timeline, email, stages, hub
connections) it reads with `guide` when it gets there. `AGENTS.md` is in every
request.

Pick the model with environment variables; the provider is auto-detected from
whichever key is set (in this order: Claude, OpenRouter, Portkey):

| Provider | Key | Default model |
|---|---|---|
| `anthropic` | `ANTHROPIC_API_KEY` | `claude-opus-5-5` (adaptive thinking, server-side fallback) |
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
so a run can be audited.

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
to pick up again. `GET /api/agent` lists them; a signed-in person sees the
conversations they started.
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
**MCP servers** (the plug in the agent panel's header) and add a remote MCP
server (Streamable HTTP) with a name, its URL and the headers that sign you
in: `Authorization: Bearer ...` for most servers, or `x-portkey-api-key` for
a Portkey gateway URL such as `https://mcp.portkey.ai/<server>/mcp`. **Test**
connects and lists its tools. The servers are connected for each message you
send, and their tools reach the model as `<name>__<tool>`. A server that
fails to connect is left out of that turn, and the agent tells you why.

- **Each person has their own list.** On a server where people sign in, your
  servers are used only in your chats, and nobody else sees them (an agent
  token reads its owner's list but cannot change it). On a server nobody
  signs in to, such as a local `exuvia serve`, there is one list for
  everyone who can open it. A share link alone has none.
- **Servers on offer.** An admin can offer servers to everyone on the
  server: on a hub, **MCP servers** on the admin page (`/admin`). Each has a
  name, a URL, a line on what it is and the names of the headers each
  person fills in (none for an OAuth server). Nobody's agent uses one until
  they press **Connect** under "On offer here" in the agent's MCP servers
  menu, which puts a copy on their own list with the
  values they type; from then on it is theirs. Changing an offer, or taking
  it back, leaves the copies alone. An offer holds no secret. The API:
  `GET /api/mcp/presets` for anyone, `PUT` and `DELETE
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
  **Test** finds it asking for a sign-in, **Sign in** opens its sign-in page
  in a popup. exuvia registers itself with the server's authorization server
  (dynamic client registration), the page sends you back to
  `/api/me/mcp/oauth/callback` on this exuvia server, and the tokens are kept
  beside your headers, as secret as they are. Each message sends the access
  token and refreshes it when it runs out; when that no longer works the
  agent says to sign in again. **Sign out** forgets the tokens, and so does
  changing the server's URL. The API: `POST /api/me/mcp/{name}/oauth` with
  `{"origin": "<this page's origin>"}` answers `{url}` to open, `DELETE`
  signs out. A sign-in in progress lives in the exuvia process that started
  it, so behind several replicas the callback must reach the same one
  (sticky sessions).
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

## MCP: the agent's tools in your own agent

`exuvia mcp` serves a project's agent tools over the Model Context Protocol,
so Claude Code, Claude Desktop, Cursor or any other MCP client can build and
run pipelines with the model you already use; exuvia needs no API key of its
own. The client gets exactly the tools the built-in agent has (listed under
[The agent](#the-agent): nodes, helpers, views, stages, runs, revisions and
tags, parameters, packages, secrets, `docs`, `version` and `report_issue`)
and a `guide` tool. `guide` returns how exuvia works with this project's
parameters, packages and `AGENTS.md`: all of it, or one part with `topic`
(`nodes`, `sql`, `views`, `params`, `env`, `hub`, `catalogs`, `timeline`,
`email`, `documents`, `history`, `stages`, `exuvia`), and with `tool` one
tool's exact input schema. The server's own instructions, which a client
reads as it connects, are a few lines: what exuvia is, those topics, and as
much of `AGENTS.md` as fits in the 4,096 characters that clients keep.
Each tool carries MCP's `readOnlyHint`: true for those that only read (`guide`,
`list_*`, `read_*`, `query_data`, `screenshot_view`, `docs`, `version`,
`report_issue`, and the hub's `list_projects`, `list_people`, `list_groups`,
`get_group` and `get_project_sharing`), false for the rest, so a client can
let the reads through without asking you.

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
[Set up with your agent](#set-up-with-your-agent).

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
tokens" under [auth](#schedules-auth-and-settings)), and the agent works as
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
[auth](#schedules-auth-and-settings)). The endpoint is stateless: every
request stands alone, so any replica can answer it. It can't ask the client
anything back, so when the agent asks for a secret (`request_secret`) or
proposes a change to a variable (`request_env`), the link to set or approve
it comes in the tool's answer rather than as a prompt in the client (see [When the agent needs a key](#when-the-agent-needs-a-key)). The links the endpoint
gives the agent (the hub's address, a project's workbench, where to set a
secret) start at `EXUVIA_PUBLIC_URL` when it is set; otherwise at the
address the client used, as a TLS proxy names it in `X-Forwarded-Proto` and
`X-Forwarded-Host`. Behind a proxy that speaks plain http to exuvia and
drops those headers, set `EXUVIA_PUBLIC_URL`. `exuvia mcp --url` (the
local relay, below) still works, and is how a client reads the shared API
token from a file (`EXUVIA_API_TOKEN_FILE`).

**A whole hub.** Given a hub's own address (its `/healthz` says `"mode":
"hub"`), `exuvia mcp --url` serves every project on it: `list_projects`,
`create_project`, `fork_project` (a [copy](#copying-a-project) of one you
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
and `set_group_member` for [groups](#groups-shared-access-and-secrets);
`set_project_group` to put a project in a group, move it or take it out
(`create_project` takes a `group` too); and `get_project_sharing`,
`set_project_member` and `set_project_access` for [sharing a
project](#sharing-projects), with `list_people` to find someone's user id.
A role of `none` takes someone off. The hub's `/mcp` endpoint has them, and
so does `exuvia mcp --url` given the hub's address. A hub's
home page writes this setup out (**Connect agent**), with a person's own
agent token already in it on a hub where people sign in. For an agent that should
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
agent has a `docs` tool. It reads this README
as the installed version ships it, so the answer matches the exuvia that is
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
updates it (see [Updating exuvia](#updating-exuvia)), so it can update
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

### Without MCP: a skill and the command line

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

### When MCP doesn't connect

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
  command's row in the [command line reference](#command-line) names the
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

## Command line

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
| `exuvia publish-view DIR VIEW --out OUT` | pre-bundle an unmodified view and its content-addressed data into a static/edge directory. `--data-only`, `--server`, `--query-mode auto\|static\|duckdb-wasm\|origin\|hybrid`, `--origin-url URL`, `--public-url URL`, `--format auto\|columnar\|arrow`, `--param`, `--param-set`, `--all-params`, `--json` | Views |
| `exuvia publish-workbench [DIR] --out OUT` | the project's whole workbench as static files, to look around in without a server; everything in it becomes public. `--docs-url URL`, `--json` | Views |
| `exuvia backfill [DIR] [NODE…] --param NAME` | replay the graph (or the named nodes) once per value: `--from` / `--to` for a date range (weekdays unless `--every-day`) or `--values A,B`; non-zero exit when a run fails. `--force`, `--with NAME=VALUE` | Run parameters and replays |
| `exuvia mcp [DIR]` | the agent's tools over MCP on stdio: the project in `DIR`, or `--url URL` to relay to a running server or hub. `--compact` (a shorter tool list), `--executor URL` | MCP |
| `exuvia tool [NAME] [INPUT]` | call one of the agent's tools and print its answer, for agents without a working MCP connection: `--url URL` (or `EXUVIA_URL`) or the project in `.`; no `NAME` lists them. `-a KEY=VALUE`, `--schema`, `--json` | When MCP doesn't connect |
| `exuvia setup antigravity --url URL` | configure Antigravity: merges `exuvia` into `~/.gemini/config/mcp_config.json` (with `--token` / `--token-stdin` / `--token-prompt` / `--token-file`), or with `--cloud` / `--workspace` scaffolds `.agents/skills/exuvia/SKILL.md` for Antigravity Remote Agents and prints the Network secret settings; `--check` verifies the connection | When MCP doesn't connect |
| `exuvia setup claude --cloud --url URL` | configure Claude Code cloud sessions (claude.ai/code): writes or merges the repository's `.mcp.json` with an HTTP server whose `Authorization` is `Bearer ${EXUVIA_API_TOKEN:-}` (never a literal token), approves it in `.claude/settings.json` when there is one, and prints the steps left in claude.ai/code. `--dir`, `--name`, `--env-var`, `--check` | When MCP doesn't connect |
| `exuvia setup codex --url URL` | configure Codex (`~/.codex/config.toml`) with a hub-specific token in the OS credential store and `http_headers_helper` (`exuvia mcp-headers`), migrating away from `bearer_token_env_var` so token rotation works without restarting Codex. `--name`, `--config`, `--token-stdin`, `--token-prompt`, `--no-auth`, `--check` | MCP |
| `exuvia setup claude\|codex\|antigravity --cli` | write a skill into the repository that has the agent use `exuvia tool` from its shell, with no MCP server. `--dir`, `--url URL` | Without MCP: a skill and the command line |
| `exuvia setup cloudflare [DIR]` | write the GitHub Actions workflow and `wrangler.jsonc` that host a view as a free public app. `--publish` also makes the GitHub repository, saves the secrets and pushes. `--view`, `--name`, `--cron`, `--force`, `--repo`, `--public-repo`, `--yes` | Deploy free |
| `exuvia mcp-headers --url URL` | print `{"Authorization": "Bearer <token>"}` from the OS credential store for the hub's origin (Codex `http_headers_helper`) | MCP |
| `exuvia push NODE FILE [NODE FILE…] --url URL` | upload push nodes' outputs (`.parquet`, `.csv`, `.json`) from the machine that has the data; several are pushed, then cascaded once. Calls `POST <url>/api/nodes/<node>/push`, and `POST <url>/api/cascade` for several (or `--no-cascade`). `--param`, `--note`, `--no-cascade`, `--allow-http` | Push nodes |
| `exuvia runner --url URL --label LABEL` | take the hub's runs of `runs_on` nodes with that label and run them on this machine, once you approve their code; `exuvia runner approve` approves code waiting for it. `--name`, `--once`, `--allow-http` | Runners |
| `exuvia cancel RUN_ID --url URL` | stop a queued or running run of a running exuvia (a hub project or `exuvia serve`); sends `EXUVIA_API_TOKEN`. Calls `POST <url>/api/runs/<id>/cancel`. `--allow-http` | Stopping a run |
| `exuvia mirror DEST` | the project's code history as git commits on branch `exuvia` in `DEST`, from `--url URL` or `--project DIR` (default `.`); `--remote REMOTE` or `--github OWNER/NAME` pushes it; `--prefix DIR` puts it under a folder, so one branch holds several projects; `--json` prints what it did as one line of JSON. Under `--url` it only reads `GET <url>/api/code/revisions`, `/api/code/blobs/<hash>` and `/api/code/tags`. `--branch`, `--allow-http` | The history in git |
| `exuvia env list`, `set`, `rm` | a project's (or, with `--group`, a hub group's; with `--hub`, the hub's) environment variables and secrets, in a folder or over `--url` (`GET <url>/api/env`, `PUT` and `DELETE <url>/api/env/<name>`; `/api/groups/<id>/env…` with `--group`, `/api/hub/env…` with `--hub`) | Environment variables and secrets |
| `exuvia executor` | serve node execution over HTTP for a control plane. `--host`, `--port` (8080) | Architecture |
| `exuvia secrets-key` | print a new key for `EXUVIA_SECRETS_KEY` | Encryption |
| `exuvia --version` | print the installed version (`exuvia <version>`) and exit 0, with no command or settings needed | Updating exuvia |

### Headless runs

```bash
exuvia run examples/markets                 # run everything stale
exuvia run examples/markets returns --force # force one node (+ stale upstream)
exuvia status examples/markets
```

`exuvia run` exits non-zero when any node fails, so it drops straight into CI
or a system cron.

### Updating exuvia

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
[Schedules, auth and settings](#schedules-auth-and-settings)), and the agent's
`version` tool answers the same for an agent: the running version, how it was
installed, the latest release and the command that updates it. Through
`exuvia mcp --url` it answers for both the server and the `exuvia` on the
agent's machine, which can differ.

## Hub: many projects from one process

`exuvia hub <dir>` serves every project under one directory, each with the
full API under its own prefix and the web UI at `/p/<project>/`. `/` is the
hub's home page: it lists the projects (each with the first paragraph of
its README.md under its name, when it has one), creates one (from a template, when
the hub has any) and opens its workbench, renames one and deletes one. Every page of
the hub, the workbench included, has the hub's left nav: **Home**, then
**Projects** as a tree, each [group](#groups-shared-access-and-secrets) you
have a role on a folder that opens and shuts on its projects, then the
projects in no group. Its **+** is a menu (New project, New group), and a
folder's own **+** (on hover) starts a project in that group. Drag a
project onto a folder, or out to the end of the list, to move it, where
you could move it from its row on the home page. After them, shut until you
open it, **Everyone on this hub** has the projects that weren't shared with
you but that their owners opened to everyone signed in; the home page lists
them apart too. Last, at its foot, comes
**Admin** (for an admin, with the admin page's sections under it). It folds to a rail of Home's and Admin's icons; the browser keeps
whether it is folded, separately for the hub's pages and for the workbench,
which starts folded unless the window is wide. Its **Connect
agent** button gives the [MCP](#mcp-the-agents-tools-in-your-own-agent) setup
for the whole hub (one server for every project): a prompt that has your
coding agent add the server itself, the `claude mcp add` and `codex mcp add`
commands, and `mcpServers` JSON for other clients. With a person's agent
token, or on a hub without a token, they connect to the hub's own `/mcp`.
With the hub's shared token, each reads it from a file
(`~/.config/exuvia/<host>.token`, which the page shows how to create) through
`exuvia mcp --url`, never from its own config. It is the shape a
multi-tenant host needs: one process (or one container) per tenant, one
project per workflow. With `EXUVIA_API_TOKEN` set, the home page asks for the
token, or a browser opens `/?token=<token>` or `/p/<project>/?token=<token>`
once; either way it gets the cookie. With `EXUVIA_BROWSER_AUTH=open` as well,
it gets the cookie without asking. With `EXUVIA_AUTH=headers`, the sign-in
proxy in front of the hub says who each browser is, so the home page and
every workbench open without a token, and the account menu names the person (see
"Signed-in users from a proxy" under
[Schedules, auth and settings](#schedules-auth-and-settings)).

```bash
exuvia hub ./projects --templates ./templates --scheduler external
```

| Route | |
|---|---|
| `GET /` | the hub's home page (the web UI): list, create, open and delete projects |
| `GET /admin` | the admin page (the web UI): an overview, users, every project, storage, API keys, app addresses, hub variables, MCP servers on offer, backup to git, export and import, and the server's settings |
| `GET /api/admin/settings` | how the server is set up, for the admin page: each setting's value and the environment variable that sets it, read-only; secrets show only as set or not set (admins only) |
| `GET /api/admin/apps` | every [app address](#apps-at-addresses-of-their-own) on the hub, for the admin page's **App addresses**: the project and view each opens, who made it and when, and `missing` when that view or project is gone (the address then shows nothing). Listed without `EXUVIA_APPS_DOMAIN` too, with `url` null (admins only) |
| `GET /api/admin/storage` | what the hub keeps on disk, for the admin page's **Storage**: each project's size by kind (node outputs, its own files, its records database, caches), the folders the hub shares between projects (packages, view modules, the hub's database), the hub's largest outputs, and the disk's free space. Measured from the disk, without loading a project (admins only) |
| `GET /p/{project}/` | that project's workbench (the web UI, talking to `/p/{project}/api`) |
| `GET /api/projects` | list projects (`{projects, templates, auth}`; `auth`: whether clients need the API token) |
| `GET /api/tools` | the project tools, as each project's `/guide` lists them (for `exuvia mcp --url <hub>`) |
| `POST /mcp` | MCP over Streamable HTTP for every project (see "MCP"); `POST /p/{project}/mcp` for that one |
| `POST /api/projects` | create one (`{id, name, template}`; templates come from `--templates` / `EXUVIA_TEMPLATES_DIR`; without `id`, one is made from the name) |
| `POST /api/projects/{project}/fork` | a copy of its code as a new project the caller owns (`{id, name, access, group}`; see [Copying a project](#copying-a-project)); answers what the copy still needs (`needs`, `paused`, `no_data`) |
| `PUT /api/projects/{project}/template` | replace its code with a template's (`{template}`): node files and views not in the template are removed (each view folder is replaced whole), the name, run history and stored outputs are kept, and removed files stay restorable from their revisions |
| `PATCH /api/projects/{project}` | rename one (`{name}`; empty goes back to its id): its display name only, the id stays (see [Renaming a project](#renaming-a-project)); anyone who can edit it |
| `DELETE /api/projects/{project}` | remove one |
| `ANY /p/{project}/api/...` | that project's API (everything in the table below) |
| `POST /api/schedule/tick` | evaluate every project's schedules; returns what started and the next due time. A project that fails to load or tick is skipped and named under `errors` (id → reason); the others still tick |
| `GET /api/hub/state` | whether anything is running, and a counter that changes when state does |
| `POST /api/runners/claim`, `POST /api/runners/jobs/{id}/log`, `PUT /api/runners/jobs/{id}/output`, `POST /api/runners/jobs/{id}/result` | what `exuvia runner` calls (also on `exuvia serve`): claim a run of a `runs_on` node in a project the token's person can edit, send its log (and a heartbeat; 410 once it was cancelled), its output (kept only if it hashes to its `artifact_id`) and how it ended (see "Runners") |
| `GET /api/runners` | your runners (every one, for an admin), online or not, and the runs waiting for one in projects you can open |
| `GET /api/hub/export`, `POST /api/hub/import` | the whole directory as one archive, for hosts with no persistent disk (without outputs already in `EXUVIA_ARTIFACT_STORE`, or records already in a shared `EXUVIA_DB`). With `EXUVIA_AUTH` set it carries the user list too, which an import puts in place of the hub's |
| `GET /api/users`, `PATCH /api/users/{id}` | the user list, for admins (see "Users and admins"): everyone who has signed in with their identities / change one's `role` or `disabled` |
| `GET /api/people?q=` | enabled users whose name or email contains `q` (id, name, email), for choosing who to share with; for anyone signed in |
| `GET /p/{project}/api/access` | what the request may do in the project: `role` (`viewer`, `editor`, `owner`, or null), owner, general access, whether a share link let it in, and its pending access request |
| `GET/PATCH /api/projects/{project}/sharing` | who the project is shared with, its general access and owner (the owner also gets its links and access requests) / change `general` (`private`, `view`, `edit`) or hand it to a new `owner` (a user id) |
| `PUT /api/projects/{project}/sharing/people`, `DELETE .../people/{principal}` | share it with someone (`{user}` or `{email}`, and `role`: `viewer` or `editor`), or change their role / stop sharing with `user:<id>` or `email:<address>`; anyone can take themselves off |
| `POST /api/projects/{project}/sharing/links`, `DELETE .../links/{id}` | a read-only share link (`{name, expires_in_days}`; the answer carries `url`, `/s/<token>`, once) / revoke one |
| `POST /api/projects/{project}/sharing/requests`, `POST .../requests/{user}/approve`, `DELETE .../requests/{user}` | ask the owner for access (`{role, message}`) / grant what was asked (or `{role}`) / dismiss it, or withdraw your own |
| `GET /s/{token}` | open a share link: the browser keeps it in a cookie for that project's pages and API, and lands on its workbench (with `?app=<view>`, on that view as an app) |

With `--scheduler external` nothing fires on its own: the host calls
`/api/schedule/tick` when it wants schedules evaluated and can sleep until the
`next` time it returns.

A project is loaded when it is first opened. With the internal scheduler the
hub also loads, in the background as it starts, every project whose nodes
have a schedule, and looks every minute for one whose files gained a
schedule on disk; a tick leaves projects with no schedule unloaded. Each
loaded project watches its files for edits made on disk with two inotify
instances, and Linux allows 128 per user by default
(`fs.inotify.max_user_instances`). Past that, a project looks for changes
every second instead, and the log says so once: raise the limit to watch
them all.

### Sharing projects

Each project on a hub is one workflow, and it is shared the way a document
is. Sharing needs a hub that people get into: one where they sign in
(`EXUVIA_AUTH=headers`, see "Signed-in users from a proxy"), or one with an
`EXUVIA_API_TOKEN`, which can share by link only. A hub nobody has to get in
to has no sharing: everyone can do everything.

- **Owner.** Whoever creates a project owns it. The owner decides who else
  can open it, can hand it to someone else (they stay on as an editor), and
  is the only one besides an admin who can delete it or replace its code
  with a template.
- **People.** The **Share** button (in the workbench's top bar, beside the
  project's name, and on each
  project on the hub's home page) adds people as a **viewer** or an
  **editor**, by name, or by email for someone who has never signed in: the
  invite takes effect on their first sign-in with that email.
- **General access.** What everyone else signed in gets: nothing ("only
  people added here"), view, or edit. A new project starts at **view**
  unless its creator picks otherwise in the New project dialog: everyone
  signed in can open it, and only its owner and the editors they add can
  change it, run it or use its agent there. Two kinds of project start at
  edit instead, as hubs did before this default, since nobody but an admin
  could change them otherwise: one made by a script with the hub token,
  which has no owner, and one made before sharing existed, which has no
  settings of its own. Both have no owner until an admin hands them to
  someone. `EXUVIA_DEFAULT_ACCESS` (`private`, `view` or `edit`) replaces
  all of these defaults; set it to `edit` for every new project to start
  open to editing, as it did before.
- **Share links.** A link (`/s/<token>`) opens one project read-only for
  whoever holds it, signed in or not: the graph, code, outputs, runs and
  views, but nothing that changes them. Links are never more than view-only,
  since an editing link would let anyone run code on the hub. Each can
  expire, the owner sees when it was last opened, and revoking it shuts it
  at once. exuvia keeps only a hash of each token, and the link's cookie is
  scoped to that one project's paths.
- **Access requests.** Someone who opens a project they can't see gets a
  page to ask for view or edit access, with a note; a viewer can ask for
  edit access from the banner. The owner sees requests on the hub's home
  page and answers them in the Share dialog.
- **Email.** With an SMTP relay set up (`EXUVIA_SMTP_URL`, see "Email"
  under [Schedules, auth and settings](#schedules-auth-and-settings)),
  people hear by email when a project is shared with them, handed to them,
  or their request is approved, and the owner hears when someone asks for
  access.

What each role may do:

| | viewer | editor | owner |
|---|---|---|---|
| Open it; read code, outputs, runs, history and views; query outputs; download them | yes | yes | yes |
| Change code, run nodes and backfills, packages, parameters, use the agent | | yes | yes |
| Share it, make links, answer requests, hand it over, delete it | | | yes |

Callers with the hub's `EXUVIA_API_TOKEN` are owners of every project. The
project list, `/api/projects`, shows only the projects a person can open,
each with their role, its owner, its general access, and `named`: whether it
is theirs or was shared with them (by name, through its group or by a link),
or, when false, only open to everyone signed in.

**What an admin sees.** Being a hub admin changes nothing on the home page,
in the left nav, in Ctrl+K or in a project: an admin sees the projects
anyone in their place would, with the role they were given. Everything else
is on the admin page, whose **Projects** lists every project and group on
the hub, to search, share and delete. A project opened from there opens with
admin access: the admin can do in it all its owner can, a bar over the
workbench says so, and **Leave admin access** ends it. Until then it holds
in that browser for 12 hours, for that project alone (a cookie; the address
that sets it is `/p/<project>/?admin=1`, and `?admin=0` ends it). An admin's
script or MCP client asks for the same with a header on each request:
`X-Exuvia-Admin: <project id>` (several separated by commas), or
`X-Exuvia-Admin: *` for the whole hub; without it their agent token works as
theirs alone. Nobody else gets anything from the header or the cookie. An
admin's schedules, runners and data API keys still reach every project.

The same
rules hold for agents: an agent token works as its person, so the hub's MCP
endpoint lists only that person's projects, and in a project they can only
view, the agent gets only the read-only tools (`list_*`, `read_*`,
`query_data`, `screenshot_view`, `docs`, `version`, `report_issue`). Hub export and import cover every project,
so on a hub with sharing they are for admins (and the API token). The export
carries the sharing settings beside the user list, and an import restores
them.

Behind a sign-in proxy, a share link only helps people who aren't signed in
if the proxy lets them through to exuvia: let `/s/`, `/assets/` and
`/p/<project>/` through for requests that carry the `exuvia_link` cookie,
or put links behind the proxy and share them with people who can sign in
(oauth2-proxy: `--skip-auth-route='^/s/' --skip-auth-route='^/assets/'`,
plus `/p/` if links should work without signing in). That is safe in the
same way as the MCP routes: exuvia turns away a request to a project without
a valid sign-in, token or link for that project.

### Apps at addresses of their own

A view opens as an app at `/p/<project>/?app=<view>` on the hub's address.
With `EXUVIA_APPS_DOMAIN` set, the project's owner can also give a view a
hostname of its own: `https://board.apps.example.com/` opens the view as an
app, its parameters ride along as usual (`/?p.as_of=2026-11-06`) and
`?app=<other>` switches to another of the project's views.

```bash
EXUVIA_APPS_DOMAIN=apps.example.com
EXUVIA_PUBLIC_URL=https://exuvia.example.com   # required with it: apps link back to the workbench here
```

- **Naming one.** In the Share dialog, under "Open a view as an app", pick
  the view and type a name (`a-z`, `0-9`, `-`; a few like `www` and `api` are
  reserved). Names are unique on the hub, a project can have several, and
  the owner (or an admin) adds and removes them; everyone who can open the
  project sees them. The admin page's **App addresses** lists every one on
  the hub with the project and view it opens, flags those whose view was
  renamed or deleted, and removes any. `PUT /api/projects/<id>/apps/<name>` with
  `{"view": "<view>"}`, `GET /api/projects/<id>/apps` and
  `DELETE /api/projects/<id>/apps/<name>` do the same over the API. A name
  goes when its project is deleted, travels in hub exports, and keeps
  pointing at its view's name: a view renamed or deleted under it shows as
  missing.
- **Who gets in** is exactly who can open the project: an app address is a
  second way to the same project, not a way to publish it. The host is a
  browser origin of its own, so the browser signs in there separately:
  behind a sign-in proxy, its cookie has to cover the apps domain
  (oauth2-proxy: `--cookie-domain=.example.com --whitelist-domain=.example.com`);
  with the API token, open `https://board.apps.example.com/?token=<token>`
  once. A share link works on the app's address too:
  `https://board.apps.example.com/s/<token>`, which the Share dialog gives
  when a new link opens a view that has an address.
- **What the host serves** is the app at `/`, its project's API
  (`/p/<project>/api`, `/p/<project>/mcp`), the hub's `/api` (who is signed
  in, sharing), `/assets` and `/s/<token>`. Every other path is a 404: the
  workbench and the other projects stay on the hub's own address, where
  the app's Tools button links. With several replicas a new name can take up
  to a minute to reach the others.
- **Beside the hub.** The hub's own host can sit in the apps domain too:
  with `EXUVIA_PUBLIC_URL=https://exuvia-dev.example.com` and
  `EXUVIA_APPS_DOMAIN=example.com`, `https://repo-dash.example.com/` is an
  app and `https://exuvia-dev.example.com/` stays the hub, workbench and
  all. The hub's first label (`exuvia-dev`) is then reserved: no app can
  take it. With no wildcard, DNS and the certificate need just the hub's
  host and each app's.
- **The proxy** sends every `*.apps.example.com` to the hub, on the same
  port as `EXUVIA_PUBLIC_URL`, with the `Host` header as the browser sent it
  (Traefik and nginx do by default). That takes a wildcard DNS record and a
  wildcard certificate; Let's Encrypt issues wildcards only through the
  DNS-01 challenge, so the certificate resolver needs your DNS provider's
  API. `deploy/swarm.yaml` and `deploy/compose.yaml` have the Traefik labels.

### Who else is here, and two people saving one node

The workbench shows who else has the project open: a face for each person
in the app bar beside Share, whose tooltip says which node they are on and
whether they are editing it. A node's inspector says who else is on it, and
while someone else has unsaved edits to it, a note above its code says so.
Where nobody signs in (`exuvia serve`), another tab counts too, as "Another
tab or person". Someone who opened the project with a share link and is not
signed in shows to others as "Someone with the share link", and sees that
others are here and on which node, but not their names or user ids.

Two people can still edit one node at once, and neither save is lost. Each
save says which version of the file it started from, and one that started
from a version someone has saved over since is refused. The editor then
says who saved first, and offers **Compare** (their version against yours,
change by change), **Load theirs**, or **Keep mine**, which saves yours over
theirs; theirs stays in the node's History. When the file changes under
edits that are not saved yet (someone else, the agent, an editor outside
exuvia), the same choice shows before the save. When it changes under an
editor with nothing unsaved, the editor loads it and its foot says who
saved it.

Documents and helper files (`lib/`) are saved the same way: a save from a
version someone has saved over since is refused, and the editor offers
**Load theirs** or **Keep mine**.

A tab is "here" for as long as its event stream is open
(`GET /api/events?session=<id>`), so a closed tab leaves at once, and it
says what it is on with `POST /api/presence`, again every 30 seconds. A tab
not heard from for 90 seconds is off the list until it is heard from again:
a laptop put to sleep can leave its connection open on the server for
minutes. A tab hidden for a minute,
or left ten minutes without input, closes its stream and leaves too; it
comes back as soon as it is used again. Presence lives in the
process: on a hub run as several replicas, each knows the tabs it serves.

### Renaming a project

A project has an id and a name. The id is fixed when the project is made:
it is the project's folder, its address (`/p/<id>/`), and what its sharing,
group, outputs, run history, links in mail and agents' settings point to.
The name is what the lists, the app bar and the browser's tab show, and it
can change: **Rename** (the pencil on its row on the home page, beside its
name in the workbench, or Ctrl+K) asks for a new one. Anyone who can edit
the project can rename it. A name is one line of at most 100 characters;
left empty, the project shows its id. The name is kept in `exuvia.json`, so
a rename is a save in its code history like any other, and the
agent can do it too (`rename_project`). Over HTTP it is
`PATCH /api/projects/<id>` on the hub, or `PATCH /api/project` on a project.

To give a project another id, [make a copy](#copying-a-project) under the
new id and delete the original: the copy takes the code, not its runs.

### Copying a project

**Make a copy** (the copy icon beside the project's name in the workbench,
or Ctrl+K) makes a new project out of one you can open, with its code as it
is now, owned by you. A viewer can try a change without asking for edit
access, and any project can serve as a starting point the way a
[template](#hub-many-projects-from-one-process) does. Anyone who can open the
project and is signed in can copy it; someone a share link let in can't.

What comes along is what **Download** gives as the project's code: the nodes,
`lib/` helpers, views, documents (`README.md`, `docs/`), `exuvia.json`,
`pyproject.toml`, `uv.lock` and the like, never `.env`. The copy takes
nothing that would act for the original or show more of it than its code:

- **No secrets.** A variable's plain value comes along: anyone who can open
  the original can read it already. A secret doesn't, nor anything the
  original gets from its group. Each name waits in the copy's Environment
  as a request to set it, saying where it came from. Anyone who can edit a
  project can read its secrets, by writing a node that prints them, so a copy
  that kept them would hand them to every viewer.
- **No group, no sharing.** The copy starts outside any group (you can pick
  one you edit in the dialog) and shared with no one: everyone else signed in
  gets the hub's default for a new project, or what you pick.
- **No failure webhook.** `failure_webhook` is dropped from `exuvia.json`, so
  the copy's failures aren't reported as the original's. The hub's
  `EXUVIA_FAILURE_WEBHOOK` still applies.
- **Schedules start paused**, so the copy doesn't fetch from the same sources
  at the same times as the original. Resume them under **Schedule**.
- **No runs or outputs.** The copy's nodes are there to run. Push and
  `runs_on` nodes stay without data until someone pushes it or runs them on
  their own machine.

The copy's name defaults to "Copy of <name>". Its code history starts with
one save, origin `fork`, by whoever made the copy, and `exuvia.json` records
where it came from (`forked_from`: the project's id and name, and the
revision its code was at). A copy keeps no link to the original after that:
neither sees the other's later changes.

The API is `POST /api/projects/{project}/fork` with `{id, name, access,
group}`, all optional (without `id`, one is made from the name); the
answer says what the copy still needs: `needs` (the variables
to set), `paused` (the scheduled nodes) and `no_data` (push and `runs_on`
nodes). The hub's MCP has it as `fork_project`.

#### To another hub: export and import

A project goes to another hub, or to a backup of your own, as an **export**:
a .zip whose one folder holds the project's files and `exuvia-export.json`,
which says where it came from (the hub, the project and the revision its
code was at), the names of the variables it uses and which nodes are
scheduled. There are two kinds:

- **Code** (anyone who can edit the project): what **Download** gives as the
  project's code. The workbench's download of the whole project is a code
  export.
- **Full** (a hub admin): the code, plus its code history and tags, its runs,
  the timeline, what nodes keep between runs, every output a successful run
  recorded (fetched from the remote artifact store when it is there), and
  who it is shared with, by email. It is for moving a project between hubs.
  Outputs can hold data a node fetched with a secret, so only an admin makes
  one, and only an admin imports one.

Neither carries a variable's value, nor agent conversations, share links,
the group, the failure webhook or what was published to a destination.

**A link.** `POST /api/projects/{project}/export` with `{"tier": "code"}` or
`{"tier": "full"}` answers a `url` to download it from. It needs no sign-in,
so treat it as a password while it lasts: ten minutes, and only while the
project's code stays as it was (a save makes it answer 410; make a new
one). It works more than once in that time, so a download that broke can
start again, and only while whoever made it can still edit the project
(and, for a full export, is still an admin). The archive is built when the
link is used. The hub's MCP has it as `export_project`: an agent downloads
the link for a local backup (`curl -o sales.zip <url>`) or passes it on.

**Import.** A project made from an export is always a new one, with its own
id, finished as a [copy](#copying-a-project) is: every schedule paused, no
failure webhook, no group, and each variable the export names asked for
again in its Environment (`needs`), plain values too. From a full export the
original's owner owns it when they have an account here, and each person it
was shared with gets their role on it when an account here has their
email; the answer's `not_shared` lists the emails nobody here has. Turn its
schedules on once the original is off, so the two don't fetch at once. The
original is never touched: delete it yourself once the copy is right.

- In the workbench: **New project**, Start from **An export (.zip)**.
- `POST /api/projects/import?id=&name=&access=&group=` with the .zip as the
  body.
- `POST /api/projects` with `{"from_export": "<link>"}`, which the hub
  downloads (the hub's MCP: `create_project` with `from_export`). It fetches
  only an export link (`…/api/exports/<token>`) and checks each address it
  is sent to, redirects included: no other page, and none on a private,
  loopback or link-local network unless the hub needs no sign-in or
  `EXUVIA_IMPORT_PRIVATE=1`, connecting to the address it checked, as the
  agent's MCP servers do.

What an import accepts is what an export holds: one folder, nothing
outside it (no absolute path, `..` or link), and only the files an export
of its kind has. It takes at most `EXUVIA_IMPORT_MAX_MB` (default 100) for a
code export and `EXUVIA_IMPORT_FULL_MAX_MB` (default 4096) for a full one.

### Groups: shared access and secrets

A group is a folder of projects on a hub. The projects in it share the
group's people and the group's environment variables and secrets, so an API
key many projects need is set once, and a team gets access to all of its
projects at once.

- **Anyone signed in can create one** (**New group** beside New project on
  the hub's home page, or under the left nav's **+**) and owns it. The owner adds people as a **viewer** or an **editor**, by
  name or by email, as in a project's Share dialog, and can hand the group
  over (the old owner stays on as an editor), rename it or delete it.
  Deleting a group deletes its variables; its projects stay, outside any
  group.
- **A project is in at most one group.** A group role is also a role on
  every project in the group: a group viewer can open each of them, a group
  editor can change and run each of them. The group's owner gets editor on
  them too, not owner: deleting a project and its own sharing stay with the
  project's owner. A person's role on a project is the highest that the
  project's own sharing and its group give them.
- **Variables.** A group's variables work like a project's (same names,
  values, encryption, masking in logs; a secret's value is never shown
  again), and every project in the group gets them. The project's own
  variable of the same name wins, then the group's, then the hub's (see
  [Variables for every project](#variables-for-every-project)), then the
  server's environment. Secrets are encrypted with `EXUVIA_SECRETS_KEY`, or
  else with a key the hub makes in `<hub>/.exuvia/secrets.key`. A request
  from the agent (`request_secret`) stays with the project; setting the
  variable on the group answers it too.

| | group viewer | group editor | group owner |
|---|---|---|---|
| See the group, its people, its projects and its variables' names (and plain values) | yes | yes | yes |
| Open the group's projects | view | edit | edit |
| Set, rotate and remove the group's variables | | yes | yes |
| Add one of your own projects to it; take a project out | | yes | yes |
| Add people, hand it over, rename it, delete it | | | yes |

**Adding a project needs its owner and an editor of the group** (one person
who is both). Both sides give something away: the group's people get their
role on the project, and **anyone who can edit the project can read every
secret the group gives it**, because whoever can change a node can run code
that reads `os.environ`. Masking a secret in logs only stops accidents. So
before adding a project, look at who can edit it (its editors, and everyone
signed in when its general access is *edit*): they will be able to read the
group's secrets. The dialog that adds a project says so. Taking a project
out of its group needs its owner or an editor of the group. A group's page
lists its projects, so its people can see where its secrets go.

**Starting a project in a group.** A group's editors start one from the
group's page (**New project**), or pick the group in the New project dialog;
whoever creates it owns it, so it goes straight in. **Add a project** on the
group's page puts in one of your projects that is already there, and a
project's own row on the home page moves it between groups or takes it out,
as does dragging it in the left nav.

The hub's API token owns every group, and so does a hub admin on the admin
page, whose **Projects** lists them all; elsewhere an admin has the groups
they have a role in, like anyone. The groups are kept
beside the sharing settings (the hub's `.exuvia/hub.db`, or the shared
`EXUVIA_DB`), and a hub export carries them, with the hub's key file when
there is no `EXUVIA_SECRETS_KEY` (as with each project's key). On a hub
nobody signs in to, groups still share variables; they just have no people.

The API: `GET /api/groups` (the groups you have a role on), `POST
/api/groups` `{name}`, `GET`, `PATCH` `{name, owner}` and `DELETE
/api/groups/{id}`, `PUT /api/groups/{id}/people` `{user | email, role}`,
`DELETE /api/groups/{id}/people/{principal}`, `GET /api/groups/{id}/env`,
`PUT` / `DELETE /api/groups/{id}/env/{name}` `{value, secret}`, `PUT
/api/projects/{project}/group` `{group}` (`null` takes it out), and `group`
in `POST /api/projects` to create a project in a group you edit. The agent's
`list_env` tool gives each variable's `source` (`project`, `group` or
`hub`).

### Variables for every project

Some keys every project on a hub needs: an LLM gateway's key, a
warehouse's address, an error tracker's DSN. Rather than set them in every
project or every group, a hub admin sets them once as **hub variables**
(**Hub variables** on the admin page, `/admin`), and every
project on the hub gets them.

- **They work like a project's variables** (same names, values,
  encryption, masking in logs; a secret's value is never shown again). Where
  a name is set in more than one place the project's own variable wins,
  then its group's, then the hub's, then the server's environment.
- **Only admins change them**: hub admins (`EXUVIA_ADMINS`, or made admin
  in **Users**) and the hub's API token. On a hub nobody signs in to,
  everyone who gets in is the operator and can. Anyone signed in sees their
  names and plain values, never a secret.
- **Everyone who can edit any project on the hub can read them.** Whoever
  can change a node can run code that reads `os.environ` and send it
  anywhere; masking in logs only stops accidents. So "admins only" is about
  who sets a key, not who can use it. Put a key here only when everyone on
  the hub may have it; one for some people belongs in a
  [group](#groups-shared-access-and-secrets).
- **Better than the server's environment** for this: they are set without a
  restart, masked in run logs, reach a remote executor with each run, and
  the Environment dialog and the agent's `list_env` show them, so the agent
  does not ask for a key that is already set.

They are encrypted with `EXUVIA_SECRETS_KEY`, or else with the hub's own
key in `<hub>/.exuvia/secrets.key`, kept beside the groups (the hub's
`.exuvia/hub.db`, or the shared `EXUVIA_DB`), and a hub export carries
them. The API: `GET /api/hub/env` (anyone on the hub), `PUT` / `DELETE
/api/hub/env/{name}` `{value, secret}` (admins). `exuvia env ... --url
<hub> --hub` does the same from a terminal.

### Project grants for secrets and databases

For a key or database that only some projects should use, open **Admin →
Secrets and databases** and choose **New secret or database**. Give it a
name such as `SERVICE_TOKEN` or `warehouse`. Choose a name that tells
editors what to request without putting private information in it.
Project editors can see the names and types. Only admins see the list of
projects that have requested or received access.

1. In the project's **Settings → Environment**, choose **Request access**
   (or over MCP, use `list_resources`, `request_resource` and
   `withdraw_resource_request` as a project editor). An editor can withdraw
   a pending request there.
2. In **Admin → Secrets and databases**, approve or dismiss the request.
   To grant access without a request, choose **Manage**, pick the project
   and choose **Grant access**.
3. **Manage** also lets you revoke one project's access, replace a value
   for all its grants, or delete the resource and all its grants. Changes
   apply from the next run. A copy of a project needs its own grants.
   Existing outputs and runs in progress are kept.

**Secrets.** A node reads `os.environ["SERVICE_TOKEN"]`. Project and group
variables take precedence, then granted secrets, then the hub variables
available to everyone. All the usual rules for [masking and encryption](#environment-variables-and-secrets)
apply. Anyone who can edit the project can write code that reads the
secret. A remote executor receives it too. Use a database connection
instead when only the hub should handle the login.

**Databases.** The container image includes both drivers. If you installed
exuvia with Python, install `exuvia[sources]` on the hub. The hub reads
Arrow batches through ADBC for PostgreSQL and directly from the Oracle
driver. Enter a PostgreSQL URL (`postgresql://user:password@host/database`)
or an Oracle data source (`host:1521/service`), user and password.
Use a dedicated read-only account limited to the tables and functions you
intend to share. Every editor of a granted project can run queries with
that account and save the results.
The [execution model](#execution-model) still applies to local executors.

Start a SQL node with the connection name and write the query in the
database's SQL dialect. Filter, aggregate and select just the columns
you need there so fewer rows and bytes reach the hub. For example, the
database runs the entire query below and sends one row per region. It
may still scan many rows on the server. A filter on a downstream DuckDB
node only acts on the result the hub has already downloaded.

```sql
-- connection: warehouse
select region, sum(amount) as revenue
from sales.orders
where order_date >= date '2026-01-01'
group by region
```

This is a source node. It runs one `SELECT` or `WITH` query (only a final
semicolon is supported) in a read-only transaction. The hub checks the
grant each attempt and opens a fresh session in a pre-warmed, single-use
reader process (`EXUVIA_SOURCE_WARM_READERS`, default 2), even with a
remote executor. Set `EXUVIA_SOURCE_REUSE_SESSIONS=1` to opt into
per-project, credential-keyed PostgreSQL session reuse across runs: each
attempt still checks the grant and runs in a read-only transaction, resets
with `ROLLBACK` and `DISCARD ALL` before returning to the pool, and
discards the session on any error, timeout, cancellation, revocation or
credential rotation. Connection details stay out of node environments.
The hub writes Arrow batches straight to the usual Parquet output. Use
another node for project parameters, joins to other nodes, DuckDB attachments
or a runner. Set a schedule to refresh data when the source changes.

A PostgreSQL `numeric(p,s)` column of up to 38 digits is stored as an
exact decimal with that precision and scale, never as a binary float, so
`sum` and sorting work downstream. A `numeric` without a declared
precision, which is what arithmetic and `sum` in PostgreSQL usually
return, has no bound to choose a decimal from, and DuckDB has no decimal
wider than 38 digits: such a column is stored as text, and the run log
names it. Cast it in the query to store a decimal, for example
`sum(amount)::numeric(18,2)`. A `NaN` in a `numeric(p,s)` column fails
the run, since a decimal cannot hold it: filter it out or cast that
column to `float8` or `text`.

The hub keeps the encrypted values and access records alongside its other
variables, with the same key rotation and hub export rules. The API uses
`/api/admin/resources` for listing and creating resources, `/{id}` under
it for replacing a value or deleting it, and `/{id}/grants/{project}`
for granting (`PUT`) or revoking (`DELETE`). Editors list
`/api/projects/{project}/resources` and use `PUT` or `DELETE` on
`/{id}/request` under it to request access or withdraw (and over MCP,
`list_resources`, `request_resource` and `withdraw_resource_request`).

#### Grant and test an Oracle connection

From an authorized hub admin client, send this JSON to
`POST /api/admin/resources`. Oracle requires the DSN in `value` and both
`user` and `password`. Fill in the placeholders only in the admin client.
Keep credentials out of MCP prompts and node source.

```json
{
  "name": "warehouse",
  "kind": "oracle",
  "value": "host:1521/service",
  "user": "<read-only user>",
  "password": "<from secret manager>"
}
```

1. The response lists all resources. Find the entry with
   `"name": "warehouse"` and `"kind": "oracle"`. Use its `id` for `{id}` below.
2. For `{project}`, use the ID of one project you can edit.
   Send `PUT /api/admin/resources/{id}/grants/{project}` with no body.
3. Call `GET /api/projects/{project}/resources`. Check that the entry with
   that same `id` has `"status": "granted"`. Project editors can also
   check this with `list_resources` over MCP.

In that project, create a SQL source node with `write_node`. Use a new name
such as `warehouse_probe`, set `kind` to `sql` and use these two lines as
`source`. On the hub's `/mcp` endpoint, pass the project ID as `project` to
both `write_node` and `run_node`.

```sql
-- connection: warehouse
SELECT 1 AS probe FROM dual
```

Call `run_node` with `name` set to `warehouse_probe`. Expect one row with
the value `1` (shown as `"1"` in the JSON preview).

For a temporary test, delete the probe node and revoke the grant with
`DELETE /api/admin/resources/{id}/grants/{project}`. If you created the
connection just for this test, remove it with
`DELETE /api/admin/resources/{id}`. This removes all its grants.

#### Exact numbers and timestamps

For an Oracle `NUMBER` expression without a declared precision, the hub
reads the exact digits and chooses a 38-digit decimal with the scale of
the first batch (up to 8,192 rows). If a value needs more digits or a
later batch needs more decimal places, the run fails. Give the column a
consistent type in the query, for example `CAST(amount AS NUMBER(22,6))`,
or return text with `TO_CHAR(amount, 'TM9')`.

The hub stores `TIMESTAMP(9)` with all nine fractional digits. It converts
timestamps with a time zone to UTC instants at microsecond precision.
If a zoned value needs finer precision or a timestamp falls outside the
nanosecond range, the run fails. Use `SYS_EXTRACT_UTC(ts)` for a UTC
timestamp or `TO_CHAR(ts, 'YYYY-MM-DD HH24:MI:SS.FF9 TZH:TZM')` to keep
both the fraction and the offset as text.

### Data API: read-only keys for your own apps

Views show a project's data inside exuvia. An app of your own (a dashboard
elsewhere, a notebook, a service) can read the same outputs, from as many
projects as it needs, with a **data API key**: **Data API keys** in the
account menu (or **Data API** on the home page of a hub nobody signs in to)
makes one and picks the projects it reads.

- **Read-only.** A key lists its projects' tables, reads node outputs and
  runs SQL. It can't change code, run a node or touch a setting, and it
  works only under `/api/data/`: everywhere else it is turned away.
- **Never more than its maker.** Each request checks the key's projects
  against what the person who made it can still open, so unsharing a
  project with them, or disabling their account, takes it off their keys
  too. A key made with the hub's API token (or on a hub nobody signs in to)
  reads the projects it names. Deleting a project takes it off every key.
- **One query across projects.** Each project is a DuckDB catalog named
  after it, with the tables a project's own `/api/query` has:
  `"sales".orders`, `"sales".orders__runs`, `"sales".prices.close` for one
  output of a node with several. Only one `SELECT` (or `EXPLAIN`) runs per
  request, in the same sandbox as `/api/query` (no other file, no network).
- **Fast.** The query's connection is kept between requests and reused
  until one of its projects changes (a run finishes, code is saved), so a
  join across two projects answers in a few milliseconds. On a hub with
  several replicas a change made on another one shows within 5 seconds.
  Only the projects whose id the SQL mentions are attached, unless the
  request names its `projects`. Send `Accept:
  application/vnd.apache.arrow.stream` for typed columns (including GeoArrow
  `geoarrow.wkb`) and every row, or `Accept: application/geo+json` for an
  RFC 7946 GeoJSON `FeatureCollection` (see
  [Binary data](#binary-data-arrow-and-parquet)). DuckDB spatial `ST_*`
  functions (`ST_Intersects`, `ST_MakeEnvelope`, `ST_SimplifyPreserveTopology`,
  `ST_Centroid`, `ST_Distance`) run inside the read-only query sandbox.
- **Limited per key.** A key may have 4 queries and node reads running at
  once (`EXUVIA_DATA_KEY_CONCURRENCY`); one more answers 429 with
  `Retry-After: 1`, so one busy app can't take every core from the others.
  The data API runs on threads of its own (`EXUVIA_DATA_WORKERS`), so its
  queries neither wait behind the rest of the hub nor hold it up.
  A query is stopped after 60 seconds (`EXUVIA_DATA_QUERY_TIMEOUT`; as
  Arrow, until its first rows arrive) and answers 400. Listing projects
  isn't limited, and is kept between requests until a project changes.
  `scripts/loadtest_data_api.py` drives a hub with concurrent clients, to
  see what one serves, how stale its cached answers get and whether a proxy
  ever gives one key's answer to another (`--proxy nginx`).
- **Cached by ETag.** Every answer has an `ETag` naming what it was made
  from: a node read's names the run and the stored output it read, a
  query's its SQL, `limit` and the files behind the projects it attached
  (all content-addressed, so every replica gives the same data the same
  tag). Send it back in `If-None-Match` on a `GET` and, while nothing it
  read has changed, the answer is `304 Not Modified`: DuckDB does not run
  and no JSON is written. Answers say `Cache-Control: no-cache` (a browser
  or proxy may keep one, but asks again before each use, so nothing is ever
  stale) and `Vary: Authorization, Accept` (a shared cache keeps each key's
  answers apart). With `EXUVIA_DATA_CACHE_SECONDS=N` they say `public,
  max-age=N, stale-while-revalidate=N` instead: caches answer for N seconds
  without asking, and an answer is at most about 2 × N seconds old. Arrow
  answers are tagged and cached the same way. A query that uses `now()`,
  `random()`, `current_date` or the like answers differently each time, so
  it has no tag (`no-store`); errors are never cached. A 304 counts as a
  request in the key's usage. `deploy/nginx/exuvia.conf` puts nginx in
  front of a hub with a cache on disk for `/api/data/`.
- **Outputs by their hash, cached for good.** The listing gives each
  node's `artifact_id` (a hash of its output's content) and `url`,
  `/api/data/projects/{project}/nodes/{node}/artifacts/{artifact_id}.parquet`
  (`.json` for a JSON output, `.zip` for several, or
  `.../{artifact_id}/{part}.parquet` for one of them): the stored file,
  byte for byte, with `Cache-Control: public, max-age=31536000, immutable`,
  since what an id names never changes. An app revalidates the listing,
  and fetches data only when an id changed. The key must read the project,
  and only an output that node produced is served: a hash from another
  project gets a 404.
- **Repeated queries from memory.** Without a cache in front of the hub,
  a JSON query asked again is answered from memory: the hub keeps the
  written answer while none of the projects it read has changed (and for
  at most 5 seconds, which bounds a change made on another replica), up to
  64 MiB in all (`EXUVIA_DATA_RESULT_CACHE_MB`; `0` turns it off). Only
  answers that took 10 ms or more and are at most 2 MiB are kept; Arrow
  answers and errors never are. Identical queries that arrive while one is
  running wait for it, kept or not. An answer from memory takes none of the
  key's 4 running requests, and still counts as a request. Its counters
  (hits, misses, waits, evictions, bytes) are in `GET
  /api/data-keys/usage` as `result_cache`.
- **A query as a GET.** `GET /api/data/query?sql=...&limit=...&projects=...`
  is the POST as a URL, which browsers and proxies cache (they don't cache
  POST). The URL is limited in length (8 KB in nginx unless raised; the
  example config allows 16 KB) and the SQL ends up in access logs: POST a
  query that is long or names something that shouldn't be logged.
- **Counted.** Each key's requests are counted by day (UTC), with how many
  were queries and how many failed, and kept for 90 days; requests with an
  unknown or revoked key are counted too. An admin sees them under **API
  keys** on the admin page (`/admin`), and can revoke any key there.

```bash
curl -s https://hub.example.com/api/data/query \
  -H "Authorization: Bearer exd_..." -H "Content-Type: application/json" \
  -d '{"sql": "select a.name, sum(o.amount) from \"sales\".orders o join crm.accounts a using (account) group by 1"}'
```

**For agents and code generators**, the data API has an OpenAPI spec of
its own at `GET /api/data/openapi.json`: only the routes a key can use, the
`exd_` bearer scheme, typed answers and errors, and the Arrow option. It
needs no key, so hand an agent the hub's URL and a key and it can find the
rest. The dialog that shows a new key does that for you: beside the `curl`
example it has a prompt to paste into a coding agent, with the address, the
key, how to keep the key out of a commit and the spec to start from, and it
links these docs and the spec. (`/openapi.json` and `/docs` cover the whole
HTTP API.)

| Route | |
|---|---|
| `GET /api/data/openapi.json` | the data API's OpenAPI spec (no key needed) |
| `GET /api/data/projects` | the projects the key reads, each with its nodes: `kind` (`table`, `multi`, `json`, or null before a run), `rows`, `columns`, `parts`, `partitioned`, `history` (whether `<node>__runs` exists) and the current `run_id` / `artifact_id` / `url` (the output by its hash) |
| `GET /api/data/projects/{project}` | one of them |
| `GET /api/data/projects/{project}/nodes/{node}/artifacts/{artifact_id}.parquet` | the node's stored output by its hash (`.json`, `.zip`; `/{artifact_id}/{part}.parquet` for one of several), cached for good; `Range` honoured |
| `GET /api/data/projects/{project}/nodes/{node}` | a node's output, as `/api/nodes/{name}/data` answers it (`limit`, `offset`, `params`, `part`, `partitions`; JSON or Arrow); 409 for a node that has not run yet (for these `params`) |
| `POST /api/data/query` | `{sql, limit, projects}`: one SELECT across the key's projects. JSON: the first `limit` rows (500 unless given, 5000 at most), `truncated` when more follow, and the `projects` attached; Arrow: every row unless `limit`. 409 when it names a node with no table to read (not run yet, or a JSON output), 400 for other bad SQL |
| `GET /api/data/query` | the same as `?sql=...&limit=...&projects=a&projects=b`, which caches keep; with `If-None-Match`, 304 while nothing it read has changed |
| `GET /api/data-keys`, `POST /api/data-keys` | your keys (`?all=true`: every key, for an admin) / make one (`{name, projects}`; each a project you can open). `key` is in the answer once: only a hash is kept |
| `PATCH /api/data-keys/{id}`, `DELETE /api/data-keys/{id}` | rename it or replace its `projects` / revoke it (its maker, or an admin) |
| `GET /api/data-keys/usage` | every key on the hub with its use, for the admin page's **API keys**: requests today, in 7 days and over `days` (30 unless given, 90 at most), how many were queries and how many failed, by day; and the requests turned away for an unknown or revoked key (admins only) |

Keys are managed by a signed-in person (not with an agent token or a share
link) or the operator. They live beside the groups (the hub's
`.exuvia/hub.db`, or the shared `EXUVIA_DB`) and a hub export carries them.
For a browser app on another origin, add it to `EXUVIA_CORS_ORIGINS`.

## Embedding / using it inside another app

Everything the UI does is a plain HTTP call, so a host app can drive exuvia
headlessly or iframe the UI:

| Route | |
|---|---|
| `GET /api/project` | graph + per-node status, and every view with its state (`?params={...}` for one parameter set) |
| `GET /api/config` | `{ai_enabled, model, project, executor, scheduler, version}`: whether the agent has a model and which, the project's name, the executor's kind and the scheduler (`internal` or `external`) |
| `PATCH /api/project` | rename (`name`: one line, at most 100 characters; empty goes back to the id), set the timezone |
| `GET /api/params`, `PUT/DELETE /api/params/{name}` | run parameters and the values that have run |
| `GET /api/env` | the project's environment variables, the requests to set one and the proposed changes waiting for approval (`{variables: [{name, secret, value, readable, updated_at, updated_by}], requests: [{name, reason, origin, at}], changes: [{name, value, current, source?, reason, origin, at}]}`); a secret's `value` is always `null`, and `readable` is false for one the server cannot decrypt |
| `DELETE /api/env/requests/{name}` | dismiss a request to set `name` (the agent's `request_secret`); `GET /api/env` lists them under `requests` |
| `POST /api/env/changes/{name}`, `DELETE /api/env/changes/{name}` | approve (`{value}`: the proposed value you were shown; 409 when the proposal changed since, 404 when none waits) / decline a proposed change to a plain variable (the agent's `request_env`); `GET /api/env` lists them under `changes` |
| `PUT /api/env/{name}`, `DELETE /api/env/{name}` | set one (`{value, secret}`; secret by default) / remove one. The value is saved with `\n` line endings and no surrounding whitespace (one final newline when it has several lines), and a secret encrypted. Without `value` the saved one is kept, which makes a plain variable secret; a secret becomes plain only with a new value |
| `GET /api/packages` | the project's packages (from its `pyproject.toml`), what is installed, the install status and log, and agent requests waiting for approval |
| `POST /api/packages` | `{"add": [...], "remove": [...]}`: edit the list; a change that does not resolve is a 400 with uv's explanation and changes nothing. The install runs in the background (`packages` events) |
| `PUT /api/packages/manifest` | replace `pyproject.toml` (`{"text"}`) and install from it |
| `POST /api/packages/retry` | install the current list again after a failure |
| `POST /api/packages/requests/{id}/approve`, `DELETE /api/packages/requests/{id}` | install or dismiss what the agent asked for |
| `GET /api/npm` | the npm packages views may import (from the project's `package.json`) and the ones every view has |
| `POST /api/npm` | `{"add": [...], "remove": [...]}`: edit the list; each package added is checked on the CDN first, and one without a version is pinned. A package the CDN can't serve is a 400 and changes nothing |
| `GET /api/views/{name}/packages` | the npm modules a view imports, for the page to post into its frame: `entries` (import to module id), `modules` (module id to source), `errors` (import to why it could not be fetched) and `declared` |
| `GET/PUT/DELETE /api/nodes/{name}` | read / write / delete a node file. `GET` also answers the file's `source_hash`; a `PUT` with `base` (that hash) is refused with a 409 when the file is no longer what the edit started from, its `detail` saying what the file is now (`source`, `source_hash`) and the `revision` that saved it. Without `base` it writes whatever is there |
| `GET /api/files`, `GET/PUT/DELETE /api/files/lib/{path}.py` | list / read / write (`{"source", "base"}`) / delete shared helper modules; each answer names the nodes that import the file (`used_by`). `GET` and `PUT` also answer the file's `source_hash`; a `PUT` with `base` (that hash, or `""` for a file that was not there) is refused with the same 409 as a node's when the file is no longer what the edit started from. Without `base` it writes whatever is there. Paths outside `lib/`, other extensions and `..` are rejected (400) |
| `GET /api/docs`, `GET/PUT/DELETE /api/docs/{path}` | list (path, short name, title, size) / read / write (`{"source", "base"}`) / delete the project's documents: `README.md` and Markdown under `docs/`; `{path}` is the full path or short (`plan` is `docs/plan.md`). A write answers with `broken_links`, its `[[…]]` links that name nothing. `GET` and `PUT` also answer the document's `source_hash`; a `PUT` with `base` (that hash, or `""` for a document that was not there) is refused with the same 409 as a node's when the document is no longer what the edit started from, so a read → change → write can't overwrite a save made in between. Without `base` it writes whatever is there. Other paths are rejected (400) |
| `POST /api/docs-restore/{path}` | make a saved version (`{hash}`) of a document current again; brings back a deleted one |
| `GET /api/stages`, `PUT/DELETE /api/stages/{name}` | the graph's stages (see "The canvas") / create or change one (`{"nodes", "title", "description"}`; its nodes move out of any other stage) / remove one, keeping its nodes |
| `GET /api/views` | every view with its state (`?params=`), as in `/api/project` |
| `GET/PUT/DELETE /api/views/{name}` | one view with its parsed manifest and every file's source / create it or replace its `view.json` (body: the manifest) / delete the folder |
| `GET/PUT/DELETE /api/views/{name}/files/{path}` | read / write (`{"source"}`) / delete one file of a view (`App.tsx`, `components/Chart.tsx`). A picture, font, sound or 3D model's `source` is its bytes as a base64 `data:` URL. Paths outside the view folder, `..`, absolute paths and other extensions are rejected (400); writes return the view |
| `POST /api/views/{name}/restore` | make a saved version (`{path, hash}`) of one view file current again; brings back a deleted file or view |
| `GET /api/views/{name}/data/{node}` | `/api/nodes/{node}/data` for a view: 403 unless the view's `reads` lists `node` |
| `POST /api/views/{name}/refresh` | re-run the live nodes a view depends on, for `{params}` (see "Live nodes"); viewers may call it |
| `POST /api/views/{name}/report` | what the page saw rendering a version of the view: `{hash, phase, error, file, line}`, `phase` being `rendered`, `compile` or `runtime`; shown as `browser` in the view's entry until the view changes (see "Rendering a view") |
| `POST /api/views/{name}/log` | what one frame of a version of the view wrote to its console, a batch at a time: `{hash, render, entries}`, `render` an id the page makes up for the frame, each entry `{level, text, file, line, ms, phase}` with `level` one of `debug`, `log`, `info`, `warn`, `error`, `ms` since the frame loaded and `phase` (`compile` or `runtime`) on an error thrown rather than logged; at most 200 entries a request |
| `GET /api/views/{name}/log` | the console of the view's current version, from the frame heard from last: `{name, hash, state, browser, entries, more, at, renders}`, each entry with a `count` (the same line in a row), `more` the entries past the 300 a console holds |
| `POST /api/views/{name}/tasks/{id}/claim` | for the workbench: take a script the agent's `interact_view` wants replayed in the view (a `view_task` event on `/api/events` names it): `{id, view, steps, width, height, dark}` for the first page to ask, 409 for the others, 404 once nobody waits for it |
| `POST /api/views/{name}/tasks/{id}/result` | for the workbench: what the page that claimed a script made of it: `{steps, requests, console, dark}`, or `{error, console, dark}` when the view did not render |
| `POST /api/views/{name}/query` | `/api/query` for a view: only the nodes in its `reads` exist, and the connection cannot open other files (see "Rendering a view") |
| `GET /api/views/{name}/data/{node}/export`, `POST /api/views/{name}/query/export` | the two routes above as downloads, like `/api/nodes/{node}/export` and `/api/query/export` |
| `POST /api/nodes` | create from a template |
| `POST /api/nodes/{name}/run` | run a node; `{"wait": seconds}` waits and returns the same report the agent's `run_node` gets (status, error + log tail, or schema, rows and first rows; `running: true` if still going) |
| `POST /api/nodes/{name}/push` | upload a push node's output: Parquet or JSON as the body, `?params=` a JSON object, `?note=` a line for the log, `?cascade=false` to start nothing downstream (see [Push nodes](#push-nodes-data-from-someones-desktop)); `cascade` in the answer lists what it started, `up_to_date` and `already_running` what it left alone, as for `POST /api/cascade`; 422 when the data can't be read |
| `POST /api/cascade` | `{"nodes": [...], "params": {...}, "wait": seconds}`: run what is downstream of all the named nodes in one cascade, after pushing them with `?cascade=false`: `cascade` lists what it started, `up_to_date` what was already fresh, `already_running` what a run already going brings up to date (`{node: run id}`); with `wait`, reports as `POST /api/run` does |
| `POST /api/run` | bring the graph (or named nodes) up to date for a parameter set (`wait` as above: per-node status and each failure's error + log tail; `cached` names the run that made each output found current); `force: true` re-runs them even when fresh |
| `GET /api/guide` | the agent's instructions for this project (conventions, parameters, project notes) and its tools with their input schemas, for an outside agent writing nodes over HTTP. `topics` names its parts, `?topic=` returns one of them, and `brief` is the few lines an MCP client gets as it connects |
| `POST /api/tools/{name}` | run one of those tools with the body as its input, as the agent would: `{"ok", "text", ...}`. A failed tool or a rejected input is still a 200 with `ok: false` and `text` saying why; an unknown tool is a 404. `exuvia mcp --url` relays MCP tool calls here (see "MCP") |
| `POST /api/run-stale` | refresh everything stale |
| `POST/GET/DELETE /api/backfill` | replay a list or date range of parameter values |
| `GET /api/nodes/{name}/data` | a node's output (`?params=` or `?run_id=`, `?limit=`, `?offset=`): JSON rows, or an Arrow stream (see "Binary data"). JSON holds 200 rows unless `?limit=` says otherwise, 5,000 at most, with `total`, `limit` and `truncated` (more rows follow `offset`), and a `note` naming `/export` when they do. `?limit=` and `?offset=` read it a page at a time (with `?run_id=`, every page from the same run), as the Data tab does; for every row use `/export`. `?format=` answers as `/export` does. For a node with several outputs, `kind: "multi"` and its `parts`; `?part=` reads one |
| `GET /api/nodes/{name}/stats` | a table output's overview from its Parquet footers alone, no row read (`?params=`, `?run_id=`, `?part=` as for `/data`): `rows`, `files`, `row_groups`, `bytes` on disk, `uncompressed_bytes`, `compression`, `created_by`, and per column its `type`, `nulls`, `min`, `max` and `bytes`; a figure the writer did not record is `null`. What the Data tab shows over its rows: each column header's missing values, min and max, and the output's shape, missing values and size |
| `GET /api/nodes/{name}/export` | a node's whole output, every row, as a file to save (see "Downloads"): `?format=` `csv`, `xlsx`, `parquet` or `json` (`json` only, for a JSON output), or `zip` for every output of a node with several; `?params=`, `?run_id=` and `?part=` pick the output as for `/data`; `?filename=` names it |
| `GET/HEAD /api/artifacts/{node}/{artifact_id}.parquet` (or `.json`, `.zip`) | the stored file of one output, byte for byte, with `Range` support (see "Binary data") |
| `GET/HEAD /api/artifacts/{node}/{artifact_id}/{part}.parquet` (or `.json`) | one output of a node with several, as a file of its own |
| `GET /api/nodes/{name}/history` | the node's stored output per parameter set (with the `code_hash` each was computed with) |
| `GET /api/code/revisions` | saved versions of the code, newest first (`?node=` for one node, `?view=` for one view's files, deleted ones included, `?path=` for one file); each says how it was saved (`origin`), by whom (`author`, with `EXUVIA_AUTH=headers`) and whether it is current. `?after=<revision id>` instead pages through every revision oldest first from the one after it (`?after=` with no id: from the first; `limit` up to 1000), as `exuvia mirror` reads them |
| `GET /api/code/blobs/{hash}` | the text of one saved version (a view's picture or font: its `data:` URL) |
| `GET /api/code/tags` | every tag, newest first: `name`, `revision`, `message`, `author`, `created_at`, how many `files` it holds and how many of them differ from the code now (`changed_since`) |
| `POST /api/code/tags` | tag the code as it is now: `{"name", "message"}`, or an earlier save with `"revision"`; 409 when the name is taken |
| `GET /api/code/tags/{name}` | a tag and every file it holds beside the file now (`status`: `same`, `changed`, `deleted` or `added` since; `hash` is its version at the tag); `?path=` for one file's text at the tag |
| `DELETE /api/code/tags/{name}` | remove a tag; the code it named stays in the history |
| `GET /api/code/archive` | the project's code as a .zip (nodes, `lib/` helpers, views, `exuvia.json`, `pyproject.toml`, `uv.lock`, `package.json`; never `.env` or outputs); `?node=` for one node and the helpers it imports, `?view=` for one view |
| `POST /api/nodes/{name}/restore` | make a saved version (`{hash}`) current again; brings back a deleted node |
| `GET /api/runs/{run_id}/source` | the exact code a run executed |
| `POST /api/nodes/{name}/filter` | the SQL condition that keeps the rows `prompt` describes of a table output (`{prompt, part, params}`; `part` picks one output of a node with several): `{"where": ...}`, written by the configured model from the table's columns, first rows and the values of its text columns that have few, and checked against the table (asked once more with DuckDB's error when it does not run). Filter with it in `POST /api/query`: `select * from <node> where (<where>)`. 400 with no model configured, 422 when the request is not a filter or the condition does not run, 502 when the model fails or takes over a minute. For editors |
| `POST /api/query` | DuckDB SQL over all outputs (`{sql, limit, offset, params}`): JSON rows, or an Arrow stream (see "Binary data"). JSON holds 500 rows unless `limit` says otherwise, 5,000 at most, and says how it was cut: `limit` (the rows it was cut to) and `truncated` (more rows follow), with a `note` naming `/api/query/export` when they do. `offset` skips rows first, to read a result a page at a time; each page runs the query again, so give it an order that leaves no ties, and for the whole result use `/api/query/export`. It cannot open other files or the network (see "Execution model") |
| `GET /api/sql/tables`, `GET /api/sql/dictionary` | what the SQL editors complete: the tables `/api/query` reads (`?params=` JSON) with their columns, and DuckDB's functions (signatures and documentation), keywords and types |
| `GET /api/catalogs`, `GET /api/catalogs/{id}` | discovered data catalog plugins (bundled, `exuvia.catalogs` entry points, `EXUVIA_CATALOGS`, project `catalogs/*.json`) with readiness, missing env vars and attach snippets, and in the list `invalid`: the project's manifests that are not valid (`file`, `id`, `error`) (see [Data sources](#data-sources-public-catalogs-oauth-and-live-views)) |
| `GET /api/catalogs/{id}/browse` | strictly read-only live catalog explorer (`?schema=`, `?table=`, `?limit=20`, max 100): lists schemas, tables, or a bounded preview with column types, sample rows and `-- store: view` / materialized SQL snippets |
| `POST /api/catalogs/install`, `DELETE /api/catalogs/{id}` | install (`{"manifest": {...}}`) or remove a project-local declarative JSON catalog under `catalogs/<id>.json` (for editors) |
| `POST /api/query/export` | the whole result of `{sql, params, format, filename}` as a file to save, in `csv`, `xlsx`, `parquet` or `json` |
| `POST /api/nodes/{name}/schedule` | set, clear, pause or resume a schedule |
| `POST /api/schedule/tick` | evaluate schedules now (for external schedulers) |
| `GET /api/schedule` | when the graph runs by itself: `nodes` (each scheduled node, soonest first: `cron`, `source`, `paused`, `next`, `upcoming` fire times, `last` scheduled run, `cascades`), `live` (live nodes and the views that refresh them), `timezone` and `scheduler` |
| `GET /api/events` | SSE: graph changes, run status, live logs, scripts for an open workbench to replay in a view (`view_task`), and who is here (`presence`). With `?session=<id>` (the tab's own) the tab is here while the stream is open |
| `GET /api/presence`, `POST /api/presence` | who has the workbench open, on which node / say what this tab is on (`{session, node, editing}`; a viewer may), again every 30 s: a session not heard from for 90 s is off the list |
| `GET /api/me` | who the request is from: `{auth, user, tokens, host}`, `user` being `{id, user, email, method, uid, role}` (`id` the name records show, `uid` the user id) or null (in a hub, at `<url>/api/me`); `tokens`, whether people can make agent tokens and data keys here; `host`, what an app hosting the server adds (`home`, `actions`, `project_ids`: see "Hosting exuvia in another app") |
| `GET /api/users`, `PATCH /api/users/{id}` | the server's user list, for admins (`{role}` `admin`/`member`, `{disabled}`); in a hub, at `<url>/api/users` (see "Users and admins") |
| `POST /api/agent` | SSE: agent turn |
| `GET /api/agent` | saved conversations, latest first (`?limit=`): id, title, when, who started it, whether a turn is running |
| `GET/DELETE /api/agent/{session_id}`, `POST .../cancel` | saved transcript, clear it, stop a turn |

Requests that change code may send `X-Exuvia-Origin` (letters, digits, `-`,
`_`; e.g. `ui` or `mcp`) to label the revisions they create; otherwise they
are recorded as `api`. The workbench sends `ui` on every project request. With `EXUVIA_AUTH=headers` the signed-in person is
recorded as well: as `author` on each revision, and as `started_by` on each
run row (`/api/runs`, `/api/nodes/{name}/runs`, `/api/runs/{id}`), with
their user id beside each (`author_user`, `started_by_user`); all are null
for a caller with only the API token, a hand edit or a scheduled run.

### Binary data: Arrow and Parquet

The JSON answers of `/api/query` and `/api/nodes/{name}/data` are for
previews: values become text or floats, and at most 5,000 rows come back
(500 and 200 unless `limit` says otherwise). `truncated: true` in the
answer says more rows follow, and `limit` what it was cut to. A client that
wants the data itself has three other ways to read it: the two below, and
the downloads (`GET /api/nodes/{name}/export?format=parquet`,
`POST /api/query/export`; see "Downloads").

JSON previews and exports send `DECIMAL` values as strings, including
trailing zeros, so a JSON parser cannot round the digits. The preview's
`columns` still gives the type and scale, for example `DECIMAL(22,6)`.
MCP's `query_data` and `run_node` use the same strings. The run report
includes the output schema.

JSON previews and MCP tools return `TIMESTAMP_NS` columns as ISO 8601
strings with nine fractional digits, for example
`2024-06-01T07:00:00.123456790`. To keep the full precision, parse these
strings with a type that supports nanoseconds.

**Arrow stream.** Send `Accept: application/vnd.apache.arrow.stream` to either
route and the answer is an [Arrow IPC stream](https://arrow.apache.org/docs/format/Columnar.html#ipc-streaming-format):
typed columns, every row unless `limit` is given, written batch by batch.
Read it as it arrives: pass the response itself to the Arrow reader, not
the whole body once it has been read. For 2,000,000 rows (46 MB) that is
about 100 ms against 160–170 ms buffered, since the reader decodes each
batch while the next is still on its way.

```js
import { tableFromIPC } from "apache-arrow";

const res = await fetch("/api/query", {
  method: "POST",
  headers: { "Content-Type": "application/json", Accept: "application/vnd.apache.arrow.stream" },
  body: JSON.stringify({ sql: "select * from rolling_vol where ticker = 'AAPL'" }),
});
const table = await tableFromIPC(res); // reads the body as it streams; not res.arrayBuffer()
JSON.parse(table.schema.metadata.get("exuvia")); // { columns: [{ name, type }] }
```

In Python, `pyarrow` reads a response straight off the socket, with nothing
but the standard library to fetch it (with `requests`, pass `stream=True`
and read `r.raw`). The same works for the [data API](#data-api-read-only-keys-for-your-own-apps) with a data
key:

```python
import json, urllib.request
import pyarrow as pa

req = urllib.request.Request(
    "https://exuvia.example.com/api/data/query",
    data=json.dumps({"sql": "select * from market.ticks"}).encode(),
    headers={"Content-Type": "application/json", "Accept": "application/vnd.apache.arrow.stream",
             "Authorization": f"Bearer {key}"},
)
with urllib.request.urlopen(req) as res:
    table = pa.ipc.open_stream(res).read_all()  # or iterate it, batch by batch
df = table.to_pandas()
```

- The schema metadata key `exuvia` holds, as JSON, what the JSON answer has
  besides the rows: `columns` (names and DuckDB types) and, for a node's
  output, `kind`, `total`, `run_id`, `run_params` and `finished_at`.
- A statement that fails is answered with the usual `400` JSON error. One
  that fails after its first batch has been sent ends the stream early, which
  an Arrow reader reports as a truncated stream.
- On `/api/nodes/{name}/data`, an output that is not a table (a JSON value,
  or no output yet) is answered as JSON whatever `Accept` says, so send
  `Accept: application/vnd.apache.arrow.stream, application/json` and look at
  the response's `Content-Type`.
- Buffers are not compressed, so any Arrow library can read the stream.
  Native DuckDB `GEOMETRY` columns keep their `geoarrow.wkb` Arrow extension
  metadata for GeoArrow readers (deck.gl, Lonboard, GeoPandas).

**GeoJSON and spatial SQL.** Send `Accept: application/geo+json` to
`/api/nodes/{name}/data`, `/api/query`, `/api/data/projects/{project}/nodes/{node}`,
or `GET`/`POST /api/data/query` (or pass `?format=geojson` on `/export`) to
stream an RFC 7946 `FeatureCollection` directly to MapLibre GL, Leaflet, or
QGIS. Exuvia auto-detects a native DuckDB `GEOMETRY` column, a GeoJSON text
column (`geometry`, `geom`, `geojson`), or numeric `lon`/`lat` coordinate pairs
(override with `?geometry=<col>` or `"geometry"` in the query JSON). Plain JSON
responses also decode `GEOMETRY` columns into GeoJSON geometry objects instead
of raw WKB bytes.

DuckDB spatial `ST_*` functions (`ST_Intersects`, `ST_MakeEnvelope`,
`ST_SimplifyPreserveTopology`, `ST_Centroid`, `ST_Distance`, `ST_AsGeoJSON`)
load automatically on demand inside read-only query sandboxes while GDAL file
readers (`ST_Read*`) stay blocked (set `EXUVIA_DUCKDB_SPATIAL=off` to disable).
See `examples/nyc_taxi` for a complete tutorial with 2.96M NYC Yellow Taxi
trips, 260 WGS84 taxi zone polygons, an offline workbench choropleth view, and
a standalone MapLibre GL app.

```bash
curl -G https://exuvia.example.com/api/data/query \
  -H "Authorization: Bearer exd_..." \
  -H "Accept: application/geo+json" \
  --data-urlencode 'sql=SELECT location_id, zone, pickups, geom FROM "nyc_taxi".zone_stats WHERE ST_Intersects(geom, ST_MakeEnvelope(-74.01, 40.74, -73.96, 40.78))'
```

**The stored file.** Every output is a file named after its content:
`artifact_id` in `/api/project` and `/api/nodes/{name}/history`, with
`output_kind` / `kind` saying whether it is a table (`.parquet`), a JSON
value (`.json`) or several outputs (`.zip`, `multi`; each one is also served
on its own as `/api/artifacts/{node}/{artifact_id}/{part}.parquet` or
`.json`). `GET /api/artifacts/{node}/{artifact_id}.parquet` returns
that file as it is stored, downloading it from `EXUVIA_ARTIFACT_STORE` first
when this process does not have it. A partitioned node's output is several
files: `GET /api/nodes/{name}/partitions` lists them, each served the same way
(see [Partitioned nodes](#partitioned-nodes-a-history-that-grows-each-run)).

- The answer for a given URL never changes, so it is sent with
  `Cache-Control: private, max-age=31536000, immutable` and the artifact id
  as its `ETag`.
- `Range` requests are honoured (`206`, `Accept-Ranges: bytes`) and `HEAD`
  gives the size, which is all a Parquet reader that fetches only the footer
  and the columns it needs (DuckDB, DuckDB-Wasm, pyarrow) asks for.
- Outputs of earlier runs and other parameter sets stay readable for as long
  as the project exists; an id no successful run produced is a `404`.

Set `EXUVIA_CORS_ORIGINS` for cross-origin hosts. `exuvia.connectors.lobster`
queries the Lobster lake from any node (`LOBSTER_API` for the base URL;
`LOBSTER_TOKEN` is sent as a bearer token when set and omitted otherwise, for
hosts that attach credentials at the network edge).

## Contributing

This section is for working on exuvia itself: everything in it runs from a
clone. [mise](https://mise.jdx.dev/) supplies the tools (uv, Python, bun,
actionlint) from `mise.toml`.

```bash
git clone https://github.com/rlancer/exuvia
cd exuvia
mise run sync      # uv sync + bun install
mise run ui-dev    # Vite on :5180 proxying /api → :7420
mise run demo      # ui-build if needed, then exuvia serve examples/markets
mise run ui-build  # bundle the UI and the views runtime into exuvia/static
mise run ui-typecheck # tsc over the UI (CI's `bun run build` runs it too)
mise run test
mise run ui-test   # views runtime unit tests (Vitest)
mise run e2e       # build the container image and drive a hub in it over HTTP
mise run e2e-email # a node's email with a chart and a view's picture, through a hub, Chrome and a mail catcher
mise run agent-e2e # hand the setup prompt to a coding agent and check its work
mise run lint-actions # actionlint + shellcheck over .github/workflows
mise run site-dev   # the website on :4380
mise run site-build # typecheck + static build into site/dist
```

The UI and the website use [bun](https://bun.sh/) and no Node: `bun install`
installs from `bun.lock`, and `bun run <script>` runs Vite, Vitest, Astro and
wrangler on bun itself (each folder's `bunfig.toml`). Run a package binary
as `bun run <bin>`, not `bunx`, which would pick up a Node on PATH, and the
UI tests as `bun run test`: plain `bun test` is bun's own test runner. The
one step on Node is `wrangler dev` (`mise run site-cf-dev`), whose local
Workers runtime does not start under bun; mise installs Node for that task
alone.

`sync`, `ui-build` and `demo` run `scripts/dev.py`, which makes a fresh git
worktree ready in seconds. It keeps uv's and bun's package caches in the
clone's git dir (`.git/exuvia-cache/`), on the same drive as every worktree,
so installs hardlink packages instead of copying them. It also keeps the
built UI keyed on the content of `ui/` (uncommitted edits included), so a
worktree that hasn't changed the UI copies the build in instead of running
Vite. A build skips `tsc` and runs both Vite builds at once; `cd ui && bun
run build` is the full build with the typecheck, as CI runs it.
`.claude/launch.json` starts `demo` and `ui-dev` from an agent's browser pane.

The views runtime is a second build (`ui/vite.runtime.config.ts`): one
self-contained script, because the page hands it to the frame as text and
the frame loads nothing itself. `exuvia serve` (and every hub project) serves
it at `/api/view-runtime/runtime.js`, so a page that embeds a headless exuvia
gets the runtime matching the server it talks to. Build once before using
views from the dev server.

### Testing the setup prompt with an agent

`tests/e2e/agent_setup_e2e.py` checks that a coding agent can get from
nothing to a working analysis with only the prompt under
[Set up with your agent](#set-up-with-your-agent), read from this README.
The prompt has the agent fetch its steps from the docs site; the harness
serves this README's copy of them on localhost instead, so a run tests the
steps in the checkout (`--live-steps` lets the agent fetch the site's). It runs two headless sessions in an empty folder: the setup prompt, then a
new session asked for a small analysis, so the MCP server the agent added
is the one it uses. It checks that the project, the workbench, the `exuvia`
MCP entry and the `hello` run exist, then that the analysis nodes were added,
ran fresh, and ran through MCP. The default agent is the Grok Build CLI
(`agent` or `grok`) with `grok-4.5`:

```bash
mise run agent-e2e                                        # exuvia from PyPI
mise exec -- python tests/e2e/agent_setup_e2e.py --source local   # this checkout
mise exec -- python tests/e2e/agent_setup_e2e.py --model grok-4.7 --phase setup
```

`--cold-analysis` stops the workbench before the second session, so the agent
has to start it, prompted only by what the MCP tools answer.

`--source local` builds a wheel of the checkout, versioned above the latest
release, and points uv at it, so the agent's plain `uvx exuvia` commands run
the code under test. Each run starts uv with an empty cache, as a new user
has (`--warm-cache` uses yours). The agent's user-level MCP config
(`~/.grok/config.toml`) is saved first and restored afterwards. Transcripts and `report.json` are
kept in a `-logs` folder next to the work folder. When a run fails, fix the
prompt or exuvia rather than the agent's instructions.

### Building the image

Releases publish the image (see Releasing), so you only build one to try a
change to it:

```bash
docker build -t exuvia:local .
EXUVIA_IMAGE=exuvia:local EXUVIA_API_TOKEN=change-me docker compose -f deploy/compose.yaml up -d
```

Swarm and Kubernetes nodes pull their image from a registry, so push the
build to one they can reach, then set `EXUVIA_IMAGE` or the Deployment's
`image` to it.

`mise run e2e` (`tests/e2e/container_e2e.py`, standard library only) builds
the `Dockerfile` image, starts it as `exuvia hub /data`, and works through it
over HTTP: a project from the `examples/markets` template, every node run,
an output and its Parquet artifact read, the views runtime fetched, and a
second project written node by node and deleted. It uses podman when it is
on PATH and docker otherwise (`CONTAINER_ENGINE` picks one); on Windows and
macOS start the podman VM first (`podman machine init` once, then
`podman machine start`). The container is always removed, and its logs are
printed when a step fails. With `E2E_URL` (and `E2E_TOKEN`) it tests a hub
that is already running instead, uploading the example over HTTP and deleting
what it created. CI runs it with docker in the `container` job, against the
image itself and against the `deploy/` recipes brought up with Compose, as a
Swarm stack and on a kind cluster. `pytest` does not collect it. To check
a deployment of your own:
`E2E_URL=http://localhost:7420 E2E_TOKEN=change-me python tests/e2e/container_e2e.py`
creates two projects, runs the example graph, checks the outputs and deletes
both again.

`mise run e2e-email` (`tests/e2e/email_e2e.py`) checks what a node emails,
pictures and all, through real parts: a hub with sign-in on, a headless
Chrome (`chromedp/headless-shell`, as in `deploy/compose.yaml`) and a mail
catcher (Mailpit), each in a container on one network. A node added to the
markets project emails a chart and the `vol_board` view with `picture=True`;
run over the API as a signed-in person, it sends them its test copy, which
the script reads back from Mailpit: two inline pictures the HTML shows (the
whole view, and the chart the browser drew), the run's log, and the share
link the browser used gone again. `E2E_LOCAL=1` runs the hub from this
checkout instead of building the image; `E2E_OUT=<folder>` keeps the email
as `email.eml` to open in a mail app. CI does not run it on its own: start
the "E2E: email" workflow from the Actions tab when a change needs it.

### Testing object storage against Google Cloud Storage

The unit suite exercises `EXUVIA_ARTIFACT_STORE` against an in-process loopback
S3 server (`tests/test_s3_direct_read.py`, `tests/test_storage.py`). To check
changes to uploads, SigV4 signing, direct DuckDB `httpfs` Parquet reads, or
`POST /api/storage/verify` against a real HTTPS object store, Google Cloud
Storage's S3-compatible XML API (`https://storage.googleapis.com`) works with a
disposable regional bucket and a bucket-scoped service account HMAC key (cost is
negligible, under $0.01 / within the `us-central1` Always Free tier when torn
down right after).

Prerequisites: a GCP project with billing, `storage.googleapis.com`, and
`iam.googleapis.com` enabled.

**Create an isolated temporary bucket and HMAC key:**

```bash
PROJECT_ID="<your-gcp-project>"
RAND="$(python3 -c 'import secrets; print(secrets.token_hex(4))')"
BUCKET="exuvia-smoke-${RAND}"
SA_NAME="exuvia-smoke-${RAND}"
SA_EMAIL="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"

gcloud storage buckets create "gs://${BUCKET}" \
  --project="${PROJECT_ID}" --billing-project="${PROJECT_ID}" \
  --location=us-central1 --uniform-bucket-level-access \
  --public-access-prevention --soft-delete-duration=0 --quiet

gcloud iam service-accounts create "${SA_NAME}" \
  --project="${PROJECT_ID}" --billing-project="${PROJECT_ID}" \
  --display-name="Temporary Exuvia GCS smoke test" --quiet

# Grant objectAdmin only on the temporary bucket (never project-wide).
# Retry briefly: newly created service accounts can take 5-15s to propagate.
gcloud storage buckets add-iam-policy-binding "gs://${BUCKET}" \
  --project="${PROJECT_ID}" --billing-project="${PROJECT_ID}" \
  --member="serviceAccount:${SA_EMAIL}" \
  --role="roles/storage.objectAdmin" --quiet

# Keep the secret in a 0600 temp file or memory only; never print or commit it.
HMAC_FILE="$(mktemp)" && chmod 600 "$HMAC_FILE"
gcloud storage hmac create "${SA_EMAIL}" \
  --project="${PROJECT_ID}" --billing-project="${PROJECT_ID}" \
  --format=json --quiet > "$HMAC_FILE"
ACCESS_ID="$(jq -r '.metadata.accessId' "$HMAC_FILE")"
SECRET_KEY="$(jq -r '.secret' "$HMAC_FILE")"
rm -f "$HMAC_FILE"
sleep 10  # allow IAM + HMAC key propagation before sending S3 requests
```

**Point exuvia at GCS:**

```bash
EXUVIA_ARTIFACT_STORE="s3://${BUCKET}/exuvia-smoke" \
EXUVIA_S3_ENDPOINT="https://storage.googleapis.com" \
EXUVIA_S3_REGION="auto" \
EXUVIA_S3_ADDRESSING="path" \
AWS_ACCESS_KEY_ID="${ACCESS_ID}" \
AWS_SECRET_ACCESS_KEY="${SECRET_KEY}" \
uv run exuvia serve /tmp/smoke-project
```

**What to exercise:**

- **Direct DuckDB `httpfs` Parquet reads:** run a table node, delete its local
  `.parquet` copy, run `POST /api/query` twice (and concurrently), and check
  that the local file is not re-downloaded and `/api/storage` reports
  `memory_cache.direct_s3: true` and `memory_cache.duckdb.remote_bytes > 0`.
- **Single-GET JSON memory cache:** run a JSON node, delete its local `.json`,
  read `/api/nodes/<name>/data` twice, and verify no local file is staged.
- **Multi-output manifest + independent parts:** run a dict-returning node,
  delete its local manifest and `parts/`, query a JSON part and a Parquet part
  directly, download `/api/artifacts/<node>/<artifact_id>.zip`, and verify
  `/api/storage` counts the manifest plus all materialized `parts/` files.
- **Partitioned outputs:** run a `partition_by` node, delete its local chunks,
  and verify both partition-filtered previews (`?partitions=...`) and SQL
  queries read directly from GCS.
- **Downstream download & `trim_cache`:** delete an upstream `.parquet`, run a
  downstream node to exercise ranged-GET + SHA-256 verification, backdate local
  mtimes past the 15-minute grace window, and run `trim_cache()`.
- **Remote verification:** call `POST /api/storage/verify` (expects `missing == 0`),
  delete one object in GCS, and re-verify (expects `missing == 1`).

**Practical gotchas:**

- Use a random suffix for the service account name; GCP IAM keeps deleted
  service account names in a soft-delete cooldown so reusing a fixed name right
  away fails.
- Pass `--soft-delete-duration=0` on the temporary bucket so deleted test
  objects do not linger or incur retention charges.
- If your shell exports `EXUVIA_API_TOKEN` for another hub, unset it (or pass
  the bearer header) when running local `TestClient` scripts, or requests will
  return `401 unauthorized`.

**Tear down everything (wrap in `trap cleanup EXIT` when scripting):**

```bash
gcloud storage rm --recursive "gs://${BUCKET}/" \
  --project="${PROJECT_ID}" --billing-project="${PROJECT_ID}" --quiet

# GCS requires deactivating an HMAC key before deleting it.
gcloud storage hmac update "${ACCESS_ID}" --deactivate \
  --project="${PROJECT_ID}" --billing-project="${PROJECT_ID}" --quiet
gcloud storage hmac delete "${ACCESS_ID}" \
  --project="${PROJECT_ID}" --billing-project="${PROJECT_ID}" --quiet

gcloud iam service-accounts delete "${SA_EMAIL}" \
  --project="${PROJECT_ID}" --billing-project="${PROJECT_ID}" --quiet
```

Verify nothing remains with `gcloud storage buckets list`, `gcloud storage hmac list`,
and `gcloud iam service-accounts list`.

### The website

The website (`site/`, Astro) is a landing page plus a docs portal. The docs
pages are built from the `## ` sections of this README, so there is one copy
of the reference: `site/src/lib/docs.ts` maps each section to a page, and the
site build fails when a section is added, renamed or removed without
updating that map. The getting-started tutorial is the one hand-written page
(`site/src/docs/getting-started.md`), and the Videos page is written from the
list of videos in `site/src/lib/videos.ts`. The words in bold that open a
paragraph or a list item become a place on the page, in its outline and in the
search, and the quoted name of another section (`see "Keys"`) becomes a link to
it. The links between pages are the graph on the docs' front page
(`site/src/components/DocsMap.astro`) and the lineage under each page. `/brand/` is the brand page: the name,
the mark, the colours, the type, the animals and every social card, all read
from the code that draws them (`site/src/lib/brand.ts`). The app wears the
same brand: `ui/src/brand.test.ts` fails when its mark (`ui/src/mark.ts`),
its accent or its dark theme's colours (`ui/src/theme/brand.ts`) stop matching the site's. Every page names a
social card, a PNG in `site/public/og/` listed in `site/src/lib/cards.ts`: the
animals for the home page, the brand page, the docs' front page and each group
of docs pages, a part of a screenshot for each product page, and the app itself
for each live example. The build fails when a page's card is missing.
`site/tools/capture.mjs` retakes the product screenshots
(`site/src/assets/shots/`) from a running `exuvia serve` of the example
project, a scratch `exuvia hub` and the getting-started project. The ones on
the product pages (`show-*.png`) are of `examples/world_soccer`
(`showcase`), the short loops that play over the example cards
(`site/src/assets/loops/`) are filmed from the live apps (`loops`), and the
social cards and the tutorials' posters (`site/src/assets/videos/`) are
photographed from the site's own `/card/` pages, which exist only under
`astro dev` (`cards`). A page shows the part of a screenshot it talks about, at
a size that can be read, and the whole of it on a click
(`site/src/components/Shot.astro`): each crop is a box in the app's own pixels,
with one for phones beside it, so a retaken screenshot whose layout moved needs
its crops looked at again (`DOCS_CROPS` in `site/src/lib/shots.ts` for the docs,
beside the picture's name everywhere else). The docs pages show those screenshots without the
README holding any: `FIGURES` in `site/src/lib/docs.ts` places each one after
a paragraph of a section, and the build fails when that paragraph or the
picture is gone. The dots of the landing page's hero are the live apps' own data:
`site/tools/clouds.py` makes them from what the apps publish, and the deploy
from `main` runs it again. The story under the hero
(`site/src/components/Story.astro`, played by `site/src/lib/story.ts`) is one
question that the built-in agent was asked on `examples/world_soccer`: the
file it wrote is `site/src/assets/number_one_days.sql`, and
`uv run python site/tools/story.py` makes the numbers
(`site/src/assets/story.json`) with the example's own nodes. Behind every page but the docs is one canvas in the
same dots of light (`site/src/components/Sea.astro`, `site/src/lib/lights.ts`):
the water, the sea floor, and a figure wherever a page has an empty box marked
`data-figure`. The animals on the site are low-poly models built in code
(`site/src/lib/poly.ts`), with no image or model files. The site is static (`site/dist`). It is built for the
root of its host unless `SITE_BASE` (for example `/exuvia`) names a sub-path
to serve it from; every link, asset and the search index follow that base.
`SITE_URL` (the origin only) makes the canonical and social-card URLs
absolute.
The public site is https://exuvia.run/: the `exuvia-site`
Cloudflare Worker (static assets from `site/dist`, `site/wrangler.jsonc`)
on that custom domain, and on www.exuvia.run. Its old address,
exuvia.lobster.mp, redirects there (the `exuvia-redirect` Worker,
`site/redirect/`). `.github/workflows/deploy-site.yml` builds the site on
every push that touches `site/` or this README: `main` deploys both to
production, other branches upload a preview version whose workers.dev URL is
in the job summary. By hand, with `wrangler login` done: `mise run
site-deploy`, or `mise run site-cf-dev` to serve the build locally with
wrangler (http://localhost:8787/).

### Layout

```
exuvia/
  __init__.py   what a node calls: node, param, partitions, post, email, chart, image, table, push, push_many
  cli.py        the `exuvia` command; envcli.py (`exuvia env`), toolcli.py (`exuvia tool`), setupcli.py (`exuvia setup`; setup_skill.py is the skill of `--cli`), mirror.py (`exuvia mirror`)
  project.py    static graph discovery (ast / SQL identifiers), view manifests, stages
  workspace.py  control plane: freshness, run orchestration, cascade, scheduler, watcher
  revisions.py  the workspace's code history: saved versions of a project's files, tags, restores
  views.py      the workspace's views: their state, what browsers report, scripts replayed in them, their files
  node_outputs.py  the workspace's stored outputs: their files, partition commits, preview, stats, SQL over them
  executor.py   Executor interface: LocalExecutor (warm pool) + RemoteExecutor (HTTP client)
  executor_service.py  `exuvia executor` HTTP service
  pool.py       pre-warmed single-use worker processes
  runner.py     per-node subprocess entry point
  desktop.py    `exuvia runner`: runs_on nodes on someone's machine; runners.py is the hub's half
  pushing.py    push nodes: outputs uploaded from another machine (`exuvia push`, exuvia.push)
  partitioned.py, keys.py, attach.py  partitioned outputs, unique keys, databases a SQL node attaches
  artifacts.py  where outputs are kept (local disk or an S3 bucket); storage.py says what is on disk
  outputs.py    the DuckDB sandbox SQL over outputs runs in; sqlcatalog.py, tablestats.py, exports.py, arrowstream.py
  store.py      run history, schedules, agent sessions, code revisions; db.py is the SQLite / Postgres adapter
  timeline.py   what nodes publish with exuvia.post
  mail.py       email through an SMTP relay: sharing, access requests, failed runs, exuvia.email
  render.py     pictures of views and charts, drawn by a headless Chrome over CDP
  notify.py     the failure webhook
  packages.py, npm.py  a project's Python packages and its views' npm packages
  envvars.py    a project's environment variables and encrypted secrets
  presence.py   who has the workbench open, and on which node
  hub.py        many projects behind one server; sharing.py, groups.py, activity.py, apphosts.py (views at their own hostnames)
  dataapi.py    the hub's read-only data API; datakeys.py its keys
  auth.py       who a request is from (EXUVIA_AUTH=headers: a sign-in proxy's headers)
  users.py      the user list: everyone who signed in, their identities, roles and disabled accounts
  hosting.py    settings for an app that hosts exuvia: sharing and tokens off, a link home, its project actions, generated ids
  admin.py      what the hub's admin page shows about the server's settings
  agent.py      agent tools + provider-neutral tool loop; report.py is how a finished run reads to it
  guide.py      how exuvia works, as the agent and MCP clients read it: whole, by topic, in short; the compact tool list
  agent_mcp.py  outside MCP servers for the built-in agent
  mcp_server.py the agent's tools over MCP (`exuvia mcp`); mcp_http.py serves them at /mcp
  llm.py        model providers: Anthropic, OpenAI-compatible (OpenRouter / Portkey / DeepSeek), and llm.complete and llm.run_tools for nodes
  rowfilter.py  a table's filter from a prompt: the model writes the SQL condition, checked against the table
  docs.py, about.py, feedback.py  the agent's `docs`, `version` and `report_issue`
  server.py     FastAPI routes + SSE + static UI; serving.py runs it under uvicorn
  routes_*.py   server.py's routes by area: routes_project (settings, code), _runs, _data (outputs, SQL), _views (and the timeline), _auth (sign-in), _agent_mcp, _runners, _hub, _sharing (and groups), _apps (app hosts); routes_base what they share
  connectors/   data-source helpers nodes can import
ui/             React + Astryx (components) + StyleX (styles) + React Flow + CodeMirror + Vega-Lite; ui/AGENTS.md says how it is built
ui/src/views/   views runtime (sandboxed iframe), its postMessage protocol and the page's side of it
examples/       demo projects
site/           the website: landing page + docs portal (Astro, static)
tests/          pytest; tests/e2e/ the container, email and agent-setup checks
deploy/         Compose, Swarm and Kubernetes recipes
```

### Releasing

Nobody bumps a version. The package's version is its latest `v*` git tag
(hatch-vcs), and every push to `main` that changes the package (`exuvia/`,
`ui/`, `pyproject.toml`, `uv.lock`, the Dockerfile) is released as the next
patch version by `.github/workflows/release.yml`. It waits for CI
(`ci.yml`) to pass on the merged commit, tags it and starts two workflows on
that tag:

- `publish.yml` builds exactly the tag's version, bundles the UI into the
  wheel and publishes to PyPI. It uses trusted publishing, so no
  token is stored anywhere.
- `image.yml` builds the container image for linux/amd64 and linux/arm64,
  with the tag's version passed in as `EXUVIA_VERSION`, and pushes it to
  `ghcr.io/rlancer/exuvia` as `<version>`, `<major>.<minor>` and `latest`.

Neither runs the tests again: the tag lands only on a commit whose full CI
run passed on `main`. A commit whose CI fails (or is cancelled by a newer
push) is not released; its changes go out with the next commit that passes,
or with this one once its failed CI run is re-run and passes.

A push that changes only docs, tests, the site or CI releases nothing. A
label on the pull request changes the bump: `release:minor` (0.3.1 → 0.4.0),
`release:major` (0.3.1 → 1.0.0) or `release:skip` (nothing now; the change
goes out with the next release). Actions → Release → Run workflow releases
`main` as it is, with the bump you pick.

Between releases, a checkout reports a development version such as
`0.3.2.dev4+g1a2b3c4`, and a build without git history (a plain
`docker build`) reports `0.0.0`. Pushing a `vX.Y.Z` tag by hand still
starts both workflows, and each can be started on an existing tag from the
Actions tab. A version cannot be released twice: `v*` tags cannot be moved
or deleted, and PyPI refuses a version it already has, so a bad release is
fixed by the next version.

Publish and Image run side by side, so one can fail after the other has
published: the version is then on GHCR and not on PyPI, or the other way
round. Finish it on the same tag rather than waiting for the next version:
open the failed run (Actions → Publish or Image, the run for that tag) and
press Re-run failed jobs, or `gh run rerun <run id> --failed`. If the
workflow never started on the tag, start it there:
`gh workflow run publish.yml --ref v<version>` (or `image.yml`).

GHCR creates a new package as private. After the first image is pushed, set
the package to public once (package settings → Change visibility).

## Status

Prototype. Not yet: SAML sign-in or syncing groups from OIDC claims (native OIDC
sign-in works, and sign-in proxy headers still work too), sharing one project with
several groups (a project is in at most one), executor autoscaling, non-Python
runtimes, reading secrets from an external secret manager (Vault, a cloud's).

Found a bug, or something missing? Open an issue at
[github.com/rlancer/exuvia/issues](https://github.com/rlancer/exuvia/issues). Your agent can draft one
for you with `report_issue` (see "MCP").

## License

Apache-2.0
