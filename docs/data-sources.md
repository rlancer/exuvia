# Data sources: public catalogs, OAuth and live views

External datasets and connected accounts live in one place inside the
project's **Data** tab, alongside the tables the graph builds and your saved
queries:

- **Public data** (`Data → Public data`) holds zero-credential data catalogs
  ready to browse and query immediately: **Public S3 & Open Data**
  (`public_s3`), **Hugging Face Datasets** (`huggingface`), and any custom
  declarative JSON catalog with `"auth": "none"`.
- **Connections & OAuth** (`Data → Connections & OAuth`) holds authenticated
  cloud catalogs (**BigQuery Public Data**, **Iceberg REST Catalog**,
  **ClickHouse**) and
  hub OAuth 2.0 integrations configured under **Admin → Integrations** or
  `EXUVIA_INTEGRATIONS`. When a catalog pairs with a hub OAuth provider (such
  as `bigquery_public` and the bundled `bigquery` OAuth plugin), both appear
  together as one entry with connect/reconnect actions and live schema
  browsing.

Reach the full-width explorer from the **Data** tab's left rail, directly at
`#sources` (overview) or `#sources/<id>` (one source open), from
**+ New node → From a data source…** on the canvas (**Connect a data source**
in a project with nothing in it yet), or from the compact
**Settings → Data sources** summary in the side panel.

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
| **Iceberg REST Catalog** | `-- attach: lake = iceberg_rest` | `ICEBERG_ENDPOINT`, `ICEBERG_WAREHOUSE`, optional `ICEBERG_TOKEN` and `ICEBERG_S3_*` (`ENDPOINT`, `REGION`, `KEY_ID`, `SECRET`, `URL_STYLE`, `USE_SSL`) | Any Iceberg REST catalog (Cloudflare R2 Data Catalog, Lakekeeper, Apache Polaris, Tabular, AWS Glue Iceberg REST), attached read-only. |
| **ClickHouse** | `-- attach: ch = clickhouse` | `CLICKHOUSE_HOST`, optional `CLICKHOUSE_USER` (default `default`), `CLICKHOUSE_PASSWORD`, `CLICKHOUSE_DATABASE`, `CLICKHOUSE_SECURE` (default `true`) and `CLICKHOUSE_PORT` (the native protocol's: 9440, or 9000 without TLS) | A ClickHouse server's tables via DuckDB's `clickhouse_scanner` community extension, attached read-only, with filters and columns pushed down. The account must be one that may change settings: one whose profile has `readonly = 1` is refused by the server (`readonly = 2` works). On a hub, a [database connection](hub.md#project-grants-for-secrets-and-databases) reads ClickHouse with the login kept out of the project. |

Hub OAuth 2.0 integrations that are not paired with a SQL catalog (such as
the bundled **Alpaca Market Data** and **Moomoo** plugins or custom providers from **Admin →
Integrations** / `EXUVIA_INTEGRATIONS`) also live in **Data → Connections &
OAuth**. Connecting an account seals its token per project and exposes it as
`os.environ["<ENV_VAR>"]` to every node and schedule in the project (see
[Admin-configured integrations (OAuth 2.0)](deploying.md#admin-configured-integrations-oauth-20)).

## Alpaca Market Data

1. On a hub, open **Admin → Integrations** and choose **Set up** beside
   **Alpaca Market Data**.
   [Register an Alpaca Connect application](https://docs.alpaca.markets/us/docs/registering-your-app)
   with the callback URL shown there. Alpaca reviews applications.
2. Enter the client ID and secret it gives you and choose **Install**. The
   plugin requests the `data` scope and omits trading and account-write
   permissions.
3. In the project, use **Data → Connections & OAuth → Alpaca Market Data**
   to connect. Local projects can supply an OAuth bearer token through
   `ALPACA_ACCESS_TOKEN`. Keep tokens out of node files.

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

For public US crypto bars, use
`alpaca.crypto_bars("BTC/USD", start="2024-01-01", end="2024-12-31")`.
The [backtest example](https://github.com/rlancer/exuvia/blob/main/examples/alpaca/README.md)
compares a moving-average strategy with buy and hold after fees and slippage.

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
