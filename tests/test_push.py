"""Push nodes: output uploaded from another machine (a licensed data
terminal's desktop, say) rather than computed, recorded as a run that cascades."""

import asyncio
import io
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import PureWindowsPath

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import exuvia
from exuvia.project import Project
from exuvia.pushing import PushError, UnreadablePush, encode, save_pushed
from exuvia.server import create_app
from exuvia.workspace import Workspace

from test_engine import py, run, write

TOKEN = "push-test-token"
PARQUET = {"Content-Type": "application/vnd.apache.parquet"}


def graph(root, push_kw="push=True"):
    """``prices`` is pushed; ``doubled`` reads it."""
    py(root, "prices", kw=push_kw, body="raise RuntimeError('a push node never runs here')")
    py(root, "doubled", params='prices: "duckdb.DuckDBPyRelation"', body='return prices.project("x, x * 2 as y")')


def parquet(df):
    buf = io.BytesIO()
    df.to_parquet(buf, index=False)
    return buf.getvalue()


def push(ws, name, df_or_json, fmt="parquet", tmp=None, **kw):
    path = tmp / f"upload.{fmt}"
    if fmt == "parquet":
        path.write_bytes(parquet(df_or_json))
    else:
        path.write_text(df_or_json, encoding="utf-8")

    async def go():
        ws.bus.bind(asyncio.get_running_loop())
        res = await ws.push(name, path, fmt, **kw)
        for _ in range(100):  # the cascade it spawned
            pending = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
            if not pending:
                break
            await asyncio.gather(*pending)
        return res

    return asyncio.run(go())


def test_push_parses_and_takes_no_upstreams_or_schedule(tmp_path):
    graph(tmp_path)
    py(tmp_path, "with_dep", params="doubled", kw="push=True")
    py(tmp_path, "scheduled", kw='push=True, schedule="0 9 * * *"')
    py(tmp_path, "not_bool", kw='push="yes"')
    nodes = Project(tmp_path).load().nodes
    assert nodes["prices"].push and nodes["prices"].parse_error is None
    assert not nodes["doubled"].push
    assert "takes no upstream nodes" in nodes["with_dep"].parse_error
    assert "has no schedule" in nodes["scheduled"].parse_error
    assert "True or False" in nodes["not_bool"].parse_error


def test_a_push_is_a_run_that_cascades_and_nothing_here_runs_the_node(tmp_path):
    graph(tmp_path)
    ws = Workspace(tmp_path)
    st = ws.status()
    assert (st["prices"]["state"], st["prices"]["reason"]) == ("new", "waiting for a push")
    # Running everything leaves the push node alone; what reads it can't run yet.
    res = run(ws, ["prices", "doubled"])
    assert set(res) == {"doubled"}
    assert res["doubled"]["error"] == "upstream prices has not been pushed yet (exuvia push)"
    assert ws.store.runs_for("prices") == []

    pushed = push(ws, "prices", pd.DataFrame({"x": [1, 2, 3]}), tmp=tmp_path, note="from the terminal")
    assert (pushed["status"], pushed["trigger"], pushed["rows"]) == ("success", "push", 3)
    log = ws.store.run(pushed["id"])["log"]
    assert "output pushed: from the terminal" in log and "3 rows, 1 columns" in log
    st = ws.status()
    assert st["prices"]["state"] == "fresh" and st["doubled"]["state"] == "fresh"
    cascaded = ws.store.runs_for("doubled")[0]
    assert cascaded["trigger"] == "cascade" and cascaded["status"] == "success"
    assert list(ws.preview("doubled")["rows"]) == [[1, 2], [2, 4], [3, 6]]

    # The same data again: the same output, so nothing downstream re-runs.
    again = push(ws, "prices", pd.DataFrame({"x": [1, 2, 3]}), tmp=tmp_path)
    assert again["artifact_id"] == pushed["artifact_id"]
    assert len(ws.store.runs_for("doubled")) == 2  # the failed run and the cascade

    # Editing the push node's file doesn't make its pushed output stale.
    py(tmp_path, "prices", kw="push=True", body="'''Daily closes from the terminal.'''")
    ws.reload()
    assert ws.status()["prices"]["state"] == "fresh"


