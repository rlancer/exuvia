# Partitioned nodes: a history that grows each run

Some data arrives a little at a time: a closing price a day, a reading an
hour. Returning the whole history from every run refetches it and stores a
new full copy each time; one output per `as_of` stores each day once but
gives downstream nodes only that day. A **partitioned** node keeps one
output that each run adds to. The live
[What could go wrong](https://exuvia.run/demos/sec-research/) keeps 144 annual reports
this way, and fetches only the new ones:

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
  changes nothing (a holiday), unless the run drops partitions with
  `exuvia.drop_partitions()`. Every row needs a value in the column.
- **What it already has.** `exuvia.partitions()` lists the stored values as
  text, in order (dates and numbers sort as such); a SQL node gets the newest
  as `$last_partition` (null when there is none).
- **Dropping partitions without a full refresh.** When something disappears at
  the source (a deleted document, a withdrawn day), call
  `exuvia.drop_partitions(*values)` inside the node run to remove those
  partitions while keeping every other stored partition untouched:

  ```python
  @exuvia.node(partition_by="doc")
  def chunks(documents):
      current = set(documents["doc"])
      gone = [d for d in exuvia.partitions() if d not in current]
      if gone:
          exuvia.drop_partitions(gone)
      changed = documents[documents["needs_embed"]]
      return embed(changed) if len(changed) else None
  ```

  `exuvia.drop_partitions(...)` accepts one or more values or iterables of them
  (strings and bytes are treated as single values). Dropping a partition that
  is not stored is a no-op (nothing is rewritten and downstream nodes do not
  re-run); returning rows for a partition and dropping that same partition in
  the same run fails, as does combining non-empty drops with a full refresh.
  Dropping every remaining partition leaves an empty 0-row table that preserves
  its schema, and `exuvia.partitions()` becomes `[]`. Works on both regular
  `partition_by` and `merge=True` partitioned nodes. For partitioned push nodes,
  pass `drop_partitions=[...]` to `exuvia.push(...)` or `?drop_partitions=[...]`
  on `POST /api/nodes/{name}/push` (see [Push nodes](push-nodes.md)).
- **Keep what a long run has done: `exuvia.save()`.** A run's rows are stored
  when it succeeds, so a node that works through 500 pages and is stopped at
  the 400th loses them all. Save as you go instead:

  ```python
  @exuvia.node(partition_by="page", timeout=3600, retries=2)
  def readings(pages):
      done = set(exuvia.partitions())
      for p in pages["page"]:
          if p not in done:
              exuvia.save(read(p))     # a table: all the rows of one or more partitions
  ```

  When the run fails, times out, is cancelled or its server stops, the rows it
  saved wait for the next one: a retry, or a run days later. That run finds
  their partitions in `exuvia.partitions()` and does the rest.

  - **The output still changes only when a run succeeds**, which stores the
    saved rows with the returned ones. Until then nothing downstream sees them,
    and the run's log says how many are waiting. The node may return `None`;
    a partition it returns replaces the one it saved.
  - **Save a partition whole**, since it is replaced whole: saving the same one
    twice in a run fails, except with `merge=True`, where the rows go in by key.
  - **[State](state.md) is kept as it stood at each save**, so change it before
    saving the rows it describes. After [`changed_files`](files.md), only the
    files whose rows were saved count as read.
  - **Not kept**: posts and emails of a run that did not succeed, and files
    attached with `exuvia.attach_file()` (saving after attaching one fails).
  - **Thrown away** when they can't be stored (a duplicate key, a column that no
    longer fits), when the output or `partition_by` changed in between, and by
    a full refresh that succeeds. A full refresh starts without them; its own
    retries start from what it saved itself.
  - They are on the disk of the server that ran the project
    (`.exuvia/kept/`), not in the artifact store. A run on a
    [remote executor](execution-model.md) or a [runner](execution-model.md)
    sends them back when it ends, however it ends; if that machine is gone, or
    the run was cancelled on a runner, they are too.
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
  [Keys](keys.md)), `merge=True` (SQL: `-- merge: true`) makes a
  run update or insert rows by key into the partitions it returns instead of
  replacing them: a run's row replaces the stored row with its key, a new key
  is added, and a stored row whose key the run didn't return stays. A feed
  that sends the morning's trades, then the afternoon's, then one corrected
  trade, keeps all of them. `on_duplicate="last"` applies to the run's own
  rows before they merge. A merged partition is digested like any other, so a
  merge that changes nothing writes nothing and runs nothing downstream; only
  the files holding the partitions a run returns are read. **A merge never
  removes a row implicitly**: to remove whole partitions use
  `exuvia.drop_partitions()`, to withdraw individual keys on a push node use
  `exuvia.retract()`, or run a full refresh, which doesn't merge: what that
  run returns becomes the whole output.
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
  into them), and can drop stored partitions with `drop_partitions=`.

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
stays readable (`?run_id=`), with every file it lists. Files are deleted only
when someone applies a retention policy that expires those earlier runs and no version that is
kept uses them (see [Output retention and
expiration](storage.md#output-retention-and-expiration)); by default there is
no policy, and all of them stay.

**Reading it from outside.**

- `GET /api/nodes/{name}/data` and `/export` take `partitions=lo..hi`
  (either end may be left out) or one value, and read only the files that
  hold those partitions: `?partitions=2026-11-01..` is this month so far.
- `GET /api/nodes/{name}/partitions` lists the manifest: every partition with
  its row count and digest, and the Parquet files with the partitions each
  holds. Each file is `GET /api/artifacts/{name}/{artifact_id}.parquet`.
