"""Projects that must run in a worker pool of their own (isolation.py), on a
real hub with two real `exuvia executor` processes, one per pool."""

import io
import json
import os
import socket
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from exuvia import executor, isolation
from exuvia.executor import ExecRequest, ExecResult, RemoteExecutor
from exuvia.server import create_hub_app

ADMIN = "/api/admin/isolation"
HUB_SECRET = "hub-secret-marker"


class Worker:
    """An executor of the pool ``name``, with a disk of its own."""

    def __init__(self, base: Path, name: str, *, exclude: set[int] | frozenset[int] = frozenset()):
        self.name, self.dir, self.token = name, base / name, f"token-of-{name}"
        # Keep the reservation socket bound until start() spawns uvicorn so no
        # second Worker created before start() can be handed the same port (#961).
        self._sock: socket.socket | None = None
        rejected: list[socket.socket] = []
        try:
            while True:
                s = socket.socket()
                try:
                    s.bind(("127.0.0.1", 0))
                    port = s.getsockname()[1]
                except BaseException:
                    s.close()
                    raise
                if port in exclude:
                    rejected.append(s)
                    continue
                self._sock = s
                self.port = port
                break
        finally:
            for s in rejected:
                s.close()
        self.url = f"http://127.0.0.1:{self.port}"
        self.proc: subprocess.Popen | None = None
        # As the worker's own machine has it: nothing the test then gives the hub.
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("EXUVIA_")}

    def start(self, pool: str | None = None):
        for d in ("tmp", "home"):
            (self.dir / d).mkdir(parents=True, exist_ok=True)
        env = {**self.env, "EXUVIA_EXECUTOR_TOKEN": self.token, "EXUVIA_EXECUTOR_POOL": pool or self.name,
                "EXUVIA_EXECUTOR_DIR": str(self.dir / "work"), "EXUVIA_MAX_PARALLEL": "2",
                "TMPDIR": str(self.dir / "tmp"), "HOME": str(self.dir / "home"),
                "PYTHONPATH": str(Path(__file__).parents[1])}
        if self._sock is not None:
            self._sock.close()
            self._sock = None
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "--factory", "exuvia.executor_service:create_executor_app",
             "--host", "127.0.0.1", "--port", str(self.port), "--log-level", "warning"], env=env, cwd=self.dir)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            try:
                return httpx.get(f"{self.url}/healthz").raise_for_status()
            except httpx.HTTPError:
                time.sleep(0.05)
        raise AssertionError("the worker did not start")

    def stop(self):
        if self._sock is not None:
            self._sock.close()
            self._sock = None
        if self.proc is not None:
            self.proc.kill()
            self.proc.wait()
            self.proc = None

    def holds(self, marker: str) -> list[str]:
        """The files on this worker's disk with ``marker`` in them (bundles are zips)."""
        found = []
        for p in self.dir.rglob("*"):
            if not p.is_file() or p.is_symlink():
                continue
            blobs = [p.read_bytes()]
            if zipfile.is_zipfile(p):
                with zipfile.ZipFile(p) as z:
                    blobs += [z.read(n) for n in z.namelist()]
            if any(marker.encode() in b for b in blobs):
                found.append(str(p))
        return found


@pytest.fixture
def workers(tmp_path):
    found: dict[str, Worker] = {}
    try:
        for name in ("red", "blue"):
            w = Worker(tmp_path / "workers", name, exclude={other.port for other in found.values()})
            w.start()
            found[name] = w
        yield found
    finally:
        for w in found.values():
            w.stop()


@pytest.fixture
def client(tmp_path, workers, monkeypatch):
    monkeypatch.setenv(isolation.POOLS_ENV, json.dumps({n: {"url": w.url, "token": w.token} for n, w in workers.items()}))
    monkeypatch.setenv("HUB_ONLY", HUB_SECRET)
    monkeypatch.setenv("EXUVIA_SCHEDULER", "external")
    with TestClient(create_hub_app(tmp_path / "hub")) as c:
        for project, pool in (("a", "red"), ("b", "blue")):
            assert c.post("/api/projects", json={"id": project}).status_code == 200
            assert c.put(f"{ADMIN}/{project}", json={"pool": pool}).status_code == 200
        yield c


