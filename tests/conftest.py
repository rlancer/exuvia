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
"""

from collections.abc import MutableMapping
import os


def _strip_ambient_env(env: MutableMapping[str, str] | None = None) -> list[str]:
    """Remove ambient EXUVIA_* runtime settings, keeping EXUVIA_TEST_*."""
    target = os.environ if env is None else env
    removed = [k for k in list(target) if k.startswith("EXUVIA_") and not k.startswith("EXUVIA_TEST_")]
    for k in removed:
        target.pop(k, None)
    return removed


_strip_ambient_env()

from exuvia import pool  # noqa: E402 - strip ambient EXUVIA_* before importing exuvia

_init = pool.WarmPool.__init__


def _no_warm_workers(self, cwd, size):
    _init(self, cwd, 0)


pool.WarmPool.__init__ = _no_warm_workers
