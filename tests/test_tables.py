"""Editable tables (exuvia/tables.py): saving rows, conflicts, publishing them as the node's output, and keeping them whatever becomes of its code."""

from __future__ import annotations

import asyncio
import json
import os
import textwrap
import threading
import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from exuvia import tables, tablespec, transfer
from exuvia.db import PostgresDatabase, SQLiteDatabase
from exuvia.project import Project
from exuvia.server import create_app, create_hub_app
from exuvia.store import Store
from exuvia.workspace import Workspace

PG_URL = os.environ.get("EXUVIA_TEST_POSTGRES_URL", "")

THEMES = '''
    import exuvia
    import pandas as pd

    @exuvia.node
    def themes():
        return pd.DataFrame({"theme_id": ["ai", "gold", "rates"], "name": ["AI", "Gold", "Rates"], "exposure": [10.0, 5.0, 2.5]})
'''
NOTES = '''
    import exuvia

    @exuvia.node(
        key="theme_id",
        rows_from="themes",
        editable={
            "theme_id": "text",
            "status": {"choices": ["pending", "reviewed"], "default": "pending"},
            "note": "text",
            "exposure": {"type": "number", "override": True, "help": "In place of the source's"},
        },
    )
    def notes():
        """What we think of each theme."""
'''
JOINED = """
    -- Themes with what people said of them
    select t.theme_id, n.status, n.note,
           case when n.exposure_is_set then n.exposure else t.exposure end as exposure
    from themes t left join notes n using (theme_id) order by 1
"""


