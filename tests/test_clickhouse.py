"""ClickHouse: a hub connection, a `publish` destination and an attach
connector. What the server does is tested on a real one
(EXUVIA_TEST_CLICKHOUSE_URL): its Arrow output and its partition commands
are what this code is about. EXUVIA_TEST_CLICKHOUSE_KEEPER=1 adds replicated
tables, for a server that has a Keeper: without one, an insert into them
never ends."""

import datetime as dt
import json
import os
import uuid
from decimal import Decimal

import pyarrow as pa
import pytest
from fastapi.testclient import TestClient

from exuvia import attach, clickhouse, credfiles, destinations, sources
from exuvia.connectors import clickhouse as connector
from exuvia.executor import ExecRequest
from exuvia.server import create_hub_app
from tests.test_publish import days, log, make, run as run_nodes
from tests.test_sources import ADMIN, create, run

URL = os.environ.get("EXUVIA_TEST_CLICKHOUSE_URL", "")
live = pytest.mark.skipif(not URL, reason="needs EXUVIA_TEST_CLICKHOUSE_URL")


# -- the login -----------------------------------------------------------------
def test_a_login_is_one_http_url():
    assert clickhouse.parse("https://etl:p%40ss%2Fw@ch.example/analytics") == {
        "host": "ch.example", "port": 8443, "interface": "https", "username": "etl", "password": "p@ss/w",
        "database": "analytics"}
    plain = clickhouse.parse("http://ch:18123")
    assert (plain["port"], plain["username"], plain["password"], plain["database"]) == (18123, "default", "", None)
    for bad in ("", "clickhouse://u:pw-marker@h/db", "https://", "https://u:pw-marker/x@h:8443/db",
                "https://u:pw-marker@h/a/b", "https://u:pw-marker@h/db?secure=1", "https://u:pw-marker@h/d b"):
        with pytest.raises(ValueError, match="percent-encoded") as e:
            clickhouse.parse(bad)
        assert "pw-marker" not in str(e.value)


def test_a_connection_takes_a_url_or_a_file(tmp_path, monkeypatch):
    path = tmp_path / "ch"
    path.write_text("https://reader:pw-marker@ch.example/db\n")
    assert credfiles.read({"ch": path}, "ch", "clickhouse") == "https://reader:pw-marker@ch.example/db"
    path.write_text("ch.example reader pw-marker")
    with pytest.raises(credfiles.CredentialFileError, match="one ClickHouse URL") as e:
        credfiles.read({"ch": path}, "ch", "clickhouse")
    assert "pw-marker" not in str(e.value)
    with TestClient(create_hub_app(tmp_path / "hub")) as client:
        bad = client.post(ADMIN, json={"name": "warehouse", "kind": "clickhouse", "value": "ch.example:9000"})
        assert bad.status_code == 400 and "https://user:password@host:8443/database" in bad.json()["detail"]
        create(client, {"kind": "clickhouse", "value": "https://reader:pw-marker@ch.example/db"})


def test_a_destination_needs_a_url():
    with pytest.raises(destinations.DestinationError, match="needs `url`") as e:
        destinations.open_destination("wh", {"kind": "clickhouse", "url": "clickhouse://u:pw-marker@h"})
    assert "pw-marker" not in str(e.value)


