"""Two callers writing a backup's or a mirror's records at once (exuvia/backup.py
TargetStore): a request's status and a run in the background in one hub, or
two replicas of a hub on one database. Each test makes the interleaving
happen every time: the callers meet at a barrier right after a read, or a
caller is given what it would have read before the other one's commit."""

import os
import threading
import uuid

import pytest

from exuvia.backup import BackupError, BackupStore, TargetStore
from exuvia.db import SQLiteDatabase
from exuvia.mirrors import MirrorStore

PG_URL = os.environ.get("EXUVIA_TEST_POSTGRES_URL", "")
# one: both callers on one connection (one hub process); two: a connection
# each (two processes on one SQLite file, two replicas on one Postgres).
BACKENDS = ["sqlite-one", "sqlite-two"] + (["postgres"] if PG_URL else [])
KINDS = ["backup", "mirror"]


@pytest.fixture
def callers(request, tmp_path):
    """make(kind) -> two stores of one target, as the backend has them."""
    backend = request.param
    scope = f"race-{uuid.uuid4().hex[:12]}"  # the Postgres database is shared by the test workers
    dbs: list = []

    def db():
        if backend == "postgres":
            from exuvia.db import PostgresDatabase

            dbs.append(PostgresDatabase(PG_URL))
        elif backend == "sqlite-two" or not dbs:
            dbs.append(SQLiteDatabase(tmp_path / "hub.db"))
        return dbs[-1]

    def make(kind):
        first = db()
        second = first if backend == "sqlite-one" else db()
        if kind == "backup":
            return BackupStore(first, scope), BackupStore(second, scope)
        return MirrorStore(first, scope, "u1"), MirrorStore(second, scope, "u1")

    make.backend = backend
    yield make
    for d in {id(d): d for d in dbs}.values():
        d.close()


def together(*calls, timeout=30.0):
    """Run each call in a thread of its own; each one's result or exception."""
    out: list = [None] * len(calls)

    def go(i, call):
        try:
            out[i] = call()
        except BaseException as e:  # noqa: BLE001 - the test looks at it
            out[i] = e

    threads = [threading.Thread(target=go, args=(i, c)) for i, c in enumerate(calls)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout)
        assert not t.is_alive(), "a caller hung"
    return out


def meet_after_read(store, barrier, nth=1):
    """``store``'s ``nth`` read of its projects waits there for the other caller's."""
    real = store.projects
    calls = []

    def projects():
        rows = real()
        calls.append(1)
        if len(calls) == nth:
            barrier.wait(timeout=10)
        return rows

    store.projects = projects


def stale(store, method, value, times=None):
    """``store.<method>()`` answers ``value`` (``times``: that many times), as a
    read made before another caller's commit would."""
    real = getattr(store, method)
    calls = []

    def read():
        calls.append(1)
        return value() if times is None or len(calls) <= times else real()

    setattr(store, method, read)


def ok(results):
    for r in results:
        if isinstance(r, BaseException):
            raise r
    return results


@pytest.mark.parametrize("callers", BACKENDS, indirect=True)
@pytest.mark.parametrize("kind", KINDS)
def test_two_callers_adding_the_same_project_both_get_its_one_row(callers, kind):
    a, b = callers(kind)
    barrier = threading.Barrier(2)
    meet_after_read(a, barrier)
    meet_after_read(b, barrier)
    want = [("p1", "Sales", True), ("p2", "Ops", False)]
    ra, rb = ok(together(lambda: a.ensure(want), lambda: b.ensure(want)))
    assert {p: r["folder"] for p, r in ra.items()} == {"p1": "sales", "p2": "ops"}
    assert {p: r["folder"] for p, r in rb.items()} == {"p1": "sales", "p2": "ops"}
    rows = TargetStore.projects(a)
    assert sorted(rows) == ["p1", "p2"] and not rows["p2"]["included"]


@pytest.mark.parametrize("callers", BACKENDS, indirect=True)
@pytest.mark.parametrize("kind", KINDS)
def test_a_project_made_again_gets_one_new_folder_however_many_callers_see_it(callers, kind):
    a, b = callers(kind)
    a.ensure([("p1", "Sales", True)])
    a.forget_project("p1", 1.0)
    barrier = threading.Barrier(2)
    meet_after_read(a, barrier)
    meet_after_read(b, barrier)
    want = [("p1", "Sales", True)]
    ra, rb = ok(together(lambda: a.ensure(want), lambda: b.ensure(want)))
    # Its own new folder, never its old one handed back by the second caller
    # deleting the row the first one made.
    assert ra["p1"]["folder"] == rb["p1"]["folder"] == "sales-2"
    rows = TargetStore.projects(a)
    assert rows["p1"]["folder"] == "sales-2" and rows["p1"]["deleted_at"] is None


