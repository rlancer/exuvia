# Attach: other databases in a SQL node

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
  [Environment variables and secrets](environment.md)),
  or any other variable that environment has. Only the project's secrets
  are masked in the log and in errors.
- **Its tables are not nodes.** `crm.public.orders` is the CRM's table even
  when a node is called `orders`. An attached name can't be a node's name.
- **Connectors**, for a source that needs code to set up: a module that
  defines `CONNECTOR`, an `exuvia.attach.Connector` whose `attach(con,
  alias)` attaches it. `-- attach: lake = lobster` is the Lobster lake
  (`exuvia.connectors.lobster`, configured by its `LOBSTER_ICEBERG_*`
  variables), third-party packages can register named connectors via
  `exuvia.connectors` entry points, and `lib.<module>` is one of the
  project's:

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
  `huggingface`, `bigquery_public`, `google_sheets`, `iceberg_rest`, `clickhouse`, project `catalogs/*.json`,
  `EXUVIA_CATALOGS` and `exuvia.catalogs` entry points) attach by name the
  same way and can be browsed live in **Data → Public data** and **Data →
  Connections & OAuth**; see
  [Data sources](data-sources.md).
- **Bypassing storage for big data (`-- store: view`).** To avoid copying
  large external tables into Exuvia's Parquet store, add `-- store: view` to
  the SQL header so Exuvia keeps a 200-row preview sample and pushes
  downstream filters and column projections directly into the attached
  source; see [Bypassing storage for big data](data-sources.md#bypassing-storage-for-big-data).

A node stores what it reads from an attached database like any other
output (unless it sets `-- store: view`), so the nodes below it, the Data
tab and views read the stored rows, never the database. Data there can
change without the node knowing: give the node a `schedule` or
`live=<seconds>` to read it again. `ATTACH` statements before the node's
query work too, but the header adds read-only by default, secrets and
connectors. Python nodes attach with DuckDB themselves.
