# Views

A **view** is custom UI over node outputs, kept apart from the graph's
code (the canvas still draws each one under the nodes it reads). In a
notebook the UI lives in each cell and is built from Python: widget calls, or
HTML and JavaScript held in strings. Here the nodes compute outputs in Python
and SQL, and a view is front-end code that only reads them: TypeScript, React
and CSS in files of their own, with components, imports and types. The
canvas, inspector and SQL box stay as they are.

How a view works, in short ("Rendering a view" below has the detail):

1. Nodes run and store their outputs. A view never runs anything; opening
   one re-runs only the nodes marked live (see [Live nodes](live-nodes.md)).
2. The view's `view.json` names the nodes it reads. Those are the only
   outputs it can reach, and they are its edges on the graph.
3. The server compiles the view's files on the fly with Rolldown (there is
   no build step and no `npm install`), and the workbench loads the bundle
   into a sandboxed frame and renders the entry file's default export.
4. The code asks for data through the `exuvia` module: `useTable("node")` for
   a whole output, `useQuery("select …")` for DuckDB SQL over the nodes it
   reads. Tables arrive as typed Arrow data, not as HTML or JSON text.
5. When a run replaces an output the view reads, its hooks reload. When one
   of its files is saved, the frame is rebuilt.

The agent writes views with the same kind of tools it has for nodes. Whoever
wrote it, a view runs in the sandbox and can only read. What it may ask the
page to do for the person looking (copy its link, open the Share dialog, run
the nodes it reads) is listed in its `view.json`, and the page does it in its
own dialogs, after a click (see [Who is looking, and what a view can ask for](#who-is-looking-and-what-a-view-can-ask-for)).

Views are React, rendered inside the workbench. An app written in anything
else reads the same outputs over HTTP, as Arrow streams or Parquet files (see
[Binary data](http-api.md#binary-data-arrow-and-parquet)).

A view is a folder `views/<name>/` next to `nodes/` and `lib/`, holding a
`view.json` manifest and its source files:

```
views/vol_board/
  view.json
  App.tsx
  components/Chart.tsx
  styles.css
```

```json
{
  "title": "Vol board",
  "description": "Realized vol per ticker, as of the selected date",
  "runtime": "react",
  "entry": "App.tsx",
  "reads": ["rolling_vol", "universe"]
}
```

- **`reads` is the whole of what a view can see**: the outputs of those nodes,
  nothing else. Like a node's upstreams it gives the graph edges, a state, and
  the list of outputs a view depends on.
- **Rendering never runs compute.** A view reads outputs that exist; it does
  not trigger runs. Work a view needs belongs in a node it reads. The one
  exception is a node its author marked live: opening the view re-runs it
  while the view shows the output it has (see
  [Live nodes](live-nodes.md)). A view that
  lists `run` in `actions` can also offer a button that asks an editor to
  run what it reads, which they confirm in the page's dialog.
- `runtime` is `react` (the default and, for now, the only one) and `entry`
  is the component file (`App.tsx` by default; `.tsx`, `.ts`, `.jsx` or
  `.js`). `title` defaults to the folder name.
- `docs` lists the project documents whose Markdown the view shows with
  `useDoc` (`["README", "backtest", "research/notes"]`, named as
  `[[doc:…]]` names them). A view can *link* to any document, node or view
  without listing it (`<Link to="doc:backtest">`, below).
- `actions` lists what the view may ask the page to do: `copyLink`,
  `share` and `run` (see [Who is looking, and what a view can ask for](#who-is-looking-and-what-a-view-can-ask-for)).
  A view that lists none can ask for none.
- `canvas` pins the view on the graph's canvas, rendered live: `true` (a
  card 560 by 360 pixels) or `{"width": 800, "height": 400}` (280 to 1600
  wide, 180 to 1200 high). Without it the canvas shows the view as a small
  card under the nodes it reads (see [The canvas](canvas.md)).
- `card` names the picture among its files that a link to the published view
  shows (see [The card a link shows](publish-views.md#the-card-a-link-shows)).
- View names follow the node-name rule (snake_case). Files are text with one
  of `.tsx .ts .jsx .js .css .json .html .md .svg`, at most 512 KB each, or
  a picture, font, sound or 3D model (`.png .jpg .jpeg .webp .avif .gif
  .woff2 .mp3 .glb`), at most 5 MB each and 20 MB for the view's together,
  in plain relative paths (up to 8 levels); other files in the folder are not
  part of the view and `node_modules/` is ignored. A picture over the limit
  is an error on the view that names the file.
- Views are read **statically**, like nodes: a missing or broken `view.json`,
  an unknown key, a missing entry file or a `reads` entry naming a node that
  does not exist still lists the view, with a `parse_error`.
- Every file of a view is **versioned** like node files (see "Execution
  model"), so any version can be restored and a deleted view brought back.
  The file watcher picks up edits made on disk.
- Views are not shipped to a remote executor: no node can read them, so
  editing a view never ships a new project bundle.

`GET /api/project` (and `GET /api/views`) list each view with its `state` for
the requested parameter set, derived from the nodes it reads:

| `state` | |
|---|---|
| `ready` | every read node has a fresh output for this parameter set |
| `missing` | a read node has no output for it yet (`reason` names them) |
| `stale` | every read node has an output, but one is out of date or being refreshed (`reason` names them and their state) |
| `error` | the view itself is broken; `reason` is its `parse_error` |

Each view also carries `outputs`: per read node, its state, `kind` and the
`artifact_id` of the output the view would show now. Artifact ids name their
content, so a client can fetch `/api/artifacts/{node}/{artifact_id}.parquet`
once and cache it for good. For a node with several outputs, `kind` is
`multi` and `parts` lists them (`name`, `kind`, `rows`). `live` lists the
live nodes it depends on, those it reads and those upstream of them. `hash` covers
every file of the view and the project's npm packages, so a client can tell
when what the view runs changed.

## Rendering a view

The UI's **Views** mode (next to the graph) lists the views with their state
and reason, shows the nodes each one reads (click one to open it on the
canvas), lets you pick the run parameters, and renders the selected view.
Compile and runtime errors from the view are listed under it with the file
and line they came from; click the file to open it. `examples/markets` ships one
(`views/vol_board`).

**What the agent learns of it.** A view's code runs only in the browser, so
the page tells the server what each version did
(`POST /api/views/{name}/report`): that it rendered, or a compile or runtime
error with its file and line. The view's entry carries the last report for its current
version as `browser`, and the agent's view tools say it: `write_view_file`
waits a few seconds for it, so the agent sees its view crash and fixes it
instead of calling it done. For that, the workbench renders each new version
of a view once out of sight, for someone who can edit, whether or not it is
open in Views; a view nobody has rendered since it changed says so.

A view that rendered can still draw nothing, so the page sends its console
as well (`POST /api/views/{name}/log`): every `console.debug`, `log`,
`info`, `warn` and `error` of the view and of the libraries it uses (Vega
warns there about a field it did not find or an encoding it dropped), and
every error thrown, in order, each with the seconds since the view loaded
and the view file and line it came from when the stack names one.
`GET /api/views/{name}/log` returns the console of the current version, from
the page heard from last; a line repeated is counted, not kept twice, and a
console holds 300 lines. The agent gets the warnings and errors with the
result of a write (`console`) and the whole of it with `read_view_log`, so a
`console.log` it adds to a view is a way to see a value. Like the report,
the console is kept in memory, for the version that is current.

**Seeing a view.** The agent's `screenshot_view` returns a picture of the
view as a browser draws it (`width`, `height`, `dark`, `params`), so an
empty chart or a table cut off shows; it needs the headless browser of
[Pictures of views](node-email.md#pictures-of-views-a-headless-browser).

**Trying a view's controls.** Rendering without an error does not show that
a brush selects anything, so the agent can try a view as a person would.
`interact_view` takes a list of steps: an open workbench loads the view's
current version in a frame of its own, out of sight (1024 by 720 unless
`width` and `height` say otherwise, `dark` for the theme), replays them and
sends back what each did, the requests the view made meanwhile (its queries,
with their SQL) and that frame's console.

| Step | What it does |
| --- | --- |
| `{"click": sel}`, `{"hover": sel}` | in the element's middle, or `at` a place |
| `{"fill": sel, "value": text}` | type into a field, or pick a select's option |
| `{"press": "Enter", "on": sel}` | a key (`Shift+Tab` for a chord), by default on what has the focus |
| `{"drag": sel, "from": [x, y], "to": [x, y]}` | press, move in `moves` steps (8), release: a brush, a slider |
| `{"wait_for": sel}`, `{"wait_ms": 300}` | until it is there (`timeout` ms, default 5000), or a pause |
| `{"read": sel}` | the element's text, box and value, and how many match |
| `{"eval": "expression"}` | JavaScript in the view's frame, awaited, answered as JSON |

A selector is CSS, or `text=Run` for the innermost element that says so; a
place is `[x, y]` within the element, in pixels or as a share (`"25%"`).
The first step that fails ends the script, and the steps have 40 seconds
in all (past that the tool answers with no step results). `eval` sees `charts`, each Vega
chart on the page as `{el, view, spec, vgSpec}`:

```json
{ "name": "board", "steps": [
  { "drag": ".overview canvas", "from": ["25%", "50%"], "to": ["60%", "50%"] },
  { "eval": "charts[0].view.signal('brush')" },
  { "read": ".period" }
] }
```

The events are sent as a browser sends a person's: each in a task of its
own, a pointer event then its mouse event, and no mouse events after a
`pointerdown` the page cancelled (Vega cancels those its charts handle, so
code waiting for a `mouseup` there never hears one). The browser still does
not count them as a click, so a script cannot set off the view's actions
(`copyLink`, `share`, `run`); it runs in the view's sandbox and changes
nothing in the project. It needs a workbench open for someone who can edit
(the first page to claim the script runs it; a tab in the background is
slower); with none open the tool says the controls are untested. There is
no screenshot.

**A view as an app.** The view's expand button (or `?app=<view>` on the
project's address: `/?app=vol_board`, or `/p/<project>/?app=vol_board` on a
hub) opens the view on its own, full screen, with none of the workbench
around it. One floating **Tools** button in its corner holds what the
workbench offered around the view: the run parameters, a switch to the
project's other views, Run for read nodes that are missing or stale (for
editors), Copy link, Share (on a hub), Download, the colour theme and the way
back to the workbench. Parameters other than their defaults ride along in the
address as `p.<name>=<value>` (`?app=vol_board&p.as_of=2026-11-06`), so a
copied link opens the view as it was shown; a value the project refuses is
left out, with a note under Tools. `#views/<view>` opens a view in the
workbench's Views mode instead. On a hub, the Share dialog gives every view's
app address, and a share link lands on one when `?app=<view>` is added to it
(the dialog offers that when it shows a new link).

The view's **Code** tab lists its files (`view.json` first, then the entry)
and edits them in place, with TypeScript, JSX, CSS and JSON highlighting.
Ctrl+S (⌘S on a Mac) or **Save** writes the open file
(`PUT /api/views/{name}/files/{path}`), which versions it like any other edit
and rebuilds the view; compile errors from the new version show up under the
editor. Drop pictures, fonts,
sounds or 3D models on the tab, or pick them with **Add files**, to add them
to the view's folder; a picture is shown where a text file has its editor,
with the line of code that imports it, and **Delete** removes it (History
brings it back). Unsaved edits are kept per
file while you move between files, views and the graph, and a file the agent
or an editor on disk changes reloads unless you have unsaved edits to it.
The **History** tab (or **History** in the Code tab's bar, which opens it on
the file you are editing) lists every saved version of the view's files,
deleted files included, and restores one (see "Browsing and restoring code"
under "Execution model").

A view runs in an `<iframe sandbox="allow-scripts">` built from a `srcdoc`:
an opaque origin, so no cookies, no API token and no access to the page. The
frame fetches nothing at all: its Content-Security-Policy names no address
(`default-src 'none'`; images, fonts, media and `fetch` only from
`data:`/`blob:`, bytes the frame already holds) and lets only its own bootstrap script run (by nonce), plus
code that script evaluates. Nor can its code send the frame to another
address (`location.href = "https://…"`, which would carry data out in the
URL): the workbench's own policy (`frame-src 'none'`) lets the frame hold
only its `srcdoc`. The page fetches the runtime once and posts its
source to the bootstrap. (Chromium does not let an opaque-origin frame load
scripts from a local server anyway, so `<script src>` from the frame would
fail for `exuvia serve` on localhost.) The view's only way to data is asking
the page, and the page answers only for the nodes in `reads`.

The runtime (`ui/src/views/runtime.tsx`, built to
`exuvia/static/view-runtime/runtime.js` and served at
`GET /api/view-runtime/runtime.js`) is bundled with exuvia; nothing is
fetched from a CDN, so views work where exuvia has no internet. The server
compiles each view in Python with [Rolldown](https://rolldown.rs/)
(`exuvia-rolldown`, TypeScript + JSX to CommonJS, `GET /api/views/{name}/bundle`)
and the runtime renders the entry file's `export default` with React 19. A view can import:

- its own files by relative path, with or without the extension (`./Chart`,
  `../lib/format.ts`; `./dir` finds `dir/index.tsx`), never outside its folder;
- `.css` files (added to the page), `.json` (the parsed value), `.svg` (a
  `data:` URL);
- its pictures, fonts, sounds and 3D models (`.png .jpg .jpeg .webp .avif
  .gif .woff2 .mp3 .glb`), each as a URL: `import earth from "./earth.webp"`
  for an `<img src={earth}>`, a WebGL texture, `new Audio(…)` or
  `fetch(…)`. A `.css` file names them as `url("./jost.woff2")`, relative to
  itself. In the workbench the URL is a `data:` URL of the file's bytes; in a
  published view it is a file of its own (see
  [Static / edge publishing](publish-views.md));
- by bare name, what the runtime ships: `react` (+ `react/jsx-runtime`),
  `react-dom` (+ `/client`), `apache-arrow`, `vega-embed` (Vega-Lite charts)
  and `exuvia`;
- by bare name, the npm packages in the project's `package.json`
  (`recharts`, `date-fns`, `lodash-es/debounce`, `leaflet/dist/leaflet.css`;
  see [npm packages for views](packages.md#npm-packages-for-views)). Anything else is a
  compile error naming the file and the package, which the error offers to
  add (**Add recharts**).

`exuvia` is the view's API:

```tsx
import { rows, useParams, useQuery, useTable } from "exuvia";

export default function App() {
  const vol = useTable("rolling_vol");              // {data, error, loading}; data is an Arrow Table
  const top = useQuery("select * from sector_summary order by avg_vol desc limit 3");
  const [params, setParams, declared] = useParams();
  if (vol.error) return <p>{vol.error}</p>;
  return <pre>{JSON.stringify(rows(top.data), null, 2)}</pre>;
}
```

| | |
|---|---|
| `useTable(node)`, `table(node)` | a read node's current table output, as an Arrow `Table`; `useTable("fit.coefs")` for one output of a node with several |
| `useJson(node)`, `json(node)` | a read node's current JSON output (`useJson("fit.metrics")`) |
| `useQuery(sql)`, `query(sql)` | DuckDB SQL that sees only the read nodes (`<node>` and `<node>__runs`; `<node>.<name>` for several outputs), as an Arrow `Table` |
| `useParams()`, `getParams()`, `setParams(values)` | the run parameters the view shows; setting them changes which outputs it reads, never runs anything |
| `onChange(fn)` | called with the nodes whose output was replaced |
| `rows(table)` | Arrow rows as plain objects: a wide number (BIGINT, UBIGINT, HUGEINT such as a `sum` over a BIGINT column, DECIMAL) is a number when it is one exactly (an integer within ±2^53, a decimal a double gives back), else a string of its digits (`"18446744073709551615"`), a date column gives `"YYYY-MM-DD"` strings and a timestamp ISO strings (`"2024-09-25T13:05:07.123"`, ending in `Z` when the column has a time zone) |
| `useView()`, `useDark()` | the view's name, title and reads; whether the page is in dark mode |
| `useRefreshing(node?)` | true while a node the view reads (or `node`) is being re-run, such as a live node refreshing as the view opened; the hooks keep the data they have until the new output lands |
| `useRun(requestId)`, `runStatus(id)`, `onRun(fn)`, `waitForRun(id)` | follow a `run()` request by its `requestId` through `queued`, `running`, `succeeded`, `failed` or `cancelled`, with batch counts in `progress` (`completed`, `total`, `queued`, `running`, `succeeded`, `failed`, `cancelled`), per-read-node `nodes`, latest application progress per running read node in `nodeProgress` (`{completed, total, unit, phase, attempt, updatedAt}` from `exuvia.progress()`), `error`, and the `params` submitted when `run()` was called |
| `download(node \| {sql}, format, filename?)` | save a read node's whole output (`download("prices", "xlsx")`) or a query's whole result (`download({sql: "select …"}, "csv")`) as a file: `csv`, `xlsx`, `parquet` or `json`, for the parameters the view shows. The frame cannot save files itself, so the page does |
| `<Link to="doc:backtest">`, `open(to)` | a link out of the view to a project document, a node (`node:risk_model`) or another view (`view:status_board`); `open` also takes `{doc: "backtest"}` and the like. It does what a `[[doc:…]]` link in a document does: the workbench switches to it. In a view shown as an app, another view replaces this one and a node or document opens the workbench there. A plain `<a href>` leads nowhere, since the sandbox may not navigate the page and the frame may not leave its view; `open` rejects when the project has no such thing |
| `useDoc(name)`, `doc(name)` | a project document's Markdown, `{name, title, text}`, for a document listed in `docs` in the view.json; read when the view opens |
| `useAgentContext({region, selected})` | what is chosen in the view right now, for [the agent](agent.md): it answers "why is this so high?" for that region. Without it the agent knows the view, its nodes and its run parameters, and not what the view keeps to itself. JSON values, up to 4,000 characters: the choices, not the data. Several components may each say theirs |
| `useSession()`, `session()` | who is looking and where: `user`, `role`, `link`, `project`, `hub`, `surface`, `address` and `actions` (below) |
| `copyLink()`, `share()`, `run(nodes?, opts?)` | ask the page to copy the view's link, open the Share dialog, or run read nodes once the person confirms; each needs its name in `actions` in the view.json and a click (below) |

The hooks reload by themselves when an output they read is replaced (a run
finished, or the parameters changed) and keep the previous data while
reloading. The page's CSS variables (`--bg`, `--panel`, `--line`, `--text`,
`--muted`, `--accent`, `--fresh`, `--failed`, `--mono`, `--sans`) are set in
the frame and follow light and dark mode.

## Who is looking, and what a view can ask for

A view can adapt to the person looking at it, and offer buttons that do
something with the project, without being able to change anything itself.

`useSession()` (or `session()`) says who is looking and where:

| | |
|---|---|
| `user` | `{id, name}` for someone signed in (`id` their user id, `name` a user name or what comes before the `@` of their email); null when nobody signed in, as with a share link or `exuvia serve` |
| `role` | `viewer`, `editor` or `owner` (see [Sharing projects](hub.md#sharing-projects)); `owner` on a server without sharing |
| `link` | a share link let them in |
| `project` | `{id, name}`: the project's id on a hub (null on `exuvia serve`) and its name |
| `hub` | the project is on a hub |
| `surface` | where the view is shown: `workbench` (Views mode), `app` (`?app=`), `canvas` (pinned on the canvas or in the notebook), `timeline` (a post) or `chat` (shown by the agent) |
| `address` | the view's address as an app, with the parameters it shows |
| `actions` | `{copyLink, share, run}`: whether each would be done here, now |

It never carries an email address or a token. What a view is told can reach
node code, since it can set parameters and opening it re-runs live nodes, so
it gets only what it would show. Hiding a button from a viewer is for the
person's sake, not a lock: the server decides what each role may do.

**Actions.** A view asks the page, and the page does it in its own UI:

```tsx
import { useState } from "react";
import { run, share, useRun, useSession } from "exuvia";

export default function Toolbar() {
  const { user, actions } = useSession();
  const [note, setNote] = useState<string | null>(null);
  const [requestId, setRequestId] = useState<string | null>(null);
  const tracked = useRun(requestId);

  async function trigger(refresh = false) {
    const res = await run(["rolling_vol"], { refresh });
    if (res.outcome === "declined") setNote("Cancelled.");
    else if (res.outcome === "already_fresh") setNote("Already up to date.");
    else if (res.outcome === "already_running") setNote("Already running.");
    else {
      setNote(null);
      setRequestId(res.requestId);
    }
  }

  return (
    <div>
      {user && <span>Hi {user.name}</span>}
      {actions.run && <button onClick={() => trigger(false)}>Run missing/stale</button>}
      {actions.run && <button onClick={() => trigger(true)}>Refresh upstream</button>}
      {actions.share && <button onClick={() => share()}>Share</button>}
      {note && <span>{note}</span>}
      {tracked && <span>{tracked.status} ({tracked.progress.completed}/{tracked.progress.total})</span>}
    </div>
  );
}
```

```json
{ "reads": ["prices", "rolling_vol"], "actions": ["run", "share"] }
```

| | |
|---|---|
| `copyLink()` | copies `address` to the clipboard; resolves with it |
| `share()` | opens the project's Share dialog, where the person picks who can open it (the dialog offers this view's app address). On a hub that shares projects, for someone signed in |
| `run(nodes?, opts?)` | asks the person, in a dialog, to run `nodes` (each one the view reads) or, with none, the read nodes that are missing or stale, for the parameters the view shows; what they depend on that is out of date runs first. Pass `{refresh: true}` (or `run({nodes?, refresh: true})`) to re-run declared targets and their required upstream sources even when cached outputs are fresh; the confirmation dialog shows the refresh scope. Resolves with `{outcome, started, requestId, params}`: `outcome` is `"started"`, `"declined"`, `"already_fresh"`, or `"already_running"`; `started` lists the read nodes started (kept for compatibility, empty unless `"started"`); `requestId` identifies the batch when `"started"` (else `null`) and can be followed with `useRun(requestId)`, `runStatus(requestId)`, `onRun(fn)` or `waitForRun(requestId)` through `queued`, `running`, `succeeded`, `failed` and `cancelled` with `progress` and bound `params` (switching parameters mid-run never misattributes completion). For editors, and not in a timeline post or the agent's chat, which show one moment |
| `openExternal(ref)` | opens an approved HTTPS citation (`{url, node?, column?}`) in a new tab (`noopener,noreferrer`) after server-side allowlist and output verification and a trusted confirmation dialog showing the destination origin, full URL, and source output. Also available as `<ExternalLink url={...} node={...} column={...} />` |
| `connect(id)` | opens the hub OAuth 2.0 sign-in popup for an installed integration (`id`) after a trusted confirmation dialog on the host page. Resolves with `{outcome, id, integration}` (`"connected"` or `"declined"`). Pair with `useIntegrations()` / `integrations()` to read safe connection status (`connected`, `expired`, `needsReconnect` — never tokens or emails). For editors on a hub (including locked projects), and not in a timeline post |
| `action(name, args?)` | runs a declared `@exuvia.action` Python handler under `actions/<name>.py` after showing its `confirm` prompt and arguments in a trusted host confirmation dialog. Declare `"action:<name>"` in `view.json`'s `actions`. Resolves with `{outcome, action, result, refreshed}` (`"ran"` or `"declined"`). Every invocation is recorded in the hub audit log; actions default to `human_only=True` (requiring an interactive browser session and refusing agent tokens, API keys, and share links) and work on locked projects |

Three checks stand between a view and an action. The view must list it in
`actions` in its view.json, so what a view can do is read from its manifest,
not its code. A person must have just clicked or typed in the view (the
browser's user activation, with the focus in the view's frame), so a view
cannot open a dialog or start runs as it loads or on a timer: call actions
from an event handler. And the page does
it only for someone allowed to, in the page's own dialog; anything else
rejects with the reason. `useSession().actions` gives the result of the
first and last checks ahead of time, so a view shows a button only to
someone who can use it.

### Approved external citations

Views run without network access and block `<a href>`. To let readers click
a link and open an outside HTTPS site in a new tab (after confirmation):

1. **Server (`EXUVIA_EXTERNAL_LINK_DOMAINS`).** Closed by default. Set hosts
   (`example.org`), `*.nih.gov`, or `*` (allows any public HTTPS domain).
2. **Project (Settings → External links).** Closed by default (`GET`/`PUT
   /api/project/external-links`, owner only). Must list specific hosts or
   `*.subdomain` within the server ceiling (`*` is rejected per project).
3. **View.** Add `"openExternal"` to `view.json` `actions` and render
   `<ExternalLink source={{ url: row.url, node: "filings", column: "url" }}>Read</ExternalLink>`
   or call `openExternal({ url, node, column })` on click.

Only port-443 `https://` URLs (no credentials, IPs, or `localhost`) are
allowed. Unless `allow_direct_urls` (**Allow links not in a node output**) is
on, `POST /api/views/{name}/external-link` verifies the exact URL appears in a
read output. This only opens clicked tabs—views still cannot `fetch()`, and
Python node egress is unaffected.

### Versioned source files

Nodes can store raw source documents alongside their outputs using
`exuvia.attach_file(...)` (or `exuvia.push_file(...)` for push nodes),
producing an opaque `exf_...` reference tied to that exact run. Views read
and display them through the SDK:

- `<DocumentViewer file={ref} location={{ page: 2, highlight: "Revenue" }} />`
  renders safe server-extracted previews for PDF, DOCX, XLSX, CSV/TSV,
  PPTX, EML, Outlook `.msg` (including nested attachments), raster images,
  SVG (as safe text source), Markdown, plain text, and JSON without running
  scripts, macros, or active HTML. Unsupported or corrupt files fall back
  to metadata and a **Download original** button that delivers the exact
  untouched bytes.
- `registerDocumentRenderer({ name, matches, render })` registers a custom
  renderer checked before built-in renderers.
- `useFile(ref)`, `fileMeta(ref)`, `filePreview(ref)`, `fileBytes(ref)`,
  and `fileDownload(ref)` provide programmatic access.

Source file references always resolve to the exact version attached to that
run: missing files return `404`, expired versions return `410`, and
unauthorized files return `403` without silently substituting a newer file.

**The protocol** between the frame and the page is `postMessage`, defined in
one typed module, `ui/src/views/protocol.ts`. Every message carries
`channel: "exuvia-view/1"`, and each side also checks the sender (the frame's
origin is `"null"`, so the origin says nothing):

| direction | message | |
|---|---|---|
| frame → page | `boot` | the bootstrap is listening |
| page → frame | `runtime {source}` | the runtime script, evaluated by the bootstrap |
| frame → page | `ready` | the runtime loaded |
| page → frame | `load {view, params, dark, refreshing, session}` | the view's files (`{path: source}`), entry, reads, docs and actions, the parameter set, the read nodes being re-run, and who is looking |
| frame → page | `request {id, method, args}` | `table {node}`, `json {node}`, `query {sql}`, `params {}`, `setParams {params}`, `download {node \| sql, format, filename}`, `doc {name}`, `open {kind, target}`, `fileMeta {id}`, `filePreview {id, attachment?}`, `fileBytes {id, attachment?}`, `fileDownload {id, attachment?}`, `integrations {}`, `copyLink {}`, `share {}`, `run {nodes?, refresh?}`, `openExternal {url, node?, column?}`, `connect {id}` |
| page → frame | `response {id, ok, result \| error}` | Arrow IPC bytes for `table`/`query` (transferred, not copied), the value for `json`, `{params, specs}` for the parameter calls, `{outcome, started, requestId, params}` for `run`, `{outcome, url, origin, verified_from_output}` for `openExternal`, `{outcome, id, integration?}` for `connect` |
| page → frame | `changed {nodes, params}` | outputs the view reads were replaced; driven by `/api/events` |
| page → frame | `refreshing {nodes}` | the read nodes being re-run now (empty when none) |
| page → frame | `runUpdate {run}` | live status, progress, per-read-node states, error, and bound params of a tracked `run()` request |
| page → frame | `theme {dark}` | |
| page → frame | `session {session}` | who is looking, or what the view may ask for, changed |
| frame → page | `status {phase}` | `compiled`, `rendered`, or `compile`/`runtime` with `error`, `file`, `stack` |

The page refuses `table`/`json` for a node not in `reads` and sends every
data request to the view-scoped routes below, which refuse it again on the
server. It answers `doc` only for a document in `docs`, and `open` only for a
node, view or document the project has. It passes on `copyLink`, `share`,
`run`, `openExternal` and `connect` only when the view lists them in `actions` and a click asked for them,
and `run` only for nodes in `reads`.
It caches table answers by `artifact_id` (an id names its content). When the
view's files change (its `hash`), the frame is rebuilt.

**View-scoped data routes.** `GET /api/views/{name}/data/{node}` is
`/api/nodes/{node}/data` (JSON or Arrow, `?params=`) that answers 403 unless
the view reads `node`. `POST /api/views/{name}/query` is `/api/query` over a
DuckDB connection that holds only the views of the nodes in `reads` (and
their `__runs`) and is then locked: external access is off except for those
exact output files, extensions cannot load, and the configuration cannot be
changed back, so the SQL cannot `read_parquet` another node's file, `COPY`
out, `ATTACH` a file or `INSTALL` anything. `GET
/api/views/{name}/data/{node}/export` and `POST /api/views/{name}/query/export`
are the same two routes as downloads (see "Downloads").
