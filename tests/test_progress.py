"""Tests for node application progress reporting (#646):
Python API validation, coalescing, attempt isolation, reconnects, retries,
cancellation, concurrent parameter runs, local execution, remote executor,
and desktop runners."""

from __future__ import annotations

import json
import math
import os
import socket
import threading
import time
from pathlib import Path
from typing import Any, Callable

import pytest
from fastapi.testclient import TestClient

import exuvia
from exuvia import run_progress
from exuvia.desktop import DesktopRunner
from exuvia.executor import RemoteExecutor
from exuvia.executor_service import create_executor_app
from exuvia.run_progress import MAX_PHASE_LEN, MAX_UNIT_LEN, ProgressWriter, RunProgressTracker, normalize
from exuvia.server import create_app


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_until(pred: Callable[[], Any], timeout: float = 15.0, interval: float = 0.05) -> Any:
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = pred()
        if last:
            return last
        time.sleep(interval)
    raise AssertionError(f"timed out waiting for condition; last={last!r}")


def _wait_run(fetch: Callable[[], dict[str, Any]], check: Callable[[dict[str, Any]], bool], timeout: float = 15.0) -> dict[str, Any]:
    def _poll() -> dict[str, Any] | None:
        data = fetch()
        return data if check(data) else None

    return _wait_until(_poll, timeout=timeout)


def test_progress_api_validation_and_repl_noop(capsys: pytest.CaptureFixture[str]) -> None:
    # Outside a node run, arguments are validated and nothing is printed.
    assert exuvia.progress(completed=320, total=500, unit="files", phase="Parsing") is None
    assert exuvia.progress(42, unit="pages", phase="Fetching") is None
    assert exuvia.progress(0, 0) is None
    assert exuvia.progress(12.5, 25.0, unit="  MB \n ", phase="  Step\t1  ") is None
    assert capsys.readouterr().out == ""

    with pytest.raises(TypeError):
        exuvia.progress(True, 10)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        exuvia.progress(1, False)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        exuvia.progress("10", 20)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        exuvia.progress(-1, 10)
    with pytest.raises(ValueError):
        exuvia.progress(1, -5)
    with pytest.raises(ValueError):
        exuvia.progress(math.nan, 10)
    with pytest.raises(ValueError):
        exuvia.progress(1, math.inf)
    with pytest.raises(TypeError):
        exuvia.progress(1, 10, unit=123)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        exuvia.progress(1, 10, phase=["bad"])  # type: ignore[arg-type]

    # Long labels are normalized & truncated cleanly rather than crashing a node.
    norm = normalize(5, None, unit="u" * 100, phase="p" * 200)
    assert len(norm["unit"]) == MAX_UNIT_LEN
    assert len(norm["phase"]) == MAX_PHASE_LEN
    assert norm["unit"].endswith("…")
    assert norm["phase"].endswith("…")


