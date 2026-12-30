# Contributing

This section is for working on exuvia itself: everything in it runs from a
clone. [mise](https://mise.jdx.dev/) supplies the tools (uv, Python, bun,
actionlint) from `mise.toml`.

```bash
git clone https://github.com/rlancer/exuvia
cd exuvia
mise run sync      # uv sync + bun install
mise run ui-dev    # Vite on :5180 proxying /api → :7420
mise run demo      # ui-build if needed, then exuvia serve examples/markets
mise run ui-build  # bundle the UI and the views runtime into exuvia/static
mise run ui-typecheck # tsc over the UI (CI's `bun run build` runs it too)
mise run test      # full Python suite (or `uv run python scripts/ci_scope.py check` for isolated example-view / docs edits)
mise run ui-test   # views runtime unit tests (Vitest)
mise run e2e       # build the container image and drive a hub in it over HTTP
mise run e2e-email # a node's email with a chart and a view's picture, through a hub, Chrome and a mail catcher
mise run agent-e2e # hand the setup prompt to a coding agent and check its work
mise run lint-actions # actionlint + shellcheck over .github/workflows
mise run site-dev   # the website on :4380
mise run site-build # typecheck + static build into site/dist
```

The UI and the website use [bun](https://bun.sh/) and no Node: `bun install`
installs from `bun.lock`, and `bun run <script>` runs Vite, Vitest, Astro and
wrangler on bun itself (each folder's `bunfig.toml`). Run a package binary
as `bun run <bin>`, not `bunx`, which would pick up a Node on PATH, and the
UI tests as `bun run test`: plain `bun test` is bun's own test runner. The
one step on Node is `wrangler dev` (`mise run site-cf-dev`), whose local
Workers runtime does not start under bun; mise installs Node for that task
alone.

`sync`, `ui-build` and `demo` run `scripts/dev.py`, which makes a fresh git
worktree ready in seconds. It keeps uv's and bun's package caches in the
clone's git dir (`.git/exuvia-cache/`), on the same drive as every worktree,
so installs hardlink packages instead of copying them. It also keeps the
built UI keyed on the content of `ui/` (uncommitted edits included), so a
worktree that hasn't changed the UI copies the build in instead of running
Vite. A build skips `tsc` and runs both Vite builds at once; `cd ui && bun
run build` is the full build with the typecheck, as CI runs it.
`.claude/launch.json` starts `demo` and `ui-dev` from an agent's browser pane.

The views runtime is a second build (`ui/vite.runtime.config.ts`): one
self-contained script, because the page hands it to the frame as text and
the frame loads nothing itself. `exuvia serve` (and every hub project) serves
it at `/api/view-runtime/runtime.js`, so a page that embeds a headless exuvia
gets the runtime matching the server it talks to. Build once before using
views from the dev server.

## Testing the setup prompt with an agent

`tests/e2e/agent_setup_e2e.py` checks that a coding agent can get from
nothing to a working analysis with only the prompt under
[Set up with your agent](docs/agent-setup.md).
The prompt has the agent fetch its steps from GitHub; the harness
serves `docs/agent-setup.md`'s copy of them on localhost instead, so a run tests the
steps in the checkout (`--live-steps` lets the agent fetch the site's). It runs two headless sessions in an empty folder: the setup prompt, then a
new session asked for a small analysis, so the MCP server the agent added
is the one it uses. It checks that the project, the workbench, the `exuvia`
MCP entry and the `hello` run exist, then that the analysis nodes were added,
ran fresh, and ran through MCP. The default agent is the Grok Build CLI
(`agent` or `grok`) with `grok-4.5`:

```bash
mise run agent-e2e                                        # exuvia from PyPI
mise exec -- python tests/e2e/agent_setup_e2e.py --source local   # this checkout
mise exec -- python tests/e2e/agent_setup_e2e.py --model grok-4.7 --phase setup
```

`--cold-analysis` stops the workbench before the second session, so the agent
has to start it, prompted only by what the MCP tools answer.

`--source local` builds a wheel of the checkout, versioned above the latest
release, and points uv at it, so the agent's plain `uvx exuvia` commands run
the code under test. Each run starts uv with an empty cache, as a new user
has (`--warm-cache` uses yours). The agent's user-level MCP config
(`~/.grok/config.toml`) is saved first and restored afterwards. Transcripts and `report.json` are
kept in a `-logs` folder next to the work folder. When a run fails, fix the
prompt or exuvia rather than the agent's instructions.

## Building the image

Releases publish the image (see Releasing), so you only build one to try a
change to it:

```bash
docker build -t exuvia:local .
EXUVIA_IMAGE=exuvia:local EXUVIA_API_TOKEN=change-me docker compose -f deploy/compose.yaml up -d
```

Swarm and Kubernetes nodes pull their image from a registry, so push the
build to one they can reach, then set `EXUVIA_IMAGE` or the Deployment's
`image` to it.

`mise run e2e` (`tests/e2e/container_e2e.py`, standard library only) builds
the `Dockerfile` image, starts it as `exuvia hub /data`, and works through it
over HTTP: a project from the `examples/markets` template, every node run,
an output and its Parquet artifact read, the views runtime fetched, and a
second project written node by node and deleted. It uses podman when it is
on PATH and docker otherwise (`CONTAINER_ENGINE` picks one); on Windows and
macOS start the podman VM first (`podman machine init` once, then
`podman machine start`). The container is always removed, and its logs are
printed when a step fails. With `E2E_URL` (and `E2E_TOKEN`) it tests a hub
that is already running instead, uploading the example over HTTP and deleting
what it created. CI runs it with docker in the `container` job, against the
image itself and against the `deploy/` recipes brought up with Compose, as a
Swarm stack and on a kind cluster. `pytest` does not collect it. To check
a deployment of your own:
`E2E_URL=http://localhost:7420 E2E_TOKEN=change-me python tests/e2e/container_e2e.py`
creates two projects, runs the example graph, checks the outputs and deletes
both again.

`mise run e2e-email` (`tests/e2e/email_e2e.py`) checks what a node emails,
pictures and all, through real parts: a hub with sign-in on, a headless
Chrome (`chromedp/headless-shell`, as in `deploy/compose.yaml`) and a mail
catcher (Mailpit), each in a container on one network. A node added to the
markets project emails a chart and the `vol_board` view with `picture=True`;
run over the API as a signed-in person, it sends them its test copy, which
the script reads back from Mailpit: two inline pictures the HTML shows (the
whole view, and the chart the browser drew), the run's log, and the share
link the browser used gone again. `E2E_LOCAL=1` runs the hub from this
checkout instead of building the image; `E2E_OUT=<folder>` keeps the email
as `email.eml` to open in a mail app. CI does not run it on its own: start
the "E2E: email" workflow from the Actions tab when a change needs it.

## Testing object storage against Google Cloud Storage

The unit suite exercises `EXUVIA_ARTIFACT_STORE` against an in-process loopback
S3 server (`tests/test_s3_direct_read.py`, `tests/test_storage.py`). To check
changes to uploads, SigV4 signing, direct DuckDB `httpfs` Parquet reads, or
`POST /api/storage/verify` against a real HTTPS object store, Google Cloud
Storage's S3-compatible XML API (`https://storage.googleapis.com`) works with a
disposable regional bucket and a bucket-scoped service account HMAC key (cost is
negligible, under $0.01 / within the `us-central1` Always Free tier when torn
down right after).

Prerequisites: a GCP project with billing, `storage.googleapis.com`, and
`iam.googleapis.com` enabled.

**Create an isolated temporary bucket and HMAC key:**

```bash
PROJECT_ID="<your-gcp-project>"
RAND="$(python3 -c 'import secrets; print(secrets.token_hex(4))')"
BUCKET="exuvia-smoke-${RAND}"
SA_NAME="exuvia-smoke-${RAND}"
SA_EMAIL="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"

gcloud storage buckets create "gs://${BUCKET}" \
  --project="${PROJECT_ID}" --billing-project="${PROJECT_ID}" \
  --location=us-central1 --uniform-bucket-level-access \
  --public-access-prevention --soft-delete-duration=0 --quiet

gcloud iam service-accounts create "${SA_NAME}" \
  --project="${PROJECT_ID}" --billing-project="${PROJECT_ID}" \
  --display-name="Temporary Exuvia GCS smoke test" --quiet

# Grant objectAdmin only on the temporary bucket (never project-wide).
# Retry briefly: newly created service accounts can take 5-15s to propagate.
gcloud storage buckets add-iam-policy-binding "gs://${BUCKET}" \
  --project="${PROJECT_ID}" --billing-project="${PROJECT_ID}" \
  --member="serviceAccount:${SA_EMAIL}" \
  --role="roles/storage.objectAdmin" --quiet

# Keep the secret in a 0600 temp file or memory only; never print or commit it.
HMAC_FILE="$(mktemp)" && chmod 600 "$HMAC_FILE"
gcloud storage hmac create "${SA_EMAIL}" \
  --project="${PROJECT_ID}" --billing-project="${PROJECT_ID}" \
  --format=json --quiet > "$HMAC_FILE"
ACCESS_ID="$(jq -r '.metadata.accessId' "$HMAC_FILE")"
SECRET_KEY="$(jq -r '.secret' "$HMAC_FILE")"
rm -f "$HMAC_FILE"
sleep 10  # allow IAM + HMAC key propagation before sending S3 requests
```

**Point exuvia at GCS:**

```bash
EXUVIA_ARTIFACT_STORE="s3://${BUCKET}/exuvia-smoke" \
EXUVIA_S3_ENDPOINT="https://storage.googleapis.com" \
EXUVIA_S3_REGION="auto" \
EXUVIA_S3_ADDRESSING="path" \
AWS_ACCESS_KEY_ID="${ACCESS_ID}" \
AWS_SECRET_ACCESS_KEY="${SECRET_KEY}" \
uv run exuvia serve /tmp/smoke-project
```

**What to exercise:**

- **Direct DuckDB `httpfs` Parquet reads:** run a table node, delete its local
  `.parquet` copy, run `POST /api/query` twice (and concurrently), and check
  that the local file is not re-downloaded and `/api/storage` reports
  `memory_cache.direct_s3: true` and `memory_cache.duckdb.remote_bytes > 0`.
- **Single-GET JSON memory cache:** run a JSON node, delete its local `.json`,
  read `/api/nodes/<name>/data` twice, and verify no local file is staged.
- **Multi-output manifest + independent parts:** run a dict-returning node,
  delete its local manifest and `parts/`, query a JSON part and a Parquet part
  directly, download `/api/artifacts/<node>/<artifact_id>.zip`, and verify
  `/api/storage` counts the manifest plus all materialized `parts/` files.
- **Partitioned outputs:** run a `partition_by` node, delete its local chunks,
  and verify both partition-filtered previews (`?partitions=...`) and SQL
  queries read directly from GCS.
- **Downstream download & `trim_cache`:** delete an upstream `.parquet`, run a
  downstream node to exercise ranged-GET + SHA-256 verification, backdate local
  mtimes past the 15-minute grace window, and run `trim_cache()`.
- **Remote verification:** call `POST /api/storage/verify` (expects `missing == 0`),
  delete one object in GCS, and re-verify (expects `missing == 1`).

**Practical gotchas:**

- Use a random suffix for the service account name; GCP IAM keeps deleted
  service account names in a soft-delete cooldown so reusing a fixed name right
  away fails.
- Pass `--soft-delete-duration=0` on the temporary bucket so deleted test
  objects do not linger or incur retention charges.
- If your shell exports `EXUVIA_API_TOKEN` for another hub, unset it (or pass
  the bearer header) when running local `TestClient` scripts, or requests will
  return `401 unauthorized`.

**Tear down everything (wrap in `trap cleanup EXIT` when scripting):**

```bash
gcloud storage rm --recursive "gs://${BUCKET}/" \
  --project="${PROJECT_ID}" --billing-project="${PROJECT_ID}" --quiet

# GCS requires deactivating an HMAC key before deleting it.
gcloud storage hmac update "${ACCESS_ID}" --deactivate \
  --project="${PROJECT_ID}" --billing-project="${PROJECT_ID}" --quiet
gcloud storage hmac delete "${ACCESS_ID}" \
  --project="${PROJECT_ID}" --billing-project="${PROJECT_ID}" --quiet

gcloud iam service-accounts delete "${SA_EMAIL}" \
  --project="${PROJECT_ID}" --billing-project="${PROJECT_ID}" --quiet
```

Verify nothing remains with `gcloud storage buckets list`, `gcloud storage hmac list`,
and `gcloud iam service-accounts list`.

## The website

The website (`site/`, Astro) is a landing page plus a docs portal. The docs
pages are built from the Markdown files in `docs/`, so there is one copy
of the reference: `site/src/lib/docs.ts` maps each file to a page, and the
site build fails when a file in `docs/` is added, renamed or removed without
updating that map. The getting-started tutorial is the one site-only page
(`site/src/docs/getting-started.md`), and the Videos page is written from the
list of videos in `site/src/lib/videos.ts`. The words in bold that open a
paragraph or a list item become a place on the page, in its outline and in the
search, and the quoted name of another section (`see "Keys"`) becomes a link to
it. The links between pages are the graph on the docs' front page
(`site/src/components/DocsMap.astro`) and the lineage under each page. `/brand/` is the brand page: the name,
the mark, the colours, the type, the animals and every social card, all read
from the code that draws them (`site/src/lib/brand.ts`). The app wears the
same brand: `ui/src/brand.test.ts` fails when its mark (`ui/src/mark.ts`),
its accent or its dark theme's colours (`ui/src/theme/brand.ts`) stop matching the site's. Every page names a
social card, a PNG in `site/public/og/` listed in `site/src/lib/cards.ts`: the
animals for the home page, the brand page, the docs' front page and each group
of docs pages, a part of a screenshot for each product page, and the app itself
for each live example. The build fails when a page's card is missing.
`site/tools/capture.mjs` retakes the product screenshots
(`site/src/assets/shots/`) from a running `exuvia serve` of the example
project, a scratch `exuvia hub` and the getting-started project. The ones on
the product pages (`show-*.png`) are of `examples/world_soccer`
(`showcase`), the short loops that play over the example cards
(`site/src/assets/loops/`) are filmed from the live apps (`loops`), and the
social cards and the tutorials' posters (`site/src/assets/videos/`) are
photographed from the site's own `/card/` pages, which exist only under
`astro dev` (`cards`). A page shows the part of a screenshot it talks about, at
a size that can be read, and the whole of it on a click
(`site/src/components/Shot.astro`): each crop is a box in the app's own pixels,
with one for phones beside it, so a retaken screenshot whose layout moved needs
its crops looked at again (`DOCS_CROPS` in `site/src/lib/shots.ts` for the docs,
beside the picture's name everywhere else). The docs pages show those screenshots without the
Markdown files holding any: `FIGURES` in `site/src/lib/docs.ts` places each one after
a paragraph of a section, and the build fails when that paragraph or the
picture is gone. The dots of the landing page's hero are the live apps' own data:
`site/tools/clouds.py` makes them from what the apps publish, and the deploy
from `main` runs it again. Under the hero are two servers with the same twelve
made-up apps (`site/src/components/Servers.astro`, played by
`site/src/lib/servers.ts`): a service for each app, then one hub for all of
them. Their numbers are measured, not written:
`uv run --with "psycopg[binary]" --with sqlalchemy python site/tools/firm.py`
runs the apps both ways and writes `site/src/assets/firm.json`. The story after them
(`site/src/components/Story.astro`, played by `site/src/lib/story.ts`) is one
question that the built-in agent was asked on `examples/world_soccer`: the
file it wrote is `site/src/assets/number_one_days.sql`, and
`uv run python site/tools/story.py` makes the numbers
(`site/src/assets/story.json`) with the example's own nodes. Behind every page but the docs is one canvas in the
same dots of light (`site/src/components/Sea.astro`, `site/src/lib/lights.ts`):
the water, the sea floor, and a figure wherever a page has an empty box marked
`data-figure`. The animals on the site are low-poly models built in code
(`site/src/lib/poly.ts`), with no image or model files. The site is static (`site/dist`). It is built for the
root of its host unless `SITE_BASE` (for example `/exuvia`) names a sub-path
to serve it from; every link, asset and the search index follow that base.
`SITE_URL` (the origin only) makes the canonical and social-card URLs
absolute.
The public site is https://exuvia.run/: the `exuvia-site`
Cloudflare Worker (static assets from `site/dist`, `site/wrangler.jsonc`)
on that custom domain, and on www.exuvia.run. Its old address,
exuvia.lobster.mp, redirects there (the `exuvia-redirect` Worker,
`site/redirect/`). The Sloppies (`examples/slopdex`) are at
https://slop.exuvia.run/, the `exuvia-slop` Worker (`site/slop/`), and
`/demos/slopdex/` forwards there. https://auth.exuvia.run/ is the sign-in
client hubs can share, the `exuvia-auth` Worker (`site/auth/`, whose README
has its rules). `.github/workflows/deploy-site.yml` builds the site on
every push that touches `site/`, `docs/` or `README.md`: `main` deploys them to
production, other branches upload a preview version whose workers.dev URL is
in the job summary. By hand, with `wrangler login` done: `mise run
site-deploy`, or `mise run site-cf-dev` to serve the build locally with
wrangler (http://localhost:8787/).

## Layout

```
exuvia/
  __init__.py   what a node calls: node, param, partitions, post, email, chart, image, table, push, push_many
  cli.py        the `exuvia` command; envcli.py (`exuvia env`), toolcli.py (`exuvia tool`), setupcli.py (`exuvia setup`; setup_skill.py is the skill of `--cli`), mirror.py (`exuvia mirror`)
  project.py    static graph discovery (ast / SQL identifiers), view manifests, stages
  workspace.py  control plane: freshness, run orchestration, cascade, scheduler, watcher
  revisions.py  the workspace's code history: saved versions of a project's files, tags, restores
  views.py      the workspace's views: their state, what browsers report, scripts replayed in them, their files
  node_outputs.py  the workspace's stored outputs: their files, partition commits, preview, stats, SQL over them
  executor.py   Executor interface: LocalExecutor (warm pool) + RemoteExecutor (HTTP client)
  executor_service.py  `exuvia executor` HTTP service
  pool.py       pre-warmed single-use worker processes
  runner.py     per-node subprocess entry point
  desktop.py    `exuvia runner`: runs_on nodes on someone's machine; runners.py is the hub's half
  pushing.py    push nodes: outputs uploaded from another machine (`exuvia push`, exuvia.push)
  partitioned.py, keys.py, attach.py  partitioned outputs, unique keys, databases a SQL node attaches
  artifacts.py  where outputs are kept (local disk or an S3 bucket); storage.py says what is on disk
  outputs.py    the DuckDB sandbox SQL over outputs runs in; sqlcatalog.py, tablestats.py, exports.py, arrowstream.py
  store.py      run history, schedules, agent sessions, code revisions; db.py is the SQLite / Postgres adapter
  timeline.py   what nodes publish with exuvia.post
  mail.py       email through an SMTP relay: sharing, access requests, failed runs, exuvia.email
  render.py     pictures of views and charts, drawn by a headless Chrome over CDP
  notify.py     the failure webhook
  packages.py, npm.py  a project's Python packages and its views' npm packages
  envvars.py    a project's environment variables and encrypted secrets
  presence.py   who has the workbench open, and on which node
  hub.py        many projects behind one server; sharing.py, groups.py, activity.py, apphosts.py (views at their own hostnames)
  dataapi.py    the hub's read-only data API; datakeys.py its keys
  auth.py       who a request is from (EXUVIA_AUTH=headers: a sign-in proxy's headers)
  users.py      the user list: everyone who signed in, their identities, roles and disabled accounts
  hosting.py    settings for an app that hosts exuvia: sharing and tokens off, a link home, its project actions, generated ids
  admin.py      what the hub's admin page shows about the server's settings
  agent.py      agent tools + provider-neutral tool loop; report.py is how a finished run reads to it
  datafiles.py  a look into a project's data files, for the agent's `read_data_file`
  guide.py      how exuvia works, as the agent and MCP clients read it: whole, by topic, in short; the compact tool list
  agent_mcp.py  outside MCP servers for the built-in agent
  mcp_server.py the agent's tools over MCP (`exuvia mcp`); mcp_http.py serves them at /mcp
  llm.py        model providers: Anthropic, OpenAI-compatible (OpenRouter / Portkey / DeepSeek), and llm.complete and llm.run_tools for nodes
  rowfilter.py  a table's filter from a prompt: the model writes the SQL condition, checked against the table
  docs.py, about.py, feedback.py  the agent's `docs`, `version` and `report_issue`
  server.py     FastAPI routes + SSE + static UI; serving.py runs it under uvicorn
  routes_*.py   server.py's routes by area: routes_project (settings, code), _runs, _data (outputs, SQL), _views (and the timeline), _auth (sign-in), _agent_mcp, _runners, _hub, _sharing (and groups), _apps (app hosts); routes_base what they share
  connectors/   data-source helpers nodes can import
ui/             React + Astryx (components) + StyleX (styles) + React Flow + CodeMirror + Vega-Lite; ui/AGENTS.md says how it is built
ui/src/views/   views runtime (sandboxed iframe), its postMessage protocol and the page's side of it
examples/       demo projects
site/           the website: landing page + docs portal (Astro, static)
tests/          pytest; tests/e2e/ the container, email and agent-setup checks
deploy/         Compose, Swarm and Kubernetes recipes
```

## Releasing

Nobody bumps a version. The package's version is its latest `v*` git tag
(hatch-vcs), and every push to `main` that changes the package (`exuvia/`,
`ui/`, `pyproject.toml`, `uv.lock`, the Dockerfile) is released as the next
patch version by `.github/workflows/release.yml`. It waits for CI
(`ci.yml`) to pass on the merged commit, tags it and starts two workflows on
that tag:

- `publish.yml` builds exactly the tag's version, bundles the UI into the
  wheel, signs the files (PEP 740 attestations) and publishes to PyPI. It
  uses trusted publishing, so no token is stored anywhere.
- `image.yml` builds the container image for linux/amd64 and linux/arm64,
  with the tag's version passed in as `EXUVIA_VERSION`, and pushes it to
  `ghcr.io/rlancer/exuvia` as `<version>`, `<major>.<minor>` and `latest`,
  with an SBOM and signed provenance (`SECURITY.md`, "Checking a release").

Neither runs the tests again: the tag lands only on a commit whose full CI
run passed on `main`. A commit whose CI fails (or is cancelled by a newer
push) is not released; its changes go out with the next commit that passes,
or with this one once its failed CI run is re-run and passes.

A push that changes only docs, tests, the site or CI releases nothing. A
label on the pull request changes the bump: `release:minor` (0.3.1 → 0.4.0),
`release:major` (0.3.1 → 1.0.0) or `release:skip` (nothing now; the change
goes out with the next release). Actions → Release → Run workflow releases
`main` as it is, with the bump you pick.

Between releases, a checkout reports a development version such as
`0.3.2.dev4+g1a2b3c4`, and a build without git history (a plain
`docker build`) reports `0.0.0`. Pushing a `vX.Y.Z` tag by hand still
starts both workflows, and each can be started on an existing tag from the
Actions tab. A version cannot be released twice: `v*` tags cannot be moved
or deleted, and PyPI refuses a version it already has, so a bad release is
fixed by the next version.

Publish and Image run side by side, so one can fail after the other has
published: the version is then on GHCR and not on PyPI, or the other way
round. Finish it on the same tag rather than waiting for the next version:
open the failed run (Actions → Publish or Image, the run for that tag) and
press Re-run failed jobs, or `gh run rerun <run id> --failed`. If the
workflow never started on the tag, start it there:
`gh workflow run publish.yml --ref v<version>` (or `image.yml`).

GHCR creates a new package as private. After the first image is pushed, set
the package to public once (package settings → Change visibility).
