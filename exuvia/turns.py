"""Turns on a hub's database connections: how many queries one connection
runs at once, over every project and every replica of the hub.

An admin sets the limit on the connection (resources.py). A run that finds
it full waits in line, first come first served. Waiting holds nothing: no
thread, none of the project's run slots, and the query's own time limit has
not started. The line is in the hub's database, so replicas that share one
(``EXUVIA_DB``) share the line. A run says it is still there every few
seconds: the turn of a replica that died is free again within a minute.
"""

from __future__ import annotations

import asyncio
import bisect
from contextlib import asynccontextmanager, suppress
from typing import TYPE_CHECKING, AsyncIterator

if TYPE_CHECKING:
    from .resources import ResourceStore

POLL_S = 1.0  # a waiting run looks again this often; a query that ends on this replica wakes it sooner
BEAT_S = 15.0
RUNNING_TTL_S = 60.0
WAITING_TTL_S = 15.0

_Waiter = tuple[float, str, asyncio.AbstractEventLoop, asyncio.Event]


class Turns:
    def __init__(self, store: ResourceStore):
        self.store = store
        self._waiting: dict[str, list[_Waiter]] = {}

    def take(self, project: str, name: str, run: str, since: float) -> int | None:
        """Take a turn on connection ``name``. None when the query may run
        (then ``hold`` it), or the connection's limit when it has to wait."""
        return self.store.turn(project, name, run, since, take=True)

    @asynccontextmanager
    async def hold(self, name: str, run: str) -> AsyncIterator[None]:
        """Keep the turn ``take`` gave while the query runs, and give it back."""
        beat = asyncio.create_task(self._beat(run))
        try:
            yield
        finally:
            beat.cancel()
            with suppress(Exception):  # the database is away: the turn runs out by itself
                self.store.leave_turn(run)
            self._wake(name)

    async def wait(self, project: str, name: str, run: str, since: float) -> None:
        """Stand in line until a turn looks free. ``take`` it then: another
        run may be quicker, and this one keeps its place (``since``)."""
        wake = asyncio.Event()
        me: _Waiter = (since, run, asyncio.get_running_loop(), wake)
        line = self._waiting.setdefault(name, [])
        bisect.insort(line, me, key=lambda w: w[:2])
        try:
            while self.store.turn(project, name, run, since, take=False) is not None:
                with suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(wake.wait(), POLL_S)
                wake.clear()
        finally:
            line.remove(me)
            if not line and self._waiting.get(name) is line:
                del self._waiting[name]
            with suppress(Exception):
                self.store.leave_turn(run)

    def _wake(self, name: str) -> None:
        for _, _, loop, wake in list(self._waiting.get(name, ())):
            if not wake.is_set():
                with suppress(RuntimeError):  # its loop has closed
                    loop.call_soon_threadsafe(wake.set)
                return

    async def _beat(self, run: str) -> None:
        while True:
            await asyncio.sleep(BEAT_S)
            with suppress(Exception):
                self.store.beat_turn(run)