def test_unreadable_data_is_a_failed_run_and_only_push_nodes_take_pushes(tmp_path):
    graph(tmp_path)
    ws = Workspace(tmp_path)
    bad = tmp_path / "bad.parquet"
    bad.write_bytes(b"not parquet at all")

    async def go(name, path, fmt):
        return await ws.push(name, path, fmt)

    failed = asyncio.run(go("prices", bad, "parquet"))
    assert failed["status"] == "failed" and failed["trigger"] == "push"
    assert ws.status()["prices"]["state"] == "failed"
    with pytest.raises(ValueError, match="not a push node"):
        asyncio.run(go("doubled", bad, "parquet"))
    with pytest.raises(KeyError):
        asyncio.run(go("nope", bad, "parquet"))


def test_a_push_that_dies_midway_is_a_failed_run(tmp_path):
    graph(tmp_path)
    ws = Workspace(tmp_path)

    def down(rel):
        raise OSError("the object store is down")

    ws._upload = down
    with pytest.raises(OSError):
        push(ws, "prices", pd.DataFrame({"x": [1]}), tmp=tmp_path)
    assert [r["status"] for r in ws.store.runs_for("prices")] == ["failed"]
    assert ws.status()["prices"]["state"] != "running" and not ws._inflight


def test_json_and_run_parameters(tmp_path):
    (tmp_path / "exuvia.json").write_text(json.dumps({"params": {"as_of": {"type": "date", "default": "2026-11-20"}}}))
    py(tmp_path, "curve", kw='push=True, params=["as_of"]')
    ws = Workspace(tmp_path)
    one = push(ws, "curve", '{"tenor": [1, 2], "rate": [4.1, 4.3]}', fmt="json", tmp=tmp_path,
               params={"as_of": "2026-11-19"})
    assert (one["kind"], one["params"]) == ("json", {"as_of": "2026-11-19"})
    assert ws.status({"as_of": "2026-11-19"})["curve"]["state"] == "fresh"
    assert ws.status({"as_of": "2026-11-20"})["curve"]["state"] == "new"


def test_the_api_takes_pushes_and_refuses_to_run_or_schedule_a_push_node(tmp_path):
    graph(tmp_path)
    with TestClient(create_app(tmp_path)) as client:
        body = parquet(pd.DataFrame({"x": [5]}))
        r = client.post("/api/nodes/prices/push", content=body, headers=PARQUET, params={"note": "desk 4"})
        assert r.status_code == 200, r.text
        assert r.json()["run"]["rows"] == 1 and "log" not in r.json()["run"]
        r = client.post("/api/nodes/prices/run", json={})
        assert r.status_code == 400 and "push node" in r.json()["detail"]
        r = client.post("/api/nodes/prices/schedule", json={"cron": "0 9 * * *"})
        assert r.status_code == 400 and "push node" in r.json()["detail"]
        r = client.post("/api/nodes/prices/push", content=body, headers={"Content-Type": "image/png"})
        assert r.status_code == 400 and "parquet" in r.json()["detail"]
        # What a page on another site can send without asking first: a form or
        # text/plain, even naming the format (the server may have no auth).
        for ct in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data; boundary=x", None):
            r = client.post("/api/nodes/prices/push", content=b'{"x": [1]}', params={"format": "json"},
                            headers={"Content-Type": ct} if ct else {})
            assert r.status_code == 415, (ct, r.text)
        octet = {"Content-Type": "application/octet-stream"}
        r = client.post("/api/nodes/prices/push", content=b"junk", headers=octet, params={"format": "parquet"})
        assert r.status_code == 422 and "could not be read" in r.json()["detail"]
        # The error names the pushed file, not where the server keeps it (#382).
        detail = r.json()["detail"]
        assert "ArrowInvalid: " in detail and "the pushed file" in detail, detail
        assert str(tmp_path) not in detail and "push-" not in detail, detail
        r = client.post("/api/nodes/prices/push", content=b"{oops", headers={"Content-Type": "application/json"})
        assert r.status_code == 422 and "JSONDecodeError: " in r.json()["detail"]
        r = client.post("/api/nodes/prices/push", content=b"null", headers={"Content-Type": "application/json"})
        assert r.status_code == 422 and "ValueError: the JSON is null" in r.json()["detail"]
        r = client.post("/api/nodes/doubled/push", content=body, headers=PARQUET)
        assert r.status_code == 400 and "not a push node" in r.json()["detail"]
        r = client.post("/api/nodes/prices/push", content=body, headers=PARQUET, params={"params": "[1]"})
        assert r.status_code == 400
        r = client.post("/api/nodes/prices/push", content=b"", headers=PARQUET)
        assert r.status_code == 400 and "nothing was sent" in r.json()["detail"]
    leftovers = [p.name for p in (tmp_path / ".exuvia").iterdir() if p.name.startswith("push-")]
    assert leftovers == []


