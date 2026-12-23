# Progress: reporting work inside a running node

When a single node does most of a run's work, it can report structured
progress directly with `exuvia.progress(...)` instead of printing counters
to stdout:

```python
@exuvia.node()
def ingest():
    files = list_files()
    for i, path in enumerate(files, 1):
        process(path)
        exuvia.progress(completed=i, total=len(files), unit="files", phase="Parsing")
    return build_table()
```

- **`total` is optional** (`total=None` for streaming or unknown totals);
  `unit` and `phase` are short optional labels.
- **Shown in views and the workbench.** Views following a `run()` request
  read the latest update per authorized read node via `tracked.nodeProgress[node]`
  on `useRun(requestId)`, `runStatus(requestId)`, and `onRun(fn)`, alongside
  the batch node counts (`tracked.progress`). The workbench displays it on
  the canvas card, Activity panel, Notebook cell, and Inspector.
- **Out-of-band, attempt-keyed, and private.** Updates work across local
  execution, remote executors (`exuvia executor`), and `runs_on` runners;
  bursts are rate-limited and coalesced automatically, preserved across
  reconnects, cleared on retry/cancellation/failure/completion, and never
  leak raw logs or undeclared upstream nodes to views.
