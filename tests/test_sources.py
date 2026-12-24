"""Hub-managed SQL sources, including the real Arrow drivers when configured."""

import gzip
import io
import json
import os
import time
from types import SimpleNamespace

import duckdb
import pytest
from fastapi.testclient import TestClient

from exuvia import credfiles, envvars, sources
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


def test_source_pool_warms_cancels_and_closes(tmp_path):

    pool = sources.SourcePool(size=1)
    try:
        pool.start()
        deadline = time.monotonic() + 10
        while pool.idle() < 1 and time.monotonic() < deadline:
            time.sleep(0.05)
        assert pool.idle() == 1
        (tmp_path / "orders.sql").write_text("-- connection: sales\nselect 1")
        req = ExecRequest("test", "orders", "sql", "orders.sql", tmp_path, tmp_path / "out", timeout=0.00001)
        res = sources.read_source(lambda _n: ("postgres", "postgresql://unused.invalid"), "sales", req, pool=pool)
        assert not res.ok and "timed out" in res.error
        req.cancelled = lambda: True
        assert sources.read_source(lambda _n: ("postgres", "postgresql://unused.invalid"), "sales", req, pool=pool).error == "cancelled"
        assert not list(req.out_dir.iterdir())
    finally:
        pool.close()
    assert pool.idle() == 0 and pool.session_count() == 0


@pytest.mark.skipif(not PG, reason="needs EXUVIA_TEST_POSTGRES_URL")
def test_live_postgres_warm_fresh_sessions_and_zero_copy(tmp_path, monkeypatch):
    import pyarrow.parquet as pq

    monkeypatch.delenv("EXUVIA_SOURCE_REUSE_SESSIONS", raising=False)
    pool = sources.SourcePool(size=1)
    try:
        pool.start()
        deadline = time.monotonic() + 10
        while pool.idle() < 1 and time.monotonic() < deadline:
            time.sleep(0.05)

        (tmp_path / "pid.sql").write_text(
            "-- connection: warehouse\nselect pg_backend_pid() as pid, current_setting('transaction_read_only') as ro"
        )
        req = ExecRequest("test", "pid", "sql", "pid.sql", tmp_path, tmp_path / "out")
        r1 = sources.read_source(lambda _n: ("postgres", PG), "warehouse", req, pool=pool, project="a")
        r2 = sources.read_source(lambda _n: ("postgres", PG), "warehouse", req, pool=pool, project="a")
        assert r1.ok and r2.ok, (r1.error, r2.error)
        t1 = pq.read_table(r1.artifact_path)
        t2 = pq.read_table(r2.artifact_path)
        assert t1["ro"][0].as_py() == "on" and t2["ro"][0].as_py() == "on"
        # Default mode: every attempt gets a fresh PostgreSQL session.
        assert t1["pid"][0].as_py() != t2["pid"][0].as_py()
        assert pool.session_count() == 0
    finally:
        pool.close()

    # Zero-copy Arrow streaming: driver batch buffers reach ParquetWriter.write_batch untouched.
    import adbc_driver_manager
    import adbc_driver_postgresql
    import pyarrow as pa
    from exuvia.runner import save_artifact

    orig_write_batch = pq.ParquetWriter.write_batch
    writer_bufs, driver_bufs = [], []

    def spy_write_batch(self, batch, *a, **kw):
        for col in batch.columns:
            for buf in col.buffers():
                if buf is not None and buf.size > 0:
                    writer_bufs.append((buf.address, buf.size))
        return orig_write_batch(self, batch, *a, **kw)

    monkeypatch.setattr(pq.ParquetWriter, "write_batch", spy_write_batch)
    db = adbc_driver_postgresql.connect(PG)
    conn = adbc_driver_manager.AdbcConnection(db)
    try:
        sources._pg_exec(conn, "BEGIN TRANSACTION READ ONLY")
        with adbc_driver_manager.AdbcStatement(conn) as stmt:
            stmt.set_sql_query("SELECT i, i::text AS s FROM generate_series(1, 65537) AS g(i)")
            stream, _ = stmt.execute_query()
            with pa.RecordBatchReader._import_from_c(stream.address) as raw:
                def tap():
                    for b in raw:
                        for col in b.columns:
                            for buf in col.buffers():
                                if buf is not None and buf.size > 0:
                                    driver_bufs.append((buf.address, buf.size))
                        yield b
                tapped = pa.RecordBatchReader.from_batches(raw.schema, tap())
                saved = save_artifact(sources._typed(tapped, []), tmp_path / "zc")
        assert saved["rows"] == 65537 and driver_bufs and driver_bufs == writer_bufs
    finally:
        conn.close()
        db.close()