def _read_progress(path: Path) -> dict[str, Any] | None:
    """The snapshot in the file; None while it is being replaced (Windows)."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except PermissionError:
        return None


def _wait_progress(path: Path, **want: Any) -> dict[str, Any]:
    def _poll() -> dict[str, Any] | None:
        data = _read_progress(path)
        return data if data and want.items() <= data.items() else None

    return _wait_until(_poll, interval=0.01)


def test_progress_writer_coalescing_and_immediate_writes(tmp_path: Path) -> None:
    # An interval no burst outlasts, however busy the machine: nothing below
    # is written by the trailing timer.
    path = tmp_path / "progress.json"
    writer = ProgressWriter(path, min_interval=600)
    try:
        # First update writes immediately.
        writer.report(1, 500, unit="files", phase="Scan")
        _wait_progress(path, completed=1, seq=1)

        # A rapid burst within min_interval is coalesced.
        for i in range(2, 151):
            writer.report(i, 500, unit="files", phase="Scan")
        _wait_progress(path, completed=1, seq=1)

        # Phase change flushes immediately.
        writer.report(150, 500, unit="files", phase="Index")
        _wait_progress(path, completed=150, seq=151, phase="Index")

        # Reaching total flushes immediately.
        writer.report(500, 500, unit="files", phase="Index")
        _wait_progress(path, completed=500, seq=152)

        # What is still held back when the node ends is written then.
        writer.report(499, 500, unit="files", phase="Index")
        _wait_progress(path, completed=500, seq=152)
    finally:
        writer.close()
    _wait_progress(path, completed=499, seq=153)


def test_progress_writer_trailing_flush(tmp_path: Path) -> None:
    path = tmp_path / "progress.json"
    writer = ProgressWriter(path, min_interval=0.12)
    try:
        for i in range(1, 151):
            writer.report(i, 500, unit="files", phase="Scan")
        # Nothing more is reported: the timer brings the last value, whenever it gets to run.
        _wait_progress(path, completed=150, seq=150)
    finally:
        writer.close()


def test_progress_writer_never_puts_an_older_snapshot_over_a_newer_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The timer's write is held up while the node reports that it is done."""
    path = tmp_path / "progress.json"
    writer = ProgressWriter(path, min_interval=0.05)
    replacing, go_on = threading.Event(), threading.Event()
    real_replace = os.replace

    def slow_in_the_timer(src: Any, dst: Any) -> None:
        if threading.current_thread() in timers:
            replacing.set()
            go_on.wait(30)
        real_replace(src, dst)

    timers: list[threading.Thread] = []
    real_timer = threading.Timer

    def timer(*args: Any) -> threading.Timer:
        timers.append(real_timer(*args))
        return timers[-1]  # type: ignore[return-value]

    monkeypatch.setattr(run_progress.threading, "Timer", timer)
    monkeypatch.setattr(run_progress.os, "replace", slow_in_the_timer)
    while not replacing.is_set():  # until the second of two reports is left to the timer
        writer.report(1, 500)
        writer.report(2, 500)
        replacing.wait(2)
    done = threading.Thread(target=lambda: writer.report(500, 500))
    done.start()
    done.join(0.5)
    go_on.set()
    done.join(30)
    for t in timers:
        t.join(30)
    assert _wait_until(lambda: _read_progress(path))["completed"] == 500
    writer.close()


