# Run parameters and replays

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
  is better [partitioned](partitioned-nodes.md).
- `timezone` also sets the clock for cron schedules. `schedules` overrides or
  adds a per-node cron without editing the node file (this is what the
  schedule API writes), so an embedding app can let people schedule nodes.
  `failure_webhook` tells Slack or any URL when a scheduled run fails, and
  `failure_email` emails it (see
  [Failure notifications](deploying.md#schedules-auth-and-settings)).

```bash
exuvia run my-project --param as_of=2026-11-06
exuvia status my-project --param as_of=2026-11-06
exuvia backfill my-project --param as_of --from 2026-11-02 --to 2026-11-13
```
