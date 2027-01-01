# Embedding / using it inside another app

Everything the UI does is a plain HTTP call, so a host app can drive exuvia
headlessly or iframe the UI:

| Route | |
|---|---|
| `GET /api/project` | graph + per-node status, every view with its state (`?params={...}` for one parameter set), and which package lists the project has (`manifests`: `pyproject.toml`, `package.json`) |
| `GET /api/config` | `{ai_enabled, model, project, executor, scheduler, version, file_max_bytes}`: whether the agent has a model and which, the project's name, the executor's kind, the scheduler (`internal` or `external`) and the biggest file a folder takes |
| `PATCH /api/project` | rename (`name`: one line, at most 100 characters; empty goes back to the id), say what it is about (`description`: at most 500 characters; `tags`: the whole list, at most 12 of 30 characters; empty takes them out), set the timezone |
| `GET /api/params`, `PUT/DELETE /api/params/{name}` | run parameters and the values that have run |
| `GET /api/env` | the project's environment variables, the requests to set one and the proposed changes waiting for approval (`{variables: [{name, secret, value, readable, updated_at, updated_by}], requests: [{name, reason, origin, at}], changes: [{name, value, current, source?, reason, origin, at}]}`); a secret's `value` is always `null`, and `readable` is false for one the server cannot decrypt |
| `DELETE /api/env/requests/{name}` | dismiss a request to set `name` (the agent's `request_secret`); `GET /api/env` lists them under `requests` |
| `POST /api/env/changes/{name}`, `DELETE /api/env/changes/{name}` | approve (`{value}`: the proposed value you were shown; 409 when the proposal changed since, 404 when none waits) / decline a proposed change to a plain variable (the agent's `request_env`); `GET /api/env` lists them under `changes` |
| `PUT /api/env/{name}`, `DELETE /api/env/{name}` | set one (`{value, secret}`; secret by default) / remove one. The value is saved with `\n` line endings and no surrounding whitespace (one final newline when it has several lines), and a secret encrypted. Without `value` the saved one is kept, which makes a plain variable secret; a secret becomes plain only with a new value |
| `GET /api/packages` | the project's packages (from its `pyproject.toml`), what is installed, the install status and log, and agent requests waiting for approval |
| `POST /api/packages` | `{"add": [...], "remove": [...]}`: edit the list; a change that does not resolve is a 400 with uv's explanation and changes nothing. The install runs in the background (`packages` events) |
| `PUT /api/packages/manifest` | replace `pyproject.toml` (`{"text"}`) and install from it |
| `POST /api/packages/retry` | install the current list again after a failure |
| `POST /api/packages/requests/{id}/approve`, `DELETE /api/packages/requests/{id}` | install or dismiss what the agent asked for |
| `GET /api/npm` | the npm packages views may import (from the project's `package.json`), the ones every view has and the file's text (`manifest`) |
| `POST /api/npm` | `{"add": [...], "remove": [...]}`: edit the list; each package added is checked on the CDN first, and one without a version is pinned. A package the CDN can't serve is a 400 and changes nothing |
| `GET /api/views/{name}/packages` | the npm modules a view imports, for the page to post into its frame: `entries` (import to module id), `modules` (module id to source), `errors` (import to why it could not be fetched) and `declared` |
| `GET/PUT/DELETE /api/nodes/{name}` | read / write / delete a node file. `GET` also answers the file's `source_hash`; a `PUT` with `base` (that hash) is refused with a 409 when the file is no longer what the edit started from, its `detail` saying what the file is now (`source`, `source_hash`) and the `revision` that saved it. Without `base` it writes whatever is there |
| `GET /api/files`, `GET/PUT/DELETE /api/files/lib/{path}.py` | list / read / write (`{"source", "base"}`) / delete shared helper modules; each answer names the nodes that import the file (`used_by`). `GET` and `PUT` also answer the file's `source_hash`; a `PUT` with `base` (that hash, or `""` for a file that was not there) is refused with the same 409 as a node's when the file is no longer what the edit started from. Without `base` it writes whatever is there. Paths outside `lib/`, other extensions and `..` are rejected (400) |
| `GET /api/docs`, `GET/PUT/DELETE /api/docs/{path}` | list (path, short name, title, size) / read / write (`{"source", "base"}`) / delete the project's documents: `README.md` and Markdown under `docs/`; `{path}` is the full path or short (`plan` is `docs/plan.md`). A write answers with `broken_links`, its `[[…]]` links that name nothing. `GET` and `PUT` also answer the document's `source_hash`; a `PUT` with `base` (that hash, or `""` for a document that was not there) is refused with the same 409 as a node's when the document is no longer what the edit started from, so a read → change → write can't overwrite a save made in between. Without `base` it writes whatever is there. Other paths are rejected (400) |
| `POST /api/docs-restore/{path}` | make a saved version (`{hash}`) of a document current again; brings back a deleted one |
| `GET /api/stages`, `PUT/DELETE /api/stages/{name}` | the graph's stages (see "The canvas") / create or change one (`{"nodes", "title", "description"}`; its nodes move out of any other stage) / remove one, keeping its nodes |
| `GET /api/views` | every view with its state (`?params=`), as in `/api/project` |
| `GET/PUT/DELETE /api/views/{name}` | one view with its parsed manifest and every file's source / create it or replace its `view.json` (body: the manifest) / delete the folder |
| `GET/PUT/DELETE /api/views/{name}/files/{path}` | read / write (`{"source"}`) / delete one file of a view (`App.tsx`, `components/Chart.tsx`). A picture, font, sound or 3D model's `source` is its bytes as a base64 `data:` URL. Paths outside the view folder, `..`, absolute paths and other extensions are rejected (400); writes return the view |
| `POST /api/views/{name}/restore` | make a saved version (`{path, hash}`) of one view file current again; brings back a deleted file or view |
| `GET /api/views/{name}/data/{node}` | `/api/nodes/{node}/data` for a view: 403 unless the view's `reads` lists `node` |
| `POST /api/views/{name}/refresh` | re-run the live nodes a view depends on, for `{params}` (see "Live nodes"); viewers may call it |
| `POST /api/views/{name}/run` | bring `nodes`, each one the view reads (default: all of them), and what they need that is out of date, up to date for `{params}`; what is fresh does not run again. Only for a view with `run` in its `actions` (403 otherwise); answers as `POST /api/run` does, `wait` included. Viewers may call it where the project's owner lets them (see [Sharing projects](hub.md#sharing-projects)) |
| `POST /api/views/{name}/report` | what the page saw rendering a version of the view: `{hash, phase, error, file, line}`, `phase` being `rendered`, `compile` or `runtime`; shown as `browser` in the view's entry until the view changes (see "Rendering a view") |
| `POST /api/views/{name}/log` | what one frame of a version of the view wrote to its console, a batch at a time: `{hash, render, entries}`, `render` an id the page makes up for the frame, each entry `{level, text, file, line, ms, phase}` with `level` one of `debug`, `log`, `info`, `warn`, `error`, `ms` since the frame loaded and `phase` (`compile` or `runtime`) on an error thrown rather than logged; at most 200 entries a request |
| `GET /api/views/{name}/log` | the console of the view's current version, from the frame heard from last: `{name, hash, state, browser, entries, more, at, renders}`, each entry with a `count` (the same line in a row), `more` the entries past the 300 a console holds |
| `POST /api/views/{name}/tasks/{id}/claim` | for the workbench: take a script the agent's `interact_view` wants replayed in the view (a `view_task` event on `/api/events` names it): `{id, view, steps, width, height, dark}` for the first page to ask, 409 for the others, 404 once nobody waits for it |
| `POST /api/views/{name}/tasks/{id}/result` | for the workbench: what the page that claimed a script made of it: `{steps, requests, console, dark}`, or `{error, console, dark}` when the view did not render |
| `GET /api/views/{name}/bundle` | the view's server-compiled Rolldown bundle (`{ok, code, css, css_warnings, line_map, npm, error}`) |
| `GET/POST /api/views/{name}/query` | `/api/query` for a view (`GET` supports `?sql=`, `?limit=`, `?params=`, `?geometry=`, `?v=` with `If-None-Match`/`304`): only the nodes in its `reads` exist, and the connection cannot open other files (see "Rendering a view") |
| `POST /api/views/{name}/search/{node}` | BM25/phrase search over a read node that declares `search=...` (`403` unless `node` is in `reads`) |
| `GET /api/views/{name}/data/{node}/export`, `POST /api/views/{name}/query/export` | the two routes above as downloads, like `/api/nodes/{node}/export` and `/api/query/export` |
| `POST /api/nodes` | create from a template |
| `POST /api/nodes/{name}/run` | run a node; `{"wait": seconds}` waits and returns the same report the agent's `run_node` gets (status, error + log tail, or schema, rows and first rows; `running: true` if still going) |
| `GET /api/runs`, `GET /api/nodes/{name}/runs`, `GET /api/runs/{run_id}`, `POST /api/runs/{run_id}/cancel` | list recent runs (whole project or one node), inspect one run (status, logs, inputs), or cancel a queued/running run |
| `POST /api/nodes/{name}/push` | upload a push node's output: Parquet or JSON as the body (or empty when `?drop_partitions=` is given), `?params=` a JSON object, `?note=` a line for the log, `?format=`, `?attach_files=` staged file ids, `?retract=` a JSON array of `{partition_by, *key}` objects to withdraw alongside the upload on a keyed merge push node, `?drop_partitions=` a JSON array of partition values to remove on a partitioned push node, `?cascade=false` to start nothing downstream (see [Push nodes](push-nodes.md)); when the output is new, `cascade` in the answer lists what it started, `up_to_date` and `already_running` what it left alone, as for `POST /api/cascade`; when the data is what was there already (`receipt.changed` is false), nothing is started and all three are empty; 422 when the data can't be read |
| `POST /api/folders` | make a folder of files, `{name, description}`: a node with `files=True` (see [Files](files.md)) |
| `GET /api/folders/{name}` | its files, each with its `versions`, what `read_by`, and what was taken out but is kept for earlier runs |
| `DELETE /api/folders/{name}` | take back a folder nothing was ever added to; 400 when it has or had a file, or a node reads it |
| `POST /api/folders/{name}/check` | what adding files would do, before any is sent: `{files: [{name, size, sha256}]}` answers a `status` for each, `new`, `changed`, `same` or, without a `sha256`, `unknown` |
| `POST /api/folders/{name}/files?filename=` | upload one file, the request's body, to be added by `change`; 413 over `EXUVIA_FILE_MAX_MB` |
| `POST /api/folders/{name}/change` | `{add: [{id, keep_both}], remove: [names], cascade}`: add uploaded files and take others out, as one new version of the folder; the second of two files with one name is kept beside the first, as `name (2)` |
| `POST /api/folders/{name}/discard` | `{ids}`: give up uploads that were not added; those left alone go after a day |
| `POST /api/folders/{name}/erase` | `{name, cascade}`: delete a file and all its versions for good, for earlier runs too |
| `GET /api/folders/{name}/table?file=&sheet=` | a spreadsheet of the folder as a table: its `sheets`, `columns` and first `rows` |
| `POST /api/folders/{name}/table`, `POST /api/folders/{name}/text` | make the node that reads one spreadsheet, `{file, sheet, name}`, or the text of every file, `{name}` |
| `GET /api/tables/{name}?offset=&limit=&find=&show=` | an [editable table](editable-tables.md) for its editor: its `columns`, a page of `rows` (each with its `key`, the `source` node's values and the `row` entered), `counts`, and the `state` of the last save: `applied`, `publishing`, `waiting` or `failed`, with `updating` while what follows from the table runs and `behind` when some of that failed. `show` is `all`, `missing`, `entered` or `unmatched` |
| `POST /api/tables/{name}/rows` | save rows as one revision, all or none: `{request_id, edits: [{key, base, set, unset, delete}]}`. `base` is the row's `revision` as you read it, 0 for a new row: 409 with `conflicts` when it has changed since. 422 with `errors` says which values the table doesn't take. The same `request_id` sent again saves nothing twice. With an agent token only where the table's code says [`agents=True`](editable-tables.md#agents), else 403 |
| `POST /api/tables/{name}/check` | what pasted rows would do: `{rows: [{column: text}]}` answers for each its `status` (`new`, `changed`, `same`, `wrong`), `errors`, and the `edit` to save |
| `GET /api/tables/{name}/changes?before=&key=` | every save, newest first, with who made it and each row `before` and `after`; `key` (JSON) for one row |
| `POST /api/tables/{name}/revert` | `{request_id, revision}`: undo one save, as a new one; 409 when a row it changed was changed again since |
| `POST /api/tables/{name}/publish` | apply what is saved now; answers the `state` |
| `/api/views/{view}/tables/{name}`, and its `/changes`, `/rows`, `/revert`, `/publish` | the same for a view, which reaches only the tables in its `edits` |
| `POST /api/cascade` | `{"nodes": [...], "params": {...}, "wait": seconds}`: run what is downstream of all the named nodes in one cascade, after pushing them with `?cascade=false`: `cascade` lists what it started, `up_to_date` what was already fresh, `already_running` what a run already going brings up to date (`{node: run id}`); with `wait`, reports as `POST /api/run` does |
| `POST /api/run` | bring the graph (or named nodes) up to date for a parameter set (`wait` as above: per-node status and each failure's error + log tail; `cached` names the run that made each output found current); `force: true` re-runs them even when fresh |
| `POST /api/actions/{name}` | invoke a declared `@exuvia.action` Python handler (`actions/<name>.py`; `human_only=True` by default, refusing agent tokens, API keys and share links) |
| `GET /api/guide` | the agent's instructions for this project (conventions, parameters, project notes) and its tools with their input schemas, for an outside agent writing nodes over HTTP. `topics` names its parts, `?topic=` returns one of them, and `brief` is the few lines an MCP client gets as it connects |
| `POST /api/tools/{name}` | run one of those tools with the body as its input, as the agent would: `{"ok", "text", ...}`. A failed tool or a rejected input is still a 200 with `ok: false` and `text` saying why; an unknown tool is a 404. `exuvia mcp --url` relays MCP tool calls here (see "MCP") |
| `POST /api/run-stale` | refresh everything stale |
| `POST/GET/DELETE /api/backfill` | replay a list or date range of parameter values |
| `GET /api/nodes/{name}/data` | a node's output (`?params=` or `?run_id=`, `?limit=`, `?offset=`, `?partitions=`, `?geometry=`): JSON rows, an Arrow stream, or `Accept: application/geo+json` (see "Binary data"). JSON holds 200 rows unless `?limit=` says otherwise, 5,000 at most, with `total`, `limit` and `truncated` (more rows follow `offset`), and a `note` naming `/export` when they do. `?limit=` and `?offset=` read it a page at a time (with `?run_id=`, every page from the same run), as the Data tab does; for every row use `/export`. `?format=` answers as `/export` does. For a node with several outputs, `kind: "multi"` and its `parts`; `?part=` reads one |
| `GET /api/nodes/{name}/stats` | a table output's overview from its Parquet footers alone, no row read (`?params=`, `?run_id=`, `?part=` as for `/data`): `rows`, `files`, `row_groups`, `bytes` on disk, `uncompressed_bytes`, `compression`, `created_by`, and per column its `type`, `nulls`, `min`, `max` and `bytes`; a figure the writer did not record is `null`. What the Data tab shows over its rows: each column header's missing values, min and max, and the output's shape, missing values and size |
| `GET /api/nodes/{name}/partitions` | the stored partition files of a partitioned node (`?params=`; see [Partitioned nodes](partitioned-nodes.md)) |
| `POST /api/nodes/{name}/search` | BM25/phrase full-text search over a node declaring `search=...` (`{query, limit, filters, params}`) |
| `GET/PUT /api/nodes/{name}/state`, `GET/POST /api/nodes/{name}/publish` | inspect or update a node's [`exuvia.state()`](state.md) / check or trigger external [publishing](publishing.md) |
| `GET /api/nodes/{name}/export` | a node's whole output, every row, as a file to save (see "Downloads"): `?format=` `csv`, `xlsx`, `parquet`, `json` (`json` only for a JSON output) or `geojson`, or `zip` for every output of a node with several; `?params=`, `?run_id=`, `?part=`, `?partitions=` and `?geometry=` pick the output as for `/data`; `?filename=` names it |
| `GET/HEAD /api/artifacts/{node}/{artifact_id}.parquet` (or `.json`, `.zip`) | the stored file of one output, byte for byte, with `Range` support (see "Binary data") |
| `GET/HEAD /api/artifacts/{node}/{artifact_id}/{part}.parquet` (or `.json`) | one output of a node with several, as a file of its own |
| `GET /api/nodes/{name}/history` | the node's stored output per parameter set (with the `code_hash` each was computed with) |
| `GET /api/code/revisions` | saved versions of the code, newest first (`?node=` for one node, `?view=` for one view's files, deleted ones included, `?path=` for one file); each says how it was saved (`origin`), by whom (`author`, when signed in) and whether it is current. `?after=<revision id>` instead pages through every revision oldest first from the one after it (`?after=` with no id: from the first; `limit` up to 1000), as `exuvia mirror` reads them |
| `GET /api/code/blobs/{hash}` | the text of one saved version (a view's picture or font: its `data:` URL) |
| `GET /api/code/tags` | every tag, newest first: `name`, `revision`, `message`, `author`, `created_at`, how many `files` it holds and how many of them differ from the code now (`changed_since`) |
| `POST /api/code/tags` | tag the code as it is now: `{"name", "message"}`, or an earlier save with `"revision"`; 409 when the name is taken |
| `GET /api/code/tags/{name}` | a tag and every file it holds beside the file now (`status`: `same`, `changed`, `deleted` or `added` since; `hash` is its version at the tag); `?path=` for one file's text at the tag |
| `DELETE /api/code/tags/{name}` | remove a tag; the code it named stays in the history |
| `GET /api/code/archive` | the project's code as a .zip (nodes, `lib/` helpers, views, actions, docs, `exuvia.json`, `pyproject.toml`, `uv.lock`, `package.json`; never `.env` or outputs); `?node=` for one node and the helpers it imports, `?view=` for one view |
| `POST /api/nodes/{name}/restore` | make a saved version (`{hash}`) current again; brings back a deleted node |
| `GET /api/runs/{run_id}/source` | the exact code a run executed |
| `POST /api/nodes/{name}/filter` | the SQL condition that keeps the rows `prompt` describes of a table output (`{prompt, part, params}`; `part` picks one output of a node with several): `{"where": ...}`, written by the configured model from the table's columns, first rows and the values of its text columns that have few, and checked against the table (asked once more with DuckDB's error when it does not run). Filter with it in `POST /api/query`: `select * from <node> where (<where>)`. 400 with no model configured, 422 when the request is not a filter or the condition does not run, 502 when the model fails or takes over a minute. For editors |
| `POST /api/query` | DuckDB SQL over all outputs (`{sql, limit, offset, params, geometry}`): JSON rows, an Arrow stream, or `Accept: application/geo+json` (see "Binary data"). JSON holds 500 rows unless `limit` says otherwise, 5,000 at most, and says how it was cut: `limit` (the rows it was cut to) and `truncated` (more rows follow), with a `note` naming `/api/query/export` when they do. `offset` skips rows first, to read a result a page at a time; each page runs the query again, so give it an order that leaves no ties, and for the whole result use `/api/query/export`. It cannot open other files or the network (see "Execution model") |
| `GET /api/sql/tables`, `GET /api/sql/dictionary` | what the SQL editors complete: the tables `/api/query` reads (`?params=` JSON) with their columns, and DuckDB's functions (signatures and documentation), keywords and types |
| `GET /api/catalogs`, `GET /api/catalogs/{id}` | discovered data catalog plugins (bundled, `exuvia.catalogs` entry points, `EXUVIA_CATALOGS`, project `catalogs/*.json`) with readiness, missing env vars and attach snippets, and in the list `invalid`: the project's manifests that are not valid (`file`, `id`, `error`) (see [Data sources](data-sources.md)) |
| `GET /api/catalogs/{id}/browse` | strictly read-only live catalog explorer (`?schema=`, `?table=`, `?limit=20`, max 100): lists schemas, tables, or a bounded preview with column types, sample rows and `-- store: view` / materialized SQL snippets |
| `POST /api/catalogs/install`, `DELETE /api/catalogs/{id}` | install (`{"manifest": {...}}`) or remove a project-local declarative JSON catalog under `catalogs/<id>.json` (for editors) |
| `POST /api/query/export` | the whole result of `{sql, params, format, filename, geometry}` as a file to save, in `csv`, `xlsx`, `parquet`, `json` or `geojson` |
| `POST /api/nodes/{name}/schedule` | set, clear, pause or resume a schedule |
| `GET/POST/DELETE /api/nodes/{name}/schedule/authorization`, `POST /api/delegation/clear-outputs` | manage delegated schedule authorization and clear restricted delegated outputs |
| `POST /api/schedule/tick` | evaluate schedules now (for external schedulers) |
| `GET /api/schedule` | when the graph runs by itself: `nodes` (each scheduled node, soonest first: `cron`, `source`, `paused`, `next`, `upcoming` fire times, `last` scheduled run, `cascades`), `live` (live nodes and the views that refresh them), `timezone` and `scheduler` |
| `GET /api/timeline`, `GET /api/timeline/{id}`, `GET .../view`, `GET .../data/{node}`, `POST .../query` | list and read [timeline](timeline.md) posts and query their pinned view snapshots |
| `GET /api/storage`, `POST /api/storage/verify` | inspect project storage usage (`#storage`) / verify durable S3 objects against stored records |
| `GET /api/access`, `GET /api/about` | caller's project access (`role`, `may`, etc.) / running version and PyPI update status |
| `GET /api/events` | SSE: graph changes, run status, live logs, scripts for an open workbench to replay in a view (`view_task`), and who is here (`presence`). With `?session=<id>` (the tab's own) the tab is here while the stream is open |
| `GET /api/presence`, `POST /api/presence` | who has the workbench open, on which node / say what this tab is on (`{session, node, editing}`; a viewer may), again every 30 s: a session not heard from for 90 s is off the list |
| `GET /api/me` | who the request is from: `{auth, user, tokens, mirrors, agent_mcp, run_identity, host}`, `user` being `{id, user, email, method, uid, role}` (`id` the name records show, `uid` the user id) or null (in a hub, at `<url>/api/me`); `tokens`, whether people can make agent tokens and data keys here; `agent_mcp`, whether outside MCP servers are enabled; `host`, what an app hosting the server adds (`home`, `actions`, `account_links`, `project_ids`, and optional `brand`, `nav`, `admin_links`) |
| `GET/POST /api/me/tokens`, `DELETE /api/me/tokens/{id}` | list, create (`exv_...` shown once) or revoke personal agent tokens |
| `GET /api/me/mcp`, `PUT/DELETE /api/me/mcp/{name}`, `POST .../test`, `POST/DELETE .../oauth`, `POST /api/me/mcp/presets/{name}/connect`, `GET /api/mcp/presets`, `PUT/DELETE /api/mcp/presets/{name}` | manage account-wide outside MCP servers for the built-in agent and admin-offered presets (see [Outside MCP servers](agent.md)) |
| `GET /api/users`, `PATCH /api/users/{id}`, `GET /api/users/links`, `POST/DELETE /api/users/{id}/links` | the server's user list and external identity links, for admins (`{role}` `admin`/`member`, `{disabled}`); in a hub, at `<url>/api/users` (see "Users and admins") |
| `POST /api/agent` | SSE: agent turn. `{message, session_id, selected, view}`; with `in_view: true` it is asked in the chat of `view` itself, which must list `ask` in its `actions`: the turn then [only reads](view-chat.md#who-can-use-it), for anyone, and goes on only with a conversation from that view (409) |
| `GET /api/agent` | your saved conversations, latest first (`?limit=`): id, title, when, who started it, whether a turn is running |
| `GET/DELETE /api/agent/{session_id}`, `POST .../cancel` | saved transcript, clear it, stop a turn (your own conversations: another person's reads as empty, and is a 404 to change) |
| `GET /api/agent/{session_id}/asked` | where each request made in one of your conversations stands (a `tool_result` event's `asked`), by its `id`: `{status, by, at}`, `status` being `waiting` (a variable's change with its value now as `current`), `approved`, `set`, `declined`, `replaced` (asked again since, differently) or `gone` (the server restarted). Answered through `/api/env` and `/api/packages/requests` |
| `GET /api/agent/{session_id}/shown/{id}` | the rows of a chart or table shown in one of your conversations (a `tool_result` event's `shown`): `{columns, rows, truncated, changed, gone}`, from the runs it was shown from, or with `?current=true` from the outputs there are now. `changed` names the nodes with another output since, `gone` those whose output then is no longer kept (no rows). A view has, instead of rows, `view`, as `GET /api/timeline/{id}/view` answers, and `edited`, whether its files are other ones since |
| `GET /api/agent/{session_id}/shown/{id}/data/{node}`, `POST .../query` | for a view shown in one of your conversations: the output of a node it reads, and SQL over those nodes, at the runs it was shown from |
| `GET /api/admin/isolation`, `PUT`/`DELETE .../{project}` | hub admins: the worker pools, what is wrong with each now, and which project must run in which (`{"pool": "finance"}`); see [Isolated projects](isolation.md). A run row's `boundary` says where its last attempt ran |
| `GET/POST /api/projects/{project}/publishers`, `PATCH`/`DELETE .../publishers/{id}` | list / create (bearer token `exp_...` shown once, or user grant) / update (`nodes`, `name`) / revoke scoped push-node publisher grants (owner/admin; see [Push nodes](push-nodes.md#scoped-data-publishers)) |
| `GET/POST /api/projects/{project}/table-editors`, `PATCH`/`DELETE .../table-editors/{id}` | who may fill in an [editable table](editable-tables.md#people-who-arent-editors) without editing the project: list them and the tables there are; give someone who has signed in tables (`{"user": "<id>"}` or `{"email": "..."}`, with `"tables": [...]`), added to those they have; leave them only some (`{"tables": [...]}`; 409 for one they don't have); take all back (owner/admin). The person then uses `/api/tables/{name}` of those tables, signed in themselves |
| `POST /api/nodes/{name}/retract` | incrementally retract keys (`{"keys": [...], "params": {...}, "note": "...", "cascade": true}`, optionally with `"drop_partitions"` or `"upsert_parquet_b64"`) from a push node declared with `push=True`, `partition_by`, `key`, and `merge=True`; each entry in `keys` must contain the `partition_by` column and every `key` column (and no other columns); returns a structured `receipt` (`upserted_rows`, `retracted_keys_requested`, `retracted_rows`, `total_rows`, `changed_partitions`, `removed_partitions`, `changed`, plus `run_id`, `node`, `artifact_id`, `submitted_by`, `submitted_at`) |
| `POST /api/push-batches`, `POST .../nodes/{name}`, `POST .../commit`, `DELETE .../{batch_id}` | opt-in atomic multi-node push batch: create with `{nodes, params?, note?, idempotency_key?}`, stage each node on `/nodes/{name}`, and commit with `{cascade?, wait?}` (validates every node before committing all together and running one cascade) or discard with `DELETE` |
| `GET/PUT /api/storage/retention`, `POST /api/storage/retention/preview`, `POST /api/storage/retention/apply` | read / update per-project output retention policy, preview eligible superseded runs, or apply expiration and reclaim storage (owner/admin; expired outputs return `410 Gone`; see [Storage](storage.md#output-retention-and-expiration)) |
| `GET /api/projects/{project}/apps/{view}/access`, `PUT .../access/outputs`, `PUT`/`DELETE .../access/policy`, `POST`/`PATCH`/`DELETE .../access/grants[/{id}]` | inspect browser payload summary and broader-access warnings, approve view outputs/docs, attach or remove a per-reader data policy, and grant, assign roles on, or revoke app-only reader access for users or groups (owner/admin; see [App-scoped reader access](hub.md#app-scoped-reader-access)) |
| `GET/PUT /api/project/external-links`, `POST /api/views/{name}/external-link` | read / set a project's approved HTTPS domains (`domains`, `allow_direct_urls`) for clickable links from views (owner), and verify an external link URL against hub + project allowlists and declared read outputs |
| `GET /api/views/{name}/docs/{path}` | read a document declared in a view's `docs` (available to app-scoped readers when approved) |
| `POST /api/nodes/{name}/files` | upload a raw versioned source file for a push node (`?stage=true` to attach later via `?attach_files=` on `/push`, or standalone / bound to `run_id`) |
| `GET /api/source-files/{id}[/preview\|/download\|/attachments/{att_id}/(preview\|download)]`, `GET /api/views/{name}/source-files/{id}...` | inspect metadata, safe server-extracted preview, nested email attachments, or byte-for-byte original download for a versioned source file (`404` missing, `410` expired, `403` unauthorized) |

Requests that change code may send `X-Exuvia-Origin` (letters, digits, `-`,
`_`; e.g. `ui` or `mcp`) to label the revisions they create; otherwise they
are recorded as `api`. The workbench sends `ui` on every project request. When
people sign in (`EXUVIA_AUTH=oidc` or `EXUVIA_AUTH=headers`, or with a personal
agent token `exv_...`) the signed-in person is
recorded as well: as `author` on each revision, and as `started_by` on each
run row (`/api/runs`, `/api/nodes/{name}/runs`, `/api/runs/{id}`), with
their user id beside each (`author_user`, `started_by_user`); all are null
for a caller with only the API token, a hand edit or a scheduled run.

## Binary data: Arrow and Parquet

The JSON answers of `/api/query` and `/api/nodes/{name}/data` are for
previews: values become text or floats, and at most 5,000 rows come back
(500 and 200 unless `limit` says otherwise). `truncated: true` in the
answer says more rows follow, and `limit` what it was cut to. A client that
wants the data itself has three other ways to read it: the two below, and
the downloads (`GET /api/nodes/{name}/export?format=parquet`,
`POST /api/query/export`; see "Downloads").

JSON previews and exports send `DECIMAL` values as strings, including
trailing zeros, so a JSON parser cannot round the digits. The preview's
`columns` still gives the type and scale, for example `DECIMAL(22,6)`.
MCP's `query_data` and `run_node` use the same strings. The run report
includes the output schema.

JSON previews and MCP tools return `TIMESTAMP_NS` columns as ISO 8601
strings with nine fractional digits, for example
`2024-06-01T07:00:00.123456790`. To keep the full precision, parse these
strings with a type that supports nanoseconds.

**Arrow stream.** Send `Accept: application/vnd.apache.arrow.stream` to either
route and the answer is an [Arrow IPC stream](https://arrow.apache.org/docs/format/Columnar.html#ipc-streaming-format):
typed columns, every row unless `limit` is given, written batch by batch.
Read it as it arrives: pass the response itself to the Arrow reader, not
the whole body once it has been read. For 2,000,000 rows (46 MB) that is
about 100 ms against 160–170 ms buffered, since the reader decodes each
batch while the next is still on its way.

```js
import { tableFromIPC } from "apache-arrow";

const res = await fetch("/api/query", {
  method: "POST",
  headers: { "Content-Type": "application/json", Accept: "application/vnd.apache.arrow.stream" },
  body: JSON.stringify({ sql: "select * from rolling_vol where ticker = 'AAPL'" }),
});
const table = await tableFromIPC(res); // reads the body as it streams; not res.arrayBuffer()
JSON.parse(table.schema.metadata.get("exuvia")); // { columns: [{ name, type }] }
```

In Python, `pyarrow` reads a response straight off the socket, with nothing
but the standard library to fetch it (with `requests`, pass `stream=True`
and read `r.raw`). The same works for the [data API](hub.md#data-api-read-only-keys-for-your-own-apps) with a data
key:

```python
import json, urllib.request
import pyarrow as pa

req = urllib.request.Request(
    "https://exuvia.example.com/api/data/query",
    data=json.dumps({"sql": "select * from market.ticks"}).encode(),
    headers={"Content-Type": "application/json", "Accept": "application/vnd.apache.arrow.stream",
             "Authorization": f"Bearer {key}"},
)
with urllib.request.urlopen(req) as res:
    table = pa.ipc.open_stream(res).read_all()  # or iterate it, batch by batch
df = table.to_pandas()
```

- The schema metadata key `exuvia` holds, as JSON, what the JSON answer has
  besides the rows: `columns` (names and DuckDB types) and, for a node's
  output, `kind`, `total`, `run_id`, `run_params` and `finished_at`.
- A statement that fails is answered with the usual `400` JSON error. One
  that fails after its first batch has been sent ends the stream early, which
  an Arrow reader reports as a truncated stream.
- On `/api/nodes/{name}/data`, an output that is not a table (a JSON value,
  or no output yet) is answered as JSON whatever `Accept` says, so send
  `Accept: application/vnd.apache.arrow.stream, application/json` and look at
  the response's `Content-Type`.
- Buffers are not compressed, so any Arrow library can read the stream.
  Native DuckDB `GEOMETRY` columns keep their `geoarrow.wkb` Arrow extension
  metadata for GeoArrow readers (deck.gl, Lonboard, GeoPandas).

**GeoJSON and spatial SQL.** Send `Accept: application/geo+json` to
`/api/nodes/{name}/data`, `/api/query`, `/api/data/projects/{project}/nodes/{node}`,
or `GET`/`POST /api/data/query` (or pass `?format=geojson` on `/export`) to
stream an RFC 7946 `FeatureCollection` directly to MapLibre GL, Leaflet, or
QGIS. Exuvia auto-detects a native DuckDB `GEOMETRY` column, a GeoJSON text
column (`geometry`, `geom`, `geojson`), or numeric `lon`/`lat` coordinate pairs
(override with `?geometry=<col>` or `"geometry"` in the query JSON). Plain JSON
responses also decode `GEOMETRY` columns into GeoJSON geometry objects instead
of raw WKB bytes.

DuckDB spatial `ST_*` functions (`ST_Intersects`, `ST_MakeEnvelope`,
`ST_SimplifyPreserveTopology`, `ST_Centroid`, `ST_Distance`, `ST_AsGeoJSON`)
load automatically on demand inside read-only query sandboxes while GDAL file
readers (`ST_Read*`) stay blocked (set `EXUVIA_DUCKDB_SPATIAL=off` to disable).
See `examples/nyc_taxi` for a complete tutorial with 2.96M NYC Yellow Taxi
trips, 260 WGS84 taxi zone polygons, an offline workbench choropleth view, and
a standalone MapLibre GL app.

```bash
curl -G https://exuvia.example.com/api/data/query \
  -H "Authorization: Bearer exd_..." \
  -H "Accept: application/geo+json" \
  --data-urlencode 'sql=SELECT location_id, zone, pickups, geom FROM "nyc_taxi".zone_stats WHERE ST_Intersects(geom, ST_MakeEnvelope(-74.01, 40.74, -73.96, 40.78))'
```

**The stored file.** Every output is a file named after its content:
`artifact_id` in `/api/project` and `/api/nodes/{name}/history`, with
`output_kind` / `kind` saying whether it is a table (`.parquet`), a JSON
value (`.json`) or several outputs (`.zip`, `multi`; each one is also served
on its own as `/api/artifacts/{node}/{artifact_id}/{part}.parquet` or
`.json`). `GET /api/artifacts/{node}/{artifact_id}.parquet` returns
that file as it is stored, downloading it from `EXUVIA_ARTIFACT_STORE` first
when this process does not have it. A partitioned node's output is several
files: `GET /api/nodes/{name}/partitions` lists them, each served the same way
(see [Partitioned nodes](partitioned-nodes.md)).

- The answer for a given URL never changes, so it is sent with
  `Cache-Control: private, max-age=31536000, immutable` and the artifact id
  as its `ETag`.
- `Range` requests are honoured (`206`, `Accept-Ranges: bytes`) and `HEAD`
  gives the size, which is all a Parquet reader that fetches only the footer
  and the columns it needs (DuckDB, DuckDB-Wasm, pyarrow) asks for.
- Outputs of earlier runs and other parameter sets stay readable unless
  expired by a [retention policy](storage.md#output-retention-and-expiration)
  (which returns `410 Gone`); an id no successful run produced is a `404`.

Set `EXUVIA_CORS_ORIGINS` for cross-origin hosts. `exuvia.connectors.lobster`
queries the Lobster lake from any node (`LOBSTER_API` for the base URL;
`LOBSTER_TOKEN` is sent as a bearer token when set and omitted otherwise, for
hosts that attach credentials at the network edge).
