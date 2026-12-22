"""Views: UI folders under views/ that read node outputs and never run compute.

Discovery and manifest errors, state per parameter set, the path-safe file
API, code revisions and restore, the agent tools, the file watcher, and how
hub templates and exports carry views."""

import asyncio
import io
import json
import sqlite3
import tarfile
import textwrap
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from exuvia.agent import TOOLS, Agent
from exuvia.executor import bundle_files
from exuvia.project import Project
from exuvia.server import create_app, create_hub_app
from exuvia.workspace import Workspace, acting_as

from links import link_folder

PRICES = '''
import exuvia

@exuvia.node(params=["as_of"])
def prices():
    import pandas as pd
    return pd.DataFrame({"day": [exuvia.param("as_of")], "px": [1.0]})
'''

UNIVERSE = '''
import exuvia

@exuvia.node()
def universe():
    import pandas as pd
    return pd.DataFrame({"ticker": ["AAPL"]})
'''

APP = "export default function App() {\n  return <div>hello</div>;\n}\n"
CONFIG = {"name": "p", "params": {"as_of": {"type": "date", "default": "2026-01-02"}}}


def project(root: Path, views: dict[str, dict[str, str]] | None = None) -> Path:
    """A project with two nodes (one per as_of value, one shared) and views
    given as {view: {relative path: text}}."""
    (root / "nodes").mkdir(parents=True, exist_ok=True)
    (root / "exuvia.json").write_text(json.dumps(CONFIG), encoding="utf-8")
    for name, body in (("prices", PRICES), ("universe", UNIVERSE)):
        (root / "nodes" / f"{name}.py").write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")
    for view, files in (views or {}).items():
        for rel, text in files.items():
            p = root / "views" / view / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
    return root


def manifest(**kw) -> str:
    return json.dumps({"title": "Board", "reads": ["prices", "universe"], **kw})


def run(ws, *a, **k):
    async def go():
        ws.bus.bind(asyncio.get_running_loop())
        return await ws.run(*a, **k)

    return asyncio.run(go())


# -- discovery ------------------------------------------------------------------
def test_discovery_lists_good_and_broken_views(tmp_path):
    root = project(
        tmp_path,
        {
            "board": {
                "view.json": manifest(description="Prices by day"),
                "App.tsx": APP,
                "components/Chart.tsx": "export const Chart = () => null;\n",
                "styles.css": "div { color: red; }\n",
                "logo.psd": "not part of the view",
                "node_modules/x/index.js": "ignored\n",
            },
            "broken_json": {"view.json": "{not json", "App.tsx": APP},
            "no_manifest": {"App.tsx": APP},
            "unknown_read": {"view.json": json.dumps({"reads": ["prices", "nope"]}), "App.tsx": APP},
            "no_entry": {"view.json": json.dumps({"entry": "Main.tsx"})},
            "bad_fields": {
                "view.json": json.dumps({"runtime": "vue", "reads": "prices", "extra": 1, "title": 3}),
                "App.tsx": APP,
            },
            "Bad-Name": {"view.json": "{}", "App.tsx": APP},
        },
    )
    g = Project(root).load()
    assert sorted(g.views) == [
        "Bad-Name", "bad_fields", "board", "broken_json", "no_entry", "no_manifest", "unknown_read",
    ]
    board = g.views["board"]
    assert board.parse_error is None
    assert (board.title, board.description, board.runtime, board.entry) == ("Board", "Prices by day", "react", "App.tsx")
    assert board.reads == ["prices", "universe"]
    assert board.files == ["App.tsx", "components/Chart.tsx", "styles.css", "view.json"]
    assert board.path == "views/board" and len(board.hash) == 16
    assert g.readers("prices") == ["board", "unknown_read"]

    assert "not valid JSON" in g.views["broken_json"].parse_error
    assert g.views["broken_json"].title == "broken_json"  # still listed, with defaults
    assert g.views["no_manifest"].parse_error == "Missing view.json."
    unknown = g.views["unknown_read"]
    assert unknown.reads == ["prices", "nope"]  # kept, and reported
    assert unknown.parse_error == "Reads unknown node(s): nope."
    assert g.views["no_entry"].parse_error == "Entry file Main.tsx does not exist."
    bad = g.views["bad_fields"].parse_error
    assert "Unknown key(s) in view.json: extra" in bad and "runtime 'vue'" in bad
    assert "`reads` must be a list" in bad and "`title` must be a string" in bad
    assert "snake_case" in g.views["Bad-Name"].parse_error

    # The hash covers names and contents.
    before = board.hash
    (root / "views" / "board" / "styles.css").write_text("div { color: blue; }\n", encoding="utf-8")
    assert Project(root).load().views["board"].hash != before


def test_view_docs_name_the_documents_it_reads(tmp_path):
    """`docs` lists project documents a view shows the text of (`useDoc`), kept by short name."""
    root = project(
        tmp_path,
        {
            "board": {"view.json": json.dumps({"reads": ["prices"], "docs": ["docs/backtest.md", "README", "backtest"]}), "App.tsx": APP},
            "bad_docs": {"view.json": json.dumps({"docs": ["../secrets"]}), "App.tsx": APP},
            "plain": {"view.json": manifest(), "App.tsx": APP},
        },
    )
    g = Project(root).load()
    assert g.views["board"].parse_error is None
    assert g.views["board"].docs == ["backtest", "README"]
    assert "`docs` must be a list of project documents" in g.views["bad_docs"].parse_error
    assert g.views["plain"].docs == []
    ws = Workspace(root)
    ws.write_view_manifest("board", {"reads": ["prices"], "docs": ["research/notes.md"]})
    assert json.loads((root / "views" / "board" / "view.json").read_text())["docs"] == ["research/notes"]
    ws.write_view_manifest("board", {"reads": ["prices"]})
    assert "docs" not in json.loads((root / "views" / "board" / "view.json").read_text())  # none: left out
    with pytest.raises(ValueError, match="`docs` must be"):
        ws.write_view_manifest("board", {"docs": "backtest"})


def test_view_actions_name_what_it_may_ask_the_page(tmp_path):
    """`actions` lists what a view may ask the page to do (copyLink, share, run); anything else breaks it."""
    root = project(
        tmp_path,
        {
            "board": {"view.json": json.dumps({"reads": ["prices"], "actions": ["share", "run", "share"]}), "App.tsx": APP},
            "bad": {"view.json": json.dumps({"actions": ["deleteProject"]}), "App.tsx": APP},
            "plain": {"view.json": manifest(), "App.tsx": APP},
        },
    )
    g = Project(root).load()
    assert g.views["board"].parse_error is None
    assert g.views["board"].actions == ["share", "run"]
    assert "`actions` must be a list" in g.views["bad"].parse_error
    assert g.views["plain"].actions == []
    ws = Workspace(root)
    assert ws.view_info("board")["actions"] == ["share", "run"]
    ws.write_view_manifest("board", {"reads": ["prices"], "actions": ["copyLink"]})
    assert json.loads((root / "views" / "board" / "view.json").read_text())["actions"] == ["copyLink"]
    ws.write_view_manifest("board", {"reads": ["prices"]})
    assert "actions" not in json.loads((root / "views" / "board" / "view.json").read_text())  # none: left out
    with pytest.raises(ValueError, match="`actions` must be"):
        ws.write_view_manifest("board", {"actions": "share"})


def test_view_card_names_a_picture_and_an_edit_keeps_it(tmp_path):
    """`card` names the picture a link to the published view shows. It stays through what the
    workbench and the agent save, and so does `publish`, which the agent's tool does not take."""
    root = project(tmp_path, {
        "board": {"view.json": manifest(card="img/card.png", publish={"out": "dist"}), "App.tsx": APP},
        "bad": {"view.json": manifest(card="../card.png"), "App.tsx": APP},
        "plain": {"view.json": manifest(), "App.tsx": APP},
    })
    on_disk = lambda: json.loads((root / "views" / "board" / "view.json").read_text())  # noqa: E731
    agent = Agent(Workspace(root))
    ws = agent.ws
    assert ws.graph.views["bad"].parse_error.startswith("`card` must be the path of a picture in the view")
    assert ws.graph.views["plain"].card is None
    board = ws.view_info("board")
    assert board["card"] == "img/card.png" and board["state"] != "error"  # a missing picture stops only a publish

    read = ws.read_view("board")["manifest"]
    ws.write_view_manifest("board", {**read, "title": "Edited"})
    assert on_disk()["card"] == "img/card.png" and on_disk()["publish"] == {"out": "dist"}
    assert call(agent, "write_view", {"name": "board", "title": "By the agent", "reads": ["prices"]})[0]
    assert on_disk() == {
        "title": "By the agent", "description": "", "runtime": "react", "entry": "App.tsx", "reads": ["prices"],
        "card": "img/card.png", "publish": {"out": "dist"},
    }
    assert call(agent, "write_view", {"name": "board", "reads": ["prices"], "card": "card.jpg"})[0]
    assert on_disk()["card"] == "card.jpg"
    ok, text, _ = call(agent, "write_view", {"name": "board", "card": "card.svg"})
    assert not ok and "`card` must be" in text and on_disk()["card"] == "card.jpg"
    assert call(agent, "write_view", {"name": "board", "reads": ["prices"], "card": ""})[0]
    assert "card" not in on_disk() and on_disk()["publish"] == {"out": "dist"}
    ws.write_view_manifest("board", {"reads": ["prices"]})
    assert not {"card", "publish"} & set(on_disk())  # none: left out