@pytest.mark.skipif(not PG, reason="needs EXUVIA_TEST_POSTGRES_URL")
def test_live_postgres_opt_in_session_reuse_isolation_and_invalidation(tmp_path, monkeypatch):
    import pyarrow.parquet as pq

    monkeypatch.setenv("EXUVIA_SOURCE_REUSE_SESSIONS", "1")
    monkeypatch.setenv("EXUVIA_SOURCE_WARM_READERS", "1")

    def run_in(client, project_id, sql, timeout=None):
        header = "-- connection: warehouse\n" + (f"-- timeout: {timeout}\n" if timeout else "")
        saved = client.put(f"/p/{project_id}/api/nodes/report", json={"kind": "sql", "source": header + sql})
        assert saved.status_code == 200, saved.text
        res = client.post(f"/p/{project_id}/api/nodes/report/run", json={"force": True, "wait": 60}).json()
        if not res["ok"]:
            return res, None
        ws = client.app.state.hub._ctxs[project_id].ws
        last = ws.store.last_success("report", "")
        return res, pq.read_table(ws.project.root / last["artifact_path"]).to_pydict()

    def wait_sessions(hub, count):
        deadline = time.monotonic() + 5
        while hub.source_pool.session_count() < count and time.monotonic() < deadline:
            time.sleep(0.02)

    with TestClient(create_hub_app(tmp_path)) as client:
        hub = client.app.state.hub
        client.post("/api/projects", json={"id": "a"})
        client.post("/api/projects", json={"id": "b"})
        rid = create(client, dict(kind="postgres", value=PG))
        assert client.put(f"{ADMIN}/{rid}/grants/a").status_code == 200
        assert client.put(f"{ADMIN}/{rid}/grants/b").status_code == 200

        # Run 1 in project a mutates session-level GUC; run 2 reuses the same session after ROLLBACK + DISCARD ALL.
        r1, d1 = run_in(client, "a", (
            "select pg_backend_pid() as pid, current_setting('transaction_read_only') as ro, "
            "set_config('application_name', 'leaked', false) as leaked"
        ))
        assert r1["ok"] and d1["ro"] == ["on"]
        wait_sessions(hub, 1)
        assert hub.source_pool.session_count() == 1

        r2, d2 = run_in(client, "a", (
            "select pg_backend_pid() as pid, current_setting('transaction_read_only') as ro, "
            "current_setting('application_name') as app"
        ))
        assert r2["ok"] and d2["ro"] == ["on"]
        assert d2["pid"] == d1["pid"]  # session reused
        assert d2["app"] == [""]       # DISCARD ALL cleared session state

        # Project b never shares project a's session.
        wait_sessions(hub, 1)
        rb, db_rows = run_in(client, "b", "select pg_backend_pid() as pid")
        assert rb["ok"] and db_rows["pid"] != d1["pid"]
        wait_sessions(hub, 2)

        # Query error discards project a's session; next run gets a fresh backend pid.
        r_err, _ = run_in(client, "a", "select 1 / 0 as x")
        assert not r_err["ok"]
        r3, d3 = run_in(client, "a", "select pg_backend_pid() as pid")
        assert r3["ok"] and d3["pid"] != d1["pid"]
        wait_sessions(hub, 2)

        # Credential rotation invalidates all pooled sessions; next run opens a fresh session.
        sep = "&" if "?" in PG else "?"
        rotated = f"{PG}{sep}connect_timeout=15"
        assert client.put(f"{ADMIN}/{rid}", json={"kind": "postgres", "value": rotated}).status_code == 200
        assert hub.source_pool.session_count() == 0
        r4, d4 = run_in(client, "a", "select pg_backend_pid() as pid")
        assert r4["ok"] and d4["pid"] != d3["pid"]
        wait_sessions(hub, 1)

        # Timeout discards the session cleanly.
        r_to, _ = run_in(client, "a", "select pg_sleep(10) as z", timeout=1)
        assert not r_to["ok"] and "timed out" in r_to["error"]
        assert hub.source_pool.session_count() == 0

        # Re-establish a pooled session, then revoke project a's grant: session is dropped and next run fails.
        r5, _ = run_in(client, "a", "select 1 as x")
        assert r5["ok"]
        wait_sessions(hub, 1)
        assert client.delete(f"{ADMIN}/{rid}/grants/a").status_code == 200
        assert hub.source_pool.session_count() == 0
        r_revoked, _ = run_in(client, "a", "select 1 as x")
        assert not r_revoked["ok"]