@pytest.mark.parametrize("error", [
    lambda path: OSError(13, "Permission denied", str(path)),  # backslashes doubled
    lambda path: ValueError(f"could not open '{path.as_posix()}'"),  # as Arrow writes it
])
def test_an_unreadable_push_is_not_told_the_servers_path_on_windows(tmp_path, monkeypatch, error):
    import pyarrow.parquet as pq

    def refuse(path):
        raise error(path)

    monkeypatch.setattr(pq, "read_table", refuse)
    with pytest.raises(UnreadablePush) as e:
        save_pushed(PureWindowsPath(r"C:\srv\wf\.exuvia\push-1.parquet"), "parquet", tmp_path)
    assert "'the pushed file'" in str(e.value) and "srv" not in str(e.value)


def test_save_pushed_releases_parquet_file_handle_immediately(tmp_path):
    """Both valid and malformed Parquet uploads must close their OS file handle
    before save_pushed returns so Windows can unlink the temp file (#540)."""
    import gc
    import os
    from pathlib import Path

    def open_fds_for(path: Path) -> list[str]:
        proc_fd = Path("/proc/self/fd")
        if not proc_fd.is_dir():
            return []
        target = os.path.realpath(path)
        found = []
        for entry in proc_fd.iterdir():
            try:
                if os.path.realpath(entry) == target:
                    found.append(entry.name)
            except OSError:
                pass
        return found

    out_dir = tmp_path / "out"
    bad = tmp_path / "push-bad.parquet"
    bad.write_bytes(b"junk")
    good = tmp_path / "push-good.parquet"
    pd.DataFrame({"x": [1, 2]}).to_parquet(good, index=False)

    was_enabled = gc.isenabled()
    gc.disable()
    try:
        with pytest.raises(UnreadablePush):
            save_pushed(bad, "parquet", out_dir)
        assert open_fds_for(bad) == []
        bad.unlink()

        save_pushed(good, "parquet", out_dir)
        assert open_fds_for(good) == []
        good.unlink()
    finally:
        if was_enabled:
            gc.enable()



def test_the_agent_is_told_a_push_node_is_pushed_not_run(tmp_path):
    graph(tmp_path)
    with TestClient(create_app(tmp_path)) as client:
        r = client.post("/api/tools/run_node", json={"name": "prices"})
        assert "push node" in json.dumps(r.json())


def test_encode():
    data, fmt = encode(pd.DataFrame({"x": [1]}))
    assert fmt == "parquet" and pd.read_parquet(io.BytesIO(data))["x"].tolist() == [1]
    data, fmt = encode({"a": 1})
    assert fmt == "json" and json.loads(data) == {"a": 1}
    with pytest.raises(PushError, match="its own push node"):
        encode({"a": pd.DataFrame({"x": [1]})})
    with pytest.raises(PushError, match="nothing to push"):
        encode(None)
    with pytest.raises(PushError, match=r"\.parquet, \.csv or \.json"):
        encode("prices.xlsx")


@pytest.fixture
def served(tmp_path, monkeypatch):
    import uvicorn

    monkeypatch.setenv("EXUVIA_API_TOKEN", TOKEN)
    graph(tmp_path)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(tmp_path), host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    monkeypatch.delenv("EXUVIA_API_TOKEN")
    yield f"http://127.0.0.1:{port}", tmp_path
    server.should_exit = True
    thread.join(timeout=10)