def test_views_do_not_ship_to_executors(tmp_path):
    root = project(tmp_path, {"board": {"view.json": manifest(), "App.tsx": APP}})
    (root / "lib").mkdir(exist_ok=True)
    (root / "lib" / "views").mkdir()
    (root / "lib" / "views" / "x.py").write_text("X = 1\n", encoding="utf-8")
    shipped = {p.relative_to(root).as_posix() for p in bundle_files(root)}
    assert "nodes/prices.py" in shipped and "lib/views/x.py" in shipped
    assert not any(p.startswith("views/") for p in shipped)


# -- state ----------------------------------------------------------------------------
def test_state_follows_the_read_nodes_per_parameter_set(tmp_path):
    root = project(tmp_path, {"board": {"view.json": manifest(), "App.tsx": APP}})
    ws = Workspace(root)
    jan2, jan5 = {"as_of": "2026-01-02"}, {"as_of": "2026-01-05"}

    def state(params):
        v = next(v for v in ws.snapshot(params)["views"] if v["name"] == "board")
        return v["state"], v["reason"], {o["node"]: o for o in v["outputs"]}

    st, reason, _ = state(jan2)
    assert st == "missing" and reason == "no output yet: prices, universe"

    run(ws, ["prices", "universe"], params=jan2)
    st, reason, outs = state(jan2)
    assert (st, reason) == ("ready", None)
    assert outs["prices"]["state"] == "fresh" and outs["prices"]["kind"] == "table" and outs["prices"]["artifact_id"]
    # Another date: `universe` (no parameter) is shared, `prices` is not.
    st, reason, outs = state(jan5)
    assert (st, reason) == ("missing", "no output yet: prices")
    assert outs["universe"]["artifact_id"]

    (root / "nodes" / "universe.py").write_text(
        textwrap.dedent(UNIVERSE).lstrip().replace('"AAPL"', '"MSFT"'), encoding="utf-8"
    )
    ws.reload()
    st, reason, _ = state(jan2)
    assert st == "stale" and reason == "out of date: universe (stale)"
    # Node entries keep their shape; views are a separate list.
    snap = ws.snapshot(jan2)
    assert "outputs" not in snap["nodes"][0] and {"nodes", "views"} <= set(snap)


def test_a_broken_view_is_in_error_whatever_its_reads(tmp_path):
    root = project(tmp_path, {"v": {"view.json": json.dumps({"reads": ["nope"]}), "App.tsx": APP}})
    v = Workspace(root).snapshot()["views"][0]
    assert v["state"] == "error" and v["reason"] == "Reads unknown node(s): nope." and v["outputs"] == []


# -- HTTP ----------------------------------------------------------------------------
BAD_PATHS = [
    "../prices.py",
    "a/../../x.tsx",
    "/abs.tsx",
    "%2E%2E/x.tsx",
    "a//b.tsx",
    "a\\b.tsx",
    ".hidden.tsx",
    "x.py",
    "x.TSX",
    "x",
    "node_modules/x.js",
    "a/b/c/d/e/f/g/h/i.tsx",
    "C:/x.tsx",
]


@pytest.mark.parametrize("path", BAD_PATHS)
def test_bad_view_file_paths_are_refused(tmp_path, path):
    p = Project(tmp_path)
    with pytest.raises(ValueError):
        p.write_view_file("board", path, "x")
    with pytest.raises(ValueError):
        p.read_view_file("board", path)
    assert not any(f.is_file() for f in tmp_path.rglob("*"))


def test_view_routes(tmp_path):
    root = project(tmp_path)
    with TestClient(create_app(root)) as client:
        assert client.get("/api/views").json() == {"views": []}
        assert client.get("/api/project").json()["views"] == []

        r = client.put("/api/views/board", json={"title": "Board", "reads": ["prices"]})
        assert r.status_code == 200
        assert r.json()["state"] == "error" and r.json()["reason"] == "Entry file App.tsx does not exist."
        written = json.loads((root / "views" / "board" / "view.json").read_text(encoding="utf-8"))
        assert written == {"title": "Board", "description": "", "runtime": "react", "entry": "App.tsx", "reads": ["prices"]}

        r = client.put("/api/views/board/files/App.tsx", json={"source": APP})
        assert r.status_code == 200 and r.json()["state"] == "missing" and r.json()["files"] == ["App.tsx", "view.json"]
        r = client.put("/api/views/board/files/components/Chart.tsx", json={"source": "export {};\n"})
        assert r.json()["files"] == ["App.tsx", "components/Chart.tsx", "view.json"]

        got = client.get("/api/views/board").json()
        assert got["manifest"]["reads"] == ["prices"]
        assert {f["path"]: f["source"] for f in got["sources"]}["App.tsx"] == APP
        assert client.get("/api/views/board/files/App.tsx").json() == {"view": "board", "path": "App.tsx", "source": APP}
        listed = client.get("/api/views", params={"params": json.dumps({"as_of": "2026-01-05"})}).json()["views"]
        assert [v["name"] for v in listed] == ["board"]
        assert client.get("/api/project").json()["views"][0]["hash"] == listed[0]["hash"]

        # Refusals: bad names and paths are 400, missing things 404, nothing
        # written. HTTP clients resolve a literal `..` before sending (it never
        # reaches these routes), so traversal is sent encoded here.
        for path in BAD_PATHS:
            if "/../" in f"/{path}":
                continue
            assert client.put(f"/api/views/board/files/{path}", json={"source": "x"}).status_code in (400, 404), path
            assert client.get(f"/api/views/board/files/{path}").status_code in (400, 404), path
        for path in ("%2E%2E/x.tsx", "a/%2E%2E/%2E%2E/x.tsx", "%2E%2E%2Fx.tsx"):
            assert client.put(f"/api/views/board/files/{path}", json={"source": "x"}).status_code == 400, path
            assert client.get(f"/api/views/board/files/{path}").status_code == 400, path
        assert client.put("/api/views/Bad-Name/files/App.tsx", json={"source": APP}).status_code == 400
        assert client.put("/api/views/Bad-Name", json={}).status_code == 400
        assert client.get("/api/views/Bad-Name").status_code == 400
        big = "x" * (513 * 1024)
        assert client.put("/api/views/board/files/big.js", json={"source": big}).status_code == 400
        for bad in ({"reads": "prices"}, {"runtime": "vue"}, {"entry": "../x.tsx"}, {"entry": "x.css"}, {"color": 1}):
            assert client.put("/api/views/board", json=bad).status_code == 400, bad
        assert client.put("/api/views/board", json=["not", "an", "object"]).status_code in (400, 422)
        assert client.get("/api/views/nope").status_code == 404
        assert client.get("/api/views/board/files/missing.tsx").status_code == 404
        assert client.delete("/api/views/board/files/missing.tsx").status_code == 404
        assert client.delete("/api/views/nope").status_code == 404
        on_disk = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file() and ".exuvia" not in p.parts)
        assert on_disk == [
            "exuvia.json", "nodes/prices.py", "nodes/universe.py",
            "views/board/App.tsx", "views/board/components/Chart.tsx", "views/board/view.json",
        ]

        # An unknown read is accepted on write (the node may come later) and reported.
        r = client.put("/api/views/board", json={"reads": ["prices", "later"]})
        assert r.status_code == 200 and r.json()["reason"] == "Reads unknown node(s): later."
        assert r.json()["title"] == "board"

        r = client.delete("/api/views/board/files/components/Chart.tsx")
        assert r.status_code == 200 and r.json()["files"] == ["App.tsx", "view.json"]
        assert not (root / "views" / "board" / "components").exists()  # emptied dirs go too
        assert client.delete("/api/views/board").json() == {"deleted": "board"}
        assert not (root / "views" / "board").exists()
        assert client.get("/api/views").json() == {"views": []}


