"""Hub mode: many projects, one tick, export/restore, and the HTTP surface a
host app drives (parameters, as-of runs, backfill, schedules set from the UI)."""

import io
import json
import tarfile
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from exuvia.server import create_app, create_hub_app

from links import link_folder

PRICES = '''import exuvia


@exuvia.node(params=["as_of"])
def prices():
    """One row per day."""
    import pandas as pd

    day = exuvia.param("as_of")
    return pd.DataFrame({"as_of": [day], "px": [int(day[-2:])]})
'''


def template(root: Path) -> Path:
    t = root / "templates" / "dated"
    (t / "nodes").mkdir(parents=True)
    (t / "exuvia.json").write_text(
        json.dumps({"name": "template", "timezone": "America/New_York",
                    "params": {"as_of": {"type": "date", "default": "today"}}}),
        encoding="utf-8",
    )
    (t / "nodes" / "prices.py").write_text(PRICES, encoding="utf-8")
    (t / "AGENTS.md").write_text("Prices come from the test fixture.", encoding="utf-8")
    return root / "templates"


def wait_idle(client: TestClient, timeout: float = 120) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        state = client.get("/api/hub/state").json()
        if not state["busy"]:
            return state
        time.sleep(0.1)
    raise AssertionError("hub stayed busy")


@pytest.fixture
def hub(tmp_path):
    app = create_hub_app(tmp_path / "hub", template(tmp_path))
    with TestClient(app) as client:
        yield client


def test_create_from_template_list_delete(hub):
    assert hub.get("/api/projects").json() == {"projects": [], "templates": ["dated"], "auth": False, "sharing": None, "groups": [],
                                           "hub_env": {"variables": 0, "can_edit": True},
                                               "agent_mcp": {"presets": 0, "can_edit": True}}
    r = hub.post("/api/projects", json={"id": "wf_1", "name": "Put selling", "template": "dated"})
    assert r.status_code == 200 and r.json() == {"id": "wf_1", "name": "Put selling"}
    assert hub.post("/api/projects", json={"id": "wf_1"}).status_code == 409
    assert hub.post("/api/projects", json={"id": "../x"}).status_code == 400
    assert hub.post("/api/projects", json={"id": "wf_2", "template": "nope"}).status_code == 400

    snap = hub.get("/p/wf_1/api/project").json()
    assert snap["name"] == "Put selling" and snap["timezone"] == "America/New_York"
    assert snap["params"][0]["name"] == "as_of" and snap["params"][0]["value"]
    assert [n["name"] for n in snap["nodes"]] == ["prices"]
    assert hub.get("/p/nope/api/project").status_code == 404

    assert hub.delete("/api/projects/wf_1").json() == {"ok": True}
    assert hub.get("/api/projects").json()["projects"] == []


def test_rename_keeps_the_id(hub):
    hub.post("/api/projects", json={"id": "wf", "name": "Put selling", "template": "dated"})
    r = hub.patch("/api/projects/wf", json={"name": " Covered calls "})
    assert r.status_code == 200 and r.json() == {"id": "wf", "name": "Covered calls"}
    assert [(p["id"], p["name"]) for p in hub.get("/api/projects").json()["projects"]] == [("wf", "Covered calls")]
    snap = hub.get("/p/wf/api/project").json()
    assert snap["id"] == "wf" and snap["name"] == "Covered calls"
    [rev, *_] = hub.get("/p/wf/api/code/revisions").json()
    assert rev["path"] == "exuvia.json" and rev["origin"] == "api"
    assert hub.patch("/api/projects/wf", json={"name": "a\nb"}).status_code == 400
    assert hub.patch("/api/projects/wf", json={"name": "x" * 101}).status_code == 400
    assert hub.patch("/api/projects/nope", json={"name": "x"}).status_code == 404
    assert hub.patch("/api/projects/wf", json={"name": ""}).json()["name"] == "wf"
    # The same checks when a project is made or copied.
    assert hub.post("/api/projects", json={"id": "wf_2", "name": "a\nb"}).status_code == 400
    assert not (hub.get("/api/projects").json()["projects"][1:])
    assert hub.post("/api/projects/wf/fork", json={"id": "copy", "name": "x" * 101}).status_code == 400


def test_a_description_and_tags_say_what_a_project_is_about(hub):
    hub.post("/api/projects", json={"id": "wf", "name": "Put selling", "template": "dated"})
    snap = hub.get("/p/wf/api/project").json()
    assert snap["description"] == "" and snap["tags"] == []
    r = hub.patch("/p/wf/api/project", json={"description": "Limits\nfor the desk", "tags": ["#Risk", " put  Selling", "risk", ""]})
    assert r.status_code == 200 and r.json()["name"] == "Put selling"  # what is not sent stays
    snap = hub.get("/p/wf/api/project").json()
    assert snap["description"] == "Limits for the desk" and snap["tags"] == ["risk", "put selling"]
    [listed] = hub.get("/api/projects").json()["projects"]
    assert listed["description"] == "Limits for the desk" and listed["tags"] == ["risk", "put selling"]
    for bad in ({"description": "x" * 501}, {"description": "a\u202eb"}, {"tags": ["x" * 31]}, {"tags": ["a,b"]}, {"tags": [f"t{i}" for i in range(13)]}):
        assert hub.patch("/p/wf/api/project", json=bad).status_code == 400, bad
    # A copy is about the same thing; applying a template leaves both as they are.
    hub.post("/api/projects/wf/fork", json={"id": "copy"})
    assert hub.get("/p/copy/api/project").json()["tags"] == ["risk", "put selling"]
    assert hub.put("/api/projects/copy/template", json={"template": "dated"}).status_code == 200
    copy = hub.get("/p/copy/api/project").json()
    assert copy["description"] == "Limits for the desk" and copy["tags"] == ["risk", "put selling"]
    assert hub.patch("/p/wf/api/project", json={"description": "", "tags": []}).json()["tags"] == []
    assert hub.get("/p/wf/api/project").json()["description"] == ""


