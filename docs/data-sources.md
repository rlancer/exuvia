# Data sources: public catalogs, OAuth and live views

External datasets and connected accounts live in one place inside the
project's **Data** tab, alongside the tables the graph builds and your saved
queries:

- **Public data** (`Data → Public data`) holds zero-credential data catalogs
  ready to browse and query immediately: **Public S3 & Open Data**
  (`public_s3`), **Hugging Face Datasets** (`huggingface`), and any custom
  declarative JSON catalog with `"auth": "none"`.
- **Connections & OAuth** (`Data → Connections & OAuth`) holds authenticated
  cloud catalogs (**BigQuery Public Data**, **Google Sheets**, **Iceberg REST Catalog**,
  **ClickHouse**) and
  hub OAuth 2.0 integrations configured under **Admin → Integrations** or
  `EXUVIA_INTEGRATIONS`. When a catalog pairs with a hub OAuth provider (such
  as `bigquery_public` and the bundled `bigquery` OAuth plugin), both appear
  together as one entry with connect/reconnect actions and live schema
  browsing.

Reach the full-width explorer from the **Data** tab's left rail, directly at
`#sources` (overview) or `#sources/<id>` (one source open), from
**+ New node → From a data source…** on the canvas (**Connect a data source**
in a project with nothing in it yet), or from
**Settings → Data sources**.

## Find a source or a dataset

The overview at `#sources` is the catalog of everything the project can read:

- **Public data** and **Connections & OAuth**, as above.
- **Datasets**: every table, template and example table the catalogs name, in
  one list. Filter it by topic, and choose **Preview** to see a dataset's
  rows and add it to the graph.
- **Not set up yet** (on a hub): the OAuth plugins the hub could install and
  has not. Editors see each one's name and description, and that an admin can
  set it up. An admin gets **Set up**, which opens its setup under
  **Admin → Integrations**.

