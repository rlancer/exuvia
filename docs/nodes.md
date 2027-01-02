# Nodes

One file in `nodes/` = one node, in Python or SQL. The file name is the node name.
To read some real ones, open the project behind a live app: ten nodes that
[score banks' inflation forecasts](https://exuvia.run/demos/inflation-forecast/workbench/), or the SQL of
[The Sloppies](https://slop.exuvia.run/workbench/).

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
| `memory_mb`, `cpu_seconds` | the memory and CPU time a run may use before it is stopped (default `EXUVIA_RUN_MEMORY_MB`, `EXUVIA_RUN_CPU_SECONDS`: no limit) | Execution model |
| `live` | re-run when a view that reads it opens (`true`, or the seconds an output stays recent enough not to) | Live nodes |
| `chart` | a Vega-Lite spec drawn over the output (below) | here |
| `tags` | labels (SQL: comma-separated) the command menu finds the node by | The command menu |
| `partition_by` | each run adds rows instead of replacing the output | Partitioned nodes |
| `key`, `on_duplicate`, `merge` | a key no two rows share, what to do when they do, and updating rows by it | Keys, Partitioned nodes |
| `runs_on` | run on a desktop runner with this label | Runners |
| `publish` | after each new output, write it to a table in a lake or warehouse (`"lake:options.ohlc"`) | Publishing |
| `push`, `schema` | Python only: the output is uploaded, never computed; optional table `schema` check | [Push nodes](push-nodes.md) |
| `files` | Python only: a folder of uploaded PDFs, spreadsheets and documents (`files=True`) | [Files](files.md) |
| `editable`, `rows_from`, `apply`, `agents` | Python only: a table people (and optionally agents) fill in, in the workbench or inside a view | [Editable tables](editable-tables.md) |
| `search` | declarative BM25/phrase full-text search index over text columns | [Document search and RAG](document-search.md), [Views](views.md) |
| `attach` | SQL only: another database or data catalog to read (`-- attach: name = source`) | [Attach](attach.md), [Data sources](data-sources.md) |
| `store` | SQL only: `parquet` (default) or `view` to bypass full storage and push filters into attached catalogs | [Data sources](data-sources.md) |
| `connection` | SQL only, a PostgreSQL, Oracle or ClickHouse query run by the hub (`-- connection: warehouse`) | [Project grants for secrets and databases](hub.md#project-grants-for-secrets-and-databases) |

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
as a view fetches nothing. The workbench sets the chart's background, text
and axes for light and dark mode, so leave out `background` and fixed axis
or text colours. A node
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
one place. Down its left are uploaded **Files** (folders, see
[Files](files.md)), the graph's **Tables** (with their state and row
count), **Public data** and **Connections & OAuth** (external catalogs and
OAuth accounts; `#sources`, see
[Data sources](data-sources.md)), and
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

**Versioned source files.** A Python node can attach raw source files of any
type (PDF, Word, Excel, CSV, PowerPoint, EML, Outlook `.msg`, images, or
arbitrary binaries) with `exuvia.attach_file(data_or_path, filename=..., media_type=...)`
(alias `exuvia.file(...)`). The returned `SourceFile` carries an opaque
`exf_...` id (use `sf.id` in table columns or return `sf` in JSON outputs).
Files are stored byte-for-byte on run success, versioned with the run, and
rendered safely in views with `<DocumentViewer />` (see
[Views](views.md#versioned-source-files)).

A downstream Python node can read files attached to its declared upstream
inputs (including files uploaded to a push node) with `exuvia.open_file(ref)`
(returns a seekable binary file object usable as a context manager) or
`exuvia.read_file(ref)` (returns `bytes`). Both accept either an `exf_...` id
string or a `SourceFile` / dict containing `"id"` or `"$exuvia_file"`, and
refuse files from nodes that are not declared inputs or that have been
superseded or expired:

```python
@exuvia.node()
def extracted_text(documents):
    from pypdf import PdfReader

    rows = []
    for row in documents.itertuples():
        with exuvia.open_file(row.file_id) as f:
            text = "\n".join(page.extract_text() or "" for page in PdfReader(f).pages)
        rows.append({"file_id": row.file_id, "text": text})
    return pd.DataFrame(rows)
```

**Other Python runtime APIs.** Besides files, nodes can save incremental
partitions mid-run with [`exuvia.save()`](partitioned-nodes.md), keep run-to-run
state with [`exuvia.state()`](state.md), report progress with
[`exuvia.progress()`](progress.md), post to the [timeline](timeline.md) with
`exuvia.post()`, send [emails](node-email.md) with `exuvia.email()`, call
models and search/check web pages with [`exuvia.llm` and `exuvia.web`](agent.md)
(see also [Deep research](deep-research.md)), and declare interactive
server-side view actions with `@exuvia.action`
([Views](views.md#who-is-looking-and-what-a-view-can-ask-for)).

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
the workbench's **Code** tab (below) to edit it and see which nodes use it.
Besides `nodes/`, the API and the agent can write `lib/**/*.py`, view folders
under `views/`, `README.md` and `docs/**/*.md`, `pyproject.toml`,
`package.json`, `exuvia.json`, and project catalogs under `catalogs/`.

The workbench's side panel has three tabs: **Agent**, **Code**
and **History**. (The project's packages, data sources, environment,
schedule and storage are on its **Settings** page, `#settings`: the gear in
the top bar.) **Code** shows those files as one tree: `nodes/`, `lib/` and
each view's folder under `views/`, with each node's and view's state, below
the README and the project's lists of packages (`pyproject.toml` and
`package.json`, where it has them). It only
finds files; picking one opens it where it is edited. A node file selects the
node on the graph and opens the inspector's Code tab, a view file opens that
view's Code tab, and a helper opens in an editor in place of the graph, with
the nodes that import it and its saved versions. A list of packages opens the
**Packages** dialog (see "Packages"), or its text for someone who can't edit
the project. A helper's address is
`#files/lib/stats.py`, and `#files/<path>` opens a node's, a view's or a
helper's file, or a document, from a link. The chat keeps running while another tab is showing; a dot on the
Agent tab means it has something new.