def test_pushing_from_python_and_from_the_command_line(served, tmp_path):
    url, root = served
    with pytest.raises(PushError, match="needs a token"):
        exuvia.push(url, "prices", pd.DataFrame({"x": [1]}))
    pushed = exuvia.push(url, "prices", pd.DataFrame({"x": [1, 2]}), token=TOKEN, note="from python")
    assert pushed["status"] == "success" and pushed["rows"] == 2

    csv = tmp_path / "closes.csv"
    csv.write_text("x\n7\n8\n9\n", encoding="utf-8")
    out = subprocess.run(
        [sys.executable, "-m", "exuvia.cli", "push", "prices", str(csv), "--url", url, "--note", "nightly"],
        capture_output=True, text=True, env={**os.environ, "EXUVIA_API_TOKEN": TOKEN},
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.startswith("pushed prices: 3 rows")
    with pytest.raises(PushError, match="no node named"):
        exuvia.push(url, "missing", pd.DataFrame({"x": [1]}), token=TOKEN)
    with pytest.raises(PushError, match="plain http"):
        exuvia.push("http://203.0.113.9/p/x", "prices", pd.DataFrame({"x": [1]}), token=TOKEN)
    # A --url that already ends in /api (a proxy's address for the project's API, say): the error
    # names the address asked, which the 404 (no UI) or 405 (the workbench's pages) does not.
    with pytest.raises(PushError, match=r"no exuvia project .*: POST http://127\.0\.0\.1:\d+/api/api/nodes/prices/push answered 40[45]"):
        exuvia.push(url + "/api", "prices", pd.DataFrame({"x": [1]}), token=TOKEN)


# -- several related pushes (#354) -------------------------------------------------------


def star(root):
    """Two lookups and a fact table, pushed; ``joined`` reads all three and
    records how many of each it saw; ``summary`` reads ``joined``."""
    for name in ("lookup_a", "lookup_b", "facts"):
        py(root, name, kw="push=True", body="raise RuntimeError('pushed')")
    py(
        root,
        "joined",
        params='lookup_a: "duckdb.DuckDBPyRelation", lookup_b: "duckdb.DuckDBPyRelation", facts: "duckdb.DuckDBPyRelation"',
        body='import duckdb\n    return duckdb.sql(f"select {len(lookup_a)} as a, {len(lookup_b)} as b, {len(facts)} as f")',
    )
    py(root, "summary", params='joined: "duckdb.DuckDBPyRelation"', body="return joined")


def frame(n):
    return pd.DataFrame({"x": list(range(n))})


def test_pushes_held_from_the_cascade_then_cascaded_once(tmp_path):
    star(tmp_path)
    ws = Workspace(tmp_path)
    for name, n in (("lookup_a", 1), ("lookup_b", 1), ("facts", 1)):
        push(ws, name, frame(n), tmp=tmp_path)
    assert ws.store.last_success("joined")["rows"] == 1
    built = len(ws.store.runs_for("joined"))

    # New data for all three, held: nothing downstream runs in between.
    for name, n in (("lookup_a", 2), ("lookup_b", 3), ("facts", 4)):
        res = push(ws, name, frame(n), tmp=tmp_path, cascade=False)
        assert res["status"] == "success" and res["cascade"] == []
        assert "not cascaded" in ws.store.run(res["id"])["log"]
    assert len(ws.store.runs_for("joined")) == built
    assert ws.status()["joined"]["state"] == "stale"

    async def cascade():
        ws.bus.bind(asyncio.get_running_loop())
        targets, task, _, _ = ws.cascade_from(["lookup_a", "lookup_b", "facts"])
        return targets, await task

    targets, finals = asyncio.run(cascade())
    assert targets == ["joined", "summary"]
    assert {n: r["status"] for n, r in finals.items()} == {"joined": "success", "summary": "success"}
    assert len(ws.store.runs_for("joined")) == built + 1  # one rebuild, from every new input
    out = ws.preview("joined", limit=1)
    cols = [c["name"] for c in out["columns"]]
    assert dict(zip(cols, out["rows"][0], strict=True)) == {"a": 2, "b": 3, "f": 4}
    # A push that cascades says what it started.
    assert push(ws, "facts", frame(5), tmp=tmp_path)["cascade"] == ["joined", "summary"]


def test_the_api_holds_a_push_and_cascades_from_several(tmp_path):
    star(tmp_path)
    with TestClient(create_app(tmp_path)) as client:
        for name in ("lookup_a", "lookup_b", "facts"):
            r = client.post(f"/api/nodes/{name}/push", content=parquet(frame(2)), headers=PARQUET,
                            params={"cascade": "false"})
            assert r.status_code == 200, r.text
            assert r.json()["cascade"] == [] and "cascade" not in r.json()["run"]
        r = client.post("/api/cascade", json={"nodes": ["lookup_a", "lookup_b", "facts"], "wait": 60})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] and body["cascade"] == ["joined", "summary"] and body["running"] is False
        assert body["runs"] == {"joined": "success", "summary": "success"} and body["up_to_date"] == []
        # Again, with nothing new: the answer says nothing started and why (#383).
        r = client.post("/api/cascade", json={"nodes": ["lookup_a", "lookup_a"], "wait": 10}).json()
        assert r["ok"] and r["nodes"] == ["lookup_a"] and r["cascade"] == []
        assert r["up_to_date"] == ["joined", "summary"]
        # Only what is stale runs: summary is taken in because joined is.
        client.post("/api/nodes/facts/push", content=parquet(frame(3)), headers=PARQUET, params={"cascade": "false"})
        r = client.post("/api/cascade", json={"nodes": ["lookup_a", "facts"], "wait": 60}).json()
        assert r["cascade"] == ["joined", "summary"] and r["up_to_date"] == []
        assert r["runs"] == {"joined": "success", "summary": "success"}

        assert client.post("/api/cascade", json={"nodes": []}).status_code == 400
        assert client.post("/api/cascade", json={"nodes": ["nope"]}).status_code == 404
        # Nothing downstream: nothing to run.
        r = client.post("/api/cascade", json={"nodes": ["summary"], "wait": 5}).json()
        assert r["ok"] and r["cascade"] == []


