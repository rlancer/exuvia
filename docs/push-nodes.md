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