def save(c, project, name, source, kind="python"):
    r = c.put(f"/p/{project}/api/nodes/{name}", json={"kind": kind, "source": source})
    assert r.status_code == 200, r.text


def run(c, project, name="look", wait=90):
    return c.post(f"/p/{project}/api/nodes/{name}/run", json={"force": True, "wait": wait}).json()


def runs(c, project):
    return c.get(f"/p/{project}/api/runs").json()


def until(true, seconds=60):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if got := true():
            return got
        time.sleep(0.05)
    raise AssertionError("it never came")


# Reports what a node can see of its worker, and leaves its own marker there.
LOOK = '''
import os, pathlib, tempfile, time
import exuvia

@exuvia.node(timeout=80)
def look():
    mine = os.environ["MARKER"]
    (pathlib.Path(tempfile.gettempdir()) / f"left-{{mine}}").write_text(mine)
    time.sleep({sleep})
    tmp = sorted(p.name for p in pathlib.Path(tempfile.gettempdir()).glob("left-*"))
    return {{"mine": mine, "tmp": tmp, "env": " ".join(os.environ.values())}}
'''


def marked(c, project, sleep=0.0):
    marker = f"marker-of-{project}"
    assert c.put(f"/p/{project}/api/env/MARKER", json={"value": marker, "secret": True}).status_code == 200
    save(c, project, "look", LOOK.format(sleep=sleep))
    return marker


def look(c, project):
    return c.get(f"/p/{project}/api/nodes/look/data").json()


def test_two_projects_stay_apart_through_cancel_and_failure(client, workers):
    marks = {p: marked(client, p, sleep=1.0) for p in "ab"}

    def apart():
        for project, other in ("ab", "ba"):
            seen = json.dumps(look(client, project))
            assert marks[project] in seen and marks[other] not in seen and HUB_SECRET not in seen
            pool = {"a": "red", "b": "blue"}[other]
            assert not workers[pool].holds(marks[project])

    # At the same time, then one after the other on the same workers.
    started = [client.post(f"/p/{p}/api/nodes/look/run", json={"force": True}) for p in "ab"]
    assert all(r.status_code == 200 for r in started)
    until(lambda: all((found := runs(client, p)) and found[0]["status"] == "success" for p in "ab"))
    apart()
    for p in "abab":
        assert run(client, p)["ok"]
    apart()
    assert {r["boundary"] for r in runs(client, "a")} == {"pool:red"}
    assert {r["boundary"] for r in runs(client, "b")} == {"pool:blue"}

    # A cancelled run, and a worker that dies under one.
    marked(client, "a", sleep=60)
    client.post("/p/a/api/nodes/look/run", json={"force": True})
    running = until(lambda: next((r for r in runs(client, "a") if r["status"] == "running"), None))
    until(lambda: "isolated worker pool red" in (client.get(f"/p/a/api/runs/{running['id']}").json()["log"] or ""))
    client.post(f"/p/a/api/runs/{running['id']}/cancel")
    assert until(lambda: client.get(f"/p/a/api/runs/{running['id']}").json()["error"]) == "cancelled"
    client.post("/p/a/api/nodes/look/run", json={"force": True})
    running = until(lambda: next((r for r in runs(client, "a") if r["status"] == "running"), None))
    time.sleep(1)
    workers["red"].stop()
    until(lambda: client.get(f"/p/a/api/runs/{running['id']}").json()["status"] == "failed")
    refused = run(client, "a")
    assert not refused["ok"] and "isolated worker pool red can't take this run" in json.dumps(refused)
    assert "Nothing was run elsewhere" in json.dumps(refused)
    assert run(client, "b")["ok"]  # the other project never notices

    marked(client, "a")
    workers["red"].start()
    assert run(client, "a")["ok"]
    apart()


