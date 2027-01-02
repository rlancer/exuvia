"""Back up the whole hub to an S3-compatible bucket, on a schedule.

With ``EXUVIA_BACKUP_S3=s3://<bucket>/<prefix>`` the hub writes its own
export (``Hub.dump``, what ``GET /api/hub/export`` downloads) to the bucket
every ``EXUVIA_BACKUP_S3_HOURS`` hours, as
``<prefix>/exuvia-hub-<UTC time>.tar.gz``. Any of them restores a hub through
``POST /api/hub/import``. The backup to git (backup.py) holds only code; this
one holds all an export does: run history, schedules, chats, people, sharing,
and the outputs that are not in ``EXUVIA_ARTIFACT_STORE``.

* **Where.** The bucket is reached as the artifact store is: the
  ``EXUVIA_S3_*`` settings and the credentials botocore finds
  (artifacts.py), which node processes then start without (pool.py).
* **When.** The bucket says: the next backup is due that many hours after
  the newest one in it, so a restart neither skips one nor makes an extra
  one, and replicas of a hub take turns. One that fails is tried again after
  5, 10, 20, 40, then every 60 minutes. A hub with no projects is not backed
  up: an import refuses such an archive, and a fresh hub put in place of a
  lost one must not add empty backups beside the real ones.
* **How long they are kept** (``expired``). Every backup of the last 24
  hours, and the first one of each of the ``EXUVIA_BACKUP_S3_KEEP_DAYS`` most
  recent days (UTC) that have one; 0 keeps them all. Days without a backup don't
  count, so a hub that was off for months does not delete what it had. Old
  ones are deleted only after a new one is in the bucket, and only objects
  named as this module names them.
* **Storage class.** With ``EXUVIA_BACKUP_S3_CLASS`` (``GLACIER_IR``, ...)
  the backups kept for days are uploaded in that class and the others, gone
  after 24 hours, in the bucket's default one: the cheap classes bill an
  object for 30 to 180 days however soon it is deleted. That is why the
  *first* backup of a day is the one kept: which it is is known when it is
  uploaded, and it never has to be copied to another class.
* **State.** None of its own: what the admin page lists is what is in the
  bucket, and the last error is this process's.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import math
import os
import re
import sys
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from .artifacts import S3Store, open_store
from .backup import BACKOFF_S, ERROR_CHARS

URL_ENV = "EXUVIA_BACKUP_S3"
HOURS_ENV = "EXUVIA_BACKUP_S3_HOURS"
KEEP_ENV = "EXUVIA_BACKUP_S3_KEEP_DAYS"
CLASS_ENV = "EXUVIA_BACKUP_S3_CLASS"
DEFAULT_HOURS = 1.0
DEFAULT_KEEP_DAYS = 30

PREFIX = "exuvia-hub-"
NAME = re.compile(r"^exuvia-hub-(\d{8}T\d{6}Z)\.tar\.gz$")
STAMP = "%Y%m%dT%H%M%SZ"
DAY_S = 86400.0
# How often a hub with no projects looks whether it has one now.
EMPTY_CHECK_S = 60.0
# The most S3 takes in one PutObject, which is how a backup is sent.
MAX_BYTES = 5 * 1024**3


class S3BackupError(RuntimeError):
    """A backup that could not be made; the message says why."""


def name_at(at: float) -> str:
    return f"{PREFIX}{dt.datetime.fromtimestamp(int(at), dt.timezone.utc).strftime(STAMP)}.tar.gz"


def time_of(name: str) -> float | None:
    """When a backup was made, from its name; None when it is not one's name."""
    m = NAME.match(name)
    if m is None:
        return None
    try:
        return dt.datetime.strptime(m.group(1), STAMP).replace(tzinfo=dt.timezone.utc).timestamp()
    except ValueError:
        return None


