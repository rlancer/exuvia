"""The reference store (lakes.py): a SQL node that keeps its SQL pinned to
the snapshots of the tables it attached instead of their rows. The lake here
is a DuckLake catalog in the project's folder, attached by its path or by a
connector under lib/."""

import asyncio
import json
import textwrap
from pathlib import Path

import duckdb
import pytest

from exuvia import attach, lakes
from exuvia.project import Project
from exuvia.workspace import Workspace


def _ducklake() -> bool:
    try:
        con = duckdb.connect()
        try:
            con.execute("LOAD ducklake")
        except Exception:  # noqa: BLE001 - not installed yet
            con.execute("INSTALL ducklake")
            con.execute("LOAD ducklake")
        return True
    except Exception:  # noqa: BLE001 - no network to fetch it
        return False


pytestmark = pytest.mark.skipif(not _ducklake(), reason="the DuckDB ducklake extension can't be loaded here")

CONNECTOR = '''
    from exuvia.lakes import Lake

    class Local(Lake):
        def attach(self, con, alias):
            con.execute("LOAD ducklake")
            con.execute(f"ATTACH 'ducklake:lake/meta.ducklake' AS {alias} (READ_ONLY)")

    CONNECTOR = Local()
'''

PUTS = """
    -- The puts up to the run date, read from the lake.
    -- attach: lake = ducklake:lake/meta.ducklake
    -- store: reference
    -- params: as_of
    select c.symbol, c.day, c.strike
    from lake.options.contracts as c
    where c.kind = 'put' and c.day <= $as_of;
"""

PUT_COUNT = "select count(*) as n, sum(strike) as strikes from puts\n"

PUT_TOTAL = '''
    import exuvia

    @exuvia.node()
    def put_total(puts):
        return {"rows": len(puts), "strike": float(puts["strike"].sum())}
'''


