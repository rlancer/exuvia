# Deploy free: a live data app with no server

A project can run as a live, automatically refreshed public data app for
**$0**, with no server to keep. [`exuvia publish-view`](publish-views.md)
does all the Python, SQL and DuckDB work when the app is built, so hosting it
takes two free tiers:

- **GitHub Actions** runs the pipeline (`exuvia run`) and builds the app
  (`exuvia publish-view`) on every push and on a cron.
- **Cloudflare Workers Static Assets** serves the built files worldwide,
  compressed. Requests for static files are free and unlimited, and none of
  them runs any Worker code.

https://exuvia.run/ is deployed this way, with eight apps on it:
[Every month since 1850](https://exuvia.run/demos/climate-warming/), a 3D globe,
[Every match since 1872](https://exuvia.run/demos/world-soccer/), 154 years of
international soccer on one field,
[Everything since Sputnik](https://exuvia.run/demos/satellites/), the sky filling
up around the Earth since 1957,
[New York, drawn by its cabs](https://exuvia.run/demos/nyc-taxi/), one Friday of
taxi rides in a city drawn by their GPS spots,
[What could go wrong](https://exuvia.run/demos/sec-research/), the risks 24 big
companies have reported to investors since 2021,
[Wall Street or Kalshi?](https://exuvia.run/demos/inflation-forecast/), banks'
inflation forecasts scored against a prediction market,
[State privacy laws](https://exuvia.run/demos/privacy-laws/), 50 states researched
by models with the sentence behind each answer, and
[The Sloppies](https://slop.exuvia.run/), the awards for projects
made with AI agents on GitHub.

## Set it up

You need a project with a view, a GitHub account and a free Cloudflare
account. In the project's folder:

```bash
uvx exuvia setup cloudflare
```

It writes the two files below and adds what a deploy leaves behind to
`.gitignore`, then prints the steps left. It deploys nothing, and it never
overwrites a file of yours unless you pass `--force`. `--view` says which view
to publish when the project has several, `--cron` when to refresh the data (in
UTC), and `--name` the app's name on Cloudflare. For a project in a subfolder
of its repository, the workflow goes at the repository's root and works in
that folder.

**From a folder on your machine to a live app in one command.** With
[git](https://git-scm.com) and the [GitHub CLI](https://cli.github.com)
signed in, `--publish` does steps 3 and 4 too:

```bash
uvx exuvia setup cloudflare --publish
```

It shows what will be pushed and asks first, because the app becomes public.
Then it makes the GitHub repository when the project has none (private unless
you pass `--public-repo`; `--repo OWNER/NAME` names it), has you paste the two
Cloudflare values into the GitHub CLI's own prompt, commits and pushes. It
stops at a file that looks like a secret, such as `.env.production`. In a
repository you already have, it commits only the files it wrote, and pushes
from the default branch only. When a step fails, run it again: what is done is
skipped. Without a terminal, pass `--yes` and set `CLOUDFLARE_API_TOKEN` and
`CLOUDFLARE_ACCOUNT_ID` in the environment.

**1. What Cloudflare serves.** `wrangler.jsonc`, at the root of the project.
`name` becomes part of the app's address,
`https://<name>.<your-subdomain>.workers.dev`, and a deploy replaces any
Worker of that name in your account:

```jsonc file=wrangler.jsonc
{
  "name": "my-data-app",
  "compatibility_date": "2026-11-01",
  "assets": {
    "directory": "./dist",
    "html_handling": "auto-trailing-slash"
  }
  // Optional: attach a custom domain on a Cloudflare zone:
  // "routes": [{ "pattern": "climate.example.com", "custom_domain": true }]
}
```

**2. The workflow.** `my_view` is the view's folder name. Set the cron to how
often the data changes:

```yaml file=.github/workflows/deploy.yml
name: Refresh data and deploy app

on:
  push:
    branches: [main]
  schedule:
    # Every Monday at 08:17 UTC. GitHub is busiest on the hour.
    - cron: "17 8 * * 1"
  workflow_dispatch:

permissions:
  contents: read

concurrency:
  group: deploy

jobs:
  publish:
    runs-on: ubuntu-latest
    timeout-minutes: 30
    steps:
      - uses: actions/checkout@v5
      - uses: astral-sh/setup-uv@v7
        with:
          enable-cache: true
          cache-dependency-glob: |
            **/pyproject.toml
            **/wrangler.jsonc

      - name: Run the pipeline and build the app
        run: |
          uvx exuvia run .
          uvx exuvia publish-view . my_view --out dist --no-precompress

      - name: Deploy to Cloudflare
        env:
          CLOUDFLARE_API_TOKEN: ${{ secrets.CLOUDFLARE_API_TOKEN }}
          CLOUDFLARE_ACCOUNT_ID: ${{ secrets.CLOUDFLARE_ACCOUNT_ID }}
        run: npx --yes wrangler@4 deploy
```

`--no-precompress` leaves compression to Cloudflare. So is caching: with its
default (`max-age=0, must-revalidate`) a browser keeps every file and asks
whether it has changed, so visitors get each refresh as soon as it is
deployed and download only what is new. Don't add a `_headers` file that
caches `/assets/*` or `/data/*` for longer: Cloudflare puts those headers on
a 404 too, and a browser that asks for a file moments before it is there
keeps the 404 as long.

**3. Add the two secrets.** In Cloudflare, open **Workers & Pages** once, so
the account has a `workers.dev` subdomain, and make an API token with
**Workers Scripts: Edit** (plus **Workers Routes: Edit** and **DNS: Edit** for
a custom domain). In the GitHub repository, under **Settings → Secrets and
variables → Actions**, save it as `CLOUDFLARE_API_TOKEN`, and the account's ID
as `CLOUDFLARE_ACCOUNT_ID`. With the GitHub CLI, each asks for its value:

```bash
gh secret set CLOUDFLARE_API_TOKEN
gh secret set CLOUDFLARE_ACCOUNT_ID
```

A key that a node reads from an environment variable is one more Actions
secret, passed with `env:` on the step that runs the pipeline.

**4. Push to `main`.** The workflow runs the graph, builds the app and
deploys it; the address is at the end of the deploy step's log. After that it
refreshes itself on the cron. When a node fails, `exuvia run` exits non-zero
and the job stops, so the version already live stays up.

## Hand it to your agent

Paste this into Claude Code, Cursor or any coding agent, in the project's
folder:

```text
Deploy this exuvia project as a free static data app with GitHub Actions and
Cloudflare Workers. Follow https://exuvia.run/docs/deploy-free.md: write the
files with `uvx exuvia setup cloudflare`.

First run the pipeline and `exuvia publish-view` here, serve the output folder
and check that the view works. The published app and the data in it will be
public: tell me which tables that includes, and ask me before you create a
repository or push, and before you use `--publish`. Never ask me to paste the
Cloudflare token into this chat: tell me where to make it, and have me run
`gh secret set` myself.
```

## What the free tiers leave out

- **The app is public.** Anyone with the address can open it and download the
  data files behind it. The repository's visibility changes nothing about
  that. For private data, use a [hub](deploying.md) with sign-in.
- **Each run starts empty.** A GitHub runner keeps nothing between jobs, so
  every refresh computes the graph from its sources: earlier outputs,
  [node state](state.md) and the partitions of a
  [partitioned node](partitioned-nodes.md) do not
  carry over. Keeping them takes a bucket for the outputs
  (`EXUVIA_ARTIFACT_STORE`, see [Storage](storage.md))
  and a Postgres database for the records (`EXUVIA_DB`, see
  [Records](records.md)). The workflow above
  sets up neither.
- **One clock for the whole graph.** The workflow's cron decides when data is
  refreshed. A node's own `schedule` needs a running server.
- **GitHub's limits.** Standard runners are free for public repositories; a
  private one uses the plan's included minutes. A scheduled run can start late
  or be dropped when GitHub is busy, and in a public repository schedules are
  turned off after 60 days with no activity in it.
- **Cloudflare's limits.** 25 MiB per file, and 20,000 files per deploy on the
  free plan.

## Under a path of a site you already have

To mount the published view under a subpath of an existing static site (for
example `https://example.com/demos/my-app/`), publish into
`<site-dist>/demos/my-app` after the site builds. All asset URLs
emitted by `publish-view` are relative (`./assets/...`, `./data/...`), so the
bundle works at any subpath as long as the directory has a trailing slash
(`html_handling: "auto-trailing-slash"`). Only the picture a link shows needs
the whole address: `--public-url https://example.com/demos/my-app/` (see
[The card a link shows](publish-views.md#the-card-a-link-shows)).
