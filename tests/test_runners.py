"""Runners: runs_on nodes run on a person's own machine (a desktop with a
licensed data terminal, say), which takes them from the hub over HTTPS, runs
only code its owner approved there, and sends the output back."""

import errno
import hashlib
import json
import os
import shutil
import socket
import tempfile
import threading
import time
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from exuvia.desktop import Approvals, DesktopRunner, approve_pending, diff, hub_url
from exuvia.executor import ExecRequest
from exuvia.project import Project
from exuvia.runners import Broker, RunnerError, files_hash, used_env
from exuvia.server import create_app, create_hub_app
from exuvia.workspace import Workspace

from test_engine import run, write

TOKEN = "runner-test-token"
FEED = '''import os

import pandas as pd

import exuvia
from lib.fx import RATE


@exuvia.node(runs_on="desk")
def feed():
    exuvia.state()["runs"] = exuvia.state().get("runs", 0) + 1
    return pd.DataFrame({{"px": [1.0, 2.0], "rate": [RATE, RATE], "key": [os.environ["FEED_KEY"]] * 2,
                         "other": [os.environ.get("OTH" + "ER")] * 2, "v": [{v}] * 2}})
'''
DOUBLED = '''import exuvia


@exuvia.node()
def doubled(feed):
    return feed.assign(px=feed.px * 2)
'''


def project(root: Path, v: int = 1) -> None:
    write(root, "feed.py", FEED.format(v=v))
    write(root, "doubled.py", DOUBLED)
    (root / "lib").mkdir(exist_ok=True)
    (root / "lib" / "fx.py").write_text("RATE = 1.5\n", encoding="utf-8")


# -- the node header ------------------------------------------------------------
def test_runs_on_parses_and_takes_no_upstreams(tmp_path):
    project(tmp_path)
    write(tmp_path, "sq.sql", "-- from the desk\n-- runs_on: desk\nselect 1 as x\n")
    write(tmp_path, "bad.py", "import exuvia\n\n\n@exuvia.node(runs_on='desk')\ndef bad(doubled):\n    return doubled\n")
    write(tmp_path, "pushed.py", "import exuvia\n\n\n@exuvia.node(runs_on='desk', push=True)\ndef pushed():\n    pass\n")
    write(tmp_path, "lively.py", "import exuvia\n\n\n@exuvia.node(runs_on='desk', live=True)\ndef lively():\n    pass\n")
    write(tmp_path, "label.py", "import exuvia\n\n\n@exuvia.node(runs_on='a b')\ndef label():\n    pass\n")
    g = Project(tmp_path).load()
    assert g.nodes["feed"].runs_on == "desk" and g.nodes["feed"].parse_error is None
    assert g.nodes["feed"].helpers == ["lib/fx.py"]
    assert g.nodes["sq"].runs_on == "desk" and g.nodes["sq"].description == "from the desk"
    assert "takes no upstream nodes" in g.nodes["bad"].parse_error
    assert "push node can't have `runs_on`" in g.nodes["pushed"].parse_error
    assert "can't be live" in g.nodes["lively"].parse_error
    assert "names the label" in g.nodes["label"].parse_error
    assert g.nodes["doubled"].runs_on is None


def test_a_project_nothing_serves_cannot_hand_it_to_a_runner(tmp_path):
    project(tmp_path)
    ws = Workspace(tmp_path)
    done = run(ws, ["feed"])["feed"]
    assert done["status"] == "failed" and "only a served project" in done["error"]


# -- the broker -------------------------------------------------------------------
def test_only_the_variables_the_code_names_go_to_the_runner():
    files = {"nodes/a.py": "os.environ['API_KEY']\nAPI_KEY_2 = 1\n"}
    assert used_env({"API_KEY": "1", "API": "2", "KEY": "3", "API_KEY_2": "4", "XAPI_KEY": "5"}, files) == {
        "API_KEY": "1", "API_KEY_2": "4",
    }
    assert files_hash(files) == files_hash(dict(files)) != files_hash({"nodes/a.py": "x"})


