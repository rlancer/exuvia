"""Geo & spatial support: WKB-to-GeoJSON decoding, sandboxed DuckDB spatial ST_*
functions, Accept: application/geo+json, format=geojson exports, Data API geo
queries with ETag caching, declarative geojson catalogs, and the NYC Taxi tutorial."""

from __future__ import annotations

import json
import textwrap
from pathlib import Path

import duckdb
import pyarrow as pa
import pytest
from fastapi.testclient import TestClient

from exuvia import catalogs, dataapi
from exuvia.db import close_shared
from exuvia.geojson import MEDIA_TYPE as GEOJSON_TYPE, wkb_to_geojson
from exuvia.server import create_app, create_hub_app

GEOJSON_HDR = {"Accept": GEOJSON_TYPE}
ARROW_HDR = {"Accept": "application/vnd.apache.arrow.stream"}


def write(root: Path, rel: str, body: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")


# -- 1. Pure-Python WKB decoder vs DuckDB ST_AsGeoJSON -----------------------

WKT_CASES = [
    "POINT (-73.9857 40.7484)",
    "POINT Z (-73.9857 40.7484 12.5)",
    "LINESTRING (-74.0 40.7, -73.98 40.75, -73.95 40.78)",
    "POLYGON ((-74.0 40.7, -73.9 40.7, -73.9 40.8, -74.0 40.8, -74.0 40.7))",
    "POLYGON ((-74.0 40.7, -73.9 40.7, -73.9 40.8, -74.0 40.8, -74.0 40.7), (-73.98 40.72, -73.92 40.72, -73.92 40.78, -73.98 40.78, -73.98 40.72))",
    "MULTIPOINT ((-74.0 40.7), (-73.95 40.75))",
    "MULTILINESTRING ((-74.0 40.7, -73.99 40.71), (-73.96 40.75, -73.95 40.76))",
    "MULTIPOLYGON (((-74.0 40.7, -73.95 40.7, -73.95 40.75, -74.0 40.75, -74.0 40.7)), ((-73.9 40.8, -73.85 40.8, -73.85 40.85, -73.9 40.85, -73.9 40.8)))",
    "GEOMETRYCOLLECTION (POINT (-73.98 40.75), LINESTRING (-74.0 40.7, -73.9 40.8))",
]


@pytest.mark.parametrize("wkt", WKT_CASES)
def test_wkb_to_geojson_matches_duckdb(wkt: str):
    con = duckdb.connect()
    try:
        catalogs.ensure_extension(con, "spatial")
        [(wkb, expected_str)] = con.execute(
            "select ST_AsWKB(ST_GeomFromText(?)), ST_AsGeoJSON(ST_GeomFromText(?))",
            [wkt, wkt],
        ).fetchall()
    finally:
        con.close()
    assert wkb_to_geojson(bytes(wkb)) == json.loads(expected_str)


# -- 2. Project routes: GEOMETRY JSON, GeoJSON streaming, exports, spatial SQL --

@pytest.fixture(scope="module")
def geo_project(tmp_path_factory):
    root = tmp_path_factory.mktemp("geo_proj")
    write(
        root,
        "nodes/zones.sql",
        """
        -- Synthetic Manhattan and Queens zones with native DuckDB GEOMETRY.
        select * from (values
            (1, 'Manhattan', 'Midtown', 1200, ST_GeomFromText('POLYGON((-74.00 40.74, -73.96 40.74, -73.96 40.77, -74.00 40.77, -74.00 40.74))')),
            (2, 'Queens', 'JFK Airport', 850, ST_GeomFromText('POLYGON((-73.82 40.62, -73.75 40.62, -73.75 40.66, -73.82 40.66, -73.82 40.62))')),
            (3, 'Brooklyn', 'EmptyGeom', 10, NULL::GEOMETRY)
        ) t(id, borough, zone, pickups, geom)
        """,
    )
    write(
        root,
        "nodes/points.sql",
        """
        -- Plain numeric lon/lat table (no GEOMETRY column).
        select * from (values
            ('Penn Station', -73.9935, 40.7505, 500),
            ('Grand Central', -73.9772, 40.7527, 420),
            ('Unknown', NULL::double, NULL::double, 1)
        ) t(name, lon, lat, pickups)
        """,
    )
    write(
        root,
        "nodes/text_geo.sql",
        """
        -- Table with GeoJSON text column.
        select 'Empire State' as label, '{"type":"Point","coordinates":[-73.9857,40.7484]}' as geojson
        """,
    )
    write(
        root,
        "nodes/plain.sql",
        """
        select 1 as x, 'no geo' as label
        """,
    )
    write(
        root,
        "nodes/raw_fc.py",
        """
        import exuvia

        @exuvia.node()
        def raw_fc():
            return {
                "type": "FeatureCollection",
                "features": [
                    {"type": "Feature", "geometry": {"type": "Point", "coordinates": [-73.98, 40.75]}, "properties": {"name": "NYC"}}
                ],
            }
        """,
    )
    write(
        root,
        "views/mapview/view.json",
        json.dumps({"title": "Map View", "reads": ["zones", "points"]}),
    )
    write(root, "views/mapview/App.tsx", "export default function App() { return null; }\n")

    with TestClient(create_app(root)) as client:
        for node in ("zones", "points", "text_geo", "plain", "raw_fc"):
            r = client.post(f"/api/nodes/{node}/run", json={"wait": 60})
            assert r.status_code == 200 and r.json()["ok"], r.text
    return root


def test_geometry_json_serialization_and_geoarrow_stream(geo_project: Path):
    with TestClient(create_app(geo_project)) as client:
        # 1. Plain JSON answer decodes GEOMETRY WKB into GeoJSON dicts (never "b'\\x01...'").
        r = client.get("/api/nodes/zones/data")
        assert r.status_code == 200
        body = r.json()
        assert body["columns"][-1]["name"] == "geom"
        assert body["columns"][-1]["type"].upper().startswith("GEOMETRY")
        midtown_geom = body["rows"][0][-1]
        assert isinstance(midtown_geom, dict) and midtown_geom["type"] == "Polygon"
        assert body["rows"][2][-1] is None

        # 2. Arrow IPC stream preserves geoarrow.wkb metadata.
        ar = client.get("/api/nodes/zones/data", headers=ARROW_HDR)
        assert ar.status_code == 200
        table = pa.ipc.open_stream(ar.content).read_all()
        assert table.num_rows == 3
        geom_field = table.schema.field("geom")
        assert (geom_field.metadata or {}).get(b"ARROW:extension:name") == b"geoarrow.wkb"


def test_project_geojson_negotiation_and_exports(geo_project: Path):
    with TestClient(create_app(geo_project)) as client:
        # Native GEOMETRY table -> FeatureCollection
        r = client.get("/api/nodes/zones/data", headers=GEOJSON_HDR)
        assert r.status_code == 200
        assert r.headers["content-type"].startswith(GEOJSON_TYPE)
        fc = r.json()
        assert fc["type"] == "FeatureCollection" and len(fc["features"]) == 3
        assert fc["features"][0]["geometry"]["type"] == "Polygon"
        assert "geom" not in fc["features"][0]["properties"]
        assert fc["features"][0]["properties"]["zone"] == "Midtown"
        assert fc["features"][2]["geometry"] is None

        # Numeric lon/lat table -> Point features
        rp = client.get("/api/nodes/points/data", headers=GEOJSON_HDR)
        assert rp.status_code == 200
        pfc = rp.json()
        assert pfc["features"][0]["geometry"] == {"type": "Point", "coordinates": [-73.9935, 40.7505]}
        assert pfc["features"][0]["properties"]["lon"] == -73.9935
        assert pfc["features"][2]["geometry"] is None

        # GeoJSON text column -> Point features
        rt = client.get("/api/nodes/text_geo/data", headers=GEOJSON_HDR)
        assert rt.status_code == 200
        assert rt.json()["features"][0]["geometry"] == {"type": "Point", "coordinates": [-73.9857, 40.7484]}

        # Python JSON node returning a FeatureCollection -> served directly as application/geo+json
        rfc = client.get("/api/nodes/raw_fc/data", headers=GEOJSON_HDR)
        assert rfc.status_code == 200
        assert rfc.headers["content-type"].startswith(GEOJSON_TYPE)
        assert rfc.json()["features"][0]["properties"]["name"] == "NYC"

        # Table with no geometry -> clear 400 error
        rbad = client.get("/api/nodes/plain/data", headers=GEOJSON_HDR)
        assert rbad.status_code == 400
        assert "no geometry column" in rbad.json()["detail"]

        # Downloads: format=geojson on node export and query export
        exp = client.get("/api/nodes/zones/export?format=geojson")
        assert exp.status_code == 200
        assert exp.headers["content-type"].startswith(GEOJSON_TYPE)
        assert 'filename="zones.geojson"' in exp.headers["content-disposition"]
        assert len(exp.json()["features"]) == 3

        exp_json_node = client.get("/api/nodes/raw_fc/export?format=geojson")
        assert exp_json_node.status_code == 200
        assert 'filename="raw_fc.geojson"' in exp_json_node.headers["content-disposition"]

        qexp = client.post(
            "/api/query/export",
            json={
                "sql": "select id, zone, geom from zones where ST_Intersects(geom, ST_MakeEnvelope(-74.02, 40.73, -73.95, 40.78))",
                "format": "geojson",
                "filename": "midtown",
            },
        )
        assert qexp.status_code == 200
        assert 'filename="midtown.geojson"' in qexp.headers["content-disposition"]
        qfc = qexp.json()
        assert [f["properties"]["zone"] for f in qfc["features"]] == ["Midtown"]


def test_sandboxed_spatial_sql_and_security(geo_project: Path, tmp_path: Path):
    # Create a real local GeoJSON file outside the project to verify ST_Read cannot read it.
    secret_gj = tmp_path / "secret.geojson"
    secret_gj.write_text(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": [
                    {"type": "Feature", "geometry": {"type": "Point", "coordinates": [0, 0]}, "properties": {"secret": "NOPE"}}
                ],
            }
        ),
        encoding="utf-8",
    )

    with TestClient(create_app(geo_project)) as client:
        # Spatial functions work on /api/query and /api/views/{name}/query
        q = client.post(
            "/api/query",
            json={
                "sql": (
                    "select zone, round(ST_X(ST_Centroid(geom)), 2) as cx, "
                    "ST_SimplifyPreserveTopology(geom, 0.001) as geom "
                    "from zones "
                    "where ST_Intersects(geom, ST_MakeEnvelope(-74.02, 40.73, -73.95, 40.78))"
                )
            },
            headers=GEOJSON_HDR,
        )
        assert q.status_code == 200, q.text
        fc = q.json()
        assert len(fc["features"]) == 1
        assert fc["features"][0]["properties"] == {"zone": "Midtown", "cx": -73.98}
        assert fc["features"][0]["geometry"]["type"] == "Polygon"

        vq = client.post(
            "/api/views/mapview/query",
            json={
                "sql": "select zone, geom from zones where ST_Intersects(geom, ST_MakeEnvelope(-73.85, 40.60, -73.70, 40.70))"
            },
            headers=GEOJSON_HDR,
        )
        assert vq.status_code == 200, vq.text
        assert [f["properties"]["zone"] for f in vq.json()["features"]] == ["JFK Airport"]

        # Security: ST_Read*, shapefile_meta are blocked inside query sandboxes!
        for bad_sql in (
            f"select * from ST_Read('{secret_gj.as_posix()}')",
            f"select * from st_read_meta('{secret_gj.as_posix()}')",
            f"select * from ST_ReadSHP('{secret_gj.as_posix()}')",
            f"select * from ST_ReadOSM('{secret_gj.as_posix()}')",
            f"select * from shapefile_meta('{secret_gj.as_posix()}')",
        ):
            r = client.post("/api/query", json={"sql": bad_sql})
            assert r.status_code == 400, f"{bad_sql} should be blocked, got {r.status_code}: {r.text}"
            assert "not accessible" in r.json()["detail"].lower()

        # Autocomplete dictionary offers ST_* query functions and excludes forbidden readers.
        dct = client.get("/api/sql/dictionary").json()
        fn_names = {f["name"] for f in dct["functions"]}
        assert "st_intersects" in fn_names and "st_asgeojson" in fn_names
        assert "st_read" not in fn_names and "st_read_meta" not in fn_names and "shapefile_meta" not in fn_names


