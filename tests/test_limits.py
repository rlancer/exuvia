"""What a run may use (limits.py): ``memory_mb`` and ``cpu_seconds``, on the
node or for every run, counted over all the processes a run starts."""

import asyncio
import subprocess
import sys
import time

import pytest

from exuvia import limits, winjob
from exuvia.executor_service import _limit
from exuvia.pool import WarmPool, kill
from exuvia.project import Project
from exuvia.workspace import Workspace

from test_engine import py, run, write

# Holds 600 MB, touched page by page, until it is stopped.
HOLD = "b = bytearray(600 * 1024 * 1024); b[::4096] = b'x' * len(b[::4096]); import time; time.sleep(600)"
SPIN = "while True: pass"


def failed(ws, name, **kw):
    started = time.monotonic()
    res = run(ws, [name], **kw)[name]
    assert time.monotonic() - started < 120
    assert res["status"] == "failed", res
    return res["error"], ws.store.run(res["id"])["log"]


def test_options_parse_from_python_and_sql(tmp_path):
    py(tmp_path, "a", kw="memory_mb=2048, cpu_seconds=60")
    py(tmp_path, "b", kw="memory_mb=None")
    py(tmp_path, "small", kw="memory_mb=10")
    py(tmp_path, "none", kw="cpu_seconds=0")
    write(tmp_path, "c.sql", "-- memory_mb: 512\n-- cpu_seconds: 1.5\nselect 1 as x\n")
    write(tmp_path, "d.sql", "-- connection: warehouse\n-- memory_mb: 512\nselect 1 as x\n")
    g = Project(tmp_path).load()
    got = {n: (g.nodes[n].memory_mb, g.nodes[n].cpu_seconds) for n in "abc"}
    assert got == {"a": (2048.0, 60.0), "b": (None, None), "c": (512.0, 1.5)}
    assert "`memory_mb` must be a number of MB from 128" in g.nodes["small"].parse_error
    assert "cpu_seconds" in g.nodes["none"].parse_error
    assert "batches" in g.nodes["d"].parse_error


@pytest.mark.parametrize("where", ["itself", "a child"])
def test_a_run_over_its_memory_limit_is_stopped(tmp_path, where):
    body = HOLD if where == "itself" else f"import subprocess, sys; subprocess.run([sys.executable, '-c', {HOLD!r}])"
    py(tmp_path, "big", body=body, kw="memory_mb=300, timeout=100")
    error, log = failed(Workspace(tmp_path), "big")
    assert error == "used more than its memory limit of 300 MB (the node's memory_mb)"
    assert "the attempt was stopped" in log and "duckdb.DuckDBPyRelation" in log


@pytest.mark.parametrize("where", ["itself", "a child"])
def test_a_run_over_its_cpu_limit_is_stopped(tmp_path, where):
    body = SPIN if where == "itself" else f"import subprocess, sys; subprocess.run([sys.executable, '-c', {SPIN!r}])"
    py(tmp_path, "busy", body=body, kw="cpu_seconds=1, timeout=100")
    error, _ = failed(Workspace(tmp_path), "busy")
    assert error == "used more than its limit of 1s of CPU time (the node's cpu_seconds)"


def test_waiting_uses_no_cpu_time_and_a_run_within_its_limits_succeeds(tmp_path):
    py(tmp_path, "calm", body="import time; time.sleep(2.5); return {'x': [1]}", kw="cpu_seconds=2, memory_mb=1000")
    assert run(Workspace(tmp_path), ["calm"])["calm"]["status"] == "success"


def test_the_servers_limits_are_for_nodes_that_set_none(tmp_path, monkeypatch):
    monkeypatch.setattr(limits, "RUN_MEMORY_MB", 300)
    py(tmp_path, "big", body=HOLD, kw="timeout=100")
    py(tmp_path, "allowed", body="import time; b = bytearray(400 * 1024 * 1024); b[::4096] = b'x' * len(b[::4096]); time.sleep(1); return {'x': [1]}",
       kw="memory_mb=1500, timeout=100")
    ws = Workspace(tmp_path)
    error, _ = failed(ws, "big")
    assert error == "used more than its memory limit of 300 MB (EXUVIA_RUN_MEMORY_MB; set memory_mb= on the node to change it)"
    assert run(ws, ["allowed"])["allowed"]["status"] == "success"


