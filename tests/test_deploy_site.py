"""Tests for site deploy reliability and Cloudflare transition safety (#731, #732, #734)."""

from __future__ import annotations

import gzip
import http.server
import json
import re
import threading
from pathlib import Path

import duckdb
import pyarrow as pa
import pytest
import yaml

from exuvia import catalogs
from exuvia.project import Project
from exuvia.view_publish import _render_index_html
from scripts.publish_demo import LEFT_OUT, WITHHELD, _valid_asset_rel, carry_forward_assets, withhold

REPO = Path(__file__).resolve().parent.parent


def _start_http_server(handler_cls: type[http.server.BaseHTTPRequestHandler]):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    return srv, f"http://127.0.0.1:{port}"


# -- Issue #731: Cloudflare demo transition safety ----------------------------


def test_carry_forward_keeps_previous_demo_and_workbench_assets_through_switch(tmp_path: Path) -> None:
    """Previous live hashed demo & workbench assets are carried forward for one
    deploy without overwriting the new build, and age out on the deploy after."""
    routes: dict[str, tuple[int, str, bytes]] = {
        "/demos/climate-warming/": (
            200,
            "text/html; charset=utf-8",
            (
                '<!doctype html><meta property="og:image" '
                'content="https://exuvia.run/demos/climate-warming/assets/card.1111111111111111.png">'
                '<link rel="preload" href="./data/olddata1234567890.col.json">'
                '<script type="module" src="./assets/app.36cd094288d6.js"></script>'
            ).encode(),
        ),
        "/demos/climate-warming/manifest.json": (
            200,
            "application/json",
            json.dumps({"extra": "data/manifestonly1234.json"}).encode(),
        ),
        "/demos/climate-warming/assets/app.36cd094288d6.js": (
            200,
            "text/javascript; charset=utf-8",
            b'const img="./assets/day.OLDASSET.webp",f="./assets/shared.SAMEHASH.woff2";console.log(img,f);',
        ),
        "/demos/climate-warming/assets/day.OLDASSET.webp": (200, "image/webp", b"OLD-WEBP"),
        "/demos/climate-warming/assets/shared.SAMEHASH.woff2": (200, "font/woff2", b"LIVE-FONT"),
        "/demos/climate-warming/assets/card.1111111111111111.png": (200, "image/png", b"OLD-CARD"),
        "/demos/climate-warming/data/olddata1234567890.col.json": (200, "application/json", b'{"n":1}'),
        "/demos/climate-warming/data/manifestonly1234.json": (200, "application/json", b'{"ok":true}'),
        "/demos/climate-warming/workbench/": (
            200,
            "text/html; charset=utf-8",
            (
                '<link rel="stylesheet" href="./assets/index-OLDHASH.css">'
                '<script type="module" src="./assets/index-OLDHASH.js"></script>'
            ).encode(),
        ),
        "/demos/climate-warming/workbench/snapshot.json": (
            200,
            "application/json",
            json.dumps({"entries": {"/project": {"file": "data/oldsnap123456789.json"}}}).encode(),
        ),
        "/demos/climate-warming/workbench/assets/index-OLDHASH.js": (
            200,
            "text/javascript; charset=utf-8",
            b'import "./chunk-OLDCHUNK.js";',
        ),
        "/demos/climate-warming/workbench/assets/index-OLDHASH.css": (200, "text/css", b"body{}"),
        "/demos/climate-warming/workbench/assets/chunk-OLDCHUNK.js": (
            200,
            "text/javascript; charset=utf-8",
            b"export const x=1;",
        ),
        "/demos/climate-warming/workbench/data/oldsnap123456789.json": (200, "application/json", b'{"p":1}'),
    }

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            entry = routes.get(self.path)
            if not entry:
                self.send_response(404)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"not found")
                return
            status, ctype, body = entry
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            pass

    srv, base_url = _start_http_server(Handler)
    try:
        # Build N: new hashes for app JS, data, and workbench assets, plus one shared font.
        dist_n = tmp_path / "dist_n" / "demos"
        demo_n = dist_n / "climate-warming"
        (demo_n / "assets").mkdir(parents=True)
        (demo_n / "data").mkdir(parents=True)
        (demo_n / "workbench" / "assets").mkdir(parents=True)
        (demo_n / "workbench" / "data").mkdir(parents=True)

        (demo_n / "index.html").write_text(
            '<script type="module" src="./assets/app.3e7ced7bf0d5.js"></script>', encoding="utf-8"
        )
        (demo_n / "manifest.json").write_text('{"new":true}', encoding="utf-8")
        (demo_n / "assets" / "app.3e7ced7bf0d5.js").write_bytes(b"NEW-APP-JS")
        (demo_n / "assets" / "shared.SAMEHASH.woff2").write_bytes(b"LOCAL-FONT")
        (demo_n / "workbench" / "index.html").write_text(
            '<script type="module" src="./assets/index-NEWHASH.js"></script>', encoding="utf-8"
        )
        (demo_n / "workbench" / "snapshot.json").write_text('{"entries":{}}', encoding="utf-8")
        (demo_n / "workbench" / "assets" / "index-NEWHASH.js").write_bytes(b"NEW-WB-JS")

        carried = carry_forward_assets(dist_n, base_url, ["climate-warming"])
        assert carried["climate-warming"] == [
            "assets/app.36cd094288d6.js",
            "assets/card.1111111111111111.png",
            "assets/day.OLDASSET.webp",
            "data/manifestonly1234.json",
            "data/olddata1234567890.col.json",
            "workbench/assets/chunk-OLDCHUNK.js",
            "workbench/assets/index-OLDHASH.css",
            "workbench/assets/index-OLDHASH.js",
            "workbench/data/oldsnap123456789.json",
        ]
        # Existing build N files must never be overwritten.
        assert "app.3e7ced7bf0d5.js" in (demo_n / "index.html").read_text(encoding="utf-8")
        assert (demo_n / "assets" / "shared.SAMEHASH.woff2").read_bytes() == b"LOCAL-FONT"
        assert (demo_n / "assets" / "app.36cd094288d6.js").read_bytes().startswith(b'const img="./assets/day.OLDASSET')
        assert (demo_n / "assets" / "day.OLDASSET.webp").read_bytes() == b"OLD-WEBP"
        assert (demo_n / "workbench" / "assets" / "chunk-OLDCHUNK.js").read_bytes() == b"export const x=1;"

        # Deploy N+1: live now serves Build N's index.html (pointing only to app.3e7ced7bf0d5.js).
        # Build N-1's app.36cd094288d6.js must age out automatically.
        routes["/demos/climate-warming/"] = (
            200,
            "text/html; charset=utf-8",
            b'<script type="module" src="./assets/app.3e7ced7bf0d5.js"></script>',
        )
        routes["/demos/climate-warming/manifest.json"] = (200, "application/json", b"{}")
        routes["/demos/climate-warming/assets/app.3e7ced7bf0d5.js"] = (
            200,
            "text/javascript; charset=utf-8",
            b"NEW-APP-JS",
        )
        routes["/demos/climate-warming/workbench/"] = (
            200,
            "text/html; charset=utf-8",
            b'<script type="module" src="./assets/index-NEWHASH.js"></script>',
        )
        routes["/demos/climate-warming/workbench/snapshot.json"] = (200, "application/json", b'{"entries":{}}')
        routes["/demos/climate-warming/workbench/assets/index-NEWHASH.js"] = (
            200,
            "text/javascript; charset=utf-8",
            b"NEW-WB-JS",
        )

        dist_n1 = tmp_path / "dist_n1" / "demos"
        demo_n1 = dist_n1 / "climate-warming"
        (demo_n1 / "assets").mkdir(parents=True)
        (demo_n1 / "index.html").write_text(
            '<script type="module" src="./assets/app.thirdhash0000.js"></script>', encoding="utf-8"
        )
        (demo_n1 / "assets" / "app.thirdhash0000.js").write_bytes(b"THIRD-APP-JS")

        carried_n1 = carry_forward_assets(dist_n1, base_url, ["climate-warming"])
        assert carried_n1["climate-warming"] == ["assets/app.3e7ced7bf0d5.js"]
        assert not (demo_n1 / "assets" / "app.36cd094288d6.js").exists()
    finally:
        srv.shutdown()