def test_apply_template_replaces_code_and_keeps_history(tmp_path, hub):
    hub.post("/api/projects", json={"id": "wf", "name": "Kept name", "template": "dated"})
    base = "/p/wf/api"
    d1 = json.dumps({"as_of": "2026-03-02"})
    hub.post(f"{base}/run", json={"params": {"as_of": "2026-03-02"}})
    wait_idle(hub)
    # A node made in the project, and a newer template: one node changed, one added.
    hub.post(f"{base}/nodes", json={"name": "scratch", "kind": "sql", "deps": ["prices"], "description": "x"})
    nodes = tmp_path / "templates" / "dated" / "nodes"
    (nodes / "prices.py").write_text(PRICES.replace("int(day[-2:])", "int(day[-2:]) * 10"), encoding="utf-8")
    (nodes / "doubled.sql").write_text("-- Twice the price.\nselect px * 2 as px2 from prices\n", encoding="utf-8")

    r = hub.put("/api/projects/wf/template", json={"template": "dated"})
    assert r.status_code == 200 and r.json() == {"id": "wf", "name": "Kept name", "nodes": ["doubled", "prices"]}
    assert hub.put("/api/projects/wf/template", json={"template": "nope"}).status_code == 400
    assert hub.put("/api/projects/missing/template", json={"template": "dated"}).status_code == 404

    snap = hub.get(f"{base}/project", params={"params": d1}).json()
    assert snap["name"] == "Kept name"
    states = {n["name"]: n["state"] for n in snap["nodes"]}
    assert set(states) == {"doubled", "prices"} and states["prices"] != "fresh"  # the code changed
    # The earlier run is still there, and the new code runs for the same date.
    assert [h["run_params"]["as_of"] for h in hub.get(f"{base}/nodes/prices/history").json()] == ["2026-03-02"]
    hub.post(f"{base}/run", json={"params": {"as_of": "2026-03-02"}})
    wait_idle(hub)
    assert hub.get(f"{base}/nodes/doubled/data", params={"params": d1}).json()["rows"] == [[40]]


def test_as_of_runs_history_and_backfill_over_http(hub):
    hub.post("/api/projects", json={"id": "wf", "template": "dated"})
    base = "/p/wf/api"
    d1 = json.dumps({"as_of": "2026-03-02"})

    r = hub.post(f"{base}/run", json={"params": {"as_of": "2026-03-02"}})
    assert r.json()["targets"] == ["prices"] and r.json()["params"] == {"as_of": "2026-03-02"}
    wait_idle(hub)
    assert hub.get(f"{base}/nodes/prices/data", params={"params": d1}).json()["rows"] == [["2026-03-02", 2]]
    assert hub.get(f"{base}/project", params={"params": d1}).json()["nodes"][0]["state"] == "fresh"
    assert hub.post(f"{base}/run", json={"params": {"as_of": "2026-03-02"}}).json()["targets"] == []

    assert hub.post(f"{base}/run", json={"params": {"as_of": "soon"}}).status_code == 400
    assert hub.get(f"{base}/project", params={"params": "[1]"}).status_code == 400

    # A date range (weekdays only): 2026-03-06 is a Friday, 03-09 a Monday.
    r = hub.post(f"{base}/backfill", json={"param": "as_of", "start": "2026-03-06", "end": "2026-03-09"})
    assert r.json()["values"] == ["2026-03-06", "2026-03-09"]
    wait_idle(hub)
    assert hub.get(f"{base}/backfill").json()["backfill"]["state"] == "done"

    hist = hub.get(f"{base}/nodes/prices/history").json()
    assert sorted(h["run_params"]["as_of"] for h in hist) == ["2026-03-02", "2026-03-06", "2026-03-09"]
    seen = hub.get(f"{base}/params").json()["params"][0]["values"]
    assert seen == ["2026-03-09", "2026-03-06", "2026-03-02"]

    q = hub.post(f"{base}/query", json={"sql": 'select "_as_of", px from prices__runs order by 1'})
    assert q.json()["rows"] == [["2026-03-02", 2], ["2026-03-06", 6], ["2026-03-09", 9]]
    assert hub.post(f"{base}/backfill", json={"param": "as_of"}).status_code == 400


def test_schedule_set_from_outside_the_code_and_hub_tick(hub):
    hub.post("/api/projects", json={"id": "wf", "template": "dated"})
    base = "/p/wf/api"
    assert hub.post("/api/schedule/tick").json() == {"started": {}, "next": None}

    r = hub.post(f"{base}/nodes/prices/schedule", json={"cron": "30 16 * * 1-5"})
    assert r.json()["schedule"]["cron"] == "30 16 * * 1-5" and r.json()["schedule"]["source"] == "config"
    assert hub.post(f"{base}/nodes/prices/schedule", json={"cron": "nope"}).status_code == 400

    # The first tick only starts the clock; `next` tells the host when to come back.
    first = hub.post("/api/schedule/tick").json()
    assert first["started"] == {} and first["next"] > time.time()
    node = hub.get(f"{base}/project").json()["nodes"][0]
    assert node["schedule"]["next"] == first["next"]

    # Pause keeps the cron; clearing the override removes the schedule entirely.
    hub.post(f"{base}/nodes/prices/schedule", json={"paused": True})
    assert hub.post("/api/schedule/tick").json()["next"] is None
    hub.post(f"{base}/nodes/prices/schedule", json={"cron": None, "paused": False})
    assert hub.get(f"{base}/project").json()["nodes"][0]["schedule"] is None


def test_one_broken_project_does_not_stop_the_hub_tick(hub, monkeypatch):
    hub.post("/api/projects", json={"id": "good", "template": "dated"})
    hub.post("/api/projects", json={"id": "broken", "template": "dated"})
    hub.post("/p/good/api/nodes/prices/schedule", json={"cron": "30 16 * * 1-5"})
    h = hub.app.state.hub
    get = h.get

    async def get_or_fail(pid):
        if pid == "broken":
            raise RuntimeError("cannot load")
        return await get(pid)

    monkeypatch.setattr(h, "get", get_or_fail)
    r = hub.post("/api/schedule/tick")
    assert r.status_code == 200
    body = r.json()
    # The healthy project still schedules; the broken one is named, not fatal.
    assert body["next"] is not None and body["next"] > time.time()
    assert body["errors"] == {"broken": "RuntimeError: cannot load"}


