"""Following and stopping runs: run_node that returns while a run goes on,
read_run of a run in progress, cancel_run of a running or queued run, a
node's ``timeout``, and logs that keep what a failed node printed."""

import asyncio
import json
import threading
import time
from types import SimpleNamespace

import pytest

from exuvia import executor, mcp_server
from exuvia.agent import Agent, _validate
from exuvia.executor import exit_reason
from exuvia.project import Project
from exuvia.report import log_tail
from exuvia.workspace import Workspace

from test_engine import py, run, write


def in_loop(agent, steps):
    """Run ``steps(call)`` in one event loop, so runs still going between
    tool calls keep going; ``call(name, args)`` returns (ok, parsed answer)."""

    async def call(name, args):
        ok, text, _ = await agent._call(name, args)
        try:
            return ok, json.loads(text)
        except ValueError:
            return ok, text

    async def go():
        agent.ws.bus.bind(asyncio.get_running_loop())
        return await steps(call)

    return asyncio.run(go())


async def until(check, seconds=60):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        await asyncio.sleep(0.02)
    raise AssertionError("timed out waiting")


def waits_for(tmp_path, name="slow", kw=""):
    """A node that prints, then waits for a file named ``go`` (up to 10 min)."""
    gate = tmp_path / "go"
    body = f"""import time
    from pathlib import Path
    print("step 1: started", flush=True)
    for _ in range(12000):
        if Path({str(gate)!r}).exists():
            break
        time.sleep(0.05)
    return {{'x': [1]}}"""
    py(tmp_path, name, body=body, kw=kw)
    return gate


def test_what_a_node_printed_survives_a_long_traceback(tmp_path):
    body = """print("step 1", flush=True)
    print("step 2: batch 7")
    # a driver's error, many lines long
    raise RuntimeError("the database hung up" + "".join(f"\\n  detail {i}" for i in range(50)))"""
    py(tmp_path, "src", body=body)
    ws = Workspace(tmp_path)
    res = run(ws, ["src"])
    log = ws.store.run(res["src"]["id"])["log"]
    # printed lines first, in order, then the traceback, which starts at the node's code
    assert log.index("step 1") < log.index("step 2: batch 7") < log.index("Traceback")
    assert "runner.py" not in log and "nodes" in log

    agent = Agent(ws)

    async def steps(call):
        return await call("run_node", {"name": "src"}), await call("read_run", {"run_id": res["src"]["id"], "log_lines": 20})

    (ok, report), (_, read) = in_loop(agent, steps)
    assert not ok and "the database hung up" in report["error"]
    assert "step 2" not in report["log_tail"]  # pushed out by a 50-line error...
    assert report["printed"].splitlines()[-2:] == ["step 1", "step 2: batch 7"]  # ...but kept
    assert "step 2: batch 7" in read["printed"]


def test_log_tail_keeps_printed_lines_only_when_the_traceback_hides_them():
    short = "a\nb\nTraceback (most recent call last):\n  x\nValueError: no\n"
    assert log_tail(short) == {"log_tail": short.rstrip("\n")}
    frames = [f'  File "f.py", line {i}' for i in range(50)]
    chained = "\n".join(
        ["setup", "fetching batch 3", "Traceback (most recent call last):", *frames, "KeyError: 'x'", "",
         "During handling of the above exception, another exception occurred:", "",
         "Traceback (most recent call last):", *frames, "RuntimeError: gave up"]
    )
    out = log_tail(chained)
    assert out["printed"] == "setup\nfetching batch 3"  # before the first traceback of the chain
    assert out["log_tail"].endswith("RuntimeError: gave up")
    assert "printed" not in log_tail("Traceback (most recent call last):\n" + "\n".join(frames))