# -- types ---------------------------------------------------------------------
def test_types_arrow_would_change_are_converted():
    def to(kind):
        return clickhouse.arrow_type(kind, [])

    for same in ("Int8", "UInt64", "Decimal(38, 10)", "String", "Date32", "DateTime64(6, 'UTC')", "Bool",
                 "Nullable(Float64)", "Array(Nullable(Int32))", "Map(String, Int8)", "Tuple(a Int8, b String)"):
        assert to(same) == same
    assert to("DateTime") == "DateTime64(0)" and to("DateTime('UTC')") == "DateTime64(0, 'UTC')"
    assert to("LowCardinality(Nullable(FixedString(2)))") == "Nullable(String)"
    assert to("Nullable(Nothing)") == "Nullable(String)" == to("Dynamic") == to("Variant(Int8, String)")
    # Names and Enum values that look like types, and brackets inside quotes.
    assert to("Array(Enum8('a, (b' = 1, 'it\\'s )' = 2))") == "Array(String)"
    assert to("Tuple(\n    DateTime DateTime,\n    `x, DateTime` Array(IPv4))") == (
        "Tuple(DateTime DateTime64(0), `x, DateTime` Array(String))")
    assert to("Tuple(DateTime, UUID)") == "Tuple(DateTime64(0), String)"
    assert to("SimpleAggregateFunction(max, DateTime)") == "DateTime64(0)"
    wide = []
    assert clickhouse.arrow_type("Map(String, Array(Decimal(76, 2)))", wide) == "Map(String, Array(String))"
    assert wide == ["Decimal(76, 2)"]
    with pytest.raises(clickhouse.NoArrowType):
        to("Array(AggregateFunction(uniq, String))")


def test_the_server_names_the_error_and_nothing_else():
    e = Exception("Received ClickHouse exception, code: 60, server response: Code: 60. DB::Exception: Table "
                  "secret.salaries does not exist. (UNKNOWN_TABLE) (for url http://ch.internal:8123)")
    out = sources._error_result("clickhouse", e)["error"]
    assert "(UNKNOWN_TABLE, code 60)" in out and "salaries" not in out and "ch.internal" not in out
    assert "(" not in sources._error_result("clickhouse", Exception("cannot reach ch.internal"))["error"]


# -- attach --------------------------------------------------------------------
def test_attach_keeps_the_password_out_of_the_sql(monkeypatch):
    ran = []

    class Con:
        def execute(self, sql, params=None):
            ran.append((sql, params))

    monkeypatch.setattr(connector, "ensure_extension", lambda con, name, repo: ran.append((name, repo)))
    with pytest.raises(attach.AttachError, match="CLICKHOUSE_HOST"):
        connector._attach(Con(), "ch", env={})
    for name, value in (("PORT", "8443; drop"), ("SECURE", "maybe")):
        with pytest.raises(attach.AttachError, match=f"CLICKHOUSE_{name}"):
            connector._attach(Con(), "ch", env={"CLICKHOUSE_HOST": "h", f"CLICKHOUSE_{name}": value})
    assert not ran
    monkeypatch.setenv("CLICKHOUSE_HOST", "ch.example")
    monkeypatch.setenv("CLICKHOUSE_PASSWORD", "pw'marker")
    attach.load("clickhouse").attach(Con(), "ch")
    assert ran[0] == ("clickhouse_scanner", "community")
    assert "PORT 9440, SECURE true" in ran[1][0] and "marker" not in ran[1][0]
    assert ran[1][1] == {"host": "ch.example", "user": "default", "password": "pw'marker"}
    assert "READ_ONLY" in ran[2][0]
    ran.clear()
    connector._attach(Con(), "ch", env={"CLICKHOUSE_HOST": "h", "CLICKHOUSE_SECURE": "false"})
    assert "PORT 9000, SECURE false" in ran[1][0]


# -- a real server ---------------------------------------------------------------
@pytest.fixture
def ch():
    """A client, and a database of this test's own."""
    if not URL:
        pytest.skip("needs EXUVIA_TEST_CLICKHOUSE_URL")
    client = clickhouse.connect(URL, 60, {})
    client.db = f"t_{uuid.uuid4().hex[:10]}"
    client.command(f"create database {client.db}")
    yield client
    client.command(f"drop database if exists {client.db} sync")
    client.close()


def read(tmp_path, sql, url=URL):
    (tmp_path / "q.sql").write_text("-- connection: warehouse\n" + sql)
    req = ExecRequest("test", "q", "sql", "q.sql", tmp_path, tmp_path / "out")
    notes = []
    return sources.read_source(lambda name: ("clickhouse", url), "warehouse", req, notes.append), notes