def test_a_process_left_running_keeps_the_runs_limit(tmp_path):
    pid = tmp_path / "pid"
    child = f"import os, time; open({str(pid)!r}, 'w').write(str(os.getpid())); time.sleep(8); {HOLD}"
    py(tmp_path, "leaves", body=f"""import subprocess, sys, time
    from pathlib import Path
    child = subprocess.Popen([sys.executable, '-c', {child!r}])
    while not Path({str(pid)!r}).exists():
        time.sleep(0.02)
    return {{'x': [1]}}""", kw="memory_mb=300, timeout=100")
    ws = Workspace(tmp_path)
    assert run(ws, ["leaves"])["leaves"]["status"] == "success"
    until = time.monotonic() + 60
    while ws.executor._left and time.monotonic() < until:
        time.sleep(0.1)
    assert not ws.executor._left


def test_an_action_has_the_servers_limits(tmp_path, monkeypatch):
    monkeypatch.setattr(limits, "RUN_MEMORY_MB", 300)
    (tmp_path / "actions").mkdir()
    (tmp_path / "actions" / "grow.py").write_text(
        f"import exuvia\n\n@exuvia.action(timeout=100)\ndef grow():\n    {HOLD}\n", encoding="utf-8"
    )
    with pytest.raises(RuntimeError, match="The action used more than its memory limit of 300 MB"):
        asyncio.run(Workspace(tmp_path).run_action("grow"))


def test_duckdb_spills_before_the_limit(tmp_path):
    assert limits.duckdb_memory("", None) is None
    assert limits.duckdb_memory(" 2GB ", None) == "2GB"
    assert limits.duckdb_memory("", 1000) == "700MiB"
    assert limits.duckdb_memory("2GB", 1000) == "700MiB"
    assert limits.duckdb_memory("256MB", 1000) == "256MB"
    assert limits.duckdb_memory("80%", 1000) == "80%"  # not a size
    write(tmp_path, "s.sql", "-- memory_mb: 1000\nselect current_setting('memory_limit') as m\n")
    ws = Workspace(tmp_path)
    assert run(ws, ["s"])["s"]["status"] == "success"
    assert ws.preview("s")["rows"] == [["700.0 MiB"]]


def test_an_executor_refuses_a_limit_out_of_range():
    from fastapi import HTTPException

    assert _limit({"memory_mb": 512}, "memory_mb") == 512.0 and _limit({}, "cpu_seconds") is None
    for bad in ({"memory_mb": 5}, {"memory_mb": "512"}, {"memory_mb": True}):
        with pytest.raises(HTTPException, match="bad memory_mb"):
            _limit(bad, "memory_mb")


def test_where_nothing_can_be_measured_the_run_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(limits, "usage", lambda *a: None)
    py(tmp_path, "a", kw="memory_mb=300")
    ws = Workspace(tmp_path)
    res = run(ws, ["a"])["a"]
    assert res["status"] == "success" and "can't be measured here" in ws.store.run(res["id"])["log"]


def test_ps_times():
    assert limits._clock("0:01.50") == 1.5
    assert limits._clock("02:03:04") == 7384
    assert limits._clock("1-00:00:01") == 86401


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="/proc is Linux's")
def test_memory_shared_with_forked_children_counts_once(tmp_path):
    code = """import os, time
b = bytearray(300 * 1024 * 1024); b[::4096] = b'x' * len(b[::4096])
for _ in range(3):
    if os.fork() == 0:
        break
print('ready', flush=True); time.sleep(60)"""
    proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, start_new_session=True)
    try:
        for _ in range(4):
            proc.stdout.readline()
        assert limits.usage(proc)[0] > 1100 * limits.MB
        assert 290 * limits.MB < limits.usage(proc, 400 * limits.MB)[0] < 400 * limits.MB
    finally:
        kill(proc)
        proc.communicate()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="oom_score_adj is Linux's")
def test_linux_stops_a_node_before_the_hub(tmp_path):
    py(tmp_path, "score", body="return pd.DataFrame({'x': [int(open('/proc/self/oom_score_adj').read())]})", kw="timeout=100")
    ws = Workspace(tmp_path)
    assert run(ws, ["score"])["score"]["status"] == "success"
    assert ws.preview("score")["rows"] == [[1000]]


def test_usage_of_an_idle_runner(tmp_path):
    """On every platform: a runner that has done nothing has used some memory and no more than some CPU time."""
    pool = WarmPool(tmp_path, 0)
    proc = pool.take()
    try:
        until = time.monotonic() + 30
        while not (got := limits.usage(proc)) or got[0] < 2 * limits.MB:
            assert time.monotonic() < until, got
            time.sleep(0.1)
        assert got[0] < 1000 * limits.MB and 0 <= got[1] < 30
    finally:
        kill(proc)
        proc.communicate()
    if sys.platform != "win32":
        assert winjob.usage(proc) is None