def test_view_writes_publish_a_graph_event(tmp_path):
    ws = Workspace(project(tmp_path))
    seen: list[str] = []
    ws.bus.publish = lambda ev: seen.append(ev["type"])  # type: ignore[method-assign]
    ws.write_view_manifest("board", {"reads": ["prices"]})
    ws.write_view_file("board", "App.tsx", APP)
    ws.delete_view_file("board", "App.tsx")
    ws.delete_view("board")
    assert seen == ["graph"] * 4


# -- revisions -------------------------------------------------------------------------
def test_view_files_are_versioned_and_restorable(tmp_path):
    root = project(tmp_path, {"board": {"view.json": manifest(), "App.tsx": APP}})
    with TestClient(create_app(root)) as client:
        v2 = APP.replace("hello", "hi")
        assert client.put("/api/views/board/files/App.tsx", json={"source": v2}, headers={"X-Exuvia-Origin": "ui"}).status_code == 200
        client.put("/api/views/other", json={})

        revs = client.get("/api/code/revisions", params={"view": "board"}).json()
        assert {r["view"] for r in revs} == {"board"} and {r["node"] for r in revs} == {None}
        app = [r for r in revs if r["path"] == "views/board/App.tsx"]
        assert [(r["origin"], r["current"]) for r in app] == [("ui", True), ("load", False)]
        assert client.get("/api/code/revisions", params={"view": "other"}).json()[0]["path"] == "views/other/view.json"

        old = app[1]["hash"]
        r = client.post("/api/views/board/restore", json={"path": "App.tsx", "hash": old})
        assert r.status_code == 200
        assert (root / "views" / "board" / "App.tsx").read_text(encoding="utf-8") == APP
        assert client.post("/api/views/board/restore", json={"path": "App.tsx", "hash": "0" * 16}).status_code == 404
        # A version of another file is not a version of this one.
        manifest_hash = next(r["hash"] for r in revs if r["path"] == "views/board/view.json")
        assert client.post("/api/views/board/restore", json={"path": "App.tsx", "hash": manifest_hash}).status_code == 404
        assert client.post("/api/views/board/restore", json={"path": "../x.tsx", "hash": old}).status_code == 400

        # Deleting the view is a revision per file; restoring brings it back.
        client.delete("/api/views/board")
        revs = client.get("/api/code/revisions", params={"view": "board"}).json()
        gone = {r["path"] for r in revs if r["hash"] is None and r["origin"] == "api"}
        assert gone == {"views/board/App.tsx", "views/board/view.json"}
        for rel in ("view.json", "App.tsx"):
            h = next(r["hash"] for r in revs if r["path"] == f"views/board/{rel}" and r["hash"])
            assert client.post("/api/views/board/restore", json={"path": rel, "hash": h}).status_code == 200
        board = client.get("/api/views/board").json()
        assert board["state"] == "missing" and board["files"] == ["App.tsx", "view.json"]
        assert client.get("/api/code/revisions", params={"view": "board"}).json()[0]["origin"] == "restore"


def test_a_database_from_before_views_gets_the_view_column(tmp_path, monkeypatch):
    monkeypatch.delenv("EXUVIA_DB", raising=False)
    root = tmp_path / "p"
    (root / ".exuvia").mkdir(parents=True)
    con = sqlite3.connect(root / ".exuvia" / "exuvia.db")
    con.executescript(
        """
        create table code_revisions (project text not null default '', id text not null, path text not null,
            node text, hash text, origin text not null, saved_at double precision not null,
            primary key (project, id));
        insert into code_revisions values ('', 'r1', 'nodes/old.py', 'old', null, 'api', 1);
        """
    )
    con.close()
    project(root, {"board": {"view.json": manifest(), "App.tsx": APP}})
    ws = Workspace(root)
    assert ws.code_revisions(node="old")[0]["view"] is None
    assert {r["path"] for r in ws.code_revisions(view="board")} == {"views/board/App.tsx", "views/board/view.json"}


# -- agent ---------------------------------------------------------------------------
def call(agent, name, args):
    async def go():
        agent.ws.bus.bind(asyncio.get_running_loop())
        return await agent._call(name, args)

    return asyncio.run(go())


def test_agent_view_tools(tmp_path):
    agent = Agent(Workspace(project(tmp_path)))

    ok, text, extra = call(agent, "write_view", {"name": "board", "title": "Board &amp; more", "reads": ["prices"]})
    assert json.loads(agent.ws.project.read_view_file("board", "view.json"))["title"] == "Board & more"
    ok, text, extra = call(agent, "write_view", {"name": "board", "title": "Board", "reads": ["prices"]})
    assert ok and json.loads(text)["state"] == "error" and extra == {"view": "board"}
    ok, text, _ = call(agent, "write_view_file", {"name": "board", "path": "App.tsx", "source": APP})
    got = json.loads(text)
    assert ok and got.pop("browser").startswith("not rendered in a browser") and got == {
        "name": "board", "reads": ["prices"], "files": ["App.tsx", "view.json"], "state": "missing",
        "reason": "no output yet: prices",
    }
    ok, text, _ = call(agent, "list_views", {})
    assert ok and json.loads(text)[0]["title"] == "Board"
    ok, text, _ = call(agent, "read_view", {"name": "board"})
    assert ok and text.startswith("view board: missing") and text.index("--- view.json ---") < text.index("--- App.tsx ---")

    ok, text, _ = call(agent, "write_view_file", {"name": "board", "path": "../escape.tsx", "source": "x"})
    assert not ok and "relative to the view folder" in text
    ok, text, _ = call(agent, "write_view", {"name": "board", "reads": "prices"})
    assert not ok and "`reads`" in text
    ok, text, _ = call(agent, "read_view", {"name": "nope"})
    assert not ok and text == "not found: nope"

    call(agent, "write_view_file", {"name": "board", "path": "App.tsx", "source": APP.replace("hello", "hi")})
    ok, text, extra = call(agent, "list_revisions", {"view": "board"})
    revs = json.loads(text)
    assert ok and extra == {"view": "board"} and {r["origin"] for r in revs} == {"agent"}
    first = [r for r in revs if r["path"] == "views/board/App.tsx"][-1]["hash"]
    ok, _, _ = call(agent, "restore_view_file", {"name": "board", "path": "App.tsx", "hash": first})
    assert ok and agent.ws.project.read_view_file("board", "App.tsx") == APP
    ok, text, _ = call(agent, "list_revisions", {})
    assert not ok and "give one of" in text
    ok, text, _ = call(agent, "list_revisions", {"name": "prices"})
    assert ok  # nodes as before

    ok, _, _ = call(agent, "delete_view_file", {"name": "board", "path": "App.tsx"})
    assert ok and agent.ws.project.view_files("board") == ["view.json"]
    ok, text, _ = call(agent, "delete_view", {"name": "board"})
    assert ok and json.loads(text) == {"deleted": "board"}

    names = {t["name"] for t in TOOLS}
    assert {"list_views", "read_view", "write_view", "write_view_file", "delete_view_file", "delete_view", "restore_view_file"} <= names
    guide = agent.instructions()
    assert "## Views" in guide and "only reads" in guide and "not available yet" not in guide
    assert "useTable(node)" in guide and "`vega-embed`" in guide


