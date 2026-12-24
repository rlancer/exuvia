"""A runner that goes silent says where, in the test output (#633): the file
it keeps (pool._stacks_args, runner._Stacks) and what tests/conftest.py prints."""

import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from exuvia import pool
from exuvia.executor import ExecRequest, LocalExecutor

from conftest import STACKS, runner_stacks
from test_engine import py

REPO_ROOT = Path(__file__).resolve().parents[1]

HANG = """import threading, time
    def helper():
        time.sleep(600)
    threading.Thread(target=helper, daemon=True).start()
    time.sleep(600)"""


@pytest.fixture
def stacks(tmp_path, monkeypatch):
    folder = tmp_path / "stacks"
    folder.mkdir()
    monkeypatch.setenv(STACKS, str(folder))
    monkeypatch.setenv(f"{STACKS}_AFTER", "0.5")
    return folder


def wait_for(folder, *texts, seconds=60):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        for path in folder.glob("*.txt"):
            text = path.read_text(encoding="utf-8")
            if all(t in text for t in texts):
                return text
        time.sleep(0.05)
    raise AssertionError([p.read_text(encoding="utf-8") for p in folder.glob("*.txt")])


def execute(tmp_path, name, on_log, ex=None):
    req = ExecRequest(name, name, "python", f"nodes/{name}.py", tmp_path, tmp_path / "out", timeout=600)
    return (ex or LocalExecutor(tmp_path / "cwd", 0)).execute(req, on_log)


def test_a_node_that_hangs_leaves_the_stacks_of_all_its_threads(tmp_path, stacks):
    import threading

    py(tmp_path, "stuck", body=HANG)
    p = pool.WarmPool(tmp_path / "cwd", 0)
    p._idle.append(p._spawn())
    ex, logs, results = LocalExecutor(tmp_path / "cwd", 0, pool=p), [], []
    thread = threading.Thread(target=lambda: results.append(execute(tmp_path, "stuck", logs.append, ex)))
    thread.start()
    try:
        text = wait_for(stacks, "running the node stuck", "in helper", "stuck.py", "in execute")
    finally:
        ex.cancel("stuck")
        thread.join(60)
        p.close()
    assert results[0].error == "cancelled"
    assert "test_a_node_that_hangs" in text.splitlines()[0]
    assert text.index("importing pandas") < text.index("waiting for its spec") < text.index("running the node stuck")
    assert text.index("running the node stuck") < text.index("in helper")
    assert logs == []  # the run's log has none of it


def test_a_node_that_keeps_the_gil_is_seen_too(tmp_path, stacks, monkeypatch):
    """No Python code runs then, the thread that takes the stacks included."""
    import threading

    monkeypatch.setenv(f"{STACKS}_AFTER", "1")
    body = """import ctypes, sys
    if sys.platform == "win32":
        ctypes.PyDLL("kernel32").Sleep(600_000)
    else:
        ctypes.PyDLL(None).sleep(600)"""
    py(tmp_path, "gil", body=body)
    ex, results = LocalExecutor(tmp_path / "cwd", 0), []
    thread = threading.Thread(target=lambda: results.append(execute(tmp_path, "gil", print, ex)))
    thread.start()
    try:
        text = wait_for(stacks, "running the node gil", "Timeout (0:00:06)!", "gil.py")
    finally:
        ex.cancel("gil")
        thread.join(60)
    assert text.index("running the node gil") < text.rindex("Timeout (0:00:06)!") < text.rindex("gil.py")


def test_a_runner_waiting_for_its_spec_says_so(tmp_path, stacks):
    proc = pool.WarmPool(tmp_path / "cwd", 0).take()
    try:
        text = wait_for(stacks, "waiting for its spec", "Timeout (", 'runner.py", line')
        assert "running the node" not in text
    finally:
        pool.kill(proc)
        proc.communicate(timeout=60)


SHOW = "import os, sys\n    print(sys.argv[1:], [k for k in os.environ if 'STACKS' in k], flush=True)\n    return pd.DataFrame({'x': [1]})"


def test_a_node_sees_nothing_of_it(tmp_path, stacks):
    py(tmp_path, "ok", body=SHOW)
    logs = []
    assert execute(tmp_path, "ok", logs.append).ok
    assert [line.strip() for line in logs] == ["['--stdin'] []"]
    assert wait_for(stacks, "done, exiting")


