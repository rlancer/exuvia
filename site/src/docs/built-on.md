## Pipelines

### Python nodes

[Python](https://www.python.org/) runs each node in a fresh process. A node can return a [pandas](https://pandas.pydata.org/) or [Polars](https://pola.rs/) DataFrame or stream batches of rows with [PyArrow](https://arrow.apache.org/docs/python/) when a table is too big to fit in memory.

### SQL queries

[DuckDB](https://duckdb.org/) runs SQL nodes. It also answers the queries you make in the Data tab, so you can filter, sort and join saved results without running the pipeline again.

### Saved results

[Apache Parquet](https://parquet.apache.org/) stores tables by column so a query can read just the columns it needs. [Apache Arrow](https://arrow.apache.org/) gives Python and the browser a shared format for exchanging those tables.

### Project files

[uv](https://docs.astral.sh/uv/) installs the packages a project lists. [Watchfiles](https://watchfiles.helpmanual.io/) detects edits on disk so the workbench can pick up changes you make in another editor.

### Schedules

[croniter](https://pypi.org/project/croniter/) works out when a node should run next. [tzdata](https://pypi.org/project/tzdata/) supplies time zone rules on machines that lack a local copy.

## The workbench

### Interface

[React](https://react.dev/) renders the workbench and the apps you build in it. [TypeScript](https://www.typescriptlang.org/) checks the code that connects the interface to the server.

### Design

[Meta’s Astryx](https://github.com/meta/astryx) supplies the buttons, dialogs, tables and other controls. [StyleX](https://stylexjs.com/) applies the same theme to exuvia’s own layouts.

### Graph

[React Flow](https://reactflow.dev/) draws the connections between nodes and lets you pan, zoom and drag. [Dagre](https://github.com/dagrejs/dagre) arranges the nodes from top to bottom in dependency order.

### Editing

[CodeMirror](https://codemirror.net/) highlights code, suggests completions and shows changes side by side. [UIW’s React wrapper](https://github.com/uiwjs/react-codemirror) connects the editor to the workbench. [KaTeX](https://katex.org/) typesets equations.

### Charts

[Vega-Lite](https://vega.github.io/vega-lite/) lets a node describe a chart in a few lines. [Vega](https://vega.github.io/vega/) draws it and [Vega-Embed](https://vega.github.io/vega-embed/) puts the interactive chart alongside the rows it shows.

### App previews

[Rolldown](https://rolldown.rs/) (embedded in Python via `exuvia-rolldown`) compiles view code into JavaScript on the server as you edit. When you publish a standalone app, [Node.js](https://nodejs.org/) runs [esbuild](https://esbuild.github.io/) to bundle the view and the libraries it uses.

## Servers and storage

### Requests

[Uvicorn](https://github.com/Kludex/uvicorn) serves the [FastAPI](https://fastapi.tiangolo.com/) app that handles workbench and API requests. [Starlette](https://github.com/Kludex/starlette) lets readers fetch just part of a large file. [Pydantic](https://github.com/pydantic/pydantic) checks what a request sends and encodes query results as JSON.

### Run history

[SQLite](https://sqlite.org/) keeps run history, schedules and code revisions in a local file by default. A shared installation can keep those records in [PostgreSQL](https://www.postgresql.org/) through [Psycopg](https://www.psycopg.org/).

### Buckets

Projects can keep outputs in [Amazon S3](https://aws.amazon.com/s3/) or compatible storage such as [Cloudflare R2](https://developers.cloudflare.com/r2/). [Botocore](https://github.com/boto/botocore) finds and refreshes AWS credentials.

### Database access

The optional [Arrow ADBC driver](https://arrow.apache.org/adbc/current/driver/postgresql.html) for PostgreSQL, [python-oracledb](https://python-oracledb.readthedocs.io/) and [ClickHouse Connect](https://clickhouse.com/docs/integrations/python) bring query results from a team’s databases into the graph.

### Publishing

[Psycopg](https://www.psycopg.org/) writes results back to PostgreSQL, and ClickHouse Connect to ClickHouse. [PyIceberg](https://py.iceberg.apache.org/) publishes changed partitions to [Apache Iceberg](https://iceberg.apache.org/) tables that other tools can read.

### Connections

[HTTPX](https://www.python-httpx.org/) connects the command line to a remote workbench. [Truststore](https://truststore.readthedocs.io/) lets it verify certificates using the operating system’s trusted authorities. [cryptography](https://cryptography.io/) encrypts stored project secrets.

## Agents and reports

### Built-in agent

The [Anthropic SDK](https://github.com/anthropics/anthropic-sdk-python) connects the agent to Claude. The [OpenAI SDK](https://github.com/openai/openai-python) connects it to compatible services, including [OpenRouter](https://openrouter.ai/) for model selection and [Portkey](https://portkey.ai/) for routing requests.

### Your own agent

The [Model Context Protocol Python SDK](https://github.com/modelcontextprotocol/python-sdk) exposes workbench tools to clients such as [Claude Code](https://claude.com/product/claude-code), [Cursor](https://cursor.com/) and [Codex](https://openai.com/codex/). They can edit a node, run it and inspect its output.

### Email

[markdown-it-py](https://markdown-it-py.readthedocs.io/) turns a node’s Markdown into an HTML email. [XlsxWriter](https://xlsxwriter.readthedocs.io/) creates Excel attachments and workbooks you can download from the workbench.

### Pictures

[websockets](https://websockets.readthedocs.io/) connects exuvia to [Chromium](https://www.chromium.org/) to capture views for email. With [vl-convert](https://github.com/vega/vl-convert) installed, a node can render a chart to an image without opening a browser.

## This site and videos

### Documentation

[Astro](https://astro.build/) builds the pages of exuvia.run. [Marked](https://marked.js.org/) turns the project Markdown docs into documentation, and [Shiki](https://shiki.style/) highlights the code examples.

### Type

[Rasmus Andersson’s Inter](https://rsms.me/inter/) sets the body text. [JetBrains Mono](https://www.jetbrains.com/lp/mono/) sets headings and code. [Fontsource](https://fontsource.org/) packages both fonts so the site and workbench can serve them locally.

### Artwork

[WebGL](https://www.khronos.org/webgl/) draws the sea and the creatures you can turn on these pages. [Simple Icons](https://simpleicons.org/) supplies many of the logos in the connector directory. [Sharp](https://sharp.pixelplumbing.com/) prepares images for the web.

### Walkthroughs

[Playwright](https://playwright.dev/) captures the workbench in a real browser. [xterm.js](https://xtermjs.org/) displays live terminal sessions in the tutorials. [FFmpeg](https://ffmpeg.org/) combines the frames and sound into the videos we publish on [YouTube](https://www.youtube.com/@exuvia_run).

### Sound

[ElevenLabs](https://elevenlabs.io/) generates narration and music for the films. The audio tools can also score a film with [Google’s Lyria](https://deepmind.google/models/lyria/) through OpenRouter.

### Hosting

[Wrangler](https://developers.cloudflare.com/workers/wrangler/) deploys the site and its live demos to [Cloudflare Workers](https://developers.cloudflare.com/workers/), which serves the static files and redirects visitors from our old address.

## Live demo credits

### Climate

[NOAA](https://www.ncei.noaa.gov/) publishes the temperature grids and station records behind the globe. [h5py](https://www.h5py.org/) reads the grids and [NumPy](https://numpy.org/) estimates warming trends at each station. [Natural Earth](https://www.naturalearthdata.com/) supplies coastlines and country boundaries.

### Soccer

[Mart Jürisoo and contributors](https://github.com/martj42/international_results) maintain the international match results we use to calculate team ratings back to 1872. They share the data under [CC0](https://creativecommons.org/publicdomain/zero/1.0/).

### Satellites

[Jonathan McDowell’s General Catalog of Artificial Space Objects](https://planet4589.org/space/gcat/) records launches and reentries. We use those dates to reconstruct what was in orbit on any given day. The catalog is licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

### Earth and sky

[NASA](https://science.nasa.gov/earth/) supplies terrain and city lights for the climate globe and imagery for the satellite view. The climate view takes its maps from [three-globe](https://github.com/vasturiano/three-globe) and [World Atlas](https://github.com/topojson/world-atlas). NASA’s [Deep Star Maps](https://svs.gsfc.nasa.gov/4851/) draw the Milky Way from [ESA/Gaia/DPAC](https://www.cosmos.esa.int/web/gaia) observations.

### New York taxis

The [NYC Taxi and Limousine Commission](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page) publishes trip records and [NYC Open Data](https://data.cityofnewyork.us/Transportation/NYC-Taxi-Zones/8meu-9t5y) publishes taxi zones. [Pillow](https://python-pillow.org/) draws the city from pickups and drop-offs. [SciPy](https://scipy.org/) helps trace routes across the rivers.

### Company filings

The [U.S. Securities and Exchange Commission](https://www.sec.gov/search-filings) publishes every annual report in EDGAR. The risk factors in our filings demo come from there. The way its search index is laid out follows [turbopuffer](https://turbopuffer.com/docs/architecture).

### Inflation forecasts

[Kalshi](https://kalshi.com/)’s public market data gives the prediction market’s forecasts. The banks’ are as printed in [MNI](https://www.marketnews.com/)’s previews. The figures as first reported are in the [Cleveland Fed](https://www.clevelandfed.org/indicators-and-data/inflation-nowcasting)’s nowcasting data.

### State privacy laws

State statutes, attorney-general pages and public legal summaries supply the source pages that models search, read and quote-check with `exuvia.web`.

### The Sloppies

[GitHub](https://docs.github.com/en/rest)’s public API supplies the repository metadata and recent commit history behind the catalogue at [slop.exuvia.run](https://slop.exuvia.run/).

### Demo typefaces

Omnibus-Type’s [Archivo](https://fonts.google.com/specimen/Archivo) labels the globe. The soccer view pairs their [Saira](https://fonts.google.com/specimen/Saira) with Impallari Type’s [Libre Franklin](https://fonts.google.com/specimen/Libre+Franklin). The satellite view uses [Jost](https://indestructibletype.com/Jost.html) by indestructible type*. [Overpass and Overpass Mono](https://overpassfont.org/) label the taxi map. The Sloppies pairs [Bowlby One](https://fonts.google.com/specimen/Bowlby+One) with [Hanken Grotesk](https://fonts.google.com/specimen/Hanken+Grotesk). [FontTools](https://fonttools.readthedocs.io/) trims the fonts to the characters each app needs.

## Development and releases

### Code

[GitHub](https://github.com/rlancer/exuvia) hosts the source, issue discussions and pull requests. Contributors have used [Claude](https://claude.com/product/overview), [Google Antigravity](https://antigravity.google/) and [Codex](https://openai.com/codex/) to help write and test changes.

### Builds

[mise](https://mise.jdx.dev/) selects tool versions and runs development tasks. [Bun](https://bun.sh/) installs JavaScript dependencies and runs build scripts. [Vite](https://vite.dev/) bundles the workbench, the view runtime and the chart renderer.

### Tests

[Ruff](https://docs.astral.sh/ruff/) checks the Python code. [pytest](https://docs.pytest.org/) tests the engine, API and browser workflows. [Vitest](https://vitest.dev/) tests the workbench and its view runtime.

### Automation

[GitHub Actions](https://github.com/features/actions) runs checks on pull requests and refreshes the live demos each week. [pytest-xdist](https://github.com/pytest-dev/pytest-xdist) runs Python tests in parallel and [pytest-timeout](https://pypi.org/project/pytest-timeout/) flags stalled tests. [actionlint](https://github.com/rhysd/actionlint) checks the workflows and [ShellCheck](https://www.shellcheck.net/) checks their shell scripts.

### Packages

[Hatchling](https://hatch.pypa.io/) builds the Python package and [hatch-vcs](https://github.com/ofek/hatch-vcs) reads its version from [Git](https://git-scm.com/) tags. [PyPI](https://pypi.org/project/exuvia/) distributes the package. [GitHub Container Registry](https://github.com/rlancer/exuvia/pkgs/container/exuvia) distributes the [Docker](https://www.docker.com/) image for self-hosting.
