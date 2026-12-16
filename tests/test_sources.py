"""Hub-managed SQL sources, including the real Arrow drivers when configured."""

import io
import json
import os
from types import SimpleNamespace

import duckdb
import pytest
from fastapi.testclient import TestClient

from exuvia import envvars, sources
from exuvia.executor import ExecRequest
from exuvia.project import Project, sql_header
from exuvia.server import create_hub_app
from exuvia.sources import _query


ADMIN = "/api/admin/resources"
PG = os.getenv("EXUVIA_TEST_POSTGRES_URL")
ORACLE = os.getenv("EXUVIA_TEST_ORACLE_JSON")


def test_connection_header():
    assert sql_header("-- connection: sales\nselect 1").connection == "sales"
    for other in ("connection: other", "runs_on: office", "params: day", "attach: x = file.db"):
        with pytest.raises(ValueError):
            sql_header(f"-- connection: sales\n-- {other}\nselect 1")
    assert not _query("delete from orders")
    assert not _query("select 1; select 2")
    assert _query("-- connection: sales\nwith x as (select 1) select * from x;")


def test_source_is_independent_of_project_tables(tmp_path):
    nodes = tmp_path / "nodes"
    nodes.mkdir()
    (nodes / "orders.sql").write_text("select 1 as i")
    (nodes / "report.sql").write_text("-- connection: warehouse\nselect * from orders")
    assert Project(tmp_path).load().nodes["report"].deps == []


def test_driver_messages_stay_on_the_hub(monkeypatch):
    def fail(value, sql, dest):
        raise RuntimeError(f"Could not open {value}")

    payload = json.dumps(["postgres", "private-url", "select 1", "."])
    monkeypatch.setattr(sources, "_postgres", fail)
    monkeypatch.setattr(sources.sys, "stdin", SimpleNamespace(buffer=io.BytesIO(payload.encode())))
    result = sources._main()
    assert not result["ok"] and "private-url" not in result["error"]


def test_source_timeout_and_cancel_clean_up(tmp_path):
    (tmp_path / "orders.sql").write_text("-- connection: sales\nselect 1")
    req = ExecRequest("test", "orders", "sql", "orders.sql", tmp_path, tmp_path / "out", timeout=0.00001)

    def connection(name):
        return "postgres", "postgresql://unused.invalid"

    result = sources.read_source(connection, "sales", req)
    assert not result.ok and "timed out" in result.error
    req.cancelled = lambda: True
    assert sources.read_source(connection, "sales", req).error == "cancelled"
    assert not list(req.out_dir.iterdir())


def typmod(precision, scale=0):
    return ((precision << 16) | (scale & 0x7FF)) + 4


def test_numeric_typmod_becomes_an_exact_decimal():
    import pyarrow as pa

    assert sources._decimal(typmod(28, 6)) == pa.decimal128(28, 6)
    assert sources._decimal(typmod(12)) == pa.decimal128(12, 0)
    assert sources._decimal(typmod(38, 10)) == pa.decimal128(38, 10)
    assert sources._decimal(typmod(5, -2)) == pa.decimal128(7, 0)  # rounds to hundreds
    assert sources._decimal(typmod(3, 5)) == pa.decimal128(5, 5)  # 0.00123 at most
    assert sources._decimal(-1) is None  # unconstrained: any precision
    assert sources._decimal(typmod(39)) is None  # DuckDB would read it as a double


def numeric_reader(mod, values):
    import pyarrow as pa

    kind = pa.opaque(pa.string(), "numeric", "PostgreSQL")
    meta = {"POSTGRESQL:type": "numeric", "POSTGRESQL:typmod": str(mod)}
    schema = pa.schema([pa.field("amount", kind, metadata=meta), pa.field("n", pa.int64())])
    column = pa.ExtensionArray.from_storage(kind, pa.array(values, pa.string()))
    batch = pa.RecordBatch.from_arrays([column, pa.array(range(len(values)))], schema=schema)
    return pa.RecordBatchReader.from_batches(schema, [batch])


def test_numeric_columns_keep_their_values(tmp_path):
    import pyarrow as pa

    from exuvia.runner import save_artifact

    notes = []
    big = "1234567890123456789012.123456"  # all 28 digits, more than a double holds
    saved = save_artifact(sources._typed(numeric_reader(typmod(28, 6), ["1.123456", None, big]), notes), tmp_path)
    assert not notes and saved["schema"][0]["type"] == "decimal128(28, 6)"
    con = duckdb.connect()
    path = saved["artifact_path"]
    assert con.execute(f"select sum(amount)::varchar, max(amount)::varchar from '{path}'").fetchone() == (
        "1234567890123456789013.246912", big)

    text = sources._typed(numeric_reader(-1, ["1.5", "NaN"]), notes).read_all()
    assert text.schema.field("amount").type == pa.string() and text["amount"].to_pylist() == ["1.5", "NaN"]
    assert "amount" in notes[0] and "numeric(18,2)" in notes[0]

    with pytest.raises(sources.SourceError, match="amount.*NaN"):
        sources._typed(numeric_reader(typmod(10, 2), ["1.50", "NaN"]), []).read_all()


