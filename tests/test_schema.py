"""Versioned schema migrations (db.migrate): each step runs once, in order,
the database records how many have, a database at the latest version runs
no DDL, and one a newer exuvia upgraded is used as it is (rolling deploys)."""

import os
import sqlite3
import uuid

import pytest

from exuvia import agent_mcp, store
from exuvia.db import PostgresDatabase, SQLiteDatabase, migrate, schema_version
from exuvia.store import Store

PG_URL = os.environ.get("EXUVIA_TEST_POSTGRES_URL", "")


def recording(log, name, ddl=None):
    def step(db):
        log.append(name)
        if ddl:
            db.query(ddl)

    return step


def test_steps_run_once_in_order_and_only_the_new_ones_later(tmp_path):
    db = SQLiteDatabase(tmp_path / "x.db")
    log = []
    a = recording(log, "a", "create table if not exists a (x integer)")
    b = recording(log, "b", "create table if not exists b (x integer)")
    assert schema_version(db, "t") == 0
    assert migrate(db, "t", [a, b]) == 2
    assert log == ["a", "b"] and schema_version(db, "t") == 2
    # At the latest version nothing runs.
    assert migrate(db, "t", [a, b]) == 2
    assert log == ["a", "b"]
    # A step added by a later release runs alone.
    c = recording(log, "c", "alter table a add column y text")
    assert migrate(db, "t", [a, b, c]) == 3
    assert log == ["a", "b", "c"] and "y" in db.columns("a")
    # Components keep their own versions.
    assert schema_version(db, "other") == 0


def test_a_failed_step_leaves_the_database_as_it_was(tmp_path):
    db = SQLiteDatabase(tmp_path / "x.db")
    migrate(db, "t", [recording([], "a", "create table a (x integer)")])

    def boom(db):
        db.query("create table b (x integer)")
        raise RuntimeError("step failed")

    with pytest.raises(RuntimeError, match="step failed"):
        migrate(db, "t", [recording([], "a"), recording([], "c", "create table c (x integer)"), boom])
    assert schema_version(db, "t") == 1
    assert not db.columns("b") and not db.columns("c")


def test_a_database_a_newer_exuvia_upgraded_is_used_as_it_is(tmp_path, capsys):
    db = SQLiteDatabase(tmp_path / "x.db")
    log = []
    steps = [recording(log, str(i)) for i in range(5)]
    migrate(db, "t", steps)
    log.clear()
    # The version before, during a rolling deploy, knows only two steps.
    assert migrate(db, "t", steps[:2]) == 5
    assert log == []
    assert "newer than this exuvia's 2" in capsys.readouterr().err


def test_the_store_records_its_version(tmp_path):
    Store(SQLiteDatabase(tmp_path / "new.db"))
    assert schema_version(SQLiteDatabase(tmp_path / "new.db"), "store") == len(store.STEPS)

    # A database written before versions were recorded: step 1 finds its
    # tables in place, keeps its rows and records the version. (The upgrade
    # of much older ones is tests/test_revisions.py's legacy test.)
    old = tmp_path / "old.db"
    s = Store(SQLiteDatabase(old))
    s.create_run("nums", "b1", "manual")
    s.close()
    con = sqlite3.connect(old)
    con.execute("drop table exuvia_schema")
    con.commit()
    con.close()
    db = SQLiteDatabase(old)
    assert schema_version(db, "store") == 0
    Store(db)
    assert db.query("select node from runs") == [{"node": "nums"}]
    assert schema_version(db, "store") == len(store.STEPS)


def as_at_step_6(db, *, seen_column):
    """A database as 0.4.65-0.4.72 left it: the store at step 6, with a
    saved conversation, and agent_sessions without ``seen`` when it was made
    before 0.4.59 (#476); ``seen_column``: put back by hand, as some did."""
    s = Store(db, owns_db=False)
    s.save_agent_session("old", [{"role": "user", "content": "hi"}], [{"type": "user", "text": "What is x?"}],
                         started_by="ada", started_by_user="u-ada")
    if not seen_column:
        db.query("alter table agent_sessions drop column seen")
    db.query("update exuvia_schema set version=6 where component='store'")
    store._prepared.discard(db)
    assert ("seen" in db.columns("agent_sessions")) == seen_column and schema_version(db, "store") == 6
    return s