def test_export_and_restore_round_trip(tmp_path, hub):
    hub.post("/api/projects", json={"id": "wf", "name": "Kept", "template": "dated"})
    v0 = hub.get("/api/hub/state").json()["version"]
    hub.post("/p/wf/api/run", json={"params": {"as_of": "2026-03-02"}})
    state = wait_idle(hub)
    assert state["version"] > v0  # the host can see there is something to persist
    blob = hub.get("/api/hub/export").content

    # A brand-new hub on a different disk, as after a container restart.
    with TestClient(create_hub_app(tmp_path / "elsewhere")) as fresh:
        assert fresh.post("/api/hub/import", content=b"not a tarball").status_code == 400
        assert fresh.post("/api/hub/import", content=blob).json() == {"ok": True, "projects": ["wf"]}
        snap = fresh.get("/p/wf/api/project", params={"params": json.dumps({"as_of": "2026-03-02"})}).json()
        assert snap["name"] == "Kept" and snap["nodes"][0]["state"] == "fresh"
        rows = fresh.get("/p/wf/api/nodes/prices/data", params={"params": json.dumps({"as_of": "2026-03-02"})})
        assert rows.json()["rows"] == [["2026-03-02", 2]]


def test_export_and_restore_a_project_with_no_nodes(tmp_path, hub):
    assert hub.post("/api/projects", json={"id": "a", "name": "Empty"}).status_code == 200
    blob = hub.get("/api/hub/export").content
    with TestClient(create_hub_app(tmp_path / "elsewhere")) as fresh:
        assert fresh.post("/api/hub/import", content=blob).json() == {"ok": True, "projects": ["a"]}
        snap = fresh.get("/p/a/api/project").json()
        assert snap["name"] == "Empty" and snap["nodes"] == []


def test_export_leaves_out_what_a_folder_link_leads_to(tmp_path, hub):
    assert hub.post("/api/projects", json={"id": "a"}).status_code == 200
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / "secret.txt").write_text("s3cret")
    folder = tmp_path / "hub" / "a"
    (folder / "data").mkdir()
    (folder / "data" / "kept.txt").write_text("kept")
    link_folder(folder / "data" / "leaks", tmp_path / "outside")
    with tarfile.open(fileobj=io.BytesIO(hub.get("/api/hub/export").content)) as tar:
        names = tar.getnames()
    assert "a/data/kept.txt" in names and not any("leaks" in n for n in names)


def locked_rmtree(monkeypatch, name: str, times: float):
    """Make removing a folder called ``name`` leave a file behind ``times``
    times, as a file still open on Windows does."""
    import exuvia.hub

    real = exuvia.hub.shutil.rmtree
    left = {"n": times}

    def rmtree(path, ignore_errors=False, **kw):
        real(path, ignore_errors=ignore_errors, **kw)
        path = Path(path)
        if path.name == name and left["n"] > 0:
            left["n"] -= 1
            path.mkdir(exist_ok=True)
            (path / "locked.db").write_text("x", encoding="utf-8")

    monkeypatch.setattr(exuvia.hub.shutil, "rmtree", rmtree)
    monkeypatch.setattr(exuvia.hub, "REMOVE_RETRY_DELAYS", (0, 0))


def test_delete_and_import_wait_for_a_briefly_locked_folder(tmp_path, hub, monkeypatch):
    hub.post("/api/projects", json={"id": "wf", "template": "dated"})
    blob = hub.get("/api/hub/export").content
    locked_rmtree(monkeypatch, "wf", 2)
    assert hub.delete("/api/projects/wf").json() == {"ok": True}
    assert not (tmp_path / "hub" / "wf").exists()
    locked_rmtree(monkeypatch, "wf", 2)
    assert hub.post("/api/hub/import", content=blob).json() == {"ok": True, "projects": ["wf"]}
    assert hub.get("/p/wf/api/project").status_code == 200
    assert not (tmp_path / "hub" / "wf" / "wf").exists()


def test_a_folder_that_stays_locked_is_an_error_not_a_nested_project(tmp_path, hub, monkeypatch):
    hub.post("/api/projects", json={"id": "wf", "template": "dated"})
    blob = hub.get("/api/hub/export").content
    locked_rmtree(monkeypatch, "wf", float("inf"))
    r = hub.post("/api/hub/import", content=blob)
    assert r.status_code == 409 and "still in use" in r.json()["detail"]
    assert not (tmp_path / "hub" / "wf" / "wf").exists()  # not moved inside the leftover folder
    hub.post("/api/projects", json={"id": "other", "template": "dated"})
    assert hub.delete("/api/projects/other").status_code == 200
    (tmp_path / "hub" / "wf" / "nodes").mkdir(exist_ok=True)  # still a project, so delete is allowed
    assert hub.delete("/api/projects/wf").status_code == 409

def test_params_can_be_declared_over_http(hub):
    hub.post("/api/projects", json={"id": "blank"})
    base = "/p/blank/api"
    assert hub.get(f"{base}/params").json() == {"params": []}
    r = hub.put(f"{base}/params/as_of", json={"type": "date", "default": "today", "description": "run date"})
    assert r.json()["params"][0]["name"] == "as_of"
    assert hub.put(f"{base}/params/as_of", json={"type": "date", "default": "never"}).status_code == 400
    assert hub.put(f"{base}/params/Bad-Name", json={"type": "string"}).status_code == 400
    assert hub.patch(f"{base}/project", json={"timezone": "Mars/Olympus"}).status_code == 400
    assert hub.patch(f"{base}/project", json={"timezone": "UTC"}).json()["timezone"] == "UTC"
    assert hub.delete(f"{base}/params/as_of").json() == {"params": []}