def test_progress_writer_tries_again_when_the_file_is_in_use(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """On Windows a file someone is reading cannot be replaced; the last
    report must not be lost to the hub's own read of the one before."""
    path = tmp_path / "progress.json"
    writer = ProgressWriter(path, min_interval=600)
    writer.report(1, 500)
    in_use = threading.Event()
    in_use.set()
    refused = threading.Event()
    real_replace = os.replace

    def replace(src: Any, dst: Any) -> None:
        if in_use.is_set():
            refused.set()
            raise PermissionError(5, "Access is denied")
        real_replace(src, dst)

    monkeypatch.setattr(run_progress.os, "replace", replace)
    writer.report(500, 500)
    assert refused.is_set()
    in_use.clear()
    _wait_progress(path, completed=500, seq=2)

    in_use.set()
    writer.report(1, 500, phase="Again")
    threading.Timer(0.1, in_use.clear).start()
    writer.close()  # waits for the file rather than dropping the last report
    _wait_progress(path, completed=1, seq=3)


def test_run_progress_tracker_invariants() -> None:
    # An interval the burst below cannot outlast, however busy the machine.
    tracker = RunProgressTracker(min_interval=600)
    emitted: list[dict[str, Any]] = []

    tracker.start_attempt("r1", 1, node="ingest", batch_id="b1")

    def redact(s: str | None) -> str | None:
        return None if s is None else s.replace("SECRET", "[redacted]")

    # First update emits immediately and redacts secrets.
    p1 = tracker.update(
        "r1",
        1,
        {"completed": 10, "total": 100, "unit": "files", "phase": "Reading SECRET", "seq": 1},
        redact=redact,
        on_emit=emitted.append,
    )
    assert p1 is not None
    assert p1["phase"] == "Reading [redacted]"
    assert len(emitted) == 1
    assert emitted[0]["type"] == "run_progress"
    assert emitted[0]["attempt"] == 1

    # Burst is coalesced; latest is stored immediately for reconnects.
    for i in range(11, 51):
        tracker.update(
            "r1",
            1,
            {"completed": i, "total": 100, "unit": "files", "phase": "Reading", "seq": i - 9},
            on_emit=emitted.append,
        )
    latest = tracker.get("r1")
    assert latest is not None and latest["completed"] == 50
    # The first, then the change of phase that started the burst: not 41 separate broadcasts.
    assert [e["progress"]["completed"] for e in emitted] == [10, 11]

    # Out-of-order lower seq is rejected.
    assert tracker.update("r1", 1, {"completed": 5, "total": 100, "seq": 2}, on_emit=emitted.append) is None
    assert tracker.get("r1")["completed"] == 50  # type: ignore[index]

    # Retry clears progress and rejects late events from attempt 1.
    tracker.end_attempt("r1", 1, next_attempt=2)
    assert tracker.get("r1") is None
    assert tracker.attempt_of("r1") == 2
    assert tracker.update("r1", 1, {"completed": 99, "total": 100, "seq": 99}, on_emit=emitted.append) is None

    # Attempt 2 accepts new updates.
    tracker.start_attempt("r1", 2, node="ingest", batch_id="b1")
    p2 = tracker.update("r1", 2, {"completed": 1, "total": 100, "seq": 1}, on_emit=emitted.append)
    assert p2 is not None and p2["attempt"] == 2 and p2["completed"] == 1

    # enrich_run only exposes progress while status == "running".
    assert tracker.enrich_run({"id": "r1", "status": "running"})["progress"]["completed"] == 1
    assert tracker.enrich_run({"id": "r1", "status": "queued"})["progress"] is None

    # finish is authoritative: clears progress and blocks late events forever.
    tracker.finish("r1")
    assert tracker.get("r1") is None
    assert tracker.update("r1", 2, {"completed": 100, "total": 100, "seq": 5}, on_emit=emitted.append) is None
    tracker.start_attempt("r1", 3, node="ingest", batch_id="b1")
    assert tracker.update("r1", 3, {"completed": 1, "total": 100, "seq": 1}, on_emit=emitted.append) is None


def test_run_progress_tracker_trailing_flush() -> None:
    tracker = RunProgressTracker(min_interval=0.12)
    emitted: list[dict[str, Any]] = []
    tracker.start_attempt("r1", 1, node="ingest")
    for i in range(1, 51):
        tracker.update("r1", 1, {"completed": i, "total": 100, "seq": i}, on_emit=emitted.append)
    # Nothing more arrives: the timer broadcasts the last value, whenever it gets to run.
    _wait_until(lambda: emitted[-1]["progress"]["completed"] == 50, interval=0.01)


def test_local_execution_progress_sse_api_and_clean_logs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for env in ("EXUVIA_AUTH", "EXUVIA_BROWSER_AUTH", "EXUVIA_DB", "EXUVIA_API_TOKEN", "EXUVIA_EXECUTOR_URL"):
        monkeypatch.delenv(env, raising=False)
    root = tmp_path / "proj"
    (root / "nodes").mkdir(parents=True)
    reached = tmp_path / "reached"
    release = tmp_path / "release"
    (root / "nodes" / "ingest.py").write_text(
        "import pathlib, time, exuvia\n\n"
        "@exuvia.node()\n"
        "def ingest():\n"
        "    print('hello from ingest', flush=True)\n"
        "    exuvia.progress(completed=320, total=500, unit='files', phase='Parsing')\n"
        f"    pathlib.Path({str(reached)!r}).write_text('1')\n"
        f"    while not pathlib.Path({str(release)!r}).exists():\n"
        "        time.sleep(0.05)\n"
        "    exuvia.progress(completed=500, total=500, unit='files', phase='Done')\n"
        "    return {'files': 500}\n",
        encoding="utf-8",
    )
    app = create_app(root)
    with TestClient(app) as client:
        ws = app.state.ws
        seen_events: list[dict[str, Any]] = []
        orig_publish = ws.bus.publish

        def spy(ev: dict[str, Any]) -> None:
            seen_events.append(ev)
            orig_publish(ev)

        monkeypatch.setattr(ws.bus, "publish", spy)

        resp = client.post("/api/run", json={"targets": ["ingest"], "force": True})
        assert resp.status_code == 200
        body = resp.json()
        batch_id = body["batch_id"]
        run_id = body["run_ids"]["ingest"]

        _wait_until(lambda: reached.exists())
        live_run = _wait_run(lambda: client.get(f"/api/runs/{run_id}").json(), lambda d: bool(d.get("progress")))
        assert live_run["status"] == "running"
        assert live_run["attempt"] == 1
        assert live_run["progress"]["completed"] == 320
        assert live_run["progress"]["total"] == 500
        assert live_run["progress"]["unit"] == "files"
        assert live_run["progress"]["phase"] == "Parsing"

        # Batch endpoint & project snapshot also expose the latest progress (reconnect-safe).
        batch_rows = client.get("/api/runs", params={"batch": batch_id}).json()
        assert batch_rows[0]["progress"]["completed"] == 320
        snap = client.get("/api/project").json()
        ingest_node = next(n for n in snap["nodes"] if n["name"] == "ingest")
        assert ingest_node["state"] == "running"
        assert ingest_node["progress"]["completed"] == 320
        assert ingest_node["progress"]["unit"] == "files"

        # SSE run_progress event was emitted.
        prog_events = [e for e in seen_events if e.get("type") == "run_progress" and e.get("run_id") == run_id]
        assert prog_events and prog_events[-1]["progress"]["completed"] == 320

        # Release node and wait for completion.
        release.write_text("go")
        done = _wait_run(lambda: client.get(f"/api/runs/{run_id}").json(), lambda d: d["status"] == "success")
        assert done["progress"] is None
        assert "hello from ingest" in (done.get("log") or "")
        # Progress is out-of-band: never polluted stdout/log.
        assert "Parsing" not in (done.get("log") or "")
        assert "320" not in (done.get("log") or "")
        # Project snapshot clears progress once finished.
        snap_after = client.get("/api/project").json()
        ingest_after = next(n for n in snap_after["nodes"] if n["name"] == "ingest")
        assert ingest_after["state"] == "fresh"
        assert ingest_after["progress"] is None


def test_concurrent_param_runs_independent_progress(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for env in ("EXUVIA_AUTH", "EXUVIA_BROWSER_AUTH", "EXUVIA_DB", "EXUVIA_API_TOKEN", "EXUVIA_EXECUTOR_URL"):
        monkeypatch.delenv(env, raising=False)
    root = tmp_path / "proj"
    (root / "nodes").mkdir(parents=True)
    (root / "exuvia.json").write_text(
        json.dumps({"name": "p", "params": {"as_of": {"type": "date", "default": "2026-03-01"}}}),
        encoding="utf-8",
    )
    gate_dir = tmp_path / "gates"
    gate_dir.mkdir()
    (root / "nodes" / "work.py").write_text(
        "import pathlib, time, exuvia\n\n"
        "@exuvia.node(params=['as_of'])\n"
        "def work():\n"
        "    as_of = str(exuvia.param('as_of'))\n"
        "    if as_of == '2026-03-01':\n"
        "        exuvia.progress(completed=100, total=500, unit='files', phase='Mar 1')\n"
        "    else:\n"
        "        exuvia.progress(completed=42, total=None, unit='pages', phase='Mar 2')\n"
        f"    g = pathlib.Path({str(gate_dir)!r})\n"
        "    (g / f'reached-{as_of}').write_text('1')\n"
        "    while not (g / 'release').exists():\n"
        "        time.sleep(0.05)\n"
        "    return {'as_of': as_of}\n",
        encoding="utf-8",
    )
    app = create_app(root)
    with TestClient(app) as client:
        r1 = client.post("/api/run", json={"targets": ["work"], "params": {"as_of": "2026-03-01"}, "force": True}).json()
        r2 = client.post("/api/run", json={"targets": ["work"], "params": {"as_of": "2026-03-02"}, "force": True}).json()
        rid1 = r1["run_ids"]["work"]
        rid2 = r2["run_ids"]["work"]
        assert rid1 != rid2

        _wait_until(lambda: (gate_dir / "reached-2026-03-01").exists() and (gate_dir / "reached-2026-03-02").exists())
        d1 = _wait_run(lambda: client.get(f"/api/runs/{rid1}").json(), lambda d: bool(d.get("progress")))
        d2 = _wait_run(lambda: client.get(f"/api/runs/{rid2}").json(), lambda d: bool(d.get("progress")))
        assert d1["progress"]["completed"] == 100
        assert d1["progress"]["total"] == 500
        assert d1["progress"]["phase"] == "Mar 1"
        assert d2["progress"]["completed"] == 42
        assert d2["progress"]["total"] is None
        assert d2["progress"]["unit"] == "pages"
        assert d2["progress"]["phase"] == "Mar 2"

        (gate_dir / "release").write_text("go")
        _wait_run(lambda: client.get(f"/api/runs/{rid1}").json(), lambda d: d["status"] == "success")
        _wait_run(lambda: client.get(f"/api/runs/{rid2}").json(), lambda d: d["status"] == "success")


def test_retry_clears_progress_and_cancel_is_authoritative(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for env in ("EXUVIA_AUTH", "EXUVIA_BROWSER_AUTH", "EXUVIA_DB", "EXUVIA_API_TOKEN", "EXUVIA_EXECUTOR_URL"):
        monkeypatch.delenv(env, raising=False)
    root = tmp_path / "proj"
    (root / "nodes").mkdir(parents=True)
    gate_dir = tmp_path / "gates"
    gate_dir.mkdir()
    counter = tmp_path / "attempt_count"
    (root / "nodes" / "flaky.py").write_text(
        "import pathlib, time, exuvia\n\n"
        "@exuvia.node(retries=1, retry_delay=0.1)\n"
        "def flaky():\n"
        f"    c = pathlib.Path({str(counter)!r})\n"
        "    n = int(c.read_text()) + 1 if c.exists() else 1\n"
        "    c.write_text(str(n))\n"
        f"    g = pathlib.Path({str(gate_dir)!r})\n"
        "    if n == 1:\n"
        "        exuvia.progress(completed=320, total=500, unit='files', phase='Attempt 1')\n"
        "        (g / 'a1-reached').write_text('1')\n"
        "        while not (g / 'a1-fail').exists():\n"
        "            time.sleep(0.05)\n"
        "        raise RuntimeError('transient failure')\n"
        "    (g / 'a2-before-progress').write_text('1')\n"
        "    while not (g / 'a2-report').exists():\n"
        "        time.sleep(0.05)\n"
        "    exuvia.progress(completed=10, total=500, unit='files', phase='Attempt 2')\n"
        "    (g / 'a2-reported').write_text('1')\n"
        "    while not (g / 'a2-finish').exists():\n"
        "        time.sleep(0.05)\n"
        "    return {'ok': True}\n",
        encoding="utf-8",
    )
    (root / "nodes" / "cancellable.py").write_text(
        "import pathlib, time, exuvia\n\n"
        "@exuvia.node()\n"
        "def cancellable():\n"
        "    exuvia.progress(completed=250, total=500, unit='files', phase='Working')\n"
        f"    pathlib.Path({str(gate_dir / 'cancel-ready')!r}).write_text('1')\n"
        "    time.sleep(60)\n"
        "    return {'never': True}\n",
        encoding="utf-8",
    )
    (root / "nodes" / "plain.py").write_text(
        "import exuvia\n\n"
        "@exuvia.node()\n"
        "def plain():\n"
        "    return {'plain': 1}\n",
        encoding="utf-8",
    )

    app = create_app(root)
    with TestClient(app) as client:
        ws = app.state.ws

        # 1. Retry test
        r = client.post("/api/run", json={"targets": ["flaky"], "force": True}).json()
        rid = r["run_ids"]["flaky"]
        _wait_until(lambda: (gate_dir / "a1-reached").exists())
        d1 = _wait_run(lambda: client.get(f"/api/runs/{rid}").json(), lambda d: bool(d.get("progress")))
        assert d1["attempt"] == 1 and d1["progress"]["completed"] == 320

        # Trigger failure of attempt 1; wait until attempt 2 starts (before it calls progress).
        (gate_dir / "a1-fail").write_text("1")
        _wait_until(lambda: (gate_dir / "a2-before-progress").exists())
        d2_empty = client.get(f"/api/runs/{rid}").json()
        assert d2_empty["status"] == "running"
        assert d2_empty["attempt"] == 2
        assert d2_empty["progress"] is None

        # Late progress event from attempt 1 cannot resurrect stale count.
        assert ws.progress.update(rid, 1, {"completed": 499, "total": 500, "seq": 99}) is None
        assert client.get(f"/api/runs/{rid}").json()["progress"] is None

        # Attempt 2 reports its own progress.
        (gate_dir / "a2-report").write_text("1")
        _wait_until(lambda: (gate_dir / "a2-reported").exists())
        d2 = _wait_run(lambda: client.get(f"/api/runs/{rid}").json(), lambda d: bool(d.get("progress")))
        assert d2["attempt"] == 2
        assert d2["progress"]["completed"] == 10
        assert d2["progress"]["phase"] == "Attempt 2"

        (gate_dir / "a2-finish").write_text("1")
        done = _wait_run(lambda: client.get(f"/api/runs/{rid}").json(), lambda d: d["status"] == "success")
        assert done["progress"] is None

        # 2. Cancellation test
        rc = client.post("/api/run", json={"targets": ["cancellable"], "force": True}).json()
        cid = rc["run_ids"]["cancellable"]
        _wait_until(lambda: (gate_dir / "cancel-ready").exists())
        _wait_run(lambda: client.get(f"/api/runs/{cid}").json(), lambda d: bool(d.get("progress")))
        assert client.post(f"/api/runs/{cid}/cancel").json()["ok"] is True
        # Immediately cleared and late updates rejected.
        assert ws.progress.update(cid, 1, {"completed": 400, "total": 500, "seq": 99}) is None
        cdone = _wait_run(lambda: client.get(f"/api/runs/{cid}").json(), lambda d: d["status"] == "failed")
        assert cdone["error"] == "cancelled"
        assert cdone["progress"] is None

        # 3. Node without progress calls still completes normally.
        rp = client.post("/api/run", json={"targets": ["plain"], "force": True}).json()
        pid = rp["run_ids"]["plain"]
        pdone = _wait_run(lambda: client.get(f"/api/runs/{pid}").json(), lambda d: d["status"] == "success")
        assert pdone["progress"] is None


def test_remote_executor_streams_progress(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import uvicorn

    for env in ("EXUVIA_AUTH", "EXUVIA_BROWSER_AUTH", "EXUVIA_DB", "EXUVIA_API_TOKEN", "EXUVIA_EXECUTOR_URL"):
        monkeypatch.delenv(env, raising=False)
    monkeypatch.setenv("EXUVIA_EXECUTOR_DIR", str(tmp_path / "exec-dir"))
    monkeypatch.setenv("EXUVIA_EXECUTOR_TOKEN", "test-secret-token")

    exec_app = create_executor_app()
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(exec_app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        _wait_until(lambda: server.started, timeout=20.0)
        root = tmp_path / "proj"
        (root / "nodes").mkdir(parents=True)
        reached = tmp_path / "remote-reached"
        release = tmp_path / "remote-release"
        (root / "nodes" / "remote_job.py").write_text(
            "import pathlib, time, exuvia\n\n"
            "@exuvia.node()\n"
            "def remote_job():\n"
            "    exuvia.progress(completed=120, total=200, unit='chunks', phase='Remote')\n"
            f"    pathlib.Path({str(reached)!r}).write_text('1')\n"
            f"    while not pathlib.Path({str(release)!r}).exists():\n"
            "        time.sleep(0.05)\n"
            "    return {'chunks': 200}\n",
            encoding="utf-8",
        )
        monkeypatch.setenv("EXUVIA_EXECUTOR_URL", f"http://127.0.0.1:{port}")
        app = create_app(root)
        with TestClient(app) as client:
            assert isinstance(app.state.ws.executor, RemoteExecutor)
            r = client.post("/api/run", json={"targets": ["remote_job"], "force": True}).json()
            rid = r["run_ids"]["remote_job"]
            _wait_until(lambda: reached.exists())
            live = _wait_run(lambda: client.get(f"/api/runs/{rid}").json(), lambda d: bool(d.get("progress")))
            assert live["progress"]["completed"] == 120
            assert live["progress"]["total"] == 200
            assert live["progress"]["unit"] == "chunks"
            assert live["progress"]["phase"] == "Remote"

            release.write_text("go")
            done = _wait_run(lambda: client.get(f"/api/runs/{rid}").json(), lambda d: d["status"] == "success")
            assert done["progress"] is None
    finally:
        server.should_exit = True
        thread.join(10)


def test_desktop_runner_forwards_progress(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import uvicorn

    for env in ("EXUVIA_AUTH", "EXUVIA_BROWSER_AUTH", "EXUVIA_DB", "EXUVIA_API_TOKEN", "EXUVIA_EXECUTOR_URL"):
        monkeypatch.delenv(env, raising=False)
    root = tmp_path / "proj"
    (root / "nodes").mkdir(parents=True)
    reached = tmp_path / "desk-reached"
    release = tmp_path / "desk-release"
    (root / "nodes" / "desk_job.py").write_text(
        "import pathlib, time, exuvia\n\n"
        "@exuvia.node(runs_on='desk')\n"
        "def desk_job():\n"
        "    exuvia.progress(completed=75, total=100, unit='docs', phase='Desktop')\n"
        f"    pathlib.Path({str(reached)!r}).write_text('1')\n"
        f"    while not pathlib.Path({str(release)!r}).exists():\n"
        "        time.sleep(0.05)\n"
        "    return {'docs': 100}\n",
        encoding="utf-8",
    )
    app = create_app(root)
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    srv_thread = threading.Thread(target=server.run, daemon=True)
    srv_thread.start()
    runner = DesktopRunner(
        base,
        ["desk"],
        name="test-desk",
        folder=tmp_path / "runner-home",
        allow_http=True,
        token="",
        interactive=True,
        confirm=lambda _: True,
        log=lambda _: None,
    )
    try:
        _wait_until(lambda: server.started, timeout=20.0)
        import httpx

        r = httpx.post(f"{base}/api/run", json={"targets": ["desk_job"], "force": True}).json()
        rid = r["run_ids"]["desk_job"]
        run_thread = threading.Thread(target=lambda: runner.run_once(wait=5.0), daemon=True)
        run_thread.start()

        _wait_until(lambda: reached.exists(), timeout=20.0)
        live = _wait_run(lambda: httpx.get(f"{base}/api/runs/{rid}").json(), lambda d: bool(d.get("progress")))
        assert live["progress"]["completed"] == 75
        assert live["progress"]["total"] == 100
        assert live["progress"]["unit"] == "docs"
        assert live["progress"]["phase"] == "Desktop"

        release.write_text("go")
        run_thread.join(timeout=20.0)
        done = _wait_run(lambda: httpx.get(f"{base}/api/runs/{rid}").json(), lambda d: d["status"] == "success")
        assert done["progress"] is None
    finally:
        runner.close()
        server.should_exit = True
        srv_thread.join(10)
