"""Projects that must run on workers of their own (docs/isolation.md).

A *pool* is an ``exuvia executor`` set aside for one trust domain. The
operator defines the pools where the hub is deployed, and a hub admin says
which project must run in which::

    EXUVIA_EXECUTOR_POOLS={"finance": {"url": "http://exec-finance:8080",
                                       "token_file": "/run/secrets/finance_pool"}}

A project's code runs in its pool or not at all: whatever starts the run asks
``Isolation.pool_for`` at each attempt (Workspace._place), and nothing in a
project can change the answer. The worker checks too: it is started with
``EXUVIA_EXECUTOR_POOL=finance`` and refuses a run meant for anywhere else.

Node code on the hub's own machine could read what the hub keeps for every
project, so a hub with pools, or with a project that needs one, runs none there.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .db import HubRecordStore

POOLS_ENV = "EXUVIA_EXECUTOR_POOLS"
POOL_NAME = re.compile(r"[a-z][a-z0-9-]{0,31}")
NO_LOCAL = (
    "This hub isolates projects, so no node runs on the hub itself. Ask a hub admin to give this project a worker "
    "pool (Admin → Isolation), or the operator to set EXUVIA_EXECUTOR_URL for the projects without one."
)


class Refused(Exception):
    """A run that has nowhere it is allowed to go: the message says why."""


@dataclass(frozen=True)
class Pool:
    name: str
    url: str
    token: str


def _origin(url: str) -> tuple[str | None, int | None]:
    parts = urlsplit(url)
    return parts.hostname, parts.port or {"http": 80, "https": 443}.get(parts.scheme)


def pools_from_env() -> dict[str, Pool]:
    """The pools in ``EXUVIA_EXECUTOR_POOLS``. A mistake stops the hub: each
    pool needs an address and a token that nothing else uses, because node
    code can read the token of the worker it runs on."""
    raw = os.environ.get(POOLS_ENV, "").strip()
    if not raw:
        return {}
    try:
        given = json.loads(raw)
    except ValueError:
        given = None
    if not isinstance(given, dict) or not all(isinstance(v, dict) for v in given.values()):
        raise SystemExit(f'{POOLS_ENV} must be a JSON object: {{"<pool>": {{"url": "...", "token_file": "..."}}}}')
    origins = {_origin(os.environ.get("EXUVIA_EXECUTOR_URL", "")): "EXUVIA_EXECUTOR_URL"}
    tokens = {os.environ.get(name, ""): name for name in ("EXUVIA_EXECUTOR_TOKEN", "EXUVIA_API_TOKEN")}
    pools = {}
    for name, entry in given.items():
        where = f"{POOLS_ENV}: {name}"
        if not POOL_NAME.fullmatch(name):
            raise SystemExit(f"{where}: a pool's name is lowercase letters, digits and dashes, starting with a letter")
        url, token = str(entry.get("url") or "").strip(), str(entry.get("token") or "")
        if entry.get("token_file"):
            try:
                token = Path(str(entry["token_file"])).read_text(encoding="utf-8").strip()
            except (OSError, UnicodeDecodeError):
                raise SystemExit(f"{where}: cannot read its token_file") from None
        try:
            origin = _origin(url)
        except ValueError:
            origin = (None, None)
        if not url.startswith(("http://", "https://")) or not origin[0]:
            raise SystemExit(f"{where}: needs a url (http:// or https://)")
        if not token:
            raise SystemExit(f"{where}: needs a token or a token_file")
        if origin in origins:
            raise SystemExit(f"{where}: has the address of {origins[origin]}; a pool needs workers of its own")
        if token in tokens:
            raise SystemExit(f"{where}: has the token of {tokens[token]}; a pool needs a token of its own")
        origins[origin] = tokens[token] = f"the pool {name}"
        pools[name] = Pool(name, url, token)
    return pools


class Isolation(HubRecordStore):
    """Which pool each project must run in; a project with no row needs none."""

    ARCHIVE_WHAT = "isolation requirements"
    TABLES = {
        "project_isolation": """create table if not exists project_isolation (
            scope text not null, project text not null, pool text not null,
            updated_at double precision not null, updated_by text,
            primary key (scope, project)
        )""",
    }

    def __init__(self, db: Any, scope: str = "", pools: dict[str, Pool] | None = None):
        super().__init__(db, scope)
        self.pools = pools or {}

    def required(self) -> dict[str, str]:
        """Project id to the pool it must run in."""
        rows = self._q("select project, pool from project_isolation where scope=? order by project", (self.scope,))
        return {r["project"]: r["pool"] for r in rows}

    def local_off(self) -> bool:
        """Whether node code is kept off the hub's machine. Also when the pools
        are gone but a project still needs one (a restore, a lost setting)."""
        return bool(self.pools) or bool(self.required())

    def pool_for(self, project: str, *, local: bool) -> Pool | None:
        """The pool the project's code must run in, or None: it may run on the
        hub's shared executor. ``local``: that is the hub's own machine."""
        name = self.required().get(project)
        if name is None:
            if local and self.local_off():
                raise Refused(NO_LOCAL)
            return None
        if name not in self.pools:
            raise Refused(
                f"This project must run in the isolated worker pool {name}, which this hub does not define. "
                f"Ask the operator to add it to {POOLS_ENV}. Nothing was run elsewhere."
            )
        return self.pools[name]

    def require(self, project: str, pool: str, by: str | None) -> None:
        if pool not in self.pools:
            raise ValueError(f"This hub has no worker pool {pool!r}. The operator defines them in {POOLS_ENV}.")
        self._q("insert into project_isolation (scope,project,pool,updated_at,updated_by) values (?,?,?,?,?) "
                "on conflict (scope,project) do update set pool=excluded.pool, updated_at=excluded.updated_at, "
                "updated_by=excluded.updated_by", (self.scope, project, pool, time.time(), by))

    def forget_project(self, project: str) -> None:
        self._q("delete from project_isolation where scope=? and project=?", (self.scope, project))

    def inherit(self, source: str, project: str) -> None:
        """A copy on this hub must run where its original must."""
        self._q("insert into project_isolation (scope,project,pool,updated_at,updated_by) "
                "select scope,?,pool,updated_at,updated_by from project_isolation where scope=? and project=?",
                (project, self.scope, source))

    def replace_from(self, source: Path) -> None:
        """A restore only adds requirements: an archive from before a project
        was isolated must not take that away."""
        con = sqlite3.connect(source)
        try:
            if not con.execute("select 1 from sqlite_master where name='project_isolation'").fetchone():
                return
            rows = con.execute("select project,pool,updated_at,updated_by from project_isolation").fetchall()
        except sqlite3.DatabaseError as e:
            raise ValueError(f"the archive's {self.ARCHIVE_WHAT} are unreadable: {e}") from e
        finally:
            con.close()
        for row in rows:
            self._q("insert into project_isolation (scope,project,pool,updated_at,updated_by) values (?,?,?,?,?) "
                    "on conflict (scope,project) do nothing", (self.scope, *row))