def test_every_way_to_start_a_run_goes_to_the_pool(client, workers, tmp_path):
    (tmp_path / "hub" / "a" / "exuvia.json").write_text(json.dumps({"params": {"day": {"type": "string", "default": "x"}}}))
    save(client, "a", "base", 'import exuvia\n\n@exuvia.node(schedule="* * * * *", params=["day"])\ndef base():\n    return {"day": exuvia.param("day")}\n')
    save(client, "a", "child", "select 1 as x", kind="sql")
    save(client, "a", "after", "import exuvia\n\n@exuvia.node()\ndef after(base):\n    return base\n")
    save(client, "a", "flaky", "import exuvia\n\n@exuvia.node(retries=1, retry_delay=0)\ndef flaky():\n    raise RuntimeError('again')\n")
    assert run(client, "a", "child")["ok"]
    assert client.post("/p/a/api/run", json={}).status_code == 200
    until(lambda: [r["attempt"] for r in runs(client, "a") if r["node"] == "flaky" and r["status"] == "failed"])
    r = client.post("/p/a/api/backfill", json={"param": "day", "values": ["mon", "tue"], "targets": ["base"]})
    assert r.status_code == 200, r.text
    until(lambda: sum("mon" in json.dumps(r) or "tue" in json.dumps(r) for r in runs(client, "a") if r["status"] == "success") >= 2)
    until(lambda: not [r for r in runs(client, "a") if r["status"] in ("queued", "running")])
    ws = client.app.state.hub._ctxs["a"].ws
    client.portal.call(ws.tick)
    assert client.portal.call(ws.tick, time.time() + 120) == ["base"]
    until(lambda: [r for r in runs(client, "a") if r["trigger"] == "schedule" and r["status"] == "success"])
    until(lambda: not [r for r in runs(client, "a") if r["status"] in ("queued", "running")])
    found = runs(client, "a")
    assert {r["node"] for r in found} == {"base", "child", "after", "flaky"}
    assert {r["boundary"] for r in found} == {"pool:red"}
    assert max(r["attempt"] for r in found) == 2


def test_a_project_cannot_choose_where_it_runs(client, workers, monkeypatch):
    save(client, "a", "look", 'import exuvia\n\n@exuvia.node(runs_on="office")\ndef look():\n    return {}\n')
    out = json.dumps(run(client, "a"))
    assert "take runs_on out" in out and "pool red" in out
    # A copy, by anyone, must run where the original must.
    assert client.post("/api/projects/a/fork", json={"id": "copy", "name": "copy"}).status_code == 200
    state = client.get(ADMIN).json()
    assert state["projects"] == {"a": "red", "b": "blue", "copy": "red"} and state["others"] == "nowhere"
    assert [(p["name"], p["problem"]) for p in state["pools"]] == [("red", None), ("blue", None)]
    assert workers["red"].token not in json.dumps(state)
    # A project with no pool has nowhere to run: not on the hub's own machine.
    client.post("/api/projects", json={"id": "loose"})
    save(client, "loose", "look", "import exuvia\n\n@exuvia.node()\ndef look():\n    return {}\n")
    assert "no node runs on the hub itself" in json.dumps(run(client, "loose"))
    # A deleted project's requirement goes with it.
    assert client.delete("/api/projects/copy").status_code == 200
    assert "copy" not in client.get(ADMIN).json()["projects"]
    assert client.put(f"{ADMIN}/a", json={"pool": "green"}).status_code == 400
    assert client.put(f"{ADMIN}/nope", json={"pool": "red"}).status_code == 404

    # When the hub can't read who must run where, it runs nothing.
    save(client, "a", "look", "import exuvia\n\n@exuvia.node()\ndef look():\n    return {}\n")

    def down(project, **_):
        raise OSError("postgres://user:hidden@db is down")

    monkeypatch.setattr(client.app.state.hub.isolation, "pool_for", down)
    out = json.dumps(run(client, "a"))
    assert "could not read where this project may run" in out and "hidden" not in out


def test_a_worker_of_another_pool_is_refused(client, workers):
    save(client, "a", "look", "import exuvia\n\n@exuvia.node()\ndef look():\n    return {}\n")
    red = workers["red"]
    red.stop()
    red.start(pool="blue")
    assert "is in the pool blue" in json.dumps(run(client, "a"))
    assert "EXUVIA_EXECUTOR_POOL=red" in client.get(ADMIN).json()["pools"][0]["problem"]
    # The worker holds to it too, whoever asks with its token.
    head = {"Authorization": f"Bearer {red.token}"}
    chunks = {"json": {"chunks": []}}
    assert httpx.post(f"{red.url}/v1/chunks/missing", headers=head, **chunks).status_code == 409
    assert httpx.post(f"{red.url}/v1/chunks/missing", headers={**head, "X-Exuvia-Pool": "red"}, **chunks).status_code == 409
    assert httpx.post(f"{red.url}/v1/chunks/missing", headers={**head, "X-Exuvia-Pool": "blue"}, **chunks).status_code == 200