@pytest.mark.skipif(not PG, reason="needs EXUVIA_TEST_POSTGRES_URL")
def test_live_postgres_numeric(tmp_path):
    # The query from issue #548, with columns PostgreSQL gives no precision
    # and more digits than a DuckDB decimal: both stay exact, as text.
    (tmp_path / "numeric_example.sql").write_text(
        "-- connection: warehouse\n"
        "SELECT CAST(n * 1.123456 AS numeric(28,6)) AS amount, n * 1.5 AS loose,\n"
        "  CAST(n * 1e40 AS numeric(60,2)) AS wide\n"
        "FROM generate_series(1,3) AS s(n)")
    req = ExecRequest("test", "numeric_example", "sql", "numeric_example.sql", tmp_path, tmp_path / "out")
    log = []
    result = sources.read_source(lambda name: ("postgres", PG), "warehouse", req, log.append)
    assert result.ok, result.error
    types = {c["name"]: c["type"] for c in result.schema}
    assert types == {"amount": "decimal128(28, 6)", "loose": "string", "wide": "string"}
    assert [n.split()[2] for n in log] == ["loose", "wide"]
    path = result.artifact_path
    assert duckdb.connect().execute(f"select sum(amount)::varchar, max(wide) from '{path}'").fetchone() == (
        "6.740736", "30000000000000000000000000000000000000000.00")

    (tmp_path / "numeric_example.sql").write_text(
        "-- connection: warehouse\nselect 'NaN'::numeric(10,2) as amount")
    result = sources.read_source(lambda name: ("postgres", PG), "warehouse", req)
    assert not result.ok and "amount" in result.error and "NaN" in result.error


def create(client, body):
    result = client.post(ADMIN, json={"name": "warehouse", **body})
    assert result.status_code == 200, result.text
    assert body["value"] not in result.text
    return result.json()[0]["id"]


def run(client, sql):
    saved = client.put("/p/a/api/nodes/report", json={"kind": "sql", "source": "-- connection: warehouse\n" + sql})
    assert saved.status_code == 200, saved.text
    return client.post("/p/a/api/nodes/report/run", json={"force": True, "wait": 60}).json()


def test_connection_storage_and_lifecycle(tmp_path, monkeypatch):
    key, new = envvars.new_key(), envvars.new_key()
    monkeypatch.setenv(envvars.KEY_ENV, key)
    body = dict(kind="oracle", value="host:1521/sales", user="reader", password="example-password")
    with TestClient(create_hub_app(tmp_path / "hub")) as client:
        client.post("/api/projects", json={"id": "a"})
        rid = create(client, body)
        assert not run(client, "select 1 from dual")["ok"]
        grant = f"{ADMIN}/{rid}/grants/a"
        assert client.put(grant).status_code == 200
        assert client.get("/p/a/api/env").json()["inherited"] == []
        assert client.get("/api/projects/a/resources").json() == [
            {"id": rid, "name": "warehouse", "kind": "oracle", "status": "granted"}]
        assert client.put(f"{ADMIN}/{rid}", json={"kind": "secret", "value": "oops"}).status_code == 400
        blob = client.get("/api/hub/export").content
    monkeypatch.setenv(envvars.KEY_ENV, f"{new},{key}")
    with TestClient(create_hub_app(tmp_path / "copy")) as fresh:
        assert fresh.post("/api/hub/import", content=blob).status_code == 200
    with TestClient(create_hub_app(tmp_path / "copy")) as fresh:
        h = fresh.app.state.hub
        stored = h.resources.db.query("select value from hub_resources")[0]["value"]
        assert h.keyring.is_current(stored) and body["password"] not in stored
        kind, value = h.resources.connection("a", "warehouse", h.keyring)
        assert kind == "oracle" and json.loads(value)["password"] == body["password"]
        assert fresh.delete(f"{ADMIN}/{rid}").json() == []
        assert create(fresh, body) != rid
        assert not h.resources.connection("a", "warehouse", h.keyring)


@pytest.mark.parametrize("kind", (["postgres"] if PG else []) + (["oracle"] if ORACLE else []))
def test_live_arrow_source(tmp_path, kind):
    import pyarrow.parquet as pq

    if kind == "postgres":
        body = dict(kind=kind, value=PG)
        sql = "select i, current_setting('transaction_read_only') as ro from generate_series(1, 250000) i"
        empty = "select 1 as i where false"
    else:
        body = dict(kind=kind, **json.loads(ORACLE))
        sql = "select level as i from dual connect by level <= 250000"
        empty = "select 1 as i from dual where 1=0"
    with TestClient(create_hub_app(tmp_path)) as client:
        client.post("/api/projects", json={"id": "a"})
        rid = create(client, body)
        grant = f"{ADMIN}/{rid}/grants/a"
        assert client.put(grant).status_code == 200
        result = run(client, sql)
        assert result["ok"], result
        ws = client.app.state.hub._ctxs["a"].ws
        last = ws.store.last_success("report", "")
        table = pq.read_table(ws.project.root / last["artifact_path"])
        assert table.num_rows == 250000 and table.column(0)[-1].as_py() == 250000
        if kind == "postgres":
            assert table["ro"][0].as_py() == "on"
            # Ask PostgreSQL which statement it ran. A local aggregate
            # over a downloaded scan would never appear in current_query().
            aggregate = ("select count(*) as total, current_query() as executed "
                         "from generate_series(1, 1000000) i where i % 10 = 0")
            assert run(client, aggregate)["ok"]
            output = ws.store.last_success("report", "")
            result = pq.read_table(ws.project.root / output["artifact_path"])
            assert result.num_rows == 1 and result["total"][0].as_py() == 100000
            assert aggregate in result["executed"][0].as_py()
        assert run(client, empty)["ok"]
        assert ws.store.last_success("report", "")["rows"] == 0
        assert client.delete(grant).status_code == 200
        assert not run(client, sql)["ok"]