GATED_JOINED = """
import duckdb
import exuvia
import time
from pathlib import Path

@exuvia.node()
def joined(
    lookup_a: "duckdb.DuckDBPyRelation",
    lookup_b: "duckdb.DuckDBPyRelation",
    facts: "duckdb.DuckDBPyRelation",
):
    for _ in range(6000):  # until the test opens the gate
        if Path("gate").exists():
            break
        time.sleep(0.01)
    return duckdb.sql(f"select {len(lookup_a)} as a, {len(lookup_b)} as b, {len(facts)} as f")
"""


def gated_star(tmp_path):
    """``star``, built once from one row each, with ``joined`` then waiting
    for the gate file each time it runs."""
    star(tmp_path)
    write(tmp_path, "joined.py", GATED_JOINED)
    (tmp_path / "gate").touch()
    ws = Workspace(tmp_path)
    for name in ("lookup_a", "lookup_b", "facts"):
        push(ws, name, frame(1), tmp=tmp_path)
    (tmp_path / "gate").unlink()
    return ws


async def push_held(ws, tmp_path, name, n):
    path = tmp_path / f"{name}-{n}.parquet"
    path.write_bytes(parquet(frame(n)))
    assert (await ws.push(name, path, "parquet", cascade=False))["status"] == "success"


def gated(ws, tmp_path, go):
    """Run ``go``; however it ends, open the gate and let the runs finish,
    so a check that fails does not leave joined waiting."""

    async def main():
        ws.bus.bind(asyncio.get_running_loop())
        try:
            await go()
        finally:
            (tmp_path / "gate").touch()
            pending = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
            await asyncio.gather(*pending, return_exceptions=True)

    asyncio.run(main())


async def until_running(ws, name, runs):
    """Until ``name`` has ``runs`` runs and the newest has read its inputs."""
    for _ in range(3000):
        got = ws.store.runs_for(name)
        if len(got) == runs and got[0]["status"] == "running":
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"{name} did not start")


