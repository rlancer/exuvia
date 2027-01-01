# Views

A **view** is custom UI over node outputs, kept apart from the graph's
code (the canvas still draws each one under the nodes it reads). In a
notebook the UI lives in each cell and is built from Python: widget calls, or
HTML and JavaScript held in strings. Here the nodes compute outputs in Python
and SQL, and a view is front-end code that reads them: TypeScript, React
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
wrote it, a view runs in the sandbox and can only read outputs unless its
manifest explicitly declares editable tables (`edits`) or actions (`actions`).
What it may ask the page to do for the person looking (copy its link, open the
Share dialog, run the nodes it reads, chat with the agent, open approved
external links, connect an integration, or run a declared project action) is
listed in its `view.json`, and the page does it, after a click (see
[Who is looking, and what a view can ask for](#who-is-looking-and-what-a-view-can-ask-for)).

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
  [Live nodes](live-nodes.md)). A view that lists `run` in `actions` can also
  offer a button with which an editor — or a viewer the owner allows — runs
  what it reads.
- `runtime` is `react` (the default and, for now, the only one) and `entry`
  is the component file (`App.tsx` by default; `.tsx`, `.ts`, `.jsx` or
  `.js`). `title` defaults to the folder name.
- `edits` lists the [editable tables](editable-tables.md#in-your-own-app)
  whose rows people can change in the view, and no others.
- `docs` lists the project documents whose Markdown the view shows with
  `useDoc` (`["README", "backtest", "research/notes"]`, named as
  `[[doc:…]]` names them). A view can *link* to any document, node or view
  without listing it (`<Link to="doc:backtest">`, below).
- `actions` lists what the view may ask the page to do: `copyLink`,
  `share`, `run`, `ask`, `openExternal`, `connect`, and declared project
  actions `"action:<name>"` (see
  [Who is looking, and what a view can ask for](#who-is-looking-and-what-a-view-can-ask-for)).
  A view that lists none can ask for none.
- `canvas` pins the view on the graph's canvas, rendered live: `true` (a
  card 560 by 360 pixels) or `{"width": 800, "height": 400}` (280 to 1600
  wide, 180 to 1200 high). Without it the canvas shows the view as a small
  card under the nodes it reads (see [The canvas](canvas.md)).
- `card` names the picture among its files that a link to the published view
  shows (see [The card a link shows](publish-views.md#the-card-a-link-shows)),
  and `publish` configures automatic post-run static refresh (see
  [Static / edge publishing](publish-views.md)).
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
project's other views, Refresh (check for newer data now), Run for read nodes
that are missing or stale (for editors, and viewers the owner lets run),
Request access (for viewers), Copy link, Share (on a hub), Download, the
colour theme and the way back to the workbench. Parameters other than their defaults ride along in the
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

A view runs in an `<iframe sandbox="allow-scripts allow-forms">` built from a
`srcdoc`: an opaque origin, so no cookies, API token or page access.
`allow-forms` lets React `<form onSubmit={(e) => { e.preventDefault(); … }}>`
and Enter-to-submit work, while the frame's CSP (`form-action 'none'`) still
blocks form navigation or network submission if `preventDefault()` is omitted.
The CSP names no address (`default-src 'none'`; images, fonts, media and
`fetch` only from `data:`/`blob:`) and runs only its nonced bootstrap and code
it evaluates; the workbench's `frame-src 'none'` stops `location.href` from
leaving `srcdoc`. The page fetches the runtime once and posts its source to the
bootstrap (opaque-origin frames cannot load localhost scripts anyway). The view
gets data only by asking the page, which answers only for `reads`.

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
| `useTable(node)`, `table(node)` | read node's table output as an Arrow `Table` (`"fit.coefs"` for one output of a multi-output node) |
| `useJson(node)`, `json(node)` | read node's JSON output (`useJson("fit.metrics")`) |
| `useQuery(sql)`, `query(sql)` | DuckDB SQL over read nodes (`<node>`, `<node>__runs`, `<node>.<name>`), returning an Arrow `Table` |
| `useSearch(node, opts)`, `search(node, opts)` | BM25/phrase search over a read node declaring `search=...`, with filters and snippets |
| `useParams()`, `getParams()`, `setParams(values)` | run parameters shown; setting them switches outputs, never runs compute |
| `onChange(fn)` | called with read nodes whose output was replaced |
| `rows(table)` | Arrow rows as plain objects: wide integers/decimals stay numbers when exact else digit strings; dates `"YYYY-MM-DD"`; timestamps ISO strings (`Z` when zoned) |
| `useView()`, `useDark()` | `{name, title, reads, edits, docs, actions}`; whether dark mode is active |
| `useRefreshing(node?)` | true while a read node (or `node`) is re-running; hooks keep previous data until the new output lands |
| `useRun(id)`, `runStatus(id)`, `onRun(fn)`, `waitForRun(id)` | track a `run()` `requestId` through `queued`/`running`/`succeeded`/`failed`/`cancelled` with `progress`, per-node `nodes`, `nodeProgress` (from `exuvia.progress()`), `error`, and `params` |
| `download(node \| {sql}, format?, filename?)` | download a read output or query result as `csv` (default), `xlsx`, `parquet` or `json` for current params |
| `<Link to="doc:backtest">`, `open(to)` | navigate to a project doc, `node:<name>`, or `view:<name>` (plain `<a href>` is blocked in the sandbox) |
| `useDoc(name)`, `doc(name)` | project document `{name, title, text}` for a doc listed in `docs` |
| `<EditableTable table="theme_notes" />`, `useEditable(table)` | editable table listed in `edits` ([In your own app](editable-tables.md#in-your-own-app)) |
| `useAgentContext({region, selected})` | tells [the agent](agent.md) what is selected in the view (JSON, up to 4,000 chars) |
| `useAgent()`, `ask(text)`, `stopAgent()`, `resetAgent()`, `<AgentAnswer>` | [in-view agent chat](view-chat.md) in the view's own design |
| `useSession()`, `session()` | `{user, role, link, project, hub, surface, address, actions, chatRequest}` (below) |
| `copyLink()`, `share()`, `run(nodes?, opts?)`, `openExternal(ref)`, `connect(id)`, `action(name, args?)` | declared host actions; each requires its name in `view.json` `actions` and user activation (below) |

Hooks reload automatically when read outputs or parameters change, keeping
previous data while loading. CSS variables (`--bg`, `--panel`, `--panel-2`,
`--line`, `--text`, `--muted`, `--faint`, `--accent`, `--fresh`, `--stale`,
`--running`, `--failed`, `--mono`, `--sans`) follow light and dark mode.

## Who is looking, and what a view can ask for

A view adapts to the viewer and offers declared buttons without changing
anything directly. `useSession()` (or `session()`) returns:

| | |
|---|---|
| `user` | `{id, name}` when signed in; `null` on share links or `exuvia serve` |
| `role` | `viewer`, `editor` or `owner` ([Sharing projects](hub.md#sharing-projects)); `owner` without sharing |
| `link` | `true` when opened via a share link |
| `project` | `{id, name}` (`id` is `null` on `exuvia serve`) |
| `hub` | whether the project is on a hub |
| `surface` | `workbench`, `app`, `canvas`, `timeline`, or `chat` |
| `address` | the view's `?app=` URL with current parameters |
| `actions` | `{copyLink, share, run, ask, openExternal, connect}`: whether each is allowed here |
| `chatRequest` | `"open"` if a viewer may ask the owner for chat, `"sent"` once asked, or `null` |

No email or token is exposed. Hiding buttons is for UX only; the server
enforces every role check.

**Actions.** A view asks the host page, which acts in its own UI:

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
    else { setNote(null); setRequestId(res.requestId); }
  }

  return (
    <div>
      {user && <span>Hi {user.name}</span>}
      {actions.run && <button onClick={() => trigger(false)}>Run</button>}
      {actions.run && <button onClick={() => trigger(true)}>Refresh</button>}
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
| `copyLink()` | copies `address` to the clipboard and resolves with it |
| `share()` | opens the hub Share dialog (for signed-in users on hubs with sharing) |
| `run(nodes?, opts?)` | runs missing/stale read `nodes` (default all) and stale upstreams for current params; `{refresh: true}` re-runs even when fresh. Starts immediately with a short notice (only locked projects with `run_confirm` prompt). Resolves `{outcome, started, requestId, params}` (`"started"`, `"declined"`, `"already_fresh"`, `"already_running"`), trackable via `useRun(requestId)`. For editors, and viewers [the owner lets](hub.md#sharing-projects) (without `refresh`); disabled in timeline posts and chat |
| `openExternal(ref)` | opens an approved HTTPS citation (`{url, node?, column?}`) in a new tab after server allowlist/output verification and confirmation dialog. Also `<ExternalLink source={{ url, node?, column? }}>…</ExternalLink>` |
| `connect(id)` | opens hub OAuth 2.0 sign-in for integration `id` after confirmation (`{outcome, id, integration}`). Pair with `useIntegrations()` / `integrations()` for safe status (`connected`, `expired`, `needsReconnect`). Editors on a hub (including locked projects), not timeline posts |
| `action(name, args?)` | runs `@exuvia.action` handler `actions/<name>.py` after confirmation (`"action:<name>"` in `actions`). Resolves `{outcome, action, result, refreshed}`, recorded in the audit log; defaults to `human_only=True` (interactive browser session only) and works on locked projects |

Three checks guard actions: declaration in `view.json` `actions`, browser user
activation from a click/key inside the frame, and server-side permission.
`copyLink`, `run` (unless `run_confirm` is set on a locked project) and `ask`
act directly without a modal; `share`, `openExternal`, `connect`, `action` and
`useAgent().request()` open a host dialog. `useSession().actions` reflects the
manifest and permission checks ahead of time.

### Approved external citations

Views have no network access and block `<a href>`. To allow clicked HTTPS links:

1. **Server (`EXUVIA_EXTERNAL_LINK_DOMAINS`).** Closed by default; accepts hosts (`example.org`), `*.nih.gov`, or `*`.
2. **Project (Settings → External links).** Owner-only (`GET`/`PUT /api/project/external-links`); lists specific hosts or `*.subdomain` within the server ceiling (`*` rejected).
3. **View.** Add `"openExternal"` to `actions` and use `<ExternalLink source={{ url, node, column }}>Read</ExternalLink>` or `openExternal({ url, node, column })`.

Only port-443 `https://` URLs (no credentials, IPs, or `localhost`) are
allowed. Unless `allow_direct_urls` is on, `POST /api/views/{name}/external-link`
verifies the URL appears in a read output.

### Versioned source files

Nodes attach raw files with `exuvia.attach_file(...)` (or `exuvia.push_file(...)`),
yielding `exf_...` ids tied to that run:

- `<DocumentViewer file={ref} location={{ page: 2, highlight: "Revenue" }} />`
  shows safe server-extracted previews (PDF, DOCX, XLSX, CSV/TSV, PPTX, EML,
  `.msg` with attachments, images, SVG text, Markdown, text, JSON) with a
  **Download original** fallback for untouched bytes.
- `registerDocumentRenderer({ name, matches, render })` adds custom renderers.
- `useFile(ref)`, `fileMeta(ref)`, `filePreview(ref)`, `fileBytes(ref)`, and
  `fileDownload(ref)` provide programmatic access (`404` missing, `410`
  expired, `403` unauthorized).

**The protocol** (`ui/src/views/protocol.ts`) uses `postMessage` with
`channel: "exuvia-view/1"` and sender checks:

| direction | message | |
|---|---|---|
| frame → page | `boot`, `ready` | bootstrap listening / runtime loaded |
| page → frame | `runtime {source}` | runtime script evaluated by bootstrap |
| page → frame | `load {view, params, dark, refreshing, session}` | pre-compiled `ViewBundle` (`{name, title, entry, reads, edits, docs, actions, bundle}`), params, refreshing nodes, session |
| frame → page | `request {id, method, args}` | SDK call (`table`, `json`, `query`, `search`, `download`, `doc`, `open`, `params`, `setParams`, `copyLink`, `share`, `run`, `openExternal`, `connect`, `integrations`, `action`, file, editable-table, and `ask*` methods) |
| page → frame | `response {id, ok, result \| error}` | transferred Arrow IPC bytes (`table`/`query`) or JSON result |
| page → frame | `changed`, `refreshing`, `runUpdate`, `tables`, `agent`, `theme`, `session`, `script` | live updates from `/api/events`, tracked runs, editable tables, in-view chat, theme/session changes, and `interact_view` scripts |
| frame → page | `status`, `console`, `context`, `input`, `scripted` | render/compile status, forwarded console logs, `useAgentContext`, user activation, and `interact_view` results |

The host enforces `reads` (`table`/`json`/`search`), `docs` (`doc`), `edits`
(editable tables), and `actions` + user activation (`copyLink`, `share`, `run`,
`ask`, `askRequest`, `openExternal`, `connect`, `action`), caching table
responses by `artifact_id` and rebuilding the frame when `hash` changes.

**View-scoped data routes.** `GET /api/views/{name}/data/{node}` (403 unless in
`reads`), `GET`/`POST /api/views/{name}/query` (locked DuckDB exposing only
`reads` and their `__runs`, no external access or extensions),
`POST /api/views/{name}/search/{node}`, and `/export` variants enforce the same
scope on the server.
