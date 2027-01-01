# Static / edge publishing for views

To serve a view to high or viral traffic without keeping a Python server
running for every visitor, `exuvia publish-view <project> <view> --out <dir>`
turns an unmodified Exuvia view into a small folder of static files:

```bash
exuvia run examples/climate_warming
exuvia publish-view examples/climate_warming living_planet --out dist
```

At build time, `publish-view`:

- Pre-bundles the view once against a lightweight standalone `exuvia` edge SDK,
  tree-shaking out the workbench UI and unused builtins like
  `vega-embed` or `apache-arrow`.
- Pre-materializes static `useQuery("SELECT ...")` SQL literals in DuckDB and
  writes content-addressed columnar artifacts (`data/<hash>.col.json`) plus
  `manifest.json`.
- Writes each picture, font, sound and 3D model the view imports to
  `assets/` under a name that holds its content's hash
  (`assets/earth.K3J7Q2ZD.webp`), so it is cached for good.
- Inlines CSS, favicon, the manifest, and small tables (up to `--inline-limit`,
  default 16 KiB) directly into `index.html` to minimize cold-load requests.

At request time, there is no Python process, no database server, and no backend
compute — every filter, sort, chart, and map interaction runs in the browser
over the pre-built assets. Nothing can be changed there either: in a view with an
[editable table](editable-tables.md), `useEditable` says `canEdit: false` and has
no rows, so show what people entered through a node that reads the table. See the live
[Every month since 1850](https://exuvia.run/demos/climate-warming/)
for an example published this way (6 static files, about 750 KiB over the
wire, refreshed weekly from NOAA).

## The card a link shows

A link to a published view unfurls in chat apps and on social sites with the
view's `title` and `description` from its `view.json`. For a picture, put one
in the view's folder, name it in `view.json`, and say where the bundle will be
served:

```json
{
  "title": "Every month since 1850",
  "card": "card.png"
}
```

```bash
exuvia publish-view . my_view --out dist --public-url https://example.com/my-app/
```

- **The picture** is a PNG or JPEG. 1200x630 suits every site; WhatsApp shows
  none of 600 KB or more, and `publish-view` warns about one it would not
  show. It is copied to `assets/` under a name that holds its content's hash,
  and the one of an earlier publish is removed. A card that is missing or is
  not a picture stops the publish with an error that names the file.
- **`--public-url`** is the address of the folder, with or without the last
  slash. The sites fetch the picture by its whole address, which the bundle
  cannot know by itself: without the flag there is no picture (and no
  `og:url` or canonical link), and `publish-view` says so if the view has a
  card.
- **`--data-only`** brings the title, description and picture up to date with
  `view.json` too, and keeps the address of the publish it refreshes unless
  `--public-url` gives another. An automatic post-run publish does the same.
- The sites keep what they fetched for a while, so a changed card can take
  some days to show on links they have already seen.

## Free scheduled data apps on Cloudflare Workers

GitHub Actions can run the pipeline and `publish-view` on a cron, and
Cloudflare can serve the result, for $0. The workflow, the Cloudflare
configuration and what the free tiers leave out are in
[Deploy free: a live data app with no server](deploy-free.md).

## Data-only refreshes and multi-parameter builds

- **Data-only refresh (`--data-only`)**: when only node outputs changed and the
  view's React/CSS files did not, pass `--data-only` to regenerate only the
  content-addressed data artifacts, `manifest.json` and the page's title and
  [card](#the-card-a-link-shows) without re-running esbuild. It keeps the
  addresses, query mode and `--chrome` of the publish it refreshes, unless you
  give others.
- **Automatic post-run publish (`view.json`)**: set
  `"publish": {"out": "/path/to/dist"}` in `views/<name>/view.json` to have a
  hub or scheduled run automatically trigger a `--data-only` refresh whenever
  an upstream node finishes.
- **Build options**: `--chrome minimal|none` controls the floating theme and
  parameter pill (`minimal` by default; `none` hides it for standalone sites),
  `--format auto|columnar|arrow` picks the static data encoding,
  `--duckdb-url URL` overrides the DuckDB-WASM asset base URL,
  `--precompress` / `--no-precompress` toggles pre-compressed `.gz`/`.br`
  siblings, and `--json` prints the build summary as JSON. Full JS builds
  require Node.js 20+ (`--data-only` skips esbuild).
- **Parameterized views (`useParams`)**: pass `--param key=value` to set the
  default snapshot, repeatable `--param-set k1=v1,k2=v2` to pre-export multiple
  parameter combinations, or `--all-params` to export every historical
  parameter set stored for the view's read nodes.

## Dynamic SQL: DuckDB-WASM or an edge-cached origin

When a view builds SQL dynamically from user state (`useQuery(\`SELECT ... WHERE
region = '${r}'\`)`), `--query-mode auto` detects the non-literal call at build
time and switches automatically:

- **Client-side DuckDB-WASM (`--query-mode duckdb-wasm`, default for dynamic
  views)**: exports the view's read tables as Parquet and lazily loads
  DuckDB-WASM in the browser. Still requires **zero backend** — works directly
  on Cloudflare Workers Static Assets, GCS, S3, or GitHub Pages.
- **Origin fallback (`--query-mode origin` or `hybrid` with `--origin-url`)**:
  keeps static assets on the CDN and routes dynamic SQL queries to a read-only
  Exuvia origin at
  `GET /api/views/{name}/query?v=<outputs_fingerprint>&sql=...`. Set
  `EXUVIA_PUBLIC_VIEW_CACHE=1` on a public unauthenticated origin so query
  responses return `Cache-Control: public, max-age=31536000, immutable` keyed
  by the data fingerprint.

## The whole workbench, read-only

`publish-view` puts one view online. To show the project behind it as well,
`exuvia publish-workbench` writes the workbench itself as static files: the
graph, each node's code and output, the notebook, the views, the docs, the
runs and the versions, with no server behind them.

```bash
exuvia run examples/climate_warming
exuvia publish-workbench examples/climate_warming --out dist
```

It is what
[the project behind Every month since 1850](https://exuvia.run/demos/climate-warming/workbench/)
is: look around, open a node, read its code. Nothing is hidden. What only a
server can do (run a node, save a change, write SQL, sort or filter a table,
download, ask the agent) says that this is a read-only demo, with a link to
how to run the whole thing.

- **Everything in the project is public then**: the code and its earlier
  versions, every node's output, the logs of its runs, the docs and the
  timeline. Publish a project only if all of that may be read by anyone. Left
  out are the environment variables, the agent's sessions, who did what, and
  the folder the project is in.
- **`--docs-url`** is where the message's button leads: your own page about
  the project, or by default
  [Getting started](https://exuvia.run/docs/getting-started/).
- **Big tables**, over 50,000 rows, have their first 2,000. Their chart is
  drawn from a sample of 50,000, as in the workbench, and what a view reads
  is there in full.
- **What a view asks for** is on file for the SQL that is written out in its
  code. SQL a view builds as it goes (`where region = '${r}'`) needs a
  server, and so do a live node and other values of the run parameters.
- The addresses are relative, so the folder works anywhere on any static host.
  Publishing to the same `--out` again replaces what the last publish wrote.

## Other hosting targets (Cloud Run, GCS/S3 + CDN, Firebase Hosting)

- **Cloud Run (`--server`)**: pass `--server` to emit a zero-dependency
  Node.js 22 static server (`server.mjs` + `package.json`, serving
  pre-compressed `.br`/`.gz` sidecars with `immutable` cache headers) ready for
  `gcloud run deploy <service> --source <dir> --no-build --base-image=nodejs22 --min-instances=0 --concurrency=1000`.
- **Any static host**: without `--server`, `<dir>` is plain static files that
  drop straight onto Cloudflare Pages/R2, GCS + Cloud CDN, S3 + CloudFront,
  Firebase Hosting, or GitHub Pages.
