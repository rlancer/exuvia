"""examples/privacy_laws: opens with its answers and no key; a refresh asks again, checks quotes, and logs what changed."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import re
import shutil
import socket
import threading
import time
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from exuvia import render
from exuvia.mail import view_link
from exuvia.server import create_app
from exuvia.workspace import Workspace
from tests.test_render import PATIENCE, Browser, chrome  # noqa: F401 - the fixture

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "privacy_laws"

# Stand-ins, in lib/ of the copy, for the model and the web: data/web.json has each state's page and what
# the first model answers from it, and what the second says.
FAKE = '''
import json, threading, types
from pathlib import Path
from exuvia import llm, web

one_at_a_time = threading.Lock()  # states are asked on threads, and on Windows two appends at once can lose one

def world():
    return json.loads(Path("data/web.json").read_text())

def run_tools(prompt, *, tools, finish, **kw):
    state = prompt.split("State: ")[1].split("\\n")[0].split(".")[0]
    with one_at_a_time, open("data/asked.txt", "a") as f:
        f.write(finish + " " + state + "\\n")
    me = world()[state]
    if finish == "verdicts" and me.get("crash"):
        raise AttributeError("not the model's doing")
    if finish == "submit" and me.get("down"):
        raise llm.LLMError("no answer")
    if finish == "verdicts":
        said = {f: me["verdicts"].get(f, "supported") for f in me["answers"]}
        args = {"verdicts": [{"field": f, "why": "w", "verdict": v, "better_value": "none" if v == "wrong" else ""} for f, v in said.items()]}
    else:
        args = {"findings": [{"field": f, "value": v, "quote": q, "url": state} for f, (v, q) in me["answers"].items()]}
    calls = []
    for _ in range(5):
        try:
            item = {"submit": "Finding", "verdicts": "Verdict"}[finish]
            made = [types.SimpleNamespace(**{"better_value": "", **a}) for a in next(iter(args.values()))]
            tools[finish](made)
        except ValueError as e:
            calls.append((finish, args, str(e), False))
            continue
        if finish == "verdicts" and me.get("no_search"):
            calls.append(("search", {}, "out of credits", False))
        calls.append((finish, args, "", True))
        return llm.ToolRun(answer=args, calls=calls)
    return llm.ToolRun(calls=calls, stopped="refused")

def fetch(url, **kw):
    page = world()[url]["page"]
    if page is None:
        raise web.PageError("did not open")
    return page

llm.run_tools, web.fetch = run_tools, fetch
'''
LAW = {
    "page": "This Act takes effect July 1, 2024. It applies to 100,000 consumers. The attorney general shall give 30 days to cure.",
    "answers": {"effective_date": ["2024-07-01", "takes effect July 1, 2024"], "threshold": ["100000", "applies to 100,000 consumers"],
                "cure_days": ["30", "shall give 30 days to cure"]},
    "verdicts": {},
}


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "privacy_laws"
    shutil.copytree(EXAMPLE, root, ignore=shutil.ignore_patterns(".exuvia", "dist"))
    return root


def run(root: Path, *nodes: str, force: tuple[str, ...] = (), then=lambda ws: None):
    async def go():
        ws = Workspace(root)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            if force:
                await ws.run(list(force), force=set(force), cascade=False)
            await ws.run(list(nodes) or ["changes"], cascade=False)
            failed = {n: r["error"] for n in ws.graph.nodes if (r := ws.store.last_attempt(n)) and r["status"] == "failed"}
            assert not failed, failed
            return then(ws)
        finally:
            ws.store.close()

    return asyncio.run(go())


def rows(ws: Workspace, sql: str) -> list[dict]:
    answer = ws.query(sql, limit=500)
    names = [c["name"] for c in answer["columns"]]
    return [dict(zip(names, row, strict=True)) for row in answer["rows"]]


def test_the_answers_it_comes_with(project):
    config = json.loads((EXAMPLE / "exuvia.json").read_text())
    with TestClient(create_app(project)) as client:
        found = client.get("/api/project").json()
        assert [n["name"] for n in found["nodes"] if n.get("parse_error")] == []
        assert {n for s in config["stages"].values() for n in s["nodes"]} == {n["name"] for n in found["nodes"]}
        assert [v["parse_error"] for v in found["views"]] == [None]
    matrix = run(project, then=lambda ws: rows(ws, "select * from matrix"))
    assert len(matrix) == 150 and len({r["state"] for r in matrix}) == 50
    by = {(r["state"], r["field"]): r for r in matrix}
    assert by["Virginia", "effective_date"]["value"] == "2023-01-01" and by["Texas", "threshold"]["value"] == "none"
    # What a quote check says is so: the page's own words around it are kept, and hold it.
    from exuvia import web

    kept = pd.read_parquet(EXAMPLE / "data" / "findings.parquet")
    for r in kept[kept["quote_check"] == "on the page"].itertuples():
        assert web.find_quote(r.passage, r.quote), (r.state, r.field)
    for r in matrix:
        value = r["value"]
        assert value is None or value in ("none", "no law") or re.fullmatch(r"\d{4}-\d\d-\d\d|\d+", value), r
        assert r["status"] in ("checked", "not judged", "not confirmed", "disputed", "quote not found", "page did not open", "missing")


@pytest.fixture
def small(project):
    """Three made-up states, no answers kept, a key, and stand-ins for the model and the web."""
    (project / "lib" / "fake.py").write_text(FAKE, encoding="utf-8")
    for node in ("findings", "judged"):
        path = project / "nodes" / f"{node}.py"
        source = path.read_text(encoding="utf-8")
        path.write_text(source.replace("from exuvia import llm, web\n", "from exuvia import llm, web\nimport lib.fake\n"), encoding="utf-8")
        kept = project / "data" / f"{node}.parquet"
        pd.read_parquet(kept).head(0).to_parquet(kept)
    (project / "nodes" / "states.py").write_text(
        'import exuvia\nimport pandas as pd\n\n@exuvia.node(key="state")\ndef states():\n'
        '    return pd.DataFrame({"state": ["Aland", "Bland", "Cland"]})\n', encoding="utf-8")
    ws = Workspace(project)
    ws.set_env_var("OPENROUTER_API_KEY", "x", secret=True)
    ws.store.close()
    world(project, Aland=LAW, Bland=LAW, Cland=LAW)
    return project


def world(root: Path, **states):
    path = root / "data" / "web.json"
    old = json.loads(path.read_text()) if path.exists() else {}
    path.write_text(json.dumps({**old, **states}), encoding="utf-8")


def asked(root: Path) -> list[str]:
    path = root / "data" / "asked.txt"
    lines = path.read_text().splitlines() if path.exists() else []
    path.unlink(missing_ok=True)
    return sorted(lines)


def older(root: Path, *states: str):
    """Make ``states`` due: as if they were read a month ago."""
    ws = Workspace(root)
    known = ws.store.node_state("findings")["data"]
    ws.store.set_node_state("findings", {**known, **{s: str(dt.date.today() - dt.timedelta(40)) for s in states}})
    ws.store.close()


def status(ws):
    return {(r["state"], r["field"]): (r["value"], r["status"]) for r in rows(ws, "select * from matrix")}


def test_a_refresh_asks_again_marks_what_is_in_doubt_and_says_what_changed(small):
    invented = {**LAW, "answers": {**LAW["answers"], "threshold": ["35000", "applies to 35,000 consumers"]}}
    world(small, Bland={**invented, "verdicts": {"cure_days": "wrong"}}, Cland={**LAW, "down": True})
    first = run(small, then=status)
    assert first["Aland", "threshold"] == ("100000", "checked")
    assert first["Bland", "threshold"] == ("35000", "quote not found")
    assert first["Bland", "cure_days"] == ("30", "disputed")
    assert first["Cland", "threshold"] == (None, "missing")  # and the other two were kept
    assert asked(small) == ["submit Aland", "submit Bland", "submit Cland", "verdicts Aland", "verdicts Bland"]

    # The next run asks only about the state it has nothing on.
    world(small, Cland={**LAW, "page": None})
    second = run(small, force=("findings",), then=status)
    assert second["Cland", "cure_days"] == ("30", "page did not open")
    assert asked(small) == ["submit Cland", "verdicts Cland"]

    # A month on, one law has been amended.
    amended = json.loads(json.dumps(LAW).replace("100,000", "50,000").replace("100000", "50000"))
    world(small, Aland=amended)
    older(small, "Aland", "Bland")
    changes, posts = run(small, force=("findings",), then=lambda ws: (rows(ws, "select * from changes"), ws.store.posts()))
    assert [(c["state"], c["field"], c["before"], c["after"]) for c in changes] == [("Aland", "threshold", "100000", "50000")]
    assert "**Aland**, consumers: 100000 → 50000" in json.dumps(posts, ensure_ascii=False, default=str)
    assert asked(small) == ["submit Aland", "submit Bland", "verdicts Aland"]  # Bland's answers are the ones already judged


def test_a_fresh_copy_has_the_changes_seen_before(project):
    seen = {"seen_on": "2026-06-01", "state": "Virginia", "field": "cure_days", "before": "60", "after": "30", "status": "checked", "url": "https://a.gov"}
    pd.DataFrame([seen]).astype("string").to_parquet(project / "data" / "changes.parquet", index=False)
    changes, posts = run(project, then=lambda ws: (rows(ws, "select * from changes"), ws.store.posts()))
    assert changes == [seen] and not posts


def test_a_reviewer_whose_searches_fail_has_not_judged(small):
    world(small, Aland={**LAW, "no_search": True})
    assert run(small, then=status)["Aland", "threshold"] == ("100000", "not judged")
    world(small, Aland=LAW)
    asked(small)
    assert run(small, force=("judged",), then=status)["Aland", "threshold"] == ("100000", "checked")
    assert asked(small) == ["verdicts Aland"]


def test_what_was_judged_is_kept_when_one_state_crashes(small):
    world(small, Bland={**LAW, "crash": True})
    first = run(small, then=status)
    assert [first[s, "threshold"][1] for s in ("Aland", "Bland", "Cland")] == ["checked", "not judged", "checked"]


def test_a_correction_outlives_the_next_refresh(small):
    run(small)
    with TestClient(create_app(small)) as client:
        saved = client.post("/api/tables/corrections/rows", json={"request_id": "correction-1", "edits": [
            {"key": {"state": "Aland", "field": "cure_days"}, "base": 0,
             "set": {"value": "none", "source": "https://a.gov/act", "note": "It ended."}}]})
        assert saved.status_code == 200, saved.text
        assert client.post("/api/tables/corrections/publish").status_code == 200
    older(small, "Aland")
    after = run(small, force=("findings",), then=lambda ws: rows(ws, "select * from matrix where state='Aland' and field='cure_days'"))[0]
    assert (after["value"], after["status"], after["found_value"]) == ("none", "corrected", "30")
    assert after["url"] == "https://a.gov/act" and after["note"] == "It ended."


def test_the_view_shows_an_answer_and_takes_a_correction(project, chrome, monkeypatch):  # noqa: F811
    import uvicorn

    for name in ("EXUVIA_AUTH", "EXUVIA_BROWSER_AUTH", "EXUVIA_DB", "EXUVIA_API_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    run(project)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(project), host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    def until(script: str) -> None:
        """Run ``script`` in the view until it says true."""
        deadline = time.monotonic() + PATIENCE
        while True not in page.frame_eval(script):
            assert time.monotonic() < deadline, script
            b.pump(0.2)

    first = "document.querySelector('.state article')"
    try:
        while not server.started:
            time.sleep(0.05)
        with Browser(chrome) as b:
            page = render._Page(b, 1100, 900, 1)
            try:
                page.main = page.cmd("Page.navigate", {"url": view_link(f"http://127.0.0.1:{port}/", "state_privacy_laws", {})})["frameId"]
                until("document.querySelectorAll('.map button').length === 50")
                until("(document.querySelector('.map button[title=Virginia]').click(), true)")
                until("document.querySelector('.state h2').textContent === 'Virginia'")
                until(f"{first}.querySelector('.value').textContent.startsWith('Jan 1, 2023')")
                until(f"({first}.querySelector('.links button').click(), true)")
                until(f"{first}.querySelector('form') !== null")
            finally:
                page.close()
    finally:
        server.should_exit = True
        thread.join(10)