def test_a_cascade_leaves_what_a_run_in_flight_brings_up_to_date(tmp_path):
    """A second cascade with nothing new lists none of the first's nodes:
    joined is running on the inputs there are, and summary waits for it
    in the first (#424)."""
    ws = gated_star(tmp_path)
    built = {n: len(ws.store.runs_for(n)) for n in ("joined", "summary")}

    async def go():
        await push_held(ws, tmp_path, "lookup_a", 2)
        first, task, _, _ = ws.cascade_from(["lookup_a"])
        assert first == ["joined", "summary"]
        await until_running(ws, "joined", built["joined"] + 1)
        # Not up to date yet: left to the first cascade's runs, by id (#447).
        going = {n: ws.store.runs_for(n)[0]["id"] for n in ("joined", "summary")}
        assert ws.cascade_from(["lookup_a", "facts"]) == ([], None, [], going)
        (tmp_path / "gate").touch()
        await task

    gated(ws, tmp_path, go)
    for n in ("joined", "summary"):
        runs = ws.store.runs_for(n)
        assert len(runs) == built[n] + 1 and runs[0]["status"] == "success"
    assert ws.preview("summary", limit=1)["rows"][0] == [2, 1, 1]


def test_a_cascade_runs_again_what_started_before_its_input(tmp_path):
    """joined started before the new facts: it is run again. A run still
    queued, which has not read its inputs, takes in what comes before it
    starts, so a third cascade is left to it."""
    ws = gated_star(tmp_path)
    built = len(ws.store.runs_for("joined"))

    async def go():
        await push_held(ws, tmp_path, "lookup_a", 2)
        _, first, _, _ = ws.cascade_from(["lookup_a"])
        await until_running(ws, "joined", built + 1)
        await push_held(ws, tmp_path, "facts", 5)
        again, second, up_to_date, running = ws.cascade_from(["facts"])
        assert (again, up_to_date, running) == (["joined", "summary"], [], {})
        await asyncio.sleep(0.2)  # the second's joined waits for the first's
        assert ws.store.runs_for("joined")[0]["status"] == "queued"
        await push_held(ws, tmp_path, "lookup_b", 3)
        going = {n: ws.store.runs_for(n)[0]["id"] for n in ("joined", "summary")}  # the second cascade's
        assert ws.cascade_from(["lookup_b"]) == ([], None, [], going)
        (tmp_path / "gate").touch()
        await first
        await second

    gated(ws, tmp_path, go)
    assert [r["status"] for r in ws.store.runs_for("joined")[:2]] == ["success", "success"]
    assert ws.preview("joined", limit=1)["rows"][0] == [2, 3, 5]
    assert ws.preview("summary", limit=1)["rows"][0] == [2, 3, 5]


def test_pushing_and_cascading_need_edit_access():
    from exuvia.server import _needed_role

    class Req:
        def __init__(self, method, path):
            self.method = method
            self.url = type("U", (), {"path": path})()

    assert _needed_role(Req("POST", "/p/x/api/nodes/prices/push")) == "editor"
    assert _needed_role(Req("POST", "/p/x/api/cascade")) == "editor"


