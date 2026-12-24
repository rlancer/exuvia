"""The timeline: posts a node makes with exuvia.post, kept with the run that
made them when it succeeds, each view pinned to the runs it showed then."""

import asyncio
import io
import json
import textwrap
from pathlib import Path

import pyarrow.ipc as ipc
import pytest
from fastapi.testclient import TestClient

import exuvia
from exuvia import timeline
from exuvia.agent import Agent
from exuvia.arrowstream import MEDIA_TYPE
from exuvia.server import _needed_role, create_app
from exuvia.workspace import Workspace

from test_engine import run

LEVEL = '''
import duckdb
import exuvia
from pathlib import Path

@exuvia.node()
def level():
    """What level.txt says."""
    return duckdb.sql(f"select {int(Path('level.txt').read_text())}::bigint as v")
'''

ALERTS = '''
import exuvia

@exuvia.node()
def alerts(level: "duckdb.DuckDBPyRelation"):
    v = int(level.fetchall()[0][0])
    if v > 5:
        exuvia.post(f"**level** is {v}", view="board")
    if v > 50:
        raise RuntimeError("far too high")
    return {"v": v}
'''

APP_V1 = "export default function App() { return <div>one</div>; }\n"
APP_V2 = "export default function App() { return <div>two</div>; }\n"


def project(root: Path, level: int = 7) -> Path:
    (root / "nodes").mkdir(parents=True, exist_ok=True)
    (root / "exuvia.json").write_text(json.dumps({"name": "p", "stages": {"reports": ["alerts"]}}), encoding="utf-8")
    for name, body in (("level", LEVEL), ("alerts", ALERTS)):
        (root / "nodes" / f"{name}.py").write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")
    board = root / "views" / "board"
    board.mkdir(parents=True, exist_ok=True)
    (board / "view.json").write_text(json.dumps({"title": "Board", "reads": ["level"]}), encoding="utf-8")
    (board / "App.tsx").write_text(APP_V1, encoding="utf-8")
    (root / "level.txt").write_text(str(level), encoding="utf-8")
    return root


def scheduled(ws, level: int | None = None) -> None:
    """A scheduled run of alerts (and level before it) at ``level``."""
    if level is not None:
        (ws.project.root / "level.txt").write_text(str(level), encoding="utf-8")
    run(ws, ["level", "alerts"], force={"level", "alerts"}, trigger="schedule")


def arrow_rows(r) -> list[dict]:
    return ipc.open_stream(io.BytesIO(r.content)).read_all().to_pylist()


def test_a_successful_run_keeps_its_posts_with_the_view_pinned(tmp_path):
    root = project(tmp_path)
    with TestClient(create_app(root)) as client:
        ws = client.app.state.ws
        scheduled(ws)
        got = client.get("/api/timeline").json()
        assert got["more"] is False and got["counts"] == {"nodes": {"alerts": 1}, "nodes_by_hand": {}, "by_hand": 0, "total": 1}
        (first,) = got["posts"]
        level_run = ws.store.last_success("level")
        assert first["node"] == "alerts" and first["trigger"] == "schedule" and first["by_hand"] is False
        assert first["markdown"] == "**level** is 7" and first["stage"] == "reports"
        assert first["run_id"] == ws.store.last_success("alerts")["id"]
        assert first["view"] == {
            "name": "board", "title": "Board", "problem": None,
            "outputs": {"level": {"run_id": level_run["id"], "state": "fresh"}}, "not_fresh": [],
        }
        assert "posted 1 to the timeline" in ws.store.run(first["run_id"])["log"]

        # The output and the view's code change; the first post keeps showing what it showed.
        (root / "views" / "board" / "App.tsx").write_text(APP_V2, encoding="utf-8")
        ws.reload()
        scheduled(ws, 9)
        second, again = client.get("/api/timeline").json()["posts"]
        assert again["id"] == first["id"] and second["markdown"] == "**level** is 9"

        old = client.get(f"/api/timeline/{first['id']}/view").json()
        new = client.get(f"/api/timeline/{second['id']}/view").json()
        assert {f["path"]: f["source"] for f in old["sources"]}["App.tsx"] == APP_V1
        assert {f["path"]: f["source"] for f in new["sources"]}["App.tsx"] == APP_V2
        assert old["entry"] == "App.tsx" and old["reads"] == ["level"] and old["hash"] != new["hash"]
        assert old["bundle"]["ok"] is True and new["bundle"]["ok"] is True
        assert old["bundle"]["code"] != new["bundle"]["code"]
        assert old["outputs"][0]["run_id"] == level_run["id"] and old["outputs"][0]["kind"] == "table"

        for post, want in ((first, 7), (second, 9)):
            r = client.get(f"/api/timeline/{post['id']}/data/level", headers={"Accept": MEDIA_TYPE})
            assert r.status_code == 200 and arrow_rows(r) == [{"v": want}]
            r = client.post(f"/api/timeline/{post['id']}/query", json={"sql": "select v from level"})
            assert r.status_code == 200 and r.json()["rows"] == [[want]]

        # Only what the view reads, as for a view.
        r = client.get(f"/api/timeline/{first['id']}/data/alerts")
        assert r.status_code == 403
        r = client.post(f"/api/timeline/{first['id']}/query", json={"sql": "select * from alerts"})
        assert r.status_code == 400
        assert client.get("/api/timeline/nope/view").status_code == 404

        # The node's card says when it last posted.
        nodes = {n["name"]: n for n in client.get("/api/project").json()["nodes"]}
        assert nodes["alerts"]["posted"]["count"] == 2 and nodes["level"]["posted"] is None