def test_run_node_returns_while_the_run_goes_on_and_read_run_follows_it(tmp_path):
    gate = waits_for(tmp_path)
    agent = Agent(Workspace(tmp_path))

    async def steps(call):
        ok, started = await call("run_node", {"name": "slow", "wait_seconds": 0})
        assert ok and started["status"] == "running" and started["runs"] == {"slow": started["runs"]["slow"]}
        run_id = started["run_id"]
        # its log so far, while it runs
        async def printed():
            _, run = await call("read_run", {"run_id": run_id})
            return run if "step 1: started" in run.get("log_tail", "") else None
        seen = await until_async(printed)
        assert seen["status"] == "running"
        ok, again = await call("run_node", {"name": "slow", "wait_seconds": 1})
        assert ok and again["status"] == "running" and again["run_id"] != run_id  # queued behind it
        gate.write_text("go")
        ok, done = await call("read_run", {"run_id": run_id, "wait_seconds": 60})
        assert ok and done["status"] == "success"
        ok, second = await call("read_run", {"run_id": again["run_id"], "wait_seconds": 60})
        assert ok and second["status"] == "success"

    in_loop(agent, steps)


async def until_async(check, seconds=60):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = await check()
        if value:
            return value
        await asyncio.sleep(0.1)
    raise AssertionError("timed out waiting")


def test_cancel_run_stops_a_running_run_and_one_queued_behind_it(tmp_path):
    waits_for(tmp_path)  # never released: only cancelling ends it
    ws = Workspace(tmp_path)
    agent = Agent(ws)
    sent = []
    ws._notify_failure = sent.append  # a cancelled run is not a failure to tell anyone about

    async def steps(call):
        _, first = await call("run_node", {"name": "slow", "wait_seconds": 0})
        await until(lambda: ws.store.run(first["run_id"])["status"] == "running")
        _, second = await call("run_node", {"name": "slow", "wait_seconds": 0})
        assert ws.store.run(second["run_id"])["status"] == "queued"  # waiting for the node's lock

        started = time.monotonic()
        ok, out = await call("cancel_run", {"run_id": second["run_id"]})
        assert ok and out["status"] == "failed" and out["error"] == "cancelled"
        assert ws.store.run(first["run_id"])["status"] == "running"  # the one ahead goes on

        ok, out = await call("cancel_run", {"run_id": first["run_id"]})
        assert ok and out["status"] == "failed" and out["error"] == "cancelled"
        assert time.monotonic() - started < 20

        ok, text = await call("cancel_run", {"run_id": first["run_id"]})
        assert not ok and "already ended" in text
        ok, text = await call("cancel_run", {"run_id": "nope"})
        assert not ok and "no run" in text

    in_loop(agent, steps)
    assert sent == [] and not ws._cancelled and not ws._run_tasks


def test_cancelling_a_queued_run_skips_what_waits_for_it_but_not_what_it_waits_for(tmp_path):
    gate = waits_for(tmp_path, "up")
    py(tmp_path, "down", params="up", body="return up")
    ws = Workspace(tmp_path)

    async def go():
        ws.bus.bind(asyncio.get_running_loop())
        ids = {}
        task = asyncio.create_task(ws.run(["down"], force={"up", "down"}, on_queued=ids.update))
        await until(lambda: ids and ws.store.run(ids["up"])["status"] == "running")
        assert await asyncio.to_thread(ws.cancel, ids["down"])
        await until(lambda: ws.store.run(ids["down"])["status"] == "failed")
        assert ws.store.run(ids["up"])["status"] == "running"
        gate.write_text("go")
        return await task

    res = asyncio.run(go())
    assert res["up"]["status"] == "success"
    assert (res["down"]["status"], res["down"]["error"]) == ("failed", "cancelled")


def test_a_node_timeout_stops_a_hung_attempt(tmp_path):
    waits_for(tmp_path, kw="timeout=1")
    ws = Workspace(tmp_path)
    started = time.monotonic()
    res = run(ws, ["slow"])["slow"]
    assert time.monotonic() - started < 60
    assert res["status"] == "failed"
    assert res["error"] == "timed out after 1s (the node's timeout)"
    assert "the attempt was stopped" in ws.store.run(res["id"])["log"]


def beats(tmp_path, wait, timeout=None):
    """A node that starts a process of its own, which holds the runner's
    output pipe and appends to the returned file for as long as it lives.
    ``wait``: whether the node waits for it."""
    beat = tmp_path / "beat"
    child = f"""import time
for _ in range(2400):
    with open({str(beat)!r}, "a") as f:
        f.write(".")
    time.sleep(0.05)
"""
    body = f"""import subprocess, sys, time
    from pathlib import Path
    print("starting a child", flush=True)
    child = subprocess.Popen([sys.executable, "-c", {child!r}])
    while not Path({str(beat)!r}).exists():
        time.sleep(0.02)
    print("no newline at the end", end="", flush=True)
    {"child.wait()" if wait else ""}
    return {{'x': [1]}}"""
    secs = (3 if wait else 600) if timeout is None else timeout
    py(tmp_path, "shell", body=body, kw=f"timeout={secs}")
    return beat


