"""publish="<destination>:<table>" (#463): a node's output written to an
Iceberg table or a Postgres table after each run that stores it. Only the
partitions whose rows changed are sent; partitions the node never wrote are
left alone; a failed publish leaves the run a success and is reported."""

import asyncio
import json
import os
import textwrap
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from exuvia import destinations, project as project_mod
from exuvia.workspace import Workspace

PG_URL = os.environ.get("EXUVIA_TEST_POSTGRES_URL", "")

# data/days.json: [[date, px], ...], the rows each run returns (as of then).
PRICES = '''
    import json
    import exuvia

    @exuvia.node(partition_by="date", key=["date", "ticker"], publish="TARGET")
    def prices():
        import pandas as pd
        rows = []
        for day, px in json.load(open("data/days.json")):
            rows += [{"date": pd.Timestamp(day).date(), "ticker": t, "px": float(px + i)} for i, t in enumerate("AB")]
        df = pd.DataFrame(rows)
        try:
            extra = json.load(open("data/extra.json"))
        except FileNotFoundError:
            extra = None
        if extra:
            df["note"] = extra
        return df
'''
SUMMARY = '''
    import exuvia

    @exuvia.node(publish="TARGET")
    def summary(prices):
        return prices.groupby("ticker", as_index=False)["px"].sum()
'''