def test_what_a_browser_saw_reaches_the_view_and_the_agent(tmp_path, monkeypatch):
    """A view's code runs only in the browser: the page reports what it saw
    (POST /views/{name}/report), per version, and the agent's view tools say it."""
    root = project(tmp_path, {"board": {"view.json": manifest(), "App.tsx": APP}})
    with TestClient(create_app(root)) as client:
        board = client.get("/api/views/board").json()
        assert board["browser"] is None
        v1 = board["hash"]
        r = client.post("/api/views/board/report", json={"hash": v1, "phase": "runtime", "error": "a.date.localeCompare is not a function", "file": "App.tsx"})
        assert r.status_code == 200
        seen = client.get("/api/views/board").json()["browser"]
        assert (seen["phase"], seen["error"], seen["file"]) == ("runtime", "a.date.localeCompare is not a function", "App.tsx")
        # Another page rendering the same version does not clear the error.
        client.post("/api/views/board/report", json={"hash": v1, "phase": "rendered"})
        assert client.get("/api/views/board").json()["browser"]["phase"] == "runtime"
        assert client.post("/api/views/nope/report", json={"hash": v1, "phase": "rendered"}).status_code == 404
        assert client.post("/api/views/board/report", json={"hash": v1, "phase": "exploded"}).status_code == 400
        # A new version is not the one the report was about.
        client.put("/api/views/board/files/App.tsx", json={"source": APP.replace("hello", "hi")})
        v2 = client.get("/api/views/board").json()
        assert v2["hash"] != v1 and v2["browser"] is None
        client.post("/api/views/board/report", json={"hash": v2["hash"], "phase": "rendered"})
        assert client.get("/api/views/board").json()["browser"]["phase"] == "rendered"

    # The agent: a workbench that reports is open, so a write waits for its report.
    import exuvia.agent as agent_mod

    monkeypatch.setattr(agent_mod, "VIEW_SETTLE", 0.2)
    monkeypatch.setattr(agent_mod, "VIEW_RENDER_WAIT", 5.0)
    agent = Agent(Workspace(root))
    ws = agent.ws
    ws.report_view("board", ws.view_info("board")["hash"], "rendered")  # the open workbench, earlier
    broken = "import { embed } from 'vega-embed';\nexport default () => embed();\n"

    async def go():
        ws.bus.bind(asyncio.get_running_loop())

        async def workbench():  # renders each new version, as the page's checker does
            while True:
                await asyncio.sleep(0.1)
                info = ws.view_info("board")
                if info["browser"] is None:
                    ws.report_view("board", info["hash"], "runtime", "Cannot read properties of undefined (reading 'call')", "App.tsx")
                    return

        page = asyncio.create_task(workbench())
        out = await agent._call("write_view_file", {"name": "board", "path": "App.tsx", "source": broken})
        await page
        return out

    ok, text, _ = asyncio.run(go())
    note = json.loads(text)["browser"]
    assert ok and note.startswith("FAILED with a runtime error in App.tsx: Cannot read properties of undefined")
    ok, text, _ = call(agent, "read_view", {"name": "board"})
    assert "in the browser: FAILED" in text.splitlines()[1]
    ok, text, _ = call(agent, "list_views", {})
    assert json.loads(text)[0]["browser"].startswith("FAILED")


def test_edit_view_file_changes_part_of_a_file_and_returns_the_diff(tmp_path):
    """edit_view_file is edit_node for a view's file: exact string replacement,
    the view's state as write_view_file gives it, and the diff."""
    agent = Agent(Workspace(project(tmp_path, {"board": {"view.json": manifest(), "App.tsx": APP}})))
    old, new = APP.splitlines()[-2], APP.splitlines()[-2].replace("hello", "hi there")
    assert "hello" in old
    ok, text, extra = call(agent, "edit_view_file", {"name": "board", "path": "App.tsx", "old_string": "hello", "new_string": "hi there"})
    got = json.loads(text)
    assert ok and extra == {"view": "board"} and got["replacements"] == 1
    assert got["name"] == "board" and got["files"] == ["App.tsx", "view.json"] and got["browser"].startswith("not rendered in a browser")
    assert "--- a/views/board/App.tsx" in got["diff"] and f"-{old}" in got["diff"] and f"+{new}" in got["diff"]
    assert agent.ws.project.read_view_file("board", "App.tsx") == APP.replace("hello", "hi there")
    # Saved as a revision like any other write, by the agent.
    ok, text, _ = call(agent, "list_revisions", {"view": "board"})
    assert [r["origin"] for r in json.loads(text) if r["path"] == "views/board/App.tsx"][0] == "agent"

    # What can't be placed changes nothing and says why.
    ok, text, _ = call(agent, "edit_view_file", {"name": "board", "path": "App.tsx", "old_string": "nope", "new_string": "x"})
    assert not ok and text.startswith("App.tsx not changed: `old_string` is not in the file")
    twice = {"name": "board", "path": "App.tsx", "old_string": "e", "new_string": "E"}
    ok, text, _ = call(agent, "edit_view_file", twice)
    assert not ok and "times" in text and "replace_all" in text
    ok, text, _ = call(agent, "edit_view_file", {**twice, "replace_all": True})
    assert ok and json.loads(text)["replacements"] == APP.replace("hello", "hi there").count("e")
    ok, text, _ = call(agent, "edit_view_file", {"name": "board", "path": "Nope.tsx", "old_string": "a", "new_string": "b"})
    assert not ok and text == "not found: Nope.tsx"
    ok, text, _ = call(agent, "edit_view_file", {"name": "nope", "path": "App.tsx", "old_string": "a", "new_string": "b"})
    assert not ok and text.startswith("not found")
    ok, text, _ = call(agent, "edit_view_file", {"name": "board", "path": "../x.tsx", "old_string": "a", "new_string": "b"})
    assert not ok and "relative to the view folder" in text

    # The manifest is a file of the view too: an edit that breaks it shows in the state.
    ok, text, _ = call(agent, "edit_view_file", {"name": "board", "path": "view.json", "old_string": '"prices"', "new_string": '"nope"'})
    assert ok and json.loads(text)["state"] == "error" and "nope" in json.loads(text)["reason"]

    from exuvia.agent import READ_TOOLS, _ui_input

    assert "edit_view_file" in {t["name"] for t in TOOLS} and "edit_view_file" not in READ_TOOLS
    assert "read_view_log" in READ_TOOLS
    args = {"name": "board", "path": "App.tsx", "old_string": "secret", "new_string": "x"}
    assert _ui_input("edit_view_file", args) == {"name": "board", "path": "App.tsx"}