def stored(result, columns="*"):
    import duckdb

    assert result.ok, result.error
    con = duckdb.connect()
    con.execute("set timezone='UTC'")
    rel = con.sql(f"select {columns} from '{result.artifact_path}'")
    return dict(zip(rel.columns, map(str, rel.types), strict=True)), rel.fetchall()


@live
def test_live_hub_connection(tmp_path):
    import pyarrow.parquet as pq

    with TestClient(create_hub_app(tmp_path)) as client:
        client.post("/api/projects", json={"id": "a"})
        rid = create(client, {"kind": "clickhouse", "value": URL})
        grant = f"{ADMIN}/{rid}/grants/a"
        assert not run(client, "select 1 as i")["ok"]
        assert client.put(grant).status_code == 200
        ws = client.app.state.hub._ctxs["a"].ws

        def last():
            return pq.read_table(ws.project.root / ws.store.last_success("report", "")["artifact_path"])

        assert run(client, "select number + 1 as i, getSetting('readonly') as ro from numbers(250000)")["ok"]
        assert last().num_rows == 250000 and set(last()["ro"].to_pylist()) == {2}
        assert run(client, "select 1 as i, 'x' as s where 0")["ok"]
        assert last().num_rows == 0 and last().column_names == ["i", "s"]
        out = json.dumps(run(client, "select * from no_such_table"))
        assert "UNKNOWN_TABLE" in out and "no_such_table" not in out.split("UNKNOWN_TABLE")[0].split("read failed")[-1]
        assert client.delete(grant).status_code == 200
        assert not run(client, "select 1 as i")["ok"]


@live
def test_live_values_survive_the_read(tmp_path):
    result, notes = read(tmp_path, """
        select toDateTime('2026-01-02 03:04:05', 'America/New_York') as at,
          [toDateTime('2026-01-02 03:04:05', 'UTC')] as ats,
          toDate('2026-01-02') as day, CAST('paid', 'Enum8(\\'paid\\' = 7)') as state,
          toUUID('61f0c404-5cb3-11e7-907b-a6006ad3dba0') as id, toIPv4('1.2.3.4') as ip, toIPv6('::1') as ip6,
          toFixedString('de', 2) as country, toLowCardinality('eu') as region, NULL as nothing,
          '{"a": 1}'::JSON as doc, 1::Dynamic as dyn, toUInt64('18446744073709551615') as big,
          toDecimal128('1234567890.123456', 6) as amount, toInt256('-170141183460469231731687303715884105729') as wide
    """)
    types, [row] = stored(result)
    got = dict(zip(types, row, strict=True))
    utc = dt.timezone.utc
    assert got["at"] == dt.datetime(2026, 1, 2, 8, 4, 5, tzinfo=utc) and types["at"].startswith("TIMESTAMP")
    assert got["ats"] == [dt.datetime(2026, 1, 2, 3, 4, 5, tzinfo=utc)]
    assert got["day"] == dt.date(2026, 1, 2) and got["state"] == "paid"
    assert (got["id"], got["ip"], got["ip6"]) == ("61f0c404-5cb3-11e7-907b-a6006ad3dba0", "1.2.3.4", "::1")
    assert (got["country"], got["region"], got["nothing"]) == ("de", "eu", None)
    assert json.loads(got["doc"]) in ({"a": 1}, {"a": "1"}) and got["dyn"] == "1"
    assert got["big"] == 18446744073709551615 and got["amount"] == Decimal("1234567890.123456")
    assert got["wide"] == "-170141183460469231731687303715884105729"
    assert len(notes) == 1 and "column wide is Int256" in notes[0]
    result, _ = read(tmp_path, "select toDateTime64('2026-01-02 03:04:05.123456789', 9, 'UTC') as ns")
    assert "123456789" in stored(result, "ns::varchar")[1][0][0]


@live
def test_live_order_is_kept_with_a_conversion(tmp_path):
    result, _ = read(tmp_path, "select toDateTime(number, 'UTC') as at, number as n from numbers(200000) order by n desc")
    _, rows = stored(result)
    assert [r[1] for r in rows] == list(range(199999, -1, -1))