def test_agent_notes_and_saved_conversation(tmp_path, hub):
    hub.post("/api/projects", json={"id": "wf", "template": "dated"})
    assert hub.get("/p/wf/api/agent/abc").json() == {"session_id": "abc", "running": False, "events": []}
    agent = hub.app.state.hub._ctxs["wf"].agent  # loaded by the request above
    system = agent.instructions()
    assert "Prices come from the test fixture." in system  # AGENTS.md reaches the agent
    assert "`as_of` (date" in system
    agent.ws.store.save_agent_session("abc", [{"role": "user", "content": "hi"}], [{"type": "user", "text": "hi"}])
    agent.sessions.clear()
    agent.transcripts.clear()
    assert hub.get("/p/wf/api/agent/abc").json()["events"] == [{"type": "user", "text": "hi"}]
    agent.ws.store.save_agent_session("xyz", [], [{"type": "user", "text": "later"}])
    listed = hub.get("/p/wf/api/agent").json()["sessions"]
    assert [(s["id"], s["title"], s["running"]) for s in listed] == [("xyz", "later", False), ("abc", "hi", False)]
    assert [s["id"] for s in hub.get("/p/wf/api/agent", params={"limit": 1}).json()["sessions"]] == ["xyz"]
    assert hub.delete("/p/wf/api/agent/abc").json() == {"ok": True}
    assert hub.get("/p/wf/api/agent/abc").json()["events"] == []
    assert [s["id"] for s in hub.get("/p/wf/api/agent").json()["sessions"]] == ["xyz"]


def test_single_project_app_keeps_its_routes(tmp_path):
    (tmp_path / "nodes").mkdir()
    (tmp_path / "nodes" / "one.sql").write_text("select 1 as x\n", encoding="utf-8")
    with TestClient(create_app(tmp_path)) as client:
        assert [n["name"] for n in client.get("/api/project").json()["nodes"]] == ["one"]
        assert client.post("/api/run-stale").json()["targets"] == ["one"]
        assert client.get("/api/config").json()["scheduler"] in ("internal", "external")
        health = client.get("/healthz").json()
        assert health["ok"] is True and health["mode"] == "serve"


def test_healthz_reports_uptime(hub):
    first = hub.get("/healthz").json()
    assert first["ok"] is True and first["mode"] == "hub"
    assert first["uptime_s"] >= 0
    time.sleep(0.05)
    assert hub.get("/healthz").json()["uptime_s"] > first["uptime_s"]


BROKEN = '''import exuvia


@exuvia.node()
def broken():
    """Always fails."""
    raise ValueError("no data for that day")
'''


def test_run_wait_reports_like_the_agent(hub):
    """An outside agent (Lobster's MCP server) runs a node and waits for the
    same report the built-in agent's run_node returns."""
    hub.post("/api/projects", json={"id": "wf", "template": "dated"})
    base = "/p/wf/api"
    done = hub.post(f"{base}/nodes/prices/run", json={"params": {"as_of": "2026-03-02"}, "wait": 60}).json()
    assert done["ok"] is True and done["running"] is False
    assert done["runs"] == {"prices": "success"} and done["rows"] == 1 and done["run_id"]
    assert done["head"] == [{"as_of": "2026-03-02", "px": 2}]

    assert hub.put(f"{base}/nodes/broken", json={"source": BROKEN, "kind": "python"}).status_code == 200
    failed = hub.post(f"{base}/nodes/broken/run", json={"wait": 60}).json()
    assert failed["ok"] is False and failed["running"] is False
    assert "no data for that day" in (failed["error"] or "") + failed["log_tail"]

    graph = hub.post(f"{base}/run", json={"params": {"as_of": "2026-03-03"}, "force": True, "wait": 60}).json()
    assert graph["ok"] is False and graph["runs"]["prices"] == "success"
    assert [f["node"] for f in graph["failed"]] == ["broken"]

    # Without `wait` the call returns as soon as the run starts.
    assert hub.post(f"{base}/nodes/prices/run", json={}).json() == {"ok": True, "params": {"as_of": hub.get(f"{base}/params").json()["params"][0]["value"]}}
    wait_idle(hub)


def test_guide_serves_the_agent_instructions(hub):
    hub.post("/api/projects", json={"id": "wf", "template": "dated"})
    guide = hub.get("/p/wf/api/guide").json()
    assert "Prices come from the test fixture." in guide["instructions"]
    assert "@exuvia.node" in guide["instructions"]
    assert {"write_node", "run_node", "define_param"} <= {t["name"] for t in guide["tools"]}


def test_an_old_mcp_client_is_told_to_upgrade(hub):
    """exuvia 0.3.10 and older take a hub's address for one project and ask it
    for /api/guide; they show the first 300 characters of the answer."""
    r = hub.get("/api/guide")
    assert r.status_code == 404
    assert len(r.text) <= 300
    assert "exuvia hub" in r.text and "uv tool upgrade exuvia" in r.text and "exuvia@latest" in r.text


def fake_ui(tmp_path, monkeypatch) -> None:
    from exuvia import server

    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<!doctype html><title>workbench</title>", encoding="utf-8")
    (static / "assets" / "app.js").write_text("/*app*/", encoding="utf-8")
    monkeypatch.setattr(server, "STATIC", static)