def write(root: Path, rel: str, body: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")


def ok(r):
    assert r.status_code < 300, (r.status_code, r.text)
    return r.json()


def until(what, seconds=8.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if got := what():
            return got
        time.sleep(0.02)
    raise AssertionError("it did not happen")


class Desk:
    """A person at the table's editor, by its API."""

    def __init__(self, client: TestClient, root: Path):
        self.c, self.root = client, root

    def send(self, edits, name="notes", request_id=None):
        return self.c.post(f"/api/tables/{name}/rows", json={"request_id": request_id or uuid.uuid4().hex, "edits": edits})

    def put(self, theme, base=0, unset=(), name="notes", **values):
        return ok(self.send([{"key": {"theme_id": theme}, "base": base, "set": values, "unset": list(unset)}], name))

    def page(self, name="notes", **q):
        return ok(self.c.get(f"/api/tables/{name}", params=q))

    def row(self, theme, name="notes"):
        return next((r["row"] for r in self.page(name)["rows"] if r["key"]["theme_id"] == theme), None)

    def applied(self, name="notes"):
        return until(lambda: (st := self.page(name)["state"])["status"] == "applied" and st)

    def run(self, node, **body):
        return ok(self.c.post(f"/api/nodes/{node}/run", json={"wait": 60, **body}))

    def sql(self, sql):
        r = ok(self.c.post("/api/query", json={"sql": sql}))
        return r["rows"]

    def runs(self, node="notes"):
        return ok(self.c.get(f"/api/nodes/{node}/runs"))


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(tables, "QUIET_S", 0.05)
    write(tmp_path, "exuvia.json", '{"name": "t"}')
    write(tmp_path, "nodes/themes.py", THEMES)
    write(tmp_path, "nodes/notes.py", NOTES)
    write(tmp_path, "nodes/joined.sql", JOINED)
    return tmp_path


@pytest.fixture
def desk(project):
    with TestClient(create_app(project)) as c:
        d = Desk(c, project)
        d.applied()  # empty, and there to be read from the start
        d.run("themes")
        yield d


# -- the declaration --------------------------------------------------------------

def declared(tmp_path, args):
    write(tmp_path, "nodes/t.py", f"import exuvia\n@exuvia.node({args})\ndef t(): ...\n")
    return Project(tmp_path).load().nodes["t"]


def test_a_table_is_a_push_node_with_typed_columns(tmp_path):
    n = declared(tmp_path, "key='id', editable={'id': 'str', 'kind': ['a', 'b'], 'n': {'type': 'int', 'default': 3}, 'on': 'date'}")
    assert n.parse_error is None and n.push and n.key == ["id"]
    assert [(c["name"], c["type"], c["required"]) for c in n.editable["columns"]] == [
        ("id", "text", True), ("kind", "text", False), ("n", "integer", False), ("on", "date", False)]
    assert n.editable["columns"][1]["choices"] == ["a", "b"] and n.editable["apply"] == "auto" and n.editable["rows_from"] is None


@pytest.mark.parametrize("args, said", [
    ("editable={'id': 'text', 'n': 'text'}", "needs a `key`"),
    ("key='x', editable={'id': 'text', 'n': 'text'}", "doesn't declare"),
    ("key='id', editable={'id': 'text'}", "besides its key"),
    ("key='id', editable={'id': 'number', 'n': 'text'}", "text, integer or date"),
    ("key='id', editable={'id': 'text', 'n': 'blob'}", "one of text, integer"),
    ("key='id', editable={'id': 'text', 'n': {'type': 'integer', 'default': 'x'}}", "the default of n: must be a whole number"),
    ("key='id', editable={'id': 'text', 'n': {'type': 'text', 'width': 3}}", "unknown settings width"),
    ("key='id', editable={'id': 'text', 'n': {'type': 'number', 'override': True, 'default': 1}}", "takes no default"),
    ("key='id', editable={'id': 'text', 'n': {'type': 'number', 'override': True}, 'n_is_set': 'boolean'}", "two columns would be named n_is_set"),
    ("key='id', editable={'id': 'text', 'n': 'text'}, partition_by='id'", "can't have partition_by"),
    ("key='id', editable={'id': 'text', 'n': 'text'}, schedule='0 * * * *'", "no schedule"),
    ("key='id', editable={'id': 'text', 'n': 'text'}, apply='later'", "`apply` is"),
    ("key='id', editable={'id': 'text', 'n': 'text'}, rows_from='t'", "names another node"),
    ("key='id', rows_from='x'", "declare its columns"),
])
def test_what_a_declaration_refuses(tmp_path, args, said):
    assert said in (declared(tmp_path, args).parse_error or "")


@pytest.mark.parametrize("kind, good, kept, bad", [
    ("text", "x", "x", 3), ("integer", 4.0, 4, 4.5), ("integer", -(2**53) + 1, -(2**53) + 1, 2**53), ("number", 1, 1.0, float("inf")),
    ("number", 2.5, 2.5, True), ("boolean", False, False, 0), ("date", "2027-01-31", "2027-01-31", "31/01/2027"),
    ("datetime", "2027-01-31T10:00+01:00", "2027-01-31T09:00:00", "soon"), ("text", None, None, "\ud800"),
])
def test_values_by_type(kind, good, kept, bad):
    col = {"name": "c", "type": kind}
    assert tablespec.check_value(col, good) == kept
    with pytest.raises(ValueError):
        tablespec.check_value(col, bad)


# -- saving and publishing ----------------------------------------------------------

def test_saved_rows_join_the_source_in_sql_and_python(desk):
    write(desk.root, "nodes/py.py", """
        import exuvia

        @exuvia.node
        def py(themes, notes):
            return themes.merge(notes, on="theme_id", how="left", suffixes=("", "_said"))[["theme_id", "note", "exposure_said"]]
    """)
    desk.run("joined")
    assert desk.sql("select * from joined where note is not null") == []
    saved = desk.put("ai", note="crowded", exposure=12)
    assert saved["revision"] == 1 and saved["rows"][0]["row"]["values"] == {
        "theme_id": "ai", "status": "pending", "note": "crowded", "exposure": 12.0}
    st = desk.applied()
    assert st["published"] == st["revision"] == 1
    # What had been built on it runs again by itself.
    until(lambda: desk.sql("select * from joined where note is not null") == [["ai", "pending", "crowded", 12.0]])
    desk.run("py")
    assert desk.sql("select * from py order by 1") == [["ai", "crowded", 12.0], ["gold", None, None], ["rates", None, None]]


def test_no_override_null_and_a_value_are_three_things(desk):
    desk.put("ai", exposure=1)
    desk.put("gold", exposure=None)
    desk.put("rates", note="as it is")
    desk.applied()
    said = lambda: desk.sql("select theme_id, exposure, exposure_is_set from notes order by 1")  # noqa: E731
    assert said() == [["ai", 1.0, True], ["gold", None, True], ["rates", None, False]]
    desk.run("joined")
    assert [r[3] for r in desk.sql("select * from joined")] == [1.0, None, 2.5]
    desk.put("ai", base=desk.row("ai")["revision"], unset=["exposure"])  # reset to the source's
    desk.applied()
    assert said()[0] == ["ai", None, False]
    until(lambda: desk.sql("select exposure from joined where theme_id='ai'") == [[10.0]])


def test_a_save_is_whole_or_not_at_all(desk):
    r = desk.send([
        {"key": {"theme_id": "ai"}, "base": 0, "set": {"note": "fine"}},
        {"key": {"theme_id": "gold"}, "base": 0, "set": {"status": "maybe", "exposure": "lots"}},
        {"key": {"theme_id": " "}, "base": 0, "set": {"nope": 1}},
        {"key": {"theme_id": "ai"}, "base": 0, "set": {"note": "twice"}},
    ])
    assert r.status_code == 422
    errors = r.json()["detail"]["errors"]
    assert {(e["index"], e["column"]) for e in errors} == {(1, "status"), (1, "exposure"), (2, "theme_id"), (3, "theme_id")}
    assert next(e for e in errors if e["column"] == "status")["message"] == "must be one of pending, reviewed"
    assert desk.page()["state"]["revision"] == 0 and desk.row("ai") is None


def test_the_second_of_two_people_is_told(desk):
    first = desk.put("ai", note="mine")["rows"][0]["row"]["revision"]
    desk.put("ai", base=first, note="hers")
    r = desk.send([{"key": {"theme_id": "gold"}, "base": 0, "set": {"note": "ok"}}, {"key": {"theme_id": "ai"}, "base": first, "set": {"note": "his"}}])
    assert r.status_code == 409
    (c,) = r.json()["detail"]["conflicts"]
    assert c["index"] == 1 and c["key"] == {"theme_id": "ai"} and c["now"]["values"]["note"] == "hers"
    assert desk.row("gold") is None and desk.row("ai")["values"]["note"] == "hers"
    # Added by both at once, and changed after somebody deleted it.
    assert desk.send([{"key": {"theme_id": "ai"}, "base": 0, "set": {"note": "new?"}}]).status_code == 409
    ok(desk.send([{"key": {"theme_id": "ai"}, "base": c["now"]["revision"], "delete": True}]))
    gone = desk.send([{"key": {"theme_id": "ai"}, "base": c["now"]["revision"], "set": {"note": "late"}}])
    assert gone.status_code == 409 and gone.json()["detail"]["conflicts"][0]["now"] is None


def test_many_at_once_lose_nothing(desk):
    """Twelve people add to one row as fast as they can: each edit is saved once, on top of the one before."""
    codes = []

    def add(i):
        while True:
            row = desk.row("ai")
            note = (row["values"].get("note") or "") if row else ""
            r = desk.send([{"key": {"theme_id": "ai"}, "base": row["revision"] if row else 0, "set": {"note": f"{note}{i:x}"}}])
            codes.append(r.status_code)
            if r.status_code != 409:
                return

    threads = [threading.Thread(target=add, args=(i,)) for i in range(12)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert set(codes) <= {200, 409} and codes.count(200) == 12
    assert sorted(desk.row("ai")["values"]["note"]) == sorted("0123456789ab")
    assert desk.page()["state"]["revision"] == 12


def test_the_same_request_twice_is_saved_once(desk):
    edit = [{"key": {"theme_id": "ai"}, "base": 0, "set": {"note": "once"}}]
    first = ok(desk.send(edit, request_id="request-1"))
    again = ok(desk.send(edit, request_id="request-1"))  # the answer was lost
    assert again["replayed"] and again["revision"] == first["revision"] == 1 and again["rows"] == first["rows"]
    other = desk.send([{**edit[0], "set": {"note": "another"}}], request_id="request-1")
    assert other.status_code == 400 and "already used" in other.json()["detail"]
    # Nothing changed, nothing saved.
    assert ok(desk.send([{**edit[0], "base": 1}]))["revision"] == 1


def test_a_batch_is_one_version_and_a_run_keeps_the_one_it_started_on(desk):
    write(desk.root, "nodes/slow.py", """
        import pathlib
        import time
        import exuvia

        @exuvia.node(cascade=False)
        def slow(notes):
            pathlib.Path("started").write_text("x")
            while not pathlib.Path("go").exists():
                time.sleep(0.02)
            return {"notes": sorted(notes["note"])}
    """)
    before = len(desk.runs())
    ok(desk.send([{"key": {"theme_id": t}, "base": 0, "set": {"note": f"{t} 1"}} for t in ("ai", "gold", "rates")]))
    desk.applied()
    assert len(desk.runs()) == before + 1
    used = desk.runs()[0]
    ok(desk.c.post("/api/nodes/slow/run", json={}))
    until(lambda: (desk.root / "started").exists())
    desk.put("ai", base=1, note="ai 2")
    desk.applied()
    (desk.root / "go").write_text("x")
    run = until(lambda: (r := desk.runs("slow")[0])["status"] == "success" and r)
    assert ok(desk.c.get("/api/nodes/slow/data"))["value"] == {"notes": ["ai 1", "gold 1", "rates 1"]}
    inputs = desk.c.app.state.ws.store.run(run["id"])["inputs"]
    assert inputs["notes"] == used["artifact_id"] != desk.runs()[0]["artifact_id"]
    assert used["receipt"]["table_revision"] == 1


def test_publishing_runs_nothing_that_can_only_fail(project):
    """A new project publishes its empty table by itself: what also reads a node that never ran waits for that node."""
    write(project, "nodes/alone.sql", "select count(*) as n from notes")
    write(project, "nodes/after_joined.sql", "select count(*) as n from joined")
    with TestClient(create_app(project)) as c:
        d = Desk(c, project)
        d.applied()
        until(lambda: [r["status"] for r in d.runs("alone")] == ["success"])
        d.put("ai", note="hold")
        d.applied()
        until(lambda: d.sql("select n from alone") == [[1]])
        assert d.runs("joined") == [] and d.runs("after_joined") == []
        d.run("themes")
        until(lambda: [r["status"] for r in d.runs("after_joined")] == ["success"])
        assert [r["status"] for r in d.runs("joined")] == ["success"]


def test_a_run_makes_the_first_version_of_a_table_it_reads(project, monkeypatch):
    """With no server to have published it (``exuvia run``), or before one has."""
    monkeypatch.setattr(tables.Publisher, "look", lambda self: None)
    ws = Workspace(project)
    try:
        ws.executor.start()
        finals = asyncio.run(ws.run(["joined"], pull_upstream=True))
        assert finals["joined"]["status"] == "success", finals["joined"]["error"]
        assert ws.store.last_success("notes")["rows"] == 0
    finally:
        ws.executor.close()
        ws.store.close()


def test_edits_wait_for_apply_when_told_to(desk):
    write(desk.root, "nodes/notes.py", NOTES.replace('rows_from="themes",', 'rows_from="themes", apply="manual",'))
    until(lambda: desk.page()["apply"] == "manual")
    desk.put("ai", note="not yet")
    time.sleep(0.4)
    st = desk.page()["state"]
    assert (st["status"], st["revision"], st["published"]) == ("waiting", 1, 0)
    assert desk.sql("select count(*) from notes") == [[0]]
    assert ok(desk.c.post("/api/tables/notes/publish"))["status"] == "applied"
    assert desk.sql("select note from notes") == [["not yet"]]
    # A change to the code is not an edit: with none waiting, it needs nobody.
    write(desk.root, "nodes/notes.py", NOTES.replace('rows_from="themes",', 'rows_from="themes", apply="manual",').replace('"note": "text",', '"note": "text", "by": "text",'))
    until(lambda: "by" in [c["name"] for c in desk.page()["columns"]] and desk.page()["state"]["status"] == "applied")
    assert desk.sql('select "by" from notes') == [[None]]


def test_a_save_survives_a_restart_before_it_is_published(project, monkeypatch):
    monkeypatch.setattr(tables, "QUIET_S", 60.0)
    with TestClient(create_app(project)) as c:
        d = Desk(c, project)
        d.applied()
        d.put("ai", note="kept")
        assert d.page()["state"]["status"] == "waiting" and d.c.app.state.ws.busy
    with TestClient(create_app(project)) as c:
        d = Desk(c, project)
        assert d.row("ai")["values"]["note"] == "kept"
        d.applied()
        assert d.sql("select note from notes") == [["kept"]]


def test_publishing_that_fails_keeps_the_last_version_and_tries_again(desk, monkeypatch):
    desk.put("ai", note="first")
    desk.applied()
    monkeypatch.setattr(tables, "RETRY_S", (0.3,))
    real, tried = tablespec.arrow_table, []

    def broken(*a):
        tried.append(1)
        if len(tried) == 1:
            raise OSError("the disk is full")
        return real(*a)

    monkeypatch.setattr(tablespec, "arrow_table", broken)
    desk.put("ai", base=1, note="second")
    until(lambda: tried)
    assert desk.sql("select note from notes") == [["first"]]  # still there to be read
    assert desk.row("ai")["values"]["note"] == "second"  # and the edit is kept
    desk.applied()
    assert len(tried) == 2 and desk.sql("select note from notes") == [["second"]]


def test_a_failure_is_said_on_the_node(desk, monkeypatch):
    monkeypatch.setattr(tables, "RETRY_S", ())
    ws = desk.c.app.state.ws
    monkeypatch.setattr(ws, "_enforce_key", lambda *a, **k: (_ for _ in ()).throw(OSError("the disk is full")))
    desk.put("ai", note="x")
    st = until(lambda: (s := desk.page()["state"])["status"] == "failed" and s)
    assert "the disk is full" in st["error"] and not st["refused"]
    monkeypatch.undo()
    assert ok(desk.c.post("/api/tables/notes/publish"))["status"] == "applied"


@pytest.fixture(params=["sqlite", "postgres"])
def servers(request, project, monkeypatch):
    """Two servers over one database, as a hub being replaced has for a moment."""
    if request.param == "postgres":
        if not PG_URL:
            pytest.skip("needs EXUVIA_TEST_POSTGRES_URL")
        schema = f"t_{uuid.uuid4().hex[:10]}"
        admin = PostgresDatabase(PG_URL)
        admin.query(f'create schema "{schema}"')
        url = f"{PG_URL}{'&' if '?' in PG_URL else '?'}options=-csearch_path%3D{schema}"
        dbs = [PostgresDatabase(url) for _ in range(2)]
    else:
        dbs = [SQLiteDatabase(project / "shared.db") for _ in range(2)]
    both = [Workspace(project, recover_interrupted=False) for _ in dbs]
    for ws, db in zip(both, dbs, strict=True):
        ws.store.close()
        ws.store = Store(db)
    yield both
    for ws in both:
        ws.store.close()
    if request.param == "postgres":
        admin.query(f'drop schema "{schema}" cascade')
        admin.close()


def test_two_servers_on_one_database_lose_nothing(servers):
    """Each save is the next revision, whichever server makes it, on the row as the one before left it."""
    wrong = []

    def add(ws, letters):
        for x in letters:
            while True:
                (row,) = tables.rows(ws, "notes") or [None]
                try:
                    tables.save(ws, "notes", [{"key": {"theme_id": "ai"}, "base": row["revision"] if row else 0,
                                               "set": {"note": (row["data"]["note"] if row else "") + x}}], request_id=f"request-{x}")
                    break
                except tables.Conflict:
                    continue
                except Exception as e:  # noqa: BLE001 - a thread's error is the test's
                    wrong.append(e)
                    return

    words = ["abcdef", "ghijkl"]
    threads = [threading.Thread(target=add, args=(ws, w)) for ws, w in zip(servers, words, strict=True)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not wrong
    n, (row,) = tables.snapshot(servers[0], "notes")
    assert n == row["revision"] == 12 and sorted(row["data"]["note"]) == sorted("".join(words))
    # One request that reached both is saved once.
    edit = [{"key": {"theme_id": "gold"}, "base": 0, "set": {"note": "x"}}]
    got = [tables.save(ws, "notes", edit, request_id="request-both") for ws in servers]
    assert [g["revision"] for g in got] == [13, 13] and [g["replayed"] for g in got] == [False, True]


# -- the page ---------------------------------------------------------------------

def test_the_page_lists_the_source_beside_what_was_entered(desk):
    desk.put("gold", note="shiny")
    desk.put("old", note="no longer a theme")
    p = desk.page()
    assert [(r["key"]["theme_id"], r["source"] and r["source"]["name"], r["row"] and r["row"]["values"]["note"]) for r in p["rows"]] == [
        ("ai", "AI", None), ("gold", "Gold", "shiny"), ("old", None, "no longer a theme"), ("rates", "Rates", None)]
    assert p["rows"][1]["source"]["exposure"] == 5.0
    assert p["counts"] == {"all": 4, "missing": 2, "entered": 2, "unmatched": 1} and p["total"] == 4
    keys = lambda **q: [r["key"]["theme_id"] for r in desk.page(**q)["rows"]]  # noqa: E731
    assert keys(show="missing") == ["ai", "rates"] and keys(show="unmatched") == ["old"] and keys(show="entered") == ["gold", "old"]
    assert keys(find="SHIN") == ["gold"] and keys(find="rat") == ["rates"] and keys(limit=2, offset=1) == ["gold", "old"]
    assert p["read_by"] == ["joined"]


def test_a_source_with_a_key_on_many_rows_and_one_that_has_not_run(desk):
    write(desk.root, "nodes/themes.py", """
        import exuvia
        import pandas as pd

        @exuvia.node
        def themes():
            return pd.DataFrame({"theme_id": ["ai", "ai", None], "name": ["AI", "AI", "?"], "exposure": [1.0, 2.0, 3.0]})
    """)
    desk.run("themes", force=True)
    (row,) = desk.page()["rows"]
    assert row["source"] == {"name": "AI", "exposure": None}  # what its rows agree on
    desk.put("ai", note="x")
    write(desk.root, "nodes/notes.py", NOTES.replace('"themes"', '"nowhere"'))
    p = until(lambda: (p := desk.page())["source"]["error"] and p)
    write(desk.root, "nodes/notes.py", NOTES)
    until(lambda: not desk.page()["source"]["error"])
    with pytest.MonkeyPatch.context() as m:  # what went wrong inside is for the log, not the page
        m.setattr(tables, "_joined", lambda *a: (_ for _ in ()).throw(OSError("/srv/secret/path")))
        broken = desk.page()
    assert "couldn't be read" in broken["source"]["error"] and "secret" not in json.dumps(broken)
    assert [r["key"]["theme_id"] for r in broken["rows"]] == ["ai"]
    assert "no node named nowhere" in p["source"]["error"] and [r["key"]["theme_id"] for r in p["rows"]] == ["ai"]


def test_keys_of_several_columns_and_dates(project):
    write(project, "nodes/calls.py", """
        import exuvia

        @exuvia.node(key=["day", "desk"], editable={"desk": "integer", "day": "date", "call": "text", "at": "datetime"}, rows_from={"node": "days", "show": ["px"]})
        def calls(): ...
    """)
    write(project, "nodes/days.sql", "select d::date as day, x::int as desk, 1.25::decimal(9, 2) as px, 'z' as other from (values ('2027-01-02', 1), ('2027-01-01', 2)) t(d, x)")
    with TestClient(create_app(project)) as c:
        d = Desk(c, project)
        d.run("days")
        key = {"day": "2027-01-01", "desk": 2}
        ok(d.send([{"key": key, "base": 0, "set": {"call": "up", "at": "2027-01-01T09:30"}}], "calls"))
        p = d.page("calls")
        assert [(r["key"], r["source"], bool(r["row"])) for r in p["rows"]] == [
            (key, {"px": 1.25}, True), ({"day": "2027-01-02", "desk": 1}, {"px": 1.25}, False)]
        d.applied("calls")
        assert d.sql("select call, day + 1 = date '2027-01-02', \"at\" from calls") == [["up", True, "2027-01-01T09:30:00"]]


def test_pasted_text_is_checked_before_it_is_saved(desk):
    desk.put("ai", note="there", status="reviewed")
    got = ok(desk.c.post("/api/tables/notes/check", json={"rows": [
        {"theme_id": "ai", "note": "there", "status": ""},
        {"theme_id": "gold", "status": "REVIEWED", "exposure": "1,234.5"},
        {"theme_id": "rates", "exposure": "many"},
        {"theme_id": "", "note": "whose?"},
        {"theme_id": "gold"},
        {"theme_id": "ai", "colour": "red"},
    ]}))["rows"]
    assert [r["status"] for r in got] == ["same", "new", "wrong", "wrong", "wrong", "wrong"]
    assert got[1]["edit"] == {"key": {"theme_id": "gold"}, "base": 0, "set": {"status": "reviewed", "exposure": 1234.5}}
    assert [r["errors"][0]["message"] for r in got[2:]] == ["must be a number", "needs a value", "is the same row as number 2", "is not a column of this table"]
    assert desk.page()["state"]["revision"] == 1
    ok(desk.send([got[1]["edit"]]))
    assert desk.row("gold")["values"]["exposure"] == 1234.5


def test_limits(desk, monkeypatch):
    monkeypatch.setattr(tables, "MAX_ROWS", 2)
    r = desk.send([{"key": {"theme_id": str(i)}, "base": 0, "set": {}} for i in range(3)])
    assert r.status_code == 400 and "up to 2 rows, and this would make 3" in r.json()["detail"]
    r = desk.send([{"key": {"theme_id": "a"}, "base": 0, "set": {"note": "x" * 10_001}}])
    assert r.json()["detail"]["errors"][0]["message"] == "can have up to 10,000 characters"
    monkeypatch.setattr(tables, "MAX_ROW_BYTES", 100)
    r = desk.send([{"key": {"theme_id": "a"}, "base": 0, "set": {"note": "x" * 200}}])
    assert r.status_code == 422 and desk.page()["state"]["revision"] == 0


# -- what happened to it -------------------------------------------------------------

def test_the_state_says_whether_what_reads_it_has_caught_up(desk):
    desk.put("ai", note="x")
    st = until(lambda: (s := desk.page()["state"])["status"] == "applied" and not s["updating"] and s)
    assert not st["behind"] and desk.sql("select note from joined where theme_id = 'ai'") == [["x"]]
    write(desk.root, "nodes/joined.sql", "select error('no') as note from notes")
    desk.put("ai", base=1, note="y")
    st = until(lambda: (s := desk.page()["state"])["behind"] and s)
    assert st["status"] == "applied" and not st["updating"], "the rows are in use: what reads them is what failed"
    write(desk.root, "nodes/joined.sql", JOINED)
    desk.put("ai", base=2, note="z")
    seen = []
    until(lambda: seen.append(s := desk.page()["state"]) or (s["revision"] == s["published"] == 3 and not s["updating"] and not s["behind"]))
    assert desk.sql("select note from joined where theme_id = 'ai'") == [["z"]]
    assert all(s["updating"] or s["status"] != "applied" or s["published"] == 3 for s in seen[1:])


def test_what_follows_is_being_updated_before_its_run_is_recorded(desk, monkeypatch):
    real = Workspace.run

    async def run(self, *args, **kw):
        if kw.get("trigger") == "cascade":
            await asyncio.sleep(0.3)  # a slow database
        return await real(self, *args, **kw)

    monkeypatch.setattr(Workspace, "run", run)
    desk.put("ai", note="x")
    until(lambda: (s := desk.page()["state"])["status"] == "applied" and not s["updating"])
    assert desk.sql("select note from joined where theme_id = 'ai'") == [["x"]]


def test_changes_to_one_row_are_undone_one_after_another(desk):
    for base, note in ((0, "a"), (1, "b"), (2, "c")):
        desk.put("ai", base=base, note=note)
    undo = lambda n: desk.c.post("/api/tables/notes/revert", json={"request_id": uuid.uuid4().hex, "revision": n})  # noqa: E731
    assert undo(2).status_code == 409, "a later change is not lost"
    assert [ok(undo(n))["rows"][0]["row"] and desk.row("ai")["values"]["note"] for n in (3, 2)] == ["b", "a"]
    ok(undo(1))
    assert desk.row("ai") is None


def test_every_save_is_kept_and_can_be_undone(desk):
    desk.put("ai", note="one")
    desk.put("ai", base=1, note="two")
    ok(desk.send([{"key": {"theme_id": "ai"}, "base": 2, "delete": True}, {"key": {"theme_id": "gold"}, "base": 0, "set": {"note": "new"}}]))
    log = ok(desk.c.get("/api/tables/notes/changes"))
    assert [s["revision"] for s in log["saves"]] == [3, 2, 1] and not log["more"]
    (ai, gold) = log["saves"][0]["rows"]
    assert ai["before"]["note"] == "two" and ai["after"] is None and gold["before"] is None and gold["after"]["note"] == "new"
    undo = lambda n: desk.c.post("/api/tables/notes/revert", json={"revision": n, "request_id": uuid.uuid4().hex})  # noqa: E731
    assert undo(1).status_code == 409  # it was changed since
    assert ok(undo(3))["revision"] == 4
    assert desk.row("ai")["values"]["note"] == "two" and desk.row("gold") is None
    log = ok(desk.c.get("/api/tables/notes/changes", params={"key": json.dumps({"theme_id": "ai"}), "limit": 2}))
    assert [(s["revision"], s["reverts"], s["reverted"]) for s in log["saves"]] == [(4, 3, False), (3, None, True)] and log["more"]
    assert undo(99).status_code == 404


def test_saves_are_undone_one_after_another(desk):
    """A save can be undone once those after it were: its rows are as it left them again."""
    undo = lambda n, rid=None: desk.c.post("/api/tables/notes/revert", json={"revision": n, "request_id": rid or uuid.uuid4().hex})  # noqa: E731
    desk.put("ai", note="one")
    desk.put("ai", base=1, note="two")
    ok(desk.send([{"key": {"theme_id": "ai"}, "base": 2, "delete": True}]))
    assert undo(2).status_code == undo(1).status_code == 409
    assert ok(undo(3))["revision"] == 4 and desk.row("ai")["values"]["note"] == "two"
    first, again = (ok(undo(2, "undo-the-second")) for _ in range(2))  # the answer was lost
    assert first["revision"] == again["revision"] == 5 and again["replayed"] and desk.row("ai")["values"]["note"] == "one"
    ok(undo(1))
    assert desk.row("ai") is None
    assert undo(2).status_code == 409


def test_rows_outlive_refreshes_retention_and_the_node_itself(desk):
    desk.put("ai", note="keep me", exposure=1)
    desk.put("gone", note="unmatched")
    desk.applied()
    desk.run("themes", force=True)
    ok(desk.c.put("/api/storage/retention", json={"keep_versions": 0}))
    # 409 while a run is under way: the one of `joined` that follows from `themes`.
    until(lambda: desk.c.post("/api/storage/retention/apply", json={}).status_code == 200)
    assert desk.sql("select note from notes order by 1") == [["keep me"], ["unmatched"]]
    ok(desk.c.delete("/api/nodes/notes"))
    assert desk.c.get("/api/tables/notes").status_code == 404
    write(desk.root, "nodes/notes.py", NOTES)
    until(lambda: desk.c.get("/api/tables/notes").status_code == 200)
    assert desk.row("ai")["values"] == {"theme_id": "ai", "status": "pending", "note": "keep me", "exposure": 1.0}
    assert len(ok(desk.c.get("/api/tables/notes/changes"))["saves"]) == 2


def test_a_declaration_the_rows_do_not_fit_loses_none_of_them(desk):
    desk.put("ai", status="reviewed", note="hold", exposure=3)
    desk.applied()
    n = len(desk.runs())
    # Without a choice that is in use, and without a column.
    changed = NOTES.replace('["pending", "reviewed"]', '["pending", "done"]').replace('"note": "text",', "")
    write(desk.root, "nodes/notes.py", changed)
    st = until(lambda: (s := desk.page()["state"])["status"] == "failed" and s)
    assert st["refused"] and "ai: status must be one of pending, done" in st["error"]
    p = desk.page()
    assert p["problems"] == [{"key": {"theme_id": "ai"}, "column": "status", "message": "must be one of pending, done"}]
    assert desk.sql("select note, status from notes") == [["hold", "reviewed"]]  # the last version stays
    graph = ok(desk.c.get("/api/project"))
    assert next(x for x in graph["nodes"] if x["name"] == "notes")["state"] == "failed"
    # Refused once, not again and again.
    write(desk.root, "nodes/other.sql", "select 1 as x")
    until(lambda: any(x["name"] == "other" for x in ok(desk.c.get("/api/project"))["nodes"]))
    time.sleep(0.3)
    assert len(desk.runs()) == n + 1
    # Put right by hand, it is published; the column that went is still kept.
    desk.put("ai", base=1, status="done")
    desk.applied()
    assert desk.sql("select status, exposure from notes") == [["done", 3.0]]
    assert desk.row("ai")["values"]["note"] == "hold"
    # A column more is published by itself, with its default.
    write(desk.root, "nodes/notes.py", changed.replace('"exposure": {', '"team": {"type": "text", "default": "macro"}, "exposure": {'))
    until(lambda: desk.page()["state"]["status"] == "applied" and "team" in [c["name"] for c in desk.page()["columns"]])
    assert desk.sql("select team from notes") == [["macro"]]


def test_another_key_is_refused_and_put_back(desk):
    desk.put("ai", note="n")
    desk.applied()
    write(desk.root, "nodes/notes.py", NOTES.replace('key="theme_id"', 'key="note"').replace('rows_from="themes",', ""))
    st = until(lambda: (s := desk.page()["state"])["status"] == "failed" and s)
    assert "was entered under the key theme_id, which is now note" in st["error"] and desk.page()["rows"] == []
    write(desk.root, "nodes/notes.py", NOTES)
    until(lambda: desk.page()["key"] == ["theme_id"])
    desk.applied()
    assert desk.row("ai")["values"]["note"] == "n"
    # Its node no longer says it failed.
    assert next(x for x in ok(desk.c.get("/api/project"))["nodes"] if x["name"] == "notes")["state"] == "fresh"


def test_nothing_else_writes_a_table(desk):
    for path, kw in [("push", {"json": [{"theme_id": "x"}]}), ("run", {"json": {}}), ("files", {"params": {"filename": "a.txt"}, "content": b"x"})]:
        r = desk.c.post(f"/api/nodes/notes/{path}", **kw)
        assert r.status_code == 400 and "editable table" in r.text, (path, r.text)
    r = desk.c.post("/api/push-batches", json={"nodes": ["notes"]})
    assert r.status_code == 400 and "editable table" in r.text
    assert desk.send([{"key": {"theme_id": "ai"}, "base": 0}], "themes").status_code == 400
    assert desk.send([{"key": {"theme_id": "ai"}, "base": 0}], "nope").status_code == 404


def test_rows_travel_in_a_full_export_only(desk, tmp_path):
    desk.put("ai", note="carried")
    desk.applied()
    ws = desk.c.app.state.ws
    for tier, there in (("full", True), ("code", False)):
        path, _, _ = transfer.build(ws, tier, project_id="t")
        try:
            import zipfile

            with zipfile.ZipFile(path) as z:
                assert any(n.endswith("nodes/notes.py") for n in z.namelist())
                recs = [n for n in z.namelist() if n.endswith(transfer.RECORDS)]
                assert bool(recs) is there and not any(b"carried" in z.read(n) for n in z.namelist() if not n.endswith((".db", ".parquet")))
                if recs:
                    z.extract(recs[0], tmp_path / "out")
                    records = tmp_path / "out" / recs[0]
        finally:
            path.unlink()
    other = Store(SQLiteDatabase(tmp_path / "other.db"))
    transfer.load_records(records, other)
    assert json.loads(other.db.query("select data from table_rows")[0]["data"])["note"] == "carried"
    assert other.db.query("select count(*) as n from table_changes")[0]["n"] == 1
    other.close()


# -- who may ---------------------------------------------------------------------------

def test_a_person_may_and_an_agents_token_may_not(tmp_path, monkeypatch):
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setattr(tables, "QUIET_S", 0.05)
    as_ = lambda who: {"X-Forwarded-User": who, "X-Forwarded-Email": f"{who}@example.com"}  # noqa: E731
    with TestClient(create_hub_app(tmp_path / "hub")) as c:
        ok(c.post("/api/projects", json={"id": "lab", "name": "Lab"}, headers=as_("ada")))
        write(tmp_path / "hub" / "lab", "nodes/notes.py", NOTES)
        until(lambda: c.get("/p/lab/api/tables/notes", headers=as_("ada")).status_code == 200)
        body = {"request_id": "request-1", "edits": [{"key": {"theme_id": "ai"}, "base": 0, "set": {"note": "hi"}}]}
        token = ok(c.post("/api/me/tokens", json={"name": "agent"}, headers=as_("ada")))["token"]
        r = c.post("/p/lab/api/tables/notes/rows", json=body, headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 403 and "only people can change the rows of notes" in r.text
        ok(c.put("/api/projects/lab/sharing/people", json={"email": "bob@example.com", "role": "viewer"}, headers=as_("ada")))
        assert c.post("/p/lab/api/tables/notes/rows", json=body, headers=as_("bob")).status_code == 403
        saved = ok(c.post("/p/lab/api/tables/notes/rows", json=body, headers=as_("ada")))
        assert saved["rows"][0]["row"]["updated_by"] == "ada"
        got = ok(c.get("/p/lab/api/tables/notes/changes", headers=as_("bob")))  # who can see the output can see where it came from
        assert got["saves"][0]["saved_by"] == "ada"