def test_a_restore_keeps_requirements_and_fails_closed(client, tmp_path, monkeypatch):
    save(client, "a", "look", "import exuvia\n\n@exuvia.node()\ndef look():\n    return {}\n")
    blob = client.get("/api/hub/export").content
    # Onto a hub with no pools: the project doesn't run there, nor does any other.
    monkeypatch.delenv(isolation.POOLS_ENV)
    with TestClient(create_hub_app(tmp_path / "copy")) as fresh:
        fresh.post("/api/projects", json={"id": "own"})
        assert fresh.post("/api/hub/import", content=blob).status_code == 200
        assert "which this hub does not define" in json.dumps(run(fresh, "a"))
        save(fresh, "own", "look", "import exuvia\n\n@exuvia.node()\ndef look():\n    return {}\n")
        assert "no node runs on the hub itself" in json.dumps(run(fresh, "own"))
    # An archive from before a project was isolated does not take that away.
    assert client.delete(f"{ADMIN}/a").status_code == 200
    old = client.get("/api/hub/export").content
    client.put(f"{ADMIN}/a", json={"pool": "red"})
    assert client.post("/api/hub/import", content=old).status_code == 200
    assert client.get(ADMIN).json()["projects"] == {"a": "red", "b": "blue"}


@pytest.mark.parametrize("value, env, said", [
    ("[]", {}, "JSON object"),
    ("{nope", {}, "JSON object"),
    ('{"Red": {"url": "http://r", "token": "t"}}', {}, "lowercase"),
    ('{"red": {"url": "ftp://r", "token": "t"}}', {}, "url"),
    ('{"red": {"url": "http://r"}}', {}, "needs a token"),
    ('{"red": {"url": "http://r", "token_file": "/nope"}}', {}, "token_file"),
    ('{"red": {"url": "http://r:80", "token": "t"}}', {"EXUVIA_EXECUTOR_URL": "http://r"}, "EXUVIA_EXECUTOR_URL"),
    ('{"red": {"url": "http://r", "token": "t"}}', {"EXUVIA_API_TOKEN": "t"}, "EXUVIA_API_TOKEN"),
    ('{"red": {"url": "http://r", "token": "t"}, "blue": {"url": "http://b", "token": "t"}}', {}, "the pool red"),
])
def test_a_mistake_in_the_pools_stops_the_hub(monkeypatch, value, env, said):
    for k, v in {isolation.POOLS_ENV: value, **env}.items():
        monkeypatch.setenv(k, v)
    with pytest.raises(SystemExit, match=said):
        isolation.pools_from_env()


def test_a_pools_token_can_come_from_a_file(monkeypatch, tmp_path):
    (tmp_path / "token").write_text("t0\n")
    monkeypatch.setenv(isolation.POOLS_ENV, json.dumps({"red": {"url": "http://r", "token_file": str(tmp_path / "token")}}))
    assert isolation.pools_from_env() == {"red": isolation.Pool("red", "http://r", "t0")}


def test_a_worker_in_a_pool_needs_a_token(monkeypatch):
    from exuvia.executor_service import create_executor_app

    monkeypatch.setenv("EXUVIA_EXECUTOR_POOL", "red")
    with pytest.raises(SystemExit, match="EXUVIA_EXECUTOR_TOKEN"):
        create_executor_app()


def test_a_bundle_leaves_out_links_to_outside(tmp_path):
    root = tmp_path / "a"
    root.mkdir()
    (tmp_path / "other.txt").write_text("another project's")
    (root / "own.txt").write_text("mine")
    try:
        (root / "in.txt").symlink_to(root / "own.txt")
        (root / "out.txt").symlink_to(tmp_path / "other.txt")
    except OSError:
        pytest.skip("no symlinks here")
    names = zipfile.ZipFile(io.BytesIO(executor.make_bundle(root, contained=True)[1])).namelist()
    assert sorted(names) == ["in.txt", "own.txt"]


