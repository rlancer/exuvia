"""A limit on the queries a hub's database connection runs at once (turns.py)."""

import asyncio
import os
import sqlite3
import threading
import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from exuvia import resources, sources, turns
from exuvia.db import open_database
from exuvia.executor import ExecResult
from exuvia.resources import ResourceStore
from exuvia.runner import save_artifact
from exuvia.server import create_hub_app
from exuvia.turns import Turns

ADMIN = "/api/admin/resources"
PG = os.getenv("EXUVIA_TEST_POSTGRES_URL")
URL = "postgresql://reader:pw@db.example/sales"


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.skipif(not PG, reason="needs EXUVIA_TEST_POSTGRES_URL"))])
def replicas(request, tmp_path):
    """The stores of two replicas of one hub, with `warehouse` granted to a and b."""
    scope = uuid4().hex
    where = PG if request.param == "postgres" else f"sqlite:///{tmp_path / 'hub.db'}"
    stores = [ResourceStore(open_database(where), scope=scope, owns_db=True) for _ in range(2)]
    stores[0].create("warehouse", "postgres", "sealed", None, 2)
    rid = stores[0].catalog()[0]["id"]
    for project in ("a", "b"):
        stores[0].access(rid, project, "granted", None)
    yield stores[0], stores[1], rid
    stores[0].delete(rid)
    for s in stores:
        s.close()


def test_replicas_and_projects_share_a_connections_turns(replicas):
    one, two, rid = replicas
    assert one.turn("a", "warehouse", "a/1", 1.0, take=True) is None
    assert two.turn("b", "warehouse", "b/1", 2.0, take=True) is None
    assert one.turn("a", "warehouse", "a/2", 3.0, take=True) == 2
    assert two.turn("b", "warehouse", "b/2", 4.0, take=False) == 2
    assert one.turn("a", "warehouse", "a/2", 3.0, take=False) == 2
    assert [(r["max_queries"], r["running"], r["waiting"]) for r in two.catalog()] == [(2, 2, 2)]

    # One is free: the first in line gets it, whoever asks first.
    one.leave_turn("a/1")
    assert two.turn("b", "warehouse", "b/2", 4.0, take=True) == 2
    assert one.turn("a", "warehouse", "a/2", 3.0, take=True) is None
    # Two are: the second in line need not wait for the first to come.
    two.leave_turn("b/1")
    assert two.turn("b", "warehouse", "b/2", 4.0, take=True) is None

    # A higher limit counts at once, and no limit or no grant never waits here.
    assert one.turn("a", "warehouse", "a/3", 5.0, take=True) == 2
    two.limit(rid, 3)
    assert one.turn("a", "warehouse", "a/3", 5.0, take=True) is None
    assert one.turn("c", "warehouse", "c/1", 6.0, take=True) is None
    two.limit(rid, None)
    assert one.turn("a", "warehouse", "a/4", 7.0, take=True) is None


def test_a_dead_replicas_turns_run_out(replicas, monkeypatch):
    one, two, rid = replicas
    now = time.time()
    monkeypatch.setattr(resources.time, "time", lambda: now)
    one.limit(rid, 1)
    assert one.turn("a", "warehouse", "a/1", 1.0, take=True) is None
    assert one.turn("a", "warehouse", "a/2", 2.0, take=False) == 1
    now += turns.RUNNING_TTL_S - 1
    assert two.turn("b", "warehouse", "b/1", 3.0, take=True) == 1
    one.beat_turn("a/1")  # alive after all
    now += 2
    assert two.turn("b", "warehouse", "b/1", 3.0, take=True) == 1
    now += turns.RUNNING_TTL_S
    assert two.turn("b", "warehouse", "b/1", 3.0, take=True) is None


def test_many_runs_never_pass_the_limit_and_all_get_a_turn(replicas, monkeypatch):
    monkeypatch.setattr(turns, "POLL_S", 0.05)
    one, two, _ = replicas
    going, most, order = 0, 0, []

    async def query(t, project, n):
        nonlocal going, most
        run, since = f"{project}/{n}", float(n)
        while t.take(project, "warehouse", run, since) is not None:
            await t.wait(project, "warehouse", run, since)
        async with t.hold("warehouse", run):
            going += 1
            most = max(most, going)
            order.append(n)
            await asyncio.sleep(0.01)
            going -= 1

    async def crowd():
        both = Turns(one), Turns(two)
        await asyncio.wait_for(asyncio.gather(*(query(both[n % 2], "ab"[n % 2], n) for n in range(24))), 30)
        assert not both[0]._waiting and not both[1]._waiting

    asyncio.run(crowd())
    assert most == 2 and sorted(order) == list(range(24))
    assert one._q("select * from connection_turns where scope=?", (one.scope,)) == []


