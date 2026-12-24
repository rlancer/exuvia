"""The CLI agents example runs the real graph with a local stand-in for Codex:
its reviewers on this machine, and on desktops through `exuvia runner`."""

import contextlib
import json
import os
from pathlib import Path
import runpy
import shutil
import socket
import subprocess
import sys
import threading

import pytest

from exuvia import push as push_to
from exuvia.desktop import Approvals, DesktopRunner
from exuvia.runners import run_files
from exuvia.workspace import Workspace
from test_push import push
from test_runners import TOKEN, _api, ended, serving
from exuvia.project import Project

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "cli_agents"
BEFORE, REVIEWER = "@exuvia.node(timeout=300)", '@exuvia.node(timeout=300, runs_on="reviewer")'

# `codex`, as the example calls it. Each call leaves a file in calls/ beside it, with what it was given. What it
# does follows from the task:
#   "both ...": a reviewer answers once the other one has started too, so neither can have both
#   "... fail": the one asked for risks exits 3
#   "hang <port>": it starts a child, both connect to that port, and neither ends
STAND_IN = '''#!/usr/bin/env python3
import json, os, socket, subprocess, sys, time, uuid
from pathlib import Path

HERE = Path(__file__).parent
HOLD = "import socket, sys; s = socket.create_connection(('127.0.0.1', int(sys.argv[1]))); s.sendall(b'x'); s.recv(1)"


def called(**what):
    (HERE / "calls" / f"{uuid.uuid4().hex}.json").write_text(json.dumps(what))


if sys.argv[1:] == ["login", "status"]:
    called(role="login")
    print("Logged in using ChatGPT", file=sys.stderr)
    sys.exit(0)
assert sys.argv[1] == "exec" and sys.argv[-1] == "-"
assert sys.argv[sys.argv.index("--sandbox") + 1] == "read-only"
assert "CODEX_API_KEY" not in os.environ
instruction, data = sys.stdin.read().split("\\n", 1)
inputs = json.loads(data)
task = inputs["task"]
role = {"Propose": "proposal", "Identify": "risks", "Reconcile": "decision"}[instruction.split()[0]]
called(role=role, inputs=inputs)
if task.startswith("both") and role != "decision":
    met = Path((HERE / "meet").read_text(encoding="utf-8")) / task.replace(" ", "-")
    met.mkdir(exist_ok=True)
    (met / role).touch()
    late = time.monotonic() + 120
    while len(list(met.iterdir())) < 2:
        assert time.monotonic() < late, "the other reviewer did not start"
        time.sleep(0.02)
if task.startswith("hang"):
    port = task.split()[1]
    child = subprocess.Popen([sys.executable, "-c", HOLD, port])
    exec(HOLD.replace("sys.argv[1]", "port"))
    child.wait()
if task.endswith("fail") and role == "risks":
    sys.exit(3)
print("transcript")
answer = {"proposal": "plan", "risks": "test", "decision": "pilot"}[role]
Path(sys.argv[sys.argv.index("--output-last-message") + 1]).write_text(answer)
'''


def stand_in(folder: Path) -> str:
    """STAND_IN in ``folder``: a PATH on which `codex` is that one, whatever else is installed."""
    (folder / "calls").mkdir(parents=True)
    stub = folder / "codex"
    stub.write_text(STAND_IN, encoding="utf-8")
    stub.chmod(0o755)
    if sys.platform == "win32":
        (folder / "codex.cmd").write_text(f'@"{sys.executable}" "{stub}" %*\n')
    path = str(folder) + os.pathsep + os.environ["PATH"]
    assert Path(shutil.which("codex", path=path)).parent == folder
    return path


def calls(folder: Path, role: str | None = None) -> list[dict]:
    """The calls made to the stand-in in ``folder``, of ``role`` alone if given."""
    made = [json.loads(p.read_text()) for p in (folder / "calls").iterdir()]
    return [c for c in made if role in (None, c["role"])]