def test_a_views_console_reaches_the_server_and_the_agent(tmp_path, monkeypatch):
    """What a view writes to the browser's console, and every error it throws,
    is sent by the page that rendered it (POST /views/{name}/log) and read by
    the agent: the warnings with a write's result, all of it with read_view_log."""
    root = project(tmp_path, {"board": {"view.json": manifest(), "App.tsx": APP}})
    warn = {"level": "warn", "text": 'Infinite extent for field "close": [Infinity, -Infinity]', "file": "App.tsx", "line": 31, "ms": 412.6}
    with TestClient(create_app(root)) as client:
        v1 = client.get("/api/views/board").json()["hash"]
        empty = client.get("/api/views/board/log").json()
        assert empty["entries"] == [] and empty["browser"] is None and empty["renders"] == 0 and empty["hash"] == v1

        def send(render, entries, digest=v1):
            return client.post("/api/views/board/log", json={"hash": digest, "render": render, "entries": entries})

        assert send("a", [{"level": "log", "text": "rows 3", "ms": 100}, warn, warn]).status_code == 200
        assert send("a", [warn, {"level": "error", "text": "o is undefined", "file": "lib/rate.ts", "line": 3, "ms": 900, "phase": "runtime"}]).status_code == 200
        log = client.get("/api/views/board/log").json()
        # The same line again is counted, across batches too.
        assert [(e["level"], e["text"][:8], e["file"], e["line"], e["ms"], e["phase"], e["count"]) for e in log["entries"]] == [
            ("log", "rows 3", None, None, 100, None, 1),
            ("warn", "Infinite", "App.tsx", 31, 412, None, 3),
            ("error", "o is und", "lib/rate.ts", 3, 900, "runtime", 1),
        ]
        assert log["renders"] == 1 and log["more"] == 0 and log["at"]

        # Another page rendering the same version: the frame heard from last is the one read.
        send("b", [{"level": "info", "text": "from the Views pane"}])
        log = client.get("/api/views/board/log").json()
        assert [e["text"] for e in log["entries"]] == ["from the Views pane"] and log["renders"] == 2
        send("a", [{"level": "debug", "text": "later, in the first"}])
        assert len(client.get("/api/views/board/log").json()["entries"]) == 4
        # Only so many frames are kept, the ones heard from longest ago going first.
        for r in "cdef":
            send(r, [{"level": "log", "text": r}])
        assert client.get("/api/views/board/log").json()["renders"] == 4

        # A long line is cut, a full console counts what it could not keep, a bad entry is refused.
        send("g", [{"level": "log", "text": "x" * 5000}, *({"level": "log", "text": f"n{i}"} for i in range(150))])
        send("g", [{"level": "log", "text": f"m{i}"} for i in range(200)])
        full = client.get("/api/views/board/log").json()
        assert len(full["entries"]) == 300 and full["more"] == 51 and len(full["entries"][0]["text"]) == 2001
        assert send("h", [{"level": "trace", "text": "x"}]).status_code == 400
        assert send("h", [{"level": "error", "text": "x", "phase": "exploded"}]).status_code == 400
        assert send("h", [{"level": "log", "text": "x"}] * 201).status_code == 422
        assert client.post("/api/views/nope/log", json={"hash": v1, "render": "a", "entries": []}).status_code == 404
        assert client.get("/api/views/nope/log").status_code == 404

        # A report's line is kept with its file.
        client.post("/api/views/board/report", json={"hash": v1, "phase": "runtime", "error": "o is undefined", "file": "lib/rate.ts", "line": 3})
        assert client.get("/api/views/board").json()["browser"]["line"] == 3

        # A new version starts with an empty console; an old version's lines are not its own.
        client.put("/api/views/board/files/App.tsx", json={"source": APP.replace("hello", "hi")})
        assert client.get("/api/views/board/log").json()["entries"] == []
        send("z", [warn])
        assert client.get("/api/views/board/log").json()["entries"] == []

    # The agent.
    import exuvia.agent as agent_mod

    monkeypatch.setattr(agent_mod, "VIEW_SETTLE", 0.2)
    monkeypatch.setattr(agent_mod, "VIEW_RENDER_WAIT", 5.0)
    agent = Agent(Workspace(root))
    ws = agent.ws
    ok, text, _ = call(agent, "read_view_log", {"name": "board"})
    assert ok and text.startswith("view board: not rendered in a browser") and "console" not in text
    ok, text, _ = call(agent, "read_view_log", {"name": "nope"})
    assert not ok and text == "not found: nope"

    ws.report_view("board", ws.view_info("board")["hash"], "rendered")  # the open workbench, earlier
    ok, text, _ = call(agent, "read_view_log", {"name": "board"})
    assert ok and text.splitlines() == [
        "view board: rendered without an error (that is not proof it draws what was asked: check the data and sizes)",
        "console: nothing was written to it, and nothing was thrown",
    ]

    async def go():
        ws.bus.bind(asyncio.get_running_loop())

        async def workbench():  # renders the new version and says what its console held
            while True:
                await asyncio.sleep(0.05)
                info = ws.view_info("board")
                if info["browser"] is None:
                    ws.log_view("board", info["hash"], "r1", [{"level": "log", "text": "rows 3", "ms": 80}, warn, warn])
                    ws.report_view("board", info["hash"], "rendered")
                    return

        page = asyncio.create_task(workbench())
        out = await agent._call("edit_view_file", {"name": "board", "path": "App.tsx", "old_string": "hi", "new_string": "hey"})
        await page
        return out

    ok, text, _ = asyncio.run(go())
    got = json.loads(text)
    assert ok and got["browser"].startswith("rendered without an error") and got["replacements"] == 1
    assert got["console"] == ['warn App.tsx:31: Infinite extent for field "close": [Infinity, -Infinity] (x2)']

    ok, text, _ = call(agent, "read_view", {"name": "board"})
    assert text.splitlines()[2] == "in its console: 2 warnings (read_view_log shows them)"
    ok, text, _ = call(agent, "read_view_log", {"name": "board"})
    assert ok and text.splitlines()[1:] == [
        "console (2 entries, seconds since the view loaded):",
        "+0.1s log: rows 3",
        '+0.4s warn App.tsx:31: Infinite extent for field "close": [Infinity, -Infinity] (x2)',
    ]
    ok, text, _ = call(agent, "read_view_log", {"name": "board", "level": "warn"})
    assert text.splitlines()[1:] == [
        "console (2 entries, 1 at warn or above, seconds since the view loaded):",
        '+0.4s warn App.tsx:31: Infinite extent for field "close": [Infinity, -Infinity] (x2)',
    ]

    # An error thrown is in the console in its place, and the note names its line.
    digest = ws.view_info("board")["hash"]
    ws.log_view("board", digest, "r1", [{"level": "error", "text": "o is undefined", "file": "lib/rate.ts", "line": 3, "ms": 2500, "phase": "runtime"}])
    ws.report_view("board", digest, "runtime", "o is undefined", "lib/rate.ts", 3)
    ok, text, _ = call(agent, "read_view_log", {"name": "board", "level": "error"})
    assert text.splitlines() == [
        "view board: FAILED with a runtime error in lib/rate.ts:3: o is undefined. Fix it and write the file again",
        "console (3 entries, 1 at error or above, seconds since the view loaded):",
        "+2.5s error (thrown, runtime) lib/rate.ts:3: o is undefined",
    ]
    ok, text, _ = call(agent, "read_view", {"name": "board"})
    assert text.splitlines()[2] == "in its console: 1 error, 2 warnings (read_view_log shows them)"
    # A write's result holds the first few warnings and errors, and says how many more there are.
    ws.log_view("board", digest, "r1", [{"level": "warn", "text": f"w{i}"} for i in range(12)])
    assert agent_mod._console_lines(ws.view_log("board")["entries"])[-1] == "... and 6 more: read_view_log"
    assert "read_view_log" in agent.instructions() and "edit_view_file" in agent.instructions()


def test_a_script_is_checked_before_it_is_sent_anywhere():
    """The steps of interact_view: one action each, with what goes with it."""
    from exuvia.workspace import check_view_steps

    steps = [
        {"click": "text=Run", "at": ["50%", 10]},
        {"hover": ".bar"},
        {"fill": "[data-testid=filter]", "value": ""},
        {"press": "Enter", "on": "input"},
        {"drag": ".overview canvas", "from": ["20%", "50%"], "to": [400, "50%"], "moves": 12},
        {"wait_for": ".period", "timeout": 2000},
        {"wait_ms": 300},
        {"eval": "charts[0].view.signal('brush')"},
        {"read": ".period"},
    ]
    assert check_view_steps(steps) == steps
    for bad, why in [
        ([], "at least one step"),
        ("click .run", "a list"),
        ([{"click": ".a"}] * 41, "at most 40"),
        (["click"], "step 1: a step is an object"),
        ([{"read": ".a"}, {"tap": ".a"}], "step 2: a step names one of click, hover"),
        ([{"click": ".a", "read": ".b"}], "step 1: a step does one thing, and this one names click and read: make each"),
        ([{"wait_ms": 1}, {"eval": "1", "read": ".b", "hover": ".c"}], "step 2: a step does one thing, and this one names hover and eval and read"),
        ([{"click": ""}], "step 1: click takes a selector"),
        ([{"click": ".a", "value": "x"}], "step 1: click does not take value"),
        ([{"click": ".a", "at": [1]}], "step 1: at is [x, y]"),
        ([{"click": ".a", "at": ["left", 2]}], "step 1: at is [x, y]"),
        ([{"fill": ".a"}], "step 1: fill takes `value`"),
        ([{"drag": ".a", "from": [1, 2]}], "step 1: drag takes `from` and `to`"),
        ([{"drag": ".a", "from": [1, 2], "to": [3, 4], "moves": 0}], "`moves` is a whole number"),
        ([{"wait_ms": 60000}], "step 1: wait_ms is a number of milliseconds, at most 15000"),
        ([{"wait_for": ".a", "timeout": "2s"}], "`timeout` is a number"),
        ([{"eval": 3}], "step 1: eval takes an expression"),
        ([{"press": ""}], "step 1: press takes a key"),
    ]:
        with pytest.raises(ValueError, match=__import__("re").escape(why)):
            check_view_steps(bad)