def test_a_failed_run_posts_nothing_and_a_cached_one_nothing_new(tmp_path):
    root = project(tmp_path)
    ws = Workspace(root)
    scheduled(ws)
    assert len(ws.store.posts()) == 1
    scheduled(ws, 60)  # alerts posts, then raises
    assert ws.store.last_run("alerts")["status"] == "failed"
    assert len(ws.store.posts()) == 1
    (root / "level.txt").write_text("8", encoding="utf-8")
    scheduled(ws)
    assert [p["body"] for p in ws.store.posts()] == ["**level** is 8", "**level** is 7"]
    run(ws, ["alerts"], trigger="schedule")  # fresh: not run again, so no post
    assert len(ws.store.posts()) == 2


def test_posts_from_runs_someone_asked_for_are_hidden_unless_asked_for(tmp_path):
    root = project(tmp_path)
    with TestClient(create_app(root)) as client:
        ws = client.app.state.ws
        scheduled(ws)
        run(ws, ["alerts"], force={"alerts"})  # by hand: trigger manual
        got = client.get("/api/timeline").json()
        assert [p["trigger"] for p in got["posts"]] == ["schedule"]
        assert got["counts"] == {"nodes": {"alerts": 2}, "nodes_by_hand": {"alerts": 1}, "by_hand": 1, "total": 2}
        mine = client.get("/api/timeline", params={"by_hand": "true"}).json()["posts"]
        assert [(p["trigger"], p["by_hand"]) for p in mine] == [("manual", True), ("schedule", False)]
        # A run's own posts, by hand or not (the inspector's Runs tab).
        manual = ws.store.last_success("alerts")["id"]
        assert [p["trigger"] for p in client.get("/api/timeline", params={"run": manual}).json()["posts"]] == ["manual"]
        # The card counts only what the timeline shows.
        nodes = {n["name"]: n for n in client.get("/api/project").json()["nodes"]}
        assert nodes["alerts"]["posted"]["count"] == 1


def test_a_cascade_posts_as_the_run_that_set_it_off(tmp_path):
    ws = Workspace(project(tmp_path))
    scheduled(ws)
    # level run by hand: alerts reruns as a cascade, and its post is hidden
    # like the manual run's own would be, under that run's trigger.
    (tmp_path / "level.txt").write_text("8", encoding="utf-8")
    run(ws, ["level"], force={"level"})
    assert ws.store.runs_for("alerts")[0]["trigger"] == "cascade"
    shown = timeline.listing(ws)["posts"]
    assert [p["markdown"] for p in shown] == ["**level** is 7"]
    mine = timeline.listing(ws, by_hand=True)["posts"]
    assert [(p["markdown"], p["trigger"], p["by_hand"]) for p in mine][0] == ("**level** is 8", "manual", True)
    # A schedule's cascade posts to everyone.
    (tmp_path / "level.txt").write_text("9", encoding="utf-8")
    run(ws, ["level"], force={"level"}, trigger="schedule")
    assert [(p["markdown"], p["trigger"]) for p in timeline.listing(ws)["posts"]][0] == ("**level** is 9", "cascade")


