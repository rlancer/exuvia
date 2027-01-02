"""Test-wide settings.

Isolate ambient ``EXUVIA_*`` runtime configuration (such as ``EXUVIA_API_TOKEN``,
``EXUVIA_AUTH``, ``EXUVIA_DB``) exported in the caller's shell so auth-free and
default-config tests do not pick up a developer's live hub settings (#514).
Test-harness variables (``EXUVIA_TEST_*``, e.g. ``EXUVIA_TEST_POSTGRES_URL`` and
``EXUVIA_TEST_CHROME``) are preserved, and individual tests can still set any
``EXUVIA_*`` variable with ``monkeypatch.setenv``. Clearing runs before importing
``exuvia`` so module-level defaults read a clean environment too.

No pre-warmed runner processes in tests. A Workspace keeps EXUVIA_MAX_PARALLEL
(4) runners warm and starts a replacement after every node run; each one
imports pandas, pyarrow and duckdb. Most tests run a node or two and throw
the Workspace away, so nearly all of those imports were wasted, and with one
pytest worker per core they took most of the CPU and about half the suite's
time. With an empty pool every run starts its runner on demand, through the
same `exuvia.runner --warm` path (exuvia/pool.py), so the runner code under
test is unchanged. The container job in CI (ci.yml) runs the image with the
real pool.

Runners that say where they hang (#633). When a node's runner goes silent, the
test's own stack shows only that it waits for the runner. So each runner keeps
a file of what it is doing, with the stacks of its threads while that goes on
(pool._stacks_args), and the end of the test output prints the files of
runners a failed test left unfinished or stuck, and of any stuck for a minute.
Stacks that differ from one dump to the next are a slow runner, not a hung one.
"""

from collections.abc import MutableMapping
import os
from pathlib import Path
import re
import shutil
import socket
import socketserver
import tempfile


def _strip_ambient_env(env: MutableMapping[str, str] | None = None) -> list[str]:
    """Remove ambient EXUVIA_* runtime settings, keeping EXUVIA_TEST_*."""
    target = os.environ if env is None else env
    removed = [k for k in list(target) if k.startswith("EXUVIA_") and not k.startswith("EXUVIA_TEST_")]
    for k in removed:
        target.pop(k, None)
    return removed


_strip_ambient_env()
# An agent's shell may set this. Every runner would then compile pandas, and a
# node that calls a model all of anthropic (2,800 files), from source again:
# seconds to minutes each on a busy Windows machine, past the tests' own
# deadlines (#633).
os.environ.pop("PYTHONDONTWRITEBYTECODE", None)

# Python's socketserver.BaseServer.serve_forever defaults to poll_interval=0.5s,
# making every FakeIdP / Relay / test HTTP server teardown block up to 0.5s.
_serve_forever = socketserver.BaseServer.serve_forever


def _fast_serve_forever(self, poll_interval=0.01):
    return _serve_forever(self, poll_interval=poll_interval)


socketserver.BaseServer.serve_forever = _fast_serve_forever

# On macOS CI runners, socket.getfqdn() (called by http.server.HTTPServer.server_bind
# and smtplib.SMTP.__init__) stalls ~35s waiting on reverse DNS for loopback/local host.
# The name needs a dot: without one, smtplib looks the host's own name up too, which stalls as long.
_getfqdn = socket.getfqdn


def _fast_getfqdn(name: str = "") -> str:
    if not name or name in ("0.0.0.0", "127.0.0.1", "localhost", "::", "::1"):
        return "localhost.localdomain"
    return _getfqdn(name)


socket.getfqdn = _fast_getfqdn

from exuvia import db as _db  # noqa: E402 - strip ambient EXUVIA_* before importing exuvia
from exuvia import pool  # noqa: E402 - strip ambient EXUVIA_* before importing exuvia

# Temporary test SQLite DBs don't need disk fsync on every commit (create_hub_app
# runs ~14 schema transactions, spending ~140ms per hub in fsync alone).
_sqlite_open = _db.SQLiteDatabase.open


def _fast_sqlite_open(self):
    _sqlite_open(self)
    self._db.execute("pragma synchronous=off")


_db.SQLiteDatabase.open = _fast_sqlite_open