def test_push_many_from_python_and_the_command_line(served, tmp_path):
    url, root = served
    star(root)
    done = exuvia.push_many(url, {"lookup_a": frame(2), "lookup_b": frame(3), "facts": frame(4)}, token=TOKEN)
    assert set(done["runs"]) == {"lookup_a", "lookup_b", "facts"}
    assert all(r["status"] == "success" for r in done["runs"].values())
    assert done["cascade"] == ["joined", "summary"]
    held = exuvia.push(url, "facts", frame(6), token=TOKEN, cascade=False)
    assert held["cascade"] == []

    # A push that fails stops the batch before anything cascades.
    with pytest.raises(PushError, match=r"nope: .*no node named.*\(lookup_a already pushed, nothing cascaded\)"):
        exuvia.push_many(url, {"lookup_a": frame(1), "nope": frame(1)}, token=TOKEN)

    files = []
    for name, n in (("lookup_a", 5), ("facts", 7)):
        f = tmp_path / f"{name}.csv"
        f.write_text("x\n" + "\n".join(str(i) for i in range(n)) + "\n", encoding="utf-8")
        files += [name, str(f)]
    env = {**os.environ, "EXUVIA_API_TOKEN": TOKEN}
    out = subprocess.run([sys.executable, "-m", "exuvia.cli", "push", *files, "--url", url],
                         capture_output=True, text=True, env=env)
    assert out.returncode == 0, out.stderr
    assert out.stdout.splitlines()[-1] == "cascading to joined, summary"
    assert out.stdout.startswith("pushed lookup_a: 5 rows") and "pushed facts: 7 rows" in out.stdout
    # The same data again changes nothing, and says so (#383), once the
    # cascade above is over (a node still running is left to its run, #424).
    import httpx

    deadline = time.monotonic() + 60
    while any(r["status"] in ("queued", "running") for r in httpx.get(
        f"{url}/api/runs", headers={"Authorization": f"Bearer {TOKEN}"}
    ).raise_for_status().json()):
        assert time.monotonic() < deadline
        time.sleep(0.05)
    out = subprocess.run([sys.executable, "-m", "exuvia.cli", "push", *files, "--url", url],
                         capture_output=True, text=True, env=env)
    assert out.returncode == 0, out.stderr
    assert out.stdout.splitlines()[-1] == "already up to date: joined, summary"
    again = exuvia.push_many(url, {"lookup_a": files[1], "facts": files[3]}, token=TOKEN)
    assert again["cascade"] == [] and again["up_to_date"] == ["joined", "summary"]
    out = subprocess.run([sys.executable, "-m", "exuvia.cli", "push", *files[:2], "--url", url, "--no-cascade"],
                         capture_output=True, text=True, env=env)
    assert out.returncode == 0 and "nothing downstream was started" in out.stdout
    # A failed push in the batch says which were already pushed, as push_many does (#384).
    out = subprocess.run([sys.executable, "-m", "exuvia.cli", "push", *files[:2], "nope", files[1], "--url", url,
                          "--no-cascade"], capture_output=True, text=True, env=env)
    assert out.returncode != 0
    assert "nope: " in out.stderr and "(lookup_a already pushed, nothing cascaded)" in out.stderr, out.stderr
    out = subprocess.run([sys.executable, "-m", "exuvia.cli", "push", *files, "facts", "--url", url],
                         capture_output=True, text=True, env=env)
    assert out.returncode != 0 and "each node with its file" in out.stderr


# A node run in this process takes its stdout, and the command's lines with it while a cascade is going.
@pytest.mark.subprocess_runner
def test_pushing_the_same_file_again_says_nothing_was_started(served, tmp_path, monkeypatch, capsys):
    """One file alone cascades only when its data changed: unchanged, it starts nothing, not even what is
    stale, and `exuvia push` says so (#764). The answer names no nodes, unlike several files' (#383)."""
    from exuvia import cli, pushing

    url, root = served
    csv = tmp_path / "prices.csv"
    csv.write_text("x\n1\n", encoding="utf-8")
    monkeypatch.setenv("EXUVIA_API_TOKEN", TOKEN)

    def said(*more):
        monkeypatch.setattr(sys, "argv", ["exuvia", "push", "prices", str(csv), "--url", url, *more])
        cli.main()
        first, *rest = capsys.readouterr().out.splitlines()
        assert first.startswith("pushed prices: 1 rows")
        idle(url)
        return rest

    same = "unchanged: nothing downstream was started"
    assert said() == ["cascading to doubled"]
    assert said() == [same]
    again = exuvia.push(url, "prices", str(csv))
    assert again["receipt"]["changed"] is False
    assert (again["cascade"], again["up_to_date"], again["already_running"]) == ([], [], {})
    assert said("--no-cascade") == ["nothing downstream was started (--no-cascade)"]

    # Stale, then failed: a single unchanged push leaves both; a cascade asked for starts them.
    py(root, "doubled", params='prices: "duckdb.DuckDBPyRelation"', body="raise ValueError('broken')")
    before = len(runs_at(url))
    assert said() == [same]
    assert len(runs_at(url)) == before + 1  # the push
    for _ in ("stale", "failed"):
        assert pushing.push_many(url, {"prices": str(csv)})["cascade"] == ["doubled"]
        idle(url)
        assert next(r for r in runs_at(url) if r["node"] == "doubled")["status"] == "failed"
        assert said() == [same]
    # An atomic batch in which nothing changed cascades nothing either.
    done = pushing.push_many(url, {"prices": str(csv)}, atomic=True)
    assert (done["cascade"], done["up_to_date"], done["already_running"]) == ([], [], {})

    # A hub from before the receipt, or before `changed`, doesn't say whether it changed: nor does this.
    push_ = pushing.push
    for receipt in (None, {"run_id": "r"}):
        monkeypatch.setattr(pushing, "push", lambda *a, _r=receipt, **kw: {**push_(*a, **kw), "receipt": _r})
        assert said() == []


