"""Tests for data catalog plugins (catalogs.py), connectors, HTTP routes, and agent tools."""

from __future__ import annotations

import http.server
import json
import os
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient

from exuvia import attach, catalogs, integrations
from exuvia.connectors import bigquery as bq_conn
from exuvia.connectors import iceberg_rest as iceberg_conn
from exuvia.server import create_app


def _serve_dir(directory: Path) -> tuple[http.server.ThreadingHTTPServer, str]:
    class QuietHandler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, directory=str(directory), **kwargs)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    return srv, f"http://127.0.0.1:{port}"


def test_bundled_catalogs_and_bigquery_oauth_plugin() -> None:
    found = {c["id"]: c for c in catalogs.discover_catalogs()}
    assert {"public_s3", "huggingface", "bigquery_public", "iceberg_rest"} <= set(found)

    pub = found["public_s3"]
    assert pub["kind"] == "declarative"
    assert pub["auth"] == "none"
    assert pub["source"] == "bundled"
    assert any(t["name"] == "netflix_top_10" for t in pub["tables"])
    assert any(tm["name"] == "yellow" for tm in pub["templates"])

    bq = found["bigquery_public"]
    assert bq["kind"] == "connector"
    assert bq["connector"] == "bigquery"
    assert bq["connector_options"] == {"project": "bigquery-public-data"}
    assert bq["integration_id"] == "bigquery"

    # Bundled Google BigQuery OAuth integration plugin is discoverable too.
    oauth_plugins = {p["id"]: p for p in integrations.discover_plugins()}
    assert "bigquery" in oauth_plugins
    assert oauth_plugins["bigquery"]["env_var"] == "BIGQUERY_ACCESS_TOKEN"
    assert "bigquery.readonly" in oauth_plugins["bigquery"]["config"]["scopes"]


def test_validate_catalog_rejects_unsafe_manifests() -> None:
    # Disallow local file:// URIs in declarative manifests
    with pytest.raises(ValueError, match="scheme"):
        catalogs.validate_catalog(
            {
                "id": "bad_scheme",
                "name": "Bad",
                "kind": "declarative",
                "tables": [{"name": "t", "uri": "file:///etc/passwd"}],
            }
        )

    # Disallow SQL injection in identifiers
    with pytest.raises(ValueError, match="identifier"):
        catalogs.validate_catalog(
            {
                "id": "bad_ident",
                "name": "Bad",
                "kind": "declarative",
                "tables": [{"name": "t; drop table x", "uri": "https://example.com/a.parquet"}],
            }
        )

    # Disallow undeclared template parameters
    with pytest.raises(ValueError, match="undeclared"):
        catalogs.validate_catalog(
            {
                "id": "bad_tmpl",
                "name": "Bad",
                "kind": "declarative",
                "templates": [
                    {
                        "name": "m",
                        "uri_template": "https://example.com/{month}.parquet",
                        "params": {"year": "2024"},
                    }
                ],
            }
        )

    # Disallow installing connector-kind manifests into a project
    with pytest.raises(ValueError, match="Only declarative"):
        catalogs.install_project_catalog(
            Path("/tmp"),
            {
                "id": "custom_conn",
                "name": "Custom",
                "kind": "connector",
                "connector": "bigquery",
            },
        )