def test_carry_forward_skips_missing_demos_html_error_pages_and_unsafe_paths(tmp_path: Path) -> None:
    """Missing live demos do not fail deploys, HTML 200 error pages are never
    saved as JS/data assets, and path traversal refs are rejected."""
    assert _valid_asset_rel("assets/app.abc123.js")
    assert _valid_asset_rel("data/0123456789abcdef.col.json")
    for bad in ("../secret.js", "assets/../evil.js", "assets/.hidden.js", "assets/noext", "other/file.js", "/assets/a.js"):
        assert not _valid_asset_rel(bad), bad

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/demos/soft404/":
                body = b'<script type="module" src="./assets/app.deadbeef1234.js"></script>'
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif self.path == "/demos/soft404/assets/app.deadbeef1234.js":
                body = b"<html><body>soft 404</body></html>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, *args: object) -> None:
            pass

    srv, base_url = _start_http_server(Handler)
    try:
        dist = tmp_path / "demos"
        (dist / "brand-new" / "assets").mkdir(parents=True)
        (dist / "soft404" / "assets").mkdir(parents=True)
        carried = carry_forward_assets(dist, base_url, ["brand-new", "soft404"])
        assert carried == {"brand-new": [], "soft404": []}
        assert not (dist / "soft404" / "assets" / "app.deadbeef1234.js").exists()
    finally:
        srv.shutdown()