def runs_at(url):
    import httpx

    return httpx.get(f"{url}/api/runs", headers={"Authorization": f"Bearer {TOKEN}"}).raise_for_status().json()


def idle(url):
    """Until no run is queued or running at ``url``."""
    deadline = time.monotonic() + 60
    while going := [r for r in runs_at(url) if r["status"] in ("queued", "running")]:
        assert time.monotonic() < deadline, going
        time.sleep(0.05)


def test_a_push_tells_up_to_date_from_left_to_a_run_already_going(served, tmp_path):
    """What a cascade leaves alone is either up to date or brought up to
    date by a run already going, named with that run's id (#447): in the
    answer, from Python and on the command line."""
    url, root = served
    star(root)
    write(root, "joined.py", GATED_JOINED)
    py(root, "side", params='lookup_b: "duckdb.DuckDBPyRelation"', body="return lookup_b")
    files = {}
    for name, n in (("lookup_a", 1), ("lookup_b", 1), ("facts", 1), ("lookup_a", 2)):
        files[name, n] = tmp_path / f"{name}-{n}.csv"
        files[name, n].write_text("x\n" + "".join(f"{i}\n" for i in range(n)), encoding="utf-8")
    (root / "gate").touch()
    exuvia.push_many(url, {n: str(files[n, 1]) for n in ("lookup_a", "lookup_b", "facts")}, token=TOKEN)
    idle(url)
    (root / "gate").unlink()
    going: dict[str, str] = {}
    try:
        pushed = exuvia.push(url, "lookup_a", str(files["lookup_a", 2]), token=TOKEN)
        assert pushed["cascade"] == ["joined", "summary"]
        assert pushed["up_to_date"] == [] and pushed["already_running"] == {}
        deadline = time.monotonic() + 60
        while not any(r["node"] == "joined" and r["status"] == "running" for r in runs_at(url)):
            assert time.monotonic() < deadline
            time.sleep(0.05)
        going = {r["node"]: r["id"] for r in runs_at(url) if r["status"] in ("queued", "running")}
        assert set(going) == {"joined", "summary"}

        # The same data again: side is up to date; joined and summary are
        # left to the runs going, which read these inputs.
        same = {"lookup_a": str(files["lookup_a", 2]), "lookup_b": str(files["lookup_b", 1])}
        done = exuvia.push_many(url, same, token=TOKEN)
        assert done["cascade"] == [] and done["up_to_date"] == ["side"]
        assert done["already_running"] == going
        env = {**os.environ, "EXUVIA_API_TOKEN": TOKEN}
        args = [a for pair in same.items() for a in pair]
        out = subprocess.run([sys.executable, "-m", "exuvia.cli", "push", *args, "--url", url],
                             capture_output=True, text=True, env=env)
        assert out.returncode == 0, out.stderr
        assert out.stdout.splitlines()[-2:] == [
            "already up to date: side",
            f"already running: joined (run {going['joined']}), summary (run {going['summary']})",
        ]
    finally:
        (root / "gate").touch()
        idle(url)
    assert [r["status"] for r in runs_at(url) if r["id"] in going.values()] == ["success", "success"]