def test_a_script_is_replayed_by_an_open_workbench_and_the_agent_reads_what_it_did(tmp_path, monkeypatch):
    """interact_view: the server asks the open pages (a view_task event), the
    first to claim the script runs it in the view and posts what happened."""
    import exuvia.views as ws_mod

    monkeypatch.setattr(ws_mod, "VIEW_TASK_CLAIM_S", 0.6)
    monkeypatch.setattr(ws_mod, "VIEW_TASK_RUN_S", 1.0)
    root = project(tmp_path, {"board": {"view.json": manifest(), "App.tsx": APP}})
    steps = [
        {"drag": ".overview canvas", "from": ["25%", "50%"], "to": ["60%", "50%"]},
        {"eval": "charts[0].view.signal('brush')"},
        {"click": "text=Nope"},
        {"read": ".period"},
    ]
    done = [
        {"ok": True, "ms": 512, "said": "dragged on <canvas.marks> from 179,100 to 406,100 in 8 moves"},
        {"ok": True, "ms": 640, "value": '{"day":[8,23]}'},
        {"ok": False, "ms": 655, "error": "nothing matches text=Nope after 3.0s"},
    ]
    asked = [{"method": "query", "what": "select 1", "ms": 600}, {"method": "table", "what": "nope", "ms": 610, "error": "View board does not read nope"}]
    said = [{"level": "warn", "text": "Infinite extent", "file": "App.tsx", "line": 31, "ms": 420}]

    agent = Agent(Workspace(root))
    ws = agent.ws

    def page(answer):
        """An open workbench: hears of the script, claims it and posts `answer`."""

        async def run():
            q = ws.bus.subscribe()
            try:
                while True:
                    e = await q.get()
                    if e["type"] != "view_task":
                        continue
                    task = ws.claim_view_task(e["view"], e["id"])
                    assert task == {"id": e["id"], "view": "board", "steps": task["steps"], "width": task["width"], "height": task["height"], "dark": task["dark"]}
                    with pytest.raises(ValueError, match="another page"):
                        ws.claim_view_task(e["view"], e["id"])
                    if answer is not None:
                        ws.finish_view_task(e["view"], e["id"], answer(task))
                    return task
            finally:
                ws.bus.unsubscribe(q)

        return run()

    def interact(args, answer="none"):
        async def go():
            ws.bus.bind(asyncio.get_running_loop())
            open_page = asyncio.create_task(page(answer)) if answer != "none" else None
            await asyncio.sleep(0)
            out = await agent._call("interact_view", {"name": "board", **args})
            task = await open_page if open_page else None
            return out, task

        return asyncio.run(go())

    # Nobody has the project open: nothing is known, and the agent is told to say so.
    (ok, text, extra), _ = interact({"steps": steps})
    assert not ok and extra == {"view": "board"} and text.startswith("view board: not tried. No workbench is open")

    # A page takes it, replays it and answers: a step that fails ends the script.
    version = ws.bus.version
    (ok, text, _), task = interact({"steps": steps, "width": 700, "dark": True}, lambda t: {"steps": done, "requests": asked, "console": said, "dark": True})
    assert task["steps"] == steps and (task["width"], task["height"], task["dark"]) == (700, 720, True)
    assert not ok and text.splitlines() == [
        "view board (700x720, dark): rendered, then step 3 of 4 FAILED",
        "1. drag .overview canvas from 25%,50% to 60%,50% at +0.5s: dragged on <canvas.marks> from 179,100 to 406,100 in 8 moves",
        '2. eval charts[0].view.signal(\'brush\') at +0.6s: {"day":[8,23]}',
        "3. click text=Nope at +0.7s: FAILED: nothing matches text=Nope after 3.0s",
        "4. read .period: not run",
        "requests the view made once the steps began (2):",
        "+0.6s query: select 1",
        "+0.6s table: nope -> refused: View board does not read nope",
        "console of that frame (1 entry, seconds since it loaded):",
        "+0.4s warn App.tsx:31: Infinite extent",
    ]
    assert ws.bus.version == version and ws._view_tasks == {}  # asking a page is not a change to the project

    # Every step done.
    two = steps[:2]
    (ok, text, _), _ = interact({"steps": two}, lambda t: {"steps": done[:2], "requests": [], "console": [], "dark": False})
    assert ok and text.splitlines()[0] == "view board (1024x720, light): rendered, then all 2 steps ran"
    assert text.splitlines()[-2:] == [
        "requests the view made once the steps began: none (no query, no table read, no parameter set)",
        "console of that frame: nothing was written to it, and nothing was thrown",
    ]

    # The view did not get as far as rendering in that page.
    crashed = {"error": "The view failed with a runtime error in App.tsx:4: x is not defined", "console": [{"level": "error", "text": "x is not defined", "file": "App.tsx", "line": 4, "ms": 90, "phase": "runtime"}], "dark": False}
    (ok, text, _), _ = interact({"steps": two}, lambda t: crashed)
    assert not ok and text.splitlines() == [
        "view board (1024x720, light): no step was run. The view failed with a runtime error in App.tsx:4: x is not defined",
        "console of that frame (1 entry, seconds since it loaded):",
        "+0.1s error (thrown, runtime) App.tsx:4: x is not defined",
    ]

    # A page that takes it and never answers.
    (ok, text, _), _ = interact({"steps": two}, None)
    assert not ok and "no step was run. the page that took the script did not answer" in text

    # What is refused before any page is asked.
    for args, why in [
        ({"steps": [{"tap": ".a"}]}, "step 1: a step names one of"),
        ({"steps": ["click"]}, "step 1: a step is an object"),
        ({"steps": two, "width": 50}, "`width` is a number of pixels from 200 to 2400"),
        ({"steps": []}, "`steps` is a list of at least one step"),
    ]:
        (ok, text, _), _ = interact(args)
        assert not ok and why in text, text
    # A tool's input is checked against its schema where one is called from outside (the tools route, MCP).
    from exuvia.agent import _input_problem

    schema = next(t for t in TOOLS if t["name"] == "interact_view")["input_schema"]
    assert _input_problem(schema, {"name": "board", "steps": two}) is None
    assert _input_problem(schema, {"name": "board", "steps": ["click"]}) == "`steps` must be a list of objects"
    assert _input_problem(schema, {"name": "board", "steps": []}) == "missing or invalid `steps`: a non-empty list"
    reads = next(t for t in TOOLS if t["name"] == "write_view")["input_schema"]
    assert _input_problem(reads, {"name": "board", "reads": [{"node": "prices"}]}) == "`reads` must be a list of strings"
    ok, text, _ = call(agent, "interact_view", {"name": "nope", "steps": two})
    assert not ok and text == "not found: nope"
    call(agent, "edit_view_file", {"name": "board", "path": "view.json", "old_string": '"prices"', "new_string": '"nope"'})
    ok, text, _ = call(agent, "interact_view", {"name": "board", "steps": two})
    assert not ok and text.startswith("view board can't be rendered: Reads unknown node")

    from exuvia.agent import READ_TOOLS, _ui_input

    assert "interact_view" in {t["name"] for t in TOOLS} and "interact_view" not in READ_TOOLS
    assert _ui_input("interact_view", {"name": "board", "steps": steps}) == {"name": "board", "steps": 4}
    assert "interact_view" in agent.instructions()


def test_a_script_is_claimed_and_answered_over_the_api(tmp_path):
    """The page's side of a script: one page claims it, and its answer is checked."""
    root = project(tmp_path, {"board": {"view.json": manifest(), "App.tsx": APP}})
    steps = [{"click": ".run"}, {"read": ".out"}]
    with TestClient(create_app(root)) as client:
        assert client.post("/api/views/board/tasks/nope/claim").status_code == 404
        assert client.post("/api/views/board/tasks/nope/result", json={"steps": [], "console": []}).status_code == 404

        # The agent asks (the tools route); this test is the page: it hears of the script on the event stream.
        answer: dict = {}

        def ask():
            answer["r"] = client.post("/api/tools/interact_view", json={"name": "board", "steps": steps})

        events: list = []

        def listen():
            with client.stream("GET", "/api/events") as r:
                for line in r.iter_lines():
                    if line.startswith("data:") and '"view_task"' in line:
                        events.append(json.loads(line[5:]))
                        return

        hear = threading.Thread(target=listen, daemon=True)
        hear.start()
        time.sleep(0.3)
        asker = threading.Thread(target=ask, daemon=True)
        asker.start()
        hear.join(5)
        assert events and events[0]["view"] == "board"
        base = f"/api/views/board/tasks/{events[0]['id']}"
        assert client.post(f"{base}/result", json={"steps": [], "console": []}).status_code == 404  # not claimed yet
        claim = client.post(f"{base}/claim")
        assert claim.status_code == 200 and claim.json() == {"id": events[0]["id"], "view": "board", "steps": steps, "width": 1024, "height": 720, "dark": None}
        assert client.post(f"{base}/claim").status_code == 409
        assert client.post(f"/api/views/nope/tasks/{events[0]['id']}/claim").status_code == 404
        assert client.post(f"{base}/result", json={"steps": [{"ok": True}] * 3, "console": []}).status_code == 400
        assert client.post(f"{base}/result", json={"steps": [], "console": [{"level": "trace", "text": "x"}]}).status_code == 400
        result = {
            "steps": [{"ok": True, "ms": 400.7, "said": "clicked <button>"}, {"ok": True, "ms": 410, "value": "x" * 9000}],
            "requests": [{"method": "query", "what": "select 1", "ms": 405}],
            "console": [],
            "dark": False,
        }
        assert client.post(f"{base}/result", json=result).status_code == 200
        asker.join(5)
        got = answer["r"].json()
        assert got["ok"] is True and got["view"] == "board"
        lines = got["text"].splitlines()
        assert lines[0] == "view board (1024x720, light): rendered, then all 2 steps ran"
        assert lines[1] == "1. click .run at +0.4s: clicked <button>" and len(lines[2]) < 6100
        assert client.post(f"{base}/claim").status_code == 404  # answered: nobody waits for it