def test_filters_and_pages(tmp_path):
    root = project(tmp_path)
    with TestClient(create_app(root)) as client:
        ws = client.app.state.ws
        for level in (6, 7, 8):
            scheduled(ws, level)
        page = client.get("/api/timeline", params={"limit": 2}).json()
        assert [p["markdown"] for p in page["posts"]] == ["**level** is 8", "**level** is 7"] and page["more"]
        rest = client.get("/api/timeline", params={"limit": 2, "before": page["posts"][-1]["created_at"]}).json()
        assert [p["markdown"] for p in rest["posts"]] == ["**level** is 6"] and not rest["more"]
        assert len(client.get("/api/timeline", params={"node": "alerts"}).json()["posts"]) == 3
        assert client.get("/api/timeline", params={"node": "level"}).json()["posts"] == []
        assert len(client.get("/api/timeline", params={"stage": "reports"}).json()["posts"]) == 3
        assert client.get("/api/timeline", params={"stage": "nope"}).status_code == 404


def test_paging_does_not_skip_the_rest_of_a_run_that_posted_several(tmp_path):
    """``before`` is the last post's ``created_at``: the posts of one run
    must not share it, or those past the page's end are never shown."""
    root = project(tmp_path)
    (root / "nodes" / "alerts.py").write_text(
        ALERTS.replace('exuvia.post(f"**level** is {v}", view="board")',
                       'for i in range(3):\n            exuvia.post(f"post {i}")'),
        encoding="utf-8",
    )
    with TestClient(create_app(root)) as client:
        scheduled(client.app.state.ws)
        seen, before = [], None
        while True:
            page = client.get("/api/timeline", params={"limit": 2, **({"before": before} if before else {})}).json()
            seen += [p["markdown"] for p in page["posts"]]
            if not page["more"]:
                break
            before = page["posts"][-1]["created_at"]
        assert seen == ["post 0", "post 1", "post 2"]


def test_a_post_naming_a_view_that_does_not_exist_keeps_its_text(tmp_path):
    root = project(tmp_path)
    (root / "nodes" / "alerts.py").write_text(
        ALERTS.replace('view="board"', 'view="nope"').lstrip(), encoding="utf-8"
    )
    ws = Workspace(root)
    scheduled(ws)
    (post,) = ws.store.posts()
    assert post["body"] == "**level** is 7" and post["view"]["problem"] == "there is no view named nope"
    assert timeline.public(post)["view"]["problem"] == "there is no view named nope"
    with pytest.raises(ValueError):
        timeline.view_snapshot(ws, post["id"])


def test_post_outside_a_run_prints(capsys, monkeypatch):
    # Outside a run: a test that ran a node in this process may have left its runtime set.
    monkeypatch.setattr(exuvia, "_runtime", None)
    exuvia.post("hello *there*", view="board")
    assert "not in a node run" in capsys.readouterr().out
    with pytest.raises(ValueError):
        exuvia.post("   ")
    with pytest.raises(TypeError):
        exuvia.post(3)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        exuvia.post("x", view="Not A View")
    with pytest.raises(ValueError):
        exuvia.post("x" * (timeline.MAX_CHARS + 1))


def test_post_inside_a_run_is_capped(monkeypatch):
    monkeypatch.setattr(exuvia, "_runtime", {"node": "n", "params": {}})
    for i in range(timeline.MAX_POSTS):
        exuvia.post(f"post {i}")
    with pytest.raises(RuntimeError):
        exuvia.post("one too many")
    assert len(exuvia._runtime["posts"]) == timeline.MAX_POSTS


def test_what_a_runner_sends_is_checked_again():
    raw = [
        {"markdown": "ok", "view": "board"},
        {"markdown": "bad view", "view": "../x"},
        {"markdown": ""},
        "not a post",
        {"markdown": "y" * (timeline.MAX_CHARS + 10)},
        *({"markdown": f"{i}"} for i in range(20)),
    ]
    got = timeline.clean(raw)
    assert len(got) == timeline.MAX_POSTS
    assert got[0] == {"markdown": "ok", "view": "board"} and got[1] == {"markdown": "bad view", "view": None}
    assert len(got[2]["markdown"]) == timeline.MAX_CHARS
    assert timeline.clean("nope") == []