def test_published_view_index_html_has_script_retry_and_clean_asset_refs() -> None:
    manifest = {
        "defaultKey": "default",
        "paramSets": {"default": {"tables": {"t": {"path": "data/abcdef0123456789.col.json"}}, "json": {}, "queries": {}}},
    }
    html = _render_index_html(
        about="<title>Demo</title>",
        js_file="assets/app.3e7ced7bf0d5.js",
        view_css="",
        manifest=manifest,
    )
    assert '<script type="module" src="./assets/app.3e7ced7bf0d5.js" onerror="' in html
    refs = sorted(set(re.findall(r"(?:assets|data)/[A-Za-z0-9._-]+", html)))
    assert refs == ["assets/app.3e7ced7bf0d5.js", "data/abcdef0123456789.col.json"]


# -- Issue #732: Transient HTTP 202 during declarative catalog view attach ----


def test_is_transient_http_error_classification() -> None:
    for msg in (
        "HTTP Error: HTTP GET error on 'https://d37ci6vzurychx.cloudfront.net/misc/taxi_zone_lookup.csv' (HTTP 202 Accepted)",
        "HTTP Error: Unable to connect (HTTP 429 Too Many Requests)",
        "HTTP Error: HTTP GET error on 'https://example.com/a.parquet' (HTTP 503 Service Unavailable)",
        "IO Error: Connection reset by peer",
        "IO Error: Request timed out",
    ):
        assert catalogs._is_transient_http_error(RuntimeError(msg)), msg

    for msg in (
        "HTTP Error: HTTP GET error on 'https://example.com/missing.csv' (HTTP 404 Not Found)",
        "HTTP Error: HTTP GET error on 'https://example.com/private.parquet' (HTTP 403 Forbidden)",
        "HTTP Error: HTTP GET error on 'https://example.com/private.parquet' (HTTP 401 Unauthorized)",
        "Binder Error: Referenced column does not exist",
    ):
        assert not catalogs._is_transient_http_error(RuntimeError(msg)), msg


