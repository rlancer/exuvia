# Timeline: what the analysis said, run by run

Every run keeps its output, but an output is numbers: it doesn't say that
a ticker crossed a threshold today, or that the vendor sent seven tickers
out of eight. A node says so by posting to the project's **timeline**:

```python
"""Tickers whose 20-day vol crossed 60%."""
import exuvia


@exuvia.node(schedule="0 18 * * 1-5")
def vol_alerts(rolling_vol, sector_summary):  # every node vol_board reads: it runs after them
    latest = rolling_vol[rolling_vol.date == rolling_vol.date.max()]
    spikes = latest[latest.vol_20d > 0.6]
    if len(spikes):
        lines = "\n".join(f"- `{r.ticker}` {r.vol_20d:.1%}" for r in spikes.itertuples())
        exuvia.post(f"**{len(spikes)} tickers** crossed 60% vol today:\n\n{lines}", view="vol_board")
    return spikes
```

- **`exuvia.post(markdown, view=None)`** publishes Markdown (the same as
  documents: maths, and `[[node:…]]`, `[[view:…]]`, `[[doc:…]]` links)
  from a Python node while it runs. SQL nodes can't post. Post when there
  is something to say, behind an `if`: a node that posts on every run
  fills the timeline with noise. At most 10 posts per run, 64 KB each;
  outside a run (a REPL, a test) the post is printed and nothing else.
- **A post belongs to its run.** The runner hands the posts back with the
  run's result and they are kept only when the run succeeds: a failed or
  cancelled run posts nothing, and a node served from cache, which doesn't
  run, posts nothing new. Runs on a remote executor or a runner (`runs_on`)
  post the same way.
- **`view=` keeps the view as it was.** The post pins the view to the run
  each node it reads had current, for the run's parameters, when the run
  ended, and to the view's code at that moment. Opening the post renders
  that, however the outputs and the view change later: a post from March
  shows March's board. Its `useQuery` sees the same runs, and `__runs`
  history up to the post. A read node that was out of date or had no
  output then is named under the post, so have the posting node read
  every node its view reads (as parameters, even ones it doesn't use
  much): it then runs after them, and the view it posts is that run's
  whole picture. The view's npm packages are the project's current ones.
- **The Timeline mode** (`#timeline`, `#timeline/<node>`), beside Graph,
  Views, Data and Docs, lists the posts newest first, grouped by day, each with
  its node, the time, what started its run, the run's parameters
  (`as_of=2026-11-25`: a replay posts once per value, moments apart) and
  its view (the newest shown, the others on **Show**; **Current version**
  opens the view as it is now). The filters pick a node or a stage. Posts
  from runs someone asked for (by hand, the agent, `exuvia run`, the API)
  are kept but hidden unless **Runs started by someone too** is ticked, so
  trying a node out doesn't post to everyone; those from a schedule, a
  cascade, a live refresh or a replay (a backfill) always show. A cascade
  set off by someone's run posts as that run does: hidden, under its
  trigger. The tab
  counts the posts this browser hasn't seen, and on the canvas a node that
  has posted says when on its card, a link to its posts. A viewer of a
  shared project reads the timeline too.
- **The agent** reads it with `read_timeline` (by node, stage or time,
  and back a page at a time with `before`), so "what changed this week?" is answered from what the project said,
  not guessed from today's outputs. Its guide tells it how to post and
  to post only when there is something to say.
- **Over HTTP:** `GET /api/timeline` (`node`, repeatable, or `stage`;
  `by_hand=true`; `before` and `limit` to page; `since`, in Unix seconds,
  for posts from then on; `run` for one run's posts)
  answers `posts`, `more` and `counts`. `GET /api/timeline/{id}` is one
  post; `GET /api/timeline/{id}/view` its view's pinned files and runs;
  `GET /api/timeline/{id}/data/{node}` and `POST /api/timeline/{id}/query`
  read that view's data as it was, only for the nodes it reads, like a
  view's own routes. `GET /api/project` gives each node's `posted` (the
  time of its newest post from a run exuvia started, and how many such
  posts it has). Posts live in the
  project's records database, in a `posts` table beside `runs`.
