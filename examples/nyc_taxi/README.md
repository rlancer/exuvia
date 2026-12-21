# NYC Taxi Geo Explorer

A runnable spatial analytics tutorial built on Exuvia's bundled **Public S3 & Open Data** (`public_s3`) catalog — zero credentials required.

> **Live demo:** Try the published static edge build at **[exuvia.run/demos/nyc-taxi/](https://exuvia.run/demos/nyc-taxi/)** — built on GitHub Actions with `exuvia publish-view` and served with zero backend on Cloudflare Workers Static Assets ([how it works](https://exuvia.run/docs/publish-views/#free-scheduled-data-apps-on-cloudflare-workers)).

It combines:

- **~2.96M NYC TLC Yellow Taxi trips** per month queried live with `-- store: view` (bypassing Parquet storage so Exuvia never copies gigabytes of raw trips to disk).
- **260 official NYC TLC Taxi Zone polygons** (WGS84 `EPSG:4326`) joined from NYC Open Data (`open.nyc_taxi.zone_geometries`) and TLC's zone lookup table (`open.nyc_taxi.zones`).
- **A built-in Exuvia View** (`views/taxi_map`) that renders an interactive vector choropleth and corridor arc map completely offline inside the workbench sandbox.
- **Native Geo HTTP API & MapLibre GL app** (`map/index.html`) streaming RFC 7946 `application/geo+json` and running live DuckDB spatial `ST_Intersects` / `ST_MakeEnvelope` viewport queries over HTTP.

## 1. Run the project in the workbench

From a checkout of the `exuvia` repository:

```bash
uvx exuvia serve examples/nyc_taxi
```

Open [http://127.0.0.1:7420](http://127.0.0.1:7420) and click **Run** (or run from the CLI first):

```bash
uvx exuvia run examples/nyc_taxi
```

Five nodes run in order across two stages:

| Stage | Node | What it does |
|---|---|---|
| **Public data** | `yellow_trips` | `-- attach: open = public_s3` + `-- store: view` + `-- params: month` (`2024-01`). Stores only a 200-row preview sample; downstream nodes push filters and column projections directly to CloudFront Parquet. |
| **Public data** | `taxi_zones` | Joins `open.nyc_taxi.zone_geometries` (GeoJSON via DuckDB `ST_Read`) with `open.nyc_taxi.zones` (CSV), unions multi-part island zones (`ST_Union_Agg`), simplifies polygons (`ST_SimplifyPreserveTopology`), and computes centroids (`ST_Centroid`). |
| **Spatial analytics** | `zone_stats` | Aggregates pickups, dropoffs, revenue, average fare, distance, and card tip rate per zone while keeping the native `GEOMETRY` polygon column. |
| **Spatial analytics** | `hourly_borough` | Computes 24-hour pickup rhythm and tip rates by NYC borough. |
| **Spatial analytics** | `top_corridors` | Top 100 pickup-to-dropoff zone pairs with WGS84 `LineString` geometries (`ST_MakeLine`). |

Try switching the **`month`** run parameter (for example `2024-02` or `2024-03`) in the workbench to replay another month's ~3M trips without changing a line of SQL.

## 2. Explore the built-in NYC Taxi Map view

Open **Views → NYC Taxi Map** in the workbench:

- Switch between **Pickups**, **Revenue**, **Avg fare**, and **Avg tip %**.
- Filter by borough (**Manhattan**, **Queens**, **Brooklyn**, **Bronx**, **Staten Island**, **EWR**) to auto-zoom the vector choropleth.
- Click any taxi zone to inspect its stats and highlight its top pickup/dropoff corridors.

Because built-in Exuvia views run inside an offline sandbox (`connect-src 'none'`), `views/taxi_map` projects the GeoJSON zone polygons directly in SVG with zero external tile requests.

## 3. Query GeoJSON & run spatial SQL over the HTTP API

Exuvia's project HTTP API (`/api/...`) and Hub Data API (`/api/data/...`) both support:

- **`Accept: application/geo+json`** — streams any table with a `GEOMETRY` column, GeoJSON text column, or numeric `lon`/`lat` columns as an RFC 7946 `FeatureCollection`.
- **`Accept: application/vnd.apache.arrow.stream`** — streams typed Arrow IPC batches including standard **GeoArrow (`geoarrow.wkb`)** metadata for deck.gl, Lonboard, or GeoPandas.
- **Sandboxed DuckDB `ST_*` functions** — `ST_Intersects`, `ST_MakeEnvelope`, `ST_Within`, `ST_Distance`, `ST_Centroid`, `ST_SimplifyPreserveTopology`, `ST_Area`, and `ST_AsGeoJSON` all run inside read-only query sandboxes (while GDAL file readers like `ST_Read` remain blocked).
- **`format=geojson`** — download any node or SQL result as a `.geojson` file for QGIS or kepler.gl.

### Fetch zone polygons as GeoJSON (`curl`)

Against a local `exuvia serve examples/nyc_taxi`:

```bash
curl -H "Accept: application/geo+json" \
  http://127.0.0.1:7420/api/nodes/zone_stats/data > nyc_taxi_zones.geojson
```

Or download directly as a `.geojson` file:

```bash
curl "http://127.0.0.1:7420/api/nodes/zone_stats/export?format=geojson" -o nyc_taxi_zones.geojson
```

### Run a live spatial bounding-box query (`ST_Intersects`)

```bash
curl -X POST http://127.0.0.1:7420/api/query \
  -H "Content-Type: application/json" \
  -H "Accept: application/geo+json" \
  -d '{
    "sql": "SELECT location_id, zone, pickups, revenue, geom FROM zone_stats WHERE ST_Intersects(geom, ST_MakeEnvelope(-74.01, 40.74, -73.96, 40.78)) ORDER BY pickups DESC"
  }'
```

### Against an Exuvia Hub with a Data API key

Create a read-only Data API key in the hub's account menu (**Data API keys**), then query with `GET /api/data/query` (which supports `ETag` / `If-None-Match` `304 Not Modified` caching):

```bash
curl -G https://hub.example.com/api/data/query \
  -H "Authorization: Bearer exd_..." \
  -H "Accept: application/geo+json" \
  --data-urlencode 'sql=SELECT location_id, zone, pickups, geom FROM "nyc_taxi".zone_stats WHERE ST_Intersects(geom, ST_MakeEnvelope(-74.01, 40.74, -73.96, 40.78))'
```

## 4. Open the standalone MapLibre GL 3D map

To combine Exuvia's GeoJSON & spatial SQL API with live MapLibre GL basemap tiles and 3D zone extrusions:

1. Start Exuvia with CORS enabled for your local static server:

   ```bash
   EXUVIA_CORS_ORIGINS="http://127.0.0.1:8080" uvx exuvia serve examples/nyc_taxi
   ```

2. Serve `examples/nyc_taxi/map/` in a second terminal:

   ```bash
   python3 -m http.server 8080 --directory examples/nyc_taxi/map
   ```

3. Open [http://127.0.0.1:8080](http://127.0.0.1:8080) in your browser:
   - Toggle **3D Extrude** and switch metrics (**Pickups**, **Revenue**, **Avg fare**, **Avg tip %**).
   - Click any zone to filter the **Top 100 Corridors** overlay.
   - Pan/zoom anywhere in NYC and click **Query viewport (`ST_Intersects`)** to run a live DuckDB spatial bounding-box query against Exuvia's HTTP API.
   - To point it at a deployed hub instead of local `serve`, fill in the hub URL, project ID (`nyc_taxi`), and a read-only Data API key (`exd_...`).