@pytest.mark.parametrize("callers", BACKENDS, indirect=True)
@pytest.mark.parametrize("kind", KINDS)
def test_a_folder_taken_by_a_commit_the_caller_did_not_see_is_not_given_twice(callers, kind):
    a, b = callers(kind)
    assert a.ensure([("p1", "Sales", True)])["p1"]["folder"] == "sales"
    # b read the projects before a's commit, outside its transaction and in it.
    stale(b, "projects", lambda: {}, times=2)
    assert b.ensure([("p2", "Sales", True)])["p2"]["folder"] == "sales-2"
    assert {p: r["folder"] for p, r in TargetStore.projects(a).items()} == {"p1": "sales", "p2": "sales-2"}


@pytest.mark.skipif(not PG_URL, reason="needs EXUVIA_TEST_POSTGRES_URL: concurrent transactions")
@pytest.mark.parametrize("callers", ["postgres"], indirect=True)
@pytest.mark.parametrize("kind", KINDS)
def test_two_replicas_give_two_new_projects_of_one_name_two_folders(callers, kind):
    a, b = callers(kind)
    barrier = threading.Barrier(2)
    # Both read inside their transactions before either inserts: both pick "sales".
    meet_after_read(a, barrier, nth=2)
    meet_after_read(b, barrier, nth=2)
    ra, rb = ok(together(lambda: a.ensure([("p1", "Sales", True)]), lambda: b.ensure([("p2", "Sales", True)])))
    assert sorted([ra["p1"]["folder"], rb["p2"]["folder"]]) == ["sales", "sales-2"]


@pytest.mark.parametrize("callers", BACKENDS, indirect=True)
@pytest.mark.parametrize("kind", KINDS)
def test_a_run_state_change_keeps_what_another_caller_wrote_meanwhile(callers, kind):
    a, b = callers(kind)
    before = a.state()
    b.put_state(failures=3, last_error="boom", due_at=10.0)
    stale(a, "state", lambda: dict(before))  # read before b's commit
    a.put_state(due_at=20.0)
    st = b.state()
    assert (st["failures"], st["last_error"], st["due_at"]) == (3, "boom", 20.0)
    with pytest.raises(TypeError):
        a.put_state(nope=1)


@pytest.mark.parametrize("callers", BACKENDS, indirect=True)
@pytest.mark.parametrize("kind", KINDS)
def test_a_settings_change_keeps_what_another_caller_wrote_meanwhile(callers, kind):
    a, b = callers(kind)
    b.put_settings({"remote": "https://example.com/r.git", "token": "sealed", "enabled": True}, "bob", 1.0)
    stale(a, "settings", lambda: None)  # read before b's commit
    a.put_settings({"branch": "main"}, "alice", 2.0)
    s = b.settings()
    assert (s["remote"], s["token"], s["enabled"], s["branch"]) == ("https://example.com/r.git", "sealed", 1, "main")
    assert (s["updated_by"], s["updated_at"]) == ("alice", 2.0)


@pytest.mark.parametrize("callers", BACKENDS, indirect=True)
@pytest.mark.parametrize("kind", KINDS)
def test_a_folder_set_by_hand_is_refused_once_taken_or_pushed_meanwhile(callers, kind):
    a, b = callers(kind)
    rows = a.ensure([("p1", "Sales", True)])
    before = {"p1": dict(rows["p1"])}
    b.ensure([("p2", "Ops", True)])
    # p2 took "ops" after a read the projects: the folder is another project's.
    stale(a, "projects", lambda: {k: dict(v) for k, v in before.items()})
    with pytest.raises(BackupError, match="the folder ops is another project's"):
        a.set_project("p1", folder="ops")
    # p1 was pushed after a read it: its folder stays.
    b.record("p1", ok=True, head="h", revision="r1", commit="c1", error=None, now=3.0)
    with pytest.raises(BackupError, match="stays as it is once the project is pushed"):
        a.set_project("p1", folder="crm")
    assert TargetStore.projects(b)["p1"]["folder"] == "sales"