def stopped(beat, within=0.0):
    """Whether the child is gone: nothing more is written for a while.
    ``within``: how long it may take to go, on a busy machine. One that was
    not killed writes for two minutes, much longer than that."""
    until = time.monotonic() + within
    while True:
        size = beat.stat().st_size
        time.sleep(0.4)
        if beat.stat().st_size == size:
            return True
        if time.monotonic() >= until:
            return False


def test_a_timeout_ends_a_node_that_started_a_process_of_its_own(tmp_path):
    """The child holds the runner's output pipe: killing the runner alone
    left the run waiting for as long as the child lived."""
    beat = beats(tmp_path, wait=True)
    ws = Workspace(tmp_path)
    started = time.monotonic()
    res = run(ws, ["shell"])["shell"]
    assert time.monotonic() - started < 60
    assert (res["status"], res["error"]) == ("failed", "timed out after 3s (the node's timeout)")
    assert "still running" not in ws.store.run(res["id"])["log"]  # its output ended: the child went with the runner
    assert stopped(beat, within=10)


def test_cancelling_ends_what_the_node_started(tmp_path):
    beat = beats(tmp_path, wait=True, timeout=600)
    agent = Agent(Workspace(tmp_path))

    async def steps(call):
        _, started = await call("run_node", {"name": "shell", "wait_seconds": 0})
        await until(beat.exists)
        ok, out = await call("cancel_run", {"run_id": started["run_id"]})
        assert ok and out["error"] == "cancelled"

    in_loop(agent, steps)
    assert stopped(beat, within=10)


@pytest.mark.parametrize("end", ["time limit", "close"])
def test_a_run_ends_with_its_node_not_with_a_process_the_node_left_running(tmp_path, monkeypatch, end):
    """The run used to wait for the child, up to the node's timeout, and
    then failed, though its result was there."""
    timers = []

    class Timer(threading.Timer):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            timers.append(self)

    monkeypatch.setattr(executor.threading, "Timer", Timer)
    monkeypatch.setattr(executor, "LEFTOVER_S", 0.3)
    beat = beats(tmp_path, wait=False)
    ws = Workspace(tmp_path)
    started = time.monotonic()
    res = run(ws, ["shell"])["shell"]
    assert time.monotonic() - started < 60
    assert res["status"] == "success"
    log = ws.store.run(res["id"])["log"].replace("\r\n", "\n")
    assert "starting a child\nno newline at the end\n" in log and "still running" in log
    assert not stopped(beat)  # left alone...

    left = ws.executor._left
    assert len(left) == 1
    if end == "close":
        ws.executor.close()
    else:  # ...for as long as the run could have taken
        limit = next(t for t in timers if t.interval == 600)
        assert limit.daemon and not limit.finished.is_set()
        limit.function()
    assert stopped(beat, within=10)
    deadline = time.monotonic() + 30
    while left and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not left


def test_a_log_that_cannot_be_kept_fails_the_run_and_stops_its_node(tmp_path):
    beat = beats(tmp_path, wait=True)
    ex = executor.LocalExecutor(tmp_path / "cwd", 0)

    def on_log(text):
        raise RuntimeError("disk full")

    req = executor.ExecRequest("r", "shell", "python", "nodes/shell.py", tmp_path, tmp_path / "out", timeout=600)
    with pytest.raises(RuntimeError, match="disk full"):
        ex.execute(req, on_log)
    assert not ex._procs and not ex._left
    assert not beat.exists() or stopped(beat, within=10)


def test_output_arrives_a_line_at_a_time_and_whole():
    """However the pipe cuts it: each line is redacted on its own."""
    chunks = [b"a\nb", b"b", b"b\r\n\n", "é".encode()[:1], "é".encode()[1:], b"\nlast"]

    class Stream:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def read1(self, n): return chunks.pop(0) if chunks else b""

    got = []
    assert executor._Output(Stream(), got.append, lambda: None).finish()
    assert got == ["a\n", "bbb\r\n", "\n", "é\n", "last"]