def write(root: Path, rel: str, body: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")


def days(root: Path, rows: list) -> None:
    (root / "data" / "days.json").write_text(json.dumps(rows))


def make(root: Path, config: dict, target: str = "lake:options.prices", summary: str | None = None) -> Workspace:
    root.mkdir(parents=True, exist_ok=True)
    (root / "exuvia.json").write_text(json.dumps(config), encoding="utf-8")
    write(root, "nodes/prices.py", PRICES.replace("TARGET", target))
    if summary:
        write(root, "nodes/summary.py", SUMMARY.replace("TARGET", summary))
    (root / "data").mkdir(exist_ok=True)
    days(root, [["2026-03-02", 10]])
    return Workspace(root)


def run(ws, targets=("prices",), **kw):
    async def main():
        ws.bus.bind(asyncio.get_running_loop())
        res = await ws.run(list(targets), force=set(targets), **kw)
        for _ in range(200):  # let cascades finish
            pending = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
            if not pending:
                break
            await asyncio.gather(*pending, return_exceptions=True)
        return res

    finals = asyncio.run(main())
    for name in targets:
        assert finals[name]["status"] == "success", finals[name]["error"]
    return finals


def log(ws, name="prices"):
    return ws.store.last_success(name)["log"]


# -- parsing -------------------------------------------------------------------
def test_publish_targets_are_checked():
    assert destinations.check_target(" lake:options.ohlc ") == "lake:options.ohlc"
    assert destinations.check_target("wh:sales") == "wh:sales"
    for bad in ("lake", "lake:", ":t", "lake:a.b.c.d", "la ke:t", "lake:1t", 3):
        with pytest.raises(ValueError, match="publish"):
            destinations.check_target(bad)


def test_a_node_that_splits_its_output_by_params_cannot_publish(tmp_path):
    p = tmp_path / "nodes" / "n.py"
    write(tmp_path, "nodes/n.py", '''
        import exuvia

        @exuvia.node(params=["as_of"], publish="lake:a.b")
        def n():
            return None
    ''')
    assert "Partition it" in (project_mod.parse_node(p, tmp_path).parse_error or "")
    write(tmp_path, "nodes/n.sql", "-- publish: lake:a.b\n-- partition_by: date\nselect current_date as date\n")
    assert project_mod.parse_node(tmp_path / "nodes" / "n.sql", tmp_path).publish == "lake:a.b"


# -- where destinations come from ----------------------------------------------
def test_project_destinations_fill_in_project_variables(monkeypatch):
    monkeypatch.delenv(destinations.ENV, raising=False)
    cfg = {"destinations": {"lake": {"kind": "iceberg", "uri": "https://cat/${CAT}", "token": "${TOKEN}"}}}
    spec = destinations.resolve(cfg, "lake", "p1", {"CAT": "v1", "TOKEN": "s3cret"})
    assert spec == {"kind": "iceberg", "uri": "https://cat/v1", "token": "s3cret"}
    with pytest.raises(destinations.DestinationError, match=r"\$\{TOKEN\} is not set"):
        destinations.resolve(cfg, "lake", "p1", {"CAT": "v1"})
    with pytest.raises(destinations.DestinationError, match="no destination named wh .set up: lake"):
        destinations.resolve(cfg, "wh", "p1", {})
    with pytest.raises(destinations.DestinationError, match="kinds are"):
        destinations.resolve({"destinations": {"x": {"kind": "snowflake"}}}, "x", "p1", {})


def test_server_destinations_read_only_exuvia_variables(monkeypatch):
    monkeypatch.setenv(destinations.ENV, json.dumps({
        "lake": {"kind": "iceberg", "uri": "u", "token": "${EXUVIA_LAKE_TOKEN}"},
        "leaky": {"kind": "iceberg", "uri": "u", "token": "${HOME}"},
        "theirs": {"kind": "postgres", "url": "postgresql://x/y", "projects": ["other"]},
    }))
    monkeypatch.setenv("EXUVIA_LAKE_TOKEN", "tok")
    assert destinations.resolve({}, "lake", "p1", {})["token"] == "tok"
    with pytest.raises(destinations.DestinationError, match="only EXUVIA_"):
        destinations.resolve({}, "leaky", "p1", {})
    with pytest.raises(destinations.DestinationError, match="not open to this project"):
        destinations.resolve({}, "theirs", "p1", {})
    assert destinations.resolve({}, "theirs", "other", {})["url"] == "postgresql://x/y"
    # A project's own destination of the same name wins, and its settings stay its own.
    own = {"destinations": {"lake": {"kind": "postgres", "url": "postgresql://mine/db"}}}
    assert destinations.resolve(own, "lake", "p1", {})["kind"] == "postgres"
    assert destinations.describe({}, "lake", "p1") == {"name": "lake", "kind": "iceberg", "from": "server"}
    assert destinations.describe({}, "theirs", "p1") is None
    monkeypatch.setenv(destinations.ENV, "[1]")
    with pytest.raises(destinations.DestinationError, match="JSON object"):
        destinations.resolve({}, "lake", "p1", {})


# -- Iceberg -------------------------------------------------------------------
@pytest.fixture
def iceberg(tmp_path):
    pytest.importorskip("pyiceberg")
    pytest.importorskip("sqlalchemy")
    cat = tmp_path / "catalog"
    cat.mkdir()
    spec = {"kind": "iceberg", "type": "sql", "uri": f"sqlite:///{cat}/catalog.db", "warehouse": f"file://{cat}/wh"}
    return spec


def ice_rows(spec, table="options.prices", name="lake"):
    from pyiceberg.catalog import load_catalog

    cat = load_catalog(name, **{k: v for k, v in spec.items() if k != "kind"})
    tbl = cat.load_table(tuple(table.split(".")))
    rows = tbl.scan().to_arrow().to_pylist()
    return sorted(rows, key=lambda r: tuple(str(v) for v in r.values())), tbl


def test_iceberg_partitions_publish_once_and_corrections_replace_them(tmp_path, iceberg):
    root = tmp_path / "p"
    ws = make(root, {"destinations": {"lake": iceberg}})
    run(ws)
    rows, tbl = ice_rows(iceberg)
    assert [(str(r["date"]), r["ticker"], r["px"]) for r in rows] == [("2026-03-02", "A", 10.0), ("2026-03-02", "B", 11.0)]
    assert "published to lake:options.prices: 1 partition(s) (2026-03-02), 2 rows" in log(ws)
    assert [f.name for f in tbl.spec().fields] == ["date"]  # partitioned like the node

    days(root, [["2026-03-02", 10], ["2026-03-03", 20]])  # yesterday again, unchanged, and today
    run(ws)
    assert "1 partition(s) (2026-03-03), 2 rows" in log(ws)
    assert len(ice_rows(iceberg)[0]) == 4

    days(root, [["2026-03-02", 99]])  # a correction to the first day only
    run(ws)
    rows, _ = ice_rows(iceberg)
    assert [r["px"] for r in rows if str(r["date"]) == "2026-03-02"] == [99.0, 100.0]
    assert [r["px"] for r in rows if str(r["date"]) == "2026-03-03"] == [20.0, 21.0]

    run(ws)  # nothing changed: no partition written, nothing sent
    assert "no partition changed" in log(ws) and "already has this output" in log(ws)
    st = ws.publish_status("prices")
    assert st["destination"] == {"name": "lake", "kind": "iceberg", "from": "project"}
    assert st["status"][0]["ok"] and st["status"][0]["partitions"] == 2 and st["status"][0]["commit_id"]


def test_iceberg_tables_are_made_without_a_staged_create(tmp_path, iceberg, monkeypatch):
    """Not every REST catalog (R2 Data Catalog among them, as far as its docs
    say) offers a staged create: a new table is a plain create, then its
    partition spec."""
    from pyiceberg.catalog.sql import SqlCatalog

    def refuse(*_a, **_k):
        raise AssertionError("staged create used")

    monkeypatch.setattr(SqlCatalog, "create_table_transaction", refuse)
    ws = make(tmp_path / "p", {"destinations": {"lake": iceberg}})
    run(ws)
    rows, tbl = ice_rows(iceberg)
    assert len(rows) == 2 and [f.name for f in tbl.spec().fields] == ["date"]


def test_iceberg_tables_with_required_columns(tmp_path, iceberg):
    """A table another engine made, with required columns (Cloudflare
    Pipelines makes them so): rows with a value in each are accepted; rows
    without one fail the publish, naming the column, and change nothing."""
    import pyarrow as pa
    from pyiceberg.catalog import load_catalog
    from pyiceberg.schema import Schema
    from pyiceberg.types import DoubleType, NestedField, StringType

    cat = load_catalog("lake", **{k: v for k, v in iceberg.items() if k != "kind"})
    cat.create_namespace("options")
    cat.create_table(("options", "q"), schema=Schema(
        NestedField(1, "id", StringType(), required=True),
        NestedField(2, "v", DoubleType(), required=True),
        NestedField(3, "note", StringType(), required=False),
    ))
    dest = destinations.open_destination("lake", iceberg)
    ok = pa.table({"id": ["a", "b"], "v": [1.0, 2.0], "note": [None, "x"]})
    assert dest.publish("options.q", ok.schema, "id", ["a", "b"], iter([ok]))
    assert cat.load_table(("options", "q")).scan().to_arrow().num_rows == 2
    bad = pa.table({"id": ["c"], "v": pa.array([None], pa.float64()), "note": ["y"]})
    with pytest.raises(destinations.DestinationError, match="requires a value in v"):
        dest.publish("options.q", bad.schema, "id", ["c"], iter([bad]))
    assert cat.load_table(("options", "q")).scan().to_arrow().num_rows == 2


def test_iceberg_tables_partitioned_by_a_transform(tmp_path, iceberg):
    """A table partitioned by day of a required timestamp (as Cloudflare
    Pipelines makes them): replacing an id rewrites the files that hold it, in
    whatever day they are, and leaves the other ids. An output without a
    column the table requires fails, naming it."""
    import datetime as dt

    import pyarrow as pa
    from pyiceberg.catalog import load_catalog
    from pyiceberg.partitioning import PartitionField, PartitionSpec
    from pyiceberg.schema import Schema
    from pyiceberg.transforms import DayTransform
    from pyiceberg.types import DoubleType, NestedField, StringType, TimestampType

    cat = load_catalog("lake", **{k: v for k, v in iceberg.items() if k != "kind"})
    cat.create_namespace("options")
    tbl = cat.create_table(
        ("options", "t"),
        schema=Schema(
            NestedField(1, "__ingest_ts", TimestampType(), required=True),
            NestedField(2, "id", StringType(), required=True),
            NestedField(3, "v", DoubleType(), required=True),
        ),
        partition_spec=PartitionSpec(PartitionField(1, 1000, DayTransform(), "day")),
    )
    old = [(dt.datetime(2026, 1, d), i, float(d)) for d in (1, 2) for i in ("a", "b")]
    tbl.append(pa.Table.from_pylist(
        [{"__ingest_ts": t, "id": i, "v": v} for t, i, v in old], schema=tbl.schema().as_arrow(),
    ))
    dest = destinations.open_destination("lake", iceberg)
    new = pa.table({"__ingest_ts": pa.array([dt.datetime(2026, 1, 3)], pa.timestamp("ns")), "id": ["a"], "v": [9.0]})
    assert dest.publish("options.t", new.schema, "id", ["a"], iter([new]))
    rows = sorted((r["id"], r["v"]) for r in cat.load_table(("options", "t")).scan().to_arrow().to_pylist())
    assert rows == [("a", 9.0), ("b", 1.0), ("b", 2.0)]

    lacking = pa.table({"id": ["b"], "v": [3.0]})
    with pytest.raises(destinations.DestinationError, match="requires __ingest_ts, which the output has no column for"):
        dest.publish("options.t", lacking.schema, "id", ["b"], iter([lacking]))
    assert cat.load_table(("options", "t")).scan().to_arrow().num_rows == 3


def test_iceberg_leaves_partitions_it_never_wrote(tmp_path, iceberg):
    import datetime as dt

    import pyarrow as pa
    from pyiceberg.catalog import load_catalog

    cat = load_catalog("lake", **{k: v for k, v in iceberg.items() if k != "kind"})
    cat.create_namespace(("options",))
    old = pa.table({"date": [dt.date(2020, 1, 1)], "ticker": ["OLD"], "px": [1.0]})
    cat.create_table(("options", "prices"), schema=old.schema).append(old)  # history another loader wrote

    root = tmp_path / "p"
    ws = make(root, {"destinations": {"lake": iceberg}})
    run(ws)
    days(root, [["2026-03-03", 5]])
    run(ws, full_refresh={"prices"})  # 2026-03-02 is no longer in the output
    rows, _ = ice_rows(iceberg)
    assert [(str(r["date"]), r["ticker"]) for r in rows] == [("2020-01-01", "OLD"), ("2026-03-03", "A"), ("2026-03-03", "B")]
    assert "dropped 1 it no longer holds" in log(ws)


def test_iceberg_whole_table_and_new_columns(tmp_path, iceberg):
    root = tmp_path / "p"
    ws = make(root, {"destinations": {"lake": iceberg}}, summary="lake:options.summary")
    run(ws, ["prices", "summary"])
    rows, _ = ice_rows(iceberg, "options.summary")
    assert rows == [{"ticker": "A", "px": 10.0}, {"ticker": "B", "px": 11.0}]
    assert "published to lake:options.summary: the whole table, 2 rows" in log(ws, "summary")

    (root / "data" / "extra.json").write_text(json.dumps("late"))
    days(root, [["2026-03-02", 30]])
    run(ws, ["prices", "summary"])
    rows, tbl = ice_rows(iceberg, "options.summary")
    assert rows == [{"ticker": "A", "px": 30.0}, {"ticker": "B", "px": 31.0}]  # replaced, not appended
    prices, ptbl = ice_rows(iceberg)
    assert "note" in ptbl.schema().column_names and {r["note"] for r in prices} == {"late"}


def test_publish_failure_keeps_the_run_and_is_reported(tmp_path, iceberg, monkeypatch):
    sent = []
    monkeypatch.setattr("exuvia.workspace.send", lambda url, body: sent.append((url, body)))
    root = tmp_path / "p"
    ws = make(root, {"failure_webhook": {"url": "https://hooks.example/x", "triggers": "all"}}, target="nowhere:a.b")
    run(ws)  # the run itself succeeds: its output is stored
    assert "publishing to nowhere:a.b failed: DestinationError: no destination named nowhere" in log(ws)
    st = ws.publish_status("prices")
    assert st["destination"]["error"] and not st["status"][0]["ok"] and "no destination" in st["status"][0]["error"]
    assert len(sent) == 1 and sent[0][1]["event"] == "publish.failed" and "no destination" in sent[0][1]["text"]

    # Once the destination is set up, publishing it by hand sends what is missing.
    (root / "exuvia.json").write_text(json.dumps({"destinations": {"nowhere": iceberg}}))
    from exuvia.server import create_app

    with TestClient(create_app(root)) as c:
        got = c.post("/api/nodes/prices/publish", json={}).json()
        assert got["ok"] and got["written"] == ["2026-03-02"]
        assert c.post("/api/nodes/prices/publish", json={}).json()["written"] == []
        again = c.post("/api/nodes/prices/publish", json={"full": True}).json()
        assert again["written"] == ["2026-03-02"]
        status = c.get("/api/nodes/prices/publish").json()
        assert status["publish"] == "nowhere:a.b" and status["status"][0]["ok"]
        assert "uri" not in json.dumps(status["destination"])  # never a destination's settings
    assert len(ice_rows(iceberg, "a.b", "nowhere")[0]) == 2  # sent twice, stored once


def test_retries_wait_then_give_up(tmp_path, iceberg, monkeypatch):
    monkeypatch.setattr("exuvia.publishing.RETRY_DELAY", 0.01)
    calls = []

    def boom(self, *a, **kw):
        calls.append(1)
        raise OSError("catalog unreachable")

    monkeypatch.setattr(destinations.IcebergDestination, "publish", boom)
    ws = make(tmp_path / "p", {"destinations": {"lake": iceberg}})
    run(ws)
    assert len(calls) == 3
    text = log(ws)
    assert text.count("trying again") == 2 and "OSError: catalog unreachable" in text


# -- Postgres ------------------------------------------------------------------
@pytest.fixture
def pg():
    if not PG_URL:
        pytest.skip("needs EXUVIA_TEST_POSTGRES_URL")
    psycopg = pytest.importorskip("psycopg")
    schema = f"t_{uuid.uuid4().hex[:10]}"
    yield {"kind": "postgres", "url": PG_URL}, schema
    with psycopg.connect(PG_URL, autocommit=True) as conn:
        conn.execute(f'drop schema if exists "{schema}" cascade')


def pg_rows(url, table):
    import psycopg

    with psycopg.connect(url) as conn:
        cur = conn.execute(f"select * from {table} order by 1, 2")
        names = [d.name for d in cur.description]
        return [dict(zip(names, r, strict=True)) for r in cur.fetchall()]


def test_postgres_partitions_and_whole_tables(tmp_path, pg, monkeypatch):
    spec, schema = pg
    monkeypatch.setenv(destinations.ENV, json.dumps({"wh": {**spec, "url": "${EXUVIA_TEST_WH}"}}))
    monkeypatch.setenv("EXUVIA_TEST_WH", spec["url"])
    root = tmp_path / "p"
    ws = make(root, {}, target=f"wh:{schema}.prices", summary=f"wh:{schema}.summary")
    run(ws, ["prices", "summary"])
    assert [(str(r["date"]), r["ticker"], r["px"]) for r in pg_rows(PG_URL, f"{schema}.prices")] == [
        ("2026-03-02", "A", 10.0), ("2026-03-02", "B", 11.0)
    ]
    days(root, [["2026-03-02", 50], ["2026-03-03", 20]])
    (root / "data" / "extra.json").write_text(json.dumps("n"))
    run(ws, ["prices", "summary"])
    rows = pg_rows(PG_URL, f"{schema}.prices")
    assert [(str(r["date"]), r["px"], r["note"]) for r in rows] == [
        ("2026-03-02", 50.0, "n"), ("2026-03-02", 51.0, "n"), ("2026-03-03", 20.0, "n"), ("2026-03-03", 21.0, "n")
    ]
    assert [(r["ticker"], r["px"]) for r in pg_rows(PG_URL, f"{schema}.summary")] == [("A", 70.0), ("B", 72.0)]
    assert ws.publish_status("prices")["destination"]["from"] == "server"

    # A full refresh that keeps 2026-03-03 as it was: nothing to write, one partition to drop.
    days(root, [["2026-03-03", 20]])
    run(ws, full_refresh={"prices"})
    assert "dropped 1 it no longer holds" in log(ws)
    assert [(str(r["date"]), r["px"]) for r in pg_rows(PG_URL, f"{schema}.prices")] == [
        ("2026-03-03", 20.0), ("2026-03-03", 21.0)
    ]


def test_a_publish_keeps_the_workspace_busy_and_moves_the_version(tmp_path, iceberg, monkeypatch):
    """A host stops an idle hub (``busy`` false in /api/hub/state) and saves it
    when the version moves: the publish after a run must hold the first up
    until its commit is in, and move the second when it records the outcome."""
    ws = make(tmp_path / "p", {"destinations": {"lake": iceberg}})
    seen = []
    real = Workspace._publish_once

    def watched(self, name, key, *a):
        seen.append((self.busy, dict(self._inflight), self.bus.version))
        return real(self, name, key, *a)

    monkeypatch.setattr(Workspace, "_publish_once", watched)
    run(ws)
    assert len(ice_rows(iceberg)[0]) == 2
    assert [(busy, inflight) for busy, inflight, _v in seen] == [(True, {})]  # the run was done, the publish was not
    assert not ws.busy
    assert ws.bus.version > seen[0][2]  # the publish's record is a change to save

    async def now():
        ws.bus.bind(asyncio.get_running_loop())
        return await ws.publish_now("prices", "", full=True)

    before = ws.bus.version
    assert asyncio.run(now())["ok"]
    assert seen[-1][0] is True and not ws.busy and ws.bus.version > before

    monkeypatch.setattr(Workspace, "_publish_once", lambda *a: (_ for _ in ()).throw(destinations.DestinationError("down")))
    before = ws.bus.version
    assert not asyncio.run(now())["ok"]  # a failed publish is recorded too
    assert not ws.busy and ws.bus.version > before