def test_the_broker_keeps_only_output_that_matches_its_hash(tmp_path):
    broker = Broker()
    logs: list[str] = []
    req = ExecRequest(run_id="r1", node="n", kind="python", path="nodes/n.py", root=tmp_path, out_dir=tmp_path / "out")
    got: dict = {}
    t = threading.Thread(target=lambda: got.update(res=broker.execute("p", "desk", req, {"nodes/n.py": "x"}, logs.append)))
    t.start()
    me = broker.heard("ada", "u1", "laptop", ["desk"])
    deadline = time.monotonic() + 5
    job = None
    while job is None and time.monotonic() < deadline:
        job = broker.try_claim(me, lambda p: p == "p")
    assert job and job["id"] == "r1" and job["files"] == {"nodes/n.py": "x"}
    other = broker.heard("bob", "u2", "laptop", ["desk"])
    with pytest.raises(RunnerError) as e:
        broker.log("r1", job["token"], other.key, "hi")
    assert e.value.status == 403
    data = b"some bytes"
    src = tmp_path / "upload"
    src.write_bytes(data)
    with pytest.raises(RunnerError) as e:
        broker.output("r1", job["token"], me.key, "json", "0" * 16, src)
    assert e.value.status == 422
    with pytest.raises(RunnerError, match="send the output"):
        broker.finish("r1", job["token"], me.key, {"ok": True, "kind": "json", "artifact_id": "0" * 16})
    import hashlib

    aid = hashlib.sha256(data).hexdigest()[:16]
    broker.output("r1", job["token"], me.key, "json", aid, src)
    broker.finish("r1", job["token"], me.key, {"ok": True, "kind": "json", "artifact_id": aid, "rows": None})
    t.join(5)
    assert got["res"].ok and Path(got["res"].artifact_path).read_bytes() == data
    assert "waiting for a runner labelled desk" in "".join(logs) and "taken by the runner laptop" in "".join(logs)
    with pytest.raises(RunnerError) as e:  # the run is over: no longer the runner's
        broker.log("r1", job["token"], me.key, "")
    assert e.value.status == 410


def test_a_run_nobody_takes_fails_after_the_wait(tmp_path, monkeypatch):
    monkeypatch.setenv("EXUVIA_RUNNER_WAIT", "1")
    req = ExecRequest(run_id="r1", node="n", kind="python", path="nodes/n.py", root=tmp_path, out_dir=tmp_path)
    res = Broker().execute("", "desk", req, {}, lambda _: None)
    assert not res.ok and "no runner labelled desk took the run" in res.error


# -- end to end: `exuvia serve` and a runner --------------------------------------
@pytest.fixture
def served(tmp_path, monkeypatch):
    import uvicorn

    monkeypatch.setenv("EXUVIA_API_TOKEN", TOKEN)
    root = tmp_path / "p"
    project(root)
    app = create_app(root)
    ws = app.state.ws
    ws.set_env_var("FEED_KEY", "k-123", True)
    ws.set_env_var("OTHER", "not for the runner", False)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    monkeypatch.delenv("EXUVIA_API_TOKEN")
    yield f"http://127.0.0.1:{port}", ws
    server.should_exit = True
    thread.join(timeout=10)


def _api(url):
    import httpx

    return httpx.Client(base_url=url, headers={"Authorization": f"Bearer {TOKEN}"}, timeout=30)


