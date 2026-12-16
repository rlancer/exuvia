"""Upgraded databases end where new ones start (#477).

Each fixture in tests/fixtures/schema is a project database as a released
exuvia left it, made and filled by that release's own code
(tests/fixtures/schema/make_fixture.py says how, and how to make the next
one). The test opens it the way a project does, under the current code, and
compares every table's columns and every index with a new database's: a
change to the shape a new database gets (store.TABLES, store.INDEXES,
agent_mcp's tables) without a migration step that brings an existing one
there fails here, as #476 did. The records the release wrote are still
there and read back through the store, and new ones, in every column, can
be written and read.

On SQLite always; on Postgres too where EXUVIA_TEST_POSTGRES_URL is set (CI),
by loading the same dump into a schema of its own."""

from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import pytest

from exuvia import agent_mcp, store
from exuvia.db import Database, PostgresDatabase, SQLiteDatabase, schema_version
from exuvia.store import Store

FIXTURES = Path(__file__).parent / "fixtures" / "schema"
DUMPS = sorted(FIXTURES.glob("*.sql"), key=lambda p: tuple(int(n) for n in p.stem.lstrip("v").split(".")))
PG_URL = os.environ.get("EXUVIA_TEST_POSTGRES_URL", "")
BACKENDS = ["sqlite"] + (["postgres"] if PG_URL else [])


def header(dump: Path, key: str) -> str:
    """A ``-- key: value`` line make_fixture.py writes at the top of a dump."""
    return next(line for line in dump.read_text().splitlines() if line.startswith(f"-- {key}:")).split(":", 1)[1]


def versions(dump: Path) -> dict[str, int]:
    return {k: int(v) for k, v in (part.split("=") for part in header(dump, "schema versions").split())}


def statements(text: str) -> Iterator[str]:
    """The dump's statements, one at a time (a string may hold newlines)."""
    buf = ""
    for line in text.splitlines(keepends=True):
        if not buf and line.startswith("--"):
            continue
        buf += line
        if sqlite3.complete_statement(buf):
            yield buf.strip()
            buf = ""
    assert not buf.strip(), buf


@contextmanager
def database(backend: str, tmp_path: Path, name: str, dump: Path | None = None) -> Iterator[Database]:
    """A database of ``backend``, a SQLite file or a Postgres schema of its
    own, empty or holding what ``dump`` does."""
    if backend == "sqlite":
        if dump is not None:
            con = sqlite3.connect(tmp_path / f"{name}.db")
            con.executescript(dump.read_text())
            con.close()
        db = SQLiteDatabase(tmp_path / f"{name}.db")
        try:
            yield db
        finally:
            db.close()
        return
    import psycopg

    admin = PostgresDatabase(PG_URL)
    schema = f"upg_{uuid.uuid4().hex[:12]}"
    admin.query(f"create schema {schema}")
    sep = "&" if "?" in PG_URL else "?"
    url = f"{PG_URL}{sep}options=-csearch_path%3D{schema}"
    if dump is not None:
        # Straight through psycopg: the rows hold "?", which the adapter
        # would take for placeholders. The dump is in the dialect both share.
        with psycopg.connect(url) as con:
            for sql in statements(dump.read_text()):
                if sql.upper() not in ("BEGIN TRANSACTION;", "COMMIT;"):
                    con.execute(sql)
    db = PostgresDatabase(url)
    try:
        yield db
    finally:
        db.close()
        admin.query(f"drop schema {schema} cascade")
        admin.close()