def test_hub_serves_the_workbench_per_project(tmp_path, monkeypatch):
    """Each project's UI is at /p/<id>/ (it talks to /p/<id>/api); / is the
    hub's home page, the same UI marked as the home, which lists them over
    /api/projects."""
    from exuvia.server import HUB_HOME_META

    fake_ui(tmp_path, monkeypatch)
    with TestClient(create_hub_app(tmp_path / "hub", template(tmp_path))) as hub:
        home = hub.get("/")
        assert home.status_code == 200 and home.headers["content-type"].startswith("text/html")
        assert HUB_HOME_META in home.text and "workbench" in home.text
        hub.post("/api/projects", json={"id": "wf", "name": "Put <selling>", "template": "dated"})
        listing = hub.get("/api/projects").json()
        assert [(p["id"], p["name"]) for p in listing["projects"]] == [("wf", "Put <selling>")]
        assert listing["auth"] is False  # no EXUVIA_API_TOKEN: MCP clients need no token

        page = hub.get("/p/wf/")
        assert page.status_code == 200 and "workbench" in page.text
        assert HUB_HOME_META not in page.text  # a workbench, not the home
        assert hub.get("/p/wf/views").text == page.text  # client-side paths fall back to the page
        assert hub.get("/p/wf", follow_redirects=False).headers["location"] == "/p/wf/"
        assert hub.get("/assets/app.js").text == "/*app*/"
        assert hub.get("/p/nope/").status_code == 404
        # The API keeps its own answers, 404s included.
        assert hub.get("/p/wf/api/project").json()["name"] == "Put <selling>"
        assert hub.get("/p/wf/api/no-such-route").status_code == 404


def test_the_ui_assets_are_cached_for_good_and_gzipped(tmp_path, monkeypatch):
    """The built UI's /assets are named by their content's hash: a browser
    keeps them for a year, and text goes out gzipped (the main script is
    3 MB). The page that names them is asked for again every time, so a
    deploy shows; so is the views runtime, gzipped too."""
    fake_ui(tmp_path, monkeypatch)
    big = "export const x = 1;\n" * 5000
    (tmp_path / "static" / "assets" / "index-abc.js").write_text(big, encoding="utf-8", newline="")
    (tmp_path / "static" / "assets" / "font-abc.woff2").write_bytes(b"\x00" * 2000)
    (tmp_path / "static" / "view-runtime").mkdir()
    (tmp_path / "static" / "view-runtime" / "runtime.js").write_text(big, encoding="utf-8", newline="")
    year = "public, max-age=31536000, immutable"
    for is_hub in (False, True):
        app = create_hub_app(tmp_path / "hub", template(tmp_path)) if is_hub else create_app(template(tmp_path / "serve") / "dated")
        with TestClient(app) as client:
            got = client.get("/assets/index-abc.js", headers={"accept-encoding": "gzip"})
            assert got.status_code == 200 and got.text == big  # httpx decodes it
            assert got.headers["content-encoding"] == "gzip" and got.headers["cache-control"] == year
            assert got.headers["vary"] == "Accept-Encoding" and int(got.headers["content-length"]) < len(big) / 10
            assert got.headers["content-type"].startswith("text/javascript")
            raw = client.get("/assets/index-abc.js", headers={"accept-encoding": "identity"})
            assert "content-encoding" not in raw.headers and raw.content == big.encode()
            assert raw.headers["cache-control"] == year and raw.headers["etag"] == got.headers["etag"]
            again = client.get("/assets/index-abc.js", headers={"if-none-match": got.headers["etag"]})
            assert again.status_code == 304 and again.headers["cache-control"] == year
            font = client.get("/assets/font-abc.woff2", headers={"accept-encoding": "gzip"})
            assert "content-encoding" not in font.headers and font.headers["cache-control"] == year
            part = client.get("/assets/index-abc.js", headers={"accept-encoding": "gzip", "range": "bytes=0-9"})
            assert part.status_code == 206 and part.content == big.encode()[:10]
            assert client.get("/assets/nope.js").status_code == 404
            if is_hub:
                assert client.post("/api/projects", json={"id": "a", "template": "dated"}).status_code == 200
                assert client.get("/").headers["cache-control"] == "no-cache"  # the home page
                assert client.get("/admin").headers["cache-control"] == "no-cache"
                root = "/p/a/"
            else:
                root = "/"
            page = client.get(root)
            assert page.headers["cache-control"] == "no-cache" and "workbench" in page.text
            assert client.get(root + "views").headers["cache-control"] == "no-cache"
            runtime = client.get(root + "api/view-runtime/runtime.js", headers={"accept-encoding": "gzip"})
            assert runtime.headers["content-encoding"] == "gzip" and runtime.headers["cache-control"] == "no-cache"
            assert runtime.text == big


def test_hub_workbench_with_a_token(tmp_path, monkeypatch):
    fake_ui(tmp_path, monkeypatch)
    monkeypatch.setenv("EXUVIA_API_TOKEN", "s3cret")
    with TestClient(create_hub_app(tmp_path / "hub", template(tmp_path))) as hub:
        auth = {"Authorization": "Bearer s3cret"}
        hub.post("/api/projects", json={"id": "wf"}, headers=auth)
        # The page itself is public (like `exuvia serve`'s); its API is not.
        assert hub.get("/p/wf/").status_code == 200
        assert hub.get("/p/wf/api/project").status_code == 401
        # So is the home page; the project list it reads is not.
        assert hub.get("/").status_code == 200
        assert hub.get("/api/projects").status_code == 401
        # Without the token a missing project looks like any other page.
        assert hub.get("/p/nope/").status_code == 200

        assert hub.get("/p/wf/?token=wrong", follow_redirects=False).status_code == 401
        r = hub.get("/p/wf/?token=s3cret", follow_redirects=False)
        assert r.status_code in (302, 307) and r.headers["location"] == "/p/wf/"
        assert hub.cookies.get("exuvia_token") == "s3cret"
        assert hub.get("/p/wf/api/project").status_code == 200
        listing = hub.get("/api/projects").json()
        assert [p["id"] for p in listing["projects"]] == ["wf"] and listing["auth"] is True
        # The home page's sign-in: /?token= keeps the token and goes back to /.
        hub.cookies.clear()
        r = hub.get("/?token=s3cret", follow_redirects=False)
        assert r.status_code in (302, 307) and r.headers["location"] == "/"
        assert hub.get("/api/projects").status_code == 200
        assert hub.get("/p/nope/").status_code == 404