@live
def test_live_reads_that_must_fail(tmp_path):
    # The server has answered "200 OK" and sent rows when this query fails.
    result, _ = read(tmp_path, "select number, throwIf(number = 9000000) as x from numbers(20000000)")
    assert not result.ok and "part-way" in result.error
    result, _ = read(tmp_path, "select 'a' as ok, unhex('ff00') as raw")
    assert not result.ok and "Column raw" in result.error and "hex()" in result.error
    result, _ = read(tmp_path, "select sumState(number) as s from numbers(3)")
    assert not result.ok and "Column s is an unfinished aggregate" in result.error
    # A query can't give itself the right to write.
    result, _ = read(tmp_path, "select getSetting('readonly') as ro settings readonly = 0")
    assert not result.ok or stored(result)[1] == [(2,)]
    result, _ = read(tmp_path, "select 1 as i", URL.replace("@", "wrong@", 1))
    assert not result.ok and "code " in result.error and "wrong" not in result.error


@live
def test_live_an_account_that_may_not_change_settings(tmp_path, ch):
    user = f"{ch.db}_reader"
    ch.command(f"create user {user} identified by 'pw' settings readonly = 1")
    try:
        ch.command(f"grant select on {ch.db}.* to {user}")
        parts = clickhouse.parse(URL)
        url = f"{parts['interface']}://{user}:pw@{parts['host']}:{parts['port']}"
        result, _ = read(tmp_path, "select toDateTime(0, 'UTC') as at, getSetting('readonly') as ro", url)
        assert stored(result)[1] == [(dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc), 1)]
    finally:
        ch.command(f"drop user {user}")


def rows(ch, table, columns="*"):
    return ch.query(f"select {columns} from {ch.db}.{table} order by all").result_rows


def leftovers(ch):
    return ch.query(f"select name from system.tables where database = '{ch.db}' and name like '%exuvia%'").result_rows


@live
def test_live_partitions_and_whole_tables(tmp_path, ch, monkeypatch):
    monkeypatch.setenv(destinations.ENV, json.dumps({"wh": {"kind": "clickhouse", "url": "${EXUVIA_TEST_WH}"}}))
    monkeypatch.setenv("EXUVIA_TEST_WH", URL)
    root = tmp_path / "p"
    ws = make(root, {}, target=f"wh:{ch.db}.prices", summary=f"wh:{ch.db}.summary")
    run_nodes(ws, ["prices", "summary"])
    assert "published to" in log(ws), log(ws)
    first, second = dt.date(2026, 3, 2), dt.date(2026, 3, 3)
    assert rows(ch, "prices") == [(first, "A", 10.0), (first, "B", 11.0)]
    made = ch.query(f"select partition_key from system.tables where database = '{ch.db}' and name = 'prices'")
    assert made.result_rows == [("date",)]
    # History another loader wrote stays; a correction and a new column go through.
    ch.command(f"insert into {ch.db}.prices values ('2020-01-01', 'OLD', 1)")
    days(root, [["2026-03-02", 50], ["2026-03-03", 20]])
    (root / "data" / "extra.json").write_text(json.dumps("n"))
    run_nodes(ws, ["prices", "summary"])
    assert rows(ch, "prices") == [
        (dt.date(2020, 1, 1), "OLD", 1.0, None),
        (first, "A", 50.0, "n"), (first, "B", 51.0, "n"), (second, "A", 20.0, "n"), (second, "B", 21.0, "n")]
    assert rows(ch, "summary") == [("A", 70.0), ("B", 72.0)]
    # A full refresh without the first day: nothing to write, one partition to drop.
    days(root, [["2026-03-03", 20]])
    run_nodes(ws, full_refresh={"prices"})
    assert "dropped 1 it no longer holds" in log(ws)
    assert [r[0] for r in rows(ch, "prices")] == [dt.date(2020, 1, 1), second, second]
    assert ws.publish_status("prices")["status"][0]["commit_id"]
    assert not leftovers(ch)