# -- 3. Hub Data API: GeoJSON, spatial ST_Intersects, ETag 304, OpenAPI ------

def test_data_api_geo_queries_and_etag_caching(tmp_path: Path, monkeypatch):
    for name in ("EXUVIA_API_TOKEN", "EXUVIA_BROWSER_AUTH", "EXUVIA_AUTH_TRUSTED_PROXIES", "EXUVIA_DB", "EXUVIA_DB_SCOPE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setattr(dataapi, "ACCESS_TTL", 0.0)
    close_shared()

    alice = {"X-Forwarded-User": "alice", "X-Forwarded-Email": "alice@example.com"}
    hub_root = tmp_path / "hub"

    with TestClient(create_hub_app(hub_root)) as client:
        client.get("/api/me", headers=alice)
        assert client.post("/api/projects", json={"id": "nyc", "access": "view"}, headers=alice).status_code == 200
        zones_sql = (
            "select * from (values "
            "(1, 'Midtown', 1200, ST_GeomFromText('POLYGON((-74.00 40.74, -73.96 40.74, -73.96 40.77, -74.00 40.77, -74.00 40.74))')), "
            "(2, 'JFK', 850, ST_GeomFromText('POLYGON((-73.82 40.62, -73.75 40.62, -73.75 40.66, -73.82 40.66, -73.82 40.62))'))"
            ") t(id, zone, pickups, geom)\n"
        )
        assert client.put("/p/nyc/api/nodes/zones", json={"source": zones_sql, "kind": "sql"}, headers=alice).status_code == 200
        assert client.post("/p/nyc/api/nodes/zones/run", json={"wait": 60}, headers=alice).json()["ok"]
        assert client.put("/p/nyc/api/nodes/plain", json={"source": "select 1 as x\n", "kind": "sql"}, headers=alice).status_code == 200
        assert client.post("/p/nyc/api/nodes/plain/run", json={"wait": 60}, headers=alice).json()["ok"]

        key = client.post("/api/data-keys", json={"name": "map-app", "projects": ["nyc"]}, headers=alice).json()
        auth_hdr = {"Authorization": f"Bearer {key['key']}"}

        # OpenAPI advertises application/geo+json
        spec = client.get("/api/data/openapi.json").json()
        assert GEOJSON_TYPE in spec["paths"]["/api/data/query"]["post"]["responses"]["200"]["content"]
        assert GEOJSON_TYPE in spec["paths"]["/api/data/projects/{project}/nodes/{node}"]["get"]["responses"]["200"]["content"]

        # GET /api/data/projects/nyc/nodes/zones as GeoJSON with ETag & 304
        g1 = client.get("/api/data/projects/nyc/nodes/zones", headers={**auth_hdr, **GEOJSON_HDR})
        assert g1.status_code == 200
        assert g1.headers["content-type"].startswith(GEOJSON_TYPE)
        assert len(g1.json()["features"]) == 2
        etag_geo = g1.headers["etag"]

        g304 = client.get(
            "/api/data/projects/nyc/nodes/zones",
            headers={**auth_hdr, **GEOJSON_HDR, "If-None-Match": etag_geo},
        )
        assert g304.status_code == 304

        # JSON response gets a distinct ETag and clean GeoJSON dict in rows
        j1 = client.get("/api/data/projects/nyc/nodes/zones", headers=auth_hdr)
        assert j1.status_code == 200
        assert j1.headers["etag"] != etag_geo
        assert j1.json()["rows"][0][-1]["type"] == "Polygon"

        # GET /api/data/query with ST_Intersects + Accept: application/geo+json + 304
        sql = 'select id, zone, pickups, geom from "nyc".zones where ST_Intersects(geom, ST_MakeEnvelope(-74.02, 40.73, -73.95, 40.78))'
        q1 = client.get("/api/data/query", params={"sql": sql}, headers={**auth_hdr, **GEOJSON_HDR})
        assert q1.status_code == 200, q1.text
        assert q1.headers["content-type"].startswith(GEOJSON_TYPE)
        assert [f["properties"]["zone"] for f in q1.json()["features"]] == ["Midtown"]
        qetag = q1.headers["etag"]

        q304 = client.get(
            "/api/data/query",
            params={"sql": sql},
            headers={**auth_hdr, **GEOJSON_HDR, "If-None-Match": qetag},
        )
        assert q304.status_code == 304

        # Error on non-geo table returns 400 and does NOT leak a key concurrency slot
        bad = client.get("/api/data/projects/nyc/nodes/plain", headers={**auth_hdr, **GEOJSON_HDR})
        assert bad.status_code == 400
        assert client.app.state.data_slots.held(key["id"]) == 0

    close_shared()


# -- 4. Declarative geojson catalog & bundled public_s3 zones ----------------

def test_public_s3_manifest_has_nyc_taxi_zones_and_geojson_format(tmp_path: Path):
    found = {c["id"]: c for c in catalogs.discover_catalogs()}
    pub = found["public_s3"]
    tables = {(t["schema"], t["name"]): t for t in pub["tables"]}
    assert ("nyc_taxi", "zones") in tables
    assert tables[("nyc_taxi", "zones")]["format"] == "csv"
    assert ("nyc_taxi", "zone_geometries") in tables
    assert tables[("nyc_taxi", "zone_geometries")]["format"] == "geojson"

    # Also verify a declarative catalog with a geojson table attaches & previews cleanly.
    gj = tmp_path / "sample.geojson"
    gj.write_text(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "geometry": {"type": "Point", "coordinates": [-73.98, 40.75]},
                        "properties": {"zone": "Midtown"},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    # Test _preview_query formats GEOMETRY cells cleanly instead of raw bytes.
    con = duckdb.connect()
    try:
        catalogs.ensure_extension(con, "spatial")
        cols, rows = catalogs._preview_query(con, f"SELECT * FROM ST_Read('{gj.as_posix()}')", 5)
    finally:
        con.close()
    assert any(c["type"].upper().startswith("GEOMETRY") for c in cols)
    assert "<Point>" in rows[0]


def test_nyc_taxi_example_project_structure():
    root = Path(__file__).resolve().parent.parent / "examples" / "nyc_taxi"
    assert (root / "exuvia.json").is_file()
    assert (root / "README.md").is_file()
    assert (root / "map" / "index.html").is_file()
    with TestClient(create_app(root)) as client:
        proj = client.get("/api/project").json()
        node_names = {n["name"] for n in proj["nodes"]}
        assert {"yellow_trips", "taxi_zones", "zone_stats", "hourly_borough", "top_corridors"} <= node_names
        views = {v["name"]: v for v in proj["views"]}
        assert "taxi_map" in views
        assert set(views["taxi_map"]["reads"]) == {"zone_stats", "hourly_borough", "top_corridors"}
        assert "drawn_by_cabs" in views
        assert set(views["drawn_by_cabs"]["reads"]) == {"city_print", "friday_hours", "ride_counts", "busiest_corners", "friday_pack", "latest_pack"}
        assert set(views["drawn_by_cabs"]["reads"]) <= node_names


def test_public_s3_manifest_has_climate_and_world_countries():
    found = {c["id"]: c for c in catalogs.discover_catalogs()}
    pub = found["public_s3"]
    tables = {(t["schema"], t["name"]): t for t in pub["tables"]}
    assert ("climate", "noaa_tmax_2025") in tables
    assert tables[("climate", "noaa_tmax_2025")]["format"] == "parquet"
    assert ("climate", "noaa_stations") in tables
    assert tables[("climate", "noaa_stations")]["format"] == "csv"
    assert ("geo", "world_countries") in tables
    assert tables[("geo", "world_countries")]["format"] == "geojson"
    templates = {(t["schema"], t["name"]): t for t in pub["templates"]}
    assert ("climate", "noaa_daily") in templates
    assert set(templates[("climate", "noaa_daily")]["params"]) == {"year", "element"}


def test_sql_needs_spatial_handles_multibyte_utf8_prefix():
    from exuvia import outputs

    sql = "-- Warming anomaly (°C) — 1950–2026\nselect ST_Within(ST_Point(0, 0), geom) from world_countries"
    assert outputs.sql_needs_spatial(sql) is True
    assert outputs.sql_needs_spatial("-- °C comment mentioning ST_Point(0,0)\nselect 1 as x") is False


def test_climate_warming_example_project_structure():
    root = Path(__file__).resolve().parent.parent / "examples" / "climate_warming"
    assert (root / "exuvia.json").is_file()
    assert (root / "README.md").is_file()
    assert (root / "globe" / "index.html").is_file()
    with TestClient(create_app(root)) as client:
        proj = client.get("/api/project").json()
        nodes = {n["name"]: n for n in proj["nodes"]}
        expected = {
            "world_countries",
            "ghcn_monthly",
            "daily_tmax",
            "station_trends",
            "country_warming",
            "warming_stripes",
            "latitude_profile",
            "planet_grid",
            "planet_monthly",
            "planet_frames",
            "station_decades",
        }
        assert expected <= set(nodes)
        assert nodes["ghcn_monthly"]["partition_by"] == "decade"
        views = {v["name"]: v for v in proj["views"]}
        assert "warming_explorer" in views
        assert set(views["warming_explorer"]["reads"]) == {
            "country_warming",
            "station_trends",
            "warming_stripes",
            "latitude_profile",
        }
        assert views["living_planet"]["parse_error"] is None
        assert set(views["living_planet"]["reads"]) == {
            "planet_frames",
            "planet_monthly",
            "station_trends",
            "station_decades",
            "country_warming",
        }


def test_living_planet_skips_external_thumbnail_in_workbench_sandbox():
    """Issue #725: the workbench iframe CSP blocks external images (`img-src data: blob:`),
    so living_planet must not render the i.ytimg.com thumbnail when embedded."""
    root = Path(__file__).resolve().parent.parent / "examples" / "climate_warming"
    view_dir = root / "views" / "living_planet"
    app_src = (view_dir / "App.tsx").read_text(encoding="utf-8")
    css_src = (view_dir / "styles.css").read_text(encoding="utf-8")

    # Standalone app still loads the YouTube poster; embedded workbench iframe skips it.
    assert "const embedded = window.parent !== window;" in app_src
    assert "useState(!embedded)" in app_src
    assert any(
        line.strip().startswith("{poster && <img ") and "maxresdefault.jpg" in line
        for line in app_src.splitlines()
    )
    assert ".planet .film.film-link" in css_src

    # The updated view compiles cleanly through the server's view bundler.
    with TestClient(create_app(root)) as client:
        r = client.get("/api/views/living_planet/bundle")
        assert r.status_code == 200, r.text
        bundle = r.json()
        assert bundle.get("error") is None
        assert bundle.get("code")


