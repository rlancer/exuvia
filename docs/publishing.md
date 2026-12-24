# Publishing: a node's output in a lake or warehouse

A node can keep a table somewhere else up to date: an Iceberg table in a
lake (R2 Data Catalog, a REST catalog over S3 or MinIO, ...), a Postgres
table or a ClickHouse table. Name the table with `publish`, and after every
run that stores a new output exuvia writes it there:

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
  its rows, see [Partitioned nodes](partitioned-nodes.md)):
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
  failed run is: the [failure webhook](deploying.md#failure-notifications) (with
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
| `clickhouse` | `url`: `https://user:password@host:8443/database`, the server's HTTP interface, with special characters in the password percent-encoded | `<database>.<table>`, or `<table>` in the URL's database | `pip install 'exuvia[clickhouse]'` |

**Where the credentials come from.** In `exuvia.json`, `${NAME}` is one of
the project's [variables or secrets](environment.md).
In `EXUVIA_DESTINATIONS`, `${NAME}` reads only the server's `EXUVIA_*`
variables, which node processes never get, so a hub's lake credentials
stay out of every node's reach; a server destination may also list the
`"projects"` (ids) that may publish to it. A project's own destination
uses its own secrets, which its nodes can read like any variable: use the
server's for credentials node code must not have.

## ClickHouse

```json
{"destinations": {"wh": {"kind": "clickhouse", "url": "https://loader:${CH_PASSWORD}@abc123.eu-central-1.aws.clickhouse.cloud:8443/analytics"}}}
```

`${CH_PASSWORD}` goes into the URL as it is, so store it percent-encoded
(`p@ss` as `p%40ss`).

ClickHouse has no transaction over several partitions, so a publish works
differently there:

- **How a publish is written.** The rows go into a table of their own beside
  the target (`<table>__exuvia_<id>`), and then replace the target's
  partitions (`REPLACE PARTITION`), one after the other. A reader sees each
  partition as it was or as it is now, never half of it, but can see some
  partitions replaced and others not yet. If a publish stops between two,
  the next try sends them all again. The extra table is dropped at the end;
  one left by a process that was killed is dropped by the first publish a
  day later.
- **The table it makes** is a `MergeTree` partitioned by the node's
  `partition_by` column, with no sorting key. Its other columns can be null,
  except lists, maps and structs, which ClickHouse keeps empty instead.
  Timestamps are `DateTime64(6, 'UTC')`.
- **Make the table yourself** for a sorting key, column types of your own,
  another `MergeTree` engine, or fewer partitions: ClickHouse works best with
  at most a few thousand, so a daily node with years of history is better off
  with `PARTITION BY toYYYYMM(date)`. exuvia then replaces the months a
  changed day is in, and copies the other days in them along. Rows that
  another loader adds to such a month while it is being replaced are lost:
  give each loader partitions of its own. A value your column types can't
  hold, or a null in a column that takes none, fails the publish and changes
  nothing.
- **Materialized views** on the table don't see what a publish writes:
  ClickHouse runs them on inserts, not on replaced partitions.
- **The account** needs `SELECT`, `INSERT`, `ALTER`, `CREATE TABLE` and
  `DROP TABLE` on the database, and `CREATE DATABASE` if it is to be made.
- **Replicated tables** (`ReplicatedMergeTree`) work. Point `url` at one
  replica, not at a load balancer: the extra table is only on the server it
  was made on.