def send(ch, table, data, column=None, values=None):
    dest = destinations.open_destination("wh", {"kind": "clickhouse", "url": URL})
    try:
        return dest.publish(f"{ch.db}.{table}", data.schema, column, values, iter([data]))
    finally:
        assert not leftovers(ch)


ENGINES = ["ReplacingMergeTree"]
if os.environ.get("EXUVIA_TEST_CLICKHOUSE_KEEPER"):  # a server with (or as) a Keeper
    ENGINES.append("ReplicatedMergeTree('/exuvia/{database}', 'r1')")


@live
@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("by", ["partition by toYYYYMM(day)", "partition by (toYear(day), id % 2)", ""])
def test_live_a_table_partitioned_another_way(ch, engine, by):
    """Its other rows in the partitions that are replaced go along."""
    ch.command(
        f"create table {ch.db}.t (day Date, id Int32, v LowCardinality(String), twice Int64 materialized id * 2, "
        f"index i v type bloom_filter granularity 1) engine = {engine} {by} "
        "order by (day, id) primary key day settings index_granularity = 1024")
    d = [dt.date(2026, 1, 1), dt.date(2026, 1, 2), dt.date(2026, 2, 1)]
    ch.command(f"insert into {ch.db}.t (day, id, v) values "
               "('2026-01-01', 1, 'a'), ('2026-01-01', 2, 'b'), ('2026-01-02', 1, 'c'), ('2026-02-01', 1, 'd')")
    new = pa.table({"day": [d[0]], "id": pa.array([9], pa.int64()), "v": ["new"]})
    assert send(ch, "t", new, "day", ["2026-01-01"])
    assert rows(ch, "t", "day, id, v, twice") == [(d[0], 9, "new", 18), (d[1], 1, "c", 2), (d[2], 1, "d", 2)]
    assert send(ch, "t", new.slice(0, 0), "day", ["2026-02-01", "2031-01-01"])  # only one to drop
    assert rows(ch, "t", "day, id") == [(d[0], 9), (d[1], 1)]
    assert send(ch, "t", new)  # the whole table
    assert rows(ch, "t", "day, id") == [(d[0], 9)]
    send(ch, "t", new.slice(0, 0))
    assert rows(ch, "t", "day, id") == []


@live
def test_live_what_a_table_cannot_hold_fails_and_changes_nothing(ch):
    ch.command(f"create table {ch.db}.t (id Int32, name String) engine = MergeTree order by id")
    ch.command(f"insert into {ch.db}.t values (1, 'a')")
    for bad, said in (
        (pa.table({"id": [5_000_000_000], "name": ["x"]}), "safely converted"),
        (pa.table({"id": [1], "name": pa.array([None], pa.string())}), "NULL"),
        (pa.table({"id": ["x"], "name": ["x"]}), "parse"),
    ):
        with pytest.raises(Exception, match=said):
            send(ch, "t", bad)
        assert rows(ch, "t") == [(1, "a")]
    ch.command(f"create view {ch.db}.v as select 1 as id")
    with pytest.raises(destinations.DestinationError, match="is a View table"):
        send(ch, "v", pa.table({"id": [1]}))


@live
def test_live_a_lagging_replica_replaces_nothing(ch, monkeypatch):
    """Rows that were prepared but don't show yet must not look like
    partitions to drop."""
    data = pa.table({"p": ["a", "b"], "v": [1, 2]})
    send(ch, "t", data, "p", ["a", "b"])
    insert = destinations.ClickHouseDestination._insert
    monkeypatch.setattr(destinations.ClickHouseDestination, "_insert",
                        staticmethod(lambda *a: insert(*a[:-1], iter(())) + 2))
    with pytest.raises(RuntimeError, match="2 rows were prepared and the server shows 0"):
        send(ch, "t", data, "p", ["a", "b"])
    assert rows(ch, "t") == [("a", 1), ("b", 2)]