def test_cancelling_a_run_queued_behind_another_leaves_the_first_in_flight(tmp_path):
    gate = waits_for(tmp_path)
    ws = Workspace(tmp_path)
    agent = Agent(ws)

    async def steps(call):
        _, first = await call("run_node", {"name": "slow", "wait_seconds": 0})
        await until(lambda: ws.store.run(first["run_id"])["status"] == "running")
        _, second = await call("run_node", {"name": "slow", "wait_seconds": 0})
        await call("cancel_run", {"run_id": second["run_id"]})
        # The first is still running: the node is, and the workspace is busy.
        assert ws.busy and ws.status()["slow"]["state"] == "running"
        gate.write_text("go")
        await until(lambda: ws.store.run(first["run_id"])["status"] != "running")
        # It succeeded: the run cancelled before it started says nothing about the node.
        assert ws.store.run(first["run_id"])["status"] == "success"
        assert ws.status()["slow"]["state"] == "fresh"

    in_loop(agent, steps)
    assert not ws.busy and not ws._inflight and not ws._unfinished


def test_a_workspace_is_busy_until_its_last_node_has_run(tmp_path, monkeypatch):
    """The check before each node runs (is it fresh by now?) took the node out
    of the runs in flight for a moment. Asked from another thread just then,
    with nothing else left to run, a hub said it was idle."""
    py(tmp_path, "src")
    write(tmp_path, "doubled.sql", "select x * 2 as y from src")
    ws = Workspace(tmp_path)
    status, seen = ws.status, []

    def looked_at(*args, **kwargs):
        if ws._unfinished:
            seen.append(ws.busy)
        return status(*args, **kwargs)

    monkeypatch.setattr(ws, "status", looked_at)
    assert run(ws, ["doubled"])["doubled"]["status"] == "success"
    assert seen and all(seen)
    assert not ws.busy


def test_timeout_parses_from_python_and_sql(tmp_path):
    py(tmp_path, "a", kw="timeout=300")
    py(tmp_path, "b")
    py(tmp_path, "bad", kw="timeout=0")
    write(tmp_path, "c.sql", "-- timeout: 2.5\nselect 1 as x\n")
    g = Project(tmp_path).load()
    assert (g.nodes["a"].timeout, g.nodes["b"].timeout, g.nodes["c"].timeout) == (300.0, None, 2.5)
    assert "timeout" in g.nodes["bad"].parse_error


def test_a_killed_runner_says_why():
    assert "out of memory" in exit_reason(-9) and "SIGKILL" in exit_reason(-9)
    assert exit_reason(3) == "runner exited with code 3"


def test_wait_seconds_may_be_zero_but_not_negative():
    assert _validate("run_node", {"name": "x", "wait_seconds": 0}) is None
    assert "from 0" in _validate("run_node", {"name": "x", "wait_seconds": -1})
    assert _validate("read_run", {"run_id": "x", "wait_seconds": 30}) is None
    assert "positive" in _validate("list_runs", {"limit": 0})


def test_a_long_tool_call_sends_progress(monkeypatch):
    monkeypatch.setattr(mcp_server, "HEARTBEAT_S", 0.05)
    beats = []

    class Session:
        async def report_progress(self, progress, total, message):
            beats.append(progress)

    async def slow():
        await asyncio.sleep(0.3)
        return True, "done"

    out = asyncio.run(mcp_server._with_heartbeat(SimpleNamespace(session=Session()), slow()))
    assert out == (True, "done") and len(beats) >= 3 and beats[:2] == [1, 2]


def test_a_heartbeat_that_cannot_be_sent_does_not_fail_the_call(monkeypatch):
    monkeypatch.setattr(mcp_server, "HEARTBEAT_S", 0.05)

    class Session:
        async def report_progress(self, *a):
            raise RuntimeError("client gone")

    async def slow():
        await asyncio.sleep(0.2)
        return True, "done"

    assert asyncio.run(mcp_server._with_heartbeat(SimpleNamespace(session=Session()), slow())) == (True, "done")