def test_declarative_catalog_retries_transient_http_202_on_view_bind(monkeypatch: pytest.MonkeyPatch) -> None:
    """CloudFront/WAF HTTP 202 Accepted during CREATE VIEW retries quickly
    instead of failing attach and burning minutes of outer node retries (#732)."""
    hits = 0
    body = b"LocationID,Borough,Zone,service_zone\n1,EWR,Newark Airport,EWR\n2,Queens,Jamaica Bay,Boro Zone\n"

    class Handler(http.server.BaseHTTPRequestHandler):
        def _serve(self, send_body: bool) -> None:
            nonlocal hits
            hits += 1
            # Fail the first 4 HTTP requests (covers DuckDB's HEAD + GET on attempt 1)
            # with HTTP 202 Accepted, then succeed on the next attach retry.
            if hits <= 4:
                self.send_response(202)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/csv")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if send_body:
                self.wfile.write(body)

        def do_HEAD(self) -> None:
            self._serve(False)

        def do_GET(self) -> None:
            self._serve(True)

        def log_message(self, *args: object) -> None:
            pass

    monkeypatch.setattr(catalogs, "_VIEW_RETRY_DELAYS", (0.0, 0.0, 0.0))
    srv, base_url = _start_http_server(Handler)
    try:
        manifest = catalogs.validate_catalog({
            "id": "flaky_open",
            "name": "Flaky Open",
            "kind": "declarative",
            "tables": [
                {
                    "schema": "nyc_taxi",
                    "name": "zones",
                    "uri": f"{base_url}/misc/taxi_zone_lookup.csv",
                    "format": "csv",
                }
            ],
        })
        con = duckdb.connect()
        try:
            catalogs.DeclarativeCatalogConnector(manifest).attach(
                con, "open", sql="select * from open.nyc_taxi.zones"
            )
            rows = con.execute("select LocationID, Borough from open.nyc_taxi.zones order by 1").fetchall()
            assert rows == [(1, "EWR"), (2, "Queens")]
            backoff = con.execute("select current_setting('http_retry_backoff')").fetchone()[0]
            assert float(backoff) == 2.0
        finally:
            con.close()
        assert hits > 4
    finally:
        srv.shutdown()


