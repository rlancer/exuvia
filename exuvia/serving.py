"""Running the workbench and the hub under uvicorn so that Ctrl+C stops them
promptly and quietly.

uvicorn's graceful shutdown waits for every open response to finish, and the
workbench keeps one open for as long as a tab is: its event stream
(``/api/events``). So shutting down first tells those streams to end
(:func:`closing`, which the stream waits on beside its queue), then waits a
few seconds at most for anything else still being sent.

A second SIGINT within a second of the first is the same Ctrl+C arriving
twice (``uvx`` forwards the terminal's SIGINT to the server, which the
terminal has already sent it), not a request to force quit. A second Ctrl+C
after that does force quit, as in uvicorn, but without printing the
tracebacks of the requests and the lifespan it cuts short; nor does a
request the grace period cuts short print one.

Once stopped, the process ends by the signal that stopped it, so the shell
sees an interrupted command (a new line after ``^C``, exit status 130).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import sys
import threading
import time
from collections.abc import Callable, Generator
from types import FrameType
from typing import Any

import uvicorn

# How long shutdown waits for responses still being sent once the event
# streams have ended (a download, an agent's turn being streamed).
GRACE_SECONDS = 5
# A SIGINT this soon after the first is the same keypress, delivered twice.
SAME_SIGNAL_SECONDS = 1.0


def closing(app: Any) -> asyncio.Event | None:
    """Set once the server has begun to shut down: a response that would
    otherwise stay open (an event stream) ends when it is. None for an app
    not run by :func:`run` (the tests' client)."""
    return getattr(app.state, "closing", None)


def _not_cancelled(record: logging.LogRecord) -> bool:
    """Drop the traceback of a request shutdown cut short (uvicorn logs one
    for each response still open after :data:`GRACE_SECONDS`, below its one
    line saying how many it cancelled)."""
    exc = record.exc_info[1] if record.exc_info else None
    return not isinstance(exc, asyncio.CancelledError)


class _Server(uvicorn.Server):
    def __init__(
        self,
        config: uvicorn.Config,
        app: Any,
        on_started: Callable[[int], None] | None = None,
    ) -> None:
        super().__init__(config)
        self._app = app
        self._on_started = on_started
        self._first_signal: float | None = None
        # The signal that stopped the server, if one did (see run()).
        self.stopped_by: int | None = None

    async def startup(self, sockets: list[Any] | None = None) -> None:
        await super().startup(sockets=sockets)
        if self.started and self._on_started is not None:
            port = self.config.port
            for srv in getattr(self, "servers", ()):
                if srv.sockets:
                    port = srv.sockets[0].getsockname()[1]
                    break
            self._on_started(port)

    def handle_exit(self, sig: int, frame: FrameType | None) -> None:
        now = time.monotonic()
        if self._first_signal is None:
            self._first_signal = now
        elif sig == signal.SIGINT and now - self._first_signal < SAME_SIGNAL_SECONDS:
            return  # the same Ctrl+C, forwarded
        super().handle_exit(sig, frame)
        if self.force_exit:
            # Asked to quit now: what is cut short is expected, not an error.
            logging.getLogger("uvicorn.error").setLevel(logging.CRITICAL)

    @contextlib.contextmanager
    def capture_signals(self) -> Generator[None, None, None]:
        # uvicorn raises the captured signals again once it has stopped, so
        # that a caller sees the KeyboardInterrupt; here nothing follows
        # (the command returns), and raising it inside the event loop is
        # what turned the tasks still open into tracebacks.
        #
        # uvicorn puts back the handlers it found once it has stopped. They
        # are set to ignore first, so that what it puts back ignores a signal
        # arriving after that (the second copy of a forwarded Ctrl+C, when
        # shutdown was quicker than the copy) until _die_of ends the process;
        # Python's own handler would raise a KeyboardInterrupt from wherever
        # the process then is.
        if threading.current_thread() is threading.main_thread():
            for sig in (signal.SIGINT, signal.SIGTERM):
                signal.signal(sig, signal.SIG_IGN)
        with super().capture_signals():
            try:
                yield
            finally:
                if self._captured_signals:
                    self.stopped_by = self._captured_signals[0]
                self._captured_signals.clear()

    async def shutdown(self, sockets: list[Any] | None = None) -> None:
        event = closing(self._app)
        if event is not None:
            event.set()
        logging.getLogger("uvicorn.error").addFilter(_not_cancelled)
        await super().shutdown(sockets)


def run(app: Any, host: str, port: int, *, on_started: Callable[[int], None] | None = None) -> None:
    """Serve ``app`` until Ctrl+C (or SIGTERM).

    ``on_started``, when given, is called with the bound port once the app's
    lifespan has started and the listening socket is accepting connections.
    """
    app.state.closing = asyncio.Event()
    if getattr(app.state, "bind_host", None) is None:
        app.state.bind_host = host
    config = uvicorn.Config(app, host=host, port=port, log_level="warning", timeout_graceful_shutdown=GRACE_SECONDS)
    server = _Server(config, app, on_started=on_started)
    server.run()
    if server.stopped_by is not None:
        _die_of(server.stopped_by)


def _die_of(sig: int) -> None:
    """End the process by the signal that stopped it, now that shutdown is
    done, as it would have ended had nothing caught it. The shell then knows
    the command was interrupted: bash starts a new line after the terminal's
    ``^C`` (it does not for a program that exits normally, so the prompt
    landed on the ``^C`` line), and a script sees exit status 130 (SIGINT)
    or 143 (SIGTERM). Windows has no such convention: there it just returns."""
    if sys.platform == "win32":
        return
    sys.stdout.flush()
    sys.stderr.flush()
    logging.shutdown()
    signal.signal(sig, signal.SIG_DFL)
    os.kill(os.getpid(), sig)
    sys.exit(128 + sig)  # not reached: the default action ends the process
