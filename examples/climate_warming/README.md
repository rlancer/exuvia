# Global Climate Warming Explorer

A flagship polyglot SQL + Python + Spatial analytics example built on **NOAA open climate data** and Exuvia's bundled **Public S3 & Open Data** (`public_s3`) catalog — zero credentials required.

> **Live demo:** Try the published static edge build at **[exuvia.run/demos/climate-warming/](https://exuvia.run/demos/climate-warming/)** — built and refreshed weekly on GitHub Actions with `exuvia publish-view` and served with zero backend on Cloudflare Workers Static Assets ([how it works](https://exuvia.run/docs/deploy-free/)).

It showcases the full Exuvia platform in one project graph:

- **A cinematic 3D globe in one view (`views/living_planet`)**: a scroll-driven story and a free explore mode over NOAA's whole land and ocean record since 1850, in WebGL2 written for the view, with no graphics library. See [section 2](#2-open-every-month-since-1850).
- **Decade-partitioned Python ingestion (`partition_by="decade"`)**: `ghcn_monthly` downloads NOAA NCEI's official homogenized **GHCN-Monthly v4 (`QCF`)** archive (~27k global stations, 1950–present, updated continuously), parses the fixed-width `.inv` + `.dat` files in DuckDB C++, and uses `exuvia.partitions()` so incremental and weekly scheduled runs refresh only the current decade (`2020`).
- **Zero-copy live public S3 Parquet view (`-- store: view`)**: `daily_tmax` queries NOAA's **GHCN-Daily** S3 bucket (`open.climate.noaa_daily($focus_year, 'TMAX')`, ~4.3M daily rows/year) directly without copying gigabytes locally.
- **Polyglot statistical modeling in Python**: `station_trends` reads `ghcn_monthly` lazily via `duckdb.DuckDBPyRelation`, computes per-station calendar-month anomalies relative to each station's own baseline (`1961–1990`, avoiding station-mix bias), and fits vectorized NumPy OLS warming slopes (°C/decade), 95% CIs, $R^2$, p-values, hemisphere-aware winter vs. summer slopes, and post-2000 warming acceleration across **~5,900 continuous 40+ year stations**.
- **DuckDB Spatial SQL (`ST_Within`, `ST_DWithin`, `ST_SimplifyPreserveTopology`, `ST_Centroid`)**: joins weather stations onto 176 Natural Earth 110m WGS84 country polygons (`open.geo.world_countries`), combining 75-year warming trends with live S3 daily extreme-heat days ($\ge 35\,^\circ\text{C}$).
- **Built-in Vega-Lite node charts**: warming-by-latitude scatter, fastest-warming countries bar chart, global warming stripes, and Arctic amplification latitude bars right inside the workbench.
- **Offline built-in React view (`views/warming_explorer`)**: interactive world choropleth + station overlay, **Ed Hawkins–style Warming Stripes** (1950–present) for Global Land, any continent, or any clicked country, and an Arctic amplification chart — zero external tiles.
- **Standalone MapLibre GL 3D Globe (`globe/index.html`)**: spinning 3D Earth streaming RFC 7946 `application/geo+json` layers and running live `ST_Intersects` / `ST_MakeEnvelope` viewport spatial SQL over Exuvia's HTTP API.

## 1. Run the project in the workbench

From a checkout of the `exuvia` repository:

```bash
uvx exuvia serve examples/climate_warming
```

Open [http://127.0.0.1:7420](http://127.0.0.1:7420) and click **Run** (or run from the CLI first):

```bash
uvx exuvia run examples/climate_warming
```

Eleven nodes run across two stages (~20–25 seconds on a cold run; subsequent incremental runs reuse historical decade partitions):

| Stage | Node | Kind | What it does |
|---|---|---|---|
| **Public data** | `world_countries` | SQL | `-- attach: open = public_s3` loads Natural Earth 110m WGS84 polygons (`open.geo.world_countries`), fixes `ISO_A3 = '-99'` entries (France, Norway), simplifies boundaries, and computes centroids. |
| **Public data** | `ghcn_monthly` | Python | `@exuvia.node(partition_by="decade", schedule="0 6 * * 1")` downloads NOAA GHCN-Monthly v4 homogenized temperatures (1950–present), parses in DuckDB C++, and refreshes only the newest decade on re-runs. |
| **Public data** | `daily_tmax` | SQL | `-- attach: open = public_s3` + `-- store: view` + `-- params: focus_year` queries ~4.3M daily TMAX readings on S3 with zero local copy. |
| **Warming analytics** | `station_trends` | Python | Reads `ghcn_monthly` via `DuckDBPyRelation`, computes calendar-month anomalies (`baseline_start`..`baseline_end`), and fits vectorized OLS slopes, 95% CIs, p-values, seasonal splits, and acceleration. |
| **Warming analytics** | `country_warming` | SQL | Spatially joins `station_trends` into `world_countries` (`ST_Within` / `ST_DWithin`) alongside live `$focus_year` daily extreme-heat days ($\ge 35\,^\circ\text{C}$) while preserving native `GEOMETRY` polygons. |
| **Warming analytics** | `warming_stripes` | SQL | Computes 1950–present annual anomalies for area-weighted **Global Land** ($\cos(\text{lat})$ band-weighted), every continent, and every country. |
| **Warming analytics** | `latitude_profile` | SQL | Aggregates warming rates across 15° latitude bands, highlighting **Arctic amplification** (75°N–90°N warming ~2.5–3× faster than the tropics). |

| **Public data** | `planet_grid` | Python | Downloads NOAA's **NOAAGlobalTemp v6.1** grid: every 5° cell of land and ocean, every month since January 1850 (~5.5M rows). `h5py`, which it needs to read netCDF-4, is in the project's `pyproject.toml`. |
| **Warming analytics** | `planet_monthly` | SQL | The planet's area-weighted mean per month against 1850–1900, the period the Paris Agreement's 1.5 °C is measured from. |
| **Warming analytics** | `planet_frames` | Python | One map per year, packed at a byte a cell so a view can load it straight into a 3D texture. |
| **Warming analytics** | `station_decades` | SQL | Each station's mean anomaly per decade, for the histogram the stations fly into. |

Try changing the run parameters in the workbench without editing code:
- **`focus_year`**: switch from `2025` to `2024` or `2023` to re-scan another year of NOAA GHCN-Daily S3 Parquet for extreme-heat days.
- **`baseline_start` / `baseline_end`**: shift from the WMO `1961–1990` normal to `1951–1980` or `1981–2010`.
- **`min_years`**: raise to `60` for ultra-long-running stations only, or lower to `30` for denser tropical coverage.

## 2. Open Every month since 1850

Open **Views → Every month since 1850** (this is the view published at [exuvia.run/demos/climate-warming/](https://exuvia.run/demos/climate-warming/)):

- **Scroll** for the story: the yearly maps play over the globe, a ring per year stands up into a spiral, 5,900+ stations rise from the ground and then fly into a histogram that moves decade by decade, and the globe shows the change since the year you were born.
- **Explore the globe** to turn it yourself: drag, zoom, play the years, switch between heat, stations, rings and spiral, and click anywhere for that place's record since 1850. The address keeps the place (`#at=59.9,10.7`), so a link opens on it. Space plays, the arrow keys step a year, Escape goes back.
- **Sound** turns the record into notes, a year each: warmer is higher.

| File | What it holds |
|---|---|
| `App.tsx` | the story: what each chapter says and which scene it asks for |
| `Explore.tsx` | the free globe and the place card |
| `engine.ts`, `shaders.ts` | the renderer: eases every number towards the scene it is given |
| `ramp.ts` | the one colour scale the globe, rings, stations and charts share |
| `data.ts` | node outputs into typed arrays, and what the copy counts from them |
| `units.ts` | °F or °C: what the reader picked, or what their browser's region uses |
| `mark.ts` | exuvia's mark, for the bar that leads back to exuvia.run and steps aside as you scroll |
| `earth.json`, `font.css` | relief, city lights and coastline as one WebP, and the typeface; made by `tools/earth_assets.py` |
| `card.png` | the picture a link to the published view shows (`card` in `view.json`) |

Every number in the text is computed from the data when the page opens, so a weekly refresh keeps it true.

## 3. Explore the Global Warming Explorer dashboard

Open **Views → Global Warming Explorer** in the workbench:

- Switch between **Warming (°C/dec)**, **Recent 5y anom**, **Winter rate**, **Summer rate**, and **Hot days ≥35°C**.
- Filter by continent (**World**, **North America**, **Europe**, **Asia**, **South America**, **Africa**, **Oceania**) to frame each region cleanly.
- Toggle **Show stations** to inspect individual NOAA weather stations on top of the country choropleth.
- Click any country to update the **Ed Hawkins–style Warming Stripes** (1950–present), inspect its winter vs. summer split and post-2000 acceleration, and list its fastest-warming stations.

## 4. Query GeoJSON & spatial SQL over the HTTP API

Exuvia serves both native `GEOMETRY` polygon tables (`country_warming`) and `lon`/`lat` point tables (`station_trends`) as RFC 7946 `application/geo+json`:

### Fetch country warming polygons as GeoJSON

```bash
curl -H "Accept: application/geo+json" \
  http://127.0.0.1:7420/api/nodes/country_warming/data > country_warming.geojson
```

### Fetch ~5,900 weather stations as GeoJSON points

```bash
curl -H "Accept: application/geo+json" \
  http://127.0.0.1:7420/api/nodes/station_trends/data > station_trends.geojson
```

### Run a live spatial bounding-box query (`ST_Intersects`)

```bash
curl -X POST http://127.0.0.1:7420/api/query \
  -H "Content-Type: application/json" \
  -H "Accept: application/geo+json" \
  -d '{
    "sql": "SELECT iso_a3, country, warming_c_decade, recent_anomaly_c, geom FROM country_warming WHERE ST_Intersects(geom, ST_MakeEnvelope(-15, 35, 45, 72)) ORDER BY warming_c_decade DESC"
  }'
```

## 5. Launch the standalone MapLibre GL 3D Globe

To explore global warming on a spinning 3D Earth backed live by Exuvia's GeoJSON & spatial SQL API:

1. Start Exuvia with CORS enabled for your local static server:

   ```bash
   EXUVIA_CORS_ORIGINS="http://127.0.0.1:8080" uvx exuvia serve examples/climate_warming
   ```

2. Serve `examples/climate_warming/globe/` in a second terminal:

   ```bash
   python3 -m http.server 8080 --directory examples/climate_warming/globe
   ```

3. Open [http://127.0.0.1:8080](http://127.0.0.1:8080) in your browser:
   - Spin the **3D Globe** (or toggle flat **Mercator** projection) and toggle the **Stations** overlay.
   - Switch metrics (**Warming °C/decade**, **Recent 5-yr anomaly**, **Winter warming**, **Summer warming**, **Hot days ≥35°C**).
   - Zoom into any region (e.g. Europe, the Arctic, or North America) and click **Query viewport (`ST_Intersects`)** to run a live DuckDB spatial filter against Exuvia's HTTP API.
   - To connect to a deployed Exuvia Hub instead of local `serve`, fill in the hub URL, project ID (`climate_warming`), and a read-only Data API key (`exd_...`).
