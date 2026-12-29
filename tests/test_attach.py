"""Attach (attach.py): a SQL node reads other databases, attached read-only
under the names its header gives them, with project secrets filled in, and
their tables are never taken for nodes."""

import asyncio
import textwrap
from pathlib import Path

import duckdb
import pytest

from exuvia import attach
from exuvia.project import Project, sql_deps
from exuvia.workspace import Workspace


def write(root: Path, rel: str, body: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")


def run(ws, targets, **kw):
    async def main():
        ws.bus.bind(asyncio.get_running_loop())
        return await ws.run(targets, **kw)

    return asyncio.run(main())


def ok(ws, targets, **kw):
    finals = run(ws, targets, **kw)
    for name, r in finals.items():
        assert r["status"] in ("success", "cached"), (name, r.get("error"), ws.store.run(r["id"])["log"])
    return finals


def shop(root: Path) -> Path:
    db = root / "data" / "shop.duckdb"
    db.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(db))
    con.execute("create table orders as select * from (values (1, 9.5), (1, 0.5), (2, 4.0)) t(customer_id, amount)")
    con.close()
    return db


REVENUE = """
    -- Revenue by customer, from the shop's own database.
    -- attach: shop = ${SHOP_DB}
    select c.name, sum(o.amount) as revenue
    from shop.main.orders o join customers c on c.id = o.customer_id
    group by 1 order by 1
"""


def test_a_sql_node_reads_an_attached_database(tmp_path):
    db = shop(tmp_path)
    write(tmp_path, "nodes/customers.sql", "select * from (values (1, 'ann'), (2, 'bo')) t(id, name)\n")
    # A node named like a table of the attached database is not read by it.
    write(tmp_path, "nodes/orders.sql", "select 1 as nothing\n")
    write(tmp_path, "nodes/revenue.sql", REVENUE)
    ws = Workspace(tmp_path)
    node = ws.graph.nodes["revenue"]
    assert node.attach == {"shop": "${SHOP_DB}"}
    assert node.deps == ["customers"]  # not orders
    assert node.description == "Revenue by customer, from the shop's own database."

    ws.set_env_var("SHOP_DB", db.as_posix(), secret=True)
    ok(ws, ["revenue"])
    assert ws.preview("revenue")["rows"] == [["ann", "10.0"], ["bo", "4.0"]]
    log = ws.store.run(ws.store.runs_for("revenue")[0]["id"])["log"]
    assert "exuvia: attached shop (duckdb)" in log and db.as_posix() not in log


def test_an_unset_variable_fails_the_run_by_name(tmp_path):
    write(tmp_path, "nodes/customers.sql", "select 1 as id, 'ann' as name\n")
    write(tmp_path, "nodes/revenue.sql", REVENUE)
    ws = Workspace(tmp_path)
    finals = run(ws, ["revenue"])
    assert finals["revenue"]["status"] == "failed"
    assert "${SHOP_DB} is not set" in finals["revenue"]["error"]


def test_a_failed_attach_does_not_show_the_secret(tmp_path):
    """DuckDB's own errors quote the target (a file path, a Postgres
    connection string): the secret filled into it is masked in the run's
    error and its log, as any secret's value is."""
    secret = "hunter2-not-for-logs"
    write(tmp_path, "nodes/missing.sql", "-- attach: shop = data/${SHOP_PW}.duckdb\nselect 1 as x\n")
    write(tmp_path, "nodes/opts.sql", "-- attach: shop = 'data/none.duckdb' (TYPE duckdb, PASSWORD '${SHOP_PW}x')\nselect 1 as x\n")
    ws = Workspace(tmp_path)
    ws.set_env_var("SHOP_PW", secret, secret=True)
    finals = run(ws, ["missing", "opts"])
    for name in ("missing", "opts"):
        r = finals[name]
        assert r["status"] == "failed", name
        log = ws.store.run(r["id"])["log"]
        assert secret not in r["error"] and secret not in log, (r["error"], log)
    assert "could not attach shop" in finals["missing"]["error"]


def test_an_attached_database_is_read_only_unless_asked(tmp_path):
    db = shop(tmp_path)
    write(
        tmp_path,
        "nodes/writes.sql",
        f"-- attach: shop = {db.as_posix()}\ninsert into shop.orders values (3, 1.0);\nselect 1 as x\n",
    )
    ws = Workspace(tmp_path)
    finals = run(ws, ["writes"])
    assert finals["writes"]["status"] == "failed" and "read-only" in finals["writes"]["error"].lower()
    write(
        tmp_path,
        "nodes/writes.sql",
        f"-- attach: shop = '{db.as_posix()}' (READ_WRITE)\ninsert into shop.orders values (3, 1.0);\n"
        "select count(*) as n from shop.orders\n",
    )
    ws = Workspace(tmp_path)
    ok(ws, ["writes"])
    assert ws.preview("writes")["rows"] == [[4]]