def test_oracle_exact_batches(tmp_path, monkeypatch):
    """Exercise the reader and its Parquet output without a database."""
    import sys
    from contextlib import nullcontext
    from decimal import Decimal

    import pyarrow as pa

    def col(name, kind, precision=0, scale=0):
        return SimpleNamespace(name=name, type_code=kind, precision=precision, scale=scale)

    columns = [
        col("computed_id", "number", scale=-127), col("typed_id", "number", 19),
        col("amount", "number", 22, 6), col("expected_id", "varchar"),
        col("local_ts", "tz", scale=9), col("utc_ts", "ltz", scale=6),
        col("exact_ns", "ts", scale=9), col("plain_ts", "ts", scale=6),
        col("binary_double", "double"),
    ]
    sql = _query("select * from sample")
    parsed = []
    cursor = SimpleNamespace(description=columns, execute=parsed.append, parse=parsed.append)

    def frames(statement, size, fetch_decimals):
        assert parsed == ["SET TRANSACTION READ ONLY", sql]
        assert size == 8192 and fetch_decimals
        assert sql in statement and 'TO_CHAR(src."computed_id", \'TM9\'' in statement
        assert 'SYS_EXTRACT_UTC(src."local_ts")' in statement
        assert 'SYS_EXTRACT_UTC(CAST(src."utc_ts" AS TIMESTAMP(9) WITH TIME ZONE))' in statement
        assert 'TO_CHAR(src."exact_ns"' in statement and "FF9" in statement
        assert statement.count("TO_CHAR(") == 4
        for start in range(0, 10003, size):
            ids = [2**53 + i + 1 for i in range(start, min(start + size, 10003))]
            n = len(ids)
            yield pa.table({
                "computed_id": [str(i) for i in ids],
                "typed_id": pa.array(ids, pa.decimal128(19, 0)),
                "amount": pa.array([Decimal("1234567890123456.123456")] * n, pa.decimal128(22, 6)),
                "expected_id": [str(i) for i in ids],
                "local_ts": ["2024-06-01 07:00:00.123456000"] * n,
                "utc_ts": ["2024-06-01 07:00:00.123456000"] * n,
                "exact_ns": ["2024-06-01 07:00:00.123456789"] * n,
                "plain_ts": pa.nulls(n, pa.timestamp("us")),
                "binary_double": [1.5] * n,
            })

    conn = SimpleNamespace(cursor=lambda: nullcontext(cursor), fetch_df_batches=frames)
    driver = SimpleNamespace(connect=lambda **kw: nullcontext(conn), DB_TYPE_NUMBER="number",
                             DB_TYPE_TIMESTAMP_TZ="tz", DB_TYPE_TIMESTAMP_LTZ="ltz", DB_TYPE_TIMESTAMP="ts")
    monkeypatch.setitem(sys.modules, "oracledb", driver)
    result = sources._oracle("{}", sql, tmp_path)
    assert result["rows"] == 10003
    data = duckdb.read_parquet(result["artifact_path"])
    assert data.aggregate("""
        count(distinct computed_id), bool_and(computed_id::varchar = expected_id and typed_id = computed_id),
        bool_and(amount::varchar = '1234567890123456.123456'), bool_and(local_ts = utc_ts),
        bool_and(epoch_ns(exact_ns) % 1000000000 = 123456789)
    """).fetchall()[0] == (10003, True, True, True, True)
    assert [str(t) for t in data.types[4:]] == [
        "TIMESTAMP WITH TIME ZONE", "TIMESTAMP WITH TIME ZONE", "TIMESTAMP_NS", "TIMESTAMP", "DOUBLE"]


