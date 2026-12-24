"""The CLI agents example runs the real graph with a local stand-in for Codex."""

import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys

import pytest

from exuvia.workspace import Workspace
from test_push import push
from exuvia.project import Project

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "cli_agents"


def test_brief_cascades_to_two_reviews_then_one_decision(tmp_path, monkeypatch):
    root = shutil.copytree(EXAMPLE, tmp_path / "project", ignore=shutil.ignore_patterns(".exuvia"))
    stub = tmp_path / "codex"
    stub.write_text('''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

if sys.argv[1:] == ["login", "status"]:
    print("Logged in using ChatGPT", file=sys.stderr)
    sys.exit(0)
assert sys.argv[1] == "exec" and sys.argv[-1] == "-"
assert sys.argv[sys.argv.index("--sandbox") + 1] == "read-only"
assert "CODEX_API_KEY" not in os.environ
instruction, data = sys.stdin.read().split("\\n", 1)
inputs = json.loads(data)
assert inputs["task"] == "--help $(whoami)"
if instruction.startswith("Reconcile"):
    assert inputs["proposal"] == "plan" and inputs["risks"] == "test"
    answer = "pilot"
else:
    assert list(inputs) == ["task"]
    answer = "plan" if instruction.startswith("Propose") else "test"
print("transcript")
Path(sys.argv[sys.argv.index("--output-last-message") + 1]).write_text(answer)
''', encoding="utf-8")
    stub.chmod(0o755)
    if sys.platform == "win32":
        (tmp_path / "codex.cmd").write_text(f'@"{sys.executable}" "{stub}" %*\n')
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("CODEX_API_KEY", "must-not-be-used")
    ws = Workspace(root)
    brief = json.dumps({"task": "--help $(whoami)"})
    for _ in range(2):
        push(ws, "brief", brief, fmt="json", tmp=tmp_path)
        for name in ("proposal", "risks", "decision"):
            runs = ws.store.runs_for(name)
            assert len(runs) == 1 and runs[0]["status"] == "success", runs
        assert ws.preview("decision")["value"] == "pilot"


def test_the_readme_says_how_to_put_the_reviewers_on_desktops(tmp_path):
    """The edit the README shows loads: both reviewers read the pushed brief."""
    root = shutil.copytree(EXAMPLE, tmp_path / "project", ignore=shutil.ignore_patterns(".exuvia"))
    line = '@exuvia.node(timeout=300, runs_on="reviewer")'
    assert line in (EXAMPLE / "README.md").read_text(encoding="utf-8")
    for name in ("proposal", "risks"):
        path = root / "nodes" / f"{name}.py"
        source = path.read_text(encoding="utf-8")
        assert "@exuvia.node(timeout=300)" in source
        path.write_text(source.replace("@exuvia.node(timeout=300)", line), encoding="utf-8")
    nodes = Project(root).load().nodes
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
