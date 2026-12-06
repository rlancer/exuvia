"""exuvia.state(): what a node keeps between its runs (#464). Saved only
when the run succeeds, given back to the next run, cleared by a full
refresh, readable and settable over the API."""

import asyncio
import json
import textwrap
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import exuvia
from exuvia.workspace import Workspace

# A sweep through a source too big for one run: each run reads the next page
# after its cursor, and keeps the cursor for the next run. data/fail makes it
# fail after moving the cursor; data/big makes the state too big to keep.
SWEEP = '''
    import os
    import exuvia

    @exuvia.node(retries=RETRIES, retry_delay=0EXTRA)
    def sweep():
        import pandas as pd
        st = exuvia.state()
        page = st.get("cursor", 0)
        print("cursor", page)
        st["cursor"] = page + 1
        st["seen"] = st.get("seen", []) + [page]
        if os.path.exists("data/big"):
            st["blob"] = "x" * 1_100_000
        if os.path.exists("data/fail"):
            if os.path.exists("data/fail_once"):
                os.remove("data/fail")
            raise RuntimeError("the source is down")
        return pd.DataFrame({"date": ["2026-03-02"], "page": [page]})
'''


def write(root: Path, rel: str, body: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")


def project(root: Path, retries: int = 0, extra: str = "") -> Workspace:
    root.mkdir(parents=True, exist_ok=True)
    (root / "exuvia.json").write_text("{}", encoding="utf-8")
    write(root, "nodes/sweep.py", SWEEP.replace("RETRIES", str(retries)).replace("EXTRA", extra))
    (root / "data").mkdir(exist_ok=True)
    return Workspace(root)


def run(ws, **kw):
    async def main():
        ws.bus.bind(asyncio.get_running_loop())
        return await ws.run(["sweep"], force={"sweep"}, **kw)

    return asyncio.run(main())["sweep"]


def cursor_seen(ws, run_id):
    line = [ln for ln in ws.store.run(run_id)["log"].splitlines() if ln.startswith("cursor ")][-1]
    return int(line.split()[1])


def test_state_carries_over_between_runs(tmp_path):
    ws = project(tmp_path)
    r1 = run(ws)
    assert r1["status"] == "success", r1["error"]
    assert cursor_seen(ws, r1["id"]) == 0
    st = ws.store.node_state("sweep")
    assert st["data"] == {"cursor": 1, "seen": [0]} and st["run_id"] == r1["id"]
    assert "exuvia: state saved (2 keys)" in ws.store.run(r1["id"])["log"]
    r2 = run(ws)
    assert cursor_seen(ws, r2["id"]) == 1
    assert ws.store.node_state("sweep")["data"] == {"cursor": 2, "seen": [0, 1]}


def test_a_failed_run_saves_nothing(tmp_path):
    ws = project(tmp_path)
    run(ws)
    (tmp_path / "data" / "fail").write_text("")
    r = run(ws)
    assert r["status"] == "failed" and "the source is down" in r["error"]
    assert ws.store.node_state("sweep")["data"] == {"cursor": 1, "seen": [0]}
    (tmp_path / "data" / "fail").unlink()
    r = run(ws)
    assert cursor_seen(ws, r["id"]) == 1  # resumes where the last good run left it


def test_a_retry_starts_from_the_saved_state(tmp_path):
    ws = project(tmp_path, retries=1)
    (tmp_path / "data" / "fail").write_text("")
    (tmp_path / "data" / "fail_once").write_text("")
    r = run(ws)
    assert r["status"] == "success", r["error"]
    log = ws.store.run(r["id"])["log"]
    assert [ln for ln in log.splitlines() if ln.startswith("cursor ")] == ["cursor 0", "cursor 0"]
    assert ws.store.node_state("sweep")["data"] == {"cursor": 1, "seen": [0]}


def test_state_too_big_fails_the_run(tmp_path):
    ws = project(tmp_path)
    run(ws)
    (tmp_path / "data" / "big").write_text("")
    r = run(ws)
    assert r["status"] == "failed" and "over the 1 MB" in r["error"]
    assert ws.store.node_state("sweep")["data"] == {"cursor": 1, "seen": [0]}


def test_full_refresh_starts_from_an_empty_state(tmp_path):
    ws = project(tmp_path, extra=', partition_by="date"')
    run(ws)
    run(ws)
    assert ws.store.node_state("sweep")["data"]["cursor"] == 2
    r = run(ws, full_refresh={"sweep"})
    assert r["status"] == "success", r["error"]
    assert cursor_seen(ws, r["id"]) == 0
    assert ws.store.node_state("sweep")["data"] == {"cursor": 1, "seen": [0]}


def test_a_node_that_keeps_nothing_saves_nothing(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    (root / "exuvia.json").write_text("{}")
    write(root, "nodes/plain.py", '''
        import exuvia

        @exuvia.node()
        def plain():
            return {"a": 1}
    ''')
    ws = Workspace(root)

    async def main():
        ws.bus.bind(asyncio.get_running_loop())
        return await ws.run(["plain"])

    assert asyncio.run(main())["plain"]["status"] == "success"
    assert ws.store.node_state("plain") is None
    assert "state saved" not in ws.store.last_success("plain")["log"]


def test_state_outside_a_run():
    st = exuvia.state()
    st["k"] = [1, 2]
    assert exuvia.state()["k"] == [1, 2]
    with pytest.raises(TypeError, match="JSON value"):
        st["when"] = object()
    with pytest.raises(TypeError, match="keys are text"):
        st[3] = 1
    st.clear()


def test_state_values_are_copies():
    st = exuvia.State({"q": [1]})
    items = [1, 2]
    st["q"] = items
    items.append(3)
    assert st["q"] == [1, 2]
    assert st._changed() == {"q": [1, 2]}
    assert exuvia.State({"a": 1})._changed() is None


def test_state_api(tmp_path):
    from exuvia.server import create_app

    root = tmp_path / "p"
    project(root)
    with TestClient(create_app(root)) as c:
        assert c.get("/api/nodes/sweep/state").json()["state"] == {}
        assert c.post("/api/nodes/sweep/run", json={"wait": 60}).json()["ok"]
        got = c.get("/api/nodes/sweep/state").json()
        assert got["state"] == {"cursor": 1, "seen": [0]} and got["run_id"]
        put = c.put("/api/nodes/sweep/state", json={"state": {"cursor": 40}})
        assert put.status_code == 200 and put.json()["state"] == {"cursor": 40} and put.json()["run_id"] is None
        assert c.post("/api/nodes/sweep/run", json={"wait": 60}).json()["ok"]
        assert c.get("/api/nodes/sweep/state").json()["state"]["cursor"] == 41
        too_big = c.put("/api/nodes/sweep/state", json={"state": {"x": "y" * 1_100_000}})
        assert too_big.status_code == 413
        assert c.get("/api/nodes/nope/state").status_code == 404
        assert json.loads(c.get("/api/project").text)  # the project still loads