def test_guide_lists_the_view_tools(tmp_path):
    with TestClient(create_app(project(tmp_path))) as client:
        guide = client.get("/api/guide").json()
    assert {"list_views", "read_view", "write_view", "write_view_file", "delete_view_file"} <= {t["name"] for t in guide["tools"]}
    assert "## Views" in guide["instructions"]


def test_the_views_runtime_is_served_under_the_api(tmp_path, monkeypatch):
    import exuvia.server as server

    static = tmp_path / "static"
    monkeypatch.setattr(server, "STATIC", static)
    with TestClient(create_app(project(tmp_path / "p"))) as client:
        missing = client.get("/api/view-runtime/runtime.js")
        assert missing.status_code == 404 and "not built" in missing.json()["detail"]
        # Only the runtime, no UI: a headless install (the UI routes stay off).
        (static / "view-runtime").mkdir(parents=True)
        (static / "view-runtime" / "runtime.js").write_text("/*rt*/", encoding="utf-8")
        got = client.get("/api/view-runtime/runtime.js")
        assert got.status_code == 200 and got.text == "/*rt*/"
        assert got.headers["content-type"].startswith("text/javascript")
    project(tmp_path / "templates" / "tpl")
    with TestClient(create_hub_app(tmp_path / "hub", tmp_path / "templates")) as hub:
        assert hub.post("/api/projects", json={"id": "a", "template": "tpl"}).status_code == 200
        assert hub.get("/p/a/api/view-runtime/runtime.js").text == "/*rt*/"
        assert hub.get("/p/nope/api/view-runtime/runtime.js").status_code == 404


# -- file watcher ------------------------------------------------------------------------
def test_editing_view_files_on_disk_is_seen(tmp_path):
    root = project(tmp_path, {"board": {"view.json": manifest(), "App.tsx": APP}})
    ws = Workspace(root)

    async def go():
        await ws.start()
        try:
            await asyncio.sleep(0.5)  # let the watcher start
            (root / "views" / "board" / "App.tsx").write_text(APP.replace("hello", "edited"), encoding="utf-8")
            (root / "views" / "fresh").mkdir()
            (root / "views" / "fresh" / "view.json").write_text("{}", encoding="utf-8")
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                revs = ws.code_revisions(view="board")
                if "fresh" in ws.graph.views and revs and revs[0]["origin"] == "file":
                    return revs
                await asyncio.sleep(0.1)
            return ws.code_revisions(view="board")
        finally:
            await ws.stop()

    revs = asyncio.run(go())
    assert revs[0]["origin"] == "file" and revs[0]["path"] == "views/board/App.tsx"
    assert "fresh" in ws.graph.views
    assert [r["origin"] for r in ws.code_revisions(view="fresh")] == ["file"]


def test_stopping_waits_for_a_reload_the_watcher_started(tmp_path):
    # Hub.apply_template deletes views/ right after stop(); on Windows a file
    # that the watcher's reload still has open cannot be deleted.
    root = project(tmp_path, {"board": {"view.json": manifest(), "App.tsx": APP}})
    ws = Workspace(root)
    started, finished = threading.Event(), threading.Event()
    real_reload = ws.reload

    def slow_reload():
        started.set()
        time.sleep(0.5)
        real_reload()
        finished.set()

    ws.reload = slow_reload

    async def go():
        await ws.start()
        try:
            await asyncio.sleep(0.5)  # let the watcher start
            (root / "views" / "board" / "App.tsx").write_text(APP.replace("hello", "edited"), encoding="utf-8")
            assert await asyncio.to_thread(started.wait, 15)
        finally:
            await ws.stop()
        return finished.is_set()

    assert asyncio.run(go())


# -- hub -------------------------------------------------------------------------------------
def test_hub_templates_and_exports_carry_views(tmp_path):
    tpl = project(
        tmp_path / "templates" / "tpl",
        {"board": {"view.json": manifest(), "App.tsx": APP, "parts/Old.tsx": "export {};\n"}},
    )
    with TestClient(create_hub_app(tmp_path / "hub", tmp_path / "templates")) as hub:
        assert hub.post("/api/projects", json={"id": "a", "template": "tpl"}).status_code == 200
        views = hub.get("/p/a/api/views").json()["views"]
        assert [v["name"] for v in views] == ["board"]
        assert views[0]["files"] == ["App.tsx", "parts/Old.tsx", "view.json"]

        # The project grows a view of its own and edits the template's.
        hub.put("/p/a/api/views/mine", json={})
        hub.put("/p/a/api/views/board/files/App.tsx", json={"source": APP.replace("hello", "local")})

        # The template moves on: Old.tsx goes, a file and a view are added.
        (tpl / "views" / "board" / "parts" / "Old.tsx").unlink()
        (tpl / "views" / "board" / "parts" / "New.tsx").write_text("export {};\n", encoding="utf-8")
        project(tpl, {"second": {"view.json": "{}", "App.tsx": APP}})
        assert hub.put("/api/projects/a/template", json={"template": "tpl"}).status_code == 200

        views = {v["name"]: v for v in hub.get("/p/a/api/views").json()["views"]}
        assert sorted(views) == ["board", "second"]  # views not in the template are removed, like nodes
        assert views["board"]["files"] == ["App.tsx", "parts/New.tsx", "view.json"]
        assert hub.get("/p/a/api/views/board/files/App.tsx").json()["source"] == APP
        revs = hub.get("/p/a/api/code/revisions", params={"view": "mine"}).json()
        assert revs[0]["hash"] is None and revs[0]["origin"] == "template"  # restorable

        # Export / import round-trips them.
        blob = hub.get("/api/hub/export").content
        names = tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz").getnames()
        assert "a/views/board/parts/New.tsx" in names
        assert hub.delete("/api/projects/a").status_code == 200
        r = hub.post("/api/hub/import", content=blob)
        assert r.status_code == 200 and r.json()["projects"] == ["a"]
        views = {v["name"]: v for v in hub.get("/p/a/api/views").json()["views"]}
        assert sorted(views) == ["board", "second"] and views["board"]["files"] == ["App.tsx", "parts/New.tsx", "view.json"]


def test_a_symlink_out_of_a_view_is_refused(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    root = project(tmp_path / "p", {"board": {"view.json": manifest(), "App.tsx": APP}})
    link_folder(root / "views" / "board" / "escape", outside)
    link_folder(root / "views" / "linked", outside)
    p = Project(root)
    with pytest.raises(ValueError, match="outside"):
        p.write_view_file("board", "escape/x.tsx", "x")
    assert not (outside / "x.tsx").exists()
    assert "escape" not in " ".join(p.view_files("board"))
    # A view folder that is itself a link: nothing is written or deleted through it.
    with pytest.raises(ValueError, match="outside"):
        p.write_view_manifest("linked", {})
    with pytest.raises(KeyError):
        p.delete_view("linked")
    assert list(outside.iterdir()) == []
    # Nor is a manifest read through it.
    (outside / "view.json").write_text(json.dumps({"title": "Not the project's"}), encoding="utf-8")
    assert p.load().views["linked"].title == "linked"


def test_a_folder_link_out_of_the_project_does_not_ship_to_executors(tmp_path):
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / "secret.txt").write_text("s3cret")
    root = project(tmp_path / "p")
    (root / "lib").mkdir()
    link_folder(root / "lib" / "leaks", tmp_path / "outside")
    shipped = {p.relative_to(root).as_posix() for p in bundle_files(root)}
    assert "nodes/prices.py" in shipped and not any("leaks" in p for p in shipped)


def test_acting_as_labels_view_revisions(tmp_path):
    ws = Workspace(project(tmp_path))
    with acting_as("mcp"):
        ws.write_view_manifest("board", {})
    assert ws.code_revisions(view="board")[0]["origin"] == "mcp"


# -- what a view may read ---------------------------------------------------------
def _arrow_rows(resp) -> list[dict]:
    import pyarrow as pa

    return pa.ipc.open_stream(resp.content).read_all().to_pylist()


