# Email: reports and alerts from a node

A node can email what it found, as the timeline holds a post: a daily
report, an alert, a table of what changed. Email has to be on (see "Email"
under [Schedules, auth and settings](deploying.md#schedules-auth-and-settings)).

```python
"""The desk's morning report."""
import exuvia


@exuvia.node(schedule="30 7 * * 1-5", params=["as_of"])
def morning_report(rolling_vol, sector_summary):
    movers = rolling_vol.nlargest(10, "vol_20d")[["ticker", "vol_20d"]]
    exuvia.email(
        ["Desk <desk@example.com>", "risk@example.com"],
        f"Morning report {exuvia.param('as_of')}",
        f"## Top 10 by 20-day vol\n\n{exuvia.table(movers)}\n\nThe whole picture: [[view:vol_board]].",
        view="vol_board",
        attach={"sectors.xlsx": sector_summary, "movers.csv": movers},
    )
    return movers
```

- **`exuvia.email(to, subject, markdown, view=None, attach=None, picture=False)`** sends
  Markdown (tables, `[[node:…]]`, `[[view:…]]` and `[[doc:…]]` links) as an
  HTML email with the plain text beside it, from a Python node while it
  runs. `to` is an address or a list (`"Desk <desk@example.com>"` works),
  at most 50. HTML written in the Markdown shows as text.
- **`view=`** adds a button that opens the view as an app at the run's
  parameters (`?app=vol_board&p.as_of=2026-12-04`), so the email links to
  the day it reports on. Links need `EXUVIA_PUBLIC_URL`; without it the
  email names the view.
- **`picture=True`** also draws the view into the email, as it is once the
  run has succeeded, above its button (the picture links to the view too).
  A view is React in a page, so only a browser can draw it; that is the
  [headless browser](#pictures-of-views-a-headless-browser) beside the server.
  Without one, or when it can't draw the view, the email goes with the
  link alone and the run's log says why.
- **`exuvia.chart(df, spec, alt=None, width=None, height=None)`** draws a
  Vega-Lite chart (the spec as `@exuvia.node(chart=...)` takes it, without
  `data`) of a table as a picture, and returns the Markdown that shows it:
  put it in the email's text. The headless browser draws it as the email is sent,
  with the Vega the views use. A node that has
  [vl-convert](https://github.com/vega/vl-convert) (the project lists
  `"vl-convert-python"` in its `pyproject.toml`, or `pip install
  'exuvia[charts]'`; about 85 MB, so exuvia leaves it out) draws it itself,
  no browser needed. With neither, the email shows the chart's `alt` and
  the run's log says why. Without its own width a chart fills the email,
  drawn at twice the size for sharp screens, on white.
  **`exuvia.image(value, alt=..., width=None)`** does the same for PNG, JPEG
  or GIF bytes, a matplotlib figure or a PIL image. Pictures travel inside
  the email (`cid:` parts beside the HTML), which Gmail, Outlook and Apple
  Mail all show; not as `data:` URLs or SVG, which Gmail and Outlook don't.
  `alt` is what shows where a mail app blocks pictures (Outlook does, for a
  new sender). At most 10 pictures and 5 MB an email.
- **The HTML is laid out for mail apps**: tables and inline styles, a
  640-pixel column that narrows to a phone's width, a button Outlook on
  Windows draws, and a light colour scheme. `scripts/email_preview.py`
  writes sample emails as `.eml` and screenshots them as a desktop and a
  phone show them, approximately as Outlook on Windows does, in a mail
  app's dark mode and with pictures blocked.
- **`attach=`** maps file names to what goes in them: a table (pandas,
  polars, pyarrow) as `.csv`, `.xlsx`, `.parquet` or `.json` by its name,
  text, bytes, or a JSON-able value as `.json`. At most 10 files and 10 MB
  together. They are made in the node's own process, before it returns.
- **`exuvia.table(df, limit=20)`** writes a table as Markdown, its first
  `limit` rows with numbers aligned right, and says how many rows are
  left out. It works in `exuvia.post` too.
- **An email belongs to its run**, like a post: it is sent only when the
  run succeeds, so a failed or cancelled run sends nothing and a node
  served from cache sends nothing new. At most 10 emails per run, 64 KB
  of Markdown each; outside a run (a REPL, a test) the email is checked
  and printed, and nothing is sent.
- **Who gets it depends on what started the run.** A schedule, a cascade
  and `exuvia run` (the way to run a project from cron) send to `to`. A
  run someone started in the workbench, through the agent or the API sends
  a `[test]` copy to that person alone, saying who a scheduled run would
  send it to, so trying a node out shows what the email looks like without
  mailing the team; nobody signed in, nothing sent. A cascade sends as
  the run that set it off: the nodes downstream of a run started by hand
  rerun as a cascade (with that person's name on their runs) and send
  them `[test]` copies too, while a cascade after a schedule, a push or
  `exuvia run` sends to `to`. A live refresh and a
  backfill send nothing: a view being opened, or a year replayed, is not
  news. The run's log says what went where, and why anything didn't.
- **What became of each email is kept on its run**, apart from the run's
  own result: an email that fails never fails the run. `emails` on the run
  (`GET /api/runs/{id}`, the agent's `read_run`, `list_runs` and
  `run_node`) lists
  each one's `subject`, `to` and `status`: `queued` once it is handed off,
  then `accepted` when the relay has taken it (any addresses it refused
  are in `refused`) or `failed` with the `error`; `not_sent`, with the
  reason, for one that was never sent. Addresses `EXUVIA_MAIL_DOMAINS`
  left out are in `left_out`. The log says the same as it
  happens. `exuvia run` waits for the relay and prints a line for each
  under its node; it still exits 0 when every node succeeded:

  ```text
   success  report
     email  accepted  "Daily report 2026-03-02" to desk@example.com
  ```
- **`EXUVIA_MAIL_DOMAINS`** (`example.com,partner.org`) limits the
  addresses nodes may email to those domains, on a hub where many people
  write nodes. Addresses outside them are left out, and the run's log
  names them. It holds a project's `failure_email` to the same domains
  (the server's log names what it leaves out); `EXUVIA_FAILURE_EMAIL` is
  the admin's and is not limited.
## Pictures of views: a headless browser

A view runs in a browser, so a picture of one (`picture=True`) takes a
browser. exuvia carries none: it drives a headless Chrome it is pointed at,
over the Chrome DevTools Protocol, as Lightdash does with browserless and
Grafana with its image renderer. Any of these will do:

- **`chromedp/headless-shell`**, a small image of Chrome's headless shell
  (about 160 MB to download): the `browser` service in
  `deploy/compose.yaml`, off until started with
  `docker compose --profile browser up -d`. Point at it with
  `EXUVIA_RENDER_URL=http://browser:9222`.
- **browserless** (`ghcr.io/browserless/chromium`), which adds a token and
  limits: `EXUVIA_RENDER_URL=ws://browserless:3000?token=...`.
- **A Chrome on the same machine**, started with
  `--headless --remote-debugging-port=9222`:
  `EXUVIA_RENDER_URL=http://127.0.0.1:9222`.

| Variable | |
|---|---|
| `EXUVIA_RENDER_URL` | the browser: `http://` for a Chrome's DevTools port (`https://` for a TLS proxy in front of one, which passes on `localhost` as the Host), `ws://` or `wss://` for a CDP endpoint |
| `EXUVIA_RENDER_SOURCE_URL` | where that browser finds the server (default `EXUVIA_PUBLIC_URL`): `http://hub:7420` beside it in compose |

For each picture the server opens a fresh browser context, loads the view
as an app (`?app=<view>` at the run's parameters) and waits until the view
says it rendered, its queries are answered and it has drawn them, then takes the whole view,
592 pixels wide at twice the resolution and at most 4000 high, without the
Tools button: about 2 to 3 seconds a view, after the run, on the thread that
sends the email, so the run never waits. A chart takes a fraction of a
second. On a hub, when a signed-in person triggers a render (such as the
agent's `screenshot_view`), the hub gives the browser a short-lived
`X-Exuvia-Render` render pass bound to that user, project and view — kept in
memory, never shown as a share link, and revoked as soon as the picture is
taken. When there is no signed-in user (such as a scheduled email picture or a
shared API-token caller), the hub falls back to a temporary five-minute
read-only share link (shown as `"picture (headless browser)"` while in flight
and revoked immediately after) for views with no app data policy; views
protected by an app data policy refuse background/unauthenticated renders
rather than falling back to an anonymous link. A single project
with any auth (`EXUVIA_AUTH=headers`, `EXUVIA_API_TOKEN` or both) gives
the browser a pass of its own, never the API token, since the view's own
code runs in that browser: random, made by the server for one picture and
kept in its memory only, revoked once the picture is taken and good for
five minutes at most (`exuvia run`, which is not the server and holds no
pass it knows, lets the browser in with its `EXUVIA_API_TOKEN`). It lets
the browser read the view's page and what the view reads, as a share link lets a viewer (the page, the project, the
live updates, the view, its npm modules, its outputs and SQL, the
project's documents, and the re-run of its live nodes), and nothing else. A view that draws nothing
has no picture: the email goes with its link, and the run's log says the
view drew nothing (it is given 3 seconds to start). What a view places with `position: absolute` or
`fixed` is in the picture too. A DevTools port has no
password of its own: keep it on a private network, reachable from the
server only. A view's npm packages come from the server too (see
[npm packages for views](packages.md#npm-packages-for-views)), so the browser needs to
reach the server and nothing else. Opening a view re-runs the live nodes
it reads, as anyone's opening it does. Text in a view is set in the fonts
the browser has (the headless shell has DejaVu), so it can differ a little
from the workbench.

The same browser takes the agent's pictures of views (`screenshot_view`):
the view's current version, the whole of it up to 2000 pixels tall or one
screen of `height`, `width` pixels wide (1024; 390 for a phone), in light or
`dark` mode, at the run parameters in `params`; at most 2000 pixels a side
and 3.75 MB, what the model API takes for each of many pictures in one
conversation (with Claude, old ones are cleared from it: see "Sessions" under
[The agent](agent.md)). Claude in the built-in agent
and MCP clients get it as an image; `POST /api/tools/screenshot_view`
answers with `images: [{type, data}]`, the PNG in base64, and `exuvia tool
screenshot_view` saves it to a file and prints the path. A model behind an
OpenAI-compatible endpoint is told it was not sent, since not all of them
read images.