def test_discovery_precedence_and_entry_points(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Package entry point
    class FakeEP:
        name = "pkg_cat"
        dist = type("D", (), {"name": "demo-catalogs"})()

        @staticmethod
        def load() -> dict[str, Any]:
            return {
                "id": "pkg_cat",
                "name": "Package Catalog",
                "kind": "declarative",
                "tables": [{"name": "items", "uri": "https://example.com/items.parquet"}],
            }

    monkeypatch.setattr(
        catalogs.importlib.metadata,
        "entry_points",
        lambda *, group="": [FakeEP()] if group == catalogs.CATALOG_ENTRY_POINT_GROUP else [],
    )

    # Host EXUVIA_CATALOGS overrides bundled `public_s3`
    host_override = [
        {
            "id": "public_s3",
            "name": "Public S3 (Host Mirror)",
            "kind": "declarative",
            "tables": [{"name": "mirror_t", "uri": "https://mirror.example.com/t.parquet"}],
        }
    ]
    monkeypatch.setenv(catalogs.CATALOGS_ENV, json.dumps(host_override))

    # Project-local catalog overrides host
    catalogs.install_project_catalog(
        tmp_path,
        {
            "id": "proj_s3",
            "name": "Project S3",
            "kind": "declarative",
            "tables": [{"name": "orders", "uri": "s3://example-bucket/orders.parquet"}],
        },
    )

    found = {c["id"]: c for c in catalogs.discover_catalogs(tmp_path)}
    assert found["pkg_cat"]["source"] == "package:demo-catalogs"
    assert found["public_s3"]["name"] == "Public S3 (Host Mirror)"
    assert found["public_s3"]["source"] == "host"
    assert found["proj_s3"]["source"] == "project"


def test_declarative_catalog_lazy_views_and_templates(tmp_path: Path) -> None:
    """Attaching a declarative catalog binds only referenced tables so broken/unreferenced
    remote URLs incur zero network calls, while parameterized templates work lazily."""
    data_dir = tmp_path / "http_data"
    data_dir.mkdir()
    pq.write_table(pa.table({"k": ["a", "b"], "v": [10, 20]}), data_dir / "sales_2024.parquet")
    pq.write_table(pa.table({"k": ["c"], "v": [99]}), data_dir / "sales_2025.parquet")

    srv, base_url = _serve_dir(data_dir)
    try:
        manifest = catalogs.validate_catalog(
            {
                "id": "local_open",
                "name": "Local Open",
                "kind": "declarative",
                "tables": [
                    {
                        "schema": "retail",
                        "name": "sales_2024",
                        "uri": f"{base_url}/sales_2024.parquet",
                        "format": "parquet",
                        "description": "2024 sales",
                    },
                    {
                        "schema": "retail",
                        "name": "unreachable_table",
                        "uri": "https://nonexistent.invalid/never-fetched.parquet",
                        "format": "parquet",
                        "description": "Should never be touched unless queried",
                    },
                ],
                "templates": [
                    {
                        "schema": "retail",
                        "name": "sales_year",
                        "uri_template": f"{base_url}/sales_{{year}}.parquet",
                        "params": {"year": "2024"},
                        "format": "parquet",
                    }
                ],
            }
        )
        conn = catalogs.DeclarativeCatalogConnector(manifest)

        # 1. Querying only sales_2024 never touches unreachable_table.
        con = duckdb.connect()
        try:
            sql = "SELECT k, v FROM demo.retail.sales_2024 ORDER BY k"
            conn.attach(con, "demo", sql=sql)
            assert con.execute(sql).fetchall() == [("a", 10), ("b", 20)]
            # Metadata table lists both tables + template without network calls.
            meta = con.execute("SELECT schema, name, kind FROM demo._tables ORDER BY kind, name").fetchall()
            assert ("retail", "sales_2024", "table") in meta
            assert ("retail", "unreachable_table", "table") in meta
            assert any(kind == "template" and name.startswith("sales_year(") for _, name, kind in meta)
            # Parameterized macro works lazily with overridden argument.
            assert con.execute("SELECT k, v FROM demo.retail.sales_year('2025')").fetchall() == [("c", 99)]
        finally:
            con.close()
    finally:
        srv.shutdown()


@pytest.mark.parametrize(
    "sql, reads",
    [
        # #682: only a word in a comment, a string or the name of something else.
        ("-- One month, by neighborhood zones.\nselect * from open.nyc_taxi.yellow_2024_01", False),
        ("select /* open.nyc_taxi.zones */ 'open.nyc_taxi.zones' as s from open.nyc_taxi.yellow", False),
        ("select t.zones, zones as n from open.nyc_taxi.yellow(m := 1) t", False),
        ("with zones as (select 1 as x) select zones.x from zones", False),
        ("select * from open.nyc_taxi.zones_2024", False),
        ("select * from other.sales.zones", False),
        # Read, however it is written.
        ("select 'é' as x from open.nyc_taxi.zones", True),
        ("from OPEN.Nyc_Taxi.ZONES -- the lot", True),
        ('select * from "open" . "nyc_taxi" /* here */ . "zones" z', True),
        ("select * from open.zones", True),
        ("select * from open.nyc_taxi.yellow y join open.nyc_taxi.zones z using (id)", True),
        ("select (select max(id) from open.nyc_taxi.zones)", True),
        # The name is not written out after the catalog's: a mention is enough.
        ("select * from query_table('open.nyc_taxi.zones')", True),
        ("select * from query('from open.nyc_taxi.zones')", True),
        ("use open.nyc_taxi; from zones", True),
        ("set search_path = 'open.nyc_taxi'; from zones", True),
        ("select * from query_table('open.nyc_taxi.yellow')", False),
    ],
)
def test_a_catalog_table_is_only_touched_where_the_sql_reads_it(sql: str, reads: bool) -> None:
    assert catalogs._sql_references_table(sql, "open", "nyc_taxi", "zones") is reads


def test_a_table_named_in_a_comment_is_not_fetched(tmp_path: Path) -> None:
    pq.write_table(pa.table({"x": [1, 2]}), tmp_path / "yellow.parquet")
    srv, base = _serve_dir(tmp_path)
    try:
        manifest = catalogs.validate_catalog({
            "id": "taxi", "name": "Taxi", "kind": "declarative",
            "tables": [
                {"schema": "nyc", "name": "yellow", "uri": f"{base}/yellow.parquet", "format": "parquet"},
                {"schema": "nyc", "name": "zones", "uri": f"{base}/missing.csv", "format": "csv"},
            ],
        })
        con = duckdb.connect()
        sql = "-- by neighborhood zones\nselect sum(x) as zones from open.nyc.yellow"
        catalogs.DeclarativeCatalogConnector(manifest).attach(con, "open", sql=sql)
        assert con.execute(sql).fetchall() == [(3,)]
        with pytest.raises(duckdb.Error):
            catalogs.DeclarativeCatalogConnector(manifest).attach(con, "b", sql="from b.nyc.zones")
    finally:
        srv.shutdown()


GCAT = "#JCAT\tSatcat\tName\tMass\n# Updated 2026 Dec 21\nS1\t00001\t8K71 \"A\t7790\nS2\t00002\t-\t84\n"


def _csv_catalog(uri: str, options: dict[str, Any], **table: Any) -> dict[str, Any]:
    return {
        "id": "gcat",
        "name": "GCAT",
        "kind": "declarative",
        "tables": [{"name": "satcat", "uri": uri, "format": "csv", "options": options, **table}],
    }


def _read_csv_table(url: str, options: dict[str, Any]) -> tuple[list[tuple[str, str]], list[tuple[Any, ...]]]:
    con = duckdb.connect()
    try:
        manifest = catalogs.validate_catalog(_csv_catalog(url, options))
        catalogs.DeclarativeCatalogConnector(manifest).attach(con, "gcat", sql="select * from gcat.satcat")
        cur = con.execute("select * from gcat.satcat")
        return [(c[0], str(c[1])) for c in cur.description], cur.fetchall()
    finally:
        con.close()


def test_a_csv_whose_header_is_a_comment_gets_its_columns_from_the_manifest(tmp_path: Path) -> None:
    (tmp_path / "satcat.tsv").write_text(GCAT, encoding="utf-8")
    srv, base = _serve_dir(tmp_path)
    url = f"{base}/satcat.tsv"
    layout = {"delim": "\t", "quote": "", "header": False, "names": ["JCAT", "Satcat", "Name", "Mass"]}
    try:
        columns, rows = _read_csv_table(
            url, {**layout, "skip": 2, "nullstr": ["-", "NA"], "types": {"Satcat": "varchar", "Mass": "decimal(10, 2)"}}
        )
        assert columns == [("JCAT", "VARCHAR"), ("Satcat", "VARCHAR"), ("Name", "VARCHAR"), ("Mass", "DECIMAL(10,2)")]
        assert [(r[1], r[2], str(r[3])) for r in rows] == [("00001", '8K71 "A', "7790.00"), ("00002", None, "84.00")]

        columns, rows = _read_csv_table(url, {**layout, "comment": "#", "all_varchar": True})
        assert {t for _, t in columns} == {"VARCHAR"}
        assert rows == [("S1", "00001", '8K71 "A', "7790"), ("S2", "00002", "-", "84")]
        assert _read_csv_table(url, {**layout, "comment": "#", "nullstr": "-"})[1][1][2] is None

        # A template's own parameter may have the name of an option.
        manifest = catalogs.validate_catalog({
            "id": "gcat", "name": "GCAT", "kind": "declarative",
            "templates": [{
                "name": "cat", "uri_template": f"{base}/{{names}}.tsv", "params": {"names": "satcat", "skip": "9"},
                "format": "csv", "options": {**layout, "skip": 2},
            }],
        })
        con = duckdb.connect()
        catalogs.DeclarativeCatalogConnector(manifest).attach(con, "gcat")
        assert con.execute("select JCAT from gcat.cat('satcat')").fetchall() == [("S1",), ("S2",)]
    finally:
        srv.shutdown()


HOSTILE = "x'); create table pwned as select 1; --"


def test_hostile_reader_options_stay_inside_their_literals(tmp_path: Path) -> None:
    (tmp_path / "t.csv").write_text(f"a,b\n1,{HOSTILE}\n", encoding="utf-8")
    srv, base = _serve_dir(tmp_path)
    try:
        for options in (
            {"names": [HOSTILE, "b']) --"], "header": True},
            {"names": [HOSTILE, 'b"}'], "header": True, "types": {HOSTILE: "BIGINT", 'b"}': "VARCHAR"}},
            {"nullstr": HOSTILE},
            {"nullstr": ["'", HOSTILE]},
            {"quote": "'"},
            {"comment": "'", "quote": ""},
            {"delim": "')--"},
            {"compression": HOSTILE},
        ):
            manifest = catalogs.validate_catalog(_csv_catalog(f"{base}/t.csv", options))
            con = duckdb.connect()
            try:
                catalogs.DeclarativeCatalogConnector(manifest).attach(con, "c", sql="select * from c.satcat")
                cur = con.execute("select * from c.satcat")
                if "names" in options:
                    assert [c[0] for c in cur.description] == options["names"]
                if "nullstr" in options:
                    assert cur.fetchall() == [(1, None)]
            except duckdb.Error as e:
                # Refused by the CSV reader for what it says, not a syntax error in our SQL.
                assert "compression" in options and "Parser Error" not in str(e), (options, e)
            assert con.execute("select count(*) from duckdb_tables() where table_name = 'pwned'").fetchone() == (0,)
            con.close()
    finally:
        srv.shutdown()


@pytest.mark.parametrize(
    "options, message",
    [
        ({"types": {"a": "BIGINT'); drop table x; --"}}, "not a type column 'a' can have"),
        ({"types": {"a": "DECIMAL(40,2)"}}, "not a type"),
        ({"types": {"a": "DECIMAL(4,5)"}}, "not a type"),
        ({"types": {"a": 5}}, "not a type"),
        ({"types": {}}, "1 to 1000"),
        ({"types": ["VARCHAR"]}, "JSON object"),
        ({"types": {"a": "INT", "A": "INT"}}, "twice"),
        ({"names": "a"}, "list of"),
        ({"names": []}, "list of"),
        ({"names": ["a"] * 1001}, "1 to 1000"),
        ({"names": ["a", "A"]}, "twice"),
        ({"names": ["a", " "]}, "column name is"),
        ({"names": ["a\nb"]}, "column name is"),
        ({"names": ["a", 1]}, "column name is"),
        ({"names": ["a" * 129]}, "column name is"),
        ({"skip": True}, "number of lines"),
        ({"skip": -1}, "number of lines"),
        ({"skip": "2"}, "number of lines"),
        ({"comment": "##"}, "one ASCII character"),
        ({"comment": "é"}, "one ASCII character"),
        ({"quote": "\n"}, "one ASCII character"),
        ({"quote": False}, "one ASCII character"),
        ({"all_varchar": "true"}, "true or false"),
        ({"nullstr": []}, "1 to 20"),
        ({"nullstr": ["a", 1]}, "at most 64 characters"),
        ({"nullstr": 0}, "at most 64 characters"),
        ({"delim": "a\0"}, "at most 64 characters"),
        ({"escape": "x"}, "unsupported reader option 'escape'"),
    ],
)
def test_a_bad_reader_option_is_refused_by_name(options: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message) as e:
        catalogs.validate_catalog(_csv_catalog("https://example.com/a.csv", options))
    assert str(e.value).startswith("Table main.satcat: ") and next(iter(options)) in str(e.value)


@pytest.mark.parametrize("option", sorted(catalogs._CSV_READER_OPTIONS))
def test_csv_options_are_refused_on_other_formats(option: str) -> None:
    with pytest.raises(ValueError, match=f"'{option}' is for csv files, and this one's format is parquet"):
        catalogs.validate_catalog(_csv_catalog("https://example.com/a", {option: "x"}, format="parquet"))


def _manifest_file(root: Path, name: str, content: Any) -> None:
    (root / "catalogs").mkdir(exist_ok=True)
    text = content if isinstance(content, str) else json.dumps(content)
    (root / "catalogs" / name).write_text(text, encoding="utf-8")


BAD_OPTION = _csv_catalog("https://example.com/a.csv", {"escape": "x"})


def test_an_invalid_project_catalog_says_so_when_a_node_attaches_it(tmp_path: Path) -> None:
    # #669: the run blamed a missing connector module.
    good = _csv_catalog("https://example.com/a.csv", {})
    _manifest_file(tmp_path, "soccer.json", {**BAD_OPTION, "id": "soccer"})
    _manifest_file(tmp_path, "torn.json", '{"id": "torn",')
    _manifest_file(tmp_path, "deep.json", "[" * 200_000)
    _manifest_file(tmp_path, "listed.json", "[]")
    _manifest_file(tmp_path, "file_name.json", {**BAD_OPTION, "id": "other_id"})
    _manifest_file(tmp_path, "bad_id.json", {**good, "id": "Not An Id"})
    _manifest_file(tmp_path, "public_s3.json", {**BAD_OPTION, "id": "public_s3"})
    _manifest_file(tmp_path, "zz_good.json", {**good, "id": "good"})

    for source, file, why in (
        ("soccer", "soccer.json", "unsupported reader option 'escape'"),
        ("torn", "torn.json", "not JSON"),
        ("deep", "deep.json", "not JSON"),
        ("listed", "listed.json", "must be a JSON object"),
        ("other_id", "file_name.json", "unsupported reader option 'escape'"),
        ("bad_id", "bad_id.json", "Catalog ID must be"),
        # It never gives way to the bundled catalog it meant to replace.
        ("public_s3", "public_s3.json", "unsupported reader option 'escape'"),
    ):
        with pytest.raises(attach.AttachError) as e:
            attach.load(source, project_root=tmp_path)
        assert f"catalogs/{file} is not a valid data catalog" in str(e.value) and why in str(e.value)

    # The others are still there, and an id nobody defines says that.
    found = {c["id"]: c["source"] for c in catalogs.discover_catalogs(tmp_path)}
    assert found["good"] == "project" and "huggingface" in found
    assert isinstance(attach.load("good", project_root=tmp_path), catalogs.DeclarativeCatalogConnector)
    for unknown in ("nobody", "file_name"):
        with pytest.raises(attach.AttachError, match=f"no data catalog or connector named '{unknown}'"):
            attach.load(unknown, project_root=tmp_path)

    # A valid manifest of the same id in the project is the one used.
    _manifest_file(tmp_path, "soccer_fixed.json", {**good, "id": "soccer"})
    assert isinstance(attach.load("soccer", project_root=tmp_path), catalogs.DeclarativeCatalogConnector)


def test_an_invalid_project_catalog_in_a_run_and_over_the_api(tmp_path: Path) -> None:
    _manifest_file(tmp_path, "gcat.json", BAD_OPTION)
    _manifest_file(tmp_path, "public_s3.json", {**BAD_OPTION, "id": "public_s3"})
    (tmp_path / "nodes").mkdir()
    (tmp_path / "nodes" / "sats.sql").write_text("-- attach: g = gcat\nselect * from g.satcat\n", encoding="utf-8")
    why = "catalogs/gcat.json is not a valid data catalog. Table main.satcat: unsupported reader option 'escape'"
    with TestClient(create_app(tmp_path)) as client:
        run = client.post("/api/nodes/sats/run", json={"wait": 60}).json()
        assert not run["ok"] and why in json.dumps(run), run

        listed = client.get("/api/catalogs").json()
        assert [(i["file"], i["id"]) for i in listed["invalid"]] == [
            ("catalogs/gcat.json", "gcat"), ("catalogs/public_s3.json", "public_s3"),
        ]
        assert any(c["id"] == "huggingface" for c in listed["catalogs"])
        for path in ("/api/catalogs/gcat", "/api/catalogs/gcat/browse"):
            r = client.get(path)
            assert r.status_code == 400 and why in r.json()["detail"], r.text
        assert client.get("/api/catalogs/public_s3").status_code == 400
        assert client.get("/api/catalogs/nobody").status_code == 404
        tool = client.post("/api/tools/list_catalogs", json={}).json()
        assert "catalogs/gcat.json" in json.dumps(tool)

        # Installing a valid one, or removing the broken one, mends it.
        fixed = _csv_catalog("https://example.com/a.csv", {"comment": "#"})
        r = client.post("/api/catalogs/install", json={"manifest": fixed})
        assert r.status_code == 200 and [i["id"] for i in r.json()["invalid"]] == ["public_s3"]
        assert client.get("/api/catalogs/gcat").json()["source"] == "project"
        r = client.delete("/api/catalogs/public_s3")
        assert r.status_code == 200 and r.json()["invalid"] == []
        assert client.get("/api/catalogs/public_s3").json()["source"] == "bundled"
        assert client.get("/api/catalogs").json()["invalid"] == []


@pytest.mark.parametrize("auth, signed", [("none", False), ("env", True)])
def test_a_public_catalog_ignores_ambient_aws_credentials(
    tmp_path: Path, auth: str, signed: bool
) -> None:
    # A public bucket answers 403 to a key it does not know (#657).
    (tmp_path / "open").mkdir()
    pq.write_table(pa.table({"x": [1, 2, 3]}), tmp_path / "open" / "t.parquet")
    seen: list[str | None] = []

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, directory=str(tmp_path), **kwargs)

        def send_head(self) -> Any:
            seen.append(self.headers.get("Authorization"))
            return super().send_head()

        def log_message(self, format: str, *args: Any) -> None:
            pass

    # In a process of its own: on Windows, httpfs sees the environment as it was
    # when the process first loaded it, maybe in an earlier test (#670).
    read = textwrap.dedent("""
        import json, sys
        import duckdb
        from exuvia import catalogs

        manifest = catalogs.validate_catalog(json.loads(sys.argv[1]))
        con = duckdb.connect()
        # Else a query that takes 2 s, as on a busy machine, draws a progress bar on stdout.
        con.execute("set enable_progress_bar = false")
        catalogs.DeclarativeCatalogConnector(manifest).attach(con, "pub", sql="select * from pub.t")
        print(con.execute("select sum(x) from pub.t").fetchall())
    """)
    env = {
        **os.environ,
        "AWS_ACCESS_KEY_ID": "AKIAEXAMPLE",
        "AWS_SECRET_ACCESS_KEY": "wrong",
        "AWS_SESSION_TOKEN": "stale",
    }
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        manifest = json.dumps({
            "schema_version": 1, "id": "pub", "name": "Pub", "kind": "declarative", "auth": auth,
            "secrets": [{
                "type": "s3", "region": "us-east-1", "scope": "s3://open", "url_style": "path",
                "use_ssl": False, "endpoint": f"127.0.0.1:{srv.server_address[1]}",
            }],
            "tables": [{"schema": "main", "name": "t", "uri": "s3://open/t.parquet", "format": "parquet"}],
        })
        ran = subprocess.run(
            [sys.executable, "-c", read, manifest], env=env, capture_output=True, text=True, timeout=120
        )
        assert ran.returncode == 0, ran.stderr
        assert ran.stdout.strip() == "[(6,)]"
    finally:
        srv.shutdown()
        srv.server_close()
    assert seen and all(bool(a) is signed for a in seen)