def test_declarative_catalog_does_not_retry_permanent_http_404(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    class Handler(http.server.BaseHTTPRequestHandler):
        def _not_found(self) -> None:
            nonlocal calls
            calls += 1
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_HEAD(self) -> None:
            self._not_found()

        def do_GET(self) -> None:
            self._not_found()

        def log_message(self, *args: object) -> None:
            pass

    slept: list[float] = []
    monkeypatch.setattr(catalogs, "_VIEW_RETRY_DELAYS", (1.0, 2.0, 4.0))
    monkeypatch.setattr(catalogs.time, "sleep", slept.append)
    srv, base_url = _start_http_server(Handler)
    try:
        manifest = catalogs.validate_catalog({
            "id": "missing_open",
            "name": "Missing Open",
            "kind": "declarative",
            "tables": [{"schema": "nyc_taxi", "name": "zones", "uri": f"{base_url}/missing.csv", "format": "csv"}],
        })
        con = duckdb.connect()
        try:
            with pytest.raises(duckdb.Error):
                catalogs.DeclarativeCatalogConnector(manifest).attach(
                    con, "open", sql="select * from open.nyc_taxi.zones"
                )
        finally:
            con.close()
        assert slept == []
    finally:
        srv.shutdown()


# -- Issue #734: nyc_taxi materialization + deploy-site workflow guards -------


def test_nyc_taxi_yellow_trips_materialized_and_retry_delays_bounded() -> None:
    """yellow_trips is materialized once (not a live view scanned in parallel by
    3 downstream nodes), and NYC TLC nodes use bounded retry delays (#732, #734)."""
    graph = Project(REPO / "examples" / "nyc_taxi").load()
    yellow = graph.nodes["yellow_trips"]
    assert yellow.store != "view"
    for name in ("yellow_trips", "taxi_zones", "gps_rides", "latest_rides", "ride_counts"):
        node = graph.nodes[name]
        assert node.retries >= 1, name
        assert node.retry_delay <= 15, (name, node.retry_delay)


def test_deploy_site_workflow_serialization_cache_and_carry_forward() -> None:
    workflow_path = REPO / ".github" / "workflows" / "deploy-site.yml"
    data = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))

    # Serialized across refs without cancelling an in-progress main deploy (#734).
    assert data["concurrency"] == {"group": "exuvia-site", "cancel-in-progress": False}

    steps = data["jobs"]["deploy"]["steps"]
    names = [s.get("name") for s in steps]
    assert "Compute demo cache key" in names
    assert "Cache demo pipeline outputs" in names
    assert "Save refreshed demo pipeline outputs" in names
    assert "Carry forward previous live demo assets" in names
    assert "Deploy to production" in names

    # Carry-forward must run after demos are built and strictly before wrangler deploy (#731).
    assert names.index("Build live static view demos") < names.index("Carry forward previous live demo assets")
    assert names.index("Carry forward previous live demo assets") < names.index("Deploy to production")

    # Push runs on main read/write this week's demo cache; preview branches restore read-only;
    # schedule/dispatch bypass restore to refresh live data.
    cache_step = next(s for s in steps if s.get("name") == "Cache demo pipeline outputs")
    preview_step = next(s for s in steps if s.get("name") == "Restore demo pipeline outputs (preview)")
    refresh_step = next(s for s in steps if s.get("name") == "Save refreshed demo pipeline outputs")
    assert "refs/heads/main" in cache_step["if"]
    assert "schedule" in cache_step["if"] and "workflow_dispatch" in cache_step["if"]
    assert "restore-keys" in cache_step["with"]
    assert preview_step["uses"].startswith("actions/cache/restore@")
    assert "refs/heads/main" in preview_step["if"]
    assert "schedule" in refresh_step["if"] and "workflow_dispatch" in refresh_step["if"]
    assert "restore-keys" not in refresh_step["with"]
    assert "github.run_id" in refresh_step["with"]["key"]


def test_kalshis_prices_are_left_out_of_the_published_workbench(tmp_path: Path) -> None:
    nodes = WITHHELD["inflation-forecast"]
    assert set(nodes) <= set(Project(REPO / "examples" / "inflation_forecast").load().nodes)
    (tmp_path / "data").mkdir()
    keys = [f"/nodes/{n}{what}" for n in (*nodes, "kalshi_number") for what in ("", "/data", "/stats", "/runs")]
    entries = {key: {"file": f"data/{i}.json"} for i, key in enumerate(keys)}
    entries["/nodes/kalshi_number/stats"] = entries[f"/nodes/{nodes[0]}/stats"]  # The same content is one file.
    for entry in entries.values():
        (tmp_path / entry["file"]).write_text("{}", encoding="utf-8")
    (tmp_path / "snapshot.json").write_text(json.dumps({"runs": {}, "entries": entries}), encoding="utf-8")

    withhold(tmp_path, nodes)

    left = json.loads((tmp_path / "snapshot.json").read_text(encoding="utf-8"))["entries"]
    assert set(entries) - set(left) == {f"/nodes/{n}/stats" for n in nodes}
    assert {e["file"] for e in left.values()} == {f"data/{p.name}" for p in (tmp_path / "data").iterdir()}
    for node in nodes:
        stream = gzip.decompress((tmp_path / left[f"/nodes/{node}/data"]["file"]).read_bytes())
        assert pa.ipc.open_stream(stream).read_all().to_pylist() == [{"left_out": LEFT_OUT}]
    with pytest.raises(ValueError, match="kalshi_absent"):
        withhold(tmp_path, ("kalshi_absent",))