def test_hub_open_to_browsers(tmp_path, monkeypatch):
    # EXUVIA_BROWSER_AUTH=open: a page load hands out the cookie, so nobody
    # types the token; the API still needs the cookie or the token.
    fake_ui(tmp_path, monkeypatch)
    monkeypatch.setenv("EXUVIA_API_TOKEN", "s3cret")
    monkeypatch.setenv("EXUVIA_BROWSER_AUTH", "open")
    with TestClient(create_hub_app(tmp_path / "hub", template(tmp_path))) as hub:
        assert hub.get("/api/projects").status_code == 401
        r = hub.get("/")
        assert r.status_code == 200 and hub.cookies.get("exuvia_token") == "s3cret"
        cookie = r.headers["set-cookie"].lower()
        assert "httponly" in cookie and "samesite=lax" in cookie
        assert hub.get("/api/projects").json()["auth"] is True  # MCP clients still need the token
        assert hub.post("/api/projects", json={"id": "wf"}).status_code == 200
        assert hub.get("/p/wf/api/project").status_code == 200
        # A browser's first stop can be a workbench, too.
        hub.cookies.clear()
        assert hub.get("/p/nope/").status_code == 404
        assert hub.get("/p/wf/api/project").status_code == 200
        # A wrong cookie is replaced by the next page load, not trusted.
        hub.cookies.clear()
        hub.cookies.set("exuvia_token", "wrong")
        assert hub.get("/api/projects").status_code == 401
        hub.get("/")
        assert hub.get("/api/projects").status_code == 200
        # An API caller without either is still turned away.
        hub.cookies.clear()
        assert hub.get("/p/wf/api/project").status_code == 401
        assert hub.get("/p/wf/api/project", headers={"Authorization": "Bearer s3cret"}).status_code == 200


def test_browser_auth_rejects_unknown_modes(tmp_path, monkeypatch):
    fake_ui(tmp_path, monkeypatch)
    monkeypatch.setenv("EXUVIA_API_TOKEN", "s3cret")
    monkeypatch.setenv("EXUVIA_BROWSER_AUTH", "opne")
    with pytest.raises(SystemExit, match="token or open"):
        create_hub_app(tmp_path / "hub", template(tmp_path))


def test_export_carries_a_multi_output_manifest_and_parts(tmp_path, hub):
    hub.post("/api/projects", json={"id": "mo", "name": "Multi"})
    hub.put(
        "/p/mo/api/nodes/fit",
        json={
            "source": "import exuvia\n\n@exuvia.node()\ndef fit():\n    import pandas as pd\n"
            "    return {'preds': pd.DataFrame({'y': [1, 2]}), 'metrics': {'r2': 0.5}}\n",
            "kind": "python",
        },
    )
    assert hub.post("/p/mo/api/nodes/fit/run", json={"wait": 60}).json()["ok"]
    assert hub.get("/p/mo/api/nodes/fit/data", params={"part": "preds"}).json()["total"] == 2
    assert not (tmp_path / "hub" / "mo" / ".exuvia" / "parts").exists()
    blob = hub.get("/api/hub/export").content
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
        names = tar.getnames()
    assert any(n.startswith("mo/.exuvia/artifacts/fit/") and n.endswith(".manifest.json") for n in names)
    assert any(n.startswith("mo/.exuvia/artifacts/fit/parts/") and n.endswith(".parquet") for n in names)
    assert not any("/.exuvia/parts/" in n for n in names)
    with TestClient(create_hub_app(tmp_path / "elsewhere")) as fresh:
        assert fresh.post("/api/hub/import", content=blob).json()["ok"]
        assert fresh.get("/p/mo/api/nodes/fit/data", params={"part": "metrics"}).json()["value"] == {"r2": 0.5}
        assert fresh.get("/p/mo/api/nodes/fit/data", params={"part": "preds"}).json()["total"] == 2


