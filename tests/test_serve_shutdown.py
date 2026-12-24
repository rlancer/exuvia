"""Ctrl+C stops `exuvia serve` promptly and quietly while a workbench tab is
open (its event stream would otherwise hold uvicorn's graceful shutdown for
as long as the tab stays open), and the same Ctrl+C delivered twice (as under
`uvx`) does not turn into a force quit full of tracebacks. Once stopped,
it ends by the signal, so the shell knows it was interrupted."""

import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

from exuvia.project import Project

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="SIGINT to another process is POSIX")


def _no_pool_env() -> dict[str, str]:
    return {**os.environ, "EXUVIA_MAX_PARALLEL": "0"}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def serve(tmp_path):
    root = tmp_path / "proj"
    Project(root).write_node("hello", "import exuvia\n\n\n@exuvia.node()\ndef hello():\n    return 1\n")
    port = free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "exuvia.cli", "serve", str(root), "--port", str(port)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=_no_pool_env(),
    )
    deadline = time.monotonic() + 60
    while True:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/project", timeout=2).read()
            break
        except OSError:
            if time.monotonic() > deadline or proc.poll() is not None:
                proc.kill()
                raise AssertionError(proc.stdout.read().decode()) from None
            time.sleep(0.05)
    # An open tab: the event stream, read up to its first event.
    stream = urllib.request.urlopen(f"http://127.0.0.1:{port}/api/events", timeout=30)
    assert b"hello" in stream.readline()
    return proc, stream


@pytest.mark.parametrize("signals", [1, 2])
def test_ctrl_c_stops_the_server_with_a_tab_open(tmp_path, signals):
    proc, stream = serve(tmp_path)
    try:
        for _ in range(signals):
            proc.send_signal(signal.SIGINT)
            time.sleep(0.2)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            raise AssertionError("the server kept running with an event stream open") from None
        # It ends by the SIGINT, as an uncaught Ctrl+C would: the shell then
        # starts a new line after ^C, and a script sees status 130.
        assert proc.returncode == -signal.SIGINT
        out = proc.stdout.read().decode()
        assert "Traceback" not in out and "ERROR" not in out, out
        assert stream.read().strip() == b""  # the stream ended rather than being cut
    finally:
        stream.close()
        if proc.poll() is None:
            proc.kill()


def test_a_signal_after_shutdown_is_ignored_until_the_process_ends():
    """uvicorn puts back the handlers it found when it stops. A second copy of
    a forwarded Ctrl+C that arrives after that, before the process has ended
    itself by the first, must not raise a KeyboardInterrupt (which exited 1)."""
    import threading

    import uvicorn

    from exuvia import serving

    if threading.current_thread() is not threading.main_thread():
        pytest.skip("signal handlers are set from the main thread")
    saved = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        server = serving._Server(uvicorn.Config(lambda *a: None), app=None)
        with server.capture_signals():
            assert signal.getsignal(signal.SIGINT) == server.handle_exit
        assert signal.getsignal(signal.SIGINT) == signal.SIG_IGN
        assert signal.getsignal(signal.SIGTERM) == signal.SIG_IGN
    finally:
        for sig, handler in saved.items():
            signal.signal(sig, handler)


def test_on_started_waits_for_lifespan_and_socket_bind():
    """`serving._Server` invokes `on_started` only after lifespan startup and
    socket bind succeed, with the actual listening port (and skips it when the
    port cannot be bound)."""
    import asyncio
    from contextlib import asynccontextmanager

    import uvicorn
    from fastapi import FastAPI

    from exuvia import serving

    events: list[tuple[str, int | None]] = []

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        events.append(("lifespan_enter", None))
        await asyncio.sleep(0.05)
        events.append(("lifespan_ready", None))
        yield

    app = FastAPI(lifespan=lifespan)

    async def run_once() -> None:
        config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning")

        def on_started(port: int) -> None:
            events.append(("started", port))
            # The socket must already be accepting TCP connections here.
            with socket.create_connection(("127.0.0.1", port), timeout=2):
                pass
            server.should_exit = True

        server = serving._Server(config, app, on_started=on_started)
        await server.serve()

    asyncio.run(run_once())
    assert [name for name, _ in events] == ["lifespan_enter", "lifespan_ready", "started"]
    bound_port = events[-1][1]
    assert isinstance(bound_port, int) and bound_port > 0


@pytest.mark.parametrize(
    ("subcmd", "health_path"),
    [
        ("serve", "/api/project"),
        ("hub", "/api/projects"),
        ("executor", "/healthz"),
    ],
)
def test_cli_prints_address_only_once_listening(tmp_path, subcmd, health_path):
    """The first stdout line carrying the URL must only appear once the server
    is bound and accepting connections — no retry loop needed."""
    import re

    args = [sys.executable, "-m", "exuvia.cli", subcmd]
    if subcmd == "serve":
        root = tmp_path / "proj"
        Project(root).write_node("hello", "import exuvia\n\n\n@exuvia.node()\ndef hello():\n    return 1\n")
        args.append(str(root))
    elif subcmd == "hub":
        args.append(str(tmp_path / "hub"))
    args.extend(["--host", "127.0.0.1", "--port", "0"])

    proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=_no_pool_env())
    try:
        assert proc.stdout is not None
        line = proc.stdout.readline()
        assert line, f"no startup line printed; stderr={proc.stderr.read() if proc.stderr else ''}"
        m = re.search(r"http://127\.0\.0\.1:(\d+)", line)
        assert m, f"unexpected startup line: {line!r}"
        port = int(m.group(1))
        assert port > 0
        # Must answer immediately on the very first attempt, with no retry loop.
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{health_path}", timeout=5) as resp:
            assert resp.status == 200
    finally:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


def test_serve_does_not_print_address_when_port_is_in_use(tmp_path):
    """If the port cannot be bound, `exuvia serve` exits without printing a
    misleading listening address."""
    root = tmp_path / "proj"
    Project(root).write_node("hello", "import exuvia\n\n\n@exuvia.node()\ndef hello():\n    return 1\n")
    blocker = socket.socket()
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    port = blocker.getsockname()[1]
    try:
        r = subprocess.run(
            [sys.executable, "-m", "exuvia.cli", "serve", str(root), "--host", "127.0.0.1", "--port", str(port)],
            capture_output=True,
            text=True,
            timeout=30,
            env=_no_pool_env(),
        )
        assert r.returncode != 0
        assert f"http://127.0.0.1:{port}" not in r.stdout
    finally:
        blocker.close()