def test_brief_cascades_to_two_reviews_then_one_decision(tmp_path, monkeypatch):
    root = shutil.copytree(EXAMPLE, tmp_path / "project", ignore=shutil.ignore_patterns(".exuvia"))
    monkeypatch.setenv("PATH", stand_in(tmp_path / "bin"))
    monkeypatch.setenv("CODEX_API_KEY", "must-not-be-used")
    ws = Workspace(root)
    task = "--help $(whoami)"
    brief = json.dumps({"task": task})
    for _ in range(2):
        push(ws, "brief", brief, fmt="json", tmp=tmp_path)
        for name in ("proposal", "risks", "decision"):
            runs = ws.store.runs_for(name)
            assert len(runs) == 1 and runs[0]["status"] == "success", runs
        assert ws.preview("decision")["value"] == "pilot"
        assert [c["inputs"] for c in calls(tmp_path / "bin", "proposal")] == [{"task": task}]
        assert [c["inputs"] for c in calls(tmp_path / "bin", "risks")] == [{"task": task}]
        assert [c["inputs"] for c in calls(tmp_path / "bin", "decision")] == [
            {"task": task, "proposal": "plan", "risks": "test"}
        ]


def on_desktops(tmp_path: Path) -> Path:
    """The example with the README's edit: both reviewers run on a desktop."""
    root = shutil.copytree(EXAMPLE, tmp_path / "project", ignore=shutil.ignore_patterns(".exuvia"))
    assert REVIEWER in (EXAMPLE / "README.md").read_text(encoding="utf-8")
    for name in ("proposal", "risks"):
        path = root / "nodes" / f"{name}.py"
        source = path.read_text(encoding="utf-8")
        assert BEFORE in source
        path.write_text(source.replace(BEFORE, REVIEWER), encoding="utf-8")
    return root


def test_the_readme_says_how_to_put_the_reviewers_on_desktops(tmp_path):
    """The edit the README shows loads: both reviewers read the pushed brief."""
    nodes = Project(on_desktops(tmp_path)).load().nodes
    assert all(n.parse_error is None for n in nodes.values())
    assert nodes["risks"].runs_on == "reviewer" and nodes["risks"].deps == ["brief"]
    assert "lib/agents.py" in nodes["risks"].helpers


@pytest.mark.parametrize(("login", "exit_code", "message"), [
    (b"Logged in using an API key", 0, "choose ChatGPT"),
    (b"Logged in using ChatGPT", 1, "rejected the ChatGPT session"),
    (b"Logged in using ChatGPT", 0, "no final answer"),
])
def test_cli_agent_fails_closed(monkeypatch, login, exit_code, message):
    ask = runpy.run_path(str(EXAMPLE / "lib" / "agents.py"))["ask"]
    monkeypatch.setattr(shutil, "which", lambda name: name)

    def invoke(args, **kwargs):
        if args[1] == "login":
            return subprocess.CompletedProcess(args, 0, b"", login)
        assert login == b"Logged in using ChatGPT"
        return subprocess.CompletedProcess(args, exit_code, b"", b"401 Unauthorized private transcript")

    monkeypatch.setattr(subprocess, "run", invoke)
    with pytest.raises(RuntimeError, match=message) as err:
        ask("Review", {"task": "Decide"})
    assert "private transcript" not in str(err.value)


# -- the reviewers on desktops (#769) ---------------------------------------------------
@pytest.fixture
def hub(tmp_path, monkeypatch):
    """The example with its reviewers on desktops, served: its URL and Workspace. The hub's own Codex, for
    `decision`, is the stand-in in tmp_path/hub."""
    monkeypatch.setenv("PATH", stand_in(tmp_path / "hub"))
    with serving(on_desktops(tmp_path), monkeypatch) as (url, ws):
        yield url, ws