def test_a_connector_attaches_by_name(tmp_path):
    db = shop(tmp_path)
    write(
        tmp_path,
        "lib/shop_db.py",
        f"""
        from exuvia.attach import Connector

        class Shop(Connector):
            def attach(self, con, alias):
                con.execute(f"ATTACH '{db.as_posix()}' AS {{alias}} (READ_ONLY)")

        CONNECTOR = Shop()
        """,
    )
    write(tmp_path, "nodes/total.sql", "-- attach: s = lib.shop_db\nselect sum(amount) as total from s.orders\n")
    ws = Workspace(tmp_path)
    ok(ws, ["total"])
    assert ws.preview("total")["rows"] == [["14.0"]]


def test_sqlite_through_duckdbs_own_extension(tmp_path):
    try:
        con = duckdb.connect()
        con.execute("INSTALL sqlite; LOAD sqlite")
    except Exception:  # noqa: BLE001 - no network to fetch it
        pytest.skip("the DuckDB sqlite extension can't be loaded here")
    crm = tmp_path / "crm.db"
    con.execute(f"ATTACH '{crm.as_posix()}' AS crm (TYPE sqlite)")
    con.execute("create table crm.customers as select 1 as id, 'ann' as name")
    con.close()
    write(tmp_path, "nodes/names.sql", "-- attach: crm = sqlite:crm.db\nselect name from crm.customers\n")
    ws = Workspace(tmp_path)
    ok(ws, ["names"])
    assert ws.preview("names")["rows"] == [["ann"]]


@pytest.mark.parametrize(
    "header, error",
    [
        ("-- attach: postgres:dbname=x\n", "`attach` is `<name> = <source>`"),
        ("-- attach: main = x.duckdb\n", "one of DuckDB's own databases"),
        ("-- attach: a = x.duckdb\n-- attach: a = y.duckdb\n", "a is attached twice"),
        ("-- attach: a = 'x.duckdb' READ_ONLY\n", "ATTACH's options in parentheses"),
        ("-- attach: customers = x.duckdb\n", "also a node's name"),
    ],
)
def test_attach_settings_are_checked(tmp_path, header, error):
    write(tmp_path, "nodes/customers.sql", "select 1 as id\n")
    write(tmp_path, "nodes/bad.sql", header + "select 1\n")
    assert error in (Project(tmp_path).load().nodes["bad"].parse_error or "")


def test_python_nodes_attach_with_duckdb_themselves(tmp_path):
    write(tmp_path, "nodes/p.py", 'import exuvia\n\n@exuvia.node(attach="a = x.duckdb")\ndef p():\n    return 1\n')
    assert "`attach` is for SQL nodes" in Project(tmp_path).load().nodes["p"].parse_error


def test_attach_statements_in_the_sql_are_not_nodes_either():
    names = {"orders", "customers", "shop"}
    sql = "attach 'data/shop.duckdb' as shop (read_only);\nselect count(*) as orders from shop.main.orders join customers using (id)"
    assert sql_deps(sql, names) == ["customers"]
    assert sql_deps('select * from "crm".public.orders, orders', names, {"crm"}) == ["orders"]
    assert sql_deps("select count(*) as orders from crm.orders", names, {"crm"}) == []


@pytest.mark.parametrize(
    "source, env, expected",
    [
        ("data/x.duckdb", {}, "ATTACH 'data/x.duckdb' AS \"a\" (READ_ONLY)"),
        (
            "postgres:host=db password=${PW}",
            {"PW": "it's"},
            "ATTACH 'postgres:host=db password=it''s' AS \"a\" (READ_ONLY)",
        ),
        (
            "'wh' (TYPE iceberg, ENDPOINT '${URL}')",
            {"URL": "https://c/x'y"},
            "ATTACH 'wh' AS \"a\" (TYPE iceberg, ENDPOINT 'https://c/x''y', READ_ONLY)",
        ),
        ("x.duckdb (READ_WRITE)", {}, "ATTACH 'x.duckdb' AS \"a\" (READ_WRITE)"),
    ],
)
def test_the_attach_statement(source, env, expected):
    assert attach.statement("a", source, env) == expected


def test_a_name_is_a_connector_and_a_path_is_a_target():
    assert attach.is_connector("lobster") and attach.is_connector("lib.minio_lake")
    assert not attach.is_connector("shop.duckdb") and not attach.is_connector("postgres:dbname=x")