def test_a_view_reads_only_its_declared_nodes(tmp_path):
    """The view-scoped routes are the only data paths the views runtime uses:
    a node the manifest does not list in ``reads`` is not there at all."""
    from exuvia.arrowstream import MEDIA_TYPE

    root = project(tmp_path, {"board": {"view.json": manifest(reads=["prices"]), "App.tsx": APP}})
    jan2 = {"as_of": "2026-01-02"}
    with TestClient(create_app(root)) as client:
        ws = client.app.state.ws
        run(ws, ["prices", "universe"], params=jan2)
        run(ws, ["prices"], params={"as_of": "2026-01-05"})
        other = Path(ws.artifact_path(ws.store.last_success("universe", ws.node_params("universe", jan2)[1])))
        assert other.is_file()

        q = lambda sql, **kw: client.post("/api/views/board/query", json={"sql": sql, "params": jan2}, **kw)  # noqa: E731
        r = q("select day, px from prices")
        assert r.status_code == 200 and r.json()["rows"] == [["2026-01-02", 1.0]] and r.json()["truncated"] is False
        cut = client.post("/api/views/board/query", json={"sql": "select * from prices__runs", "params": jan2, "limit": 1}).json()
        assert cut["truncated"] is True and "POST /api/views/board/query/export" in cut["note"]
        r = q("select _as_of, day from prices__runs order by 1")
        assert r.json()["rows"] == [["2026-01-02", "2026-01-02"], ["2026-01-05", "2026-01-05"]]
        r = q("select * from prices", headers={"Accept": MEDIA_TYPE})
        assert r.headers["content-type"].startswith(MEDIA_TYPE) and _arrow_rows(r) == [{"day": "2026-01-02", "px": 1.0}]
        # The project-wide route still sees everything.
        assert client.post("/api/query", json={"sql": "select * from universe"}).status_code == 200

        # Undeclared node: not a table in this connection.
        r = q("select * from universe")
        assert r.status_code == 400 and "universe" in r.json()["detail"]
        # Nor can the SQL reach its file, any other file, or undo the lock.
        posix = other.as_posix()
        for sql in (
            f"select * from read_parquet('{other}')",
            f"select * from read_parquet('{posix}')",
            f"select * from read_csv('{(root / 'exuvia.json').as_posix()}')",
            "select * from glob('**')",
            f"copy (select 1) to '{(tmp_path / 'leak.csv').as_posix()}'",
            f"attach '{(tmp_path / 'x.duckdb').as_posix()}' as x",
            "set enable_external_access = true",
            "set lock_configuration = false",
            "set allowed_paths = ['/']",
            "install httpfs",
        ):
            r = q(sql)
            assert r.status_code == 400, (sql, r.json())
        assert not (tmp_path / "leak.csv").exists() and not (tmp_path / "x.duckdb").exists()

        # Node data: the declared node as JSON or Arrow, the other refused.
        r = client.get("/api/views/board/data/prices", params={"params": json.dumps(jan2)})
        assert r.status_code == 200 and r.json()["rows"] == [["2026-01-02", 1.0]]
        r = client.get("/api/views/board/data/prices", params={"params": json.dumps(jan2)}, headers={"Accept": MEDIA_TYPE})
        assert _arrow_rows(r) == [{"day": "2026-01-02", "px": 1.0}]
        r = client.get("/api/views/board/data/universe")
        assert r.status_code == 403 and "reads" in r.json()["detail"]
        assert client.get("/api/views/board/data/nope").status_code == 403
        assert client.get("/api/views/nope/data/prices").status_code == 404
        assert client.post("/api/views/nope/query", json={"sql": "select 1"}).status_code == 404

        # A view whose reads name no existing node still gets a (locked, empty) connection.
        client.put("/api/views/empty", json={"reads": ["later"]})
        assert client.post("/api/views/empty/query", json={"sql": "select 42"}).json()["rows"] == [[42]]
        assert client.post("/api/views/empty/query", json={"sql": f"select * from read_parquet('{posix}')"}).status_code == 400


def test_run_returns_batch_id_runs_and_supports_force_upstream_refresh(tmp_path):
    """POST /api/run returns batch_id, runs, and started when work is queued,
    empty runs with batch_id=None when targets are already fresh, and with
    force_upstream re-runs declared targets and their required non-push
    upstream sources even when cached outputs are fresh (#642)."""
    root = tmp_path / "p"
    (root / "nodes").mkdir(parents=True)
    (root / "exuvia.json").write_text(
        json.dumps({"name": "vol", "params": {"as_of": {"type": "date", "default": "2026-03-01"}}}),
        encoding="utf-8",
    )
    counter = root / "count.txt"
    (root / "nodes" / "pushed_feed.py").write_text(
        "import exuvia\n\n@exuvia.node(push=True)\ndef pushed_feed():\n    return None\n",
        encoding="utf-8",
    )
    (root / "nodes" / "prices.py").write_text(
        "import pathlib, exuvia\n\n"
        "@exuvia.node(params=['as_of'])\n"
        "def prices(pushed_feed):\n"
        "    as_of = exuvia.param('as_of')\n"
        f"    p = pathlib.Path({str(counter)!r})\n"
        "    n = int(p.read_text()) + 1 if p.exists() else 1\n"
        "    p.write_text(str(n))\n"
        "    return {'as_of': str(as_of), 'n': n}\n",
        encoding="utf-8",
    )
    (root / "nodes" / "rolling_vol.py").write_text(
        "import exuvia\n\n"
        "@exuvia.node()\n"
        "def rolling_vol(prices):\n"
        "    return {'as_of': prices['as_of'], 'vol': prices['n'] * 10}\n",
        encoding="utf-8",
    )

    with TestClient(create_app(root)) as client:
        # Push a value so pushed_feed has output without cascading; push nodes are never executed by /api/run.
        r = client.post(
            "/api/nodes/pushed_feed/push",
            params={"cascade": "false"},
            content=json.dumps({"ok": True}),
            headers={"Content-Type": "application/json"},
        )
        assert r.status_code == 200, r.text

        # First run: missing outputs -> queues prices and rolling_vol in one batch.
        r1 = client.post("/api/run", json={"targets": ["rolling_vol"], "params": {"as_of": "2026-03-01"}, "wait": 60})
        assert r1.status_code == 200, r1.text
        d1 = r1.json()
        assert d1["ok"] is True
        assert d1["batch_id"]
        assert d1["started"] == ["prices", "rolling_vol"]
        assert set(d1["run_ids"]) == {"prices", "rolling_vol"}
        assert d1["runs"] == {"prices": "success", "rolling_vol": "success"}
        assert counter.read_text() == "1"

        # GET /api/runs?batch=<batch_id> returns only that batch's runs.
        batch_rows = client.get("/api/runs", params={"batch": d1["batch_id"]}).json()
        assert [row["node"] for row in batch_rows] == ["prices", "rolling_vol"]
        assert all(row["batch_id"] == d1["batch_id"] and row["status"] == "success" for row in batch_rows)

        # Second run with default missing/stale mode: already fresh -> nothing queued.
        r2 = client.post("/api/run", json={"targets": ["rolling_vol"], "params": {"as_of": "2026-03-01"}})
        assert r2.status_code == 200
        d2 = r2.json()
        assert d2["batch_id"] is None
        assert d2["run_ids"] == {}
        assert d2["started"] == []
        assert counter.read_text() == "1"

        # Explicit upstream refresh: re-runs fresh prices and rolling_vol (skipping push node pushed_feed).
        r3 = client.post(
            "/api/run",
            json={
                "targets": ["rolling_vol"],
                "force": True,
                "force_upstream": True,
                "params": {"as_of": "2026-03-01"},
                "wait": 60,
            },
        )
        assert r3.status_code == 200, r3.text
        d3 = r3.json()
        assert d3["ok"] is True
        assert d3["batch_id"] and d3["batch_id"] != d1["batch_id"]
        assert d3["started"] == ["prices", "rolling_vol"]
        assert "pushed_feed" not in d3["run_ids"]
        assert d3["run_ids"]["prices"] != d1["run_ids"]["prices"]
        assert d3["run_ids"]["rolling_vol"] != d1["run_ids"]["rolling_vol"]
        assert counter.read_text() == "2"

        # Verify updated output reflects the fresh upstream execution.
        data = client.get("/api/nodes/rolling_vol/data", params={"params": json.dumps({"as_of": "2026-03-01"})}).json()
        assert data["value"] == {"as_of": "2026-03-01", "vol": 20}