def test_oracle_conversion_refuses_lossy_values():
    import pyarrow as pa

    def convert(values, kind="number", schema=None):
        return sources._oracle_table(pa.table({"x": values}), {0: kind}, schema)

    first = convert([None, "-1.234", "3"])
    assert first.schema.field(0).type == pa.decimal128(38, 3)
    assert first[0].null_count == 1
    for value in ("0.0001", "1E+99", "1E-100"):
        with pytest.raises(sources.SourceError, match=r"NUMBER\(p,s\).*TO_CHAR"):
            convert([value], schema=first.schema)
    with pytest.raises(sources.SourceError, match="TO_CHAR"):
        convert(["1E-100"])
    with pytest.raises(sources.SourceError, match="SYS_EXTRACT_UTC.*FF9"):
        convert(["2024-06-01 07:00:00.123456789"], "utc")


@pytest.mark.skipif(not ORACLE, reason="requires EXUVIA_TEST_ORACLE_JSON")
def test_live_oracle_precision(tmp_path):
    config = json.loads(ORACLE)
    config["dsn"] = config.pop("value")

    def read(sql):
        out = sources._oracle(json.dumps(config), _query(sql), tmp_path)
        return duckdb.read_parquet(out["artifact_path"])

    ids = read("""
        select 9007199254740992 + level as computed_id,
               cast(9007199254740992 + level as number(19,0)) as typed_id,
               to_char(9007199254740992 + level, 'TM9') as expected_id
        from dual connect by level <= 10003""")
    assert ids.aggregate("""
        count(distinct computed_id), bool_and(computed_id::varchar = expected_id and typed_id = computed_id)
    """).fetchall() == [(10003, True)]

    # Without a rewritten projection the fetch must still request decimals.
    amount = read("select cast(1234567890123456.123456 as number(22,6)) as amount from dual")
    assert amount.project("amount::varchar").fetchall() == [("1234567890123456.123456",)]

    timestamps = read("""
        with t as (
          select timestamp '2024-06-01 12:30:00.123456 +05:30' as local_ts,
                 timestamp '2024-06-01 07:00:00.123456 +00:00' as utc_ts
          from dual
        )
        select local_ts, utc_ts, cast(local_ts as timestamp(6) with local time zone) as session_ts,
               cast(timestamp '2024-06-01 07:00:00.123456789' as timestamp(9)) as exact_ns
        from t""")
    assert timestamps.project("""
        local_ts = utc_ts and session_ts = utc_ts,
        utc_ts = timestamptz '2024-06-01 07:00:00.123456+00',
        epoch_ns(exact_ns) % 1000000000
    """).fetchall() == [(True, True, 123456789)]


# -- credential files (credfiles.py) ------------------------------------------
LOGIN = "postgresql://reader:pw-marker@db.example/sales"


@pytest.fixture
def mounted(tmp_path, monkeypatch):
    """A hub with one approved credential file, bound to `warehouse` and granted to `a`."""
    path = tmp_path / "mounted" / "warehouse"
    path.parent.mkdir()
    path.write_text(LOGIN + "\n")
    monkeypatch.setenv(credfiles.ENV, json.dumps({"warehouse_ro": str(path)}))
    with TestClient(create_hub_app(tmp_path / "hub")) as client:
        client.post("/api/projects", json={"id": "a"})
        made = client.post(ADMIN, json={"name": "warehouse", "kind": "postgres", "file": "warehouse_ro"})
        assert made.status_code == 200, made.text
        rid = made.json()[0]["id"]
        assert client.put(f"{ADMIN}/{rid}/grants/a").status_code == 200
        yield SimpleNamespace(client=client, hub=client.app.state.hub, path=path, rid=rid)


def problem(m):
    return m.client.get(ADMIN).json()[0]["problem"]