def day_of(at: float) -> int:
    return int(at // DAY_S)


def expired(names: Iterable[str], now: float, keep_days: int) -> list[str]:
    """Which backups to delete (see the module docstring). A name that is
    not a backup's is never among them."""
    if keep_days <= 0:
        return []
    made = sorted((at, n) for n in names if (at := time_of(n)) is not None)
    first: dict[int, str] = {}
    for at, name in made:
        first.setdefault(day_of(at), name)
    kept = {first[day] for day in sorted(first)[-keep_days:]}
    return [name for at, name in made if at <= now - DAY_S and name not in kept]


def _number(env: str, default: float, *, least: float) -> float:
    raw = os.environ.get(env, "").strip()
    try:
        value = float(raw) if raw else default
    except ValueError:
        value = math.nan
    if not (math.isfinite(value) and value >= least):
        raise ValueError(f"{env} must be a number, at least {least:g}, not {raw!r}")
    return value


def hours() -> float:
    return _number(HOURS_ENV, DEFAULT_HOURS, least=0.1)


def keep_days() -> int:
    return math.ceil(_number(KEEP_ENV, DEFAULT_KEEP_DAYS, least=0))


def storage_class() -> str | None:
    """The class of the backups kept for days, None for the bucket's default.
    Which names there are is the store's to say: it refuses one it has not."""
    raw = os.environ.get(CLASS_ENV, "").strip().upper()
    if raw and not re.fullmatch(r"[A-Z][A-Z0-9_]*", raw):
        raise ValueError(f"{CLASS_ENV} must be a storage class such as GLACIER_IR or STANDARD_IA, not {raw!r}")
    return raw or None


def from_env(hub: Any) -> S3Backup | None:
    """The hub's backup to a bucket, or None when ``EXUVIA_BACKUP_S3`` is not set."""
    url = os.environ.get(URL_ENV, "").strip()
    if not url:
        return None
    return S3Backup(hub, open_store(url, URL_ENV), every_s=hours() * 3600, keep_days=keep_days(), storage_class=storage_class())


class S3Backup:
    def __init__(self, hub: Any, store: S3Store, *, every_s: float, keep_days: int, storage_class: str | None = None):
        self.hub = hub
        self.store = store
        self.every_s = every_s
        self.keep_days = keep_days
        self.storage_class = storage_class
        self.running = False
        self.failures = 0
        self.last_error: str | None = None
        self.prune_error: str | None = None
        self.next_at: float | None = None
        self._closing = False
        self._loop_task: asyncio.Task[None] | None = None
        self._now_task: asyncio.Task[None] | None = None

    # -- the bucket ------------------------------------------------------------------
    def backups(self) -> list[dict[str, Any]]:
        """Every backup in the bucket, newest first."""
        found = [
            {"name": name, "at": at, "bytes": size, "class": cls}
            for name, size, cls in self.store.objects(PREFIX)
            if (at := time_of(name)) is not None
        ]
        return sorted(found, key=lambda b: b["at"], reverse=True)

    def status(self) -> dict[str, Any]:
        backups: list[dict[str, Any]] = []
        error = None
        try:
            backups = self.backups()
        except Exception as e:  # noqa: BLE001 - the page says why it cannot list them
            error = f"{type(e).__name__}: {e}"[:ERROR_CHARS]
        next_at = self.next_at
        if not self.hub.ids():
            next_at = None  # none is made before there is a project
        elif next_at is not None and backups and self.last_error is None:
            # The loop may look before then: "Back up now" puts the next one off.
            next_at = max(next_at, backups[0]["at"] + self.every_s)
        return {
            "configured": True,
            "where": self.store.describe(),
            "every_hours": self.every_s / 3600,
            "keep_days": self.keep_days,
            "storage_class": self.storage_class,
            "running": self.running,
            "next_at": next_at,
            "failures": self.failures,
            "last_error": self.last_error,
            "prune_error": self.prune_error,
            "list_error": error,
            "backups": backups,
        }

    # -- one backup --------------------------------------------------------------------
    async def run(self) -> bool:
        """Make a backup now. Whether it is in the bucket; ``last_error``
        says why not. S3BackupError when one is already being made."""
        if self.running:
            raise S3BackupError("a backup is already being made")
        self.running = True
        try:
            await asyncio.to_thread(self._run_sync)
        except Exception as e:  # noqa: BLE001 - whatever stopped it is this backup's failure
            self._failed(e)
            return False
        finally:
            self.running = False
        self.failures, self.last_error = 0, None
        return True

    def run_soon(self) -> None:
        """Make a backup now, in the background."""
        if self.running or (self._now_task is not None and not self._now_task.done()):
            raise S3BackupError("a backup is already being made")
        self._now_task = asyncio.create_task(self._run_once())

    async def _run_once(self) -> None:
        with contextlib.suppress(S3BackupError):  # the scheduled one began first: that is the backup asked for
            await self.run()

    def _failed(self, e: Exception) -> None:
        self.failures += 1
        text = str(e) if isinstance(e, S3BackupError) else f"{type(e).__name__}: {e}"
        self.last_error = text[:ERROR_CHARS]
        print(f"exuvia: the backup to {self.store.describe()} failed: {self.last_error}", file=sys.stderr)

    def _run_sync(self) -> None:
        if not self.hub.ids():
            raise S3BackupError("the hub has no projects to back up")
        # Named by when it began: what was saved after that may not be in it.
        began = time.time()
        name = name_at(began)
        path: Path = self.hub.dump()
        try:
            size = path.stat().st_size
            if size > MAX_BYTES:
                raise S3BackupError(
                    f"the backup is {size / 1024**3:.1f} GiB and S3 takes at most 5 GiB in one upload: "
                    "set EXUVIA_ARTIFACT_STORE, which keeps outputs in a bucket and out of the backup"
                )
            if self._closing:
                raise S3BackupError("the hub stopped before the backup was uploaded")
            self.store.put(name, path, storage_class=self._class_for(began))
        finally:
            path.unlink(missing_ok=True)
        # The backup is made whatever happens now: a bucket whose policy lets
        # the hub add objects but not delete them is a good place for one.
        try:
            for old in expired([b["name"] for b in self.backups()], time.time(), self.keep_days):
                self.store.delete(old)
            self.prune_error = None
        except Exception as e:  # noqa: BLE001 - see above
            self.prune_error = f"{type(e).__name__}: {e}"[:ERROR_CHARS]
            print(f"exuvia: could not delete old backups in {self.store.describe()}: {self.prune_error}", file=sys.stderr)

    def _class_for(self, at: float) -> str | None:
        """The storage class of a backup made at ``at``: the one set, when
        this is the backup of its day that is kept (``expired``)."""
        if self.storage_class is None or self.keep_days <= 0:
            return self.storage_class
        return None if any(day_of(b["at"]) == day_of(at) for b in self.backups()) else self.storage_class

    # -- the schedule --------------------------------------------------------------------
    def start(self) -> None:
        if self._loop_task is None:
            self._loop_task = asyncio.create_task(self._run_forever())

    async def close(self) -> None:
        self._closing = True
        tasks = [t for t in (self._loop_task, self._now_task) if t is not None]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._loop_task = self._now_task = None

    def _due_at(self) -> float:
        """When the next backup is due: now when the bucket has none, or the
        newest is older than the interval."""
        now = time.time()
        backups = self.backups()
        # A name from the future (a clock that was wrong) must not put it off for longer than one interval.
        return min(backups[0]["at"], now) + self.every_s if backups else now

    def _backoff(self) -> float:
        return min(BACKOFF_S[min(max(self.failures, 1), len(BACKOFF_S)) - 1], self.every_s)

    async def _wait_s(self) -> float:
        """Back up if one is due; how long until the next look."""
        if not await asyncio.to_thread(self.hub.ids):
            return EMPTY_CHECK_S
        if self.running:  # "Back up now", at this moment
            return EMPTY_CHECK_S
        try:
            due = await asyncio.to_thread(self._due_at)
        except Exception as e:  # noqa: BLE001 - the bucket cannot be listed: tried again later, as a failed backup
            self._failed(e)
            return self._backoff()
        began = time.time()  # after _due_at, whose "now" is not in the future of this
        if due > began:
            return due - began
        if self.running:
            return EMPTY_CHECK_S
        return max(0.0, began + self.every_s - time.time()) if await self.run() else self._backoff()

    async def _run_forever(self) -> None:
        while True:
            try:
                wait = await self._wait_s()
            except Exception as e:  # noqa: BLE001 - the loop goes on
                self._failed(e)
                wait = self._backoff()
            self.next_at = time.time() + wait
            await asyncio.sleep(wait)