def test_the_admin_page_and_its_settings(tmp_path, monkeypatch):
    """/admin is the UI marked as the admin page; /api/admin/settings tells an
    admin how the server is set up, and never a secret."""
    from exuvia.admin import shown_url
    from exuvia.server import HUB_ADMIN_META, HUB_HOME_META

    fake_ui(tmp_path, monkeypatch)
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_ADMINS", "alice")
    monkeypatch.setenv("EXUVIA_FAILURE_WEBHOOK", "https://hooks.example/T0/secret-hook-1")
    monkeypatch.setenv("EXUVIA_EXECUTOR_URL", "https://runner:secret-pw-2@exec.example:8443/x?token=secret-tok-3")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxyuser:secret-pw-4@proxy.example:3128")
    monkeypatch.setenv("EXUVIA_MAX_PARALLEL", "8")
    # The relay from a mounted file, its login beside it.
    monkeypatch.delenv("EXUVIA_SMTP_URL", raising=False)
    (tmp_path / "smtp-url").write_text("smtp+starttls://smtp.example:587\n", encoding="utf-8")
    monkeypatch.setenv("EXUVIA_SMTP_URL_FILE", str(tmp_path / "smtp-url"))
    monkeypatch.setenv("EXUVIA_SMTP_USERNAME", "secret-user-5")
    monkeypatch.setenv("EXUVIA_SMTP_PASSWORD", "secret-pw-6")
    monkeypatch.setenv("EXUVIA_RENDER_URL", "ws://user:secret-pw-7@browserless:3000/cdp?token=secret-tok-8")
    monkeypatch.setenv("EXUVIA_RENDER_SOURCE_URL", "http://hub:7420")
    alice = {"X-Forwarded-User": "alice", "X-Forwarded-Email": "alice@example.com"}
    bob = {"X-Forwarded-User": "bob", "X-Forwarded-Email": "bob@example.com"}
    with TestClient(create_hub_app(tmp_path / "hub", template(tmp_path))) as hub:
        page = hub.get("/admin", headers=bob)
        assert page.status_code == 200 and HUB_ADMIN_META in page.text and HUB_HOME_META not in page.text

        assert hub.get("/api/admin/settings", headers=bob).status_code == 403
        r = hub.get("/api/admin/settings", headers=alice)
        assert r.status_code == 200
        assert "secret-" not in r.text
        rows = {i["env"]: i for g in r.json()["groups"] for i in g["items"]}
        assert rows["EXUVIA_FAILURE_WEBHOOK"]["value"] == "set" and rows["EXUVIA_FAILURE_WEBHOOK"]["set"]
        assert rows["EXUVIA_EXECUTOR_URL"]["value"] == "https://exec.example:8443/x"
        assert rows["HTTPS_PROXY"]["value"] == "http://proxy.example:3128"
        assert rows["EXUVIA_MAX_PARALLEL"] == {"label": "Node runs at once", "env": "EXUVIA_MAX_PARALLEL", "value": "8", "set": True}
        assert rows["EXUVIA_RUN_TIMEOUT"]["set"] is False and rows["EXUVIA_ADMINS"]["value"] == "alice"
        assert rows["EXUVIA_AUTH"]["value"] == "a sign-in proxy names each person"
        assert rows["EXUVIA_SMTP_URL"]["value"] == "smtp+starttls://smtp.example:587" and rows["EXUVIA_SMTP_URL"]["set"]
        assert rows["EXUVIA_SMTP_USERNAME"]["value"] == "EXUVIA_SMTP_USERNAME and EXUVIA_SMTP_PASSWORD"
        assert rows["EXUVIA_RENDER_URL"]["value"] == "ws://browserless:3000/cdp" and rows["EXUVIA_RENDER_URL"]["set"]
        assert rows["EXUVIA_RENDER_SOURCE_URL"]["value"] == "http://hub:7420" and rows["EXUVIA_RENDER_SOURCE_URL"]["set"]

        # Without EXUVIA_RENDER_URL / EXUVIA_RENDER_SOURCE_URL: renderer is off and source falls back to EXUVIA_PUBLIC_URL.
        monkeypatch.delenv("EXUVIA_RENDER_URL", raising=False)
        monkeypatch.delenv("EXUVIA_RENDER_SOURCE_URL", raising=False)
        monkeypatch.setenv("EXUVIA_PUBLIC_URL", "https://exuvia.example.com?token=secret-tok-9")
        r2 = hub.get("/api/admin/settings", headers=alice)
        assert r2.status_code == 200 and "secret-" not in r2.text
        rows2 = {i["env"]: i for g in r2.json()["groups"] for i in g["items"]}
        assert rows2["EXUVIA_RENDER_URL"]["set"] is False and rows2["EXUVIA_RENDER_URL"]["value"].startswith("off")
        assert rows2["EXUVIA_RENDER_SOURCE_URL"]["value"] == "https://exuvia.example.com"
        assert rows2["EXUVIA_RENDER_SOURCE_URL"]["set"] is False

        monkeypatch.delenv("EXUVIA_PUBLIC_URL", raising=False)
        r3 = hub.get("/api/admin/settings", headers=alice)
        rows3 = {i["env"]: i for g in r3.json()["groups"] for i in g["items"]}
        assert rows3["EXUVIA_RENDER_SOURCE_URL"]["value"] == "not set"
        assert rows3["EXUVIA_RENDER_SOURCE_URL"]["set"] is False

    assert shown_url("postgresql://u:pw@db.example:5432/exuvia?sslmode=require") == "postgresql://db.example:5432/exuvia"
    assert shown_url("nope") == "(not a URL)"


def test_compose_passes_storage_db_and_secrets_env():
    """deploy/compose.yaml passes storage, DB, secrets key and AWS variables from .env to the hub (#510)."""
    import re

    text = (Path(__file__).resolve().parents[1] / "deploy" / "compose.yaml").read_text(encoding="utf-8")
    env_block = text.split("    environment:\n", 1)[1].split("    volumes:\n", 1)[0]
    declared = dict(re.findall(r"^\s+([A-Z][A-Z0-9_]+):\s*(.+?)\s*$", env_block, re.MULTILINE))
    for name in (
        "EXUVIA_DB",
        "EXUVIA_DB_SCOPE",
        "EXUVIA_SECRETS_KEY",
        "EXUVIA_ARTIFACT_STORE",
        "EXUVIA_S3_ENDPOINT",
        "EXUVIA_S3_REGION",
        "EXUVIA_S3_ADDRESSING",
        "EXUVIA_S3_SIGNING",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "AWS_REGION",
    ):
        assert declared.get(name) == f"${{{name}:-}}", f"{name} missing or wrong default in deploy/compose.yaml"


def test_the_admin_storage_report(tmp_path, monkeypatch):
    """/api/admin/storage measures every project by kind, the hub's shared
    folders and the disk, from the disk alone; only an admin sees it."""
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_ADMINS", "alice")
    alice = {"X-Forwarded-User": "alice", "X-Forwarded-Email": "alice@example.com"}
    bob = {"X-Forwarded-User": "bob", "X-Forwarded-Email": "bob@example.com"}
    with TestClient(create_hub_app(tmp_path / "hub", template(tmp_path))) as hub:
        for pid in ("big", "small"):
            assert hub.post("/api/projects", json={"id": pid, "template": "dated"}, headers=alice).status_code == 200
        assert hub.post("/p/big/api/nodes/prices/run", json={"wait": 60}, headers=alice).json()["ok"]
        # A second output of the same node: both are kept, both are counted.
        assert hub.post("/p/big/api/nodes/prices/run", json={"wait": 60, "params": {"as_of": "2026-01-05"}},
                        headers=alice).json()["ok"]
        (tmp_path / "hub" / ".exuvia" / "npm").mkdir(parents=True, exist_ok=True)
        (tmp_path / "hub" / ".exuvia" / "npm" / "mod.js").write_text("x" * 5000, encoding="utf-8")

        assert hub.get("/api/admin/storage", headers=bob).status_code == 403
        r = hub.get("/api/admin/storage", headers=alice).json()
        by_id = {p["id"]: p for p in r["projects"]}
        assert [p["id"] for p in r["projects"]] == ["big", "small"]
        big, small = by_id["big"], by_id["small"]
        assert big["kinds"]["outputs"]["files"] == 2 and big["kinds"]["outputs"]["bytes"] > 0
        assert small["kinds"]["outputs"] == {"bytes": 0, "files": 0} and small["written_at"] is None
        assert big["written_at"] and big["outputs_nodes"] == 1 and big["nodes"] == 1
        assert big["kinds"]["code"]["files"] >= 2 and big["kinds"]["database"]["bytes"] > 0
        assert big["bytes"] == sum(k["bytes"] for k in big["kinds"].values())
        assert r["largest"] == [{"project": "big", "node": "prices", "bytes": big["kinds"]["outputs"]["bytes"], "files": 2}]
        npm = next(s for s in r["shared"] if s["key"] == "npm")
        assert npm == {"key": "npm", "label": "View modules (shared cache)", "bytes": 5000, "files": 1}
        assert r["total_bytes"] == r["projects_bytes"] + r["shared_bytes"]
        assert r["projects_bytes"] == big["bytes"] + small["bytes"]
        assert r["kinds"]["outputs"]["files"] == 2
        assert r["disk"]["total"] >= r["disk"]["free"] > 0
        assert r["database"] == {"shared": False, "where": "a SQLite file in each project"}
        assert r["artifact_store"] == {"configured": False, "where": None}