@live
def test_live_every_type_a_node_returns(ch):
    import duckdb

    data = duckdb.sql("""
        select true as b, 1::utinyint as u8, 18446744073709551615::ubigint::hugeint::decimal(38, 0) as big,
          1.5::float as f, 1.25::decimal(10, 2) as amount, date '1950-01-02' as day, time '12:34:56' as t,
          timestamp '2026-01-02 03:04:05.123456' as at, timestamptz '2026-01-02 03:04:05+05:30' as tz,
          'it''s \\ x' as "odd `name", [1, null] as l, {'a': 1, 'b': [{'c': 'x'}]} as s, map {'k': 1} as m,
          'x'::blob as raw, '61f0c404-5cb3-11e7-907b-a6006ad3dba0'::uuid as id, null as nothing
    """).to_arrow_table()
    both = pa.concat_tables([data, pa.table([pa.nulls(1, f.type) for f in data.schema], schema=data.schema)])
    send(ch, "t", both)
    got = ch.query(f"select * from {ch.db}.t order by isNull(b)")
    row, empty = (dict(zip(got.column_names, r, strict=True)) for r in got.result_rows)
    assert row["b"] is True and row["u8"] == 1 and row["big"] == 18446744073709551615 and row["f"] == 1.5
    assert row["amount"] == Decimal("1.25") and row["day"] == dt.date(1950, 1, 2) and row["t"].startswith("12:34:56")
    assert row["odd `name"] == "it's \\ x" and list(row["l"]) == [1, None]
    assert row["s"] == {"a": 1, "b": [{"c": "x"}]} and row["m"] == {"k": 1} and row["nothing"] is None
    at = ch.query(f"select toString(at), toString(tz) from {ch.db}.t where b").result_rows
    assert at == [("2026-01-02 03:04:05.123456", "2026-01-01 21:34:05.000000")]
    assert {k for k, v in empty.items() if v is not None} == {"l", "s", "m"}  # empty: they can't be null
    assert send(ch, "t", both) and rows(ch, "t", "count()") == [(2,)]


@live
@pytest.mark.parametrize("kind, values", [
    ("integer", ["1", "2"]), ("varchar", ["it's", "a\\b"]), ("date", ["2026-01-01", "1950-06-01"]),
    ("timestamp", ["2026-01-01 00:00:00", "2026-01-01 01:02:03.5"]), ("boolean", ["true", "false"]),
    ("timestamptz", ["2026-01-01 00:00:00+00", "2026-01-01 05:30:00+05:30"]),
    ("decimal(10,2)", ["1.50", "2.00"]), ("double", ["1.0", "2.5"]),
])
def test_live_partition_values_of_each_type(ch, kind, values):
    import duckdb

    def data(vals, v):
        listed = ", ".join("('" + x.replace("'", "''") + "')" for x in vals)
        return duckdb.sql(f"select x::{kind} as p, {v} as v from (values {listed}) t(x)").to_arrow_table()

    expected = 1 if kind == "timestamptz" else 2  # the same instant twice
    send(ch, "t", data(values, 1), "p", values)
    assert rows(ch, "t", "count(), sum(v)") == [(2, 2)]
    send(ch, "t", data(values[:1], 5), "p", values[:1])
    assert rows(ch, "t", "uniqExact(p)") == [(expected,)]
    assert rows(ch, "t", "sum(v)") == [(5 if expected == 1 else 6,)]


@live
def test_live_many_partitions_and_batches(ch):
    n, size = 1200, 3
    first = dt.date(2020, 1, 1)
    batch = pa.table({"day": [first + dt.timedelta(days=i % n) for i in range(n * size)], "v": [1] * (n * size)})
    dest = destinations.open_destination("wh", {"kind": "clickhouse", "url": URL})
    # Two batches with the same rows are two batches.
    dest.publish(f"{ch.db}.t", batch.schema, "day", [str(first + dt.timedelta(days=i)) for i in range(n)],
                 iter([batch, batch]))
    assert rows(ch, "t", "count(), uniqExact(day)") == [(2 * n * size, n)]
