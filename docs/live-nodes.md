# Live nodes: current data when a view opens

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