def write(root: Path, rel: str, body: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")


def lake_sql(root: Path, *statements: str) -> None:
    """Write to the project's lake, as the process that ingests into it would."""
    con = duckdb.connect()
    con.execute("LOAD ducklake")
    meta, data = (root / "lake" / "meta.ducklake").as_posix(), (root / "lake" / "data").as_posix() + "/"
    con.execute(f"ATTACH 'ducklake:{meta}' AS lake (DATA_PATH '{data}')")
    for s in statements:
        con.execute(s)
    con.close()


def project(root: Path) -> Workspace:
    root.mkdir(parents=True, exist_ok=True)
    params = {"params": {"as_of": {"type": "date", "default": "2026-11-13"}}}
    (root / "exuvia.json").write_text(json.dumps(params), encoding="utf-8")
    (root / "lake" / "data").mkdir(parents=True)
    lake_sql(
        root,
        "create schema lake.options",
        "create table lake.options.contracts (symbol varchar, day date, kind varchar, strike double)",
        "insert into lake.options.contracts values "
        "('SPY', '2026-11-12', 'put', 500), ('SPY', '2026-11-13', 'put', 510), ('SPY', '2026-11-13', 'call', 520), "
        "('SPY', '2026-11-16', 'put', 530)",
        "create table lake.options.quotes as select 1 as q",
    )
    write(root, "lib/local_lake.py", CONNECTOR)
    write(root, "nodes/puts.sql", PUTS)
    write(root, "nodes/put_count.sql", PUT_COUNT)
    write(root, "nodes/put_total.py", PUT_TOTAL)
    return Workspace(root)


def run(ws, targets, **kw):
    async def main():
        ws.bus.bind(asyncio.get_running_loop())
        res = await ws.run(targets, **kw)
        for _ in range(200):  # let cascades finish
            pending = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
            if not pending:
                break
            await asyncio.gather(*pending, return_exceptions=True)
        return res

    finals = asyncio.run(main())
    for name, r in finals.items():
        assert r["status"] in ("success", "cached", "skipped"), (name, r.get("error"), ws.store.run(r["id"])["log"])
    return finals


def record(ws) -> dict:
    out = ws.preview("puts")
    assert out["kind"] == "json"
    return out["value"]


def test_a_reference_keeps_pinned_sql_and_readers_run_it(tmp_path):
    ws = project(tmp_path)
    node = ws.graph.nodes["puts"]
    assert (node.attach, node.store, node.deps) == ({"lake": "ducklake:lake/meta.ducklake"}, "reference", [])
    assert ws.graph.nodes["put_count"].deps == ["puts"]

    run(ws, ["put_count", "put_total"])
    rec = record(ws)
    assert rec[lakes.MARKER] == 1 and rec["attach"] == {"lake": "ducklake:lake/meta.ducklake"}
    snap = rec["snapshots"]["lake.options.contracts"]
    assert isinstance(snap, int)
    # The SQL as written, with the lake table pinned and the parameter in it.
    assert f"from lake.options.contracts as c AT (VERSION => {snap})" in rec["sql"]
    assert "c.day <= '2026-11-13'" in rec["sql"] and "$as_of" not in rec["sql"] and not rec["sql"].endswith(";")
    assert [c["name"] for c in rec["columns"]] == ["symbol", "day", "strike"]
    # No rows were stored: the output is the record.
    assert [p.suffix for p in (tmp_path / ".exuvia" / "artifacts" / "puts").iterdir()] == [".json"]
    assert f"lake.options.contracts pinned at snapshot {snap}" in ws.store.run(ws.store.runs_for("puts")[0]["id"])["log"]

    assert ws.preview("put_count")["rows"] == [[2, 1010.0]]
    assert ws.preview("put_total")["value"] == {"rows": 2, "strike": 1010.0}

    # New rows land in the lake. The reference stays where it was pinned.
    lake_sql(tmp_path, "insert into lake.options.contracts values ('QQQ', '2026-11-13', 'put', 400)")
    run(ws, ["put_count"], force={"put_count"})
    assert ws.preview("put_count")["rows"] == [[2, 1010.0]]

    # A write to another table leaves the table's snapshot alone: the same
    # record, the same id, and nothing downstream runs.
    first = ws.status()["puts"]["artifact_id"]
    lake_sql(tmp_path, "insert into lake.options.quotes values (2)")
    counts = len(ws.store.runs_for("put_count"))
    # (the QQQ insert is still unread, so pin it first)
    run(ws, ["puts"], force={"puts"})
    second = ws.status()["puts"]["artifact_id"]
    assert second != first
    assert ws.preview("put_count")["rows"] == [[3, 1410.0]]  # the new snapshot cascaded
    assert len(ws.store.runs_for("put_count")) == counts + 1
    lake_sql(tmp_path, "insert into lake.options.quotes values (3)")
    run(ws, ["puts"], force={"puts"})
    assert ws.status()["puts"]["artifact_id"] == second
    assert len(ws.store.runs_for("put_count")) == counts + 1

    # Another parameter set pins its own SQL.
    run(ws, ["put_count"], params={"as_of": "2026-11-16"})
    assert ws.preview("put_count", params={"as_of": "2026-11-16"})["rows"] == [[4, 1940.0]]


def test_a_reference_to_an_expired_snapshot_fails_clearly(tmp_path):
    ws = project(tmp_path)
    run(ws, ["put_count"])
    snap = record(ws)["snapshots"]["lake.options.contracts"]
    lake_sql(
        tmp_path,
        "insert into lake.options.contracts values ('QQQ', '2026-11-13', 'put', 400)",
        "call ducklake_expire_snapshots('lake', older_than => now())",
    )
    async def main():
        ws.bus.bind(asyncio.get_running_loop())
        return await ws.run(["put_count"], force={"put_count"})

    finals = asyncio.run(main())
    err = finals["put_count"]["error"]
    assert finals["put_count"]["status"] == "failed"
    assert f"pins lake.options.contracts at snapshot {snap}, which it no longer has" in err
    assert "Run puts again" in err
    # Pinning again reads the current snapshot.
    run(ws, ["puts", "put_count"], force={"puts"})
    assert ws.preview("put_count")["rows"] == [[3, 1410.0]]


def test_a_sql_node_reads_the_lake_and_stores_rows(tmp_path):
    ws = project(tmp_path)
    write(tmp_path, "nodes/symbols.sql", "-- attach: lake = lib.local_lake\nselect distinct symbol from lake.options.contracts\n")
    ws = Workspace(tmp_path)
    assert ws.graph.nodes["symbols"].store == "table"
    run(ws, ["symbols"])
    assert ws.preview("symbols")["rows"] == [["SPY"]]


@pytest.mark.parametrize(
    "body, error",
    [
        ("-- store: reference\nselect 1 as x\n", "attach the catalog"),
        ("-- attach: lake = lobster\n-- store: reference\n-- partition_by: day\nselect 1\n", "`partition_by` works on stored rows"),
        ("-- store: view\nselect 1\n", "`store` is \"table\""),
    ],
)
def test_reference_settings_are_checked(tmp_path, body, error):
    write(tmp_path, "nodes/bad.sql", body)
    assert error in (Project(tmp_path).load().nodes["bad"].parse_error or "")


def test_a_reference_reads_no_other_node(tmp_path):
    write(tmp_path, "nodes/up.sql", "select 1 as x\n")
    write(tmp_path, "nodes/ref.sql", "-- attach: lake = lobster\n-- store: reference\nselect * from lake.a.b join up using (x)\n")
    g = Project(tmp_path).load()
    assert "reads the tables it attaches only" in g.nodes["ref"].parse_error
    # A lake table whose name is a node's is not that node.
    write(tmp_path, "nodes/ref.sql", "-- attach: lake = lobster\n-- store: reference\nselect * from lake.a.up\n")
    assert Project(tmp_path).load().nodes["ref"].parse_error is None


def test_python_nodes_have_no_reference_store_yet(tmp_path):
    write(tmp_path, "nodes/p.py", 'import exuvia\n\n@exuvia.node(store="reference")\ndef p():\n    return 1\n')
    assert "for SQL nodes for now" in Project(tmp_path).load().nodes["p"].parse_error


def lake_source(root: Path) -> str:
    return "ducklake:" + (root / "lake" / "meta.ducklake").as_posix()


@pytest.mark.parametrize(
    "sql, error",
    [
        ("select * from read_parquet('x.parquet')", "read_parquet() reads data that no snapshot pins"),
        ("select * from lake.options.contracts AT (VERSION => 1)", "pins its snapshots itself"),
        ("select * from lake.contracts", "write attached tables in full"),
        ("select * from other.options.contracts", "reads the tables of what it attaches only"),
        ("select 1; select 2", "one SELECT statement"),
        ("select 1 as x", "reads at least one table of what it attaches"),
        ("select * from lake.options.contracts where day = $day", "$day is not a parameter"),
    ],
)
def test_what_a_reference_cannot_pin(tmp_path, sql, error):
    project(tmp_path)
    with pytest.raises(lakes.LakeError) as e:
        lakes.resolve(attach.Attached(duckdb.connect()), {"lake": lake_source(tmp_path)}, sql, {})
    assert error in str(e.value)


def test_resolve_keeps_text_around_non_ascii_and_ctes(tmp_path):
    project(tmp_path)
    attached = attach.Attached(duckdb.connect())
    sql = (
        "with p as (select * from lake.options.contracts where symbol <> 'é€' and day <= $d)\n"
        "select p.symbol, q.q from p, lake.options.quotes q, range(1) -- ünïcode"
    )
    rec = lakes.resolve(attached, {"lake": lake_source(tmp_path)}, sql, {"d": "2026-11-13"})
    assert set(rec["snapshots"]) == {"lake.options.contracts", "lake.options.quotes"}
    c, q = rec["snapshots"]["lake.options.contracts"], rec["snapshots"]["lake.options.quotes"]
    assert rec["sql"] == (
        f"with p as (select * from lake.options.contracts AT (VERSION => {c}) where symbol <> 'é€' and day <= '2026-11-13')\n"
        f"select p.symbol, q.q from p, lake.options.quotes q AT (VERSION => {q}), range(1) -- ünïcode"
    )
    assert attached.con.execute(rec["sql"]).fetchall() == [("SPY", 1)] * 3


def test_a_catalog_without_snapshots_cannot_be_pinned(tmp_path):
    db = tmp_path / "plain.duckdb"
    con = duckdb.connect(str(db))
    con.execute("create table t as select 1 as x")
    con.close()
    with pytest.raises(lakes.LakeError, match="keeps no snapshots"):
        lakes.resolve(attach.Attached(duckdb.connect()), {"db": db.as_posix()}, "select * from db.main.t", {})