The search at the top narrows all of them at once. The same datasets are on
the website, at [exuvia.run/datasets](https://exuvia.run/datasets/).

## Bundled data catalogs

Every bundled catalog attaches in a SQL node with one `-- attach:` line,
without hand-wiring remote URLs or DuckDB secrets:

| Catalog | Header | Auth & environment | What it reads |
|---|---|---|---|
| **Public S3 & Open Data** | `-- attach: open = public_s3` | None | Public Parquet, CSV, JSON and GeoJSON datasets on S3 and HTTPS (NYC TLC taxi trips, `open.nyc_taxi.zones`, `open.nyc_taxi.zone_geometries`, NOAA GHCN-Daily weather `open.climate.noaa_tmax_2025` & `open.climate.noaa_stations`, Natural Earth `open.geo.world_countries` WGS84 polygons, Netflix Top 10 on S3, Overture Maps STAC) plus macros like `open.nyc_taxi.yellow('2024-02')` and `open.climate.noaa_daily('2025', 'TMAX')`. Scoped anonymous S3 secrets never collide with hub credentials; lazy view binding means unreferenced tables incur zero network calls. Run `select * from open._tables` to list every table and template, or try `examples/nyc_taxi` and `examples/climate_warming`. |
| **Hugging Face Datasets** | `-- attach: hf = huggingface` | None (optional `HF_TOKEN` for gated or private repos) | Parquet, CSV and JSONL datasets streamed over `hf://` through table macros: `hf.parquet(repo, path)`, `hf.csv(repo, path)` and `hf.json(repo, path)` (for example `hf.parquet('stanfordnlp/imdb', 'plain_text/train-00000-of-00001.parquet')`). Run `select * from hf._tables` for examples. |
| **BigQuery Public Data** | `-- attach: bq = bigquery_public` | `BIGQUERY_BILLING_PROJECT` (or `GOOGLE_CLOUD_PROJECT`; 1 TiB/month free tier) + bundled `bigquery` OAuth plugin (`BIGQUERY_ACCESS_TOKEN`), `BIGQUERY_SERVICE_ACCOUNT_JSON`, or ADC | Google Cloud `bigquery-public-data` via DuckDB's `bigquery` community extension. Use `-- attach: bq = bigquery` (or set `BIGQUERY_PROJECT`) for your own GCP project, with optional `BIGQUERY_DATASET` and `BIGQUERY_LOCATION` (default `US`). In Python nodes, `exuvia.connectors.bigquery.dry_run(sql)` estimates scanned bytes at zero cost and `exuvia.connectors.bigquery.query(sql, max_bytes_billed=...)` enforces a dry-run byte cap (`BIGQUERY_MAX_BYTES_BILLED`, default 1 GiB) before executing. |
| **Google Sheets** | `-- attach: sheets = google_sheets` | Bundled `google_sheets` OAuth plugin (`GOOGLE_SHEETS_ACCESS_TOKEN`) | A tab of any spreadsheet the connected Google account can open, read-only: `sheets."<spreadsheet ID or link>"."<tab>"`. See [Google Sheets](#google-sheets). |
| **Iceberg REST Catalog** | `-- attach: lake = iceberg_rest` | `ICEBERG_ENDPOINT`, `ICEBERG_WAREHOUSE`, optional `ICEBERG_TOKEN` and `ICEBERG_S3_*` (`ENDPOINT`, `REGION`, `KEY_ID`, `SECRET`, `URL_STYLE`, `USE_SSL`) | Any Iceberg REST catalog (Cloudflare R2 Data Catalog, Lakekeeper, Apache Polaris, Tabular, AWS Glue Iceberg REST), attached read-only. |
| **ClickHouse** | `-- attach: ch = clickhouse` | `CLICKHOUSE_HOST`, optional `CLICKHOUSE_USER` (default `default`), `CLICKHOUSE_PASSWORD`, `CLICKHOUSE_DATABASE`, `CLICKHOUSE_SECURE` (default `true`) and `CLICKHOUSE_PORT` (the native protocol's: 9440, or 9000 without TLS) | A ClickHouse server's tables via DuckDB's `clickhouse_scanner` community extension, attached read-only, with filters and columns pushed down. The account must be one that may change settings: one whose profile has `readonly = 1` is refused by the server (`readonly = 2` works). On a hub, a [database connection](hub.md#project-grants-for-secrets-and-databases) reads ClickHouse with the login kept out of the project. |

Hub OAuth 2.0 integrations that are not paired with a SQL catalog (such as
the bundled **Charles Schwab** and **Moomoo** plugins or custom providers from **Admin →
Integrations** / `EXUVIA_INTEGRATIONS`) also live in **Data → Connections &
OAuth**. Connecting an account seals its token per project and exposes it as
`os.environ["<ENV_VAR>"]` to every node and schedule in the project (see
[Admin-configured integrations (OAuth 2.0)](deploying.md#admin-configured-integrations-oauth-20)).

## Google Sheets

Once a hub has the plugin ([Set up Google sign-in](#set-up-google-sign-in)),
connect an account under **Data → Connections & OAuth → Google Sheets**. Paste
the link of a spreadsheet there and choose **Open** to see its tabs, preview
one and add it to the graph.

In a SQL node, name the spreadsheet by its ID or its link and the tab by its
name, each in double quotes:

```sql
-- attach: sheets = google_sheets
select "Region", sum("Total") as total
from sheets."1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms"."Orders"
group by 1
```

In a Python node, `read` returns a pandas DataFrame:

```python
import exuvia

@exuvia.node()
def orders():
    from exuvia.connectors import google_sheets

    return google_sheets.read("https://docs.google.com/spreadsheets/d/<id>/edit", tab="Orders")
```

Without `tab` it reads the tab the link names, else the first. `range="A3:F"`
reads some of its cells, and `header=False` is for cells with no row of names.

- **Names.** The first row names the columns. A column without a name is
  `column_3`, after its place, and a second `Total` is `Total_2`.
- **Types.** A column's type is what all of its cells are: whole numbers,
  numbers, true/false, dates, dates with a time, or times. A column that
  mixes them is text, and so is one of durations, as the sheet shows them.
- **Nulls.** An empty cell is null, and so is one that shows an error such as
  `#N/A`. Rows with nothing in them are left out.
- **Every run reads the whole tab.** Its rows are stored like any node's.
  `-- store: view` works, but then each run of a node below it asks Google
  again, and Google allows
  [60 reads a minute for one account](https://developers.google.com/workspace/sheets/api/limits);
  a tab takes three. A run that meets the limit waits for up to about a
  minute.
- **An Excel file in Drive** has to be saved as Google Sheets first.

A project outside a hub can set `GOOGLE_SHEETS_ACCESS_TOKEN` itself, but
Google's access tokens last about an hour.

## Set up Google sign-in

exuvia ships no Google app, so a hub's admin makes one, once, for the bundled
Google plugins (**Google Sheets** and **Google BigQuery**):

1. In a [Google Cloud project](https://console.cloud.google.com/), choose who
   the app is for:

   | You have | Choose | What to know |
   |---|---|---|
   | Google Workspace, and everyone who connects is in it | **Internal** | No review by Google. |
   | A Gmail account, and only you connect | [**Personal**](https://support.google.com/cloud/answer/15544987) | No review, but only the account that made the app can connect. It is chosen when the project's app is first made, and can't be changed after. |
   | Accounts of any kind, more than one | **External**, and then **Publish app** | Until Google has verified the app, people see a warning that it is unverified, and [100 can connect in all](https://support.google.com/cloud/answer/15549945). |

   **Don't leave an External app in Testing.** Google ends its sign-ins
   [after 7 days](https://developers.google.com/identity/protocols/oauth2#expiration),
   and scheduled runs stop with them until someone connects again.
2. Under **APIs & Services → Library**, enable the API of each plugin: the
   **Google Sheets API**, the **BigQuery API**.
3. In exuvia, open **Admin → Integrations**, choose **Set up** beside the
   plugin and copy its callback URL.
4. In Google Cloud, create an OAuth client of the type **Web application**
   with that callback URL as an authorized redirect URI. One client serves
   all the plugins: add the callback URL of each.
5. Enter the client ID and secret in exuvia and choose **Install**.

### Hand it to an agent

Paste this into an agent that can control a browser. Replace
`<your-hub-url>` with your hub's address (or copy the prompt with your hub's
exact callback URL already filled in from **Admin → Integrations → Set up →
Hand it to an agent**):

```text
Use browser automation to set up a Google OAuth 2.0 Web application client for my exuvia hub at <your-hub-url> (for Google Sheets and/or Google BigQuery).

1. If <your-hub-url> is still a placeholder, ask me for my hub's public URL and which Google plugins I want (Google Sheets, Google BigQuery, or both) before going on.
2. Open https://console.cloud.google.com/apis/credentials in the browser. If Google asks to sign in, complete 2FA, or choose an account or project, pause and let me do that first.
3. Confirm the selected Google Cloud project is the one I want (note its Project ID if setting up BigQuery, for BIGQUERY_BILLING_PROJECT later), then enable the APIs I need under APIs & Services → Library:
   - Google Sheets API: https://console.cloud.google.com/apis/library/sheets.googleapis.com
   - BigQuery API: https://console.cloud.google.com/apis/library/bigquery.googleapis.com
4. Check the Google Auth Platform / OAuth consent screen (https://console.cloud.google.com/auth/overview or APIs & Services → OAuth consent screen). If it is not configured yet, ask me which audience to choose — Internal (Google Workspace only), Personal (single Gmail account only; cannot be changed later), or External — and if External, publish the app rather than leaving it in Testing (Testing sign-ins expire after 7 days).
5. Return to https://console.cloud.google.com/apis/credentials. Create an OAuth client ID of type Web application named "exuvia" (or edit an existing one I choose) and add the exact Authorized redirect URI for each plugin I want:
   - <your-hub-url>/api/integrations/google_sheets/callback
   - <your-hub-url>/api/integrations/bigquery/callback
6. Create or save the client and copy the Client ID and Client secret. Don't write the secret to a file or log it; give me both values (or paste them into exuvia's Set up dialog at <your-hub-url>/admin?section=integrations if you have it open) so I can click Install.
```

A person who connects chooses the account, and has to leave the permission
ticked on Google's page: exuvia refuses a sign-in without it. To read with two
accounts in one project, use **Manage → Install a copy** with a variable of
its own. A SQL node reads with the plugin's own account; a Python node names
the copy's variable: `google_sheets.read(link, token_env="SHEETS_2_TOKEN")`.

Google keeps
[100 sign-ins for one account and one client](https://developers.google.com/identity/protocols/oauth2#expiration)
and drops the oldest without a word. Each project an account is connected to
is one for each plugin, so a hub that nears it needs a second client.

## Alpaca

Nodes read Alpaca with an API key pair, under the names Alpaca's own CLI and
MCP server use. There is no app to register and nothing for a hub's admin to
install.

1. In [Alpaca's dashboard](https://app.alpaca.markets), switch to a **paper**
   account and generate its API keys. They read market data as live keys do.
2. In the project, open **Settings → Manage variables** and add
   `ALPACA_API_KEY` and `ALPACA_SECRET_KEY`, both as secrets.

Alpaca's keys have no read-only kind: a live account's keys can place real
orders, and every node in the project can read them. Use paper keys unless a
node needs the live account itself.

```python
import exuvia

@exuvia.node
def prices():
    from exuvia.connectors import alpaca

    return alpaca.stock_bars(["SPY", "QQQ"], start="2020-01-01", end="2024-12-31")
```

The Python helper follows all pages and returns a DataFrame ordered by symbol
and UTC timestamp, with open, high, low, close, volume, trade count and VWAP.
Bounds are inclusive ISO dates or RFC 3339 timestamps. Bars default to
`timeframe="1Day"`, `feed="sip"` and `adjustment="all"` (splits, dividends and
spin-offs). For unadjusted intraday prices, pass `timeframe="1Min"` and
`adjustment="raw"`. Limit large intraday requests to manageable windows.
The [Basic plan](https://docs.alpaca.markets/us/docs/market-data-faq)
requires SIP queries to end at least 15 minutes in the past.

For public US crypto bars, which need no keys, use
`alpaca.crypto_bars("BTC/USD", start="2024-01-01", end="2024-12-31")`.
The [backtest example](https://github.com/rlancer/exuvia/blob/main/examples/alpaca/README.md)
compares a moving-average strategy with buy and hold after fees and slippage.

### Give your agent Alpaca's tools

[Alpaca's agent tools](https://docs.alpaca.markets/us/docs/agentic) let an
agent look up quotes, option chains, positions and docs while it builds the
nodes. They serve the conversation: what a node needs on a schedule, it still
fetches itself.

**Your own agent** (Claude Code here), next to
[exuvia's MCP server](mcp.md): add Alpaca's hosted server for paper trading,
then run `/mcp` in Claude Code to sign in. No keys are involved.

```bash
claude mcp add --transport http alpaca-paper https://paper-api.alpaca.markets/mcp
```

**exuvia's built-in agent**, on your own machine: run Alpaca's
[open-source server](https://github.com/alpacahq/alpaca-mcp-server) with
your keys. `ALPACA_TOOLSETS` here keeps it to market data. Without it, the
agent also gets the tools that place and cancel orders.

```bash
ALPACA_API_KEY=... ALPACA_SECRET_KEY=... \
ALPACA_TOOLSETS=stock-data,crypto-data,options-data,news,corporate-actions \
uvx alpaca-mcp-server --transport streamable-http --port 8000
```

Then add `http://127.0.0.1:8000/mcp` under **MCP servers** in the agent panel
([Outside MCP servers](agent.md)). The server asks nobody to sign in, so
anyone who can reach its address uses your keys: keep it on your machine.

The built-in agent can't sign in to Alpaca's hosted servers
(`https://api.alpaca.markets/mcp` and the paper one above): Alpaca accepts
only certain clients there, such as Claude Code, Codex and Cursor, and refuses
exuvia's sign-in. On a hub, use your own agent.

**The CLI.** [`alpaca`](https://docs.alpaca.markets/us/docs/alpacas-cli) reads
the same two variables, so it is a quick way to check a key pair or for a
coding agent to look something up:

```bash
alpaca data bars --symbol SPY --start 2024-01-02 --timeframe 1Day
```

It is an alpha whose commands may change, and exuvia's image does not include
it, so use the Python helper in nodes. Its bars are unadjusted unless you pass
`--adjustment all`, which the helper does by default.

## Kalshi

Nodes read your Kalshi account with an API key. There is no app to register
and nothing for a hub's admin to install.

1. In [Kalshi's account settings](https://kalshi.com/account/profile), under
   **API Keys**, create a key. Either type works. Kalshi shows the private key
   once, and downloads it as a file.
2. In the project, open **Settings → Manage variables** and add
   `KALSHI_API_KEY_ID` (the Key ID) and `KALSHI_PRIVATE_KEY` (all of the
   private key, with its `BEGIN` and `END` lines), both as secrets.

A key has full access, trading and transfers included, unless it was made with
fewer [scopes](https://docs.kalshi.com/getting_started/api_keys), and every
node in the project can read it. The helper needs only `read`, so use a key
with that scope alone where you can. The helper itself only reads: it sends
nothing but `GET`, to a Kalshi address that takes no orders.

```python
import exuvia

@exuvia.node
def my_positions():
    from exuvia.connectors import kalshi

    return kalshi.positions()
```

| Function | Rows |
| --- | --- |
| `kalshi.balance()` | one: cash and the value of the positions, in dollars |
| `kalshi.positions()` | the markets you hold that have not settled |
| `kalshi.fills(start="2026-01-01", end=None, ticker=None)` | your trades, old ones included |
| `kalshi.settlements(start=None, end=None, ticker=None)` | how your markets settled, recent ones only |
| `kalshi.get("/markets", status="open", limit=100)` | any other `GET` of [Kalshi's API](https://docs.kalshi.com/), one page, as it answers |

Columns keep Kalshi's names: `_dollars` is an amount in US dollars and `_fp` a
number of contracts, both as numbers, and times are in UTC. Market data, such
as `kalshi.get("/markets")`, needs no key.

The built-in agent has Kalshi's own tools too: its MCP server is on offer under
**MCP servers** ([Outside MCP servers](agent.md)). Its market tools need no
sign-in, and it does not use this key.

## Charles Schwab

1. On a hub, open **Admin → Integrations** and choose **Set up** beside
   **Charles Schwab**. Register an app at
   [developer.schwab.com](https://developer.schwab.com) with the exact HTTPS
   callback URL shown there (Schwab rejects `http://` URLs and trailing
   slashes) and enable the **Accounts and Trading Production** and **Market
   Data Production** APIs.
2. Once Schwab approves the app, enter its App Key as **Client ID** and its
   Secret as **Client secret** in exuvia and choose **Install**.
3. In the project, use **Data → Connections & OAuth → Charles Schwab** to
   connect. Access tokens last 30 minutes and refresh automatically from the
   7-day refresh token; reconnect every 7 days when the refresh token expires.

### Hand it to an agent

Paste this into an agent that can control a browser. Replace `<your-hub-url>`
with your hub's HTTPS address (or copy the prompt with your exact callback URL
already filled in from **Admin → Integrations → Set up → Hand it to an agent**):

```text
Use browser automation to register a Charles Schwab OAuth 2.0 app for my exuvia hub's Charles Schwab integration at <your-hub-url>.

1. If <your-hub-url> is still a placeholder, ask me for my hub's public HTTPS URL before going on.
2. Open https://developer.schwab.com in the browser. If Schwab asks to sign in or complete 2FA, pause and let me sign in first.
3. Go to Dashboard → Apps and click Create App.
4. Enable both "Accounts and Trading Production" and "Market Data Production", name the app "exuvia", and enter this exact HTTPS Callback URL with no trailing slash (Schwab rejects http:// URLs and trailing slashes):
   <your-hub-url>/api/integrations/schwab/callback
5. Ask me to confirm before submitting if there are terms to accept or optional fields to review.
6. Once created, open the app to copy its App Key (Client ID) and Secret (Client secret). Don't write the secret to a file or log it; give me both values (or paste them into exuvia's Set up Charles Schwab dialog at <your-hub-url>/admin?section=integrations if you have it open) and tell me the app's approval status (Schwab must approve it before sign-in works).
```

Connected projects receive `SCHWAB_ACCESS_TOKEN` and `SCHWAB_API`
(`https://api.schwabapi.com`). Keep `SCHWAB_ACCESS_TOKEN` out of node files
and logs.

## Live catalog browsing and agent tools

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

## Bypassing storage for big data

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
  annotations in [Nodes](nodes.md), as well as default pandas DataFrames, work
  too and materialize the view when loaded).
- **Incompatible SQL headers.** Because `-- store: view` does not store the
  full output, it cannot be combined with `-- partition_by:`, `-- key:`,
  `-- merge:`, `-- publish:`, `-- runs_on:`, or `-- connection:`.

## Custom catalogs: project JSON, `EXUVIA_CATALOGS` and entry points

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
      "topic": "Markets",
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

A table, template or `sample_tables` entry may name a `topic` (a word or
two), which the **Datasets** list filters by. An example table whose name does
not say where it is, such as `parquet('org/repo', 'file.parquet')`, gives its
`schema` and `table` as [browsing](#live-catalog-browsing-and-agent-tools)
takes them.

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