@pytest.fixture
def hub(tmp_path, monkeypatch):
    """A hub with projects a and b on `warehouse`, one query at a time. The
    queries are stood in for: each waits to be let go."""
    going, most, go = [], [0], threading.Event()

    def read(resolve, name, req, on_log=None, pool=None, *, project=None):
        going.append(project)
        most[0] = max(most[0], len(going))
        try:
            while not go.wait(0.01):
                if req.is_cancelled():
                    return ExecResult(False, "cancelled")
            return ExecResult.from_runner({"ok": True, **save_artifact([{"n": 1}], req.out_dir)})
        finally:
            going.remove(project)

    monkeypatch.setattr(sources, "read_source", read)
    monkeypatch.setattr("exuvia.workspace.MAX_PARALLEL", 1)
    with TestClient(create_hub_app(tmp_path / "hub")) as client:
        for project in ("a", "b"):
            client.post("/api/projects", json={"id": project})
        made = client.post(ADMIN, json={"name": "warehouse", "kind": "postgres", "value": URL, "max_queries": 1})
        assert made.status_code == 200, made.text
        client.rid = made.json()[0]["id"]
        for project in ("a", "b"):
            assert client.put(f"{ADMIN}/{client.rid}/grants/{project}").status_code == 200
            client.put(f"/p/{project}/api/nodes/report", json={
                "kind": "sql", "source": "-- connection: warehouse\nselect 1 as n"})
        client.put("/p/b/api/nodes/other", json={"kind": "python", "source": "import exuvia\n\n@exuvia.node\ndef other():\n    return {'n': 2}\n"})
        client.go, client.most = go, most
        yield client
        go.set()


def start(client, project, node="report", wait=0):
    r = client.post(f"/p/{project}/api/nodes/{node}/run", json={"force": True, "wait": wait})
    assert r.status_code == 200, r.text
    return r.json()


def runs(client, project):
    return client.get(f"/p/{project}/api/nodes/report/runs").json()


def until(check, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.02)
    raise AssertionError("not in time")


def busy(client):
    r = client.get(ADMIN).json()[0]
    return r["running"], r["waiting"]


def test_a_query_over_the_limit_waits_and_holds_nothing_up(hub):
    start(hub, "a")
    until(lambda: busy(hub) == (1, 0))
    start(hub, "b")
    until(lambda: busy(hub) == (1, 1))
    waiting = runs(hub, "b")[0]
    assert waiting["status"] == "queued"
    log = hub.get(f"/p/b/api/runs/{waiting['id']}").json()["log"]
    assert "waiting for a turn: warehouse runs at most 1 query at once" in log

    # The project's one run slot is free for its other nodes meanwhile.
    start(hub, "b", "other", wait=60)
    assert hub.get("/p/b/api/nodes/other/runs").json()[0]["status"] == "success"
    assert busy(hub) == (1, 1)

    hub.go.set()
    until(lambda: all(runs(hub, p)[0]["status"] == "success" for p in "ab"))
    assert hub.most[0] == 1 and busy(hub) == (0, 0)


def test_a_waiting_run_can_be_stopped(hub):
    start(hub, "a")
    until(lambda: busy(hub) == (1, 0))
    start(hub, "b")
    until(lambda: busy(hub) == (1, 1))
    run = runs(hub, "b")[0]["id"]
    assert hub.post(f"/p/b/api/runs/{run}/cancel").status_code == 200
    until(lambda: busy(hub) == (1, 0))
    assert runs(hub, "b")[0]["status"] == "failed" and runs(hub, "b")[0]["error"] == "cancelled"
    # And so can the one that runs: its turn is free again.
    assert hub.post(f"/p/a/api/runs/{runs(hub, 'a')[0]['id']}/cancel").status_code == 200
    until(lambda: busy(hub) == (0, 0))


def test_the_limit_is_an_admins_to_set_and_travels_with_the_hub(hub, tmp_path):
    def limit(rid, value):
        return hub.put(f"{ADMIN}/{rid}/limit", json={"max_queries": value})

    assert limit(hub.rid, 5).json()[0]["max_queries"] == 5
    assert limit(hub.rid, 0).status_code == 422 and limit(hub.rid, 1.5).status_code == 422
    assert limit("missing", 5).status_code == 400
    secret = {"name": "TOKEN", "kind": "secret", "value": "x"}
    assert hub.post(ADMIN, json={**secret, "max_queries": 2}).status_code == 400
    assert [r["name"] for r in hub.get(ADMIN).json()] == ["warehouse"]  # not half made
    # A new login keeps the limit, and project editors do not see it.
    kept = hub.put(f"{ADMIN}/{hub.rid}", json={"kind": "postgres", "value": URL + "2"}).json()[0]
    assert kept["max_queries"] == 5
    assert "max_queries" not in hub.get("/api/projects/a/resources").json()[0]
    entry = next(e for e in hub.get("/api/admin/audit").json()["entries"] if e["action"] == "resource.limit" and e["outcome"] == "ok")
    assert entry["detail"] == {"max_queries": 5} and entry["target_name"] == "warehouse"

    h = hub.app.state.hub
    h.resources.dump_to(tmp_path / "copy.db")
    with sqlite3.connect(tmp_path / "copy.db") as con:
        tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
        assert "connection_turns" not in tables
        assert con.execute("select max_queries from connection_limits").fetchall() == [(5,)]
    assert limit(hub.rid, None).json()[0]["max_queries"] is None
    h.resources.replace_from(tmp_path / "copy.db")
    assert hub.get(ADMIN).json()[0]["max_queries"] == 5
    hub.delete(f"{ADMIN}/{hub.rid}")
    assert h.resources._q("select * from connection_limits") == []