@contextlib.contextmanager
def desktop(folder: Path, url: str, ws):
    """`exuvia runner --label reviewer` as a person starts it, its Codex the stand-in in folder/bin, with both
    reviewers' code approved there."""
    path, home = stand_in(folder / "bin"), folder / "home"
    (folder / "bin" / "meet").write_text(str(folder.parent), encoding="utf-8")
    for name in ("proposal", "risks"):
        node = ws.graph.nodes[name]
        Approvals(home).approve(Approvals.key(url, "", name), run_files(ws.project.root, node.path, node.helpers))
    env = {**os.environ, "PATH": path, "EXUVIA_API_TOKEN": TOKEN, "EXUVIA_RUNNER_HOME": str(home),
           "CODEX_API_KEY": "must-not-be-used"}
    with open(folder / "log", "wb") as log:
        proc = subprocess.Popen(
            [sys.executable, "-m", "exuvia.cli", "runner", "--url", url, "--label", "reviewer", "--name", folder.name],
            env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            yield
        finally:
            proc.kill()
            proc.wait(30)


def test_two_desktops_review_a_brief_and_the_hub_decides_once(hub, tmp_path):
    url, ws = hub
    ws.reload()
    (tmp_path / "desks").mkdir()
    ada, bob = tmp_path / "desks" / "ada", tmp_path / "desks" / "bob"

    def made(role=None) -> list[int]:
        return [len(calls(d, role)) for d in (ada / "bin", bob / "bin", tmp_path / "hub")]

    with desktop(ada, url, ws), desktop(bob, url, ws):
        push_to(url, "brief", {"task": "both"}, token=TOKEN)
        decided = ended(ws, "decision", 1)
        said = [(d / "log").read_text(errors="replace") for d in (ada, bob)]
        assert decided["status"] == "success", (decided, said)
        assert ws.preview("decision")["value"] == "pilot"
        # One review on each desktop, and the hub's own session had both answers.
        logs = [ended(ws, name, 1)["log"] for name in ("proposal", "risks")]
        assert sorted(d for d in ("ada", "bob") for log in logs if f"taken by the runner {d} " in log) == ["ada", "bob"]
        assert made("login") == [1, 1, 1]
        assert made("decision") == [0, 0, 1] and made() == [2, 2, 2]
        assert calls(tmp_path / "hub", "decision")[0]["inputs"] == {"task": "both", "proposal": "plan", "risks": "test"}

        # The same brief again: no session, anywhere.
        again = push_to(url, "brief", {"task": "both"}, token=TOKEN)
        assert again["receipt"]["changed"] is False and again["cascade"] == []
        assert made() == [2, 2, 2]

        # A reviewer whose CLI fails: no new decision, and no session for one.
        push_to(url, "brief", {"task": "both, then fail"}, token=TOKEN)
        assert ended(ws, "decision", 2)["status"] == "skipped"
        failed = ended(ws, "risks", 2)
        assert failed["status"] == "failed" and "codex exec exited with code 3" in failed["error"]
        assert ended(ws, "proposal", 2)["status"] == "success"
        assert made("decision") == [0, 0, 1] and made() == [4, 4, 2]
        assert ws.preview("decision")["value"] == "pilot"


def test_a_cli_that_hangs_is_stopped_with_what_it_started(hub, tmp_path, monkeypatch):
    """At the node's timeout, on the desktop: the CLI, and the child it started."""
    url, ws = hub
    ws.reload()
    hung = threading.Event()

    class WhenHung(threading.Timer):
        """The node's 300 s are up as soon as the CLI hangs."""

        def run(self):
            if self.interval != 300:
                return super().run()
            hung.wait(120)
            if not self.finished.is_set():
                self.function(*self.args, **self.kwargs)

    runner = DesktopRunner(url, ["reviewer"], name="ada", folder=tmp_path / "home", token=TOKEN, interactive=True,
                           confirm=lambda _: True, log=lambda _: None)
    with contextlib.closing(runner), socket.create_server(("127.0.0.1", 0)) as port:
        port.settimeout(120)
        push_to(url, "brief", {"task": f"hang {port.getsockname()[1]}"}, token=TOKEN, cascade=False)
        monkeypatch.setattr(threading, "Timer", WhenHung)
        assert _api(url).post("/api/nodes/risks/run", json={}).json()["ok"]
        got: dict = {}
        t = threading.Thread(target=lambda: got.update(runner.run_once(wait=30)))
        t.start()
        with port.accept()[0] as one, port.accept()[0] as other:  # the CLI and its child: both are up
            for end in (one, other):
                end.settimeout(60)
                assert end.recv(1) == b"x"
            hung.set()
            for end in (one, other):  # closed by the end of the process that held it, or this times out
                with contextlib.suppress(ConnectionResetError):
                    assert end.recv(1) == b""
        t.join(60)
        assert not t.is_alive() and not got["ok"]
    failed = ended(ws, "risks", 1)
    assert failed["status"] == "failed" and "timed out after 300s (the node's timeout)" in failed["error"]
    assert len(calls(tmp_path / "hub", "risks")) == 1  # this test's runner has the hub's PATH


def test_with_no_reviewer_online_the_run_says_so(hub, tmp_path, monkeypatch):
    url, ws = hub
    monkeypatch.setenv("EXUVIA_RUNNER_WAIT", "1")
    push_to(url, "brief", {"task": "pilot"}, token=TOKEN)
    assert ended(ws, "decision", 1)["status"] == "skipped"
    for name in ("proposal", "risks"):
        failed = ended(ws, name, 1)
        assert failed["status"] == "failed"
        assert "no runner labelled reviewer took the run within 1s" in failed["error"]
        assert "exuvia runner --label reviewer" in failed["error"]
    assert calls(tmp_path / "hub") == []  # not run on the hub instead