_init = pool.WarmPool.__init__


def _no_warm_workers(self, cwd, size):
    _init(self, cwd, 0)


pool.WarmPool.__init__ = _no_warm_workers

from tests import inproc_runner as _inproc_runner  # noqa: E402 - strip ambient EXUVIA_* before importing exuvia

_inproc_runner.install()


STACKS = "EXUVIA_TEST_RUNNER_STACKS"  # kept by _strip_ambient_env, so xdist's workers use the same folder
STUCK_S = 60  # shown even when the test passed
_own_stacks: list[str] = []  # the folder, in the process that made it


def pytest_configure(config):
    config.addinivalue_line("markers", "subprocess_runner: run nodes in real subprocesses instead of in-process")
    if not os.environ.get(STACKS):
        _own_stacks.append(tempfile.mkdtemp(prefix="exuvia-stacks-"))
        os.environ[STACKS] = _own_stacks[0]


def pytest_runtest_setup(item):
    _inproc_runner.set_current_test(
        Path(str(item.path)).name,
        force_subprocess=item.get_closest_marker("subprocess_runner") is not None,
    )


def pytest_runtest_teardown(item):
    _inproc_runner.set_current_test("", force_subprocess=False)


def pytest_unconfigure(config):
    if _own_stacks:
        os.environ.pop(STACKS, None)
        shutil.rmtree(_own_stacks.pop(), ignore_errors=True)


def runner_stacks(folder: Path, failed: set[str], after: float) -> list[str]:
    """What to print of the runners' files: see the top of this file."""
    out = []
    for path in sorted(folder.glob("*.txt"), key=lambda p: p.stat().st_mtime):
        text = path.read_text(encoding="utf-8", errors="replace")
        # "12:00:00 started for tests/test_a.py::test_b (call)"
        test = text.partition("\n")[0].partition(" started for ")[2].rpartition(" (")[0]
        head, *dumps = text.split("Timeout (")
        unfinished = " done, exiting\n" not in text
        # faulthandler's own ("0:01:00") come six times as far apart (runner._Stacks)
        silent = sum(6 if d.startswith("0:") else 1 for d in dumps) * after
        if silent < STUCK_S and not (test in failed and (dumps or unfinished)):
            continue
        if len(dumps) > 2:  # the first and the last say whether it moved; of the rest, what it was doing
            notes = [line for d in dumps[1:-1] for line in d.splitlines() if re.match(r"\d\d:\d\d:\d\d ", line)]
            dumps[1:-1] = ["\n".join([f"...) {len(dumps) - 2} more", *notes, ""])]
        out.append("Timeout (".join([head, *dumps]))
    return out


def pytest_terminal_summary(terminalreporter):
    if not _own_stacks:  # an xdist worker, or a pytest a test started
        return
    failed = {r.nodeid for kind in ("failed", "error") for r in terminalreporter.stats.get(kind, []) if hasattr(r, "nodeid")}
    shown = runner_stacks(Path(_own_stacks[0]), failed, float(os.environ.get(f"{STACKS}_AFTER", "10")))
    if shown:
        terminalreporter.section("node runners that went silent or did not finish (#633)")
        for text in shown[:20]:
            terminalreporter.write_line(text)
        if len(shown) > 20:
            terminalreporter.write_line(f"... and {len(shown) - 20} more")


import pytest  # noqa: E402 - strip ambient EXUVIA_* before importing pytest/exuvia


@pytest.fixture(scope="session")
def _shared_chrome():
    """One headless Chrome per pytest worker across all browser test modules.

    Every ``render._Page`` creates its own isolated incognito browser context
    (``Target.createBrowserContext`` with ``disposeOnDetach=True``), so sharing
    the browser process across modules avoids ~10-15 redundant Chrome launches
    per worker without leaking state between tests.
    """
    exe = os.environ.get("EXUVIA_TEST_CHROME", "")
    exe = shutil.which(exe) or exe if exe else ""
    if not exe or not Path(exe).exists():
        pytest.skip("no Chrome to drive: EXUVIA_TEST_CHROME names one")
    from tests.test_render import running

    with running([exe]) as url:
        yield url