def shape(db: Database) -> dict[str, Any]:
    """Every table's columns (name -> type, not null, default) and every
    index's table and columns. Column order is left out: a column a step
    adds comes last."""
    if db.dialect == "sqlite":
        names = [r["name"] for r in db.query("select name from sqlite_master where type='table' and name not like 'sqlite_%'")]
        tables = {
            t: {
                c["name"]: (c["type"].lower(), bool(c["notnull"]), c["dflt_value"], c["pk"])
                for c in db.query(f"pragma table_info({t})")
            }
            for t in names
        }
        indexes = {
            r["name"]: (r["tbl_name"], [c["name"] for c in db.query(f"pragma index_info({r['name']})")])
            for r in db.query("select name, tbl_name from sqlite_master where type='index'")
        }
        return {"tables": tables, "indexes": indexes}
    tables: dict[str, dict[str, Any]] = {}
    for c in db.query(
        "select table_name, column_name, data_type, is_nullable, column_default from information_schema.columns "
        "where table_schema = current_schema()"
    ):
        tables.setdefault(c["table_name"], {})[c["column_name"]] = (c["data_type"], c["is_nullable"], c["column_default"])
    indexes = {
        r["indexname"]: (r["tablename"], r["indexdef"].split(" USING ", 1)[1])
        for r in db.query("select indexname, tablename, indexdef from pg_indexes where schemaname = current_schema()")
    }
    return {"tables": tables, "indexes": indexes}


def open_project_db(db: Database) -> Store:
    """Open the database as a project does (store.open_store), and the MCP
    server lists as a hub does (agent_mcp.open_mcp_servers)."""
    s = Store(db, owns_db=False)
    agent_mcp.McpServers(db, people=True, allow_private=True)
    return s


