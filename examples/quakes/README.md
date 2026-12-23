# This week's earthquakes

The strong earthquakes of the past seven days on a world map, refreshed every morning. It is the app the built-in agent makes in the [Getting started](https://exuvia.run/docs/getting-started/) video: two SQL nodes, one Python node and one React view, with no credentials to set up.

## Run it

From a checkout of the `exuvia` repository:

```bash
uvx exuvia run examples/quakes
uvx exuvia serve examples/quakes
```

Then open [http://127.0.0.1:7420](http://127.0.0.1:7420).

| Node | Kind | What it does |
|---|---|---|
| `weekly_earthquakes` | Python | Every earthquake of the past seven days, from the U.S. Geological Survey's live feed. |
| `world_countries` | SQL | The countries' outlines, from public data. |
| `strong_quakes` | SQL | Only the strong ones, which the view `earthquakes` shows. |

## How it is deployed

With no server, on GitHub Actions and Cloudflare's free plan ([Deploy free](https://exuvia.run/docs/deploy-free/)). `wrangler.jsonc` and [the workflow](../../.github/workflows/deploy-quakes.yml) come from:

```bash
uvx exuvia setup cloudflare examples/quakes --name exuvia-quakes --cron "17 7 * * *"
```

The workflow is then adapted to this repository; its first lines say how.