def _latest(ws, node, done=True, timeout=60.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        last = ws.store.last_run(node)
        if last and (not done or last["status"] in ("success", "failed")):
            return ws.store.run(last["id"])
        time.sleep(0.1)
    raise AssertionError(f"no finished run of {node}")


def test_a_runner_runs_approved_code_and_sends_the_output_back(served, tmp_path):
    url, ws = served
    api = _api(url)
    lines: list[str] = []
    runner = DesktopRunner(url + "/p/ignored", ["desk"], name="laptop", folder=tmp_path / "home", token=TOKEN,
                           interactive=False, log=lines.append)
    try:
        assert runner.run_once(wait=0) is None  # nothing waits yet
        assert api.get("/api/runners").json()["runners"][0] | {"last_seen": 0} == {
            "name": "laptop", "owner": "operator", "labels": ["desk"], "last_seen": 0, "online": True, "busy": None,
            "version": runner.version,
        }

        # New code: not run, kept for its owner to approve.
        assert api.post("/api/nodes/feed/run", json={}).json()["ok"]
        res = runner.run_once(wait=10)
        assert not res["ok"] and "exuvia runner approve" in res["error"]
        first = _latest(ws, "feed")
        assert first["status"] == "failed" and "exuvia runner approve" in first["error"]
        assert "taken by the runner laptop (operator)" in first["log"]
        approvals = Approvals(tmp_path / "home")
        [(_, item)] = approvals.pending()
        assert sorted(item["files"]) == ["lib/fx.py", "nodes/feed.py"]
        shown: list[str] = []
        assert approve_pending(approvals, shown.append, lambda _: True) == 1
        assert "+def feed():" in "".join(shown) and approvals.pending() == []

        # Approved: it runs here, the output goes back and cascades downstream.
        assert api.post("/api/nodes/feed/run", json={}).json()["ok"]
        res = runner.run_once(wait=10)
        assert res["ok"], res
        run_ = _latest(ws, "feed")
        assert run_["status"] == "success" and run_["trigger"] != "push"
        df = pd.read_parquet(ws.project.root / run_["artifact_path"])
        assert df.px.tolist() == [1.0, 2.0] and df.rate.tolist() == [1.5, 1.5]
        assert df.key.tolist() == ["k-123"] * 2  # a variable the code names
        assert df.other.isna().all()  # one it doesn't: not sent
        assert "k-123" not in run_["log"]
        assert _latest(ws, "doubled")["status"] == "success"
        assert any("run " in line and "done" in line for line in lines)
        # What it keeps between runs comes back with its result (the refused run kept nothing).
        assert ws.store.node_state("feed")["data"] == {"runs": 1}

        # Changed code asks again: a no in a terminal fails the run, a yes runs it.
        project(ws.project.root, v=2)
        ws.reload()
        runner.interactive = True
        runner.confirm = lambda _: False
        assert api.post("/api/nodes/feed/run", json={}).json()["ok"]
        assert "not approved" in runner.run_once(wait=10)["error"]
        shown_diff = "".join(lines)
        assert '-                         "other": [os.environ.get("OTH" + "ER")] * 2, "v": [1] * 2})' in shown_diff
        assert '+                         "other": [os.environ.get("OTH" + "ER")] * 2, "v": [2] * 2})' in shown_diff
        runner.confirm = lambda _: True
        assert api.post("/api/nodes/feed/run", json={}).json()["ok"]
        assert runner.run_once(wait=10)["ok"]
        assert pd.read_parquet(ws.project.root / _latest(ws, "feed")["artifact_path"]).v.tolist() == [2, 2]

        # A run cancelled on the hub while it waits for a runner ends at once.
        assert api.post("/api/nodes/feed/run", json={}).json()["ok"]
        waiting = _latest(ws, "feed", done=False)
        deadline = time.monotonic() + 10
        while not api.get("/api/runners").json()["runs"] and time.monotonic() < deadline:
            time.sleep(0.05)
        assert api.get("/api/runners").json()["runs"][0]["node"] == "feed"
        assert api.post(f"/api/runs/{waiting['id']}/cancel").json()["ok"]
        assert _latest(ws, "feed")["error"] == "cancelled"
        assert runner.run_once(wait=0) is None
    finally:
        runner.close()


def test_the_diff_shows_what_changed():
    assert diff(None, {"a.py": "x = 1\n"}) == "--- /dev/null\n+++ b/a.py\n@@ -0,0 +1 @@\n+x = 1\n"
    assert "-x = 1\n+x = 2\n" in diff({"a.py": "x = 1\n"}, {"a.py": "x = 2\n"})
    assert diff({"a.py": "x"}, {"a.py": "x"}) == ""
    assert hub_url("https://hub.example.com/p/sales/") == "https://hub.example.com"
    assert hub_url("https://h.example.com/exuvia/p/sales") == "https://h.example.com/exuvia"


# -- a hub: a runner takes runs only from projects its owner can edit -------------
def test_on_a_hub_a_runner_takes_only_its_owners_projects(tmp_path, monkeypatch):
    from exuvia.db import close_shared

    for name in ("EXUVIA_API_TOKEN", "EXUVIA_DB", "EXUVIA_DB_SCOPE", "EXUVIA_DEFAULT_ACCESS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    close_shared()
    alice, bob = {"X-Forwarded-User": "alice"}, {"X-Forwarded-User": "bob"}
    try:
        with TestClient(create_hub_app(tmp_path / "hub")) as c:
            c.get("/api/me", headers=bob)
            assert c.post("/api/projects", json={"id": "desk"}, headers=alice).status_code == 200
            src = FEED.format(v=1).replace("from lib.fx import RATE\n", "RATE = 1.5\n")
            assert c.put("/p/desk/api/nodes/feed", json={"source": src}, headers=alice).status_code == 200
            assert c.post("/p/desk/api/nodes/feed/run", json={}, headers=alice).json()["ok"]
            claim = {"labels": ["desk"], "name": "box", "wait": 2}
            assert c.post("/api/runners/claim", json=claim, headers=bob).json()["job"] is None
            job = c.post("/api/runners/claim", json=claim, headers=alice).json()["job"]
            assert job["project"] == "desk" and job["node"] == "feed" and job["env"] == {}
            box = {"X-Exuvia-Runner": "box"}
            log = {"token": job["token"], "text": "hello from the desk\n"}
            assert c.post(f"/api/runners/jobs/{job['id']}/log", json=log, headers=bob | box).status_code == 403
            assert c.post(f"/api/runners/jobs/{job['id']}/log", json=log, headers=alice | box).status_code == 200
            done = {"token": job["token"], "result": {"ok": False, "error": "terminal is logged out"}}
            assert c.post(f"/api/runners/jobs/{job['id']}/result", json=done, headers=alice | box).status_code == 200
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                r = c.get(f"/p/desk/api/runs/{job['id']}", headers=alice).json()
                if r["status"] == "failed":
                    break
                time.sleep(0.05)
            assert r["error"] == "terminal is logged out" and "hello from the desk" in r["log"]
            # Each sees their own runners.
            assert [x["name"] for x in c.get("/api/runners", headers=alice).json()["runners"]] == ["box"]
            assert [x["name"] for x in c.get("/api/runners", headers=bob).json()["runners"]] == ["box"]
            assert c.get("/api/runners", headers=bob).json()["runs"] == []
    finally:
        close_shared()


def _separate_mount_dir(anchor: Path) -> tuple[Path, bool]:
    """Return a writable directory on a different filesystem from ``anchor``
    when one exists (such as ``/dev/shm`` on Linux), and whether ``st_dev``
    genuinely differs."""
    anchor_dev = os.stat(anchor).st_dev
    for base in (Path("/dev/shm"), Path("/tmp")):
        if base.is_dir() and os.access(base, os.W_OK):
            try:
                if os.stat(base).st_dev != anchor_dev:
                    return Path(tempfile.mkdtemp(prefix="exuvia-xdev-", dir=base)), True
            except OSError:
                continue
    fallback = anchor / "_separate_tmp"
    fallback.mkdir()
    return fallback, False


def test_runner_output_upload_across_filesystems_and_cleanup(tmp_path, monkeypatch):
    import exuvia.routes_runners as routes_runners

    root = tmp_path / "proj"
    write(
        root,
        "sample.py",
        'import exuvia\n\n\n@exuvia.node(runs_on="demo")\ndef sample():\n    return {"count": 1}\n',
    )
    other_tmp, real_xdev = _separate_mount_dir(tmp_path)
    try:
        if real_xdev:
            assert os.stat(other_tmp).st_dev != os.stat(root).st_dev
        else:
            real_replace = os.replace

            def guarded_replace(src, dst):
                if Path(src).resolve().is_relative_to(other_tmp.resolve()):
                    raise OSError(errno.EXDEV, "Invalid cross-device link")
                return real_replace(src, dst)

            monkeypatch.setattr(os, "replace", guarded_replace)

        monkeypatch.setenv("TMPDIR", str(other_tmp))
        monkeypatch.setattr(tempfile, "tempdir", None)
        assert Path(tempfile.gettempdir()).resolve() == other_tmp.resolve()

        out_dir = root / ".exuvia" / "artifacts" / "sample"
        payload = json.dumps({"count": 1}).encode("utf-8")
        aid = hashlib.sha256(payload).hexdigest()[:16]
        box = {"X-Exuvia-Runner": "desk-box"}

        with TestClient(create_app(root)) as c:
            assert c.post("/api/nodes/sample/run", json={}).json()["ok"]
            job = c.post("/api/runners/claim", json={"labels": ["demo"], "name": "desk-box", "wait": 2}).json()["job"]
            assert job is not None and job["node"] == "sample"
            jid, tok = job["id"], job["token"]

            # Wrong claim token or invalid kind fails before staging any file.
            r_bad_tok = c.put(
                f"/api/runners/jobs/{jid}/output",
                params={"token": "wrong", "kind": "json", "artifact_id": aid},
                content=payload,
                headers=box,
            )
            assert r_bad_tok.status_code == 403
            r_bad_kind = c.put(
                f"/api/runners/jobs/{jid}/output",
                params={"token": tok, "kind": "bogus", "artifact_id": aid},
                content=payload,
                headers=box,
            )
            assert r_bad_kind.status_code == 400
            assert not out_dir.exists() or list(out_dir.iterdir()) == []
            assert list(other_tmp.iterdir()) == []

            # Invalid hash returns 422 and leaves neither a published output nor any temp file.
            r_bad_hash = c.put(
                f"/api/runners/jobs/{jid}/output",
                params={"token": tok, "kind": "json", "artifact_id": "0" * 16},
                content=payload,
                headers=box,
            )
            assert r_bad_hash.status_code == 422
            assert list(out_dir.iterdir()) == []
            assert list(other_tmp.iterdir()) == []

            # Oversized body returns 413 and cleans up its staged temp file.
            with monkeypatch.context() as mp:
                mp.setattr(routes_runners, "max_bytes", lambda: 4)
                r_big = c.put(
                    f"/api/runners/jobs/{jid}/output",
                    params={"token": tok, "kind": "json", "artifact_id": aid},
                    content=payload,
                    headers=box,
                )
            assert r_big.status_code == 413
            assert list(out_dir.iterdir()) == []
            assert list(other_tmp.iterdir()) == []

            # Valid upload succeeds across filesystems and leaves only the published output.
            r_ok = c.put(
                f"/api/runners/jobs/{jid}/output",
                params={"token": tok, "kind": "json", "artifact_id": aid},
                content=payload,
                headers=box,
            )
            assert r_ok.status_code == 200, r_ok.text
            assert r_ok.json() == {"ok": True, "bytes": len(payload)}
            assert list(other_tmp.iterdir()) == []
            assert [p.name for p in out_dir.iterdir()] == [f"{aid}.json"]

            done = {"token": tok, "result": {"ok": True, "kind": "json", "artifact_id": aid}}
            assert c.post(f"/api/runners/jobs/{jid}/result", json=done, headers=box).status_code == 200

            deadline = time.monotonic() + 10
            run_row = None
            while time.monotonic() < deadline:
                run_row = c.get(f"/api/runs/{jid}").json()
                if run_row["status"] in ("success", "failed"):
                    break
                time.sleep(0.05)
            assert run_row is not None and run_row["status"] == "success", run_row
            saved = json.loads((root / run_row["artifact_path"]).read_text(encoding="utf-8"))
            assert saved == {"count": 1}
    finally:
        shutil.rmtree(other_tmp, ignore_errors=True)


def test_broker_output_handles_cross_device_source(tmp_path, monkeypatch):
    broker = Broker()
    out_dir = tmp_path / "out"
    req = ExecRequest(run_id="r-xdev", node="sample", kind="python", path="nodes/sample.py", root=tmp_path, out_dir=out_dir)
    got: dict = {}
    t = threading.Thread(target=lambda: got.update(res=broker.execute("p", "demo", req, {"nodes/sample.py": "x"}, lambda _: None)))
    t.start()
    me = broker.heard("ada", "u1", "laptop", ["demo"])
    deadline = time.monotonic() + 5
    job = None
    while job is None and time.monotonic() < deadline:
        job = broker.try_claim(me, lambda p: p == "p")
    assert job is not None

    other_tmp, real_xdev = _separate_mount_dir(tmp_path)
    try:
        src = other_tmp / "staged.part"
        data = b'{"count": 1}'
        src.write_bytes(data)
        aid = hashlib.sha256(data).hexdigest()[:16]
        if not real_xdev:
            real_replace = os.replace

            def xdev_replace(a, b):
                if Path(a).resolve().parent != Path(b).resolve().parent:
                    raise OSError(errno.EXDEV, "Invalid cross-device link")
                return real_replace(a, b)

            monkeypatch.setattr(os, "replace", xdev_replace)

        broker.output(job["id"], job["token"], me.key, "json", aid, src)
        assert not src.exists()
        assert [p.name for p in out_dir.iterdir()] == [f"{aid}.json"]
        broker.finish(job["id"], job["token"], me.key, {"ok": True, "kind": "json", "artifact_id": aid})
        t.join(5)
        assert got["res"].ok
        assert json.loads(Path(got["res"].artifact_path).read_text(encoding="utf-8")) == {"count": 1}
    finally:
        shutil.rmtree(other_tmp, ignore_errors=True)


def test_desktop_runner_multi_output_manifest_bundle(served, tmp_path):
    """A runs_on node returning multiple outputs packs a manifest bundle on
    DesktopRunner and unpacks + verifies it on the hub."""
    url, ws = served
    api = _api(url)
    write(
        ws.project.root,
        "bundle.py",
        'import pandas as pd, exuvia\n'
        '@exuvia.node(runs_on="desk")\n'
        'def bundle():\n'
        '    return {"nums": pd.DataFrame({"x": [10, 20]}), "meta": {"ok": True}}\n',
    )
    ws.reload()
    runner = DesktopRunner(
        url, ["desk"], name="desk-multi", folder=tmp_path / "runner", token=TOKEN,
        interactive=True, confirm=lambda _: True, log=lambda _: None,
    )
    try:
        assert api.post("/api/nodes/bundle/run", json={}).json()["ok"]
        res = runner.run_once(wait=15)
        assert res is not None and res["ok"], res
        run_row = _latest(ws, "bundle")
        assert run_row["status"] == "success" and run_row["kind"] == "multi"
        assert run_row["artifact_path"].endswith(".manifest.json")
        assert api.get("/api/nodes/bundle/data", params={"part": "nums"}).json()["rows"] == [[10], [20]]
        assert api.get("/api/nodes/bundle/data", params={"part": "meta"}).json()["value"] == {"ok": True}
    finally:
        runner.close()