def rows(db: Database, table: str) -> list[dict[str, Any]]:
    return db.query(f"select * from {table}")


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("dump", DUMPS, ids=[d.stem for d in DUMPS])
def test_an_upgraded_database_is_shaped_like_a_new_one(backend, dump, tmp_path):
    with database(backend, tmp_path, "new") as new:
        open_project_db(new)
        want = shape(new)
    with database(backend, tmp_path, "old", dump) as db:
        assert {c: schema_version(db, c) for c in ("store", "agent_mcp")} == versions(dump)
        before = {t: rows(db, t) for t in shape(db)["tables"]}
        open_project_db(db)
        assert schema_version(db, "store") == len(store.STEPS)
        assert schema_version(db, "agent_mcp") == len(agent_mcp.STEPS)
        got = shape(db)
        # Table by table, so a failure names what the upgrade left out.
        assert sorted(got["tables"]) == sorted(want["tables"])
        for table, columns in want["tables"].items():
            assert got["tables"][table] == columns, f"{dump.stem}: {table} differs from a new database's"
        assert got["indexes"] == want["indexes"]

        # Every row the release wrote is still there, column for column.
        for table, old in before.items():
            if table == "exuvia_schema":
                continue
            now = rows(db, table)
            assert len(now) == len(old), table
            for r in old:
                assert any(all(n[k] == v for k, v in r.items()) for n in now), f"{table}: lost {r}"


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("dump", DUMPS, ids=[d.stem for d in DUMPS])
def test_an_upgraded_database_reads_old_records_and_takes_new_ones(backend, dump, tmp_path):
    with database(backend, tmp_path, "old", dump) as db:
        old = {t: rows(db, t) for t in ("runs", "agent_sessions", "posts", "code_tags", "node_state", "publish_status")
               if db.columns(t)}
        s = open_project_db(db)

        # What the releases wrote reads back through the store.
        seeded = header(dump, "seeded by").split()
        for tag in seeded:
            t = tag.replace(".", "_")
            node = "n_" + t
            assert s.last_success(node, "day=1")["artifact_id"] == "a_" + t
            assert f"made by {tag}" in s.run(s.last_success(node, "day=1")["id"])["log"]
            assert [r["status"] for r in s.runs_for(node)] == ["queued", "success"]
            part = s.last_success(node + "_p", "")
            assert s.manifest(node + "_p", "", part["version"])[0] == {"2024": ("d_" + t, 2)}
            assert node in s.paused() and s.schedule_states()[node]["cron"] == "0 * * * *"
            assert f".exuvia/artifacts/{node}/a_{t}.parquet" in s.stored_paths()
            assert tag in s.code_source("h_" + t)
            assert s.code_tag("tag_" + t)["message"] == "made by " + tag
            assert any(v["name"] == "K_" + t.upper() for v in s.env_vars())
        for r in old["agent_sessions"]:
            assert s.agent_session(r["id"])["history"] == json.loads(r["history"])
        assert {c["id"] for c in s.agent_sessions(limit=100)} == {r["id"] for r in old["agent_sessions"]}
        for r in old.get("posts", []):
            assert s.post(r["id"])["body"] == r["body"]
        for r in old.get("node_state", []):
            assert s.node_state(r["node"])["data"] == json.loads(r["data"])
        for r in old.get("publish_status", []):
            assert s.publish_status(r["node"])[0]["ok"] is True
        mcp = agent_mcp.McpServers(db, people=True, allow_private=True)
        assert {m["name"] for m in mcp.list("u-ada")} == {"m" + tag.replace(".", "_")[1:] for tag in seeded}

        # The current code writes every column it has, and reads it back.
        seen = [["nodes/n.py", "h1"], ["views/v/App.tsx", None]]
        s.save_agent_session("new", [{"role": "user", "content": "hi"}], [{"type": "user", "text": "hi"}],
                             started_by="bo", started_by_user="u-bo", seen=seen)
        assert s.agent_session("new")["seen"] == seen
        for r in old["agent_sessions"]:  # a conversation from before goes on
            want_seen = json.loads(r["seen"]) if r.get("seen") else []
            assert s.agent_session(r["id"])["seen"] == want_seen
            s.save_agent_session(r["id"], json.loads(r["history"]), json.loads(r["events"]), seen=seen)
            assert s.agent_session(r["id"])["seen"] == seen
        s.mark_stored(".exuvia/artifacts/n/new.parquet", size=4096)
        assert s.stored_records()[".exuvia/artifacts/n/new.parquet"]["bytes"] == 4096
        s.record_upload_failure(".exuvia/artifacts/n/fail.parquet", "503 slow down")
        assert s.upload_failures()[".exuvia/artifacts/n/fail.parquet"]["error"] == "503 slow down"
        rid = s.create_run("n", "b", "cascade", cascade_from={"node": "up", "id": "r1", "trigger": "manual"})
        s.update_run(rid, status="success", finished_at=time.time(), artifact_id="a", logic_hash="l",
                     emails=json.dumps([{"subject": "s", "status": "sent"}]), unique_key=json.dumps(["x"]))
        run = s.run(rid)
        assert run["cascade_from"] == {"node": "up", "id": "r1", "trigger": "manual"}
        assert run["emails"] == [{"subject": "s", "status": "sent"}] and run["unique_key"] == json.dumps(["x"])
        s.add_posts([{"id": "p_new", "run_id": rid, "node": "n", "seq": 0, "trigger": "cascade",
                      "created_at": time.time(), "body": "new", "view": {"name": "v"}}])
        assert s.post("p_new")["view"] == {"name": "v"}
        s.set_node_state("n", {"cursor": 1}, run_id=rid)
        assert s.node_state("n")["data"] == {"cursor": 1}
        s.record_published("n", "", "wh:t", {"": ("a", 3)}, (), "c1")
        s.set_publish_status("n", "", "wh:t", run_id=rid, artifact_id="a", ok=True, error=None, commit_id="c1")
        assert s.published("n", "", "wh:t") == {"": ("a", 3)}
        s.record_code([("nodes/n.py", "n", None, "h_new", "x = 1\n")], "api", author="bo", author_user="u-bo")
        assert s.code_source("h_new") == "x = 1\n"
        mcp.put("u-bo", "fresh", url="https://mcp.example.com/x", headers={"X-Key": "k"})
        mcp.set_oauth("u-bo", "fresh", {"tokens": {"access_token": "t"}})
        assert mcp.get("u-bo", "fresh").oauth == {"tokens": {"access_token": "t"}}


def test_there_is_a_fixture_of_the_schema_before_the_latest_step():
    """Before a change adds a migration step, a fixture of the release that
    has the steps before it is added (make_fixture.py --base <latest> <tag>):
    then a step edited after it shipped, rather than appended, fails too."""
    latest = max((versions(d) for d in DUMPS), key=lambda v: v["store"])
    for component, steps in (("store", store.STEPS), ("agent_mcp", agent_mcp.STEPS)):
        assert latest[component] >= len(steps) - 1, (
            f"{component} has {len(steps)} migration steps, and the newest fixture in tests/fixtures/schema was made "
            f"at {latest[component]}: make one of the latest release first (see make_fixture.py)"
        )
