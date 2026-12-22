# New York, drawn by its cabs

A city drawn by nothing but the spots where people got in and out of yellow cabs, and one Friday of 2010 driven through it, ride by ride. SQL and Python nodes and a React view, with no credentials to set up.

> **Live demo:** **[exuvia.run/demos/nyc-taxi/](https://exuvia.run/demos/nyc-taxi/)**, built and refreshed every Monday on GitHub Actions with `exuvia publish-view` and served as static files with no backend ([how it works](https://exuvia.run/docs/deploy-free/)).

The project also has a map of one month by taxi zone, and shows how to query it [as GeoJSON over HTTP](#query-geojson-and-spatial-sql-over-the-http-api).

## Run it

From a checkout of the `exuvia` repository:

```bash
uvx exuvia run examples/nyc_taxi
uvx exuvia serve examples/nyc_taxi
```

Then open [http://127.0.0.1:7420](http://127.0.0.1:7420) and **Views → New York, drawn by its cabs**. A run reads a few hundred MB from the city's public files and takes a minute or so.

| Stage | Node | Kind | What it does |
|---|---|---|---|
| **Public data** | `gps_rides` | SQL | Every yellow cab ride of October 2010, with the exact spots where it began and ended. |
| | `latest_rides` | Python | The newest Friday the city has published: yellow cabs, Uber and Lyft. |
| | `ride_counts` | Python | How many rides each month had since 2009, from the ends of the files, without reading a ride. |
| | `yellow_trips` | SQL | One month of rides with zones, as a live view (`-- store: view`): nothing is copied. |
| | `taxi_zones` | SQL | The city's taxi zones, with their polygons simplified. |
| **One Friday in 2010** | `city_print` | Python | 27.7 million spots as two pictures, ink on paper. |
| | `friday_rides` | SQL | One day from 5 a.m. to 5 a.m., ride by ride, in meters from Midtown. |
| | `friday_hours` | SQL | That day in steps of ten minutes: rides, fares, speed. |
| | `busiest_corners` | SQL | The squares of 100 m where most rides began, by day and by night. |
| | `crossings` | Python | The way over each river, along the roads with the most spots. |
| | `friday_pack` | Python | All of it packed into one small row for the view. |
| **The latest Friday** | `zone_spots`, `zone_squares` | SQL | Which streets of a zone cabs stopped on in 2010, and which zone a square is in. |
| | `latest_pack` | Python | One in four rides of the latest Friday, packed for the view. |
| **Zone map** | `zone_stats` | SQL | Pickups, revenue, fares and tips by zone, with its polygon. |
| | `hourly_borough` | SQL | Rides and tips by hour and borough. |
| | `top_corridors` | SQL | The 100 busiest pairs of zones, as lines. |

Two run parameters change what is shown. `friday` is the day the story drives through, any of 2010, and its month draws the city. `month` is the month of the zone map, any since 2011. The words of the story are about October 15, 2010; its numbers come from the data on load.

## The view

`views/drawn_by_cabs` is React and WebGL2 written for the view, with no map and no npm packages, so it also runs in the workbench's sandbox with no network.

- **There is no map in it.** Streets, avenues, bridges and airports are where the spots are.
- **Scrolling runs the meter** through one Friday, one thing to a chapter: the airport runs at 5 a.m., the morning rush at 8.8 miles an hour, towers as tall as the rides that begin under them, the afternoon hour when cabs vanish because the drivers change shifts, and the night, when the towers move downtown.
- **Then the years go by**, 2009 to today, with cabs in yellow and Uber and Lyft in blue, and stop at the latest Friday.
- **Pick a corner** puts a pin anywhere and shows when people hailed a cab there, where they went, and every one of those rides. The time can be dragged or played. The address keeps the pin (`#at=40.7257,-73.9920`), so it can be linked to.

`tools/fonts.py` makes the two typefaces. What it makes is committed, so you only run it to change something.

### What is measured, and what is drawn in

- When and where a ride of 2010 began and ended is in the data. The way between is not. In Manhattan it is drawn along an avenue and then a street, and across the water along the roads with the most spots.
- About 3% of the rides had no usable GPS fix, or left the area drawn. They count in the totals and are not drawn.
- The city's files have exact spots for 2009 and 2010 only. On the latest Friday a ride has a zone, and its light is put on a street in that zone where cabs stopped in 2010.
- Uber and Lyft have files of their own since February 2019. Before that they are among the other for-hire cars, so the blue line has those in it.
- Some of October 2010 is missing from the city's files: its first three days have the rides of only one of two meter companies.

## The zone map

**Views → NYC Taxi Map** is a smaller view, on the `month` parameter. Switch between pickups, revenue, average fare and average tip, pick a borough, and click a zone for its numbers and its busiest pairs. It draws the polygons as SVG, with no tiles from anywhere.

## Query GeoJSON and spatial SQL over the HTTP API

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

## A MapLibre GL map on that API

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

## The data

[Trip records](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page) of the NYC Taxi & Limousine Commission, and the [taxi zones](https://data.cityofnewyork.us/Transportation/NYC-Taxi-Zones/8meu-9t5y) from NYC Open Data. The commission did not create the trip data and does not vouch for its accuracy: the companies that run the meters and the apps hand it in. The typefaces are Overpass and Overpass Mono, under the SIL Open Font License 1.1.