def test_viewers_can_read_and_query_the_timeline():
    class Req:
        def __init__(self, method, path):
            self.method = method
            self.url = type("U", (), {"path": path})()

    assert _needed_role(Req("POST", "/p/x/api/timeline/abc123/query")) == "viewer"
    assert _needed_role(Req("GET", "/p/x/api/timeline")) == "viewer"
    assert _needed_role(Req("POST", "/p/x/api/timeline/abc123/query/more")) == "editor"


def test_the_agent_reads_the_timeline(tmp_path):
    root = project(tmp_path)
    agent = Agent(Workspace(root))
    scheduled(agent.ws)

    async def call(name, args):
        agent.ws.bus.bind(asyncio.get_running_loop())
        return await agent._call(name, args)

    ok, text, extra = asyncio.run(call("read_timeline", {"node": "alerts"}))
    got = json.loads(text)
    assert ok and extra == {"node": "alerts"} and got["hidden_by_hand"] == 0
    (post,) = got["posts"]
    assert post["markdown"] == "**level** is 7" and post["created_at"].endswith("Z") and post["view"]["name"] == "board"
    ok, text, _ = asyncio.run(call("read_timeline", {"since": "2999-01-01"}))
    assert ok and json.loads(text)["posts"] == [] and "exuvia.post" in json.loads(text)["note"]
    ok, text, _ = asyncio.run(call("read_timeline", {"since": "yesterday"}))
    assert not ok and "ISO" in text
    ok, text, _ = asyncio.run(call("read_timeline", {"node": "nope"}))
    assert not ok
    assert "## Timeline" in agent.instructions() and "exuvia.post" in agent.instructions()


def test_the_agent_pages_back_through_the_timeline(tmp_path):
    """read_timeline's ``next_before`` reads every post once, a page at a
    time, though a run's posts are a microsecond apart."""
    import time

    agent = Agent(Workspace(project(tmp_path)))
    now = time.time()
    rows = [
        {"id": f"{run}{seq}", "run_id": run, "node": "alerts", "seq": seq, "trigger": "schedule",
         "created_at": now - hours * 3600 - seq * 1e-6, "body": f"{run} {seq}"}
        for run, hours, n in (("a", 0, 3), ("b", 1, 4), ("c", 2, 1)) for seq in range(n)
    ]
    agent.ws.store.add_posts(rows)
    seen, args = [], {"limit": 2}
    for _ in range(10):
        ok, text, _ = asyncio.run(agent._call("read_timeline", args))
        got = json.loads(text)
        assert ok, text
        seen += [p["id"] for p in got["posts"]]
        if not got["more"]:
            assert "next_before" not in got
            break
        args = {"limit": 2, "before": got["next_before"]}
    assert seen == [r["id"] for r in rows]
    ok, text, _ = asyncio.run(agent._call("read_timeline", {"before": "last week"}))
    assert not ok and "before" in text


def test_a_timeline_cursor_reads_back_as_the_time_it_was_made_from():
    """``next_before`` is the last post's stored time exactly, whatever the
    clock said: a time rounded to microseconds skipped a post of the run."""
    from exuvia.agent import _cursor, _instant

    for i in range(5000):
        ts = 1_796_551_933.0 + i * 0.0001237 - (i % 4) * 1e-6
        assert _instant(_cursor(ts)) == ts
    assert _cursor(1_796_551_933.25) == "2026-12-06T10:12:13.250000000Z"
    assert _instant("2026-03-02") == _instant("2026-03-02T00:00:00Z") == _instant("2026-03-02T01:00:00+01:00")
    assert _instant("2026-03-02T00:00:00.25") - _instant("2026-03-02") == 0.25


def test_a_database_from_before_the_timeline_gets_its_table(tmp_path):
    from exuvia.db import SQLiteDatabase, migrate, schema_version
    from exuvia.store import STEPS, TABLES

    db = SQLiteDatabase(tmp_path / "x.db")
    migrate(db, "store", STEPS[:1])
    db.query("drop table posts")  # a database written before this step existed
    assert not db.columns("posts") and schema_version(db, "store") == 1
    migrate(db, "store", STEPS)
    assert schema_version(db, "store") == len(STEPS) and "body" in db.columns("posts")
    assert set(TABLES) >= {"posts"}