def test_a_credential_file_is_bound_by_name(mounted, tmp_path, monkeypatch):
    m, c = mounted, mounted.client
    assert c.get("/api/admin/connection-files").json() == ["warehouse_ro"]
    assert m.hub.resources.connection("a", "warehouse", m.hub.keyring) == ("postgres", LOGIN)
    assert m.hub.resources.db.query("select value from hub_resources")[0]["value"] == "file:warehouse_ro"

    def refused(**body):
        r = c.post(ADMIN, json={"name": "other", "kind": "postgres", **body})
        assert r.status_code == 400
        return r.json()["detail"]

    assert "has not approved" in refused(file=str(m.path))
    assert "has not approved" in refused(file="../warehouse_ro")
    assert "not both" in refused(file="warehouse_ro", value=LOGIN)
    assert "Only a database" in refused(file="warehouse_ro", kind="secret")
    # A login typed in cannot pass for a file's name.
    for value in ("file:warehouse_ro", ""):
        assert c.post(ADMIN, json={"name": "other", "kind": "postgres", "value": value}).status_code == 400
    typed = c.post(ADMIN, json={"name": "TYPED", "kind": "secret", "value": "file:warehouse_ro"})
    assert typed.status_code == 200 and typed.json()[0]["file"] is None

    # The file is replaced in place, and by a stored login, with the grant kept.
    m.path.write_text(LOGIN.replace("pw-marker", "pw-two"))
    assert "pw-two" in m.hub.resources.connection("a", "warehouse", m.hub.keyring)[1]
    m.hub.resources.reseal(m.hub.keyring)
    stored = {"kind": "postgres", "value": LOGIN}
    assert c.put(f"{ADMIN}/{m.rid}", json=stored).status_code == 200
    assert m.hub.resources.connection("a", "warehouse", m.hub.keyring) == ("postgres", LOGIN)
    assert c.put(f"{ADMIN}/{m.rid}", json={"kind": "postgres", "file": "warehouse_ro"}).status_code == 200
    assert "pw-two" in m.hub.resources.connection("a", "warehouse", m.hub.keyring)[1]


def test_a_credential_file_stays_on_the_hub(mounted, tmp_path, monkeypatch):
    m, c = mounted, mounted.client
    m.path.write_text(LOGIN.replace("db.example", "127.0.0.1:1"))
    out = run(c, "select 1")
    assert not out["ok"]
    pages = [json.dumps(out)] + [c.get(u).text for u in (
        ADMIN, "/api/projects/a/resources", "/p/a/api/env", "/p/a/api/runs", "/p/a/api/project", "/api/admin/connection-files")]
    pages.append(c.get(f"/p/a/api/runs/{c.get('/p/a/api/runs').json()[0]['id']}").text)
    blob = c.get("/api/hub/export").content
    pages.append(gzip.decompress(blob).decode("latin-1"))
    for page in pages:
        assert "pw-marker" not in page and str(m.path) not in page

    # A restore onto a hub without that file refuses to read, and says who can fix it.
    monkeypatch.delenv(credfiles.ENV)
    with TestClient(create_hub_app(tmp_path / "copy")) as fresh:
        assert fresh.post("/api/hub/import", content=blob).status_code == 200
        out = json.dumps(run(fresh, "select 1"))
        assert "warehouse is not defined on this hub" in out and "operator" in out
        assert "not defined" in fresh.get(ADMIN).json()[0]["problem"]


@pytest.mark.parametrize("kind, content, said", [
    ("postgres", None, "missing"),
    ("postgres", b"", "empty"),
    ("postgres", b" \n", "empty"),
    ("postgres", b"\xff\xfe", "UTF-8"),
    ("postgres", b"pw-marker", "malformed"),
    ("postgres", b"postgresql://h/a\npostgresql://pw-marker@h/b", "malformed"),
    ("postgres", b"mysql://reader:pw-marker@h/a", "malformed"),
    ("postgres", b"postgresql://" + b"x" * 40_000, "too large"),
    ("oracle", b"pw-marker", "malformed"),
    ("oracle", b"[]", "malformed"),
    ("oracle", b'{"dsn": "h/s", "user": "u"}', "malformed"),
    ("oracle", b'{"dsn": "h/s", "user": "u", "password": ""}', "malformed"),
    ("oracle", b'{"dsn": "h/s", "user": "u", "password": "pw-marker", "wallet_location": "/etc"}', "malformed"),
])
def test_a_bad_credential_file_says_what_is_wrong(tmp_path, kind, content, said):
    path = tmp_path / "login"
    if content is not None:
        path.write_bytes(content)
    with pytest.raises(credfiles.CredentialFileError, match=said) as e:
        credfiles.read({"x": path}, "x", kind)
    assert "pw-marker" not in str(e.value) and str(path) not in str(e.value)