def check_seen_after_upgrade(db):
    s = Store(db, owns_db=False)  # how a project opens it (store.open_store)
    assert "seen" in db.columns("agent_sessions")
    assert schema_version(db, "store") == len(store.STEPS)
    old = s.agent_session("old")
    assert old["events"] == [{"type": "user", "text": "What is x?"}] and old["seen"] == []
    assert [c["title"] for c in s.agent_sessions()] == ["What is x?"]
    seen = [["nodes/x.py", "abc"], ["views/v/App.tsx", None]]
    s.save_agent_session("old", old["history"], old["events"], seen=seen)
    s.save_agent_session("new", [], [{"type": "user", "text": "And y?"}], seen=seen[:1])
    assert s.agent_session("old")["seen"] == seen and s.agent_session("new")["seen"] == seen[:1]
    # Opening it again changes nothing more.
    store._prepared.discard(db)
    Store(db, owns_db=False)
    assert schema_version(db, "store") == len(store.STEPS) and s.agent_session("old")["seen"] == seen


@pytest.mark.parametrize("seen_column", [False, True], ids=["missing", "added-by-hand"])
def test_a_database_at_step_6_gets_agent_sessions_seen(tmp_path, seen_column):
    db = SQLiteDatabase(tmp_path / "x.db")
    as_at_step_6(db, seen_column=seen_column)
    check_seen_after_upgrade(db)


def test_the_seen_step_leaves_a_database_that_has_the_column_alone(tmp_path):
    db = SQLiteDatabase(tmp_path / "x.db")
    s = Store(db)  # a new database: step 1 made the column, and step 7 found it
    s.save_agent_session("a", [], [], seen=[["nodes/x.py", "h"]])
    store._agent_sessions_add_seen(db)
    assert s.agent_session("a")["seen"] == [["nodes/x.py", "h"]]


@pytest.mark.skipif(not PG_URL, reason="needs EXUVIA_TEST_POSTGRES_URL")
@pytest.mark.parametrize("seen_column", [False, True], ids=["missing", "added-by-hand"])
def test_a_postgres_database_at_step_6_gets_agent_sessions_seen(seen_column):
    admin = PostgresDatabase(PG_URL)
    schema = f"seen_{uuid.uuid4().hex[:12]}"
    admin.query(f"create schema {schema}")
    sep = "&" if "?" in PG_URL else "?"
    db = PostgresDatabase(f"{PG_URL}{sep}options=-csearch_path%3D{schema}")
    try:
        as_at_step_6(db, seen_column=seen_column)
        check_seen_after_upgrade(db)
    finally:
        db.close()
        admin.query(f"drop schema {schema} cascade")
        admin.close()


def test_agent_mcp_tables_are_versioned_too(tmp_path):
    # A database from before OAuth sign-ins: the column is added once.
    db = SQLiteDatabase(tmp_path / "x.db")
    db.query(agent_mcp.TABLE.replace("    oauth text,", "").replace(
        "-- an OAuth sign-in (JSON: the registered client and the tokens), secret too", ""))
    assert "oauth" not in db.columns("agent_mcp_servers")
    agent_mcp._prepare(db)
    assert "oauth" in db.columns("agent_mcp_servers") and db.columns("agent_mcp_presets")
    assert schema_version(db, "agent_mcp") == len(agent_mcp.STEPS)


@pytest.mark.skipif(not PG_URL, reason="needs EXUVIA_TEST_POSTGRES_URL")
def test_postgres_runs_each_step_once():
    admin = PostgresDatabase(PG_URL)
    schema = f"mig_{uuid.uuid4().hex[:12]}"
    admin.query(f"create schema {schema}")
    sep = "&" if "?" in PG_URL else "?"
    db = PostgresDatabase(f"{PG_URL}{sep}options=-csearch_path%3D{schema}")
    try:
        log = []
        steps = [recording(log, "a", "create table if not exists a (x integer)"), recording(log, "b", "alter table a add column y text")]
        assert migrate(db, "t", steps) == 2
        assert migrate(db, "t", steps) == 2
        assert log == ["a", "b"] and "y" in db.columns("a")
        Store(db, scope="s", owns_db=False)
        assert schema_version(db, "store") == len(store.STEPS)
    finally:
        db.close()
        admin.query(f"drop schema {schema} cascade")
        admin.close()