@pytest.mark.parametrize("answer", [
    {"kind": "json", "artifact_id": "../../b/secret"},
    {"kind": "../x", "artifact_id": "0" * 16},
    {"kind": "table", "artifact_id": None},
])
def test_an_answer_cannot_name_a_file_on_the_hub(tmp_path, monkeypatch, answer):
    lines = json.dumps({"type": "result", "result": {"ok": True, "artifact_path": "/etc/passwd", **answer}})
    remote = RemoteExecutor("http://worker", "t")
    remote.http = httpx.Client(base_url="http://worker", transport=httpx.MockTransport(
        lambda request: httpx.Response(200, text=lines + "\n", headers={"content-type": "application/x-ndjson"})))
    (tmp_path / "n.py").write_text("")
    got = remote.execute(ExecRequest("r", "n", "python", "n.py", tmp_path, tmp_path / "out"), lambda text: None)
    assert isinstance(got, ExecResult) and not got.ok and got.artifact_path is None, got
    assert "does not describe an output" in got.error


def test_adding_a_package_on_such_a_hub_builds_nothing(client, tmp_path, monkeypatch):
    """Building a package runs its code: the hub leaves that to the worker."""
    import tarfile

    from test_packages import make_wheel

    monkeypatch.setenv("UV_OFFLINE", "1")
    index, built = tmp_path / "index", tmp_path / "built"
    make_wheel(index, "has-wheel", "1.0")
    src = tmp_path / "needs_build-1.0"
    src.mkdir()
    (src / "pyproject.toml").write_text('[project]\nname = "needs-build"\ndynamic = ["version"]\n')
    (src / "setup.py").write_text(
        f"import pathlib, setuptools\npathlib.Path({str(built)!r}).write_text('ran')\nsetuptools.setup(version='1.0')\n")
    (src / "PKG-INFO").write_text("Metadata-Version: 2.1\nName: needs-build\nVersion: 1.0\n")
    with tarfile.open(index / "needs_build-1.0.tar.gz", "w:gz") as tar:
        tar.add(src, arcname=src.name)
    root = tmp_path / "hub" / "a"
    (root / "pyproject.toml").write_text(
        '[project]\nname = "a"\nversion = "0"\nrequires-python = ">=3.11"\ndependencies = []\n\n'
        f'[[tool.uv.index]]\nurl = "{index.as_posix()}"\nformat = "flat"\n')
    added = client.post("/p/a/api/packages", json={"add": ["has-wheel"]})
    assert added.status_code == 200, added.text
    before = (root / "pyproject.toml").read_text()
    r = client.post("/p/a/api/packages", json={"add": ["needs-build"]})
    assert r.status_code == 400 and "leaves to the executor" in r.text, r.text
    assert (root / "pyproject.toml").read_text() == before and not built.exists()


def test_two_workers_never_share_a_port(tmp_path, monkeypatch):
    """Two Workers created before start() keep distinct ports even when the OS
    immediately recycles a closed ephemeral port (#961)."""
    in_use: set[int] = set()

    class RecyclingSocket:
        def __init__(self):
            self._port: int | None = None

        def bind(self, addr):
            assert addr == ("127.0.0.1", 0)
            port = 41000
            while port in in_use:
                port += 1
            in_use.add(port)
            self._port = port

        def getsockname(self):
            assert self._port is not None
            return ("127.0.0.1", self._port)

        def close(self):
            if self._port is not None:
                in_use.discard(self._port)
                self._port = None

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.close()

    monkeypatch.setattr(socket, "socket", RecyclingSocket)
    red = Worker(tmp_path, "red")
    blue = Worker(tmp_path, "blue")
    try:
        assert red.port != blue.port
        assert red.port in in_use and blue.port in in_use
    finally:
        red.stop()
        blue.stop()
    assert not in_use

    # exclude also skips a port that was already released.
    green = Worker(tmp_path, "green", exclude={41000})
    try:
        assert green.port == 41001
    finally:
        green.stop()
    assert not in_use

