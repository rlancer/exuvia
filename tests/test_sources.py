"""Hub-managed SQL sources, including the real Arrow drivers when configured."""

import io
import json
import os
from types import SimpleNamespace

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
