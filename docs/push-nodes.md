# Push nodes: data from someone's desktop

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
  read it.
- **The same data again starts nothing.** A push on its own cascades only
  when its output is new. Pushing unchanged data still records a run, whose
  `receipt.changed` is false, but asks for no cascade: `cascade`,
  `up_to_date` and `already_running` in the answer are all empty, and
  `exuvia push` says so:

  ```text
  pushed model_scores: 1200 rows, output 78a0fbd56c8931a6 (run 9ca397f80223)
  unchanged: nothing downstream was started
  ```

  That holds for a node downstream that is stale or whose last run failed,
  too: pushing the same file again doesn't start it. Run that node, or ask
  for the cascade (`POST /api/cascade`, below).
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
  the earlier inputs. The answer to a cascade lists the nodes downstream it
  started (`cascade`), and those it left alone: the ones already up to date
  (`up_to_date`), and the ones a run already going on the same inputs will
  bring up to date (`already_running`, `{node: that run's id}`). Unlike a
  push on its own, `push_many` and `exuvia push` with several files always ask
  for the cascade, also when none of the data changed (unless they are
  [atomic](#atomic-multi-node-push-batches)). So they start what is stale or
  failed downstream, and name what was fresh: `exuvia push` prints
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

## Scoped data publishers

When an external system or analyst only needs to update one or more push
nodes without becoming a full project editor, a project owner can grant
**scoped publisher access** from **Share → Data publishers** (or
`POST /api/projects/{project}/publishers`):

- **Per-node scope.** A publisher grant — either a dedicated bearer token
  (`exp_...`, shown once at creation) or a grant to a hub user — names the
  exact push nodes it may update. It cannot read project code, environment
  secrets, views, or other nodes, and cannot run or edit anything else.
- **Schema validation.** Push nodes can declare an expected schema so
  malformed payloads are rejected before committing:

  ```python
  @exuvia.node(push=True, schema={"ticker": "str", "price": "float"})
  def desk_prices():
      ...
  ```

## Incremental key retraction

A keyed merge push node — one that declares `push=True`, `partition_by`,
`key`, and `merge=True` — can retract specific records without re-uploading
the entire table:

```python
@exuvia.node(push=True, partition_by="day", key=["id"], merge=True)
def model_scores():
    ...
```

Each retraction entry must include the `partition_by` column and every `key`
column (and no other columns, with no nulls):

```python
exuvia.retract(
    "https://exuvia.example.com/p/research",
    "model_scores",
    [
        {"day": "2026-11-20", "id": "rec_104"},
        {"day": "2026-11-20", "id": "rec_109"},
    ],
    note="vendor correction",
)
```

```bash
exuvia push model_scores --retract retracted_keys.json --url https://exuvia.example.com/p/research
# or pass individual keys inline:
exuvia push model_scores --retract-key day=2026-11-20,id=rec_104 --url https://exuvia.example.com/p/research
```

(`exuvia.retract` and `--retract` accept a `.json`, `.csv`, or `.parquet` file
containing the partition and key columns; in Python, `keys` may also be a list
of dicts or a DataFrame. To upsert and retract in one run, pass `retract=` to
`exuvia.push(...)` or give both a data file and `--retract` / `--retract-key`
on the CLI.)

Over HTTP, call `POST /api/nodes/{name}/retract` with
`{"keys": [...], "params": {...}, "note": "...", "cascade": true}` (optionally
with `"drop_partitions": [...]` or `"upsert_parquet_b64": "..."`), or pass
`?retract=` alongside a `POST /api/nodes/{name}/push` body to upsert and
retract in one run. Each push or retraction returns a `receipt` with its row
and partition counts (`upserted_rows`, `retracted_keys_requested`,
`retracted_rows`, `total_rows`, `changed_partitions`, `removed_partitions`,
and `changed`, alongside `run_id`, `node`, `artifact_id`, `submitted_by`, and
`submitted_at`). Retracting an already-absent key is a no-op
(`receipt.retracted_rows` is `0`, `receipt.changed` is `false`, and nothing
downstream cascades); retracting the last row in a partition removes that
partition (listed in `receipt.removed_partitions`); updating and retracting
the same key in one push fails with `422`. Retracted keys disappear from the
active output while prior runs stay in history; to reverse a mistaken
withdrawal, push the key again.

## Dropping partitions

A partitioned push node (`push=True, partition_by=...`) can drop whole stored
partitions without re-uploading the remaining partitions:

```python
# Drop partitions alone (no data body)
exuvia.push(
    "https://exuvia.example.com/p/research",
    "doc_chunks",
    drop_partitions=["timeline.md"],
    note="removed deleted doc",
)

# Or replace/add some partitions while dropping others in one run
exuvia.push(
    "https://exuvia.example.com/p/research",
    "doc_chunks",
    new_chunks_df,
    drop_partitions=["timeline.md"],
)
```

Over HTTP, pass `?drop_partitions=["timeline.md"]` on
`POST /api/nodes/{name}/push` (or on a push-batch stage request
`POST /api/push-batches/{batch_id}/nodes/{name}`), with either a Parquet body
for other partitions or an empty body (with a non-form `Content-Type` such as
`application/json`). Dropping an already-absent partition is a no-op
(`receipt.changed` is `false` and nothing downstream cascades); touching the
same partition in both the pushed rows and `drop_partitions` fails with `422`.
The receipt lists removed partitions in `receipt.removed_partitions`.

## Atomic multi-node push batches

When several push nodes must advance together so downstream joins never see
a mix of old and new versions, pass `atomic=True` to `push_many` (or
`--atomic` on the CLI, or `POST /api/push-batches` over HTTP):

```python
exuvia.push_many(
    "https://exuvia.example.com/p/research",
    {"lookup_a": a, "facts": facts},
    atomic=True,
    idempotency_key="2026-11-20-close",
)
```

Every node in the batch is validated (format, schema, keys, publisher scope)
before any node commits. If any item fails, no node advances and downstream
outputs stay on their previous consistent versions. Supplying an
`idempotency_key` (`--idempotency-key`) makes retries safe without creating
duplicate runs. The batch cascades from the nodes whose output is new; when
none is, it starts nothing and names no nodes, as a push on its own does.

## Uploading versioned source files

For files a person adds by hand, use a folder: see [Files](files.md). For rows
a person types in, see [Editable tables](editable-tables.md).

Push nodes and scoped publishers can attach untouched source files (PDF,
DOCX, XLSX, CSV, PPTX, EML, MSG, images, or any binary) to a push run via
`exuvia.push_file(...)` or `POST /api/nodes/{name}/files`. Pass `?stage=true`
to upload files first and reference their returned `exf_...` IDs in
`?attach_files=` on `POST /api/nodes/{name}/push` so table rows and source
files commit together in one versioned run (see [Views](views.md#versioned-source-files)).

Because a push node runs no code on the hub, a downstream Python node can read
the uploaded bytes directly with `exuvia.open_file(ref)` or
`exuvia.read_file(ref)` (accepting either the `SourceFile` dict from a
standalone `push_file` or an `exf_...` id column from a staged push):

```python
@exuvia.node()
def parse_upload(inbox):
    # inbox is the SourceFile dict pushed via POST /api/nodes/inbox/files
    raw = exuvia.read_file(inbox)
    return {"filename": inbox["filename"], "bytes": len(raw)}
```

## Runners: nodes that run on someone's desktop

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
  usual subprocess runner, streams the log back and uploads the output and
  any files the node attached, which the hub checks by their hashes. Nothing
  has to reach the desktop, so it works behind NAT or a corporate firewall.
  Runners on several machines can share a label: each run goes to whichever
  of them claims it first, so starting more of them spreads the load.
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
- **Small JSON inputs.** A Python `runs_on` node may read other nodes that
  return JSON (or a push node someone pushed JSON to): their outputs go with
  the run, the versions the run records, and the desktop checks each by its
  hash and removes them when the run ends. Together they may be up to 1 MB
  (`EXUVIA_RUNNER_INPUT_MAX_KB` on the hub, default 1024). Tables are not
  sent down to a laptop: a node that reads one fails and says so, and a
  `runs_on` SQL node takes no upstream nodes. A runner from before this
  leaves such runs alone; the run's log says to update it.
- **Approval covers the code, not its inputs.** Whoever can change an input
  decides what approved code works on, without the desktop's owner being
  asked again, so the approval names the inputs. It matters most for a node
  that acts on what it reads, such as one that puts it in the prompt of an
  AI agent: keep that agent's tools off, or limit them to what you would let
  anyone who can push that input do on your machine.
- **Not live.** A `runs_on` node can't be live. Nodes that read its output
  run on the hub as usual.
- **Licences.** The same as for push nodes: check the data's terms before
  its output lands where others can read it.

`exuvia runner --once` waits for one run and stops; `--name` names the
runner on the hub (default: the machine's name). A run needs `exuvia serve`
or `exuvia hub`: `exuvia run` has nothing to hand it to.