def test_without_the_variable_a_runner_keeps_no_file(tmp_path, monkeypatch):
    monkeypatch.delenv(STACKS)
    assert pool._stacks_args() == []
    py(tmp_path, "ok", body=SHOW)
    logs = []
    assert execute(tmp_path, "ok", logs.append).ok
    assert [line.strip() for line in logs] == ["['--stdin'] []"]


def test_which_runners_are_shown(tmp_path):
    def file(name, text):
        (tmp_path / f"{name}.txt").write_text(textwrap.dedent(text), encoding="utf-8")

    dump = "Timeout (10 s)!\nThread 0x1 (most recent call first):\n  File \"{}\", line 1 in f\n"
    file("done", "12:00:00 started for t.py::done (call)\n12:00:01 done, exiting\n")
    file("cancelled", "12:00:00 started for t.py::ok (call)\n12:00:01 running the node a\n")
    file("slow", "12:00:00 started for t.py::ok (call)\n" + dump.format("slow") + "12:00:12 done, exiting\n")
    assert runner_stacks(tmp_path, set(), 10) == []  # nothing failed, nothing was stuck for a minute
    assert runner_stacks(tmp_path, {"t.py::done"}, 10) == []  # its runner did what it should

    # Failed: a runner that was slow, and one that never reached exuvia's code.
    file("never", "12:00:00 started for t.py::bad[a (b)] (call)\n")
    shown = runner_stacks(tmp_path, {"t.py::bad[a (b)]"}, 10)
    assert shown == ["12:00:00 started for t.py::bad[a (b)] (call)\n"]
    assert len(runner_stacks(tmp_path, {"t.py::ok"}, 10)) == 2

    # Stuck for a minute in a test that passed: the first stacks, the last, and what it did between.
    text = "12:00:00 started for t.py::passed (call)\n12:00:01 importing pandas\n"
    text += dump.format("first") + dump.format("mid") * 2 + "12:00:41 running the node a\n" + dump.format("mid") * 2
    file("stuck", text + dump.format("last"))
    (shown,) = runner_stacks(tmp_path, set(), 10)
    assert shown.count('File "') == 2 and shown.index("first") < shown.index("4 more") < shown.index("last")
    assert "12:00:41 running the node a\n" in shown
    file("stuck", "12:00:00 started for t.py::passed (call)\n" + dump.format("gil").replace("10 s", "0:01:00"))
    assert len(runner_stacks(tmp_path, set(), 10)) == 1


@pytest.mark.parametrize("workers", [[], ["-n", "1"]])
def test_the_stacks_reach_the_test_output(tmp_path, workers):
    """A failing test in a pytest of its own, with the suite's conftest."""
    if workers:
        pytest.importorskip("xdist")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("EXUVIA_", "PYTEST_"))}
    env |= {f"{STACKS}_AFTER": "0.5", "PYTHONPATH": os.pathsep.join([str(REPO_ROOT), str(REPO_ROOT / "tests")])}
    (tmp_path / "conftest.py").write_text((REPO_ROOT / "tests" / "conftest.py").read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "test_it.py").write_text(
        textwrap.dedent(f"""
        import threading, time
        from exuvia.executor import ExecRequest, LocalExecutor
        from test_engine import py

        def test_hangs(tmp_path):
            py(tmp_path, "stuck", body={HANG!r})
            ex = LocalExecutor(tmp_path / "cwd", 0)
            req = ExecRequest("r", "stuck", "python", "nodes/stuck.py", tmp_path, tmp_path / "out")
            t = threading.Thread(target=ex.execute, args=(req, print))
            t.start()
            import glob, os
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                if any("in helper" in open(f).read() for f in glob.glob(os.environ["{STACKS}"] + "/*.txt")):
                    break
                time.sleep(0.05)
            ex.cancel("r")
            t.join()
            assert False, "no result"
        """),
        encoding="utf-8",
    )
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *workers, "test_it.py"]
    res = subprocess.run(cmd, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=240)
    assert "1 failed" in res.stdout, res.stdout + res.stderr
    printed = res.stdout.partition("went silent or did not finish")[2]
    assert "started for test_it.py::test_hangs" in printed, res.stdout
    assert "running the node stuck" in printed and "in helper" in printed