def test_every_hub_store_round_trips_through_one_hub_db(tmp_path):
    """Each hub record store declares only its tables (db.HubRecordStore
    does the rest), and dump_to / replace_from carry every row of every
    store in HUB_STORES through one hub.db into another hub's database."""
    from exuvia import envvars
    from exuvia.app_access import AppAccessStore
    from exuvia.apphosts import AppStore
    from exuvia.auth import Identity
    from exuvia.datakeys import DataKeyStore
    from exuvia.db import HUB_STORES, HubRecordStore, SQLiteDatabase
    from exuvia.groups import GroupStore
    from exuvia.integrations import IntegrationStore
    from exuvia.isolation import Isolation, Pool
    from exuvia.publishers import PublisherStore
    from exuvia.table_grants import TableGrantStore
    from exuvia.resources import ResourceStore
    from exuvia.sharing import SharingStore
    from exuvia.users import UserStore

    def stores(path):
        db = SQLiteDatabase(path)
        users = UserStore(db, scope="h/")
        return db, {
            "users": users,
            "sharing": SharingStore(db, scope="h/", users=users),
            "groups": GroupStore(db, scope="h/", users=users),
            "resources": ResourceStore(db, scope="h/"),
            "integrations": IntegrationStore(db, scope="h/"),
            "data_keys": DataKeyStore(db, scope="h/"),
            "apps": AppStore(db, scope="h/"),
            "publishers": PublisherStore(db, scope="h/"),
            "table_grants": TableGrantStore(db, scope="h/"),
            "app_access": AppAccessStore(db, scope="h/"),
            "isolation": Isolation(db, scope="h/", pools={"desk": Pool("desk", "http://desk", "t")}),
        }

    def rows(found):
        return {
            name: {t: sorted(map(repr, s._q(f"select * from {t} where scope=?", (s.scope,)))) for t in s.TABLES}
            for name, s in found.items()
        }

    db, here = stores(tmp_path / "a.db")
    assert set(here) == set(HUB_STORES)
    for s in here.values():
        assert isinstance(s, HubRecordStore) and s.TABLES and all(t in s.TABLES[t] for t in s.TABLES)
    ann = here["users"].sign_in(Identity(user="ann", email="ann@example.com", method="headers"))
    bob = here["users"].sign_in(Identity(user="bob", email="bob@example.com", method="headers"))
    here["users"].create_token(ann.id, "laptop")
    here["sharing"].grant("sales", "editor", user_id=bob.id, by=ann.id)
    here["sharing"].create_link("sales", "board", by=ann.id)
    gid = here["groups"].create("Research", ann.id)
    here["groups"].grant(gid, "viewer", user_id=bob.id, by=ann.id)
    here["data_keys"].create(ann.id, "dashboard", ["sales"])
    here["apps"].put("sales", "board", "vol_board", by=ann.id)
    here["publishers"].create_token("sales", "desk-feed", ["raw_prices"], created_by="ann", created_by_user=ann.id)
    here["table_grants"].give("sales", bob.id, {"labels": "raw_prices"}, created_by="ann", created_by_user=ann.id)
    here["app_access"].set_approved_outputs("sales", "board", ["summary"], ["notes"], approved_by="ann", approved_by_user=ann.id)
    here["app_access"].set_policy(
        "sales",
        "board",
        {"identity": "uid", "default_role": None, "role_source": None, "roles": {"manager": {"outputs": {"summary": {"mode": "all"}}, "docs": ["notes"]}}},
        updated_by="ann",
        updated_by_user=ann.id,
    )
    here["app_access"].grant("sales", "board", "user", bob.id, role="manager", created_by="ann", created_by_user=ann.id)
    here["resources"].create("TOKEN", "secret", "sealed", ann.id)
    here["resources"].access(here["resources"].catalog()[0]["id"], "sales", "granted", ann.id)
    kr = envvars.Keyring(tmp_path / "kr")
    here["integrations"].create(
        iid="acme",
        name="Acme",
        description="",
        mode="oauth",
        env_var="ACME_TOKEN",
        config={
            "authorize_url": "https://idp.example/auth",
            "token_url": "https://idp.example/token",
            "client_id": "cid",
        },
        client_secret=None,
        keyring=kr,
        by=ann.id,
    )
    here["integrations"].save_connection("acme", "sales", kr, access_token="tok_1", by=ann.id)
    here["isolation"].require("sales", "desk", ann.id)
    before = rows(here)
    assert all(any(tables.values()) for tables in before.values())  # something of each store to carry

    archive = tmp_path / "hub.db"
    for name in HUB_STORES:
        here[name].dump_to(archive)
    db2, there = stores(tmp_path / "b.db")
    there["users"].sign_in(Identity(user="someone-else", email=None, method="headers"))  # replaced by the archive's
    assert there["users"].replace_from(archive) == 2
    for name in HUB_STORES[1:]:
        there[name].replace_from(archive)
    assert rows(there) == before
    db.close()
    db2.close()
