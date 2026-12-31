# State: what a node keeps between runs

Some loaders carry a little from one run to the next that isn't their
output: a cursor through a source too big to read in one run, a short
queue of items to check again later, when each item was last fetched.
`exuvia.state()` keeps it:

```python
@exuvia.node(partition_by="date", key=["date", "market"], schedule="0 */6 * * *")
def markets():
    st = exuvia.state()                      # what the last good run left, {} the first time
    page = st.get("cursor", 0)
    rows, page = sweep_catalog(start=page, pages=60)
    st["cursor"] = page                      # saved only if this run succeeds
    st["recheck"] = sorted(set(st.get("recheck", [])) | still_open(rows))[:20000]
    return rows
```

- **A dict of JSON values**: text, numbers, booleans, None, and lists and
  dicts of those, read and set like a dict (`st["k"]`, `st.get`, `del`,
  `st.update`, `st.clear()`). A value that isn't JSON fails at once.
- **Saved with a run that succeeds, and only then.** A run that fails, or
  an attempt that is retried, saves nothing, so the retry and the next run
  start from where the last good run left off. It is saved after the run's
  output is stored: should the server stop between the two, the next run
  repeats a page rather than skipping one (a partitioned node with a `key`
  stores the repeat once). A partitioned node that saves its rows as it goes
  ([`exuvia.save()`](partitioned-nodes.md)) keeps the state with them: the next
  run starts from the last save.
- **One per node**, whatever parameters a run has, at most 1 MB as JSON (a
  run that leaves more fails). The data itself belongs in the output.
- **A full refresh starts from an empty state**, and what that run leaves
  replaces it.
- `GET /api/nodes/{name}/state` shows it, with the run that saved it, and
  `PUT /api/nodes/{name}/state` (`{"state": {...}}`) replaces it: set a
  cursor back, or `{}` to start over. Python nodes only, wherever they run
  (the project's executor, a remote one, or a runner); outside a run (a
  notebook, a test) `exuvia.state()` is an empty state that is never saved.