@pytest.mark.parametrize("kind", ["s3", "gcs", "r2"])
def test_an_anonymous_secret_of_each_bucket_type_is_accepted(kind: str) -> None:
    con = duckdb.connect()
    catalogs.ensure_extension(con, "httpfs")
    catalogs.DeclarativeCatalogConnector._apply_secret(con, "pub", 0, {"type": kind}, anonymous=True)
    assert con.execute("select count(*) from duckdb_secrets()").fetchall() == [(1,)]


def test_bigquery_connector_settings_and_cost_guardrail(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BIGQUERY_BILLING_PROJECT", raising=False)
    monkeypatch.delenv("BIGQUERY_PROJECT", raising=False)
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)
    monkeypatch.delenv("BIGQUERY_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("BIGQUERY_SERVICE_ACCOUNT_JSON", raising=False)

    # Missing billing project raises clear AttachError
    with pytest.raises(attach.AttachError, match="BIGQUERY_BILLING_PROJECT"):
        bq_conn._resolve_settings({})

    # Catalog options default target project to bigquery-public-data while billing goes to user's project
    monkeypatch.setenv("BIGQUERY_BILLING_PROJECT", "my-gcp-billing")
    monkeypatch.setenv("BIGQUERY_ACCESS_TOKEN", "ya29.test-token")
    settings = bq_conn._resolve_settings({"project": "bigquery-public-data"})
    assert settings["project"] == "bigquery-public-data"
    assert settings["billing_project"] == "my-gcp-billing"

    # Dry-run cost guardrail blocks queries exceeding max_bytes_billed before execution
    monkeypatch.setattr(
        bq_conn,
        "dry_run",
        lambda sql, **kw: {"billing_project": "my-gcp-billing", "estimated_bytes": 5_000_000_000, "details": {}},
    )
    with pytest.raises(bq_conn.BigQueryCostError, match="max_bytes_billed"):
        bq_conn.query("SELECT * FROM huge_table", max_bytes_billed=1024 * 1024)

    # Verify attach.load("bigquery_public") wraps bigquery connector with public project option
    executed: list[str] = []

    class FakeCon:
        def execute(self, sql: str, params: Any = None) -> Any:
            executed.append(sql)
            return self

    monkeypatch.setattr(bq_conn, "ensure_extension", lambda con, name, repo="": executed.append(f"EXT:{name}:{repo}"))
    loaded = attach.load("bigquery_public")
    loaded.attach(FakeCon(), "bq")
    assert "EXT:bigquery:community" in executed
    assert any("bq_experimental_use_info_schema = false" in s for s in executed)
    assert any("TYPE bigquery, ACCESS_TOKEN $token" in s for s in executed)
    assert any("project=bigquery-public-data billing_project=my-gcp-billing" in s for s in executed)


def test_iceberg_rest_connector_validation_and_attach(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ICEBERG_ENDPOINT", raising=False)
    monkeypatch.delenv("ICEBERG_WAREHOUSE", raising=False)
    with pytest.raises(attach.AttachError, match="ICEBERG_ENDPOINT"):
        iceberg_conn._attach(object(), "lake")

    monkeypatch.setenv("ICEBERG_ENDPOINT", "https://catalog.example.com")
    monkeypatch.setenv("ICEBERG_WAREHOUSE", "analytics")
    monkeypatch.setenv("ICEBERG_TOKEN", "secret-tok")
    monkeypatch.setenv("ICEBERG_S3_ENDPOINT", "minio:9000")
    monkeypatch.setenv("ICEBERG_S3_URL_STYLE", "path")
    monkeypatch.setenv("ICEBERG_S3_USE_SSL", "false")

    executed: list[str] = []

    class FakeCon:
        def execute(self, sql: str, params: Any = None) -> Any:
            executed.append(sql)
            return self

    monkeypatch.setattr(iceberg_conn, "ensure_extension", lambda con, name, repo="": executed.append(f"EXT:{name}"))
    iceberg_conn.CONNECTOR.attach(FakeCon(), "lake")
    assert "EXT:httpfs" in executed
    assert "EXT:iceberg" in executed
    assert any("TYPE S3" in s and "ENDPOINT 'minio:9000'" in s for s in executed)
    assert any("TYPE ICEBERG, TOKEN $token" in s for s in executed)
    assert any("ATTACH 'analytics' AS \"lake\"" in s and "ENDPOINT 'https://catalog.example.com'" in s for s in executed)


def test_catalog_routes_agent_tools_and_sql_node_execution(tmp_path: Path) -> None:
    """End-to-end: install a declarative catalog over HTTP, inspect via API & agent tools,
    and run a SQL node using `-- attach: shop = shop_catalog`."""
    data_dir = tmp_path / "served"
    data_dir.mkdir()
    pq.write_table(
        pa.table({"sku": ["A", "B", "A"], "qty": [2, 5, 3]}),
        data_dir / "orders.parquet",
    )
    srv, base_url = _serve_dir(data_dir)
    try:
        proj = tmp_path / "proj"
        proj.mkdir()
        (proj / "nodes").mkdir()
        app = create_app(proj)

        with TestClient(app) as client:
            # 1. Bundled catalogs listed via HTTP
            res = client.get("/api/catalogs")
            assert res.status_code == 200
            ids = {c["id"] for c in res.json()["catalogs"]}
            assert {"public_s3", "huggingface", "bigquery_public", "iceberg_rest"} <= ids

            # 2. Install a project-local declarative catalog via HTTP
            install_res = client.post(
                "/api/catalogs/install",
                json={
                    "manifest": {
                        "schema_version": 1,
                        "id": "shop_catalog",
                        "name": "Shop Parquet",
                        "description": "Test shop orders over HTTP Parquet.",
                        "kind": "declarative",
                        "tables": [
                            {
                                "schema": "store",
                                "name": "orders",
                                "uri": f"{base_url}/orders.parquet",
                                "format": "parquet",
                            }
                        ],
                    }
                },
            )
            assert install_res.status_code == 200
            installed = install_res.json()["installed"]
            assert installed["id"] == "shop_catalog"
            assert installed["removable"] is True
            assert (proj / "catalogs" / "shop_catalog.json").is_file()

            # 3. Agent tools (`list_catalogs`, `describe_catalog`) discover it
            t_list = client.post("/api/tools/list_catalogs", json={})
            assert t_list.status_code == 200 and t_list.json()["ok"] is True
            listed = json.loads(t_list.json()["text"])["catalogs"]
            assert any(c["id"] == "shop_catalog" and c["ready"] is True for c in listed)

            t_desc = client.post("/api/tools/describe_catalog", json={"id": "shop_catalog"})
            assert t_desc.status_code == 200 and t_desc.json()["ok"] is True
            desc = json.loads(t_desc.json()["text"])
            assert desc["attach_line"] == "-- attach: shop_catalog = shop_catalog"

            # 4. Run a real SQL node that attaches `shop_catalog` and writes Parquet output
            write_res = client.post(
                "/api/nodes",
                json={
                    "name": "sku_totals",
                    "kind": "sql",
                    "source": (
                        "-- Total quantity per SKU from shop_catalog.\n"
                        "-- attach: shop = shop_catalog\n"
                        "select sku, sum(qty) as total_qty from shop.store.orders group by 1 order by 1\n"
                    ),
                },
            )
            assert write_res.status_code == 200, write_res.text
            run_res = client.post("/api/tools/run_node", json={"name": "sku_totals"})
            assert run_res.status_code == 200 and run_res.json()["ok"] is True, run_res.text
            prev = client.get("/api/nodes/sku_totals/data")
            assert prev.status_code == 200
            assert prev.json()["rows"] == [["A", 5], ["B", 5]]

            # 5. Delete the project-installed catalog
            del_res = client.delete("/api/catalogs/shop_catalog")
            assert del_res.status_code == 200
            assert not (proj / "catalogs" / "shop_catalog.json").exists()
    finally:
        srv.shutdown()


def test_store_view_header_validation() -> None:
    from exuvia.project import sql_header

    ok_node = sql_header("-- View over lake.\n-- attach: open = public_s3\n-- store: view\nselect 1\n")
    assert ok_node.store == "view"

    with pytest.raises(ValueError, match="parquet.*view"):
        sql_header("-- store: memory\nselect 1\n")

    with pytest.raises(ValueError, match="cannot be combined"):
        sql_header("-- store: view\n-- partition_by: day\nselect 1 as day\n")


@pytest.mark.subprocess_runner  # as in a hub: views attached and read in a runner of its own (#726)
def test_catalog_browse_and_store_view_end_to_end(tmp_path: Path) -> None:
    """Verify interactive catalog browsing (schemas -> tables -> preview) and
    `-- store: view` bypassing full storage while pushing downstream SQL & Python
    queries live to the full underlying dataset."""
    data_dir = tmp_path / "big_served"
    data_dir.mkdir()
    # 500 rows (> 200-row view preview sample) so querying id >= 400 proves
    # downstream nodes query the live source, NOT the 200-row preview sample.
    pq.write_table(
        pa.table({"id": list(range(500)), "amount": [i * 2 for i in range(500)]}),
        data_dir / "events.parquet",
    )
    srv, base_url = _serve_dir(data_dir)
    try:
        proj = tmp_path / "proj"
        proj.mkdir()
        (proj / "nodes").mkdir()
        app = create_app(proj)

        with TestClient(app) as client:
            res = client.post(
                "/api/catalogs/install",
                json={
                    "manifest": {
                        "schema_version": 1,
                        "id": "events_cat",
                        "name": "Events Parquet",
                        "kind": "declarative",
                        "default_alias": "ev",
                        "tables": [
                            {
                                "schema": "raw",
                                "name": "events",
                                "uri": f"{base_url}/events.parquet",
                                "format": "parquet",
                                "description": "500 synthetic events.",
                            }
                        ],
                    }
                },
            )
            assert res.status_code == 200, res.text

            # 1. Browse schemas -> tables -> live 5-row preview over HTTP and agent tool
            b1 = client.get("/api/catalogs/events_cat/browse")
            assert b1.status_code == 200
            assert b1.json()["level"] == "schemas"
            assert b1.json()["schemas"] == [{"name": "raw", "table_count": 1}]

            b2 = client.get("/api/catalogs/events_cat/browse", params={"schema": "raw"})
            assert b2.status_code == 200
            assert b2.json()["level"] == "tables"
            assert b2.json()["tables"][0]["qualified"] == "ev.raw.events"

            b3 = client.get("/api/catalogs/events_cat/browse", params={"schema": "raw", "table": "events", "limit": 5})
            assert b3.status_code == 200, b3.text
            prev_payload = b3.json()
            assert prev_payload["level"] == "preview"
            assert [c["name"] for c in prev_payload["columns"]] == ["id", "amount"]
            assert len(prev_payload["rows"]) == 5
            assert prev_payload["rows"][0] == [0, 0]
            assert "-- store: view" in prev_payload["sql"]

            t_browse = client.post(
                "/api/tools/browse_catalog",
                json={"id": "events_cat", "schema": "raw", "table": "events", "limit": 3},
            )
            assert t_browse.status_code == 200 and t_browse.json()["ok"] is True
            assert len(json.loads(t_browse.json()["text"])["rows"]) == 3

            # Unconfigured BigQuery still browses sample schemas cleanly without crashing
            bq_browse = client.get("/api/catalogs/bigquery_public/browse")
            assert bq_browse.status_code == 200
            assert bq_browse.json()["level"] == "schemas"

            # 2. Create chained `-- store: view` nodes + downstream SQL & Python nodes
            for name, kind, src in [
                (
                    "raw_events",
                    "sql",
                    "-- Full events view (not stored).\n-- attach: ev = events_cat\n-- store: view\nselect * from ev.raw.events\n",
                ),
                (
                    "tail_events",
                    "sql",
                    "-- Filtered view over rows beyond the 200-row preview sample.\n-- store: view\nselect * from raw_events where id >= 400\n",
                ),
                (
                    "tail_summary",
                    "sql",
                    "-- Materialized summary over chained view nodes.\nselect count(*) as n, min(id) as min_id, max(id) as max_id from tail_events\n",
                ),
                (
                    "py_tail_count",
                    "python",
                    "import duckdb\nimport exuvia\n\n@exuvia.node()\ndef py_tail_count(tail_events: duckdb.DuckDBPyRelation):\n    return duckdb.sql('select count(*) as n, sum(amount) as total from tail_events')\n",
                ),
            ]:
                r = client.post("/api/nodes", json={"name": name, "kind": kind, "source": src})
                assert r.status_code == 200, (name, r.text)

            # Run raw_events: should store ONLY a 200-row preview sample (not all 500 rows!)
            r_raw = client.post("/api/tools/run_node", json={"name": "raw_events"})
            assert r_raw.status_code == 200 and r_raw.json()["ok"] is True, r_raw.text
            raw_data = client.get("/api/nodes/raw_events/data", params={"limit": 500}).json()
            assert raw_data["total"] == 200
            assert len(raw_data["rows"]) == 200

            # Run downstream SQL node (cascades tail_events view -> tail_summary Parquet)
            r_sum = client.post("/api/tools/run_node", json={"name": "tail_summary"})
            assert r_sum.status_code == 200 and r_sum.json()["ok"] is True, r_sum.text
            sum_rows = client.get("/api/nodes/tail_summary/data").json()["rows"]
            # Must see all 100 rows (400..499), proving live view pushdown!
            assert sum_rows == [[100, 400, 499]]

            # Run downstream Python node taking lazy duckdb.DuckDBPyRelation over view node
            r_py = client.post("/api/tools/run_node", json={"name": "py_tail_count"})
            assert r_py.status_code == 200 and r_py.json()["ok"] is True, r_py.text
            py_rows = client.get("/api/nodes/py_tail_count/data").json()["rows"]
            expected_sum = sum(i * 2 for i in range(400, 500))
            assert py_rows == [[100, expected_sum]]
    finally:
        srv.shutdown()


def test_the_note_of_an_unconfigured_catalog_mentions_examples_only_where_it_has_some(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in [n for n in os.environ if n.startswith(("GOOGLE_", "BIGQUERY_", "GCP_", "ICEBERG_", "CLICKHOUSE_"))]:
        monkeypatch.delenv(name)
    app = create_app(tmp_path / "proj")
    with TestClient(app) as client:
        for cid, examples in (("bigquery_public", True), ("iceberg_rest", False), ("clickhouse", False)):
            got = client.get(f"/api/catalogs/{cid}/browse").json()
            missing = ", ".join(got["missing_env"])
            assert got["needs_config"] is True and missing, cid
            assert bool(got["schemas"]) is examples, cid
            assert got["note"] == (
                ("Showing example datasets. " if examples else "")
                + f"Set {missing} in Settings → Environment to browse and preview live."
            )


def test_python_view_input_cleans_up_default_duckdb_connection(tmp_path: Path) -> None:
    """Running a Python node with chained `-- store: view` inputs via
    ``runner.execute`` must drop its temp views and detach its catalog alias
    from DuckDB's default connection when finished (#726)."""
    from exuvia import runner

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    pq.write_table(
        pa.table({"id": list(range(50)), "amount": [i * 2 for i in range(50)]}),
        data_dir / "events.parquet",
    )
    srv, base_url = _serve_dir(data_dir)
    prev_cwd = os.getcwd()
    try:
        proj = tmp_path / "proj"
        (proj / "nodes").mkdir(parents=True)
        (proj / "catalogs").mkdir()
        (proj / "catalogs" / "events_cat.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "id": "events_cat",
                    "name": "Events",
                    "kind": "declarative",
                    "default_alias": "ev",
                    "tables": [
                        {
                            "schema": "raw",
                            "name": "events",
                            "uri": f"{base_url}/events.parquet",
                            "format": "parquet",
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        (proj / "nodes" / "py_tail_count.py").write_text(
            "import duckdb\nimport exuvia\n\n@exuvia.node()\n"
            "def py_tail_count(tail_events: duckdb.DuckDBPyRelation):\n"
            "    return duckdb.sql('select count(*) as n, sum(amount) as total from tail_events')\n",
            encoding="utf-8",
        )
        spec = {
            "root": str(proj),
            "node": "py_tail_count",
            "kind": "python",
            "path": "nodes/py_tail_count.py",
            "out_dir": str(proj / ".exuvia" / "artifacts" / "py_tail_count"),
            "inputs": {
                "raw_events": {
                    "path": None,
                    "kind": "table",
                    "transitive": True,
                    "view": {"sql": "select * from ev.raw.events", "attach": {"ev": "events_cat"}, "params": {}},
                },
                "tail_events": {
                    "path": None,
                    "kind": "table",
                    "view": {"sql": "select * from raw_events where id >= 40", "attach": {}, "params": {}},
                },
            },
            "params": {},
            "env": {},
        }
        # Run twice in the same process: second run would collide if `ev` stayed attached.
        for _ in range(2):
            res = runner.execute(spec)
            assert res["rows"] == 1
            con = duckdb.default_connection()
            dbs = {r[0] for r in con.execute("select database_name from duckdb_databases()").fetchall()}
            assert "ev" not in dbs
            temp_views = {
                r[2]
                for r in con.execute("show all tables").fetchall()
                if r[0] == "temp" and r[1] == "main"
            }
            assert "raw_events" not in temp_views and "tail_events" not in temp_views
    finally:
        os.chdir(prev_cwd)
        srv.shutdown()


def test_every_bundled_dataset_has_a_topic_and_says_what_it_is() -> None:
    """The data sources page and the website list them by topic, with the description."""
    shown = [
        (m["id"], t)
        for m in catalogs.discover_catalogs()
        if m["source"] == "bundled"
        for t in (*m.get("tables", ()), *m.get("templates", ()), *m.get("sample_tables", ()))
    ]
    assert len(shown) >= 19
    assert [(cid, t["name"]) for cid, t in shown if not t.get("topic") or not t.get("description")] == []


def test_a_datasets_topic_and_address_are_checked() -> None:
    def table(**more: Any) -> dict[str, Any]:
        return {"id": "acme", "name": "Acme", "tables": [{"name": "t", "uri": "https://example.com/t.csv", "format": "csv", **more}]}

    assert catalogs.validate_catalog(table(topic=" Climate "))["tables"][0]["topic"] == "Climate"
    assert "topic" not in catalogs.validate_catalog(table())["tables"][0]
    for bad in (7, "x" * 41, "two\nlines"):
        with pytest.raises(ValueError, match="topic must be"):
            catalogs.validate_catalog(table(topic=bad))
    for bad in ({"schema": "org/repo"}, {"table": "a.csv"}):
        with pytest.raises(ValueError, match="both schema and table"):
            catalogs.validate_catalog({**table(), "sample_tables": [{"name": "csv('org/repo', 'a.csv')", **bad}]})


def test_ensure_extension_recovers_from_windows_rename_race(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Regression for #956: if another process installs and loads the extension
    first on Windows, DuckDB's INSTALL rename fails with 'Access is denied',
    and retrying LOAD must succeed."""
    monkeypatch.setenv("EXUVIA_DUCKDB_EXT_LOCK_DIR", str(tmp_path))
    calls: list[str] = []

    class RacingCon:
        def __init__(self) -> None:
            self.load_attempts = 0

        def execute(self, sql: str) -> Any:
            calls.append(sql)
            if sql == "LOAD httpfs":
                self.load_attempts += 1
                if self.load_attempts == 1:
                    raise RuntimeError('IO Error: Extension "httpfs.duckdb_extension" not found.')
                return self
            if sql == "INSTALL httpfs":
                raise RuntimeError(
                    'IO Error: Could not move file "httpfs.duckdb_extension.tmp-1.duckdb_extension" '
                    'to "httpfs.duckdb_extension": Access is denied.'
                )
            raise AssertionError(f"Unexpected SQL: {sql}")

    catalogs.ensure_extension(RacingCon(), "httpfs")
    assert calls == ["LOAD httpfs", "INSTALL httpfs", "LOAD httpfs"]


def test_ensure_extension_propagates_real_install_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """When INSTALL fails for a genuine reason and fallback LOAD also fails,
    surface the original INSTALL error rather than masking it."""
    monkeypatch.setenv("EXUVIA_DUCKDB_EXT_LOCK_DIR", str(tmp_path))
    calls: list[str] = []

    class FailingCon:
        def execute(self, sql: str) -> Any:
            calls.append(sql)
            if sql.startswith("LOAD "):
                raise RuntimeError("IO Error: Extension not found.")
            if sql.startswith("INSTALL "):
                raise RuntimeError("HTTP Error: Unable to connect to extension repository")
            raise AssertionError(f"Unexpected SQL: {sql}")

    with pytest.raises(RuntimeError, match="Unable to connect to extension repository"):
        catalogs.ensure_extension(FailingCon(), "httpfs")
    assert calls == ["LOAD httpfs", "INSTALL httpfs", "LOAD httpfs"]


def test_ensure_extension_serializes_concurrent_threads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Two threads missing the same extension serialize via the extension lock;
    only the first runs INSTALL and the waiter loads what the winner installed."""
    monkeypatch.setenv("EXUVIA_DUCKDB_EXT_LOCK_DIR", str(tmp_path))
    state_lock = threading.Lock()
    installed = False
    install_calls = 0
    in_install = threading.Event()
    proceed_install = threading.Event()
    errors: list[BaseException] = []

    class SharedCon:
        def execute(self, sql: str) -> Any:
            nonlocal installed, install_calls
            if sql == "LOAD spatial":
                with state_lock:
                    if not installed:
                        raise RuntimeError("Extension not found.")
                return self
            if sql == "INSTALL spatial":
                with state_lock:
                    install_calls += 1
                in_install.set()
                assert proceed_install.wait(timeout=5.0)
                with state_lock:
                    installed = True
                return self
            raise AssertionError(f"Unexpected SQL: {sql}")

    def worker() -> None:
        try:
            catalogs.ensure_extension(SharedCon(), "spatial")
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    t1 = threading.Thread(target=worker)
    t1.start()
    assert in_install.wait(timeout=5.0)
    t2 = threading.Thread(target=worker)
    t2.start()
    # Give t2 time to fail its fast-path LOAD and block on the extension lock.
    time.sleep(0.1)
    proceed_install.set()
    t1.join(timeout=5.0)
    t2.join(timeout=5.0)
    assert not errors
    assert install_calls == 1


def test_ensure_extension_serializes_concurrent_processes(tmp_path: Path) -> None:
    """Two separate processes acquiring the extension lock do not overlap,
    and the second process learns it waited so it can retry LOAD first."""
    env = {**os.environ, "EXUVIA_DUCKDB_EXT_LOCK_DIR": str(tmp_path)}
    script = (
        "import json, sys, time\n"
        "from pathlib import Path\n"
        "from exuvia import catalogs\n"
        "marker = Path(sys.argv[1])\n"
        "out = Path(sys.argv[2])\n"
        "hold = float(sys.argv[3])\n"
        "with catalogs._extension_lock('httpfs', '') as waited:\n"
        "    start = time.monotonic()\n"
        "    if hold > 0:\n"
        "        marker.write_text('locked')\n"
        "        time.sleep(hold)\n"
        "    end = time.monotonic()\n"
        "out.write_text(json.dumps({'waited': waited, 'start': start, 'end': end}))\n"
    )
    marker = tmp_path / "locked"
    out1 = tmp_path / "p1.json"
    out2 = tmp_path / "p2.json"
    p1 = subprocess.Popen([sys.executable, "-c", script, str(marker), str(out1), "0.35"], env=env)
    try:
        deadline = time.monotonic() + 10.0
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert marker.exists(), "first process did not acquire lock in time"
        p2 = subprocess.Popen([sys.executable, "-c", script, str(marker), str(out2), "0"], env=env)
        try:
            assert p1.wait(timeout=15) == 0
            assert p2.wait(timeout=15) == 0
        finally:
            if p2.poll() is None:
                p2.kill()
    finally:
        if p1.poll() is None:
            p1.kill()

    r1 = json.loads(out1.read_text(encoding="utf-8"))
    r2 = json.loads(out2.read_text(encoding="utf-8"))
    assert r1["waited"] is False
    assert r2["waited"] is True
    assert r2["start"] >= r1["end"] - 0.01


def test_lobster_attach_uses_ensure_extension_and_recovers_from_race(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Lobster connector delegates extension installation to ensure_extension (#956)."""
    from exuvia.connectors import lobster

    monkeypatch.setenv("EXUVIA_DUCKDB_EXT_LOCK_DIR", str(tmp_path))
    monkeypatch.setenv("LOBSTER_ICEBERG_ENDPOINT", "http://iceberg.internal")
    monkeypatch.setenv("LOBSTER_ICEBERG_WAREHOUSE", "acct_bucket")
    monkeypatch.delenv("LOBSTER_ICEBERG_TOKEN", raising=False)

    calls: list[str] = []

    class RacingLakeCon:
        def __init__(self) -> None:
            self.httpfs_loads = 0

        def execute(self, sql: str, params: Any = None) -> Any:
            calls.append(sql)
            if sql == "LOAD httpfs":
                self.httpfs_loads += 1
                if self.httpfs_loads == 1:
                    raise RuntimeError("Extension httpfs not found")
                return self
            if sql == "INSTALL httpfs":
                raise RuntimeError("IO Error: Could not move file ... Access is denied.")
            return self

    lobster._attach(RacingLakeCon(), "lake")
    assert calls[:3] == ["LOAD httpfs", "INSTALL httpfs", "LOAD httpfs"]
    assert "LOAD iceberg" in calls