def test_an_unreadable_credential_file(tmp_path, monkeypatch):
    path = tmp_path / "login"
    with pytest.raises(credfiles.CredentialFileError, match="is not a file"):
        credfiles.read({"x": tmp_path}, "x", "postgres")
    path.write_text(LOGIN)

    def denied(*_):
        raise PermissionError(13, "denied", str(path))

    monkeypatch.setattr("builtins.open", denied)  # root, as in a container, reads whatever the mode
    with pytest.raises(credfiles.CredentialFileError, match="cannot be read") as e:
        credfiles.read({"x": path}, "x", "postgres")
    assert str(path) not in str(e.value)


def test_an_oracle_credential_file(tmp_path):
    login = {"dsn": "host:1521/sales", "user": "reader", "password": "pw"}
    (tmp_path / "login").write_text(json.dumps(login, indent=2) + "\n")
    assert json.loads(credfiles.read({"x": tmp_path / "login"}, "x", "oracle")) == login


@pytest.mark.parametrize("value", ["[]", "{nope", '{"x": "relative/path"}', '{"a b": "/x"}', '{"x": 1}'])
def test_a_mistake_in_the_files_stops_the_hub(monkeypatch, value):
    monkeypatch.setenv(credfiles.ENV, value)
    with pytest.raises(SystemExit, match=credfiles.ENV):
        credfiles.from_env()


@pytest.mark.skipif(not PG, reason="needs EXUVIA_TEST_POSTGRES_URL")
@pytest.mark.parametrize("reuse", ["0", "1"])
def test_live_rotation_of_a_credential_file(tmp_path, monkeypatch, reuse):
    """Two logins of one database, as the operator swaps the file under a running hub."""
    import adbc_driver_postgresql.dbapi as pg

    host = PG.split("@", 1)[1]
    names = [f"exuvia_rot{reuse}_{i}" for i in (1, 2)]
    urls = [f"postgresql://{n}:pw-{n}@{host}" for n in names]

    def sql(*statements):
        with pg.connect(PG, autocommit=True) as con, con.cursor() as cur:
            for s in statements:
                cur.execute(s)

    monkeypatch.setenv("EXUVIA_SOURCE_REUSE_SESSIONS", reuse)
    monkeypatch.setenv("EXUVIA_SOURCE_WARM_READERS", "1")
    path = tmp_path / "warehouse"
    monkeypatch.setenv(credfiles.ENV, json.dumps({"ro": str(path)}))
    sql(*(f"drop role if exists {n}" for n in names), *(f"create role {n} login password 'pw-{n}'" for n in names))
    try:
        path.write_text(urls[0])
        with TestClient(create_hub_app(tmp_path / "hub")) as client:
            hub = client.app.state.hub
            client.post("/api/projects", json={"id": "a"})
            rid = client.post(ADMIN, json={"name": "warehouse", "kind": "postgres", "file": "ro"}).json()[0]["id"]
            client.put(f"{ADMIN}/{rid}/grants/a")

            def who():
                out = run(client, "select current_user::text as who, current_setting('transaction_read_only') as ro")
                if not out["ok"]:
                    return json.dumps(out)
                if reuse == "1":  # let the session go back to the pool
                    deadline = time.monotonic() + 5
                    while not hub.source_pool.session_count() and time.monotonic() < deadline:
                        time.sleep(0.02)
                assert hub.source_pool.session_count() == int(reuse)
                return client.get("/p/a/api/nodes/report/data").json()["rows"][0]

            assert who() == [names[0], "on"] == who()
            path.write_text(urls[1])
            assert who() == [names[1], "on"]
            for content, said in (("", "is empty"), ("nonsense", "is malformed"), (None, "is missing")):
                path.write_text(content) if content is not None else path.unlink()
                got = who()
                assert said in got and "operator" in got  # no reading on with the last login
                assert hub.source_pool.session_count() == 0
            path.write_text(urls[0].replace("pw-", "wrong-"))
            assert "wrong-" not in who() and hub.source_pool.session_count() == 0
            path.write_text(urls[0])
            assert who() == [names[0], "on"]
            assert client.delete(f"{ADMIN}/{rid}/grants/a").status_code == 200
            assert hub.source_pool.session_count() == 0
            assert not run(client, "select 1 as x")["ok"]
    finally:
        sql(*(f"drop role if exists {n}" for n in names))
